"""End-to-end integration tests bridging Build 1 (CAD + AgentGate), Build 2 (Postgres + Console + Exchange),
Build 3 (Swarm), and Native SOLIDWORKS remote worker contract."""

from __future__ import annotations

import json
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "services" / "cad-runner"))

from datum_cad.schemas import ParameterEditOp  # noqa: E402
from datum_cad.solidworks_client import SolidWorksRemoteBackend  # noqa: E402

DATABASE_URL = "postgres://datum:datum_dev@localhost:55442/datum?sslmode=disable"


def _postgres_available() -> bool:
    try:
        with psycopg.connect(DATABASE_URL, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                return cur.fetchone() == (1,)
    except Exception:
        return False


class _MockSolidWorksWorkerHandler(BaseHTTPRequestHandler):
    token = "test-sw-worker-secret"
    tmp_dir: Path = REPO_ROOT / "data" / "work" / "sw_contract_test"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _check_auth(self) -> bool:
        if self.path == "/health":
            return True
        if self.headers.get("X-Datum-Token") != self.token:
            self._send_json(401, {"error": "unauthorized"})
            return False
        return True

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_auth():
            return
        if self.path == "/health":
            self._send_json(200, {"ok": True, "service": "datum-solidworks-worker", "sessionId": 1})
            return
        if self.path == "/api/v1/status":
            self._send_json(
                200,
                {
                    "connected": True,
                    "revisionNumber": "35.0",
                    "processId": 4242,
                    "sessionId": 1,
                    "isInteractiveSession": True,
                    "machineName": "VAGON-CAD-TEST",
                    "workRoot": "C:\\datum",
                },
            )
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_auth():
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

        if self.path == "/api/v1/inspect":
            doc_path = str(body.get("documentPath") or body.get("DocumentPath") or "")
            is_updated = "revisions" in doc_path
            width = 130.0 if is_updated else 120.0
            half_w = width / 2.0
            self._send_json(
                200,
                {
                    "documentPath": doc_path,
                    "documentType": "assembly",
                    "title": "bracket_asm.SLDASM",
                    "components": ["base_plate-1", "mount_boss-1"],
                    "features": [
                        {"name": "base_plate-1/Boss-Extrude1", "typeName": "Extrusion", "suppressed": False, "errorCode": 0}
                    ],
                    "parameters": [
                        {
                            "fullName": "plate_width@Sketch1@base_plate.Part",
                            "name": "plate_width",
                            "featureName": "Sketch1",
                            "componentName": "base_plate-1",
                            "valueMmOrDeg": width,
                            "unit": "mm",
                            "isDriven": False,
                        }
                    ],
                    "mates": [
                        {"name": "Coincident1", "mateType": 0, "alignment": 0, "maxVariation": 0.0, "minVariation": 0.0}
                    ],
                    "boundingBox": {
                        "minXMm": -half_w, "minYMm": 0.0, "minZMm": -40.0,
                        "maxXMm": half_w, "maxYMm": 36.0, "maxZMm": 40.0,
                        "sizeXMm": width, "sizeYMm": 36.0, "sizeZMm": 80.0,
                    },
                    "massProperties": {
                        "volumeMm3": 136200.0 if is_updated else 125800.0,
                        "surfaceAreaMm2": 31200.0 if is_updated else 29400.0,
                        "massKg": 0.36774 if is_updated else 0.33966,
                        "centerOfMassMm": [0.0, 14.2, 0.0],
                    },
                    "interferences": [],
                    "rebuildErrors": [],
                    "elapsedMs": 42.5,
                },
            )
            return

        if self.path == "/api/v1/apply":
            edits = body.get("edits") or body.get("Edits") or []
            rev_id = body.get("revisionId") or body.get("RevisionId") or "rev-test"
            edit = edits[0]
            pname = edit.get("parameterName") or edit.get("ParameterName")
            tval = edit.get("targetValue") or edit.get("TargetValue")
            self._send_json(
                200,
                {
                    "success": True,
                    "revisionId": rev_id,
                    "workingDocumentPath": f"C:\\datum\\revisions\\{rev_id}\\bracket_asm.SLDASM",
                    "stepPath": f"C:\\datum\\revisions\\{rev_id}\\{rev_id}.STEP",
                    "stlPath": f"C:\\datum\\revisions\\{rev_id}\\{rev_id}.STL",
                    "rebuildSucceeded": True,
                    "rebuildErrors": [],
                    "beforeValues": {pname: 120.0},
                    "afterValues": {pname: tval},
                    "boundingBox": {
                        "minXMm": -65.0, "minYMm": 0.0, "minZMm": -40.0,
                        "maxXMm": 65.0, "maxYMm": 36.0, "maxZMm": 40.0,
                        "sizeXMm": 130.0, "sizeYMm": 36.0, "sizeZMm": 80.0,
                    },
                    "massProperties": {
                        "volumeMm3": 136200.0,
                        "surfaceAreaMm2": 31200.0,
                        "massKg": 0.36774,
                        "centerOfMassMm": [0.0, 14.0, 0.0],
                    },
                    "interferences": [],
                    "error": None,
                    "elapsedMs": 185.0,
                },
            )
            return

        self._send_json(404, {"error": "not_found"})


def test_solidworks_remote_backend_contract() -> None:
    """Verify SolidWorksRemoteBackend talks cleanly to native/SolidWorksWorker contract & enforces token auth."""
    srv = HTTPServer(("127.0.0.1", 0), _MockSolidWorksWorkerHandler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        # 1. Wrong token fails closed (401)
        bad_client = SolidWorksRemoteBackend(base_url=base_url, token="wrong-token")
        with pytest.raises(Exception):
            bad_client.status()
        bad_client.close()

        # 2. Valid token completes status -> inspect -> isolated apply_changes round-trip
        client = SolidWorksRemoteBackend(base_url=base_url, token=_MockSolidWorksWorkerHandler.token)
        status = client.status()
        assert status.get("connected") is True
        assert status.get("isInteractiveSession") is True
        assert status.get("sessionId") == 1

        asm_id = "sw-contract-bracket"
        client.register_document(asm_id, r"C:\datum\fixtures\bracket\bracket_asm.SLDASM")
        inspected = client.inspect_assembly(asm_id)
        assert inspected.backend.value == "solidworks"
        assert inspected.is_topologically_valid is True
        assert inspected.bounding_box.size_x == 120.0
        assert len(inspected.interferences) == 0

        applied = client.apply_changes(
            asm_id,
            [ParameterEditOp(component="base_plate-1", parameter="plate_width", target_value=130.0)],
            export_artifacts=True,
        )
        assert applied.is_topologically_valid is True
        assert applied.bounding_box.size_x == 130.0
        assert applied.step_path and applied.step_path.endswith(".STEP")
        assert applied.stl_path and applied.stl_path.endswith(".STL")
        client.close()
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.skipif(not _postgres_available(), reason="Datum Postgres 17 container not running on 55442")
def test_unified_cad_runner_single_and_swarm_postgres_pipeline() -> None:
    """Verify Build 2 Postgres + Build 1 OpenCASCADE/AgentGate + Build 3 Swarm end-to-end."""
    import server as cad_runner

    client = TestClient(cad_runner.app)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["occt_families"] == 30

    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id::text, current_revision_id::text, current_version
                FROM assemblies
                WHERE slug = 'battery-pack-enclosure'
                LIMIT 1
                """
            )
            asm_id, base_rev_id, base_ver = cur.fetchone()

            # Insert temporary Change Request for single-agent OCCT execution
            cr_single_id = str(uuid.uuid4())
            cur.execute(
                """
                INSERT INTO change_requests (
                    id, assembly_id, title, prompt, requester, status,
                    allowed_components_json, allowed_params_json, base_revision_id, base_version
                ) VALUES (
                    %s::uuid, %s::uuid, %s, %s, 'e2e@datum.eng', 'open',
                    '["tray_base", "top_cover"]'::jsonb,
                    '["tray_base.outer_width_mm", "top_cover.cover_width_mm"]'::jsonb,
                    %s::uuid, %s
                )
                """,
                (
                    cr_single_id,
                    asm_id,
                    "E2E OCCT tray width resize",
                    "Set tray_base.outer_width_mm = 232.0 mm while preserving cover match and cell clearance.",
                    base_rev_id,
                    base_ver,
                ),
            )

            # Insert temporary Change Request for parallel_swarm execution
            cr_swarm_id = str(uuid.uuid4())
            cur.execute(
                """
                INSERT INTO change_requests (
                    id, assembly_id, title, prompt, requester, status,
                    allowed_components_json, allowed_params_json, base_revision_id, base_version
                ) VALUES (
                    %s::uuid, %s::uuid, %s, %s, 'e2e@datum.eng', 'open',
                    '["tray_base", "top_cover"]'::jsonb,
                    '["tray_base.outer_width_mm", "top_cover.cover_width_mm"]'::jsonb,
                    %s::uuid, %s
                )
                """,
                (
                    cr_swarm_id,
                    asm_id,
                    "E2E Parallel Swarm resize",
                    "Set tray_base.outer_width_mm = 236.0 mm across parallel subassembly workers.",
                    base_rev_id,
                    base_ver,
                ),
            )
            conn.commit()

    # 1. Execute single_agent mode through real OpenCASCADE + AgentGate + Validator
    resp1 = client.post(
        "/api/v1/execute",
        json={"change_request_id": cr_single_id, "mode": "single_agent", "agent_count": 1},
    )
    assert resp1.status_code == 200, resp1.text
    d1 = resp1.json()
    assert d1["validation_passed"] is True
    assert d1["interference_count"] == 0
    assert d1["stl_path"] and (REPO_ROOT / d1["stl_path"]).exists()
    assert d1["audit_records_written"] > 0

    # 2. Execute parallel_swarm mode through real Build 3 complete_governed_swarm + OCCT
    resp2 = client.post(
        "/api/v1/execute",
        json={"change_request_id": cr_swarm_id, "mode": "parallel_swarm", "agent_count": 4},
    )
    assert resp2.status_code == 200, resp2.text
    d2 = resp2.json()
    assert d2["validation_passed"] is True
    assert d2["swarm"] is not None
    assert d2["swarm"]["success"] is True
    assert d2["swarm"]["constraint_violations"] == 0
    assert d2["swarm"]["unauthorized_commits"] == 0
    assert d2["stl_path"] and (REPO_ROOT / d2["stl_path"]).exists()

    # Clean up test revisions/CRs cleanly (keep seeded DB tidy; audit_events is append-only so skip deleting it)
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM execution_runs WHERE change_request_id IN (%s::uuid, %s::uuid)",
                (cr_single_id, cr_swarm_id),
            )
            cur.execute(
                "DELETE FROM validation_results WHERE revision_id IN (%s::uuid, %s::uuid)",
                (d1["revision_id"], d2["revision_id"]),
            )
            cur.execute(
                "DELETE FROM parameters WHERE revision_id IN (%s::uuid, %s::uuid)",
                (d1["revision_id"], d2["revision_id"]),
            )
            conn.commit()
