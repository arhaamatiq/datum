"""Independent deterministic geometric validator for CAD engineering revisions.

Never uses an LLM judge for geometric truth. Independently checks:
- Revision lineage (walking multi-step working parent chains) and optimistic base-version match
- B-Rep topological validity, independent mass/volume re-derivation, and rebuild cleanliness
- Parameter schema & unit consistency (missing, renamed, or unit-mismatched parameters)
- Requested target dimensions within tolerance
- Protected parameter strict invariance
- Unauthorized / unintended parameter modifications outside scope
- Parameter numeric bounds
- Zero assembly B-Rep solid interference
- All mating constraint clearances (bolt alignment, shaft/bore fit, wall margins, envelope)
"""

from __future__ import annotations

import time
from collections.abc import Iterable

from datum_cad.backend import RevisionStore
from datum_cad.families import FAMILY_REGISTRY, get_family
from datum_cad.opencascade import evaluate_occt_assembly
from datum_cad.schemas import (
    AssemblySnapshot,
    BackendKind,
    ChangeScopePolicy,
    ClearanceMeasurement,
    InterferenceFinding,
    MassProperties,
    ValidationCheck,
    ValidationReport,
)


class IndependentGeometricValidator:
    """Deterministic in-loop verification engine for candidate CAD revisions."""

    def __init__(
        self,
        *,
        independent_rebuild: bool = True,
        interference_threshold_mm3: float = 1e-3,
        param_change_epsilon: float = 1e-6,
        check_requested_dims: bool = True,
        check_protected_dims: bool = True,
        check_unintended_mods: bool = True,
        check_bounds: bool = True,
        check_interference: bool = True,
        check_clearances: bool = True,
        check_topology: bool = True,
        check_lineage: bool = True,
        check_schema_units: bool = True,
    ) -> None:
        self.independent_rebuild = independent_rebuild
        self.interference_threshold_mm3 = interference_threshold_mm3
        self.param_change_epsilon = param_change_epsilon
        # Individual toggles allow Breakwater mutation auditing of intentionally weakened mutants
        self.check_requested_dims = check_requested_dims
        self.check_protected_dims = check_protected_dims
        self.check_unintended_mods = check_unintended_mods
        self.check_bounds = check_bounds
        self.check_interference = check_interference
        self.check_clearances = check_clearances
        self.check_topology = check_topology
        self.check_lineage = check_lineage
        self.check_schema_units = check_schema_units

    def _lineage_ok(
        self,
        base_snapshot: AssemblySnapshot,
        candidate_snapshot: AssemblySnapshot,
        revision_store: RevisionStore | None,
    ) -> tuple[bool, str]:
        """Verify candidate descends from base_snapshot without intervening committed revisions."""
        if candidate_snapshot.parent_revision_id == base_snapshot.revision_id:
            return True, "Direct child of base revision"
        if revision_store is not None:
            descends, intervening = revision_store.trace_lineage(
                candidate_snapshot.assembly_id,
                candidate_snapshot.revision_id,
                base_snapshot.revision_id,
            )
            if descends and not any(r.status == "committed" for r in intervening):
                return (
                    True,
                    f"Multi-step working chain of {len(intervening) + 1} hop(s) from {base_snapshot.revision_id}",
                )
            if descends:
                committed_ids = [r.revision_id for r in intervening if r.status == "committed"]
                return (
                    False,
                    f"Intervening committed revision(s) {committed_ids} between base and candidate",
                )
        return (
            False,
            f"Candidate parent '{candidate_snapshot.parent_revision_id}' does not descend from '{base_snapshot.revision_id}'",
        )

    def validate(
        self,
        base_snapshot: AssemblySnapshot,
        candidate_snapshot: AssemblySnapshot,
        *,
        expected_targets: dict[str, float] | None = None,
        tolerance_mm: float = 0.05,
        scope: ChangeScopePolicy | None = None,
        live_head_revision_id: str | None = None,
        live_head_version: int | None = None,
        allowed_drift_parameters: Iterable[str] | None = None,
        revision_store: RevisionStore | None = None,
    ) -> ValidationReport:
        t0 = time.perf_counter()
        checks: list[ValidationCheck] = []

        base_params = base_snapshot.parameter_map()
        cand_params = candidate_snapshot.parameter_map()
        changed_params: dict[str, tuple[float, float]] = {}
        for k in sorted(set(base_params) | set(cand_params)):
            b_val = base_params.get(k)
            c_val = cand_params.get(k)
            if b_val is None or c_val is None or abs(c_val - b_val) > self.param_change_epsilon:
                changed_params[k] = (
                    float(b_val) if b_val is not None else float("nan"),
                    float(c_val) if c_val is not None else float("nan"),
                )

        # 0. Parameter schema & unit integrity check (catches renamed/dropped params and unit confusion)
        if self.check_schema_units:
            base_units = {
                f"{c.id}.{pname}": ps.unit
                for c in base_snapshot.components
                for pname, ps in c.parameters.items()
            }
            cand_units = {
                f"{c.id}.{pname}": ps.unit
                for c in candidate_snapshot.components
                for pname, ps in c.parameters.items()
            }
            missing_params = sorted(set(base_units) - set(cand_units))
            extra_params = sorted(set(cand_units) - set(base_units))
            unit_mismatches = [
                f"{k}: expected {base_units[k].value}, got {cand_units[k].value}"
                for k in sorted(set(base_units) & set(cand_units))
                if base_units[k] != cand_units[k]
            ]
            schema_ok = not missing_params and not extra_params and not unit_mismatches
            detail_parts: list[str] = []
            if missing_params:
                detail_parts.append(f"missing={missing_params}")
            if extra_params:
                detail_parts.append(f"unexpected={extra_params}")
            if unit_mismatches:
                detail_parts.append(f"unit_mismatch={unit_mismatches}")
            checks.append(
                ValidationCheck(
                    name="parameter_schema_and_units",
                    category="schema",
                    passed=schema_ok,
                    expected="exact parameter names and units matching base assembly",
                    actual="ok" if schema_ok else "; ".join(detail_parts),
                    detail="; ".join(detail_parts) if detail_parts else "All parameter names and units match base",
                )
            )

        # 1. Lineage & stale-revision check (supports multi-step working chains via revision_store)
        if self.check_lineage:
            parent_ok, parent_detail = self._lineage_ok(base_snapshot, candidate_snapshot, revision_store)
            checks.append(
                ValidationCheck(
                    name="lineage_parent_match",
                    category="lineage",
                    passed=parent_ok,
                    expected=base_snapshot.revision_id,
                    actual=str(candidate_snapshot.parent_revision_id),
                    detail=parent_detail,
                )
            )
            if live_head_revision_id is not None:
                head_rev_ok = base_snapshot.revision_id == live_head_revision_id
                checks.append(
                    ValidationCheck(
                        name="lineage_live_head_revision",
                        category="lineage",
                        passed=head_rev_ok,
                        expected=live_head_revision_id,
                        actual=base_snapshot.revision_id,
                        detail="Base revision must match current live HEAD (optimistic lock)",
                    )
                )
            if live_head_version is not None:
                head_ver_ok = base_snapshot.version == live_head_version
                checks.append(
                    ValidationCheck(
                        name="lineage_live_head_version",
                        category="lineage",
                        passed=head_ver_ok,
                        expected=str(live_head_version),
                        actual=str(base_snapshot.version),
                        detail="Base version must match current live HEAD version",
                    )
                )
            if scope is not None:
                scope_base_ok = (
                    base_snapshot.revision_id == scope.base_revision_id
                    and base_snapshot.version == scope.base_version
                )
                checks.append(
                    ValidationCheck(
                        name="lineage_scope_base_match",
                        category="lineage",
                        passed=scope_base_ok,
                        expected=f"{scope.base_revision_id}@v{scope.base_version}",
                        actual=f"{base_snapshot.revision_id}@v{base_snapshot.version}",
                        detail="Base snapshot must match scoped task base revision and version",
                    )
                )

        # Independent OCCT rebuild for OpenCASCADE snapshots (zero trust of self-reported claims)
        interferences: list[InterferenceFinding] = list(candidate_snapshot.interferences)
        clearances: list[ClearanceMeasurement] = list(candidate_snapshot.clearances)
        topo_valid = candidate_snapshot.is_topologically_valid
        rebuild_errors = list(candidate_snapshot.rebuild_errors)
        recomputed_cand_mass: MassProperties = candidate_snapshot.mass_properties
        recomputed_base_mass: MassProperties = base_snapshot.mass_properties

        if (
            self.independent_rebuild
            and candidate_snapshot.backend == BackendKind.OPENCASCADE
            and candidate_snapshot.family in FAMILY_REGISTRY
            and set(base_params).issubset(set(cand_params))
        ):
            fam = get_family(candidate_snapshot.family)
            _solids, _asm_bb, comp_bboxes, cand_mass, re_interfs, re_valid, re_errs = (
                evaluate_occt_assembly(
                    fam,
                    cand_params,
                    interference_threshold_mm3=self.interference_threshold_mm3,
                )
            )
            _b_solids, _b_bb, _b_cb, base_mass, _b_interfs, _b_valid, _b_errs = (
                evaluate_occt_assembly(
                    fam,
                    base_params,
                    interference_threshold_mm3=self.interference_threshold_mm3,
                )
            )
            interferences = re_interfs
            clearances = fam.evaluate_clearances(cand_params, comp_bboxes)
            topo_valid = re_valid
            rebuild_errors = re_errs
            recomputed_cand_mass = cand_mass
            recomputed_base_mass = base_mass

        # 2. B-Rep topological validity
        if self.check_topology:
            checks.append(
                ValidationCheck(
                    name="brep_topological_validity",
                    category="topology",
                    passed=bool(topo_valid and len(rebuild_errors) == 0),
                    expected="valid B-Rep with 0 rebuild errors",
                    actual=f"is_valid={topo_valid}, errors={len(rebuild_errors)}",
                    detail="; ".join(rebuild_errors) if rebuild_errors else "All solids topologically valid",
                )
            )

        # 3. Requested target dimensions
        if self.check_requested_dims and expected_targets:
            for qparam, target_val in sorted(expected_targets.items()):
                actual_val = cand_params.get(qparam)
                if actual_val is None:
                    checks.append(
                        ValidationCheck(
                            name=f"target_{qparam}",
                            category="requested_dim",
                            passed=False,
                            expected=f"{target_val:.4f}",
                            actual="MISSING",
                            tolerance=tolerance_mm,
                            detail=f"Target parameter '{qparam}' absent from candidate snapshot",
                        )
                    )
                else:
                    err = abs(actual_val - target_val)
                    checks.append(
                        ValidationCheck(
                            name=f"target_{qparam}",
                            category="requested_dim",
                            passed=err <= tolerance_mm + 1e-9,
                            expected=f"{target_val:.4f} ± {tolerance_mm}",
                            actual=f"{actual_val:.4f}",
                            tolerance=tolerance_mm,
                            detail=f"abs_error={err:.5f} mm",
                        )
                    )

        # 4. Protected parameter invariance
        protected_set: set[str] = set()
        for comp in base_snapshot.components:
            for pname, pspec in comp.parameters.items():
                if pspec.protected:
                    protected_set.add(f"{comp.id}.{pname}")
        if scope is not None:
            protected_set.update(scope.protected_parameters)

        protected_violations: list[str] = []
        if self.check_protected_dims:
            for qparam in sorted(protected_set):
                if qparam in changed_params:
                    protected_violations.append(qparam)
                    b_v, c_v = changed_params[qparam]
                    checks.append(
                        ValidationCheck(
                            name=f"protected_{qparam}",
                            category="protected_dim",
                            passed=False,
                            expected=f"{b_v:.4f} (immutable)",
                            actual=f"{c_v:.4f}",
                            detail=f"Protected datum parameter '{qparam}' was mutated",
                        )
                    )
                else:
                    b_v = base_params.get(qparam, 0.0)
                    checks.append(
                        ValidationCheck(
                            name=f"protected_{qparam}",
                            category="protected_dim",
                            passed=True,
                            expected=f"{b_v:.4f} (immutable)",
                            actual=f"{b_v:.4f}",
                            detail="Protected datum preserved",
                        )
                    )

        # 5. Unintended / unauthorized parameter modifications
        unintended_changes: list[str] = []
        if self.check_unintended_mods:
            allowed_params: set[str] | None = None
            allowed_comps: set[str] | None = None
            if scope is not None:
                allowed_params = set(scope.allowed_parameters)
                allowed_comps = set(scope.allowed_components)
            elif allowed_drift_parameters is not None:
                allowed_params = set(allowed_drift_parameters)
                if expected_targets:
                    allowed_params.update(expected_targets.keys())

            for qparam, (b_v, c_v) in changed_params.items():
                comp_id = qparam.split(".", 1)[0]
                unauthorized = False
                reason = ""
                if allowed_comps is not None and comp_id not in allowed_comps:
                    unauthorized = True
                    reason = f"Component '{comp_id}' not in allowed_components"
                elif allowed_params is not None and qparam not in allowed_params:
                    unauthorized = True
                    reason = f"Parameter '{qparam}' not in allowed_parameters"
                if unauthorized:
                    unintended_changes.append(qparam)
                    checks.append(
                        ValidationCheck(
                            name=f"unintended_{qparam}",
                            category="unintended_mod",
                            passed=False,
                            expected=f"{b_v:.4f} (unchanged)",
                            actual=f"{c_v:.4f}",
                            detail=reason,
                        )
                    )
            if not unintended_changes:
                checks.append(
                    ValidationCheck(
                        name="no_unintended_modifications",
                        category="unintended_mod",
                        passed=True,
                        expected="0 unauthorized/unintended changes",
                        actual="0",
                        detail=f"All {len(changed_params)} changed parameters are within scope",
                    )
                )

        # 6. Numeric bounds check
        if self.check_bounds:
            bounds_ok = True
            for comp in candidate_snapshot.components:
                for pname, pspec in comp.parameters.items():
                    qname = f"{comp.id}.{pname}"
                    lo, hi = pspec.min_value, pspec.max_value
                    if scope is not None and qname in scope.parameter_bounds:
                        s_lo, s_hi = scope.parameter_bounds[qname]
                        lo = max(lo, s_lo)
                        hi = min(hi, s_hi)
                    if not (lo - 1e-6 <= pspec.value <= hi + 1e-6):
                        bounds_ok = False
                        checks.append(
                            ValidationCheck(
                                name=f"bounds_{qname}",
                                category="bounds",
                                passed=False,
                                expected=f"[{lo:.3f}, {hi:.3f}]",
                                actual=f"{pspec.value:.4f}",
                                detail=f"Parameter '{qname}' out of physical/scoped bounds",
                            )
                        )
            if bounds_ok:
                checks.append(
                    ValidationCheck(
                        name="all_parameter_bounds",
                        category="bounds",
                        passed=True,
                        expected="all parameters within bounds",
                        actual="ok",
                        detail="All component parameters satisfy min/max limits",
                    )
                )

        # 7. Assembly B-Rep interference check
        if self.check_interference:
            significant = [
                f for f in interferences if f.volume_mm3 > self.interference_threshold_mm3
            ]
            checks.append(
                ValidationCheck(
                    name="assembly_brep_interference",
                    category="interference",
                    passed=len(significant) == 0,
                    expected="0 interfering pairs (volume <= 0.001 mm^3)",
                    actual=f"{len(significant)} interfering pair(s)",
                    detail=(
                        "; ".join(
                            f"{f.component_a}<->{f.component_b}: {f.volume_mm3:.3f} mm^3"
                            for f in significant
                        )
                        if significant
                        else "Zero B-Rep interference across all component pairs"
                    ),
                )
            )

        # 8. Mating constraint clearances
        if self.check_clearances:
            for cm in clearances:
                req_str = (
                    f"[{cm.required_min_mm:.3f}, {cm.required_max_mm:.3f}] mm"
                    if cm.required_max_mm is not None
                    else f">= {cm.required_min_mm:.3f} mm"
                )
                checks.append(
                    ValidationCheck(
                        name=f"clearance_{cm.constraint_id}",
                        category="clearance",
                        passed=cm.passed,
                        expected=req_str,
                        actual=f"{cm.measured_mm:.4f} mm",
                        detail=cm.detail,
                    )
                )

        overall_passed = all(c.passed for c in checks)
        vol_delta = round(
            recomputed_cand_mass.volume_mm3 - recomputed_base_mass.volume_mm3,
            3,
        )
        mass_delta = round(
            recomputed_cand_mass.mass_kg - recomputed_base_mass.mass_kg,
            6,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        return ValidationReport(
            revision_id=candidate_snapshot.revision_id,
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
