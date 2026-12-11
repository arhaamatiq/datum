"""Authenticated HTTP/HTTPS remote client for native SOLIDWORKS Windows worker.

Maps native SOLIDWORKS COM inspection, rebuild, interference detection, and
STEP/STL artifact exports from ``native/SolidWorksWorker`` into ``AssemblySnapshot``.
"""

from __future__ import annotations

import os
import re
import uuid
from pathlib import Path
from typing import Any

import httpx

from datum_cad.backend import CADBackend
from datum_cad.schemas import (
    AssemblySnapshot,
    BackendKind,
    BoundingBox,
    ComponentSpec,
    InterferenceFinding,
    MassProperties,
    ParameterEditOp,
    ParameterSpec,
    UnitKind,
)


def _slug(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", name.strip()).strip("_").lower()
    return cleaned or "root"


def _parse_unit(unit_str: str) -> UnitKind:
    u = unit_str.strip().lower()
    if u in ("deg", "degree", "degrees"):
        return UnitKind.DEG
    if u in ("count", "qty", "int"):
        return UnitKind.COUNT
    return UnitKind.MM


def _map_bbox(raw: dict[str, Any] | None) -> BoundingBox:
    if not raw:
        return BoundingBox(min_x=0.0, min_y=0.0, min_z=0.0, max_x=0.0, max_y=0.0, max_z=0.0)
    return BoundingBox(
        min_x=float(raw.get("minXMm", 0.0)),
        min_y=float(raw.get("minYMm", 0.0)),
        min_z=float(raw.get("minZMm", 0.0)),
        max_x=float(raw.get("maxXMm", 0.0)),
        max_y=float(raw.get("maxYMm", 0.0)),
        max_z=float(raw.get("maxZMm", 0.0)),
    )


def _map_mass_props(raw: dict[str, Any] | None) -> MassProperties:
    if not raw:
        return MassProperties(
            volume_mm3=0.0,
            surface_area_mm2=0.0,
            mass_kg=0.0,
            center_of_mass_mm=(0.0, 0.0, 0.0),
        )
    com = raw.get("centerOfMassMm") or [0.0, 0.0, 0.0]
    return MassProperties(
        volume_mm3=float(raw.get("volumeMm3", 0.0)),
        surface_area_mm2=float(raw.get("surfaceAreaMm2", 0.0)),
        mass_kg=float(raw.get("massKg", 0.0)),
        center_of_mass_mm=(float(com[0]), float(com[1]), float(com[2])),
    )


def _map_interferences(raw_list: list[dict[str, Any]] | None) -> list[InterferenceFinding]:
    out: list[InterferenceFinding] = []
    for item in raw_list or []:
        out.append(
            InterferenceFinding(
                component_a=str(item.get("componentA", "")),
                component_b=str(item.get("componentB", "")),
                volume_mm3=float(item.get("volumeMm3", 0.0)),
            )
        )
    return out


class SolidWorksRemoteError(RuntimeError):
    """Raised when the remote SolidWorksWorker rejects or fails a CAD operation."""


class SolidWorksRemoteBackend(CADBackend):
    """Remote CADBackend talking to ``native/SolidWorksWorker`` with ``X-Datum-Token``."""

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        timeout_seconds: float = 120.0,
        client: httpx.Client | None = None,
        document_map: dict[str, str] | None = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("DATUM_SW_WORKER_URL", "http://127.0.0.1:7700")).rstrip("/")
        self.token = token if token is not None else os.environ.get("DATUM_WORKER_TOKEN", "")
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=self.base_url,
            timeout=timeout_seconds,
            headers={"X-Datum-Token": self.token} if self.token else {},
        )
        # Map logical assembly_id -> remote Windows .SLDASM/.SLDPRT document path
        self._document_map: dict[str, str] = dict(document_map or {})
        self._revision_paths: dict[tuple[str, str], str] = {}
        self._native_dim_lookup: dict[tuple[str, str], str] = {}
        self._versions: dict[str, int] = {}
        self._head_revisions: dict[str, str] = {}

    def register_document(self, assembly_id: str, remote_document_path: str) -> None:
        self._document_map[assembly_id] = remote_document_path

    def _headers(self) -> dict[str, str]:
        return {"X-Datum-Token": self.token} if self.token else {}

    def _resolve_document_path(self, assembly_id: str, revision_id: str | None = None) -> str:
        if revision_id and (assembly_id, revision_id) in self._revision_paths:
            return self._revision_paths[(assembly_id, revision_id)]
        if assembly_id in self._document_map:
            return self._document_map[assembly_id]
        # Allow passing a Windows path directly as assembly_id
        return assembly_id

    def health(self) -> dict[str, Any]:
        resp = self._client.get("/health")
        resp.raise_for_status()
        return resp.json()

    def status(self) -> dict[str, Any]:
        resp = self._client.get("/api/v1/status", headers=self._headers())
        if resp.status_code >= 400:
            raise SolidWorksRemoteError(f"Status failed ({resp.status_code}): {resp.text}")
        return resp.json()

    def generate_fixture(
        self,
        fixture_name: str,
        output_dir: str,
        **dimensions: float,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "fixtureName": fixture_name,
            "outputDir": output_dir,
            **dimensions,
        }
        resp = self._client.post("/api/v1/generate-fixture", json=payload, headers=self._headers())
        if resp.status_code >= 400:
            raise SolidWorksRemoteError(f"Generate fixture failed ({resp.status_code}): {resp.text}")
        data = resp.json()
        if not data.get("success", False):
            raise SolidWorksRemoteError(f"SolidWorks fixture generation error: {data.get('error')}")
        if data.get("assemblyPath"):
            self._document_map[fixture_name] = data["assemblyPath"]
        return data

    def download_artifact(self, remote_path: str, local_dest: str | Path) -> Path:
        resp = self._client.get(
            "/api/v1/artifact",
            params={"path": remote_path},
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            raise SolidWorksRemoteError(f"Artifact download failed ({resp.status_code}): {resp.text}")
        dest = Path(local_dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(resp.content)
        return dest

    def _build_snapshot_from_inspect(
        self,
        assembly_id: str,
        data: dict[str, Any],
        *,
        revision_id: str,
        parent_revision_id: str | None,
        version: int,
        step_path: str | None = None,
        stl_path: str | None = None,
    ) -> AssemblySnapshot:
        comp_map: dict[str, ComponentSpec] = {}
        for comp_name in data.get("components") or []:
            cid = _slug(str(comp_name))
            comp_map[cid] = ComponentSpec(id=cid, name=str(comp_name))

        for feat in data.get("features") or []:
            fname = str(feat.get("name", ""))
            if fname and comp_map:
                first_comp = next(iter(comp_map.values()))
                first_comp.feature_names.append(fname)

        for param in data.get("parameters") or []:
            comp_raw = str(param.get("componentName") or data.get("title") or "assembly")
            cid = _slug(comp_raw)
            if cid not in comp_map:
                comp_map[cid] = ComponentSpec(id=cid, name=comp_raw)
            pname = _slug(str(param.get("name") or param.get("fullName")))
            full_name = str(param.get("fullName", ""))
            val = float(param.get("valueMmOrDeg", 0.0))
            is_driven = bool(param.get("isDriven", False))
            # Keep deterministic lookup from qualified param -> SOLIDWORKS native full dimension name
            qname = f"{cid}.{pname}"
            self._native_dim_lookup[(assembly_id, qname)] = full_name
            comp_map[cid].parameters[pname] = ParameterSpec(
                name=pname,
                component=cid,
                value=val,
                unit=_parse_unit(str(param.get("unit", "mm"))),
                min_value=max(0.1, round(val * 0.25, 3)) if val > 0 else -1000.0,
                max_value=round(val * 3.0, 3) if val > 0 else 1000.0,
                protected=is_driven,
                description=f"Native SOLIDWORKS dimension {full_name}",
                native_dim_name=full_name,
            )

        if not comp_map:
            root_id = _slug(str(data.get("title") or assembly_id))
            comp_map[root_id] = ComponentSpec(id=root_id, name=str(data.get("title") or assembly_id))

        rebuild_errors = [str(e) for e in (data.get("rebuildErrors") or [])]
        return AssemblySnapshot(
            assembly_id=assembly_id,
            family="native_solidworks",
            revision_id=revision_id,
            parent_revision_id=parent_revision_id,
            version=version,
            backend=BackendKind.SOLIDWORKS,
            source_path=str(data.get("documentPath", "")),
            components=list(comp_map.values()),
            constraints=[],
            bounding_box=_map_bbox(data.get("boundingBox")),
            mass_properties=_map_mass_props(data.get("massProperties")),
            interferences=_map_interferences(data.get("interferences")),
            clearances=[],
            is_topologically_valid=len(rebuild_errors) == 0,
            rebuild_errors=rebuild_errors,
            step_path=step_path,
            stl_path=stl_path,
        )

    def inspect_assembly(
        self,
        assembly_id: str,
        revision_id: str | None = None,
    ) -> AssemblySnapshot:
        doc_path = self._resolve_document_path(assembly_id, revision_id=revision_id)
        resp = self._client.post(
            "/api/v1/inspect",
            json={"documentPath": doc_path},
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            raise SolidWorksRemoteError(f"Inspect failed ({resp.status_code}): {resp.text}")
        data = resp.json()
        rev_id = revision_id or self._head_revisions.get(assembly_id) or f"sw-rev-{uuid.uuid4().hex[:8]}"
        ver = self._versions.get(assembly_id, 1)
        self._head_revisions.setdefault(assembly_id, rev_id)
        self._versions.setdefault(assembly_id, ver)
        self._revision_paths[(assembly_id, rev_id)] = doc_path
        return self._build_snapshot_from_inspect(
            assembly_id,
            data,
            revision_id=rev_id,
            parent_revision_id=None,
            version=ver,
        )

    def apply_changes(
        self,
        assembly_id: str,
        edits: list[ParameterEditOp],
        base_revision_id: str | None = None,
        base_version: int | None = None,
        export_artifacts: bool = False,
    ) -> AssemblySnapshot:
        source_doc = self._resolve_document_path(assembly_id, revision_id=base_revision_id)
        parent_rev = base_revision_id or self._head_revisions.get(assembly_id)
        parent_ver = base_version if base_version is not None else self._versions.get(assembly_id, 1)
        new_rev = f"sw-rev-{uuid.uuid4().hex[:10]}"

        sw_edits = []
        for e in edits:
            native_name = self._native_dim_lookup.get((assembly_id, e.qualified_name), e.parameter)
            sw_edits.append(
                {
                    "parameterName": native_name,
                    "targetValue": float(e.target_value),
                    "unit": e.unit.value,
                }
            )

        payload = {
            "sourceDocumentPath": source_doc,
            "revisionId": new_rev,
            "edits": sw_edits,
            "exportStep": export_artifacts,
            "exportStl": export_artifacts,
            "checkInterference": True,
        }
        resp = self._client.post("/api/v1/apply", json=payload, headers=self._headers())
        if resp.status_code >= 400:
            raise SolidWorksRemoteError(f"Apply failed ({resp.status_code}): {resp.text}")
        apply_data = resp.json()
        if not apply_data.get("success", False):
            raise SolidWorksRemoteError(
                f"SolidWorks apply_changes failed: {apply_data.get('error') or apply_data.get('rebuildErrors')}"
            )

        working_doc = str(apply_data.get("workingDocumentPath") or source_doc)
        self._revision_paths[(assembly_id, new_rev)] = working_doc
        self._head_revisions[assembly_id] = new_rev
        self._versions[assembly_id] = parent_ver + 1

        # Re-inspect working document for full parameter table while preserving apply_data geometry/artifacts
        inspect_resp = self._client.post(
            "/api/v1/inspect",
            json={"documentPath": working_doc},
            headers=self._headers(),
        )
        if inspect_resp.status_code < 400:
            inspect_data = inspect_resp.json()
            snap = self._build_snapshot_from_inspect(
                assembly_id,
                inspect_data,
                revision_id=new_rev,
                parent_revision_id=parent_rev,
                version=parent_ver + 1,
                step_path=apply_data.get("stepPath"),
                stl_path=apply_data.get("stlPath"),
            )
            # Merge any apply-time interferences or rebuild errors
            if apply_data.get("interferences"):
                snap = snap.model_copy(
                    update={"interferences": _map_interferences(apply_data.get("interferences"))}
                )
            if apply_data.get("rebuildErrors"):
                errs = list(snap.rebuild_errors) + [str(e) for e in apply_data["rebuildErrors"]]
                snap = snap.model_copy(
                    update={"rebuild_errors": errs, "is_topologically_valid": len(errs) == 0}
                )
            return snap

        # Fallback if inspect unavailable after apply: build directly from apply_data
        after_vals = apply_data.get("afterValues") or {}
        comp_params: dict[str, ParameterSpec] = {}
        for dim_name, val in after_vals.items():
            pname = _slug(dim_name)
            comp_params[pname] = ParameterSpec(
                name=pname,
                component="assembly",
                value=float(val),
                min_value=0.0,
                max_value=max(1000.0, float(val) * 3.0),
                native_dim_name=dim_name,
            )
        rebuild_errors = [str(e) for e in (apply_data.get("rebuildErrors") or [])]
        return AssemblySnapshot(
            assembly_id=assembly_id,
            family="native_solidworks",
            revision_id=new_rev,
            parent_revision_id=parent_rev,
            version=parent_ver + 1,
            backend=BackendKind.SOLIDWORKS,
            source_path=working_doc,
            components=[ComponentSpec(id="assembly", name=assembly_id, parameters=comp_params)],
            constraints=[],
            bounding_box=_map_bbox(apply_data.get("boundingBox")),
            mass_properties=_map_mass_props(apply_data.get("massProperties")),
            interferences=_map_interferences(apply_data.get("interferences")),
            clearances=[],
            is_topologically_valid=bool(apply_data.get("rebuildSucceeded", True)) and len(rebuild_errors) == 0,
            rebuild_errors=rebuild_errors,
            step_path=apply_data.get("stepPath"),
            stl_path=apply_data.get("stlPath"),
        )

    def export_meshes(
        self,
        assembly_id: str,
        revision_id: str | None = None,
        output_dir: str | Path | None = None,
        export_step: bool = True,
        export_stl: bool = True,
    ) -> dict[str, Any]:
        source_doc = self._resolve_document_path(assembly_id, revision_id=revision_id)
        export_rev = f"sw-exp-{uuid.uuid4().hex[:8]}"
        resp = self._client.post(
            "/api/v1/apply",
            json={
                "sourceDocumentPath": source_doc,
                "revisionId": export_rev,
                "edits": [],
                "exportStep": export_step,
                "exportStl": export_stl,
                "checkInterference": False,
            },
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            raise SolidWorksRemoteError(f"Export failed ({resp.status_code}): {resp.text}")
        data = resp.json()
        if not data.get("success", False):
            raise SolidWorksRemoteError(f"SolidWorks export failed: {data.get('error')}")

        result: dict[str, Any] = {
            "remote_step_path": data.get("stepPath"),
            "remote_stl_path": data.get("stlPath"),
            "step_path": data.get("stepPath"),
            "stl_path": data.get("stlPath"),
            "component_stl_paths": {},
        }
        if output_dir is not None:
            out_dir = Path(output_dir)
            if export_step and data.get("stepPath"):
                local_step = self.download_artifact(data["stepPath"], out_dir / "assembly.step")
                result["step_path"] = str(local_step)
            if export_stl and data.get("stlPath"):
                local_stl = self.download_artifact(data["stlPath"], out_dir / "assembly.stl")
                result["stl_path"] = str(local_stl)
        return result

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
