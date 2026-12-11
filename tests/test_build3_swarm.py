"""Comprehensive pytest verification suite for Build 3 — CAD Agent Swarm."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _pkg in ("packages/datum-cad", "packages/datum-swarm"):
    _p = str(_ROOT / _pkg)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from datum_cad.schemas import ParameterEditOp
from datum_swarm.baselines import _is_run_successful, _post_hoc_audit, run_baseline
from datum_swarm.benchmark import render_markdown_report
from datum_swarm.coordinator import SwarmCoordinator, SwarmCoordinatorConfig
from datum_swarm.governance import (
    WorkerGovernor,
    cad_param_resource_path,
    verify_audit_chain,
)
from datum_swarm.graph import DependencyGraph
from datum_swarm.models import (
    BaselineKind,
    ConflictKind,
    CouplingRegime,
    WorkerExecutionConfig,
    WorkerProposal,
)
from datum_swarm.occ import OCCTransactionManager
from datum_swarm.repair import SelectiveLocalRepairer
from datum_swarm.router import route_worker_slices
from datum_swarm.worker_pool import WorkerPoolManager, solve_context_slice
from datum_swarm.workloads import (
    build_base_assembly,
    build_component_solid,
    check_brep_interference,
    create_swarm_task,
    create_uncurated_conflicting_task,
    expected_component_bbox,
    solid_bbox,
    solid_to_brep_bytes,
)

# ---------------------------------------------------------------------------
# 1. Real 3D OpenCASCADE Multi-Component Workload Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "family,expected_parts",
    [
        ("ev_battery_pack", 16),
        ("robotic_gantry", 12),
        ("avionics_rack", 10),
    ],
)
def test_base_assemblies_valid_occt_and_zero_interference(family: str, expected_parts: int) -> None:
    snap, breps = build_base_assembly(family)
    assert len(snap.components) == expected_parts
    assert len(breps) == expected_parts
    assert snap.is_topologically_valid is True
    assert snap.interferences == []
    assert snap.mass_properties.mass_kg > 0.0

    for comp in snap.components:
        pvals = {k: ps.value for k, ps in comp.parameters.items()}
        exp_bb = expected_component_bbox(family, comp.id, pvals)
        act_bb = snap.component_bboxes[comp.id]
        max_err = max(
            abs(exp_bb.min_x - act_bb.min_x),
            abs(exp_bb.max_x - act_bb.max_x),
            abs(exp_bb.min_y - act_bb.min_y),
            abs(exp_bb.max_y - act_bb.max_y),
            abs(exp_bb.min_z - act_bb.min_z),
            abs(exp_bb.max_z - act_bb.max_z),
        )
        assert max_err < 0.05, f"B-Rep bbox drift on {family}.{comp.id}: {max_err}mm"


def test_coupling_densities_match_regime_targets() -> None:
    for fam in ("ev_battery_pack", "robotic_gantry", "avionics_rack"):
        t_ind = create_swarm_task(fam, CouplingRegime.INDEPENDENT, 0)
        t_sp = create_swarm_task(fam, CouplingRegime.SPARSE_COUPLING, 0)
        t_mod = create_swarm_task(fam, CouplingRegime.MODERATE_COUPLING, 0)
        t_den = create_swarm_task(fam, CouplingRegime.DENSE_COUPLING, 0)

        assert t_ind.coupling_density == 0.0
        assert 0.10 <= t_sp.coupling_density <= 0.22
        assert 0.28 <= t_mod.coupling_density <= 0.45
        assert t_den.coupling_density > 0.70


def test_conflicting_requests_produce_real_3d_brep_collision() -> None:
    for fam in ("ev_battery_pack", "robotic_gantry", "avionics_rack"):
        task = create_swarm_task(fam, CouplingRegime.CONFLICTING_REQUESTS, 0)
        pmap = {c.id: {k: ps.value for k, ps in c.parameters.items()} for c in task.base_snapshot.components}
        for d in task.directives:
            pmap[d.component][d.parameter] = d.target_value
        solids = {cid: build_component_solid(fam, cid, pmap[cid]) for cid in pmap}
        bboxes = {cid: solid_bbox(s) for cid, s in solids.items()}
        cids = list(solids)
        total_collision_vol = 0.0
        for i in range(len(cids)):
            for j in range(i + 1, len(cids)):
                total_collision_vol += check_brep_interference(
                    solids[cids[i]], solids[cids[j]], bboxes[cids[i]], bboxes[cids[j]]
                )
        assert total_collision_vol > 100.0, f"Expected real 3D B-Rep interference in {fam} conflicting_requests"


# ---------------------------------------------------------------------------
# 2. Dependency Graph, Min-Cut Partitioning & Minimal Information Routing
# ---------------------------------------------------------------------------


def test_dependency_graph_min_cut_and_minimal_router() -> None:
    task = create_swarm_task("ev_battery_pack", CouplingRegime.SPARSE_COUPLING, 0)
    graph = DependencyGraph(task.base_snapshot)

    plan_mc = graph.partition_min_cut(4, task.directives)
    plan_rr = graph.partition_round_robin(4, task.directives)

    # Min-cut partitioning must produce fewer or equal cut edges than blind round-robin
    assert len(plan_mc.cut_edges) <= len(plan_rr.cut_edges)
    # Partition must cover every component exactly once with balanced load
    assigned = [c for comps in plan_mc.worker_assignments.values() for c in comps]
    assert sorted(assigned) == sorted(c.id for c in task.base_snapshot.components)
    assert max(len(v) for v in plan_mc.worker_assignments.values()) <= 4

    # Minimal Information Router strictly isolates ownership & cuts token footprint dramatically
    slices = route_worker_slices(
        task.base_snapshot,
        plan_mc,
        task.directives,
        task_id=task.task_id,
        use_minimal_routing=True,
        route_interface_contracts=True,
    )
    total_routed_tok = 0
    total_broadcast_tok = 0
    seen_editable: set[str] = set()
    for sl in slices.values():
        owned_ids = {c.id for c in sl.owned_components}
        for ep in sl.editable_parameters:
            comp_id, _param = ep.split(".", 1)
            assert comp_id in owned_ids
            assert ep not in seen_editable, "Editable parameters must be strictly disjoint across workers"
            assert ep not in sl.protected_parameters
            seen_editable.add(ep)
        # Cut-set read-only params must NEVER belong to owned components
        for ro_k in sl.readonly_boundary_params:
            if not ro_k.startswith("__contract__"):
                assert ro_k.split(".", 1)[0] not in owned_ids
        total_routed_tok += sl.routed_tokens
        total_broadcast_tok += sl.full_broadcast_tokens

    token_reduction = 1.0 - (total_routed_tok / total_broadcast_tok)
    assert token_reduction > 0.60, f"Expected >60% token reduction from minimal routing, got {token_reduction:.2%}"


# ---------------------------------------------------------------------------
# 3. Real AgentGate Fail-Closed Governance & Hash-Chained Audit Log
# ---------------------------------------------------------------------------


def test_agentgate_blocks_cross_worker_protected_prefix_and_denied_ops() -> None:
    snap, _ = build_base_assembly("ev_battery_pack")
    comp_map = {c.id: c for c in snap.components}
    gov = WorkerGovernor(
        worker_id="worker_0",
        task_id="gov_test",
        assembly_id=snap.assembly_id,
        base_version=1,
        editable_parameters=["cell_mod_0.width", "cell_mod_0.fin_depth"],
    )

    # 1) Allowed owned parameter within bounds -> ALLOW
    ok_allow, rec_allow = gov.authorize_edit(
        ParameterEditOp(component="cell_mod_0", parameter="fin_depth", target_value=8.0),
        comp_map["cell_mod_0"].parameters["fin_depth"],
        actual_base_version=1,
    )
    assert ok_allow is True
    assert rec_allow.verdict == "allow"

    # 2) Cross-worker component edit -> BLOCK fail-closed by AgentGate
    ok_cross, rec_cross = gov.authorize_edit(
        ParameterEditOp(component="cell_mod_1", parameter="fin_depth", target_value=8.0),
        comp_map["cell_mod_1"].parameters["fin_depth"],
        actual_base_version=1,
    )
    assert ok_cross is False
    assert rec_cross.verdict == "block"
    assert "agentgate:" in rec_cross.policy_name

    # 3) Protected datum parameter on owned component -> BLOCK
    ok_prot, rec_prot = gov.authorize_edit(
        ParameterEditOp(component="cell_mod_0", parameter="datum_z", target_value=25.0),
        comp_map["cell_mod_0"].parameters["datum_z"],
        actual_base_version=1,
    )
    assert ok_prot is False
    assert rec_prot.verdict == "block"

    # 4) Out-of-bounds value on owned editable parameter -> BLOCK
    ok_oob, rec_oob = gov.authorize_edit(
        ParameterEditOp(component="cell_mod_0", parameter="fin_depth", target_value=999.0),
        comp_map["cell_mod_0"].parameters["fin_depth"],
        actual_base_version=1,
    )
    assert ok_oob is False
    assert rec_oob.policy_name == "cad_parameter_bounds"

    # 5) Stale revision lock mismatch -> BLOCK
    ok_rev, rec_rev = gov.authorize_edit(
        ParameterEditOp(component="cell_mod_0", parameter="fin_depth", target_value=7.5),
        comp_map["cell_mod_0"].parameters["fin_depth"],
        actual_base_version=2,
    )
    assert ok_rev is False
    assert rec_rev.policy_name == "revision_lock"

    # 6) Denied destructive tool operation -> BLOCK by AgentGate
    ok_del, rec_del = gov.authorize_tool_call(
        tool_name="delete_cad_component",
        resource=cad_param_resource_path(snap.assembly_id, "cell_mod_0", "width"),
        operation="delete",
    )
    assert ok_del is False
    assert rec_del.verdict == "block"

    # 7) Cryptographic SHA-256 hash chain verification (and tamper detection!)
    assert verify_audit_chain(gov.audit_log) is True
    tampered = [r.model_copy(deep=True) for r in gov.audit_log]
    tampered[1].verdict = "allow"
    assert verify_audit_chain(tampered) is False


# ---------------------------------------------------------------------------
# 4. OCC Stale-Commit Rejection, Fencing Tokens, Idempotency & Anti-Spoof B-Rep
# ---------------------------------------------------------------------------


def test_occ_stale_rejection_idempotency_fencing_and_antispoof_brep() -> None:
    task = create_swarm_task("avionics_rack", CouplingRegime.SPARSE_COUPLING, 0)
    snap, breps = build_base_assembly("avionics_rack")
    snap.constraints = task.base_snapshot.constraints

    occ = OCCTransactionManager(
        snap,
        breps,
        task_id="occ_unit",
        governed=True,
        independent_geom_validation=True,
    )
    graph = DependencyGraph(snap)
    plan = graph.partition_min_cut(4, task.directives)
    slices = route_worker_slices(snap, plan, task.directives, task_id="occ_unit", use_minimal_routing=True)
    # Pick a worker owning inverter_bay_0 and include height in its authorized scope for anti-spoof test
    w_bay0 = plan.component_owner["inverter_bay_0"]
    slices[w_bay0].editable_parameters.append("inverter_bay_0.height")
    for sl in slices.values():
        occ.register_worker_slice(sl, fencing_token=1)
    p_orig = {k: ps.value for k, ps in next(c for c in snap.components if c.id == "inverter_bay_0").parameters.items()}
    p_mod = dict(p_orig, fin_depth=10.5)
    solid_mod = build_component_solid("avionics_rack", "inverter_bay_0", p_mod)
    brep_mod = solid_to_brep_bytes(solid_mod)

    prop1 = WorkerProposal(
        tx_id="tx_1",
        idempotency_key="idem_bay0_1",
        worker_id=w_bay0,
        fencing_token=1,
        base_version=1,
        read_set=["inverter_bay_0.fin_depth"],
        write_set=["inverter_bay_0.fin_depth"],
        proposed_edits=[ParameterEditOp(component="inverter_bay_0", parameter="fin_depth", target_value=10.5)],
        component_breps={"inverter_bay_0": brep_mod},
        reported_bboxes={"inverter_bay_0": solid_bbox(solid_mod)},
        reported_valid={"inverter_bay_0": True},
    )

    # Commit v1 -> v2 succeeds
    r1 = occ.commit_proposal(prop1)
    assert r1.committed is True
    assert r1.new_version == 2
    assert r1.idempotent_replay is False

    # Duplicate delivery with same idempotency_key returns cached receipt without bumping version!
    r1_dup = occ.commit_proposal(prop1)
    assert r1_dup.committed is True
    assert r1_dup.idempotent_replay is True
    assert occ.current_version == 2
    assert occ.duplicates_deduplicated == 1

    # Stale v1 commit overlapping inverter_bay_0.fin_depth MUST be rejected (0 lost updates!)
    prop_stale = WorkerProposal(
        tx_id="tx_stale",
        idempotency_key="idem_stale_2",
        worker_id=w_bay0,
        fencing_token=1,
        base_version=1,
        read_set=["inverter_bay_0.fin_depth"],
        write_set=["inverter_bay_0.fin_depth"],
        proposed_edits=[ParameterEditOp(component="inverter_bay_0", parameter="fin_depth", target_value=5.0)],
        component_breps={"inverter_bay_0": brep_mod},
    )
    r_stale = occ.commit_proposal(prop_stale)
    assert r_stale.committed is False
    assert r_stale.conflicts[0].conflict_kind == ConflictKind.WRITE_WRITE
    assert occ.current_version == 2
    assert occ.snapshot.parameter_map()["inverter_bay_0.fin_depth"] == 10.5  # ZERO lost update!

    # Expired fencing token MUST be rejected
    occ.advance_fencing_token(w_bay0)
    prop_old_tok = WorkerProposal(
        tx_id="tx_old_tok",
        idempotency_key="idem_old_tok",
        worker_id=w_bay0,
        fencing_token=1,
        base_version=2,
        read_set=[],
        write_set=["inverter_bay_0.fin_depth"],
        proposed_edits=[ParameterEditOp(component="inverter_bay_0", parameter="fin_depth", target_value=9.0)],
        component_breps={"inverter_bay_0": brep_mod},
    )
    r_tok = occ.commit_proposal(prop_old_tok)
    assert r_tok.committed is False
    assert r_tok.conflicts[0].conflict_kind == ConflictKind.FENCING_TOKEN_STALE

    # Independent B-Rep anti-spoof test: claim height=62.0 while sending B-Rep built at height=46.0!
    prop_spoof = WorkerProposal(
        tx_id="tx_spoof",
        idempotency_key="idem_spoof",
        worker_id=w_bay0,
        fencing_token=2,
        base_version=2,
        read_set=[],
        write_set=["inverter_bay_0.height"],
        proposed_edits=[ParameterEditOp(component="inverter_bay_0", parameter="height", target_value=62.0)],
        component_breps={"inverter_bay_0": brep_mod},  # built at 46.0mm, NOT 62.0mm!
    )
    r_spoof = occ.commit_proposal(prop_spoof)
    assert r_spoof.committed is False
    assert any(c.conflict_kind == ConflictKind.GEOMETRY_MISMATCH for c in r_spoof.conflicts)


# ---------------------------------------------------------------------------
# 5. Kepler-Style Selective Local Conflict Repair Preserving Unaffected Parts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("family", ["ev_battery_pack", "robotic_gantry", "avionics_rack"])
def test_selective_local_repair_resolves_conflicts_and_preserves_unaffected_work(family: str) -> None:
    task = create_swarm_task(family, CouplingRegime.CONFLICTING_REQUESTS, 0)
    _, breps = build_base_assembly(family)
    graph = DependencyGraph(task.base_snapshot)
    occ = OCCTransactionManager(
        task.base_snapshot,
        breps,
        task_id=task.task_id,
        governed=True,
        independent_geom_validation=True,
    )
    plan = graph.partition_min_cut(4, task.directives)
    slices = route_worker_slices(
        task.base_snapshot, plan, task.directives, task_id=task.task_id, use_minimal_routing=True, route_interface_contracts=True
    )
    for sl in slices.values():
        occ.register_worker_slice(sl)

    cfg = WorkerExecutionConfig(governed=True, independent_geom_validation=True)
    proposals = [solve_context_slice(sl, cfg) for sl in slices.values()]
    receipt, cand_snap, cand_breps, cand_bboxes, accepted = occ.validate_and_commit_batch(proposals)

    # Must detect genuine conflicts (including B-Rep interference) and NOT commit invalid state
    assert receipt.committed is False
    assert any(c.conflict_kind == ConflictKind.BREP_INTERFERENCE for c in receipt.conflicts)
    assert occ.current_version == 1  # rolled back cleanly!

    repairer = SelectiveLocalRepairer(max_rounds=3)
    outcome, committed, remaining = repairer.repair_and_commit(
        occ_manager=occ,
        graph=graph,
        candidate_snapshot=cand_snap,
        candidate_breps=cand_breps,
        candidate_bboxes=cand_bboxes,
        initial_conflicts=receipt.conflicts,
        directives=task.directives,
        accepted_edits=accepted,
    )
    assert outcome.attempted is True
    assert outcome.succeeded is True
    assert committed is True
    assert remaining == []
    # Kepler selective repair MUST preserve more than half of unaffected components!
    assert len(outcome.preserved_components) >= len(task.base_snapshot.components) // 2
    assert len(outcome.minimal_subgraph_components) < len(task.base_snapshot.components)
    assert occ.snapshot.interferences == []
    assert all(c.passed for c in occ.snapshot.clearances)
    assert verify_audit_chain(occ.audit_log) is True


# ---------------------------------------------------------------------------
# 6. Multi-Process Execution, Fault Recovery & All 6 Baselines End-to-End
# ---------------------------------------------------------------------------


def test_multiprocess_baselines_fault_and_governance_ablation() -> None:
    task_fault = create_swarm_task("ev_battery_pack", CouplingRegime.FAULT_AND_STALE, 0)
    task_ind = create_swarm_task("ev_battery_pack", CouplingRegime.INDEPENDENT, 0)

    with WorkerPoolManager() as pool:
        pool.get_pool(4)

        # Independent regime: governed swarm succeeds cleanly with real multi-process speedup
        seq_ind = run_baseline(BaselineKind.SEQUENTIAL_SINGLE_AGENT, task_ind, 1, pool)
        gov_ind = run_baseline(BaselineKind.COMPLETE_GOVERNED_SWARM, task_ind, 4, pool)
        assert seq_ind.success is True
        assert gov_ind.success is True
        assert gov_ind.committed_constraint_violations == 0
        assert gov_ind.committed_interferences == 0
        assert gov_ind.unauthorized_committed_mods == 0
        assert gov_ind.token_reduction_ratio > 0.65
        assert gov_ind.wall_clock_ms < seq_ind.wall_clock_ms  # genuine multi-core OCCT speedup!

        # Fault & stale regime: contrast naive_parallel vs info_routed_occ_swarm vs complete_governed_swarm
        naive_f = run_baseline(BaselineKind.NAIVE_PARALLEL, task_fault, 4, pool)
        info_f = run_baseline(BaselineKind.INFO_ROUTED_OCC_SWARM, task_fault, 4, pool)
        gov_f = run_baseline(BaselineKind.COMPLETE_GOVERNED_SWARM, task_fault, 4, pool)

        # Naive parallel fails with lost updates & unauthorized commits
        assert naive_f.success is False
        assert naive_f.lost_updates > 0
        assert naive_f.unauthorized_committed_mods > 0

        # Info-routed OCC swarm recovers crashes/timeouts/stale/dups (0 lost updates)
        # BUT without AgentGate allows the cross-worker unauthorized local edit!
        assert info_f.lost_updates == 0
        assert info_f.worker_crashes_recovered >= 1
        assert info_f.timeouts_recovered >= 1
        assert info_f.duplicates_deduplicated >= 1
        assert info_f.unauthorized_committed_mods >= 1

        # Complete governed swarm enforces EVERY invariant at both k=1 and k=4:
        # 0 violations, 0 interferences, 0 unauth, 0 lost!
        gov_f1 = run_baseline(BaselineKind.COMPLETE_GOVERNED_SWARM, task_fault, 1, pool)
        assert gov_f1.success is True
        assert gov_f1.unauthorized_committed_mods == 0
        assert gov_f1.unauthorized_blocked_attempts >= 2

        assert gov_f.success is True
        assert gov_f.committed_constraint_violations == 0
        assert gov_f.committed_interferences == 0
        assert gov_f.unauthorized_committed_mods == 0
        assert gov_f.unauthorized_blocked_attempts >= 2
        assert gov_f.lost_updates == 0
        assert gov_f.stale_commits_rejected >= 2
        assert gov_f.worker_crashes_recovered >= 1
        assert gov_f.timeouts_recovered >= 1
        assert gov_f.duplicates_deduplicated >= 1
        assert gov_f.audit_chain_valid is True


def test_llm_mode_hook_respects_agentgate_governance() -> None:
    task = create_swarm_task("avionics_rack", CouplingRegime.INDEPENDENT, 0)
    graph = DependencyGraph(task.base_snapshot)
    plan = graph.partition_min_cut(2, task.directives)
    slices = route_worker_slices(task.base_snapshot, plan, task.directives, task_id=task.task_id)
    sl = slices["worker_0"]
    other_comp = slices["worker_1"].owned_components[0]

    def mock_llm(ctx):
        # LLM returns 1 legal in-scope owned edit + 1 hallucinated cross-worker edit
        legal_qname = ctx.editable_parameters[0]
        legal_comp_id, legal_param = legal_qname.split(".", 1)
        legal_comp = next(c for c in ctx.owned_components if c.id == legal_comp_id)
        other_param = next(k for k, ps in other_comp.parameters.items() if not ps.protected)
        ops = [
            ParameterEditOp(
                component=legal_comp_id,
                parameter=legal_param,
                target_value=legal_comp.parameters[legal_param].value + 1.0,
            ),
            ParameterEditOp(
                component=other_comp.id,
                parameter=other_param,
                target_value=other_comp.parameters[other_param].value + 1.0,
            ),
        ]
        return ops, ctx.routed_tokens + 64, 42.5

    cfg = WorkerExecutionConfig(governed=True, llm_mode=True, llm_model="mock-llm")
    prop = solve_context_slice(sl, cfg, llm_callback=mock_llm)
    assert prop.llm_tokens_used == sl.routed_tokens + 64
    assert prop.llm_latency_ms == 42.5
    assert len(prop.proposed_edits) == 1
    assert prop.proposed_edits[0].qualified_name == sl.editable_parameters[0]
    assert len(prop.blocked_unauthorized) == 1
    assert prop.blocked_unauthorized[0].startswith(f"{other_comp.id}.")
    assert verify_audit_chain(prop.authorization_records) is True


# ---------------------------------------------------------------------------
# 7. Principal Audit Hardening Tests (P0-8 through P0-11, P1-13..15)
# ---------------------------------------------------------------------------


def test_directive_satisfaction_enforcement_fails_dropped_or_trimmed_edits() -> None:
    """P0-8: Dropping edits or trimming priority-1 target dimensions MUST fail success."""
    # 1) Non-conflicting task: base state (dropped edits) MUST FAIL even with 0 violations/interferences
    ind_task = create_swarm_task("avionics_rack", CouplingRegime.INDEPENDENT, 0)
    _, base_breps = build_base_assembly("avionics_rack")
    audit_dropped = _post_hoc_audit(ind_task, ind_task.base_snapshot, base_breps, set())
    assert audit_dropped.committed_constraint_violations == 0
    assert audit_dropped.committed_interferences == 0
    assert audit_dropped.directives_satisfied == 0
    assert audit_dropped.directive_satisfaction_rate == 0.0
    assert _is_run_successful(ind_task, audit_dropped, committed=True) is False

    # 2) Non-conflicting task: trimming even ONE directive off target MUST FAIL
    partial_snap = ind_task.base_snapshot.model_copy(deep=True)
    comp_map = {c.id: c for c in partial_snap.components}
    for d in ind_task.directives:
        comp_map[d.component].parameters[d.parameter].value = d.target_value
    # Drop one directive back to base (1mm off target > 0.05mm tol)
    first_d = ind_task.directives[0]
    comp_map[first_d.component].parameters[first_d.parameter].value = first_d.target_value - 0.5
    audit_partial = _post_hoc_audit(ind_task, partial_snap, base_breps, set())
    assert audit_partial.directive_satisfaction_rate < 1.0
    assert _is_run_successful(ind_task, audit_partial, committed=True) is False

    # 3) Conflicting requests across ALL 3 families: priority-1 dimensions MUST ship untouched
    #    within tolerance, while ONLY priority-2 competing dimensions yield to clear B-Rep collisions!
    expected_prio1 = {
        "ev_battery_pack": [("cell_mod_0.width", 148.0), ("cool_rail_left.bolt_pitch", 44.0)],
        "robotic_gantry": [("carriage_left.width", 114.0), ("carriage_right.shaft_dia", 26.5)],
        "avionics_rack": [
            ("inverter_bay_0.height", 62.0),
            ("inverter_bay_0.z_offset", 6.0),
            ("bottom_plate.bolt_pitch", 50.0),
        ],
    }
    expected_yielded_prio2 = {
        "ev_battery_pack": ("cell_mod_1.width", 148.0),
        "robotic_gantry": ("bearing_housing_x1.width", 110.0),
        "avionics_rack": ("inverter_bay_1.height", 62.0),
    }
    for fam, prio1_checks in expected_prio1.items():
        task = create_swarm_task(fam, CouplingRegime.CONFLICTING_REQUESTS, 0)
        res = run_baseline(BaselineKind.COMPLETE_GOVERNED_SWARM, task, 1, pool=None)
        assert res.success is True
        assert res.priority_directive_satisfaction_rate == 1.0
        assert res.directive_satisfaction_rate < 1.0
        assert res.committed_constraint_violations == 0
        assert res.committed_interferences == 0
        for qname, target_val in prio1_checks:
            assert abs(res.final_parameters[qname] - target_val) <= 0.05, (
                f"Priority-1 target {qname}={target_val} was trimmed to {res.final_parameters[qname]}"
            )
        p2_qn, p2_target = expected_yielded_prio2[fam]
        assert res.final_parameters[p2_qn] < p2_target - 1.0


def test_symmetric_sequential_fault_retry_and_unauthorized_honesty() -> None:
    """P0-9: Sequential baseline receives identical crash, timeout, and unauthorized adversity."""
    clean_task = create_swarm_task("avionics_rack", CouplingRegime.SPARSE_COUPLING, 0)
    fault_task = create_swarm_task("avionics_rack", CouplingRegime.FAULT_AND_STALE, 0)

    seq_clean = run_baseline(BaselineKind.SEQUENTIAL_SINGLE_AGENT, clean_task, 1, pool=None)
    seq_fault = run_baseline(BaselineKind.SEQUENTIAL_SINGLE_AGENT, fault_task, 1, pool=None)

    # Clean task has zero fabricated recoveries
    assert seq_clean.success is True
    assert seq_clean.worker_crashes_recovered == 0
    assert seq_clean.timeouts_recovered == 0
    assert seq_clean.unauthorized_committed_mods == 0
    assert seq_clean.directive_satisfaction_rate == 1.0

    # Fault task genuinely executes real crash + timeout serial retries & records ungoverned commits honestly
    assert seq_fault.worker_crashes_recovered == 1
    assert seq_fault.timeouts_recovered == 1
    assert seq_fault.stale_commits_rejected >= 1
    assert seq_fault.duplicates_deduplicated >= 1
    assert seq_fault.duplicate_idempotency_failures == 0
    assert seq_fault.unauthorized_committed_mods == 2
    assert seq_fault.success is False
    assert seq_fault.wall_clock_ms > seq_clean.wall_clock_ms * 1.3


def test_naive_parallel_lost_updates_computed_by_real_replay() -> None:
    """P0-9: naive_parallel lost_updates is computed strictly by merge-order replay, never scripted."""
    ind_task = create_swarm_task("avionics_rack", CouplingRegime.INDEPENDENT, 0)
    fault_task = create_swarm_task("avionics_rack", CouplingRegime.FAULT_AND_STALE, 0)

    with WorkerPoolManager() as pool:
        pool.get_pool(4)
        # Clean independent run -> 0 lost updates
        naive_ind = run_baseline(BaselineKind.NAIVE_PARALLEL, ind_task, 4, pool)
        assert naive_ind.lost_updates == 0
        assert naive_ind.success is True

        # k=1 fault_and_stale -> sole worker crashes before writing, so real replay records 0 overwritten writes
        naive_f1 = run_baseline(BaselineKind.NAIVE_PARALLEL, fault_task, 1, pool)
        assert naive_f1.success is False
        assert naive_f1.lost_updates == 0
        assert naive_f1.directive_satisfaction_rate == 0.0

        # k=4 fault_and_stale -> healthy stale-race worker overwrites committed v2 value -> real lost update >= 1
        naive_f4 = run_baseline(BaselineKind.NAIVE_PARALLEL, fault_task, 4, pool)
        assert naive_f4.success is False
        assert naive_f4.lost_updates >= 1


def test_runtime_swarm_coordinator_and_non_empty_stale_proposals() -> None:
    """P0-9 & P0-10: SwarmCoordinator runtime encapsulates recovery & rejects non-empty stale proposals."""
    fault_task = create_swarm_task("robotic_gantry", CouplingRegime.FAULT_AND_STALE, 0)
    with WorkerPoolManager() as pool:
        pool.get_pool(4)
        coord = SwarmCoordinator(
            config=SwarmCoordinatorConfig(
                governed=True,
                independent_geom_validation=True,
                use_minimal_routing=True,
                route_interface_contracts=True,
                enable_selective_repair=True,
            ),
            pool=pool,
        )
        res = coord.execute(fault_task, 4, pool=pool)
        assert res.committed is True
        assert res.worker_crashes_recovered >= 1
        assert res.timeouts_recovered >= 1
        assert res.stale_commits_rejected >= 2
        assert res.duplicates_deduplicated >= 1
        assert res.duplicate_idempotency_failures == 0
        assert res.unauthorized_blocked_attempts >= 2
        assert res.audit_chain_valid is True
        # Every rejected fencing-token / stale-revision proposal MUST carry REAL non-empty edits!
        assert len(res.rejected_stale_proposals) >= 2
        for sp in res.rejected_stale_proposals:
            assert len(sp.proposed_edits) > 0, f"Stale proposal {sp.tx_id} must not be an empty strawman!"


def test_public_wave_commit_and_apples_to_apples_ablation() -> None:
    """P0-10: OCCTransactionManager.commit_wave_batch & identical validation in info_routed vs governed."""
    task = create_swarm_task("avionics_rack", CouplingRegime.SPARSE_COUPLING, 0)
    _, breps = build_base_assembly("avionics_rack")
    graph = DependencyGraph(task.base_snapshot)
    waves = graph.topological_waves(task.directives)
    assert len(waves) >= 2

    occ = OCCTransactionManager(
        task.base_snapshot,
        breps,
        task_id=task.task_id,
        governed=False,
        independent_geom_validation=True,
    )
    # Wave 0 modifies bottom_plate.bolt_pitch while downstream chassis_side_left is still unvisited:
    # commit_wave_batch MUST defer only unvisited downstream constraints and commit Wave 0 cleanly!
    from datum_swarm.models import PartitionPlan

    w0 = waves[0]
    w0_plan = PartitionPlan(num_workers=1, worker_assignments={"w0": w0}, component_owner={c: "w0" for c in w0})
    sl0 = route_worker_slices(occ.snapshot, w0_plan, task.directives, task_id=task.task_id, use_minimal_routing=False)["w0"]
    cfg = WorkerExecutionConfig(governed=False, independent_geom_validation=True, use_minimal_routing=False)
    p0 = solve_context_slice(sl0, cfg)
    rec0 = occ.commit_wave_batch([p0], visited_components=set(w0), wave_idempotency_key="test_wave_0")
    assert rec0.committed is True
    assert occ.current_version == 2

    # Hard conflict: spoofed B-Rep on wave 1 MUST be rejected atomically without mutating state!
    w1 = waves[1]
    bad_comp = w1[0]
    bad_prop = WorkerProposal(
        tx_id="tx_bad_wave",
        idempotency_key="idem_bad_wave",
        worker_id="w1",
        fencing_token=1,
        base_version=occ.current_version,
        read_set=[],
        write_set=[f"{bad_comp}.depth" if "depth" in next(c for c in occ.snapshot.components if c.id == bad_comp).parameters else f"{bad_comp}.width"],
        proposed_edits=[
            ParameterEditOp(
                component=bad_comp,
                parameter="depth" if "depth" in next(c for c in occ.snapshot.components if c.id == bad_comp).parameters else "width",
                target_value=next(c for c in occ.snapshot.components if c.id == bad_comp).parameters[
                    "depth" if "depth" in next(c for c in occ.snapshot.components if c.id == bad_comp).parameters else "width"
                ].value + 25.0,
            )
        ],
        component_breps={bad_comp: breps[bad_comp]},  # stale un-rebuilt B-Rep => GEOMETRY_MISMATCH!
    )
    rec_bad = occ.commit_wave_batch([bad_prop], visited_components=set(w0) | set(w1), wave_idempotency_key="test_wave_bad")
    assert rec_bad.committed is False
    assert any(c.conflict_kind == ConflictKind.GEOMETRY_MISMATCH for c in rec_bad.conflicts)
    assert occ.current_version == 2  # rolled back atomically!


def test_uncurated_conflicting_task_preserves_priority1_and_measures_cluster() -> None:
    """Speedup Verdict item 4: Uncurated conflict graph preserves priority-1 & discloses true cluster size."""
    with WorkerPoolManager() as pool:
        pool.get_pool(4)
        for fam in ("ev_battery_pack", "robotic_gantry", "avionics_rack"):
            curated = create_swarm_task(fam, CouplingRegime.CONFLICTING_REQUESTS, 0)
            uncurated = create_uncurated_conflicting_task(fam, 0)

            res_cur = run_baseline(BaselineKind.COMPLETE_GOVERNED_SWARM, curated, 4, pool=pool)
            res_unc = run_baseline(BaselineKind.COMPLETE_GOVERNED_SWARM, uncurated, 4, pool=pool)

            assert res_cur.success is True
            assert res_unc.success is True
            assert res_unc.priority_directive_satisfaction_rate == 1.0
            assert res_unc.committed_constraint_violations == 0
            assert res_unc.committed_interferences == 0
            if fam in ("ev_battery_pack", "avionics_rack"):
                assert res_unc.rework_components > res_cur.rework_components


def test_report_prose_is_data_bound_reflects_regressions() -> None:
    """P0-11 & P1-13: Report prose must never hardcode zero-violation claims when data regresses."""
    def _mock_cell(
        *,
        wall: float = 200.0,
        speedup: float = 2.0,
        viol: int = 0,
        interf: int = 0,
        unauth: int = 0,
        lost: int = 0,
        dup_fail: int = 0,
        audit_ok: bool = True,
    ) -> dict:
        return {
            "n_trials": 6,
            "mean_coupling_density": 0.25,
            "wall_clock_ms": {"mean": wall, "ci95_low": wall - 10, "ci95_high": wall + 10},
            "occt_rebuild_ms": {"mean": wall * 0.5, "ci95_low": wall * 0.4, "ci95_high": wall * 0.6},
            "validation_ms": {"mean": wall * 0.2, "ci95_low": wall * 0.15, "ci95_high": wall * 0.25},
            "repair_ms": {"mean": 0.0, "ci95_low": 0.0, "ci95_high": 0.0},
            "coordination_overhead_ms": {"mean": wall * 0.3, "ci95_low": wall * 0.2, "ci95_high": wall * 0.4},
            "speedup_vs_seq": {"mean": speedup, "ci95_low": speedup - 0.1, "ci95_high": speedup + 0.1},
            "success_rate": {"rate": 0.5 if viol else 1.0, "ci95_low": 0.2, "ci95_high": 1.0, "delta_vs_seq": 0.0},
            "priority_directive_satisfaction_rate": {"mean": 1.0, "ci95_low": 1.0, "ci95_high": 1.0, "satisfied_total": 60, "total": 60},
            "all_directive_satisfaction_rate": {"mean": 0.95, "ci95_low": 0.9, "ci95_high": 1.0, "satisfied_total": 57, "total": 60},
            "committed_constraint_violations_total": viol,
            "committed_interferences_total": interf,
            "unauthorized_committed_mods_total": unauth,
            "unauthorized_blocked_attempts_total": 4,
            "lost_updates_total": lost,
            "stale_commits_rejected_total": 4,
            "conflicts_detected_total": 0,
            "conflicts_repaired_total": 0,
            "selective_repair_rate": {"rate": 1.0, "ci95_low": 1.0, "ci95_high": 1.0},
            "rework_rate": {"mean": 0.1, "ci95_low": 0.05, "ci95_high": 0.15},
            "validation_ms_mean": wall * 0.2,
            "repair_ms_mean": 0.0,
            "routed_tokens": {"mean": 500.0, "ci95_low": 450.0, "ci95_high": 550.0},
            "token_reduction_ratio": {"mean": 0.85, "ci95_low": 0.8, "ci95_high": 0.9},
            "estimated_context_reduction_vs_broadcast": {"mean": 0.85, "ci95_low": 0.8, "ci95_high": 0.9},
            "crashes_recovered_total": 1,
            "timeouts_recovered_total": 1,
            "duplicates_deduplicated_total": 2,
            "duplicate_idempotency_failures_total": dup_fail,
            "all_audit_chains_valid": audit_ok,
        }

    by_cell = {}
    for reg in CouplingRegime:
        by_cell[f"{BaselineKind.SEQUENTIAL_SINGLE_AGENT.value}|{reg.value}|1"] = _mock_cell(wall=400.0, speedup=1.0)
        for b in BaselineKind:
            if b == BaselineKind.SEQUENTIAL_SINGLE_AGENT:
                continue
            by_cell[f"{b.value}|{reg.value}|8"] = _mock_cell(wall=200.0, speedup=2.0)
            by_cell[f"{b.value}|{reg.value}|16"] = _mock_cell(wall=180.0, speedup=2.2)

    # Inject a deliberate regression into complete_governed_swarm aggregate!
    by_baseline = {b.value: _mock_cell() for b in BaselineKind}
    by_baseline[BaselineKind.COMPLETE_GOVERNED_SWARM.value] = _mock_cell(
        viol=3, interf=1, unauth=2, lost=1, dup_fail=1, audit_ok=False
    )
    meta = {
        "timestamp_utc": "2026-12-11T00:00:00+00:00",
        "platform": "TestOS",
        "cpu_count": 8,
        "variants_per_cell": 2,
        "repeats": 3,
        "worker_counts": [1, 2, 4, 8, 16],
        "num_tasks": 36,
        "total_runs": 100,
        "total_benchmark_seconds": 12.3,
    }
    md = render_markdown_report({"by_cell": by_cell, "by_baseline": by_baseline}, meta)

    assert "WARNING — invariant regression detected" in md
    assert "`3` constraint violations" in md
    assert "`1` B-Rep interferences" in md
    assert "`2` unauthorized commits" in md
    assert "`1` idempotency failures" in md
    assert "0 committed violations" not in md
    assert "Est. Context Reduction vs. Full-Broadcast" in md
    assert "Prio-1 Dir Sat" in md
    assert "All Dir Sat" in md
    assert "Full-Assembly Parametric Refresh Scope" in md
    assert "Amdahl Serial Commit-Barrier" in md
