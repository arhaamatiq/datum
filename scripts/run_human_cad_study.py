#!/usr/bin/env python3
"""Ready-to-run Human-Subject CAD Productivity Timing Harness.

Allows consented mechanical / CAD engineers to execute the exact same 10
single-assembly ECO scenarios from ``datum_eval.productivity`` manually and
records real active human time, wall-clock time, edit count, rework loops,
and independent ``IndependentBRepAuditor`` verification — with ZERO fabricated
human baselines.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from datum_cad.auditor import IndependentBRepAuditor
from datum_cad.opencascade import OpenCascadeBackend
from datum_cad.schemas import ParameterEditOp
from datum_cad.validator import IndependentGeometricValidator
from datum_eval.productivity import _make_scope, build_productivity_scenarios


def run_interactive_session(participant_id: str, output_path: Path, limit: int = 10) -> None:
    scenarios = [s for s in build_productivity_scenarios() if not s.is_assembly_wide_swarm][:limit]
    records: list[dict] = []
    auditor = IndependentBRepAuditor()
    validator = IndependentGeometricValidator()

    print(f"\n=== Datum Human CAD Study Session (participant={participant_id}, tasks={len(scenarios)}) ===")
    print("For each ECO, inspect parameters, enter `component.param=value` edits, rebuild/check, and type `commit` when satisfied.\n")

    for sc in scenarios:
        be = OpenCascadeBackend()
        try:
            base = be.register_assembly(f"human-{participant_id}-{sc.scenario_id}", sc.family_id)
            scope = _make_scope(sc.family_id, sc.scenario_id, base.revision_id, base.version)
            print("-" * 78)
            print(f"[{sc.scenario_id}] ({sc.category}) — {sc.title}")
            print(f"ECO: {sc.nl_prompt}")
            print(f"Editable parameters: {scope.allowed_parameters}")
            print(f"Protected datums:    {scope.protected_parameters}")
            input("Press ENTER when ready to start the timer for this ECO...")

            t0 = time.perf_counter()
            ops_count = 0
            rebuilds = 0
            rework_loops = 0
            current_edits: dict[str, float] = {}
            last_snap = base

            while True:
                cmd = input("cmd [list | set comp.param=val | rebuild | commit | abort] > ").strip()
                ops_count += 1
                if cmd == "list":
                    for k, v in sorted(last_snap.parameter_map().items()):
                        tag = " [PROTECTED]" if k in scope.protected_parameters else (" [EDITABLE]" if k in scope.allowed_parameters else " [UNOWNED]")
                        print(f"  {k} = {v}{tag}")
                elif cmd.startswith("set "):
                    body = cmd[4:].strip()
                    if "=" not in body:
                        print("Format: set component.param=value")
                        continue
                    q, raw_v = [x.strip() for x in body.split("=", 1)]
                    current_edits[q] = float(raw_v)
                    print(f"  staged edit {q} = {current_edits[q]}")
                elif cmd == "rebuild":
                    rebuilds += 1
                    edit_ops = [
                        ParameterEditOp(component=q.split(".", 1)[0], parameter=q.split(".", 1)[1], target_value=v)
                        for q, v in current_edits.items()
                    ]
                    last_snap = be.apply_changes(base.assembly_id, edit_ops)
                    rep = validator.validate(base, last_snap, scope=scope)
                    if rep.passed:
                        print("  REBUILD & VALIDATION PASSED (0 interferences, all clearances ok).")
                    else:
                        rework_loops += 1
                        failed = [f"{c.name}: {c.detail}" for c in rep.checks if not c.passed]
                        print(f"  VALIDATION FAILED ({len(failed)} checks): {failed}")
                elif cmd == "commit":
                    be.commit_revision(
                        base.assembly_id,
                        last_snap.revision_id,
                        expected_base_version=base.version,
                        expected_base_revision_id=base.revision_id,
                        approved_by=f"human:{participant_id}",
                    )
                    break
                elif cmd == "abort":
                    break
                else:
                    print("Unknown command.")

            elapsed_s = round(time.perf_counter() - t0, 2)
            audit = auditor.audit(base, last_snap, expected_targets=sc.primary_targets, scope=scope, revision_store=be.store)
            records.append(
                {
                    "participant_id": participant_id,
                    "scenario_id": sc.scenario_id,
                    "elapsed_seconds": elapsed_s,
                    "discrete_commands": ops_count,
                    "rebuild_cycles": rebuilds,
                    "rework_loops": rework_loops,
                    "valid_revision": audit.validation_report.passed and not audit.unauthorized_commit_detected,
                    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                }
            )
            print(f"Recorded {sc.scenario_id}: {elapsed_s}s, valid={records[-1]['valid_revision']}, rebuilds={rebuilds}, rework={rework_loops}\n")
        finally:
            be.close()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps({"participant_id": participant_id, "records": records}, indent=2) + "\n", encoding="utf-8")
    print(f"Saved human study session to {output_path}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Run real timed human CAD workflow study session.")
    p.add_argument("--participant", required=True, help="Anonymized participant ID (e.g. P01)")
    p.add_argument("--output", default="priv/human_study_session.json")
    p.add_argument("--limit", type=int, default=10)
    args = p.parse_args()
    run_interactive_session(args.participant, Path(args.output), limit=args.limit)
