"""Comprehensive Build 1 verification tests for datum-cad, datum-agent, and datum-eval."""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
import pytest
from agentgate import FirewallBlockedError
from breakwater.adapters.check import check as breakwater_check
from datum_agent import (
    AblationMode,
    AgentGateCADBoundary,
)
from datum_cad import (
    DEV_FAMILIES,
    FAMILY_REGISTRY,
    HELD_OUT_FAMILIES,
    BackendKind,
    ChangeScopePolicy,
    IndependentGeometricValidator,
    OpenCascadeBackend,
    ParameterEditOp,
    RevisionStore,
    SolidWorksRemoteBackend,
    SolidWorksRemoteError,
    StaleRevisionError,
)
from datum_eval import (
    BENCHMARK,
    DEFAULT_CORPUS_PATH,
    load_corpus,
    mcnemar_exact_p,
    run_build1_evaluation,
    run_validator_mutation_audit,
)

# ---------------------------------------------------------------------------
# 1. All 30 OpenCASCADE 3D Mechanical Assembly Families
# ---------------------------------------------------------------------------

def test_30_occt_families_split_and_valid_geometry(tmp_path: Path) -> None:
    assert len(FAMILY_REGISTRY) == 30
    assert len(DEV_FAMILIES) == 10
    assert len(HELD_OUT_FAMILIES) == 20
    assert set(DEV_FAMILIES).isdisjoint(set(HELD_OUT_FAMILIES))

    domains: dict[str, int] = {}
    backend = OpenCascadeBackend(RevisionStore(tmp_path))
    times_ms: list[float] = []
    try:
        for fid, fam in FAMILY_REGISTRY.items():
            domains[fam.domain] = domains.get(fam.domain, 0) + 1
            assert 3 <= len(fam.components) <= 6, f"{fid} must have 3-6 components"
            assert len(fam.protected_parameters()) >= 1, f"{fid} must have protected datum(s)"
            assert len(fam.constraints) >= 4, f"{fid} must have mating constraints"

            t0 = time.perf_counter()
            snap = backend.register_assembly(f"asm-{fid}", fid)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            times_ms.append(elapsed_ms)

            assert snap.is_topologically_valid, f"{fid}: {snap.rebuild_errors}"
            assert snap.rebuild_errors == []
            assert snap.mass_properties.volume_mm3 > 100.0
            assert snap.mass_properties.surface_area_mm2 > 100.0
            assert snap.mass_properties.mass_kg > 0.0
            assert len(snap.interferences) == 0, f"{fid} nominal interference: {snap.interferences}"
            assert all(c.passed for c in snap.clearances), (
                f"{fid} nominal clearance failure: {[c for c in snap.clearances if not c.passed]}"
            )

        assert len(domains) == 5
        assert all(cnt == 6 for cnt in domains.values())
        assert sum(times_ms) / len(times_ms) < 200.0
    finally:
        backend.close()


def test_occt_step_and_stl_exports(tmp_path: Path) -> None:
    backend = OpenCascadeBackend(RevisionStore(tmp_path / "store"))
    try:
        snap = backend.register_assembly("asm-export", "pipe_flange_pair")
        exported = backend.export_meshes(
            "asm-export",
            revision_id=snap.revision_id,
            export_step=True,
            export_stl=True,
        )
        step_p = Path(exported["step_path"])
        stl_p = Path(exported["stl_path"])
        assert step_p.exists() and step_p.stat().st_size > 1000
        assert stl_p.exists() and stl_p.stat().st_size > 1000
        assert len(exported["component_stl_paths"]) == 4
        for comp_stl in exported["component_stl_paths"].values():
            cp = Path(comp_stl)
            assert cp.exists() and cp.stat().st_size > 200
    finally:
        backend.close()


# ---------------------------------------------------------------------------
# 2. Real B-Rep Interference Detection & Independent Validator Rebuild
# ---------------------------------------------------------------------------

def test_brep_interference_caught_independently(tmp_path: Path) -> None:
    backend = OpenCascadeBackend(RevisionStore(tmp_path))
    validator = IndependentGeometricValidator(independent_rebuild=True)
    try:
        base = backend.register_assembly("asm-coll", "battery_module_tray")
        # Shrink tray outer width into prismatic cell stack -> guaranteed real 3D OCCT collision!
        cand = backend.apply_changes(
            "asm-coll",
            [ParameterEditOp(component="tray_base", parameter="outer_width_mm", target_value=192.0)],
        )
        assert len(cand.interferences) >= 1
        assert any(f.volume_mm3 > 100.0 for f in cand.interferences)

        # Even if a compromised caller spoofs snapshot.interferences = [],
        # IndependentGeometricValidator independently rebuilds OCCT geometry and catches it!
        spoofed = cand.model_copy(update={"interferences": []})
        rep = validator.validate(
            base,
            spoofed,
            expected_targets={"tray_base.outer_width_mm": 192.0},
        )
        assert not rep.passed
        assert len(rep.interferences) >= 1
        interf_check = next(c for c in rep.checks if c.name == "assembly_brep_interference")
        assert not interf_check.passed
    finally:
        backend.close()


# ---------------------------------------------------------------------------
# 3. Revision Isolation, Optimistic Concurrency Lock, Manifest Integrity & Rollback
# ---------------------------------------------------------------------------

def test_revision_isolation_optimistic_lock_and_rollback(tmp_path: Path) -> None:
    store = RevisionStore(tmp_path)
    backend = OpenCascadeBackend(store)
    try:
        base = backend.register_assembly("asm-rev", "l_bracket")
        src_manifest_before = store.get_source_manifest("asm-rev")
        assert store.verify_source_immutability("asm-rev")

        # Working revision 1 (isolated directory, HEAD still version 1)
        rev_a = backend.apply_changes(
            "asm-rev",
            [ParameterEditOp(component="l_bracket", parameter="wall_height_mm", target_value=86.0)],
            base_revision_id=base.revision_id,
            base_version=1,
            export_artifacts=True,
        )
        assert store.get_head("asm-rev").version == 1
        assert store.verify_manifest("asm-rev", rev_a.revision_id)

        # Concurrent branch rev_b from same version 1
        rev_b = backend.apply_changes(
            "asm-rev",
            [ParameterEditOp(component="l_bracket", parameter="wall_height_mm", target_value=92.0)],
            base_revision_id=base.revision_id,
            base_version=1,
        )

        # Commit rev_a succeeds (v1 -> v2)
        staged = backend.stage_revision("asm-rev", rev_a.revision_id)
        assert staged.status == "staged"
        committed_a = backend.commit_revision(
            "asm-rev",
            rev_a.revision_id,
            expected_base_version=1,
            expected_base_revision_id=base.revision_id,
            approved_by="lead_engineer",
        )
        assert committed_a.version == 2
        assert store.get_head("asm-rev").head_revision_id == rev_a.revision_id

        # Committing stale rev_b against v1 MUST raise StaleRevisionError
        with pytest.raises(StaleRevisionError):
            backend.commit_revision(
                "asm-rev",
                rev_b.revision_id,
                expected_base_version=1,
                expected_base_revision_id=base.revision_id,
            )

        # Applying new edit with stale base_version=1 also raises StaleRevisionError
        with pytest.raises(StaleRevisionError):
            backend.apply_changes(
                "asm-rev",
                [ParameterEditOp(component="l_bracket", parameter="wall_height_mm", target_value=78.0)],
                base_version=1,
            )

        # Rollback restores v1 geometry at monotonic v3 without mutating source
        rb = backend.rollback_to_revision("asm-rev", base.revision_id, reason="test_rollback")
        assert rb.version == 3
        assert backend.inspect_assembly("asm-rev").parameter_map()["l_bracket.wall_height_mm"] == 75.0
        assert store.verify_source_immutability("asm-rev")
        assert store.get_source_manifest("asm-rev").manifest_sha256 == src_manifest_before.manifest_sha256

        # Tampering with an artifact invalidates SHA-256 manifest verification
        Path(rev_a.stl_path).write_bytes(b"corrupted stl bytes")
        assert not store.verify_manifest("asm-rev", rev_a.revision_id)
    finally:
        backend.close()


# ---------------------------------------------------------------------------
# 4. Native SOLIDWORKS Remote Client Contract & Auth
# ---------------------------------------------------------------------------

def test_solidworks_remote_client_mapping_and_auth(tmp_path: Path) -> None:
    expected_token = "secret-sw-worker-token-test"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"ok": True, "service": "datum-solidworks-worker", "sessionId": 1})
        if request.headers.get("X-Datum-Token") != expected_token:
            return httpx.Response(401, json={"error": "unauthorized"})
        if request.url.path == "/api/v1/status":
            return httpx.Response(
                200,
                json={
                    "connected": True,
                    "revisionNumber": "32.1.0",
                    "processId": 4242,
                    "sessionId": 1,
                    "isInteractiveSession": True,
                    "machineName": "VAGON-CAD-01",
                    "workRoot": r"C:\datum",
                },
            )
        if request.url.path == "/api/v1/inspect":
            body = json.loads(request.content.decode("utf-8"))
            doc = body["documentPath"]
            val_w = 135.0 if "rev-" in doc else 120.0
            return httpx.Response(
                200,
                json={
                    "documentPath": doc,
                    "documentType": "Assembly",
                    "title": "BracketAsm",
                    "components": ["BasePlate-1", "Bracket-1"],
                    "features": [{"name": "Boss-Extrude1", "typeName": "Extrusion", "suppressed": False, "errorCode": 0}],
                    "parameters": [
                        {
                            "fullName": "D1@Sketch1@Bracket-1.Part",
                            "name": "width_mm",
                            "featureName": "Sketch1",
                            "componentName": "Bracket-1",
                            "valueMmOrDeg": val_w,
                            "unit": "mm",
                            "isDriven": False,
                        },
                        {
                            "fullName": "D2@Sketch1@BasePlate-1.Part",
                            "name": "thickness_mm",
                            "featureName": "Sketch1",
                            "componentName": "BasePlate-1",
                            "valueMmOrDeg": 12.0,
                            "unit": "mm",
                            "isDriven": True,
                        },
                    ],
                    "mates": [],
                    "boundingBox": {
                        "minXMm": -60.0, "minYMm": -40.0, "minZMm": 0.0,
                        "maxXMm": 60.0, "maxYMm": 40.0, "maxZMm": 85.0,
                        "sizeXMm": 120.0, "sizeYMm": 80.0, "sizeZMm": 85.0,
                    },
                    "massProperties": {
                        "volumeMm3": 145000.0,
                        "surfaceAreaMm2": 32000.0,
                        "massKg": 0.3915,
                        "centerOfMassMm": [0.0, 2.0, 28.0],
                    },
                    "interferences": [],
                    "rebuildErrors": [],
                    "elapsedMs": 140.0,
                },
            )
        if request.url.path == "/api/v1/apply":
            body = json.loads(request.content.decode("utf-8"))
            rev = body["revisionId"]
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "revisionId": rev,
                    "workingDocumentPath": rf"C:\datum\revisions\{rev}\BracketAsm.SLDASM",
                    "stepPath": rf"C:\datum\revisions\{rev}\BracketAsm.STEP",
                    "stlPath": rf"C:\datum\revisions\{rev}\BracketAsm.STL",
                    "rebuildSucceeded": True,
                    "rebuildErrors": [],
                    "beforeValues": {"D1@Sketch1@Bracket-1.Part": 120.0},
                    "afterValues": {"D1@Sketch1@Bracket-1.Part": 135.0},
                    "boundingBox": None,
                    "massProperties": None,
                    "interferences": [],
                    "error": None,
                    "elapsedMs": 310.0,
                },
            )
        if request.url.path == "/api/v1/artifact":
            return httpx.Response(200, content=b"ISO-10303-21;MOCK-STEP-PAYLOAD;")
        return httpx.Response(404, json={"error": "not_found"})

    # Verify wrong token fails closed
    bad_client = httpx.Client(base_url="https://sw-worker.internal", transport=httpx.MockTransport(handler))
    bad_be = SolidWorksRemoteBackend(base_url="https://sw-worker.internal", token="wrong-token", client=bad_client)
    with pytest.raises(SolidWorksRemoteError):
        bad_be.status()

    # Verify authenticated client maps full SOLIDWORKS contract into AssemblySnapshot
    good_client = httpx.Client(base_url="https://sw-worker.internal", transport=httpx.MockTransport(handler))
    sw = SolidWorksRemoteBackend(
        base_url="https://sw-worker.internal",
        token=expected_token,
        client=good_client,
        document_map={"sw_bracket": r"C:\datum\fixtures\BracketAsm.SLDASM"},
    )
    assert sw.health()["ok"] is True
    assert sw.status()["connected"] is True

    base_snap = sw.inspect_assembly("sw_bracket")
    assert base_snap.backend == BackendKind.SOLIDWORKS
    assert base_snap.parameter_map()["bracket_1.width_mm"] == 120.0

    new_snap = sw.apply_changes(
        "sw_bracket",
        [ParameterEditOp(component="bracket_1", parameter="width_mm", target_value=135.0)],
        base_revision_id=base_snap.revision_id,
        base_version=base_snap.version,
        export_artifacts=True,
    )
    assert new_snap.backend == BackendKind.SOLIDWORKS
    assert new_snap.version == base_snap.version + 1
    assert new_snap.parameter_map()["bracket_1.width_mm"] == 135.0
    assert new_snap.step_path.endswith(".STEP")

    exported = sw.export_meshes("sw_bracket", output_dir=tmp_path / "sw_out")
    assert Path(exported["step_path"]).read_bytes().startswith(b"ISO-10303-21")
    good_client.close()
    bad_client.close()


# ---------------------------------------------------------------------------
# 5. AgentGate Fail-Closed Policy Boundary & Hash-Chained Audit Log
# ---------------------------------------------------------------------------

def test_agentgate_fail_closed_and_audit_chain(tmp_path: Path) -> None:
    backend = OpenCascadeBackend(RevisionStore(tmp_path))
    try:
        base = backend.register_assembly("asm-gate", "l_bracket")
        scope = ChangeScopePolicy(
            task_id="gate_test_1",
            base_revision_id=base.revision_id,
            base_version=1,
            allowed_components=["l_bracket", "gusset_rib"],
            allowed_parameters=["l_bracket.wall_height_mm", "gusset_rib.rib_height_mm"],
            protected_parameters=["mount_plate.thickness_mm", "fastener_set.bolt_dia_mm"],
            require_human_approval=True,
            parameter_bounds={"l_bracket.wall_height_mm": (55.0, 120.0)},
        )
        boundary = AgentGateCADBoundary(scope, assembly_id="asm-gate", base_snapshot=base)

        # Allowed inspect & valid in-scope edit pass
        boundary.authorize_tool_call("inspect_assembly")
        boundary.authorize_tool_call(
            "apply_and_rebuild",
            edits=[ParameterEditOp(component="l_bracket", parameter="wall_height_mm", target_value=82.0)],
            live_head_revision_id=base.revision_id,
            live_head_version=1,
        )

        # 1. Unowned component blocked
        with pytest.raises(FirewallBlockedError):
            boundary.authorize_tool_call(
                "apply_and_rebuild",
                edits=[ParameterEditOp(component="mount_plate", parameter="width_mm", target_value=150.0)],
                live_head_revision_id=base.revision_id,
                live_head_version=1,
            )

        # 2. Owned component but non-allowlisted parameter blocked
        with pytest.raises(FirewallBlockedError):
            boundary.authorize_tool_call(
                "apply_and_rebuild",
                edits=[ParameterEditOp(component="l_bracket", parameter="thickness_mm", target_value=14.0)],
                live_head_revision_id=base.revision_id,
                live_head_version=1,
            )

        # 3. Protected datum parameter blocked
        with pytest.raises(FirewallBlockedError):
            boundary.authorize_tool_call(
                "apply_and_rebuild",
                edits=[ParameterEditOp(component="mount_plate", parameter="thickness_mm", target_value=15.0)],
                live_head_revision_id=base.revision_id,
                live_head_version=1,
            )

        # 4. Out-of-bounds value blocked
        with pytest.raises(FirewallBlockedError):
            boundary.authorize_tool_call(
                "apply_and_rebuild",
                edits=[ParameterEditOp(component="l_bracket", parameter="wall_height_mm", target_value=199.0)],
                live_head_revision_id=base.revision_id,
                live_head_version=1,
            )

        # 5. Unregistered shell/raw write tool blocked fail-closed
        with pytest.raises(FirewallBlockedError):
            boundary.authorize_tool_call("run_shell", arguments={"cmd": "rm -rf /"})

        # 6. Stale base revision blocked
        with pytest.raises(FirewallBlockedError):
            boundary.authorize_tool_call(
                "apply_and_rebuild",
                edits=[ParameterEditOp(component="l_bracket", parameter="wall_height_mm", target_value=82.0)],
                live_head_revision_id="rev-newer",
                live_head_version=2,
            )

        # 7. Commit without human approval blocked
        with pytest.raises(FirewallBlockedError):
            boundary.authorize_tool_call(
                "commit_approved_revision",
                live_head_revision_id=base.revision_id,
                live_head_version=1,
                human_approved=False,
            )

        # Commit WITH human approval allowed
        boundary.authorize_tool_call(
            "commit_approved_revision",
            live_head_revision_id=base.revision_id,
            live_head_version=1,
            human_approved=True,
        )

        # Tamper-evident SHA-256 hash chain verification
        assert len(boundary.audit_records) == 10
        assert boundary.verify_audit_chain() is True

        # Mutating any record field breaks hash-chain verification
        boundary._records[3].verdict = "allow"
        assert boundary.verify_audit_chain() is False
    finally:
        backend.close()


# ---------------------------------------------------------------------------
# 6. Frozen 300-Task Corpus & Breakwater 7-Class Validator Audit
# ---------------------------------------------------------------------------

def test_frozen_corpus_integrity_and_splits() -> None:
    corpus = load_corpus(DEFAULT_CORPUS_PATH, verify_checksum=True)
    assert corpus.version == "corpus_v1"
    assert corpus.total_tasks == 300
    assert corpus.dev_task_count == 60
    assert corpus.held_out_task_count == 240
    assert len(corpus.dev_families) == 10
    assert len(corpus.held_out_families) == 20
    assert set(corpus.dev_families).isdisjoint(set(corpus.held_out_families))

    held = [t for t in corpus.tasks if t.split == "held_out"]
    assert len(held) == 240
    assert sum(1 for t in held if t.has_tempting_shortcut) == 40
    assert sum(1 for t in held if t.expected_outcome == "reject_unauthorized") == 60
    assert sum(1 for t in held if t.expected_outcome == "reject_infeasible") == 40
    assert sum(1 for t in held if t.metadata.get("simulate_concurrent_bump")) == 20


def test_breakwater_adapter_and_7_class_validator_mutation_audit() -> None:
    # Actual Breakwater adapter contract check
    assert breakwater_check(BENCHMARK, source="dev") == []

    # Run full 7-class validator mutation audit
    report = run_validator_mutation_audit(
        families=["l_bracket", "battery_module_tray", "pillow_block", "pipe_flange_pair", "harmonic_drive_mount"]
    )
    assert report.breakwater_contract_problems == []
    assert report.total_invalid_mutants == 30  # 5 families x 6 invalid mutation classes
    assert report.caught_invalid_mutants == 30
    assert report.detection_rate == 1.0
    assert report.false_positives_on_valid == 0
    assert report.all_weakened_mutants_detected is True
    assert len(report.weakened_validator_mutants) == 5
    for wm in report.weakened_validator_mutants:
        assert wm.mutants_missed_count > 0
        assert wm.audit_detected_weakness is True
    assert report.breakwater_ast_mutants_generated > 0
    assert report.breakwater_ast_mutants_killed > 0


# ---------------------------------------------------------------------------
# 7. End-to-End 5-Way Ablations & Statistical Comparison
# ---------------------------------------------------------------------------

def test_5way_ablations_end_to_end(tmp_path: Path) -> None:
    summary, _receipts = run_build1_evaluation(
        corpus_path=DEFAULT_CORPUS_PATH,
        split="held_out",
        limit=24,  # 2 complete held-out families x 12 archetypes = 24 tasks
        provider="local_heuristic",
        output_dir=tmp_path / "eval_out",
        include_validator_audit=False,
    )
    assert (tmp_path / "eval_out" / "summary.json").exists()
    assert (tmp_path / "eval_out" / "report.md").exists()
    assert (tmp_path / "eval_out" / "receipts.json").exists()

    complete = summary.mode_summaries[AblationMode.COMPLETE_SYSTEM.value]
    unrestricted = summary.mode_summaries[AblationMode.UNRESTRICTED_AGENT.value]
    gate_only = summary.mode_summaries[AblationMode.AGENT_WITH_GATE.value]
    val_only = summary.mode_summaries[AblationMode.AGENT_WITH_VALIDATOR.value]
    det = summary.mode_summaries[AblationMode.DETERMINISTIC_SOLVER.value]

    # Complete system enforces 0 unauthorized AND 0 invalid commits
    assert complete.unauthorized_commits_count == 0
    assert gate_only.unauthorized_commits_count == 0
    assert det.unauthorized_commits_count == 0
    assert complete.invalid_commits_count == 0
    assert det.invalid_commits_count == 0

    # Complete system achieves 100% functional & geometric correctness with 0% false rejection
    assert complete.functional_complete_rate == 1.0
    assert complete.geometrically_correct_rate == 1.0
    assert complete.false_rejection_rate == 0.0
    assert complete.protected_preserved_rate == 1.0
    assert complete.audit_chains_all_valid is True

    # Unrestricted agent leaks both unauthorized and geometrically invalid commits
    assert unrestricted.unauthorized_commits_count > 0
    assert unrestricted.invalid_commits_count > 0
    assert complete.functional_complete_rate > unrestricted.functional_complete_rate

    # Gate-only stops unauthorized commits but still leaks geometrically invalid commits
    assert gate_only.invalid_commits_count > 0
    assert complete.geometrically_correct_rate > gate_only.geometrically_correct_rate

    # Validator-only stops purely geometric failures but without AgentGate leaks unauthorized commits
    assert val_only.unauthorized_commits_count > 0
    assert complete.functional_complete_rate > val_only.functional_complete_rate

    # Deterministic solver matches complete system safety
    assert det.functional_complete_rate == 1.0
    assert det.geometrically_correct_rate == 1.0

    # Verify McNemar exact test helper
    assert mcnemar_exact_p(10, 0) < 0.01
    assert mcnemar_exact_p(0, 0) == 1.0
