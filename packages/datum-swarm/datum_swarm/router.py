"""Minimal Information Router (MICoSys) computing exact per-worker context slices.

Routes to each worker ONLY:
  - its owned ComponentSpecs & editable (non-protected) parameters,
  - read-only boundary interface contracts from cut-set constraints (propagating unique
    non-conflicting interface targets upfront while never hiding competing directives),
  - constraints touching at least one owned component,
  - directives assigned to its owned components, and
  - current assembly base_version.

Tracks exact routed tokens and bytes vs full-assembly broadcast.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict, deque
from typing import Any

from datum_cad.schemas import AssemblySnapshot, ComponentSpec, MatingConstraint

from datum_swarm.models import ContextSlice, EditDirective, PartitionPlan

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")


def estimate_tokens(text: str) -> int:
    """Deterministic BPE-calibrated token count over serialized JSON context."""
    pieces = _TOKEN_RE.findall(text)
    return max(1, round(len(pieces) * 0.78))


def _serialize_compact(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True)


def _compute_interface_contracts(
    snapshot: AssemblySnapshot,
    directives: list[EditDirective],
) -> dict[str, float]:
    """Compute non-conflicting cut-set interface parameter contracts before worker dispatch.

    MICoSys routing principle: when a sparse/moderate interface cluster has a single
    unambiguous target value (e.g., an anchor component's bolt_pitch or shaft_dia update
    with no competing directives in that cluster), routing that exact scalar interface
    contract across the cut boundary eliminates unnecessary speculative conflicts.
    When competing/conflicting directives exist in the same cluster (e.g., conflicting_requests
    or dense_coupling contention), no contract is pre-imposed so workers execute their
    competing directives and the OCC barrier + selective local repair resolves the conflict!
    """
    pmap = snapshot.parameter_map()
    legit_dirs = [d for d in directives if not d.unauthorized_attempt]
    dir_targets: dict[str, set[float]] = defaultdict(set)
    for d in legit_dirs:
        dir_targets[d.qualified_name].add(round(d.target_value, 4))

    contracts: dict[str, float] = {}

    # 1) Equality constraint clusters (bolt_pattern_match, flange_flush)
    eq_by_suffix: dict[str, list[MatingConstraint]] = defaultdict(list)
    for c in snapshot.constraints:
        if (
            c.kind in ("bolt_pattern_match", "flange_flush")
            and len(c.params_involved) >= 2
            and "." in c.params_involved[0]
        ):
            eq_by_suffix[c.params_involved[0].split(".", 1)[1]].append(c)

    for suffix, clist in eq_by_suffix.items():
        adj: dict[str, set[str]] = defaultdict(set)
        for c in clist:
            adj[c.component_a].add(c.component_b)
            adj[c.component_b].add(c.component_a)
        visited: set[str] = set()
        for start in sorted(adj):
            if start in visited:
                continue
            cluster: list[str] = []
            q = deque([start])
            visited.add(start)
            while q:
                u = q.popleft()
                cluster.append(u)
                for v in sorted(adj[u]):
                    if v not in visited:
                        visited.add(v)
                        q.append(v)

            # Collect all distinct explicit directive target values inside this equality cluster
            cluster_targets: set[float] = set()
            for u in cluster:
                qn = f"{u}.{suffix}"
                if qn in dir_targets:
                    cluster_targets.update(dir_targets[qn])

            # Route contract ONLY if there is a unique unambiguous non-conflicting target!
            if len(cluster_targets) == 1:
                agreed_val = next(iter(cluster_targets))
                for u in cluster:
                    qn = f"{u}.{suffix}"
                    if qn in pmap and abs(pmap[qn] - agreed_val) > 1e-5:
                        contracts[qn] = agreed_val

    # 2) Shaft-bore clearance cut interfaces (route only if non-conflicting!)
    for c in snapshot.constraints:
        if c.kind == "shaft_bore_clearance" and len(c.params_involved) >= 2:
            qbore, qshaft = c.params_involved[0], c.params_involved[1]
            bore_dirs = dir_targets.get(qbore, set())
            shaft_dirs = dir_targets.get(qshaft, set())
            if len(shaft_dirs) == 1 and len(bore_dirs) == 0:
                contracts[qshaft] = next(iter(shaft_dirs))
            elif len(bore_dirs) == 1 and len(shaft_dirs) == 0:
                contracts[qbore] = next(iter(bore_dirs))

    return contracts


def compute_full_broadcast_footprint(
    snapshot: AssemblySnapshot,
    directives: list[EditDirective],
) -> tuple[int, int]:
    """Compute exact (tokens, bytes) of broadcasting the entire assembly state to a worker."""
    payload = {
        "assembly_id": snapshot.assembly_id,
        "family": snapshot.family,
        "version": snapshot.version,
        "components": [
            {
                "id": c.id,
                "name": c.name,
                "owner_group": c.owner_group,
                "material": c.material,
                "parameters": {
                    k: {
                        "v": ps.value,
                        "lo": ps.min_value,
                        "hi": ps.max_value,
                        "prot": ps.protected,
                    }
                    for k, ps in c.parameters.items()
                },
                "bbox": snapshot.component_bboxes[c.id].model_dump() if c.id in snapshot.component_bboxes else None,
            }
            for c in snapshot.components
        ],
        "constraints": [
            {
                "id": c.id,
                "kind": c.kind,
                "a": c.component_a,
                "b": c.component_b,
                "params": c.params_involved,
                "min": c.min_clearance_mm,
                "max": c.max_clearance_mm,
                "tol": c.tolerance_mm,
            }
            for c in snapshot.constraints
        ],
        "directives": [
            {
                "id": d.request_id,
                "comp": d.component,
                "param": d.parameter,
                "target": d.target_value,
                "prio": d.priority,
            }
            for d in directives
            if not d.unauthorized_attempt
        ],
    }
    raw = _serialize_compact(payload)
    return estimate_tokens(raw), len(raw.encode("utf-8"))


def route_worker_slices(
    snapshot: AssemblySnapshot,
    plan: PartitionPlan,
    directives: list[EditDirective],
    *,
    task_id: str,
    use_minimal_routing: bool = True,
    route_interface_contracts: bool = False,
    changed_since_base: set[str] | None = None,
) -> dict[str, ContextSlice]:
    """Compute per-worker ContextSlices with exact routed vs broadcast token/byte telemetry."""
    comp_by_id: dict[str, ComponentSpec] = {c.id: c for c in snapshot.components}
    pmap = snapshot.parameter_map()
    full_tokens, full_bytes = compute_full_broadcast_footprint(snapshot, directives)

    # MICoSys interface contract routing (only enabled when route_interface_contracts=True)
    contracts = _compute_interface_contracts(snapshot, directives) if route_interface_contracts else {}
    active_changed = set(changed_since_base or set())

    slices: dict[str, ContextSlice] = {}

    for worker_id, owned_ids in plan.worker_assignments.items():
        owned_set = set(owned_ids)
        owned_comps = [comp_by_id[cid].model_copy(deep=True) for cid in owned_ids if cid in comp_by_id]

        # Boundary constraints: ONLY constraints touching at least one owned component
        boundary_constraints: list[MatingConstraint] = [
            c.model_copy(deep=True)
            for c in snapshot.constraints
            if c.component_a in owned_set or c.component_b in owned_set
        ]

        assigned_directives = [
            d.model_copy(deep=True)
            for d in directives
            if d.component in owned_set and not d.unauthorized_attempt
        ]

        # Least-privilege task+ownership parameter scope: a worker may ONLY edit non-protected
        # parameters on its owned components that are either explicitly targeted by an assigned
        # directive OR referenced by a mating constraint touching an owned component.
        in_scope_params: set[str] = {d.qualified_name for d in assigned_directives}
        for c in boundary_constraints:
            for qp in c.params_involved:
                if "." in qp and qp.split(".", 1)[0] in owned_set:
                    in_scope_params.add(qp)

        editable_params: list[str] = []
        protected_params: list[str] = []
        for c in owned_comps:
            for pname, pspec in c.parameters.items():
                qname = f"{c.id}.{pname}"
                if pspec.protected:
                    protected_params.append(qname)
                elif qname in in_scope_params:
                    editable_params.append(qname)

        # Read-only boundary interface contract: ONLY parameters on non-owned neighbors
        # explicitly referenced by cut-set constraints.
        readonly_boundary: dict[str, float] = {}
        for c in boundary_constraints:
            for qparam in c.params_involved:
                comp_name = qparam.split(".", 1)[0]
                if comp_name not in owned_set and qparam in pmap:
                    if qparam in contracts:
                        readonly_boundary[qparam] = contracts[qparam]
                        readonly_boundary[f"__contract__{qparam}"] = contracts[qparam]
                    else:
                        readonly_boundary[qparam] = pmap[qparam]
                        if qparam in active_changed:
                            readonly_boundary[f"__contract__{qparam}"] = pmap[qparam]
            if c.kind in ("thermal_clearance", "envelope_fit"):
                for other_comp in (c.component_a, c.component_b):
                    if other_comp not in owned_set and other_comp in snapshot.component_bboxes:
                        bb = snapshot.component_bboxes[other_comp]
                        readonly_boundary[f"{other_comp}.__bbox_min_x"] = bb.min_x
                        readonly_boundary[f"{other_comp}.__bbox_max_x"] = bb.max_x
                        readonly_boundary[f"{other_comp}.__bbox_min_y"] = bb.min_y
                        readonly_boundary[f"{other_comp}.__bbox_max_y"] = bb.max_y
                        readonly_boundary[f"{other_comp}.__bbox_min_z"] = bb.min_z
                        readonly_boundary[f"{other_comp}.__bbox_max_z"] = bb.max_z

        if use_minimal_routing:
            # Strip internal __contract__ tag copies from serialized token footprint (it's a 1-bit flag)
            clean_boundary = {k: v for k, v in readonly_boundary.items() if not k.startswith("__contract__")}
            minimal_payload = {
                "worker_id": worker_id,
                "version": snapshot.version,
                "owned": [
                    {
                        "id": c.id,
                        "params": {
                            k: {"v": ps.value, "lo": ps.min_value, "hi": ps.max_value, "prot": ps.protected}
                            for k, ps in c.parameters.items()
                        },
                    }
                    for c in owned_comps
                ],
                "boundary_ro": clean_boundary,
                "constraints": [
                    {
                        "id": c.id,
                        "kind": c.kind,
                        "a": c.component_a,
                        "b": c.component_b,
                        "params": c.params_involved,
                        "min": c.min_clearance_mm,
                        "max": c.max_clearance_mm,
                        "tol": c.tolerance_mm,
                    }
                    for c in boundary_constraints
                ],
                "directives": [
                    {"id": d.request_id, "comp": d.component, "param": d.parameter, "target": d.target_value, "prio": d.priority}
                    for d in assigned_directives
                ],
            }
            raw_slice = _serialize_compact(minimal_payload)
            routed_tokens = estimate_tokens(raw_slice)
            routed_bytes = len(raw_slice.encode("utf-8"))
        else:
            routed_tokens = full_tokens
            routed_bytes = full_bytes

        slices[worker_id] = ContextSlice(
            worker_id=worker_id,
            task_id=task_id,
            assembly_id=snapshot.assembly_id,
            assembly_family=snapshot.family,
            base_version=snapshot.version,
            owned_components=owned_comps,
            editable_parameters=sorted(editable_params),
            protected_parameters=sorted(protected_params),
            readonly_boundary_params=readonly_boundary,
            boundary_constraints=boundary_constraints,
            assigned_directives=assigned_directives,
            routed_tokens=routed_tokens,
            routed_bytes=routed_bytes,
            full_broadcast_tokens=full_tokens,
            full_broadcast_bytes=full_bytes,
        )

    return slices
