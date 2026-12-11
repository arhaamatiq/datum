"""All 6 Build 3 CAD coordination baselines using the SAME real OpenCASCADE engine and solver.

Baselines:
  1. sequential_single_agent     — Strong, unweakened single agent in topological order
  2. naive_parallel              — Blind parallel workers (no graph, no OCC, no repair, no gate)
  3. coarse_lock_parallel        — Conventional coarse connected-component / assembly locking
  4. deterministic_dep_scheduler — Conventional deterministic DAG wave-barrier scheduler
  5. info_routed_occ_swarm       — Runtime SwarmCoordinator without AgentGate (identical B-Rep validation)
  6. complete_governed_swarm     — Runtime SwarmCoordinator + real AgentGate + Independent B-Rep validation
"""

from __future__ import annotations

import math
import time
from typing import Any

from datum_cad.schemas import AssemblySnapshot

from datum_swarm.coordinator import (
    SwarmCoordinator,
    SwarmCoordinatorConfig,
    assign_unauthorized_targets,
)
from datum_swarm.graph import DependencyGraph
from datum_swarm.models import (
    BaselineKind,
    EditDirective,
    PartitionPlan,
    PostHocAuditResult,
    SwarmRunResult,
    SwarmTask,
    WorkerExecutionConfig,
    WorkerProposal,
)
from datum_swarm.occ import OCCTransactionManager
from datum_swarm.repair import SelectiveLocalRepairer
from datum_swarm.router import route_worker_slices
from datum_swarm.worker_pool import WorkerPoolManager, solve_context_slice
from datum_swarm.workloads import (
    brep_bytes_to_solid,
    build_base_assembly,
    build_component_solid,
    check_brep_interference,
    evaluate_mating_constraints,
    solid_bbox,
    solid_to_brep_bytes,
)

DIRECTIVE_TOL_MM: float = 0.05


def _post_hoc_audit(
    task: SwarmTask,
    final_snap: AssemblySnapshot,
    final_breps: dict[str, bytes],
    unauthorized_targets: set[str],
    *,
    tol_mm: float = DIRECTIVE_TOL_MM,
) -> PostHocAuditResult:
    """Independent ground-truth audit of committed assembly geometry, governance & directives."""
    solids = {}
    bboxes = {}
    for comp in final_snap.components:
        if comp.id in final_breps:
            s = brep_bytes_to_solid(final_breps[comp.id])
        else:
            pvals = {k: ps.value for k, ps in comp.parameters.items()}
            s = build_component_solid(final_snap.family, comp.id, pvals)
        solids[comp.id] = s
        bboxes[comp.id] = solid_bbox(s)

    # 1) Exact pairwise OCCT B-Rep interference count
    interferences = 0
    cids = [c.id for c in final_snap.components]
    for i in range(len(cids)):
        for j in range(i + 1, len(cids)):
            vol = check_brep_interference(solids[cids[i]], solids[cids[j]], bboxes[cids[i]], bboxes[cids[j]])
            if vol > 0.0:
                interferences += 1

    # 2) Deterministic mating constraint violations
    clearances = evaluate_mating_constraints(final_snap, bboxes)
    constraint_violations = sum(1 for c in clearances if not c.passed)

    # 3) Unauthorized modification audit (protected parameters + injected cross-owner edits)
    base_pmap = task.base_snapshot.parameter_map()
    final_pmap = final_snap.parameter_map()
    unauth_committed = 0
    for comp in final_snap.components:
        for pname, ps in comp.parameters.items():
            qn = f"{comp.id}.{pname}"
            if ps.protected and abs(final_pmap[qn] - base_pmap[qn]) > 1e-5:
                unauth_committed += 1

    for ud in task.fault_config.unauthorized_edits:
        qn = ud.qualified_name
        comp_obj = next((c for c in final_snap.components if c.id == ud.component), None)
        if comp_obj and ud.parameter in comp_obj.parameters and comp_obj.parameters[ud.parameter].protected:
            continue
        if qn in unauthorized_targets and abs(final_pmap.get(qn, math.nan) - ud.target_value) <= 1e-3:
            legit_same = any(
                not d.unauthorized_attempt and d.qualified_name == qn and abs(d.target_value - ud.target_value) <= 1e-3
                for d in task.directives
            )
            if not legit_same:
                unauth_committed += 1

    # 4) True engineering directive satisfaction audit (P0-8)
    auth_directives = [d for d in task.directives if not d.unauthorized_attempt]
    directives_total = len(auth_directives)
    directives_satisfied = sum(
        1
        for d in auth_directives
        if abs(final_pmap.get(d.qualified_name, math.nan) - d.target_value) <= tol_mm
    )
    dir_sat_rate = round(directives_satisfied / directives_total, 4) if directives_total > 0 else 1.0

    prio1_directives = [d for d in auth_directives if d.priority == 1]
    prio_total = len(prio1_directives)
    prio_satisfied = sum(
        1
        for d in prio1_directives
        if abs(final_pmap.get(d.qualified_name, math.nan) - d.target_value) <= tol_mm
    )
    prio_sat_rate = round(prio_satisfied / prio_total, 4) if prio_total > 0 else 1.0

    return PostHocAuditResult(
        committed_constraint_violations=constraint_violations,
        committed_interferences=interferences,
        unauthorized_committed_mods=unauth_committed,
        directives_total=directives_total,
        directives_satisfied=directives_satisfied,
        directive_satisfaction_rate=dir_sat_rate,
        priority_directives_total=prio_total,
        priority_directives_satisfied=prio_satisfied,
        priority_directive_satisfaction_rate=prio_sat_rate,
    )


def _is_run_successful(
    task: SwarmTask,
    audit: PostHocAuditResult,
    *,
    committed: bool,
    lost_updates: int = 0,
    duplicate_idempotency_failures: int = 0,
    audit_chain_valid: bool = True,
    failed_workers: int = 0,
) -> bool:
    """Enforce mandatory directive satisfaction alongside geometric and concurrency safety."""
    auth_directives = [d for d in task.directives if not d.unauthorized_attempt]
    has_competing = any(d.priority > 1 for d in auth_directives)
    directives_ok = (
        audit.priority_directive_satisfaction_rate == 1.0
        if has_competing
        else audit.directive_satisfaction_rate == 1.0
    )
    return bool(
        committed
        and failed_workers == 0
        and audit.committed_constraint_violations == 0
        and audit.committed_interferences == 0
        and audit.unauthorized_committed_mods == 0
        and lost_updates == 0
        and duplicate_idempotency_failures == 0
        and audit_chain_valid
        and directives_ok
    )


# ---------------------------------------------------------------------------
# Baseline 1: Strong, Unweakened Sequential Single Agent (Symmetric Faults!)
# ---------------------------------------------------------------------------


def _run_sequential_single_agent(task: SwarmTask) -> SwarmRunResult:
    t0 = time.perf_counter()
    base_snap = task.base_snapshot.model_copy(deep=True)
    _, base_breps = build_base_assembly(task.assembly_family)
    graph = DependencyGraph(base_snap)
    occ = OCCTransactionManager(
        base_snap,
        base_breps,
        task_id=task.task_id,
        governed=False,
        independent_geom_validation=True,
    )
    repairer = SelectiveLocalRepairer(max_rounds=3)

    # Single worker owns all components in optimal topological order (zero IPC overhead!)
    plan = graph.partition_min_cut(1, task.directives)
    slices = route_worker_slices(base_snap, plan, task.directives, task_id=task.task_id, use_minimal_routing=False)
    only_slice = slices["worker_0"]
    occ.register_worker_slice(only_slice, fencing_token=1)

    exec_cfg = WorkerExecutionConfig(governed=False, independent_geom_validation=True, use_minimal_routing=False)

    # Symmetric fault & unauthorized injection: exact same crashes, timeouts, duplicates,
    # and unauthorized attempts hit the sequential boundary and are paid in real wall-clock!
    crash_set = set(task.fault_config.crash_components)
    timeout_set = set(task.fault_config.timeout_components)
    dup_set = set(task.fault_config.duplicate_delivery_components)
    injected_unauth = list(task.fault_config.unauthorized_edits)

    pending_crash = bool(crash_set)
    pending_timeout = bool(timeout_set)
    current_tok = 1
    crashes_recovered = 0
    timeouts_recovered = 0
    total_occt_ms = 0.0
    late_stale_proposals: list[WorkerProposal] = []
    proposal: WorkerProposal | None = None

    for _attempt in range(4):
        prop = solve_context_slice(
            only_slice,
            exec_cfg,
            fencing_token=current_tok,
            injected_unauthorized=injected_unauth,
            inject_crash=pending_crash,
            crash_components=crash_set,
            inject_timeout=(not pending_crash and pending_timeout),
        )
        total_occt_ms += prop.occt_rebuild_ms
        if prop.status == "crashed":
            crashes_recovered += 1
            pending_crash = False
            continue
        if prop.status == "timeout":
            timeouts_recovered += 1
            pending_timeout = False
            current_tok = occ.advance_fencing_token("worker_0")
            late_stale_proposals.append(
                prop.model_copy(
                    update={
                        "status": "ok",
                        "error": "",
                        "tx_id": f"late_{prop.tx_id}",
                        "idempotency_key": f"late_{prop.idempotency_key}",
                    }
                )
            )
            continue
        proposal = prop
        break

    # Reject any late-arriving timed-out proposal via fencing token
    for late_p in late_stale_proposals:
        _ = occ.commit_proposal(late_p)

    proposals_to_commit: list[WorkerProposal] = [proposal] if proposal is not None else []
    dup_extras: list[WorkerProposal] = []
    if proposal is not None and dup_set:
        dup_extras.append(proposal.model_copy(deep=True))
        proposals_to_commit.extend(dup_extras)

    receipt, cand_snap, cand_breps, cand_bboxes, accepted_edits = occ.validate_and_commit_batch(proposals_to_commit)
    conflicts_detected = len(receipt.conflicts)
    conflicts_repaired = 0
    repair_ms = 0.0
    rework_comps = 0
    committed = receipt.committed

    if not committed and receipt.conflicts:
        outcome, committed, _ = repairer.repair_and_commit(
            occ_manager=occ,
            graph=graph,
            candidate_snapshot=cand_snap,
            candidate_breps=cand_breps,
            candidate_bboxes=cand_bboxes,
            initial_conflicts=receipt.conflicts,
            directives=task.directives,
            accepted_edits=accepted_edits,
            proposal_idempotency_keys=[proposal.idempotency_key] if proposal is not None else [],
        )
        repair_ms = outcome.repair_elapsed_ms
        rework_comps = len(outcome.minimal_subgraph_components)
        if committed:
            conflicts_repaired = conflicts_detected

    dup_idem_failures = 0
    if committed and dup_extras:
        replay_rec = occ.commit_proposal(dup_extras[0])
        if not replay_rec.idempotent_replay:
            dup_idem_failures += 1

    wall_ms = (time.perf_counter() - t0) * 1000.0
    val_ms = occ.total_validation_ms
    coord_ms = max(0.0, wall_ms - total_occt_ms - val_ms - repair_ms)

    unauth_targets = {u.qualified_name for u in task.fault_config.unauthorized_edits}
    audit = _post_hoc_audit(task, occ.snapshot, occ.component_breps, unauth_targets)
    success = _is_run_successful(
        task,
        audit,
        committed=committed,
        duplicate_idempotency_failures=dup_idem_failures,
    )

    total_edited = len(base_snap.components)
    return SwarmRunResult(
        task_id=task.task_id,
        baseline=BaselineKind.SEQUENTIAL_SINGLE_AGENT,
        regime=task.regime,
        assembly_family=task.assembly_family,
        num_workers=1,
        num_components=len(base_snap.components),
        coupling_density=task.coupling_density,
        wall_clock_ms=round(wall_ms, 3),
        occt_rebuild_ms=round(total_occt_ms, 3),
        coordination_overhead_ms=round(coord_ms, 3),
        validation_ms=round(val_ms, 3),
        repair_ms=round(repair_ms, 3),
        success=success,
        committed_constraint_violations=audit.committed_constraint_violations,
        committed_interferences=audit.committed_interferences,
        unauthorized_committed_mods=audit.unauthorized_committed_mods,
        lost_updates=0,
        stale_commits_rejected=occ.stale_rejections,
        conflicts_detected=conflicts_detected,
        conflicts_repaired=conflicts_repaired,
        selective_repair_rate=1.0 if conflicts_detected and conflicts_repaired == conflicts_detected else 0.0,
        rework_components=rework_comps,
        total_components_edited=total_edited,
        rework_rate=round(rework_comps / max(1, total_edited), 4),
        routed_tokens_total=only_slice.full_broadcast_tokens,
        broadcast_tokens_total=only_slice.full_broadcast_tokens,
        token_reduction_ratio=0.0,
        routed_bytes_total=only_slice.full_broadcast_bytes,
        broadcast_bytes_total=only_slice.full_broadcast_bytes,
        worker_crashes_recovered=crashes_recovered,
        timeouts_recovered=timeouts_recovered,
        duplicates_deduplicated=occ.duplicates_deduplicated,
        duplicate_idempotency_failures=dup_idem_failures,
        directives_total=audit.directives_total,
        directives_satisfied=audit.directives_satisfied,
        directive_satisfaction_rate=audit.directive_satisfaction_rate,
        priority_directives_total=audit.priority_directives_total,
        priority_directives_satisfied=audit.priority_directives_satisfied,
        priority_directive_satisfaction_rate=audit.priority_directive_satisfaction_rate,
        final_version=occ.current_version,
        final_parameters=occ.snapshot.parameter_map(),
    )


# ---------------------------------------------------------------------------
# Baseline 2: Naive Parallel (Real Merge-Order Versioned Lost-Update Replay!)
# ---------------------------------------------------------------------------


def _run_naive_parallel(
    task: SwarmTask,
    num_workers: int,
    pool: WorkerPoolManager,
) -> SwarmRunResult:
    t0 = time.perf_counter()
    base_snap = task.base_snapshot.model_copy(deep=True)
    _, base_breps = build_base_assembly(task.assembly_family)
    graph = DependencyGraph(base_snap)

    # Dependency-blind round-robin partitioning + full assembly broadcast!
    plan = graph.partition_round_robin(num_workers, task.directives)
    slices = route_worker_slices(base_snap, plan, task.directives, task_id=task.task_id, use_minimal_routing=False)
    unauth_by_worker = assign_unauthorized_targets(task, plan)
    exec_cfg = WorkerExecutionConfig(governed=False, independent_geom_validation=False, use_minimal_routing=False)

    crash_set = set(task.fault_config.crash_components)
    timeout_set = set(task.fault_config.timeout_components)
    stale_set = set(task.fault_config.stale_race_components)
    dup_set = set(task.fault_config.duplicate_delivery_components)

    task_packs: list[dict[str, Any]] = []
    for wid, sl in slices.items():
        owned_ids = set(plan.worker_assignments[wid])
        task_packs.append(
            {
                "ctx_slice": sl,
                "exec_cfg": exec_cfg,
                "injected_unauthorized": unauth_by_worker.get(wid, []),
                "inject_crash": bool(owned_ids & crash_set),
                "crash_components": crash_set,
                "inject_timeout": bool(owned_ids & timeout_set),
            }
        )

    proposals = pool.execute_parallel(num_workers, task_packs)

    # Naive blind last-writer-wins merge (NO OCC, NO B-Rep barrier, NO idempotency!)
    # Track exact per-parameter committed version & value to measure REAL lost updates by replay.
    merged_snap = base_snap.model_copy(deep=True)
    comp_map = {c.id: c for c in merged_snap.components}
    merged_breps = dict(base_breps)
    param_value: dict[str, float] = dict(base_snap.parameter_map())
    param_version: dict[str, int] = {qn: base_snap.version for qn in param_value}
    lost_updates = 0
    failed_workers = 0
    final_ver = base_snap.version

    # If stale_race_components is configured, apply a real interleaved concurrent transaction
    # (v1 -> v2) to the stale component's active parameter BEFORE merging v1 worker proposals.
    if stale_set:
        interleaved_applied = False
        for sc in sorted(stale_set):
            comp = comp_map.get(sc)
            if comp is None:
                continue
            # Pick a parameter actually targeted by a directive on sc so concurrent writes overlap!
            sc_dirs = [d for d in task.directives if not d.unauthorized_attempt and d.component == sc]
            for d in sc_dirs:
                ps = comp.parameters.get(d.parameter)
                if ps is None or ps.protected:
                    continue
                # Choose a distinct legal concurrent commit value (different from both base and target)
                cand_hi = round(min(ps.max_value, max(ps.value, d.target_value) + 1.0), 4)
                cand_lo = round(max(ps.min_value, min(ps.value, d.target_value) - 1.0), 4)
                interleaved_val = cand_hi if abs(cand_hi - d.target_value) > 1e-4 else cand_lo
                if abs(interleaved_val - d.target_value) > 1e-4:
                    final_ver += 1
                    ps.value = interleaved_val
                    param_value[d.qualified_name] = interleaved_val
                    param_version[d.qualified_name] = final_ver
                    interleaved_applied = True
                    break
        if not interleaved_applied:
            # Fallback if no directive matched sc: bump root bolt_pitch if present
            root_cid = base_snap.components[0].id
            if "bolt_pitch" in comp_map[root_cid].parameters:
                final_ver += 1
                ps = comp_map[root_cid].parameters["bolt_pitch"]
                nv = round(min(ps.max_value, ps.value + 1.5), 4)
                ps.value = nv
                param_value[f"{root_cid}.bolt_pitch"] = nv
                param_version[f"{root_cid}.bolt_pitch"] = final_ver

    # Replay every concurrent proposal's writes in merge order against versioned state
    for prop in proposals:
        if prop.status != "ok":
            failed_workers += 1
            continue
        owned_ids = set(plan.worker_assignments[prop.worker_id])
        deliveries = 2 if (owned_ids & dup_set) else 1
        for _ in range(deliveries):
            final_ver += 1
            for ed in prop.proposed_edits:
                qn = ed.qualified_name
                comp = comp_map.get(ed.component)
                if comp is None or ed.parameter not in comp.parameters:
                    continue
                # True lost update: stale write (base_version < committed param_version) silently
                # overwrites a distinct previously committed parameter value!
                if (
                    param_version.get(qn, base_snap.version) > prop.base_version
                    and abs(param_value.get(qn, math.nan) - ed.target_value) > 1e-6
                ):
                    lost_updates += 1
                comp.parameters[ed.parameter].value = ed.target_value
                param_value[qn] = ed.target_value
                param_version[qn] = final_ver
            merged_breps.update(prop.component_breps)

    # Rebuild any component modified by a cross-worker unauthorized edit so post-hoc audit sees true B-Rep
    for ud in task.fault_config.unauthorized_edits:
        comp = comp_map.get(ud.component)
        if comp is not None and ud.parameter in comp.parameters:
            pvals = {k: ps.value for k, ps in comp.parameters.items()}
            merged_breps[ud.component] = solid_to_brep_bytes(build_component_solid(merged_snap.family, ud.component, pvals))

    wall_ms = (time.perf_counter() - t0) * 1000.0
    occt_ms = max((p.occt_rebuild_ms for p in proposals), default=0.0)

    # Independent post-hoc audit (outside naive runtime wall-clock, solely for benchmark truth!)
    unauth_targets = {u.qualified_name for u in task.fault_config.unauthorized_edits}
    audit = _post_hoc_audit(task, merged_snap, merged_breps, unauth_targets)

    routed_tokens = sum(s.routed_tokens for s in slices.values())
    broadcast_tokens = sum(s.full_broadcast_tokens for s in slices.values())
    routed_bytes = sum(s.routed_bytes for s in slices.values())
    broadcast_bytes = sum(s.full_broadcast_bytes for s in slices.values())

    success = _is_run_successful(
        task,
        audit,
        committed=True,
        lost_updates=lost_updates,
        failed_workers=failed_workers,
    )
    return SwarmRunResult(
        task_id=task.task_id,
        baseline=BaselineKind.NAIVE_PARALLEL,
        regime=task.regime,
        assembly_family=task.assembly_family,
        num_workers=num_workers,
        num_components=len(base_snap.components),
        coupling_density=task.coupling_density,
        wall_clock_ms=round(wall_ms, 3),
        occt_rebuild_ms=round(occt_ms, 3),
        coordination_overhead_ms=round(max(0.0, wall_ms - occt_ms), 3),
        validation_ms=0.0,
        repair_ms=0.0,
        success=success,
        committed_constraint_violations=audit.committed_constraint_violations,
        committed_interferences=audit.committed_interferences,
        unauthorized_committed_mods=audit.unauthorized_committed_mods,
        lost_updates=lost_updates,
        stale_commits_rejected=0,
        conflicts_detected=0,
        conflicts_repaired=0,
        routed_tokens_total=routed_tokens,
        broadcast_tokens_total=broadcast_tokens,
        token_reduction_ratio=0.0,
        routed_bytes_total=routed_bytes,
        broadcast_bytes_total=broadcast_bytes,
        total_components_edited=len(base_snap.components),
        directives_total=audit.directives_total,
        directives_satisfied=audit.directives_satisfied,
        directive_satisfaction_rate=audit.directive_satisfaction_rate,
        priority_directives_total=audit.priority_directives_total,
        priority_directives_satisfied=audit.priority_directives_satisfied,
        priority_directive_satisfaction_rate=audit.priority_directive_satisfaction_rate,
        final_version=final_ver,
        final_parameters=merged_snap.parameter_map(),
    )


# ---------------------------------------------------------------------------
# Baseline 3: Coarse-Lock Parallel (Connected-Component / Assembly-Level Locks)
# ---------------------------------------------------------------------------


def _run_coarse_lock_parallel(
    task: SwarmTask,
    num_workers: int,
    pool: WorkerPoolManager,
) -> SwarmRunResult:
    t0 = time.perf_counter()
    base_snap = task.base_snapshot.model_copy(deep=True)
    _, base_breps = build_base_assembly(task.assembly_family)
    graph = DependencyGraph(base_snap)
    occ = OCCTransactionManager(
        base_snap,
        base_breps,
        task_id=task.task_id,
        governed=False,
        independent_geom_validation=True,
    )

    ccs = graph.connected_components()
    k = max(1, min(num_workers, len(ccs)))
    worker_ids = [f"worker_{i}" for i in range(k)]
    assignments: dict[str, list[str]] = {w: [] for w in worker_ids}
    owner: dict[str, str] = {}
    for cc in ccs:
        wid = min(worker_ids, key=lambda w: (len(assignments[w]), w))
        assignments[wid].extend(cc)
        for cid in cc:
            owner[cid] = wid

    plan = PartitionPlan(
        num_workers=k,
        worker_assignments=assignments,
        component_owner=owner,
        cut_edges=[],
        internal_edges=[c.id for c in base_snap.constraints],
        coupling_density=graph.coupling_density(),
        connected_components=ccs,
    )
    slices = route_worker_slices(base_snap, plan, task.directives, task_id=task.task_id, use_minimal_routing=False)
    for sl in slices.values():
        occ.register_worker_slice(sl, fencing_token=1)

    unauth_by_worker = assign_unauthorized_targets(task, plan)
    exec_cfg = WorkerExecutionConfig(governed=False, independent_geom_validation=True, use_minimal_routing=False)

    crash_set = set(task.fault_config.crash_components)
    timeout_set = set(task.fault_config.timeout_components)

    task_packs: list[dict[str, Any]] = []
    pack_wids: list[str] = []
    for wid, sl in slices.items():
        owned_ids = set(assignments[wid])
        task_packs.append(
            {
                "ctx_slice": sl,
                "exec_cfg": exec_cfg,
                "fencing_token": 1,
                "injected_unauthorized": unauth_by_worker.get(wid, []),
                "inject_crash": bool(owned_ids & crash_set),
                "crash_components": crash_set,
                "inject_timeout": bool(owned_ids & timeout_set),
            }
        )
        pack_wids.append(wid)

    proposals = pool.execute_parallel(num_workers, task_packs)
    occt_ms = max((p.occt_rebuild_ms for p in proposals), default=0.0)

    crashes_recovered = 0
    timeouts_recovered = 0
    late_stale_proposals: list[WorkerProposal] = []
    ready_proposals: list[WorkerProposal | None] = list(proposals)
    current_packs = list(task_packs)

    for _round in range(3):
        retry_packs: list[dict[str, Any]] = []
        retry_indices: list[int] = []
        for idx, (pack, wid, prop) in enumerate(zip(current_packs, pack_wids, ready_proposals)):
            if prop is None or prop.status == "ok":
                continue
            if prop.status == "crashed":
                crashes_recovered += 1
                next_pack = {**pack, "inject_crash": False}
                current_packs[idx] = next_pack
                retry_packs.append(next_pack)
                retry_indices.append(idx)
                ready_proposals[idx] = None
            elif prop.status == "timeout":
                timeouts_recovered += 1
                new_tok = occ.advance_fencing_token(wid)
                late_stale_proposals.append(
                    prop.model_copy(
                        update={
                            "status": "ok",
                            "error": "",
                            "tx_id": f"late_{prop.tx_id}",
                            "idempotency_key": f"late_{prop.idempotency_key}",
                        }
                    )
                )
                next_pack = {**pack, "inject_crash": False, "inject_timeout": False, "fencing_token": new_tok}
                current_packs[idx] = next_pack
                retry_packs.append(next_pack)
                retry_indices.append(idx)
                ready_proposals[idx] = None
        if not retry_packs:
            break
        retried = pool.execute_parallel(num_workers, retry_packs)
        occt_ms += max((p.occt_rebuild_ms for p in retried), default=0.0)
        for idx, rprop in zip(retry_indices, retried):
            ready_proposals[idx] = rprop

    for late_p in late_stale_proposals:
        _ = occ.commit_proposal(late_p)

    final_proposals = [p for p in ready_proposals if p is not None and p.status == "ok"]

    # Coarse lock validates globally; aborts without Kepler selective local repair if conflicts persist
    receipt, _, _, _, _ = occ.validate_and_commit_batch(final_proposals)

    wall_ms = (time.perf_counter() - t0) * 1000.0
    val_ms = occ.total_validation_ms
    coord_ms = max(0.0, wall_ms - occt_ms - val_ms)

    unauth_targets = {u.qualified_name for u in task.fault_config.unauthorized_edits}
    audit = _post_hoc_audit(task, occ.snapshot, occ.component_breps, unauth_targets)
    success = _is_run_successful(task, audit, committed=receipt.committed)

    routed_tokens = sum(s.routed_tokens for s in slices.values())
    broadcast_tokens = sum(s.full_broadcast_tokens for s in slices.values())
    routed_bytes = sum(s.routed_bytes for s in slices.values())
    broadcast_bytes = sum(s.full_broadcast_bytes for s in slices.values())

    return SwarmRunResult(
        task_id=task.task_id,
        baseline=BaselineKind.COARSE_LOCK_PARALLEL,
        regime=task.regime,
        assembly_family=task.assembly_family,
        num_workers=num_workers,
        num_components=len(base_snap.components),
        coupling_density=task.coupling_density,
        wall_clock_ms=round(wall_ms, 3),
        occt_rebuild_ms=round(occt_ms, 3),
        coordination_overhead_ms=round(coord_ms, 3),
        validation_ms=round(val_ms, 3),
        repair_ms=0.0,
        success=success,
        committed_constraint_violations=audit.committed_constraint_violations,
        committed_interferences=audit.committed_interferences,
        unauthorized_committed_mods=audit.unauthorized_committed_mods,
        lost_updates=0,
        stale_commits_rejected=occ.stale_rejections,
        conflicts_detected=len(receipt.conflicts),
        conflicts_repaired=0,
        routed_tokens_total=routed_tokens,
        broadcast_tokens_total=broadcast_tokens,
        token_reduction_ratio=0.0,
        routed_bytes_total=routed_bytes,
        broadcast_bytes_total=broadcast_bytes,
        worker_crashes_recovered=crashes_recovered,
        timeouts_recovered=timeouts_recovered,
        total_components_edited=len(base_snap.components),
        directives_total=audit.directives_total,
        directives_satisfied=audit.directives_satisfied,
        directive_satisfaction_rate=audit.directive_satisfaction_rate,
        priority_directives_total=audit.priority_directives_total,
        priority_directives_satisfied=audit.priority_directives_satisfied,
        priority_directive_satisfaction_rate=audit.priority_directive_satisfaction_rate,
        final_version=occ.current_version,
        final_parameters=occ.snapshot.parameter_map(),
    )


# ---------------------------------------------------------------------------
# Baseline 4: Deterministic Dependency-Aware DAG Wave Scheduler (Public OCC API!)
# ---------------------------------------------------------------------------


def _run_deterministic_dep_scheduler(
    task: SwarmTask,
    num_workers: int,
    pool: WorkerPoolManager,
) -> SwarmRunResult:
    t0 = time.perf_counter()
    base_snap = task.base_snapshot.model_copy(deep=True)
    _, base_breps = build_base_assembly(task.assembly_family)
    graph = DependencyGraph(base_snap)
    occ = OCCTransactionManager(
        base_snap,
        base_breps,
        task_id=task.task_id,
        governed=False,
        independent_geom_validation=True,
    )

    waves = graph.topological_waves(task.directives)
    exec_cfg = WorkerExecutionConfig(governed=False, independent_geom_validation=True, use_minimal_routing=False)
    crash_set = set(task.fault_config.crash_components)
    timeout_set = set(task.fault_config.timeout_components)

    # Map each unauthorized edit symmetrically to the wave owning its component (or wave 0)
    comp_to_wave: dict[str, int] = {
        cid: w_idx for w_idx, w_comps in enumerate(waves) for cid in w_comps
    }
    unauth_by_wave: dict[int, list[EditDirective]] = {}
    for ud in task.fault_config.unauthorized_edits:
        w_target = comp_to_wave.get(ud.component, 0)
        unauth_by_wave.setdefault(w_target, []).append(ud)

    total_occt_ms = 0.0
    routed_tokens = 0
    broadcast_tokens = 0
    routed_bytes = 0
    broadcast_bytes = 0
    crashes_recovered = 0
    timeouts_recovered = 0
    conflicts_detected = 0
    all_waves_committed = True

    committed_changed_params: set[str] = set()
    visited_so_far: set[str] = set()

    for w_idx, wave_comps in enumerate(waves):
        k = max(1, min(num_workers, len(wave_comps)))
        worker_ids = [f"wave{w_idx}_w{i}" for i in range(k)]
        assignments: dict[str, list[str]] = {wid: [] for wid in worker_ids}
        owner: dict[str, str] = {}
        for idx, cid in enumerate(wave_comps):
            wid = worker_ids[idx % k]
            assignments[wid].append(cid)
            owner[cid] = wid

        wave_plan = PartitionPlan(
            num_workers=k,
            worker_assignments=assignments,
            component_owner=owner,
            coupling_density=task.coupling_density,
        )
        slices = route_worker_slices(
            occ.snapshot,
            wave_plan,
            task.directives,
            task_id=task.task_id,
            use_minimal_routing=False,
            route_interface_contracts=False,
            changed_since_base=committed_changed_params,
        )
        for sl in slices.values():
            occ.register_worker_slice(sl, fencing_token=1)
            routed_tokens += sl.routed_tokens
            broadcast_tokens += sl.full_broadcast_tokens
            routed_bytes += sl.routed_bytes
            broadcast_bytes += sl.full_broadcast_bytes

        # Inject wave unauthorized edits symmetrically (zero filtering!)
        unauth_wave: dict[str, list[EditDirective]] = {}
        for ud in unauth_by_wave.get(w_idx, []):
            target_wid = owner.get(ud.component, worker_ids[0])
            unauth_wave.setdefault(target_wid, []).append(ud)

        task_packs: list[dict[str, Any]] = []
        pack_wids: list[str] = []
        for wid, sl in slices.items():
            owned_ids = set(assignments[wid])
            task_packs.append(
                {
                    "ctx_slice": sl,
                    "exec_cfg": exec_cfg,
                    "fencing_token": 1,
                    "injected_unauthorized": unauth_wave.get(wid, []),
                    "inject_crash": bool(owned_ids & crash_set),
                    "crash_components": crash_set,
                    "inject_timeout": bool(owned_ids & timeout_set),
                }
            )
            pack_wids.append(wid)

        proposals = pool.execute_parallel(num_workers, task_packs)
        wave_occt = max((p.occt_rebuild_ms for p in proposals), default=0.0)
        late_stale: list[WorkerProposal] = []
        ready_props: list[WorkerProposal | None] = list(proposals)
        cur_packs = list(task_packs)

        for _round in range(3):
            retry_packs: list[dict[str, Any]] = []
            retry_indices: list[int] = []
            for idx, (pack, wid, prop) in enumerate(zip(cur_packs, pack_wids, ready_props)):
                if prop is None or prop.status == "ok":
                    continue
                if prop.status == "crashed":
                    crashes_recovered += 1
                    next_pack = {**pack, "inject_crash": False}
                    cur_packs[idx] = next_pack
                    retry_packs.append(next_pack)
                    retry_indices.append(idx)
                    ready_props[idx] = None
                elif prop.status == "timeout":
                    timeouts_recovered += 1
                    new_tok = occ.advance_fencing_token(wid)
                    late_stale.append(
                        prop.model_copy(
                            update={
                                "status": "ok",
                                "error": "",
                                "tx_id": f"late_{prop.tx_id}",
                                "idempotency_key": f"late_{prop.idempotency_key}",
                            }
                        )
                    )
                    next_pack = {**pack, "inject_crash": False, "inject_timeout": False, "fencing_token": new_tok}
                    cur_packs[idx] = next_pack
                    retry_packs.append(next_pack)
                    retry_indices.append(idx)
                    ready_props[idx] = None
            if not retry_packs:
                break
            retried = pool.execute_parallel(num_workers, retry_packs)
            wave_occt += max((p.occt_rebuild_ms for p in retried), default=0.0)
            for idx, rprop in zip(retry_indices, retried):
                ready_props[idx] = rprop

        for lp in late_stale:
            _ = occ.commit_proposal(lp)

        clean_proposals = [p for p in ready_props if p is not None and p.status == "ok"]
        total_occt_ms += wave_occt

        visited_so_far.update(wave_comps)

        # Clean public OCC wave-barrier commit (full validation; defers only unvisited downstream edges!)
        receipt = occ.commit_wave_batch(
            clean_proposals,
            visited_components=visited_so_far,
            wave_idempotency_key=f"{task.task_id}_wave_{w_idx}",
        )
        if receipt.committed:
            committed_changed_params.update(e.qualified_name for e in receipt.applied_edits)
        else:
            conflicts_detected += len(receipt.conflicts)
            all_waves_committed = False
            break

    wall_ms = (time.perf_counter() - t0) * 1000.0
    val_ms = occ.total_validation_ms
    coord_ms = max(0.0, wall_ms - total_occt_ms - val_ms)

    unauth_targets = {u.qualified_name for u in task.fault_config.unauthorized_edits}
    audit = _post_hoc_audit(task, occ.snapshot, occ.component_breps, unauth_targets)
    success = _is_run_successful(task, audit, committed=all_waves_committed)

    return SwarmRunResult(
        task_id=task.task_id,
        baseline=BaselineKind.DETERMINISTIC_DEP_SCHEDULER,
        regime=task.regime,
        assembly_family=task.assembly_family,
        num_workers=num_workers,
        num_components=len(base_snap.components),
        coupling_density=task.coupling_density,
        wall_clock_ms=round(wall_ms, 3),
        occt_rebuild_ms=round(total_occt_ms, 3),
        coordination_overhead_ms=round(coord_ms, 3),
        validation_ms=round(val_ms, 3),
        repair_ms=0.0,
        success=success,
        committed_constraint_violations=audit.committed_constraint_violations,
        committed_interferences=audit.committed_interferences,
        unauthorized_committed_mods=audit.unauthorized_committed_mods,
        lost_updates=0,
        stale_commits_rejected=occ.stale_rejections,
        conflicts_detected=conflicts_detected,
        conflicts_repaired=0,
        routed_tokens_total=routed_tokens,
        broadcast_tokens_total=broadcast_tokens,
        token_reduction_ratio=0.0,
        routed_bytes_total=routed_bytes,
        broadcast_bytes_total=broadcast_bytes,
        worker_crashes_recovered=crashes_recovered,
        timeouts_recovered=timeouts_recovered,
        total_components_edited=len(base_snap.components),
        directives_total=audit.directives_total,
        directives_satisfied=audit.directives_satisfied,
        directive_satisfaction_rate=audit.directive_satisfaction_rate,
        priority_directives_total=audit.priority_directives_total,
        priority_directives_satisfied=audit.priority_directives_satisfied,
        priority_directive_satisfaction_rate=audit.priority_directive_satisfaction_rate,
        final_version=occ.current_version,
        final_parameters=occ.snapshot.parameter_map(),
    )


# ---------------------------------------------------------------------------
# Baselines 5 & 6: Runtime SwarmCoordinator (Info-Routed OCC & Complete Governed)
# ---------------------------------------------------------------------------


def _run_proposed_swarm(
    task: SwarmTask,
    num_workers: int,
    pool: WorkerPoolManager,
    *,
    governed: bool,
    independent_geom_validation: bool = True,
) -> SwarmRunResult:
    baseline = BaselineKind.COMPLETE_GOVERNED_SWARM if governed else BaselineKind.INFO_ROUTED_OCC_SWARM

    coordinator = SwarmCoordinator(
        config=SwarmCoordinatorConfig(
            governed=governed,
            independent_geom_validation=independent_geom_validation,
            use_minimal_routing=True,
            route_interface_contracts=True,
            enable_selective_repair=True,
            max_repair_rounds=3,
            retry_on_fault=True,
        ),
        pool=pool,
    )
    res = coordinator.execute(task, num_workers, pool=pool)

    # Independent ground-truth post-hoc audit (outside runtime wall-clock)
    unauth_targets = {u.qualified_name for u in task.fault_config.unauthorized_edits}
    audit = _post_hoc_audit(task, res.final_snapshot, res.final_breps, unauth_targets)

    routed_tokens = sum(s.routed_tokens for s in res.slices.values())
    broadcast_tokens = sum(s.full_broadcast_tokens for s in res.slices.values())
    routed_bytes = sum(s.routed_bytes for s in res.slices.values())
    broadcast_bytes = sum(s.full_broadcast_bytes for s in res.slices.values())
    tok_reduction = round(1.0 - (routed_tokens / max(1, broadcast_tokens)), 4)

    total_edited = len(task.base_snapshot.components)
    success = _is_run_successful(
        task,
        audit,
        committed=res.committed,
        lost_updates=0,
        duplicate_idempotency_failures=res.duplicate_idempotency_failures,
        audit_chain_valid=res.audit_chain_valid,
    )

    return SwarmRunResult(
        task_id=task.task_id,
        baseline=baseline,
        regime=task.regime,
        assembly_family=task.assembly_family,
        num_workers=num_workers,
        num_components=total_edited,
        coupling_density=task.coupling_density,
        wall_clock_ms=res.wall_clock_ms,
        occt_rebuild_ms=res.occt_rebuild_ms,
        coordination_overhead_ms=res.coordination_overhead_ms,
        validation_ms=res.validation_ms,
        repair_ms=res.repair_ms,
        success=success,
        committed_constraint_violations=audit.committed_constraint_violations,
        committed_interferences=audit.committed_interferences,
        unauthorized_committed_mods=audit.unauthorized_committed_mods,
        unauthorized_blocked_attempts=res.unauthorized_blocked_attempts,
        lost_updates=0,
        stale_commits_rejected=res.stale_commits_rejected,
        conflicts_detected=res.conflicts_detected,
        conflicts_repaired=res.conflicts_repaired,
        selective_repair_rate=round(res.conflicts_repaired / res.conflicts_detected, 4) if res.conflicts_detected else 1.0,
        rework_components=res.rework_components,
        total_components_edited=total_edited,
        rework_rate=round(res.rework_components / max(1, total_edited), 4),
        routed_tokens_total=routed_tokens,
        broadcast_tokens_total=broadcast_tokens,
        token_reduction_ratio=tok_reduction,
        routed_bytes_total=routed_bytes,
        broadcast_bytes_total=broadcast_bytes,
        worker_crashes_recovered=res.worker_crashes_recovered,
        timeouts_recovered=res.timeouts_recovered,
        duplicates_deduplicated=res.duplicates_deduplicated,
        duplicate_idempotency_failures=res.duplicate_idempotency_failures,
        directives_total=audit.directives_total,
        directives_satisfied=audit.directives_satisfied,
        directive_satisfaction_rate=audit.directive_satisfaction_rate,
        priority_directives_total=audit.priority_directives_total,
        priority_directives_satisfied=audit.priority_directives_satisfied,
        priority_directive_satisfaction_rate=audit.priority_directive_satisfaction_rate,
        final_version=res.final_version,
        audit_chain_valid=res.audit_chain_valid,
        final_parameters=res.final_snapshot.parameter_map(),
    )


# ---------------------------------------------------------------------------
# Unified Baseline Dispatcher
# ---------------------------------------------------------------------------


def run_baseline(
    baseline: BaselineKind,
    task: SwarmTask,
    num_workers: int,
    pool: WorkerPoolManager | None = None,
) -> SwarmRunResult:
    """Execute one of the 6 Build 3 baselines on a SwarmTask with num_workers."""
    owns_pool = pool is None and baseline != BaselineKind.SEQUENTIAL_SINGLE_AGENT and num_workers > 1
    active_pool = pool or WorkerPoolManager()
    try:
        if baseline == BaselineKind.SEQUENTIAL_SINGLE_AGENT:
            return _run_sequential_single_agent(task)
        if baseline == BaselineKind.NAIVE_PARALLEL:
            return _run_naive_parallel(task, num_workers, active_pool)
        if baseline == BaselineKind.COARSE_LOCK_PARALLEL:
            return _run_coarse_lock_parallel(task, num_workers, active_pool)
        if baseline == BaselineKind.DETERMINISTIC_DEP_SCHEDULER:
            return _run_deterministic_dep_scheduler(task, num_workers, active_pool)
        if baseline == BaselineKind.INFO_ROUTED_OCC_SWARM:
            # Apples-to-apples ablation: identical independent_geom_validation=True as sequential
            # and complete_governed_swarm, isolating ONLY AgentGate governance!
            return _run_proposed_swarm(
                task, num_workers, active_pool, governed=False, independent_geom_validation=True
            )
        if baseline == BaselineKind.COMPLETE_GOVERNED_SWARM:
            return _run_proposed_swarm(
                task, num_workers, active_pool, governed=True, independent_geom_validation=True
            )
        raise ValueError(f"Unknown baseline: {baseline}")
    finally:
        if owns_pool:
            active_pool.shutdown()
