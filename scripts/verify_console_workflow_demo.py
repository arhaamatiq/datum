#!/usr/bin/env python3
"""End-to-End Live Engineering Review Console Workflow Verification.

Drives a complete, realistic mechanical engineering change through the live
Next.js 15 Console (:3005) -> Go Exchange (:8090) -> Python CAD Runner (:8095,
deterministic_first_hybrid + OpenCASCADE + AgentGate + Independent Validator)
-> PostgreSQL 17 (views, recursive CTE, OCC commit, hash-chained audit trigger)
and archives the full verified receipt JSON to runs/build2_workflow_demo/.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

CONSOLE_URL = "http://127.0.0.1:3005"
EXCHANGE_URL = "http://127.0.0.1:8090"
RUNNER_URL = "http://127.0.0.1:8095"
REVIEWER_KEY = "datum-demo-reviewer-key"


def main() -> int:
    t0 = time.perf_counter()
    with httpx.Client(timeout=60.0) as client:
        # 1. Verify all 3 live services healthy
        assert client.get(f"{RUNNER_URL}/health").json()["ok"] is True
        assert client.get(f"{EXCHANGE_URL}/health").status_code == 200
        assert client.get(f"{CONSOLE_URL}/api/health").status_code == 200

        # 2. Fetch live assembly review queue & pick Battery Pack Enclosure
        queue = client.get(f"{CONSOLE_URL}/api/review-queue?limit=20").json()
        assemblies = client.get(f"{CONSOLE_URL}/api/assemblies").json()
        asm_list = assemblies.get("assemblies", assemblies) if isinstance(assemblies, dict) else assemblies
        target_asm = next((a for a in asm_list if a.get("slug") == "battery-pack-enclosure"), asm_list[0])
        asm_id = target_asm["id"]
        asm_detail_before = client.get(f"{CONSOLE_URL}/api/assemblies/{asm_id}").json()
        base_ver = target_asm.get("currentVersion") or target_asm.get("current_version") or asm_detail_before["assembly"]["currentVersion"]

        # 3. Submit a realistic natural-language mechanical ECO through Next.js -> Go Exchange -> CAD Runner
        eco_payload = {
            "assembly_id": asm_id,
            "title": "ECO-LIVE-101: Widen battery tray outer width to 23.4 cm",
            "prompt": (
                "Packaging ECO: widen the outer X width on the Battery Module Tray Base to 23.4 cm "
                "(234 mm) to add lateral thermal clearance and synchronize the flush top cover width "
                "so every mating clearance and B-Rep check passes."
            ),
            "mode": "single_agent",
            "agent_count": 1,
            "backend": "opencascade",
            "allowed_components": ["tray_base", "top_cover", "thermal_pad", "lower_tray"],
            "allowed_params": [
                "tray_base.outer_width_mm",
                "tray_base.outer_depth_mm",
                "tray_base.outer_height_mm",
                "tray_base.wall_thickness_mm",
                "top_cover.cover_width_mm",
                "top_cover.cover_depth_mm",
                "top_cover.cover_thickness_mm",
                "thermal_pad.pad_width_mm",
                "thermal_pad.pad_depth_mm",
                "thermal_pad.pad_thickness_mm",
                "lower_tray.tray_width_mm",
            ],
            "auto_execute": True,
        }
        cr_resp = client.post(f"{CONSOLE_URL}/api/change-requests", json=eco_payload)
        assert cr_resp.status_code in (200, 201), f"CR submit failed: {cr_resp.status_code} {cr_resp.text}"
        cr_data = cr_resp.json()

        # Extract newly staged revision ID
        staged_rev_id = (
            cr_data.get("revisionId")
            or cr_data.get("revision_id")
            or (cr_data.get("execution") or {}).get("revision_id")
            or (cr_data.get("execution") or {}).get("revisionId")
        )
        if not staged_rev_id:
            # Poll assembly revisions briefly for newly staged revision
            for _ in range(20):
                det = client.get(f"{CONSOLE_URL}/api/assemblies/{asm_id}").json()
                revs = det.get("revisions", [])
                staged = [r for r in revs if r.get("status") == "staged"]
                if staged:
                    staged_rev_id = staged[0]["id"]
                    break
                time.sleep(0.5)
        assert staged_rev_id, f"No staged revision produced: {cr_data}"

        # 4. Inspect real 3D diff, parameter diff view, 1M-ready audit view, recursive CTE impact, & real STL bytes
        diff_data = client.get(f"{CONSOLE_URL}/api/revisions/{staged_rev_id}/diff").json()
        audit_data = client.get(f"{CONSOLE_URL}/api/revisions/{staged_rev_id}/audit?limit=25").json()
        origin_comp = (
            asm_detail_before.get("components", [{}])[0].get("component_key")
            or asm_detail_before.get("components", [{}])[0].get("componentKey")
            or "lower_tray"
        )
        impact_data = client.get(
            f"{CONSOLE_URL}/api/assemblies/{asm_id}/impact?componentKey={origin_comp}"
        ).json()
        stl_resp = client.get(f"{CONSOLE_URL}/api/artifacts/{staged_rev_id}?format=stl")
        assert stl_resp.status_code == 200 and len(stl_resp.content) > 1000, f"STL fetch failed: {stl_resp.status_code} ({len(stl_resp.content)} bytes)"

        param_diffs = diff_data.get("parameter_diffs", [])
        changed_param_diffs = [
            p
            for p in param_diffs
            if abs(float(p.get("after_value", 0.0)) - float(p.get("before_value", 0.0))) > 1e-6
        ]
        # Verify both parameter diff view and recursive CTE impact tree returned live non-empty records!
        assert len(param_diffs) > 0, f"Expected parameter_diffs > 0, got: {diff_data}"
        assert len(changed_param_diffs) > 0, f"Expected changed_param_diffs > 0, got: {param_diffs}"
        impact_nodes = impact_data.get("impacted", [])
        assert len(impact_nodes) > 0, f"Expected recursive CTE impact nodes > 0 for {origin_comp}, got: {impact_data}"

        # 5. Verify fail-closed reviewer auth: default anonymous session is least-privilege engineer (403 on commit!)
        anon_sess = client.get(f"{CONSOLE_URL}/api/auth/session").json()
        unauth_commit = client.post(
            f"{CONSOLE_URL}/api/revisions/{staged_rev_id}/decision",
            headers={"Authorization": f"Bearer {anon_sess['token']}"},
            json={"decision": "approved", "expected_version": base_ver, "comment": "should fail as engineer"},
        )
        assert unauth_commit.status_code == 403, f"Expected 403 for engineer role, got {unauth_commit.status_code}"

        # 6. Elevate to reviewer with explicit key and approve/commit atomically via PostgreSQL OCC
        rev_sess = client.post(
            f"{CONSOLE_URL}/api/auth/session",
            json={"user": "lead.engineer@datum.local", "role": "reviewer", "elevation_key": REVIEWER_KEY},
        )
        assert rev_sess.status_code == 200, f"Reviewer elevation failed: {rev_sess.status_code} {rev_sess.text}"
        rev_token = rev_sess.json()["token"]

        approve_resp = client.post(
            f"{CONSOLE_URL}/api/revisions/{staged_rev_id}/decision",
            headers={"Authorization": f"Bearer {rev_token}"},
            json={"decision": "approved", "expected_version": base_ver, "comment": "3D STL diff and B-Rep checks verified."},
        )
        assert approve_resp.status_code == 200, f"Approval failed: {approve_resp.status_code} {approve_resp.text}"
        approve_data = approve_resp.json()

        asm_detail_after = client.get(f"{CONSOLE_URL}/api/assemblies/{asm_id}").json()
        after_ver = (
            asm_detail_after["assembly"].get("currentVersion")
            or asm_detail_after["assembly"].get("current_version")
        )
        assert after_ver is not None and after_ver > base_ver, f"Expected version increment > {base_ver}, got {after_ver}"

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    receipt = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "assembly_id": asm_id,
        "assembly_slug": target_asm.get("slug"),
        "base_version": base_ver,
        "committed_version": after_ver,
        "staged_and_committed_revision_id": staged_rev_id,
        "stl_path": f"data/artifacts/{staged_rev_id}.stl",
        "stl_artifact_bytes": len(stl_resp.content),
        "diff_param_count": len(param_diffs),
        "changed_param_count": len(changed_param_diffs),
        "changed_parameters": [
            {
                "parameter": f"{p['component_key']}.{p['param_name']}",
                "before": p["before_value"],
                "after": p["after_value"],
            }
            for p in changed_param_diffs
        ],
        "occt_changed_parameters": next(
            (r.get("diff_json", {}).get("changed_parameters", {}) for r in asm_detail_after.get("revisions", []) if r.get("id") == staged_rev_id),
            {},
        ),
        "validation_checks_passed": sum(1 for v in diff_data.get("validations", []) if v.get("passed")),
        "validation_checks_total": len(diff_data.get("validations", [])),
        "audit_events_returned": len(audit_data.get("events", audit_data.get("auditEvents", []))),
        "impact_origin_component": origin_comp,
        "impact_nodes_returned": len(impact_nodes),
        "engineer_role_commit_http_status": unauth_commit.status_code,
        "reviewer_approval_http_status": approve_resp.status_code,
        "approval_response": approve_data,
        "end_to_end_ms": elapsed_ms,
        "console_review_url": f"{CONSOLE_URL}/assemblies/{asm_id}",
    }
    out_dir = Path("runs/build2_workflow_demo")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "demo_receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
