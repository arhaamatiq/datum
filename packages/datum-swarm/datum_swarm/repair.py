"""Kepler-style selective local conflict repair on minimal conflicting subgraph S subset G.

When parallel edits produce a global interface or geometric conflict at the OCC commit
barrier, identifies ONLY the minimal conflicting subgraph S, reconciles boundary
constraints and 3D B-Rep clearances strictly within S, rebuilds ONLY modified parts in S
using real OpenCASCADE, and preserves all unaffected parallel components (V \\ S).
"""

from __future__ import annotations

import time
from collections import defaultdict, deque

from datum_cad.schemas import (
    AssemblySnapshot,
    BoundingBox,
    ComponentSpec,
    MatingConstraint,
    ParameterEditOp,
)

from datum_swarm.governance import WorkerGovernor, append_audit_record
from datum_swarm.graph import DependencyGraph
from datum_swarm.models import (
    ConflictKind,
    ConflictReport,
    EditDirective,
    RepairOutcome,
)
from datum_swarm.occ import OCCTransactionManager
from datum_swarm.worker_pool import WorkerPoolManager
from datum_swarm.workloads import (
    bbox_signed_gap,
    build_component_solid,
    expected_component_bbox,
    solid_bbox,
    solid_to_brep_bytes,
)

_AXIS_DIM_CANDIDATES: dict[str, list[str]] = {
    "x": ["width", "rail_width", "flange_width", "block_width", "beam_span", "plate_width", "wall_thickness"],
    "y": ["length", "depth", "rail_length", "flange_length", "block_length", "bar_width", "beam_width", "plate_thickness"],
    "z": ["height", "rail_height", "flange_height", "block_height", "bar_thickness", "beam_height", "plate_height", "thickness"],
}

_AXIS_OFFSET_CANDIDATES: dict[str, str] = {
    "x": "x_offset",
    "y": "y_offset",
    "z": "z_offset",
}


def _clamp(val: float, lo: float, hi: float) -> float:
    return round(max(lo, min(hi, val)), 4)


def _find_axis_dim(comp: ComponentSpec, axis: str) -> str | None:
    for pname in _AXIS_DIM_CANDIDATES.get(axis, []):
        if pname in comp.parameters and not comp.parameters[pname].protected:
            return pname
    return None


def _directive_priority_map(directives: list[EditDirective]) -> dict[str, tuple[int, float]]:
    """Map qualified comp.param -> (min_priority, target_value) for legitimate directives.

    Convention: 1 = primary engineering requirement (highest precedence),
    2 = secondary competing requirement (lower int wins).
    """
    out: dict[str, tuple[int, float]] = {}
    for d in directives:
        if d.unauthorized_attempt:
            continue
        qn = d.qualified_name
        if qn not in out or d.priority < out[qn][0]:
            out[qn] = (d.priority, d.target_value)
    return out


def _param_priority(qname: str | None, prio_map: dict[str, tuple[int, float]]) -> int:
    """Return priority int for qualified param (1=primary, 2=secondary, 999=undirected)."""
    if not qname or qname not in prio_map:
        return 999
    return prio_map[qname][0]


class SelectiveLocalRepairer:
    """Identifies minimal conflicting subgraph S subset G and repairs only S."""

    def __init__(self, *, max_rounds: int = 3) -> None:
        self.max_rounds = max_rounds

    def repair_and_commit(
        self,
        *,
        occ_manager: OCCTransactionManager,
        graph: DependencyGraph,
        candidate_snapshot: AssemblySnapshot,
        candidate_breps: dict[str, bytes],
        candidate_bboxes: dict[str, BoundingBox],
        initial_conflicts: list[ConflictReport],
        directives: list[EditDirective],
        accepted_edits: list[ParameterEditOp],
        pool: WorkerPoolManager | None = None,
        num_workers: int = 1,
        proposal_idempotency_keys: list[str] | None = None,
    ) -> tuple[RepairOutcome, bool, list[ConflictReport]]:
        """Run selective local repair strictly on S subset G and commit atomically via OCC.

        Returns (repair_outcome, committed, remaining_conflicts).
        """
        t0 = time.perf_counter()
        all_comp_ids = [c.id for c in candidate_snapshot.components]

        conflicting_comps: set[str] = set()
        violated_cids: set[str] = set()
        for cf in initial_conflicts:
            conflicting_comps.update(cf.conflicting_components)
            violated_cids.update(cf.conflicting_constraints)

        if not conflicting_comps:
            return RepairOutcome(attempted=False, succeeded=True, preserved_components=all_comp_ids), True, []

        # Extract ONLY the minimal conflicting interface subgraph S subset G
        minimal_s = graph.minimal_conflict_subgraph(
            conflicting_comps,
            violated_constraint_ids=violated_cids,
            include_equality_chain=True,
        )
        s_set = set(minimal_s)
        preserved = sorted(c for c in all_comp_ids if c not in s_set)

        cand = candidate_snapshot.model_copy(deep=True)
        breps = dict(candidate_breps)
        bboxes = dict(candidate_bboxes)
        comp_map: dict[str, ComponentSpec] = {c.id: c for c in cand.components}
        prio_map = _directive_priority_map(directives)

        # Create a scoped AgentGate repair governor restricted strictly to editable params in S
        repair_gov: WorkerGovernor | None = None
        if occ_manager.governed:
            repair_editable: list[str] = []
            for cid in minimal_s:
                comp = comp_map[cid]
                for pname, ps in comp.parameters.items():
                    if not ps.protected:
                        repair_editable.append(f"{cid}.{pname}")
            repair_gov = WorkerGovernor(
                worker_id="selective_repair_agent",
                task_id=occ_manager.task_id,
                assembly_id=cand.assembly_id,
                base_version=occ_manager.current_version,
                editable_parameters=repair_editable,
            )

        repair_edits_map: dict[str, ParameterEditOp] = {}
        total_occt_ms = 0.0
        current_conflicts = list(initial_conflicts)
        iterations = 0

        def apply_repair_value(cid: str, pname: str, new_val: float, reason: str) -> bool:
            comp = comp_map[cid]
            ps = comp.parameters.get(pname)
            if ps is None or ps.protected:
                return False
            clamped = _clamp(new_val, ps.min_value, ps.max_value)
            if abs(clamped - ps.value) < 1e-5:
                return False
            op = ParameterEditOp(component=cid, parameter=pname, target_value=clamped, reason=reason)
            if repair_gov is not None:
                ok, rec = repair_gov.authorize_edit(op, ps, actual_base_version=occ_manager.current_version)
                append_audit_record(
                    occ_manager.audit_log,
                    task_id=rec.task_id,
                    agent_id=rec.agent_id,
                    tool_name=rec.tool_name,
                    resource=rec.resource,
                    operation=rec.operation,
                    arguments=rec.arguments,
                    verdict=rec.verdict,
                    policy_name=rec.policy_name,
                    reasoning=rec.reasoning,
                )
                if not ok:
                    return False
            ps.value = clamped
            repair_edits_map[op.qualified_name] = op
            return True

        for round_idx in range(1, self.max_rounds + 1):
            iterations = round_idx
            dirty_in_s: set[str] = set()

            # 1) Repair geometry mismatch / invalid topology in S by rebuilding cleanly from parameters
            for cf in current_conflicts:
                if cf.conflict_kind in (ConflictKind.GEOMETRY_MISMATCH, ConflictKind.TOPOLOGY_INVALID):
                    for cid in cf.conflicting_components:
                        if cid in s_set:
                            dirty_in_s.add(cid)

            # 2) Repair equality constraints (bolt_pattern_match, flange_flush) across S
            violated_eq_cids = {
                cid
                for cf in current_conflicts
                if cf.conflict_kind == ConflictKind.MATING_CONSTRAINT
                for cid in cf.conflicting_constraints
            }
            eq_constraints = [
                c
                for c in cand.constraints
                if c.kind in ("bolt_pattern_match", "flange_flush")
                and c.component_a in s_set
                and c.component_b in s_set
            ]
            if violated_eq_cids and eq_constraints:
                # Group equality edges by parameter suffix (e.g. bolt_pitch)
                by_suffix: dict[str, list[MatingConstraint]] = defaultdict(list)
                for c in eq_constraints:
                    if len(c.params_involved) >= 2 and "." in c.params_involved[0]:
                        by_suffix[c.params_involved[0].split(".", 1)[1]].append(c)

                for suffix, clist in by_suffix.items():
                    # Build connected components of equality constraints for this suffix
                    eq_adj: dict[str, set[str]] = defaultdict(set)
                    for c in clist:
                        eq_adj[c.component_a].add(c.component_b)
                        eq_adj[c.component_b].add(c.component_a)
                    visited: set[str] = set()
                    for start in sorted(eq_adj):
                        if start in visited:
                            continue
                        cluster: list[str] = []
                        q = deque([start])
                        visited.add(start)
                        while q:
                            u = q.popleft()
                            cluster.append(u)
                            for v in sorted(eq_adj[u]):
                                if v not in visited:
                                    visited.add(v)
                                    q.append(v)

                        # Check if cluster actually has a mismatch
                        vals = [comp_map[u].parameters[suffix].value for u in cluster if suffix in comp_map[u].parameters]
                        if not vals or (max(vals) - min(vals) <= 0.05):
                            continue

                        # Intersection of legal bounds across cluster
                        lo = max(comp_map[u].parameters[suffix].min_value for u in cluster if suffix in comp_map[u].parameters)
                        hi = min(comp_map[u].parameters[suffix].max_value for u in cluster if suffix in comp_map[u].parameters)

                        # Choose target value: protected value if any, else highest-precedence
                        # (lowest priority int, e.g. priority=1) directive in cluster.
                        protected_vals = [
                            comp_map[u].parameters[suffix].value
                            for u in cluster
                            if suffix in comp_map[u].parameters and comp_map[u].parameters[suffix].protected
                        ]
                        if protected_vals:
                            target = protected_vals[0]
                        else:
                            best_prio = 999
                            best_val = vals[0]
                            for u in cluster:
                                qn = f"{u}.{suffix}"
                                if qn in prio_map and prio_map[qn][0] < best_prio:
                                    best_prio = prio_map[qn][0]
                                    best_val = prio_map[qn][1]
                            target = _clamp(best_val, lo, hi)

                        for u in cluster:
                            if apply_repair_value(u, suffix, target, f"Selective repair: align {suffix} across cut interface"):
                                dirty_in_s.add(u)

            # 3) Repair shaft_bore_clearance constraints in S
            for cf in current_conflicts:
                if cf.conflict_kind != ConflictKind.MATING_CONSTRAINT:
                    continue
                for cid in cf.conflicting_constraints:
                    c = next((x for x in cand.constraints if x.id == cid), None)
                    if c is None or c.kind != "shaft_bore_clearance" or len(c.params_involved) < 2:
                        continue
                    bore_comp, bore_param = c.params_involved[0].split(".", 1)
                    shaft_comp, shaft_param = c.params_involved[1].split(".", 1)
                    if bore_comp not in s_set or shaft_comp not in s_set:
                        continue
                    bore_ps = comp_map[bore_comp].parameters[bore_param]
                    shaft_ps = comp_map[shaft_comp].parameters[shaft_param]
                    nominal_clr = (
                        (c.min_clearance_mm + c.max_clearance_mm) / 2.0
                        if c.max_clearance_mm is not None
                        else c.min_clearance_mm + 0.15
                    )
                    bore_prio = _param_priority(c.params_involved[0], prio_map)
                    shaft_prio = _param_priority(c.params_involved[1], prio_map)

                    if shaft_prio <= bore_prio:
                        desired_bore = shaft_ps.value + nominal_clr
                        if bore_ps.min_value <= desired_bore <= bore_ps.max_value:
                            if apply_repair_value(bore_comp, bore_param, desired_bore, f"Selective repair: restore clearance on {c.id}"):
                                dirty_in_s.add(bore_comp)
                        else:
                            # Clamp bore and adjust shaft to match
                            clamped_bore = _clamp(desired_bore, bore_ps.min_value, bore_ps.max_value)
                            if apply_repair_value(bore_comp, bore_param, clamped_bore, f"Selective repair: clamp bore on {c.id}"):
                                dirty_in_s.add(bore_comp)
                            if apply_repair_value(shaft_comp, shaft_param, clamped_bore - nominal_clr, f"Selective repair: match shaft on {c.id}"):
                                dirty_in_s.add(shaft_comp)
                    else:
                        desired_shaft = bore_ps.value - nominal_clr
                        if apply_repair_value(shaft_comp, shaft_param, desired_shaft, f"Selective repair: restore clearance on {c.id}"):
                            dirty_in_s.add(shaft_comp)

            # 4) Repair 3D B-Rep spatial interference & thermal_clearance violations in S
            spatial_pairs: dict[tuple[str, str], float] = {}
            for cf in current_conflicts:
                if cf.conflict_kind == ConflictKind.BREP_INTERFERENCE and len(cf.conflicting_components) == 2:
                    pa, pb = sorted(cf.conflicting_components)
                    spatial_pairs[(pa, pb)] = max(spatial_pairs.get((pa, pb), 0.0), 2.0)
                elif cf.conflict_kind == ConflictKind.MATING_CONSTRAINT:
                    for cid in cf.conflicting_constraints:
                        c = next((x for x in cand.constraints if x.id == cid), None)
                        if c is not None and c.kind == "thermal_clearance":
                            pa, pb = sorted([c.component_a, c.component_b])
                            spatial_pairs[(pa, pb)] = max(spatial_pairs.get((pa, pb), 0.0), c.min_clearance_mm)

            for (ca, cb), req_gap in spatial_pairs.items():
                if ca not in s_set or cb not in s_set:
                    continue
                comp_a, comp_b = comp_map[ca], comp_map[cb]
                pa_vals = {k: ps.value for k, ps in comp_a.parameters.items()}
                pb_vals = {k: ps.value for k, ps in comp_b.parameters.items()}
                ba = expected_component_bbox(cand.family, ca, pa_vals)
                bb = expected_component_bbox(cand.family, cb, pb_vals)
                gap, axis = bbox_signed_gap(ba, bb)
                needed = (req_gap - gap) + 0.5
                if needed <= 0.0:
                    continue

                # Step 4a: pull back ONLY lower-priority (non-priority-1) colliding offset on this axis;
                # NEVER undo a primary (priority=1) offset directive!
                off_name = _AXIS_OFFSET_CANDIDATES.get(axis)
                if off_name:
                    for cid_curr, comp_curr in ((ca, comp_a), (cb, comp_b)):
                        if (
                            off_name in comp_curr.parameters
                            and not comp_curr.parameters[off_name].protected
                            and _param_priority(f"{cid_curr}.{off_name}", prio_map) > 1
                        ):
                            cur_off = comp_curr.parameters[off_name].value
                            if abs(cur_off) > 1e-4 and apply_repair_value(
                                cid_curr, off_name, 0.0, f"Selective repair: reset lower-priority colliding {off_name}"
                            ):
                                dirty_in_s.add(cid_curr)
                    # Recompute gap after non-primary offset reset
                    pa_vals = {k: ps.value for k, ps in comp_a.parameters.items()}
                    pb_vals = {k: ps.value for k, ps in comp_b.parameters.items()}
                    ba = expected_component_bbox(cand.family, ca, pa_vals)
                    bb = expected_component_bbox(cand.family, cb, pb_vals)
                    gap, axis = bbox_signed_gap(ba, bb)
                    needed = (req_gap - gap) + 0.5
                    if needed <= 0.0:
                        continue

                # Step 4b: NEVER trim away a priority-1 (primary) target dimension!
                # Satisfy priority-1 within tolerance while minimally adjusting ONLY the
                # lower-priority/coupled clearance dimension to resolve B-Rep collision.
                # Note: shrinking a centered box dimension w by Δ reduces each side by Δ/2,
                # so shrinking ONE side to create `needed` clearance requires Δ = 2 * needed.
                total_dim_cut = 2.0 * needed
                dim_a = _find_axis_dim(comp_a, axis)
                dim_b = _find_axis_dim(comp_b, axis)
                prio_a = _param_priority(f"{ca}.{dim_a}" if dim_a else None, prio_map)
                prio_b = _param_priority(f"{cb}.{dim_b}" if dim_b else None, prio_map)

                if dim_a and dim_b:
                    if prio_a == 1 and prio_b > 1:
                        # Strictly protect priority-1 side a; adjust ONLY lower-priority side b!
                        if apply_repair_value(
                            cb,
                            dim_b,
                            comp_b.parameters[dim_b].value - total_dim_cut,
                            f"Selective repair: preserve priority-1 {ca}.{dim_a}, clear {axis}-axis collision via {cb}.{dim_b}",
                        ):
                            dirty_in_s.add(cb)
                    elif prio_b == 1 and prio_a > 1:
                        # Strictly protect priority-1 side b; adjust ONLY lower-priority side a!
                        if apply_repair_value(
                            ca,
                            dim_a,
                            comp_a.parameters[dim_a].value - total_dim_cut,
                            f"Selective repair: preserve priority-1 {cb}.{dim_b}, clear {axis}-axis collision via {ca}.{dim_a}",
                        ):
                            dirty_in_s.add(ca)
                    elif prio_a < prio_b:
                        headroom_b = comp_b.parameters[dim_b].value - comp_b.parameters[dim_b].min_value
                        cut_b_target = min(total_dim_cut, headroom_b)
                        cut_a_target = max(0.0, total_dim_cut - cut_b_target)
                        if cut_b_target > 1e-4 and apply_repair_value(
                            cb, dim_b, comp_b.parameters[dim_b].value - cut_b_target, f"Selective repair: clear {axis}-axis collision with {ca}"
                        ):
                            dirty_in_s.add(cb)
                        if cut_a_target > 1e-4 and apply_repair_value(
                            ca, dim_a, comp_a.parameters[dim_a].value - cut_a_target, f"Selective repair: clear {axis}-axis collision with {cb}"
                        ):
                            dirty_in_s.add(ca)
                    elif prio_b < prio_a:
                        headroom_a = comp_a.parameters[dim_a].value - comp_a.parameters[dim_a].min_value
                        cut_a_target = min(total_dim_cut, headroom_a)
                        cut_b_target = max(0.0, total_dim_cut - cut_a_target)
                        if cut_a_target > 1e-4 and apply_repair_value(
                            ca, dim_a, comp_a.parameters[dim_a].value - cut_a_target, f"Selective repair: clear {axis}-axis collision with {cb}"
                        ):
                            dirty_in_s.add(ca)
                        if cut_b_target > 1e-4 and apply_repair_value(
                            cb, dim_b, comp_b.parameters[dim_b].value - cut_b_target, f"Selective repair: clear {axis}-axis collision with {ca}"
                        ):
                            dirty_in_s.add(cb)
                    else:
                        cut_a_target = total_dim_cut * 0.5
                        cut_b_target = total_dim_cut * 0.5
                        if apply_repair_value(ca, dim_a, comp_a.parameters[dim_a].value - cut_a_target, f"Selective repair: clear {axis}-axis collision with {cb}"):
                            dirty_in_s.add(ca)
                        if apply_repair_value(cb, dim_b, comp_b.parameters[dim_b].value - cut_b_target, f"Selective repair: clear {axis}-axis collision with {ca}"):
                            dirty_in_s.add(cb)
                elif dim_a and prio_a > 1:
                    if apply_repair_value(ca, dim_a, comp_a.parameters[dim_a].value - total_dim_cut, f"Selective repair: clear {axis}-axis collision with {cb}"):
                        dirty_in_s.add(ca)
                elif dim_b and prio_b > 1:
                    if apply_repair_value(cb, dim_b, comp_b.parameters[dim_b].value - total_dim_cut, f"Selective repair: clear {axis}-axis collision with {ca}"):
                        dirty_in_s.add(cb)
                elif dim_a:
                    if apply_repair_value(ca, dim_a, comp_a.parameters[dim_a].value - total_dim_cut, f"Selective repair: clear {axis}-axis collision with {cb}"):
                        dirty_in_s.add(ca)
                elif dim_b and apply_repair_value(
                    cb,
                    dim_b,
                    comp_b.parameters[dim_b].value - total_dim_cut,
                    f"Selective repair: clear {axis}-axis collision with {ca}",
                ):
                    dirty_in_s.add(cb)

            # 5) Repair envelope_fit violations in S (protect priority-1 child dim if container is adjustable)
            for cf in current_conflicts:
                if cf.conflict_kind != ConflictKind.MATING_CONSTRAINT:
                    continue
                for cid in cf.conflicting_constraints:
                    c = next((x for x in cand.constraints if x.id == cid), None)
                    if c is None or c.kind != "envelope_fit":
                        continue
                    child_id = c.component_a
                    container_id = c.component_b
                    if child_id in s_set:
                        child = comp_map[child_id]
                        dim_x = _find_axis_dim(child, "x")
                        if dim_x and _param_priority(f"{child_id}.{dim_x}", prio_map) == 1 and container_id in s_set:
                            container = comp_map[container_id]
                            if (
                                "inner_span_x" in container.parameters
                                and not container.parameters["inner_span_x"].protected
                                and _param_priority(f"{container_id}.inner_span_x", prio_map) > 1
                                and apply_repair_value(
                                    container_id,
                                    "inner_span_x",
                                    container.parameters["inner_span_x"].value + 12.0,
                                    f"Selective repair: expand container for priority-1 envelope fit {c.id}",
                                )
                            ):
                                dirty_in_s.add(container_id)
                                continue
                        if dim_x and apply_repair_value(
                            child_id, dim_x, child.parameters[dim_x].value - 6.0, f"Selective repair: envelope fit {c.id}"
                        ):
                            dirty_in_s.add(child_id)

            # 6) Rebuild ONLY dirty components in S using real OpenCASCADE (V \ S completely untouched!)
            t_occt = time.perf_counter()
            if pool is not None and num_workers > 1 and len(dirty_in_s) >= 2:
                packs = [
                    (cand.family, cid, {k: ps.value for k, ps in comp_map[cid].parameters.items()})
                    for cid in sorted(dirty_in_s)
                ]
                for cid, brep_data, bb in pool.rebuild_components_parallel(num_workers, packs):
                    breps[cid] = brep_data
                    bboxes[cid] = bb
            else:
                for cid in sorted(dirty_in_s):
                    comp = comp_map[cid]
                    pvals = {k: ps.value for k, ps in comp.parameters.items()}
                    solid = build_component_solid(cand.family, cid, pvals)
                    breps[cid] = solid_to_brep_bytes(solid)
                    bboxes[cid] = solid_bbox(solid)
            total_occt_ms += (time.perf_counter() - t_occt) * 1000.0

            # 7) Re-validate and atomically commit merged candidate through public OCC barrier
            # Combine original accepted edits with repair overrides
            merged_edits_by_param: dict[str, ParameterEditOp] = {e.qualified_name: e for e in accepted_edits}
            merged_edits_by_param.update(repair_edits_map)
            all_modified_comps = {e.component for e in merged_edits_by_param.values()} | dirty_in_s

            committed_ok, _report, new_conflicts = occ_manager.validate_and_commit_repaired_state(
                candidate_snapshot=cand,
                modified_components=all_modified_comps,
                candidate_breps=breps,
                candidate_bboxes=bboxes,
                merged_edits=list(merged_edits_by_param.values()),
                proposal_idempotency_keys=proposal_idempotency_keys,
            )

            if committed_ok:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return (
                    RepairOutcome(
                        attempted=True,
                        succeeded=True,
                        minimal_subgraph_components=minimal_s,
                        preserved_components=preserved,
                        repair_edits=list(repair_edits_map.values()),
                        repair_elapsed_ms=round(elapsed_ms, 3),
                        repair_occt_ms=round(total_occt_ms, 3),
                        repair_iterations=iterations,
                        details=f"Repaired {len(minimal_s)}/{len(all_comp_ids)} components in {iterations} round(s), preserved {len(preserved)}",
                    ),
                    True,
                    [],
                )

            # Expand S ONLY if a secondary conflict emerged on an adjacent neighbor
            for cf in new_conflicts:
                for cc in cf.conflicting_components:
                    if cc not in s_set:
                        s_set.add(cc)
                        minimal_s.append(cc)
                        if cc in preserved:
                            preserved.remove(cc)
                        if repair_gov is not None:
                            # Extend repair governor to newly implicated component in S
                            for pname, ps in comp_map[cc].parameters.items():
                                if not ps.protected:
                                    qn = f"{cc}.{pname}"
                                    repair_gov.editable_parameters.add(qn)
                                    repair_gov.scope_policy.allowed_resources.append(
                                        f"/cad/{cand.assembly_id}/{cc}/{pname}"
                                    )
            minimal_s.sort()
            current_conflicts = new_conflicts

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return (
            RepairOutcome(
                attempted=True,
                succeeded=False,
                minimal_subgraph_components=minimal_s,
                preserved_components=preserved,
                repair_edits=list(repair_edits_map.values()),
                repair_elapsed_ms=round(elapsed_ms, 3),
                repair_occt_ms=round(total_occt_ms, 3),
                repair_iterations=iterations,
                details=f"Repair exhausted {self.max_rounds} rounds with {len(current_conflicts)} unresolved conflict(s)",
            ),
            False,
            current_conflicts,
        )
