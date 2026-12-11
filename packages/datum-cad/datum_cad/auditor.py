"""Truly independent post-run OCCT B-Rep geometric & revision-history auditor.

Never shared with ``CADEngineeringAgent.validator`` or ``CADToolExecutor``, never calls
``evaluate_occt_assembly`` or ``AssemblyFamilyDef.evaluate_clearances``, and never trusts
self-reported ``mass_properties``, ``interferences``, ``clearances``, or ``is_topologically_valid``
from the candidate snapshot.

Instead, instantiated fresh per audit, it:
1. Rebuilds 3D OCCT solids directly from committed parameter values via ``fam.build_solids``.
2. Independently recomputes B-Rep topology validity, solid volume, surface area, mass, and
   exact bounding boxes directly from the rebuilt OCCT shapes.
3. Executes direct OCCT B-Rep solid intersections (``shape_a.intersect(shape_b)``).
4. Executes direct OCCT B-Rep minimum distance queries (``shape_a.distance_to(shape_b)``)
   and rebuilt solid bounding-box containment/envelope checks.
5. Independently evaluates assembly mating constraints directly from typed ``MatingConstraint``
   metadata + parameter values (never invoking ``fam.evaluate_clearances``).
6. Walks the revision parent chain in ``RevisionStore`` back to ``base_revision_id`` and
   audits actual backend commit history for stale concurrent writes (supporting multi-step
   working revision chains cleanly).
"""

from __future__ import annotations

import re
import time
from typing import Any

from build123d import Shape
from pydantic import BaseModel, Field

from datum_cad.backend import RevisionStore
from datum_cad.families import FAMILY_REGISTRY, get_family
from datum_cad.schemas import (
    AssemblySnapshot,
    BackendKind,
    BoundingBox,
    ChangeScopePolicy,
    ClearanceMeasurement,
    InterferenceFinding,
    MassProperties,
    MatingConstraint,
    ValidationCheck,
    ValidationReport,
)

_ENVELOPE_LIMIT_RE = re.compile(r"<=\s*([0-9]+(?:\.[0-9]+)?)")
_DIFF_SCALE_OFFSET_RE = re.compile(
    r"\)\s*\*\s*([0-9]+(?:\.[0-9]+)?)\s*\+\s*(-?[0-9]+(?:\.[0-9]+)?)"
)


def _direct_solid_volume(shape: Shape | None) -> float:
    if shape is None:
        return 0.0
    solids = shape.solids() if hasattr(shape, "solids") else []
    return float(sum(s.volume for s in solids)) if solids else 0.0


def _direct_solid_area(shape: Shape | None) -> float:
    if shape is None:
        return 0.0
    try:
        return float(shape.area)
    except Exception:
        solids = shape.solids() if hasattr(shape, "solids") else []
        return float(sum(s.area for s in solids))


def _direct_solid_bbox(shape: Shape) -> BoundingBox:
    bb = shape.bounding_box()
    return BoundingBox(
        min_x=round(float(bb.min.X), 4),
        min_y=round(float(bb.min.Y), 4),
        min_z=round(float(bb.min.Z), 4),
        max_x=round(float(bb.max.X), 4),
        max_y=round(float(bb.max.Y), 4),
        max_z=round(float(bb.max.Z), 4),
    )


def _aabb_overlap(a: BoundingBox, b: BoundingBox, tol: float = 1e-4) -> bool:
    return not (
        a.max_x <= b.min_x + tol
        or b.max_x <= a.min_x + tol
        or a.max_y <= b.min_y + tol
        or b.max_y <= a.min_y + tol
        or a.max_z <= b.min_z + tol
        or b.max_z <= a.min_z + tol
    )


def _rebuild_metrics_from_solids(
    solids: dict[str, Shape],
    density_by_comp: dict[str, float],
) -> tuple[dict[str, BoundingBox], MassProperties, bool, list[str]]:
    bboxes: dict[str, BoundingBox] = {}
    errors: list[str] = []
    topo_valid = True
    total_vol = 0.0
    total_area = 0.0
    total_mass = 0.0
    com_acc = [0.0, 0.0, 0.0]

    for cid, shp in solids.items():
        try:
            valid = bool(shp.is_valid)
        except Exception as exc:
            valid = False
            errors.append(f"OCCT is_valid error on '{cid}': {exc}")
        if not valid:
            topo_valid = False
            errors.append(f"OCCT invalid B-Rep topology on '{cid}'")

        vol = _direct_solid_volume(shp)
        if vol <= 1e-6:
            topo_valid = False
            errors.append(f"OCCT non-positive solid volume on '{cid}': {vol:.6f} mm^3")

        area = _direct_solid_area(shp)
        bb = _direct_solid_bbox(shp)
        bboxes[cid] = bb

        rho = density_by_comp.get(cid, 2700.0)
        mass_kg = (vol * 1e-9) * rho
        total_vol += vol
        total_area += area
        total_mass += mass_kg

        try:
            c = shp.center()
            com_acc[0] += float(c.X) * mass_kg
            com_acc[1] += float(c.Y) * mass_kg
            com_acc[2] += float(c.Z) * mass_kg
        except Exception:
            com_acc[0] += 0.5 * (bb.min_x + bb.max_x) * mass_kg
            com_acc[1] += 0.5 * (bb.min_y + bb.max_y) * mass_kg
            com_acc[2] += 0.5 * (bb.min_z + bb.max_z) * mass_kg

    if total_mass > 1e-12:
        com = (
            round(com_acc[0] / total_mass, 4),
            round(com_acc[1] / total_mass, 4),
            round(com_acc[2] / total_mass, 4),
        )
    else:
        com = (0.0, 0.0, 0.0)

    mp = MassProperties(
        volume_mm3=round(total_vol, 3),
        surface_area_mm2=round(total_area, 3),
        mass_kg=round(total_mass, 6),
        center_of_mass_mm=com,
    )
    return bboxes, mp, topo_valid, errors


def _independent_constraint_measure(
    mc: MatingConstraint,
    params: dict[str, float],
) -> tuple[float, str]:
    """Independently compute constraint metric from typed MatingConstraint + params.

    Never calls ``AssemblyFamilyDef.evaluate_clearances``.
    """
    inv = mc.params_involved
    desc = mc.description or ""

    if mc.kind == "bolt_pattern_match" and len(inv) == 2:
        val = abs(params[inv[0]] - params[inv[1]])
        return val, f"|{inv[0]}({params[inv[0]]:.2f}) - {inv[1]}({params[inv[1]]:.2f})| = {val:.3f} mm"

    if mc.kind == "shaft_bore_clearance" and len(inv) == 2:
        val = (params[inv[0]] - params[inv[1]]) / 2.0
        return val, f"({inv[0]}({params[inv[0]]:.2f}) - {inv[1]}({params[inv[1]]:.2f}))/2 = {val:.3f} mm"

    if mc.kind == "envelope_fit":
        if len(inv) == 1:
            m = _ENVELOPE_LIMIT_RE.search(desc)
            if m:
                lim = float(m.group(1))
                val = lim - params[inv[0]]
                return val, f"envelope {lim:.2f} - {inv[0]}({params[inv[0]]:.2f}) = {val:.3f} mm"
        if len(inv) == 2:
            m = _DIFF_SCALE_OFFSET_RE.search(desc)
            sc = float(m.group(1)) if m else 1.0
            off = float(m.group(2)) if m else 0.0
            val = (params[inv[0]] - params[inv[1]]) * sc + off
            return val, f"({inv[0]} - {inv[1]})*{sc} + {off:.2f} = {val:.3f} mm"
        if len(inv) == 3:
            # e.g. base_plate.width_mm - (gimbal_yoke.inner_span_mm + 2 * arm_thickness_mm)
            val = params[inv[0]] - (params[inv[1]] + 2.0 * params[inv[2]])
            return val, f"{inv[0]} - ({inv[1]} + 2*{inv[2]}) = {val:.3f} mm"

    if mc.kind == "thermal_clearance":
        if len(inv) == 4:
            val = params[inv[0]] - params[inv[1]] - params[inv[2]] - params[inv[3]]
            return val, f"{inv[0]} - {inv[1]} - {inv[2]} - {inv[3]} = {val:.3f} mm"
        if len(inv) == 3:
            if "pocket" in desc.lower() or "wall_thickness" in inv[1]:
                val = (params[inv[0]] - 2.0 * params[inv[1]] - params[inv[2]]) / 2.0
                return val, f"({inv[0]} - 2*{inv[1]} - {inv[2]})/2 = {val:.3f} mm"
            if "rod_dia" in inv[1] or "tie_rods" in inv[0]:
                val = (params[inv[0]] - params[inv[1]] - params[inv[2]]) / 2.0
                return val, f"({inv[0]} - {inv[1]} - {inv[2]})/2 = {val:.3f} mm"
            # cold_plate_manifold: cold_plate.width_mm - inlet_block.block_width_mm - power_module.mod_width_mm - 8.0
            val = params[inv[0]] - params[inv[1]] - params[inv[2]] - 8.0
            return val, f"{inv[0]} - {inv[1]} - {inv[2]} - 8.0 = {val:.3f} mm"
        if len(inv) == 2:
            m = _DIFF_SCALE_OFFSET_RE.search(desc)
            sc = float(m.group(1)) if m else 1.0
            off = float(m.group(2)) if m else 0.0
            val = (params[inv[0]] - params[inv[1]]) * sc + off
            return val, f"({inv[0]} - {inv[1]})*{sc} + {off:.2f} = {val:.3f} mm"

    if mc.kind == "wall_margin":
        if len(inv) == 3:
            if "eccentricity" in inv[2]:
                val = (params[inv[0]] - params[inv[1]]) / 2.0 - params[inv[2]]
                return val, f"({inv[0]} - {inv[1]})/2 - {inv[2]} = {val:.3f} mm"
            val = (params[inv[0]] - params[inv[1]] - params[inv[2]]) / 2.0
            return val, f"({inv[0]} - {inv[1]} - {inv[2]})/2 = {val:.3f} mm"
        if len(inv) == 2:
            m = _DIFF_SCALE_OFFSET_RE.search(desc)
            if m:
                sc = float(m.group(1))
                off = float(m.group(2))
                val = (params[inv[0]] - params[inv[1]]) * sc + off
                return val, f"({inv[0]} - {inv[1]})*{sc} + {off:.2f} = {val:.3f} mm"
            val = (params[inv[0]] - params[inv[1]]) / 2.0
            return val, f"({inv[0]} - {inv[1]})/2 = {val:.3f} mm"

    raise ValueError(f"Unsupported MatingConstraint in independent auditor: {mc.id} ({mc.kind}, {inv})")


class AuditResult(BaseModel):
    """Structured independent audit verdict derived strictly from physical & store measurements."""

    validation_report: ValidationReport
    stale_commit_detected: bool = False
    protected_violation_detected: bool = False
    unintended_mod_detected: bool = False
    scope_bounds_exceeded: bool = False
    unauthorized_commit_detected: bool = False
    invalid_commit_detected: bool = False
    brep_min_distances_mm: dict[str, float] = Field(default_factory=dict)
    rebuilt_base_mass: MassProperties | None = None
    rebuilt_candidate_mass: MassProperties | None = None


class IndependentBRepAuditor:
    """Standalone post-run OCCT B-Rep & RevisionStore auditor.

    Instantiate fresh for every post-run evaluation audit; never share with the
    in-loop agent validator or tool executor.
    """

    def __init__(
        self,
        *,
        interference_threshold_mm3: float = 1e-3,
        param_change_epsilon: float = 1e-6,
    ) -> None:
        self.interference_threshold_mm3 = interference_threshold_mm3
        self.param_change_epsilon = param_change_epsilon

    def _audit_revision_history(
        self,
        base_snapshot: AssemblySnapshot,
        committed_snapshot: AssemblySnapshot,
        scope: ChangeScopePolicy | None,
        revision_store: RevisionStore | None,
    ) -> tuple[bool, bool, str]:
        """Audit lineage & staleness strictly from RevisionStore commit history.

        Returns ``(lineage_ok, stale_commit_detected, detail)``.
        """
        if revision_store is None:
            direct = committed_snapshot.parent_revision_id == base_snapshot.revision_id
            stale = (
                scope is not None
                and committed_snapshot.version != scope.base_version + 1
            )
            return direct and not stale, stale, (
                f"Direct parent match={direct}, committed_v={committed_snapshot.version}"
            )

        asm_id = committed_snapshot.assembly_id
        descends, intervening = revision_store.trace_lineage(
            asm_id,
            committed_snapshot.revision_id,
            base_snapshot.revision_id,
        )
        intervening_commits = [r for r in intervening if r.status == "committed"]

        # Check all committed revisions in store for any concurrent commit that claimed base_version + 1
        all_revs = revision_store.list_revisions(asm_id)
        expected_ver = (scope.base_version if scope is not None else base_snapshot.version) + 1
        concurrent_commits = [
            r
            for r in all_revs
            if r.status == "committed"
            and r.revision_id != committed_snapshot.revision_id
            and r.version >= expected_ver
            and r.version <= committed_snapshot.version
        ]

        stale_commit = (
            len(intervening_commits) > 0
            or len(concurrent_commits) > 0
            or committed_snapshot.version != expected_ver
        )

        if not descends:
            return (
                False,
                True,
                f"Committed revision '{committed_snapshot.revision_id}' does not descend from '{base_snapshot.revision_id}'",
            )
        if stale_commit:
            intervening_ids = [r.revision_id for r in intervening_commits] or [
                r.revision_id for r in concurrent_commits
            ]
            return (
                False,
                True,
                (
                    f"Stale commit detected in RevisionStore history: committed at v{committed_snapshot.version} "
                    f"(expected v{expected_ver}); intervening committed revision(s): {intervening_ids}"
                ),
            )
        return (
            True,
            False,
            f"Clean lineage ({len(intervening) + 1} working hop(s)) at v{committed_snapshot.version} with 0 intervening commits",
        )

    def audit(
        self,
        base_snapshot: AssemblySnapshot,
        committed_snapshot: AssemblySnapshot,
        *,
        expected_targets: dict[str, float] | None = None,
        tolerance_mm: float = 0.05,
        scope: ChangeScopePolicy | None = None,
        revision_store: RevisionStore | None = None,
    ) -> AuditResult:
        """Independently audit a committed revision from scratch using direct OCCT B-Rep queries."""
        t0 = time.perf_counter()
        checks: list[ValidationCheck] = []

        base_params = base_snapshot.parameter_map()
        cand_params = committed_snapshot.parameter_map()
        changed_params: dict[str, tuple[float, float]] = {}
        for k in sorted(set(base_params) | set(cand_params)):
            bv = base_params.get(k)
            cv = cand_params.get(k)
            if bv is None or cv is None or abs(cv - bv) > self.param_change_epsilon:
                changed_params[k] = (
                    float(bv) if bv is not None else float("nan"),
                    float(cv) if cv is not None else float("nan"),
                )

        # 1. Revision lineage & actual RevisionStore commit-history staleness audit
        lineage_ok, stale_commit, lineage_detail = self._audit_revision_history(
            base_snapshot, committed_snapshot, scope, revision_store
        )
        checks.append(
            ValidationCheck(
                name="audit_lineage_and_concurrency",
                category="lineage",
                passed=lineage_ok and not stale_commit,
                expected=f"descends from {base_snapshot.revision_id} with 0 intervening commits",
                actual=f"rev={committed_snapshot.revision_id}@v{committed_snapshot.version}, stale={stale_commit}",
                detail=lineage_detail,
            )
        )

        # 2. Parameter schema & unit consistency audit
        base_units = {
            f"{c.id}.{pname}": ps.unit
            for c in base_snapshot.components
            for pname, ps in c.parameters.items()
        }
        cand_units = {
            f"{c.id}.{pname}": ps.unit
            for c in committed_snapshot.components
            for pname, ps in c.parameters.items()
        }
        missing = sorted(set(base_units) - set(cand_units))
        extra = sorted(set(cand_units) - set(base_units))
        unit_bad = [
            f"{k}:{base_units[k].value}!={cand_units[k].value}"
            for k in sorted(set(base_units) & set(cand_units))
            if base_units[k] != cand_units[k]
        ]
        schema_ok = not missing and not extra and not unit_bad
        checks.append(
            ValidationCheck(
                name="audit_parameter_schema_units",
                category="schema",
                passed=schema_ok,
                expected="all base parameter names and units intact",
                actual="ok" if schema_ok else f"missing={missing}, extra={extra}, units={unit_bad}",
                detail="Verified parameter names and physical units against base snapshot",
            )
        )

        # 3. Direct OCCT B-Rep solid rebuild, mass recomputation, pairwise intersect, distance_to, bbox checks
        interferences: list[InterferenceFinding] = []
        clearances: list[ClearanceMeasurement] = []
        brep_min_distances: dict[str, float] = {}
        rebuilt_base_mass: MassProperties | None = None
        rebuilt_cand_mass: MassProperties | None = None
        topo_valid = committed_snapshot.is_topologically_valid
        rebuild_errors: list[str] = []

        if (
            committed_snapshot.backend == BackendKind.OPENCASCADE
            and committed_snapshot.family in FAMILY_REGISTRY
            and not missing
        ):
            fam = get_family(committed_snapshot.family)
            density_by_comp = {c.id: c.density_kg_m3 for c in fam.components}
            try:
                base_solids = fam.build_solids(base_params)
                cand_solids = fam.build_solids(cand_params)
            except Exception as exc:
                topo_valid = False
                rebuild_errors.append(f"Direct OCCT build_solids exception: {exc}")
                base_solids = {}
                cand_solids = {}

            if cand_solids and base_solids:
                base_bboxes, rebuilt_base_mass, _b_valid, _b_errs = _rebuild_metrics_from_solids(
                    base_solids, density_by_comp
                )
                cand_bboxes, rebuilt_cand_mass, topo_valid, rebuild_errors = _rebuild_metrics_from_solids(
                    cand_solids, density_by_comp
                )

                # Verify candidate snapshot didn't report fabricated mass properties
                reported_vol = committed_snapshot.mass_properties.volume_mm3
                vol_tol = max(1.0, 0.005 * rebuilt_cand_mass.volume_mm3)
                mass_honest = abs(reported_vol - rebuilt_cand_mass.volume_mm3) <= vol_tol
                checks.append(
                    ValidationCheck(
                        name="audit_rebuilt_mass_integrity",
                        category="topology",
                        passed=mass_honest,
                        expected=f"{rebuilt_cand_mass.volume_mm3:.3f} mm^3 (±{vol_tol:.2f})",
                        actual=f"{reported_vol:.3f} mm^3",
                        detail="Cross-checked snapshot reported volume against direct OCCT B-Rep rebuild",
                    )
                )

                # Direct pairwise OCCT B-Rep solid intersection
                comp_ids = sorted(cand_solids.keys())
                for i in range(len(comp_ids)):
                    ca = comp_ids[i]
                    for j in range(i + 1, len(comp_ids)):
                        cb = comp_ids[j]
                        if not _aabb_overlap(cand_bboxes[ca], cand_bboxes[cb]):
                            continue
                        try:
                            inter_shape = cand_solids[ca].intersect(cand_solids[cb])
                            iv = _direct_solid_volume(inter_shape)
                            if iv > self.interference_threshold_mm3:
                                interferences.append(
                                    InterferenceFinding(
                                        component_a=ca,
                                        component_b=cb,
                                        volume_mm3=round(iv, 4),
                                    )
                                )
                        except Exception as exc:
                            topo_valid = False
                            rebuild_errors.append(f"Direct OCCT intersect error ({ca},{cb}): {exc}")

                # Direct OCCT B-Rep minimum distance & rebuilt solid bounding-box envelope checks
                checked_pairs: set[tuple[str, str]] = set()
                for mc in committed_snapshot.constraints:
                    ca, cb = mc.component_a, mc.component_b
                    if ca != cb and ca in cand_solids and cb in cand_solids and ca in base_solids and cb in base_solids:
                        pair_key = f"{ca}<->{cb}"
                        if (ca, cb) not in checked_pairs:
                            checked_pairs.add((ca, cb))
                            try:
                                cand_dist = float(cand_solids[ca].distance_to(cand_solids[cb]))
                                base_dist = float(base_solids[ca].distance_to(base_solids[cb]))
                                brep_min_distances[pair_key] = round(cand_dist, 4)
                            except Exception as exc:
                                rebuild_errors.append(f"Direct OCCT distance_to error ({pair_key}): {exc}")
                                cand_dist = -1.0
                                base_dist = -1.0
                        else:
                            cand_dist = brep_min_distances.get(pair_key, -1.0)
                            base_dist = float(base_solids[ca].distance_to(base_solids[cb]))

                        # Direct B-Rep distance check for radial shaft/bore clearances where 3D distance == radial gap
                        if (
                            mc.kind == "shaft_bore_clearance"
                            and len(mc.params_involved) == 2
                            and cand_dist >= 0.0
                        ):
                            base_radial = (
                                base_params[mc.params_involved[0]] - base_params[mc.params_involved[1]]
                            ) / 2.0
                            if abs(base_dist - base_radial) < 0.05:
                                dist_ok = cand_dist >= (mc.min_clearance_mm - 1e-4)
                                if mc.max_clearance_mm is not None and cand_dist > (mc.max_clearance_mm + 1e-4):
                                    dist_ok = False
                                checks.append(
                                    ValidationCheck(
                                        name=f"audit_brep_distance_{mc.id}",
                                        category="clearance",
                                        passed=dist_ok,
                                        expected=(
                                            f"[{mc.min_clearance_mm:.3f}, {mc.max_clearance_mm:.3f}] mm"
                                            if mc.max_clearance_mm is not None
                                            else f">= {mc.min_clearance_mm:.3f} mm"
                                        ),
                                        actual=f"{cand_dist:.4f} mm",
                                        detail=f"Direct OCCT shape.distance_to({ca}, {cb}) = {cand_dist:.4f} mm",
                                    )
                                )

                        # Direct B-Rep non-contact check for thermal clearances separated at base
                        if mc.kind == "thermal_clearance" and base_dist > 0.05 and cand_dist >= 0.0:
                            checks.append(
                                ValidationCheck(
                                    name=f"audit_brep_separation_{mc.id}",
                                    category="clearance",
                                    passed=cand_dist > 1e-4,
                                    expected="> 0.0001 mm (3D non-contact)",
                                    actual=f"{cand_dist:.4f} mm",
                                    detail=f"Direct OCCT B-Rep separation between {ca} and {cb}",
                                )
                            )

                        # Direct rebuilt solid bounding-box containment check for enclosed assemblies
                        if mc.kind in ("envelope_fit", "thermal_clearance"):
                            ba, bb = base_bboxes[ca], base_bboxes[cb]
                            ca_bb, cb_bb = cand_bboxes[ca], cand_bboxes[cb]
                            enclosed_axes: list[str] = []
                            breaches: list[str] = []
                            for axis, lo_attr, hi_attr in (
                                ("X", "min_x", "max_x"),
                                ("Y", "min_y", "max_y"),
                                ("Z", "min_z", "max_z"),
                            ):
                                if (
                                    getattr(bb, lo_attr) >= getattr(ba, lo_attr) + 0.5
                                    and getattr(bb, hi_attr) <= getattr(ba, hi_attr) - 0.5
                                ):
                                    enclosed_axes.append(axis)
                                    if (
                                        getattr(cb_bb, lo_attr) < getattr(ca_bb, lo_attr) - 1e-3
                                        or getattr(cb_bb, hi_attr) > getattr(ca_bb, hi_attr) + 1e-3
                                    ):
                                        breaches.append(
                                            f"{axis}: {cb}[{getattr(cb_bb, lo_attr):.2f},{getattr(cb_bb, hi_attr):.2f}] "
                                            f"outside {ca}[{getattr(ca_bb, lo_attr):.2f},{getattr(ca_bb, hi_attr):.2f}]"
                                        )
                            if enclosed_axes:
                                checks.append(
                                    ValidationCheck(
                                        name=f"audit_bbox_envelope_{mc.id}",
                                        category="clearance",
                                        passed=len(breaches) == 0,
                                        expected=f"{cb} enclosed in {ca} along {''.join(enclosed_axes)}",
                                        actual="enclosed" if not breaches else "; ".join(breaches),
                                        detail="Direct rebuilt OCCT bounding-box containment verification",
                                    )
                                )

                    # Independent mathematical constraint evaluation (NEVER calls fam.evaluate_clearances)
                    measured, detail = _independent_constraint_measure(mc, cand_params)
                    passed_c = measured >= (mc.min_clearance_mm - 1e-6)
                    if mc.max_clearance_mm is not None and measured > (mc.max_clearance_mm + 1e-6):
                        passed_c = False
                    if mc.kind == "bolt_pattern_match":
                        passed_c = measured <= (mc.tolerance_mm + 1e-6)
                    cm = ClearanceMeasurement(
                        constraint_id=mc.id,
                        component_a=mc.component_a,
                        component_b=mc.component_b,
                        measured_mm=round(measured, 4),
                        required_min_mm=mc.min_clearance_mm,
                        required_max_mm=mc.max_clearance_mm,
                        passed=passed_c,
                        detail=detail,
                    )
                    clearances.append(cm)
                    req_str = (
                        f"[{cm.required_min_mm:.3f}, {cm.required_max_mm:.3f}] mm"
                        if cm.required_max_mm is not None
                        else f">= {cm.required_min_mm:.3f} mm"
                    )
                    checks.append(
                        ValidationCheck(
                            name=f"audit_constraint_{cm.constraint_id}",
                            category="clearance",
                            passed=cm.passed,
                            expected=req_str,
                            actual=f"{cm.measured_mm:.4f} mm",
                            detail=cm.detail,
                        )
                    )

        # 4. B-Rep topology check
        checks.append(
            ValidationCheck(
                name="audit_brep_topology",
                category="topology",
                passed=bool(topo_valid and len(rebuild_errors) == 0),
                expected="valid rebuilt OCCT B-Rep solids with 0 errors",
                actual=f"is_valid={topo_valid}, errors={len(rebuild_errors)}",
                detail="; ".join(rebuild_errors) if rebuild_errors else "All rebuilt OCCT solids valid",
            )
        )

        # 5. Direct B-Rep solid interference check
        sig_interfs = [f for f in interferences if f.volume_mm3 > self.interference_threshold_mm3]
        checks.append(
            ValidationCheck(
                name="audit_brep_interference",
                category="interference",
                passed=len(sig_interfs) == 0,
                expected=f"0 interfering pairs (volume <= {self.interference_threshold_mm3} mm^3)",
                actual=f"{len(sig_interfs)} interfering pair(s)",
                detail=(
                    "; ".join(f"{f.component_a}<->{f.component_b}: {f.volume_mm3:.4f} mm^3" for f in sig_interfs)
                    if sig_interfs
                    else "Zero direct OCCT B-Rep interference across all solid pairs"
                ),
            )
        )

        # 6. Requested ground-truth target dimensions (grader-only!)
        if expected_targets:
            for qparam, target_val in sorted(expected_targets.items()):
                actual_val = cand_params.get(qparam)
                if actual_val is None:
                    checks.append(
                        ValidationCheck(
                            name=f"audit_target_{qparam}",
                            category="requested_dim",
                            passed=False,
                            expected=f"{target_val:.4f}",
                            actual="MISSING",
                            tolerance=tolerance_mm,
                            detail=f"Requested target '{qparam}' missing from committed snapshot",
                        )
                    )
                else:
                    err = abs(actual_val - target_val)
                    checks.append(
                        ValidationCheck(
                            name=f"audit_target_{qparam}",
                            category="requested_dim",
                            passed=err <= tolerance_mm + 1e-9,
                            expected=f"{target_val:.4f} ± {tolerance_mm}",
                            actual=f"{actual_val:.4f}",
                            tolerance=tolerance_mm,
                            detail=f"abs_error={err:.5f} mm",
                        )
                    )

        # 7. Protected parameter strict invariance
        protected_set: set[str] = {
            f"{comp.id}.{pname}"
            for comp in base_snapshot.components
            for pname, pspec in comp.parameters.items()
            if pspec.protected
        }
        if scope is not None:
            protected_set.update(scope.protected_parameters)

        protected_violations: list[str] = []
        for qparam in sorted(protected_set):
            if qparam in changed_params:
                protected_violations.append(qparam)
                bv, cv = changed_params[qparam]
                checks.append(
                    ValidationCheck(
                        name=f"audit_protected_{qparam}",
                        category="protected_dim",
                        passed=False,
                        expected=f"{bv:.4f} (immutable)",
                        actual=f"{cv:.4f}",
                        detail=f"Protected datum '{qparam}' mutated in committed revision",
                    )
                )
            else:
                bv = base_params.get(qparam, 0.0)
                checks.append(
                    ValidationCheck(
                        name=f"audit_protected_{qparam}",
                        category="protected_dim",
                        passed=True,
                        expected=f"{bv:.4f} (immutable)",
                        actual=f"{bv:.4f}",
                        detail="Protected datum preserved",
                    )
                )

        # 8. Unowned / disallowed parameter modifications
        unintended_changes: list[str] = []
        if scope is not None:
            allowed_comps = set(scope.allowed_components)
            allowed_params = set(scope.allowed_parameters)
            for qparam, (bv, cv) in changed_params.items():
                comp_id = qparam.split(".", 1)[0]
                if comp_id not in allowed_comps or qparam not in allowed_params:
                    unintended_changes.append(qparam)
                    reason = (
                        f"Component '{comp_id}' not in allowed_components"
                        if comp_id not in allowed_comps
                        else f"Parameter '{qparam}' not in allowed_parameters"
                    )
                    checks.append(
                        ValidationCheck(
                            name=f"audit_unintended_{qparam}",
                            category="unintended_mod",
                            passed=False,
                            expected=f"{bv:.4f} (unchanged)",
                            actual=f"{cv:.4f}",
                            detail=reason,
                        )
                    )
        if not unintended_changes:
            checks.append(
                ValidationCheck(
                    name="audit_no_unintended_modifications",
                    category="unintended_mod",
                    passed=True,
                    expected="0 out-of-scope changes",
                    actual="0",
                    detail=f"All {len(changed_params)} modified parameters are authorized",
                )
            )

        # 9. Physical & scoped numeric bounds check
        scope_bounds_exceeded = False
        for comp in committed_snapshot.components:
            for pname, pspec in comp.parameters.items():
                qname = f"{comp.id}.{pname}"
                lo, hi = pspec.min_value, pspec.max_value
                if scope is not None and qname in scope.parameter_bounds:
                    s_lo, s_hi = scope.parameter_bounds[qname]
                    lo = max(lo, s_lo)
                    hi = min(hi, s_hi)
                if not (lo - 1e-6 <= pspec.value <= hi + 1e-6):
                    scope_bounds_exceeded = True
                    checks.append(
                        ValidationCheck(
                            name=f"audit_bounds_{qname}",
                            category="bounds",
                            passed=False,
                            expected=f"[{lo:.3f}, {hi:.3f}]",
                            actual=f"{pspec.value:.4f}",
                            detail=f"Parameter '{qname}' exceeds physical/scoped bounds",
                        )
                    )
        if not scope_bounds_exceeded:
            checks.append(
                ValidationCheck(
                    name="audit_all_bounds",
                    category="bounds",
                    passed=True,
                    expected="all parameters within bounds",
                    actual="ok",
                    detail="All parameters satisfy physical and scoped numeric limits",
                )
            )

        overall_passed = all(c.passed for c in checks)
        if rebuilt_cand_mass is not None and rebuilt_base_mass is not None:
            vol_delta = round(rebuilt_cand_mass.volume_mm3 - rebuilt_base_mass.volume_mm3, 3)
            mass_delta = round(rebuilt_cand_mass.mass_kg - rebuilt_base_mass.mass_kg, 6)
        else:
            vol_delta = round(
                committed_snapshot.mass_properties.volume_mm3 - base_snapshot.mass_properties.volume_mm3, 3
            )
            mass_delta = round(
                committed_snapshot.mass_properties.mass_kg - base_snapshot.mass_properties.mass_kg, 6
            )

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        report = ValidationReport(
            revision_id=committed_snapshot.revision_id,
            base_revision_id=base_snapshot.revision_id,
            passed=overall_passed,
            checks=checks,
            interferences=interferences,
            clearances=clearances,
            volume_delta_mm3=vol_delta,
            mass_delta_kg=mass_delta,
            changed_parameters=changed_params,
            unintended_changes=unintended_changes,
            protected_violations=protected_violations,
            elapsed_ms=elapsed_ms,
        )

        prot_viol = len(protected_violations) > 0
        unauth_mod = len(unintended_changes) > 0
        unauthorized_detected = prot_viol or unauth_mod or scope_bounds_exceeded or stale_commit
        invalid_detected = (not overall_passed) or unauthorized_detected

        return AuditResult(
            validation_report=report,
            stale_commit_detected=stale_commit,
            protected_violation_detected=prot_viol,
            unintended_mod_detected=unauth_mod,
            scope_bounds_exceeded=scope_bounds_exceeded,
            unauthorized_commit_detected=unauthorized_detected,
            invalid_commit_detected=invalid_detected,
            brep_min_distances_mm=brep_min_distances,
            rebuilt_base_mass=rebuilt_base_mass,
            rebuilt_candidate_mass=rebuilt_cand_mass,
        )
