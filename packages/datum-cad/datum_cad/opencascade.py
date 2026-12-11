"""Portable OpenCASCADE (build123d / OCCT) parametric CAD backend."""

from __future__ import annotations

import copy
import uuid
from pathlib import Path
from typing import Any

from build123d import Compound, Shape, export_step, export_stl

from datum_cad.backend import (
    CADBackend,
    RevisionRecord,
    RevisionStore,
    StaleRevisionError,
)
from datum_cad.families import AssemblyFamilyDef, get_family
from datum_cad.schemas import (
    AssemblySnapshot,
    BackendKind,
    BoundingBox,
    ComponentSpec,
    InterferenceFinding,
    MassProperties,
    ParameterEditOp,
)


def _shape_volume(shape: Shape | None) -> float:
    if shape is None:
        return 0.0
    solids = shape.solids() if hasattr(shape, "solids") else []
    if not solids:
        return 0.0
    return float(sum(s.volume for s in solids))


def _shape_area(shape: Shape | None) -> float:
    if shape is None:
        return 0.0
    try:
        return float(shape.area)
    except Exception:
        return float(sum(s.area for s in shape.solids()))


def _shape_bbox(shape: Shape) -> BoundingBox:
    bb = shape.bounding_box()
    return BoundingBox(
        min_x=round(float(bb.min.X), 4),
        min_y=round(float(bb.min.Y), 4),
        min_z=round(float(bb.min.Z), 4),
        max_x=round(float(bb.max.X), 4),
        max_y=round(float(bb.max.Y), 4),
        max_z=round(float(bb.max.Z), 4),
    )


def _bboxes_overlap(a: BoundingBox, b: BoundingBox, tol: float = 1e-4) -> bool:
    return not (
        a.max_x <= b.min_x + tol
        or b.max_x <= a.min_x + tol
        or a.max_y <= b.min_y + tol
        or b.max_y <= a.min_y + tol
        or a.max_z <= b.min_z + tol
        or b.max_z <= a.min_z + tol
    )


def evaluate_occt_assembly(
    family_def: AssemblyFamilyDef,
    params: dict[str, float],
    interference_threshold_mm3: float = 1e-3,
) -> tuple[
    dict[str, Shape],
    BoundingBox,
    dict[str, BoundingBox],
    MassProperties,
    list[InterferenceFinding],
    bool,
    list[str],
]:
    """Build real 3D OCCT solids for a family and compute exact B-Rep metrics."""
    rebuild_errors: list[str] = []
    try:
        solids = family_def.build_solids(params)
    except Exception as exc:
        empty_bb = BoundingBox(min_x=0.0, min_y=0.0, min_z=0.0, max_x=0.0, max_y=0.0, max_z=0.0)
        empty_mp = MassProperties(
            volume_mm3=0.0,
            surface_area_mm2=0.0,
            mass_kg=0.0,
            center_of_mass_mm=(0.0, 0.0, 0.0),
        )
        return {}, empty_bb, {}, empty_mp, [], False, [f"OCCT rebuild exception: {exc}"]

    comp_bboxes: dict[str, BoundingBox] = {}
    is_valid = True
    total_vol = 0.0
    total_area = 0.0
    total_mass_kg = 0.0
    weighted_com = [0.0, 0.0, 0.0]

    density_by_comp = {c.id: c.density_kg_m3 for c in family_def.components}

    for cid, shape in solids.items():
        try:
            shape_valid = bool(shape.is_valid)
        except Exception as exc:
            shape_valid = False
            rebuild_errors.append(f"Validity check failed for '{cid}': {exc}")
        if not shape_valid:
            is_valid = False
            rebuild_errors.append(f"Component '{cid}' has invalid B-Rep topology")

        vol = _shape_volume(shape)
        if vol <= 1e-6:
            is_valid = False
            rebuild_errors.append(f"Component '{cid}' collapsed to non-positive volume ({vol:.6f} mm^3)")
        area = _shape_area(shape)
        bb = _shape_bbox(shape)
        comp_bboxes[cid] = bb

        density = density_by_comp.get(cid, 2700.0)
        mass_kg = (vol * 1e-9) * density
        total_vol += vol
        total_area += area
        total_mass_kg += mass_kg

        try:
            c_vec = shape.center()
            weighted_com[0] += float(c_vec.X) * mass_kg
            weighted_com[1] += float(c_vec.Y) * mass_kg
            weighted_com[2] += float(c_vec.Z) * mass_kg
        except Exception:
            cx = 0.5 * (bb.min_x + bb.max_x)
            cy = 0.5 * (bb.min_y + bb.max_y)
            cz = 0.5 * (bb.min_z + bb.max_z)
            weighted_com[0] += cx * mass_kg
            weighted_com[1] += cy * mass_kg
            weighted_com[2] += cz * mass_kg

    if comp_bboxes:
        asm_bb = BoundingBox(
            min_x=min(b.min_x for b in comp_bboxes.values()),
            min_y=min(b.min_y for b in comp_bboxes.values()),
            min_z=min(b.min_z for b in comp_bboxes.values()),
            max_x=max(b.max_x for b in comp_bboxes.values()),
            max_y=max(b.max_y for b in comp_bboxes.values()),
            max_z=max(b.max_z for b in comp_bboxes.values()),
        )
    else:
        asm_bb = BoundingBox(min_x=0.0, min_y=0.0, min_z=0.0, max_x=0.0, max_y=0.0, max_z=0.0)

    if total_mass_kg > 1e-12:
        com = (
            round(weighted_com[0] / total_mass_kg, 4),
            round(weighted_com[1] / total_mass_kg, 4),
            round(weighted_com[2] / total_mass_kg, 4),
        )
    else:
        com = (0.0, 0.0, 0.0)

    mass_props = MassProperties(
        volume_mm3=round(total_vol, 3),
        surface_area_mm2=round(total_area, 3),
        mass_kg=round(total_mass_kg, 6),
        center_of_mass_mm=com,
    )

    # Real pairwise 3D B-Rep intersection check with exact AABB pre-filter
    interferences: list[InterferenceFinding] = []
    comp_ids = list(solids.keys())
    for i in range(len(comp_ids)):
        ca = comp_ids[i]
        for j in range(i + 1, len(comp_ids)):
            cb = comp_ids[j]
            if not _bboxes_overlap(comp_bboxes[ca], comp_bboxes[cb]):
                continue
            try:
                inter = solids[ca].intersect(solids[cb])
                iv = _shape_volume(inter)
                if iv > interference_threshold_mm3:
                    interferences.append(
                        InterferenceFinding(
                            component_a=ca,
                            component_b=cb,
                            volume_mm3=round(iv, 4),
                        )
                    )
            except Exception as exc:
                rebuild_errors.append(f"B-Rep intersection error ({ca} vs {cb}): {exc}")

    return solids, asm_bb, comp_bboxes, mass_props, interferences, is_valid, rebuild_errors


def _components_with_values(family_def: AssemblyFamilyDef, params: dict[str, float]) -> list[ComponentSpec]:
    comps: list[ComponentSpec] = []
    for c in family_def.components:
        c_copy = copy.deepcopy(c)
        for pname, pspec in c_copy.parameters.items():
            qname = f"{c.id}.{pname}"
            if qname in params:
                pspec.value = float(params[qname])
        comps.append(c_copy)
    return comps


class OpenCascadeBackend(CADBackend):
    """Real 3D OpenCASCADE CAD backend with isolated RevisionStore management."""

    def __init__(self, revision_store: RevisionStore | None = None) -> None:
        self._owns_store = revision_store is None
        self.store = revision_store or RevisionStore()
        self._assembly_families: dict[str, str] = {}

    def register_assembly(
        self,
        assembly_id: str,
        family_id: str,
        parameter_overrides: dict[str, float] | None = None,
        export_artifacts: bool = False,
    ) -> AssemblySnapshot:
        """Instantiate an assembly from one of the 30 OCCT families and initialize its immutable source."""
        family_def = get_family(family_id)
        self._assembly_families[assembly_id] = family_id

        params = family_def.default_parameters()
        if parameter_overrides:
            for k, v in parameter_overrides.items():
                if k in params:
                    params[k] = float(v)

        source_rev_id = f"rev-src-{uuid.uuid4().hex[:8]}"
        _, rev_dir = self.store.allocate_revision_dir(assembly_id, revision_id=source_rev_id)
        snapshot = self._build_snapshot(
            assembly_id=assembly_id,
            family_def=family_def,
            params=params,
            revision_id=source_rev_id,
            parent_revision_id=None,
            version=1,
            rev_dir=rev_dir,
            export_artifacts=export_artifacts,
        )
        self.store.initialize_source(snapshot)
        return snapshot

    def _resolve_family(self, assembly_id: str, snapshot: AssemblySnapshot | None = None) -> AssemblyFamilyDef:
        if assembly_id in self._assembly_families:
            return get_family(self._assembly_families[assembly_id])
        if snapshot is not None:
            self._assembly_families[assembly_id] = snapshot.family
            return get_family(snapshot.family)
        head = self.store.get_head(assembly_id)
        self._assembly_families[assembly_id] = head.family
        return get_family(head.family)

    def _build_snapshot(
        self,
        assembly_id: str,
        family_def: AssemblyFamilyDef,
        params: dict[str, float],
        revision_id: str,
        parent_revision_id: str | None,
        version: int,
        rev_dir: Path,
        export_artifacts: bool = False,
    ) -> AssemblySnapshot:
        solids, asm_bb, comp_bboxes, mass_props, interferences, is_valid, rebuild_errors = (
            evaluate_occt_assembly(family_def, params)
        )
        clearances = family_def.evaluate_clearances(params, comp_bboxes)
        components = _components_with_values(family_def, params)

        step_path: str | None = None
        stl_path: str | None = None
        comp_stls: dict[str, str] = {}

        if export_artifacts and solids:
            exported = self._export_solids(solids, rev_dir, write_step=True, write_stl=True)
            step_path = exported["step_path"]
            stl_path = exported["stl_path"]
            comp_stls = exported["component_stl_paths"]

        return AssemblySnapshot(
            assembly_id=assembly_id,
            family=family_def.family_id,
            revision_id=revision_id,
            parent_revision_id=parent_revision_id,
            version=version,
            backend=BackendKind.OPENCASCADE,
            source_path=str(self.store.root_dir / assembly_id / "source"),
            components=components,
            constraints=family_def.constraints,
            bounding_box=asm_bb,
            component_bboxes=comp_bboxes,
            mass_properties=mass_props,
            interferences=interferences,
            clearances=clearances,
            is_topologically_valid=is_valid,
            rebuild_errors=rebuild_errors,
            step_path=step_path,
            stl_path=stl_path,
            component_stl_paths=comp_stls,
        )

    def _export_solids(
        self,
        solids: dict[str, Shape],
        output_dir: Path,
        write_step: bool = True,
        write_stl: bool = True,
    ) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        step_path: str | None = None
        stl_path: str | None = None
        comp_stls: dict[str, str] = {}

        all_shapes = list(solids.values())
        combined = Compound(all_shapes)
        if write_step:
            sp = output_dir / "assembly.step"
            export_step(combined, str(sp))
            step_path = str(sp)
        if write_stl:
            mp = output_dir / "assembly.stl"
            export_stl(combined, str(mp), tolerance=0.15, angular_tolerance=0.25)
            stl_path = str(mp)
            for cid, shp in solids.items():
                cp = output_dir / f"{cid}.stl"
                export_stl(shp, str(cp), tolerance=0.15, angular_tolerance=0.25)
                comp_stls[cid] = str(cp)

        return {
            "step_path": step_path,
            "stl_path": stl_path,
            "component_stl_paths": comp_stls,
        }

    def inspect_assembly(
        self,
        assembly_id: str,
        revision_id: str | None = None,
    ) -> AssemblySnapshot:
        return self.store.load_snapshot(assembly_id, revision_id=revision_id)

    def apply_changes(
        self,
        assembly_id: str,
        edits: list[ParameterEditOp],
        base_revision_id: str | None = None,
        base_version: int | None = None,
        export_artifacts: bool = False,
        parent_revision_id: str | None = None,
    ) -> AssemblySnapshot:
        head = self.store.get_head(assembly_id)
        if base_version is not None and head.version != base_version:
            raise StaleRevisionError(
                assembly_id=assembly_id,
                expected_version=base_version,
                actual_version=head.version,
                expected_revision_id=base_revision_id,
                actual_revision_id=head.head_revision_id,
            )
        if base_revision_id is not None and head.head_revision_id != base_revision_id:
            raise StaleRevisionError(
                assembly_id=assembly_id,
                expected_version=base_version or head.version,
                actual_version=head.version,
                expected_revision_id=base_revision_id,
                actual_revision_id=head.head_revision_id,
            )

        source_rev_id = parent_revision_id or head.head_revision_id
        if parent_revision_id is not None and parent_revision_id != head.head_revision_id:
            descends, intervening = self.store.trace_lineage(
                assembly_id, parent_revision_id, head.head_revision_id
            )
            if not descends or any(r.status == "committed" for r in intervening):
                raise StaleRevisionError(
                    assembly_id=assembly_id,
                    expected_version=base_version or head.version,
                    actual_version=head.version,
                    expected_revision_id=parent_revision_id,
                    actual_revision_id=head.head_revision_id,
                )

        base_snap = self.store.load_snapshot(assembly_id, revision_id=source_rev_id)
        family_def = self._resolve_family(assembly_id, base_snap)
        params = base_snap.parameter_map()

        for edit in edits:
            qname = edit.qualified_name
            if qname not in params:
                raise KeyError(
                    f"Unknown parameter '{qname}' on assembly '{assembly_id}' (family '{family_def.family_id}')"
                )
            params[qname] = float(edit.target_value)

        new_rev_id, rev_dir = self.store.allocate_revision_dir(assembly_id)
        new_snap = self._build_snapshot(
            assembly_id=assembly_id,
            family_def=family_def,
            params=params,
            revision_id=new_rev_id,
            parent_revision_id=base_snap.revision_id,
            version=head.version + 1,
            rev_dir=rev_dir,
            export_artifacts=export_artifacts,
        )
        self.store.save_working_revision(new_snap, rev_dir, status="working")
        return new_snap

    def stage_revision(self, assembly_id: str, revision_id: str) -> RevisionRecord:
        return self.store.stage_revision(assembly_id, revision_id)

    def commit_revision(
        self,
        assembly_id: str,
        revision_id: str,
        expected_base_version: int,
        expected_base_revision_id: str | None = None,
        approved_by: str | None = None,
        commit_message: str = "",
    ) -> RevisionRecord:
        return self.store.commit_revision(
            assembly_id=assembly_id,
            revision_id=revision_id,
            expected_base_version=expected_base_version,
            expected_base_revision_id=expected_base_revision_id,
            approved_by=approved_by,
            commit_message=commit_message,
        )

    def rollback_to_revision(
        self,
        assembly_id: str,
        target_revision_id: str,
        reason: str = "rollback",
    ) -> RevisionRecord:
        return self.store.rollback_to_revision(assembly_id, target_revision_id, reason=reason)

    def export_meshes(
        self,
        assembly_id: str,
        revision_id: str | None = None,
        output_dir: str | Path | None = None,
        export_step: bool = True,
        export_stl: bool = True,
    ) -> dict[str, Any]:
        snap = self.store.load_snapshot(assembly_id, revision_id=revision_id)
        family_def = self._resolve_family(assembly_id, snap)
        params = snap.parameter_map()
        solids = family_def.build_solids(params)

        if output_dir is None:
            rec = self.store.get_revision_record(assembly_id, snap.revision_id)
            out_path = Path(rec.working_dir)
        else:
            out_path = Path(output_dir)

        exported = self._export_solids(
            solids, out_path, write_step=export_step, write_stl=export_stl
        )
        if output_dir is None:
            updated_snap = snap.model_copy(
                update={
                    "step_path": exported["step_path"] or snap.step_path,
                    "stl_path": exported["stl_path"] or snap.stl_path,
                    "component_stl_paths": exported["component_stl_paths"] or snap.component_stl_paths,
                }
            )
            rec = self.store.get_revision_record(assembly_id, snap.revision_id)
            self.store.save_working_revision(updated_snap, out_path, status=rec.status)
        return exported

    def close(self) -> None:
        if self._owns_store:
            self.store.close()
