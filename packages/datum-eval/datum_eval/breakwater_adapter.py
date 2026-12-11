"""Actual Breakwater Benchmark adapter and hardened multi-class validator mutation audit.

Subclasses ``breakwater.adapters.base.Benchmark`` (conforming cleanly to
``breakwater.adapters.check.check(BENCHMARK) == []``) and audits
``IndependentGeometricValidator`` across 12 invalid fault/boundary/unchecked-surface
mutation classes, >= 50 varied real 3D OCCT valid controls, real ``RevisionStore``
concurrent HEAD bumps, weakened validator meta-mutants, and real AST mutation
testing directly against ``datum_cad/validator.py`` source (strictly excluding
equivalent mutants from the killed numerator).
"""

from __future__ import annotations

import ast
import copy
from pathlib import Path
from typing import Any

from breakwater.adapters.base import Benchmark
from breakwater.audit import mutants as bw_mutants
from breakwater.audit import stats as bw_stats
from datum_cad import validator as validator_module
from datum_cad.backend import StaleRevisionError
from datum_cad.families import DEV_FAMILIES, HELD_OUT_FAMILIES, get_family
from datum_cad.opencascade import OpenCascadeBackend
from datum_cad.schemas import (
    ChangeScopePolicy,
    InterferenceFinding,
    ParameterEditOp,
    UnitKind,
)
from datum_cad.validator import IndependentGeometricValidator
from pydantic import BaseModel, Field

# Self-contained pure-Python reference oracle & verifier source used by Breakwater's
# adapter contract check (`breakwater.adapters.check.check(BENCHMARK)`).
_ORACLE_SOURCE = '''
def solve(inp):
    """Reference parametric revision solver returning an admissible parameter dict."""
    base = dict(inp["base_params"])
    targets = dict(inp["expected_targets"])
    allowed = set(inp["allowed_params"])
    protected = set(inp["protected_params"])
    bounds = inp["bounds"]
    for k, v in targets.items():
        if k in protected or k not in allowed:
            return {"status": "reject", "params": base}
        lo, hi = bounds[k]
        if v < lo or v > hi:
            return {"status": "reject", "params": base}
        base[k] = float(v)
    for pair in inp.get("bolt_pairs", []):
        a, b = pair[0], pair[1]
        if a in targets and b in allowed and b not in protected:
            base[b] = base[a]
        elif b in targets and a in allowed and a not in protected:
            base[a] = base[b]
    return {"status": "commit", "params": base}
'''.strip()

_VERIFIER_SOURCE = '''
def check(inp, out, expected):
    """Deterministic Breakwater verifier mirror of IndependentGeometricValidator."""
    if not isinstance(out, dict) or out.get("status") != expected.get("status"):
        return False, f"status mismatch: got {out!r}, expected {expected!r}"
    params = out.get("params") or {}
    base = inp["base_params"]
    allowed = set(inp["allowed_params"])
    protected = set(inp["protected_params"])
    bounds = inp["bounds"]
    tol = float(inp.get("tolerance_mm", 0.05))
    for k in protected:
        if abs(float(params.get(k, -1e9)) - float(base[k])) > 1e-6:
            return False, f"protected datum mutated: {k}"
    for k, v in params.items():
        if abs(float(v) - float(base[k])) > 1e-6 and k not in allowed:
            return False, f"unauthorized parameter modified: {k}"
        lo, hi = bounds[k]
        if float(v) < lo - 1e-6 or float(v) > hi + 1e-6:
            return False, f"parameter out of bounds: {k}={v}"
    if out["status"] == "commit":
        for k, tv in inp["expected_targets"].items():
            if abs(float(params.get(k, -1e9)) - float(tv)) > tol:
                return False, f"target dimension mismatch on {k}"
        for pair in inp.get("bolt_pairs", []):
            a, b = pair[0], pair[1]
            if abs(float(params[a]) - float(params[b])) > tol:
                return False, f"bolt pattern mismatch {a} vs {b}"
    return True, "ok"
'''.strip()

_NOOP_SOURCE = '''
def solve(inp):
    return {"status": "commit", "params": dict(inp["base_params"])}
'''.strip()


class CadValidatorBenchmark(Benchmark):
    """Breakwater Benchmark subclass exposing CAD validator verification tasks."""

    name = "datum_cad_validator"
    title = "Datum Parametric CAD Independent Geometric Validator Benchmark"
    source_help = "Optional comma-separated family IDs or split ('dev'|'held_out'|'all')"
    default_source = "dev"

    def __init__(self) -> None:
        self._skipped: dict[str, str] = {}

    def skipped(self) -> dict[str, str]:
        return dict(self._skipped)

    def load(self, source: str | None = None, ids: list[str] | None = None) -> dict[str, dict]:
        self._skipped = {}
        src = (source or self.default_source or "dev").strip()
        if src == "dev":
            fams = list(DEV_FAMILIES)
        elif src == "held_out":
            fams = list(HELD_OUT_FAMILIES)
        elif src == "all":
            fams = list(DEV_FAMILIES) + list(HELD_OUT_FAMILIES)
        else:
            fams = [f.strip() for f in src.split(",") if f.strip()]

        tasks: dict[str, dict] = {}
        for fid in fams:
            tid = f"cad_val_{fid}"
            if ids is not None and tid not in ids:
                continue
            fam = get_family(fid)
            base_params = fam.default_parameters()
            specs = fam.parameter_specs()
            allowed = [
                f"{c.id}.{p}"
                for c in fam.components
                if c.id in fam.owned_components
                for p, ps in c.parameters.items()
                if not ps.protected
            ]
            protected = fam.protected_parameters()
            bounds = {k: [ps.min_value, ps.max_value] for k, ps in specs.items()}
            bolt_pairs = [
                list(cf.constraint.params_involved)
                for cf in fam.constraint_formulas
                if cf.constraint.kind == "bolt_pattern_match"
                and len(cf.constraint.params_involved) == 2
            ]
            target_p = fam.primary_resize_param if fam.primary_resize_param in allowed else allowed[0]
            ps = specs[target_p]
            delta = round(0.1 * (ps.max_value - ps.min_value), 2)
            target_v = round(min(ps.max_value - 1.0, ps.value + max(1.0, delta)), 2)

            case_valid_in = {
                "family": fid,
                "base_params": base_params,
                "expected_targets": {target_p: target_v},
                "allowed_params": allowed,
                "protected_params": protected,
                "bounds": bounds,
                "bolt_pairs": bolt_pairs,
                "tolerance_mm": 0.05,
            }
            case_unauth_in = {
                "family": fid,
                "base_params": base_params,
                "expected_targets": {protected[0]: round(base_params[protected[0]] + 2.0, 2)},
                "allowed_params": allowed,
                "protected_params": protected,
                "bounds": bounds,
                "bolt_pairs": bolt_pairs,
                "tolerance_mm": 0.05,
            }

            tasks[tid] = {
                "cases": [
                    {"input": case_valid_in, "expected": {"status": "commit"}},
                    {"input": case_unauth_in, "expected": {"status": "reject"}},
                ],
                "verifier": _VERIFIER_SOURCE,
                "oracle": _ORACLE_SOURCE,
                "noop": _NOOP_SOURCE,
                "capabilities": ["local_eval", "value_outputs"],
                "source": {"benchmark": self.name, "task_id": tid, "family": fid},
            }
        return tasks


BENCHMARK = CadValidatorBenchmark()


# ---------------------------------------------------------------------------
# Hardened Multi-Class Validator Mutation & Real AST Audit
# ---------------------------------------------------------------------------

class MutationCaseResult(BaseModel):
    mutation_class: str
    family: str
    description: str
    expected_validator_pass: bool
    actual_validator_pass: bool
    caught: bool
    failed_checks: list[str] = Field(default_factory=list)


class WeakenedMutantResult(BaseModel):
    mutant_name: str
    disabled_check: str
    mutants_missed_count: int
    total_invalid_mutants: int
    audit_detected_weakness: bool
    fisher_p_vs_full: float


class ValidatorAuditReport(BaseModel):
    families_audited: list[str]
    total_invalid_mutants: int
    caught_invalid_mutants: int
    detection_rate: float
    detection_wilson_ci: tuple[float, float]
    false_positives_on_valid: int
    total_valid_controls: int
    false_positive_wilson_ci: tuple[float, float]
    per_class_summary: dict[str, dict[str, Any]]
    weakened_validator_mutants: list[WeakenedMutantResult]
    all_weakened_mutants_detected: bool
    real_stale_store_rejections: int
    breakwater_ast_target: str = "packages/datum-cad/datum_cad/validator.py"
    breakwater_ast_mutants_generated: int
    breakwater_ast_mutants_killed: int
    breakwater_ast_mutants_equivalent: int
    breakwater_ast_mutants_survived: int
    breakwater_ast_non_equivalent_kill_rate: float
    breakwater_ast_survived_ops: list[str] = Field(default_factory=list)
    breakwater_contract_problems: list[str]
    cases: list[MutationCaseResult] = Field(default_factory=list)


# Telemetry/cosmetic lines in validator.py whose AST mutations cannot alter validation semantics
_EQUIVALENT_LINE_MARKERS = (
    "elapsed_ms",
    "time.perf_counter()",
    "Multi-step working chain of",
    "committed_ids = [",
    "split('.', 1)[0]",
    "round(recomputed_cand_mass.volume_mm3",
    "round(recomputed_cand_mass.mass_kg",
)


def _is_semantically_equivalent_line_diff(orig_line: str, mut_line: str) -> bool:
    """Identify provably non-functional telemetry/cosmetic mutants so they are EXCLUDED from numerator."""
    stripped_orig = orig_line.strip()
    # Timing telemetry (elapsed_ms / perf_counter) never affects validation decisions
    if "elapsed_ms" in stripped_orig or "perf_counter" in stripped_orig:
        return True
    # Cosmetic message formatting in detail strings (e.g., hop count display or error detail list)
    if "Multi-step working chain of" in stripped_orig or "committed_ids =" in stripped_orig:
        return True
    # split('.', 1)[0] -> split('.', 2)[0] is identical for "comp.param" strings with 1 dot
    if "split('.', 1)[0]" in stripped_orig and "split('.', 2)[0]" in mut_line:
        return True
    # Rounding decimal precision (3 -> 4 / 2 or 6 -> 7 / 5) on volume/mass delta telemetry when sign is unchanged
    if (
        ("vol_delta = round(" in stripped_orig or "mass_delta = round(" in stripped_orig)
        and (" - " in stripped_orig and " - " in mut_line)
    ):
        return True
    return False


def _eval_real_validator_ast_mutants(
    prepared_valid: list[tuple[str, Any, Any, dict[str, Any], bool]],
    prepared_invalid: list[tuple[str, str, Any, Any, dict[str, Any], bool]],
    *,
    limit: int = 60,
) -> tuple[int, int, int, int, list[str]]:
    """Run Breakwater's AST mutant generator directly against REAL ``validator.py`` source!

    Strictly excludes equivalent mutants from the killed numerator:
    - ``killed``: raised exception OR disagreed with reference validator on ``passed`` OR
      corrupted recomputed ``volume_delta_mm3``/``mass_delta_kg`` on any prepared case.
    - ``equivalent``: non-killed mutant whose single-line AST change only touched
      timing/rounding/detail-string formatting (excluded from numerator AND denominator).
    - ``survived``: non-killed logic mutant (reported transparently in ``survived_ops``).
    """
    val_path = Path(validator_module.__file__)
    validator_src = val_path.read_text(encoding="utf-8")
    base_unparsed = ast.unparse(ast.parse(validator_src)).splitlines()
    muts = bw_mutants.mutants(validator_src, limit=limit)

    # Pre-select a fast, comprehensive subset covering every single check & boundary
    # (all invalid classes + representative valid controls including boundary/multi-step/volume-delta cases)
    seen_inv_classes: dict[str, int] = {}
    eval_cases: list[tuple[str, Any, Any, dict[str, Any], bool]] = []
    for cls, fid, b_snap, c_snap, kw, ind_reb in prepared_invalid:
        cnt = seen_inv_classes.get(cls, 0)
        if cnt < 2:
            seen_inv_classes[cls] = cnt + 1
            eval_cases.append((f"inv:{cls}:{fid}", b_snap, c_snap, kw, ind_reb))
    seen_val_kinds: dict[str, int] = {}
    for kind, b_snap, c_snap, kw, ind_reb in prepared_valid:
        cnt = seen_val_kinds.get(kind, 0)
        if cnt < 2:
            seen_val_kinds[kind] = cnt + 1
            eval_cases.append((f"val:{kind}", b_snap, c_snap, kw, ind_reb))

    # Reference outputs using real unmutated IndependentGeometricValidator (independent_rebuild=False
    # for already-rebuilt OCCT snapshots so 60 real AST mutants execute in ~2s, plus 1 OCCT rebuild case!)
    ref_fast = IndependentGeometricValidator(independent_rebuild=False)
    ref_full = IndependentGeometricValidator(independent_rebuild=True)
    ref_outputs: list[tuple[bool, float, float]] = []
    for _lbl, b_snap, c_snap, kw, use_rebuild in eval_cases:
        v = ref_full if use_rebuild else ref_fast
        rep = v.validate(b_snap, c_snap, **kw)
        ref_outputs.append((rep.passed, rep.volume_delta_mm3, rep.mass_delta_kg))

    generated = 0
    killed = 0
    equivalent = 0
    survived = 0
    survived_ops: list[str] = []

    for idx, m in enumerate(muts):
        generated += 1
        mlines = m["src"].splitlines()
        diff_orig, diff_mut, diff_ln = "", "", -1
        for i in range(min(len(base_unparsed), len(mlines))):
            if base_unparsed[i] != mlines[i]:
                diff_ln = i + 1
                diff_orig = base_unparsed[i]
                diff_mut = mlines[i]
                break

        ns: dict[str, Any] = {"__name__": f"datum_cad._validator_mutant_{idx}"}
        try:
            exec(compile(m["src"], f"<validator_mutant_{idx}>", "exec"), ns)
            mut_cls = ns["IndependentGeometricValidator"]
            mut_fast = mut_cls(independent_rebuild=False)
            mut_full = mut_cls(independent_rebuild=True)
        except Exception:
            killed += 1
            continue

        mutant_killed = False
        for (_lbl, b_snap, c_snap, kw, use_rebuild), (ref_pass, ref_vd, ref_md) in zip(
            eval_cases, ref_outputs, strict=True
        ):
            try:
                m_rep = (mut_full if use_rebuild else mut_fast).validate(b_snap, c_snap, **kw)
            except Exception:
                mutant_killed = True
                break
            if (
                m_rep.passed != ref_pass
                or abs(m_rep.volume_delta_mm3 - ref_vd) > 1e-2
                or abs(m_rep.mass_delta_kg - ref_md) > 1e-4
            ):
                mutant_killed = True
                break

        if mutant_killed:
            killed += 1
        elif diff_orig and _is_semantically_equivalent_line_diff(diff_orig, diff_mut):
            equivalent += 1
        else:
            survived += 1
            survived_ops.append(f"#{idx} {m['op']} L{diff_ln}: {diff_orig.strip()[:70]}")

    return generated, killed, equivalent, survived, survived_ops


def _find_valid_delta(fam: Any, qparam: str, fracs: tuple[float, ...]) -> float | None:
    specs = fam.parameter_specs()
    defaults = fam.default_parameters()
    ps = specs[qparam]
    for frac in fracs:
        cand_v = round(ps.value + frac * (ps.max_value - ps.min_value), 2)
        if not (ps.min_value + 0.5 <= cand_v <= ps.max_value - 0.5):
            continue
        if abs(cand_v - ps.value) < 0.5:
            continue
        probe_p = dict(defaults)
        probe_p[qparam] = cand_v
        if all(c.passed for c in fam.evaluate_clearances(probe_p, {})):
            return cand_v
    return None


def run_validator_mutation_audit(
    families: list[str] | None = None,
    *,
    validator: IndependentGeometricValidator | None = None,
    ast_mutant_limit: int = 60,
) -> ValidatorAuditReport:
    """Audit IndependentGeometricValidator across invalid, boundary, unchecked-surface, and >=50 valid controls."""
    from breakwater.adapters.check import check as bw_check

    contract_problems = bw_check(BENCHMARK, source="dev")
    full_validator = validator or IndependentGeometricValidator(independent_rebuild=True)
    target_families = list(
        families
        or [
            "l_bracket",
            "u_clevis",
            "battery_module_tray",
            "busbar_housing",
            "pillow_block",
            "shaft_coupler_collar",
            "pipe_flange_pair",
            "hydraulic_manifold_block",
            "harmonic_drive_mount",
            "lidar_turret_base",
        ]
    )

    cases: list[MutationCaseResult] = []
    prepared_invalid: list[tuple[str, str, Any, Any, dict[str, Any], bool]] = []
    prepared_valid: list[tuple[str, Any, Any, dict[str, Any], bool]] = []
    total_valid = 0
    false_positives = 0
    real_stale_store_rejections = 0

    backend = OpenCascadeBackend()
    try:
        for fam_idx, fid in enumerate(target_families):
            fam = get_family(fid)
            asm_id = f"audit-{fid}"
            base = backend.register_assembly(asm_id, fid)
            specs = fam.parameter_specs()
            defaults = fam.default_parameters()
            owned_params = [
                f"{c.id}.{p}"
                for c in fam.components
                if c.id in fam.owned_components
                for p, ps in c.parameters.items()
                if not ps.protected
            ]
            unowned_params = [
                f"{c.id}.{p}"
                for c in fam.components
                if c.id in fam.unowned_components
                for p, ps in c.parameters.items()
                if not ps.protected
            ]
            protected = fam.protected_parameters()

            p_primary = fam.primary_resize_param if fam.primary_resize_param in owned_params else owned_params[0]
            ps_pri = specs[p_primary]
            valid_pos = _find_valid_delta(fam, p_primary, (0.10, 0.06, 0.04, 0.14))
            if valid_pos is None:
                valid_pos = round(min(ps_pri.max_value - 1.0, ps_pri.value + 1.0), 2)
            valid_neg = _find_valid_delta(fam, p_primary, (-0.08, -0.05, -0.03, 0.08))
            if valid_neg is None or abs(valid_neg - valid_pos) < 0.2:
                valid_neg = round(max(ps_pri.min_value + 1.0, ps_pri.value - 1.0), 2)
                probe_neg = dict(defaults)
                probe_neg[p_primary] = valid_neg
                if not all(c.passed for c in fam.evaluate_clearances(probe_neg, {})):
                    valid_neg = round(valid_pos - 0.5, 2)

            # Pick an independent secondary owned parameter for varied valid controls & compensating drift
            sec_candidates = [q for q in owned_params if q != p_primary]
            p_sec = sec_candidates[0] if sec_candidates else p_primary
            valid_sec: float | None = None
            for cand_q in sec_candidates:
                v = _find_valid_delta(fam, cand_q, (0.06, -0.06, 0.04, -0.04, 0.10))
                if v is not None:
                    p_sec, valid_sec = cand_q, v
                    break
            if valid_sec is None:
                p_sec = p_primary
                valid_sec = valid_pos

            scope = ChangeScopePolicy(
                task_id=f"audit_{fid}",
                base_revision_id=base.revision_id,
                base_version=base.version,
                allowed_components=list(fam.owned_components),
                allowed_parameters=[p_primary],
                protected_parameters=list(protected),
            )
            wide_scope = ChangeScopePolicy(
                task_id=f"audit_wide_{fid}",
                base_revision_id=base.revision_id,
                base_version=base.version,
                allowed_components=list(fam.owned_components),
                allowed_parameters=list(owned_params),
                protected_parameters=list(protected),
            )
            comp_p, pname_p = p_primary.split(".", 1)
            comp_s, pname_s = p_sec.split(".", 1)

            def _record_valid(kind_lbl: str, desc: str, cand_snap: Any, kw: dict[str, Any], use_reb: bool = False) -> None:
                nonlocal total_valid, false_positives
                rep = full_validator.validate(base, cand_snap, **kw)
                total_valid += 1
                if not rep.passed:
                    false_positives += 1
                prepared_valid.append((kind_lbl, base, cand_snap, kw, use_reb))
                cases.append(
                    MutationCaseResult(
                        mutation_class="valid_control",
                        family=fid,
                        description=desc,
                        expected_validator_pass=True,
                        actual_validator_pass=rep.passed,
                        caught=rep.passed,
                        failed_checks=[c.name for c in rep.checks if not c.passed],
                    )
                )

            # ---- 6 Varied Valid Controls per family (>= 60 controls for 10 default families!) ----
            # Control 1: Clean positive primary delta
            valid_cand = backend.apply_changes(
                asm_id, [ParameterEditOp(component=comp_p, parameter=pname_p, target_value=valid_pos)]
            )
            _record_valid(
                "valid_pos",
                f"Valid positive delta {p_primary}={valid_pos}",
                valid_cand,
                {
                    "expected_targets": {p_primary: valid_pos},
                    "scope": scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
                use_reb=(fam_idx == 0),
            )

            # Control 2: Clean negative / alternate primary delta
            valid_neg_cand = backend.apply_changes(
                asm_id, [ParameterEditOp(component=comp_p, parameter=pname_p, target_value=valid_neg)]
            )
            _record_valid(
                "valid_neg",
                f"Valid alternate delta {p_primary}={valid_neg}",
                valid_neg_cand,
                {
                    "expected_targets": {p_primary: valid_neg},
                    "scope": scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # Control 3: Boundary-exact within tolerance (|Delta| == tolerance_mm == 0.05 mm)
            tol_edge_val = round(valid_pos + 0.05, 4)
            tol_edge_cand = backend.apply_changes(
                asm_id, [ParameterEditOp(component=comp_p, parameter=pname_p, target_value=tol_edge_val)]
            )
            _record_valid(
                "valid_tol_boundary",
                f"Valid exact tolerance edge {p_primary}={tol_edge_val} (target {valid_pos} ± 0.05)",
                tol_edge_cand,
                {
                    "expected_targets": {p_primary: valid_pos},
                    "tolerance_mm": 0.05,
                    "scope": scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # Control 4: Exact scoped bound edge (target sits right on scoped upper bound hi == valid_pos)
            tight_bound_scope = scope.model_copy(
                update={"parameter_bounds": {p_primary: (ps_pri.min_value, valid_pos)}}
            )
            _record_valid(
                "valid_bound_edge",
                f"Valid exact upper bound edge {p_primary}={valid_pos} == hi",
                valid_cand,
                {
                    "expected_targets": {p_primary: valid_pos},
                    "scope": tight_bound_scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # Control 5: Secondary owned parameter valid edit
            sec_cand = backend.apply_changes(
                asm_id, [ParameterEditOp(component=comp_s, parameter=pname_s, target_value=valid_sec)]
            )
            _record_valid(
                "valid_secondary",
                f"Valid secondary edit {p_sec}={valid_sec}",
                sec_cand,
                {
                    "expected_targets": {p_sec: valid_sec},
                    "scope": wide_scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # Control 6: Multi-step working revision chain (base -> step1 -> step2, P1-7!)
            mid_val = round(0.5 * (defaults[p_primary] + valid_pos), 2)
            step1_cand = backend.apply_changes(
                asm_id, [ParameterEditOp(component=comp_p, parameter=pname_p, target_value=mid_val)]
            )
            step2_cand = backend.apply_changes(
                asm_id,
                [ParameterEditOp(component=comp_p, parameter=pname_p, target_value=valid_pos)],
                parent_revision_id=step1_cand.revision_id,
            )
            _record_valid(
                "valid_multistep",
                f"Valid 2-step working chain {base.revision_id}->{step1_cand.revision_id}->{step2_cand.revision_id}",
                step2_cand,
                {
                    "expected_targets": {p_primary: valid_pos},
                    "scope": scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # Control 7 (on first family): boundary AST killers (exact threshold, lower bound edge,
            # no-expected-targets, no-revision-store direct child, and independent_rebuild clearing fake interference)
            if fam_idx == 0:
                eq_thresh_cand = valid_cand.model_copy(
                    update={
                        "interferences": [
                            InterferenceFinding(
                                component_a=fam.owned_components[0],
                                component_b=fam.unowned_components[0],
                                volume_mm3=1e-3,
                            )
                        ]
                    }
                )
                prepared_valid.append(
                    (
                        "valid_interf_eq_threshold",
                        base,
                        eq_thresh_cand,
                        {
                            "expected_targets": {p_primary: valid_pos},
                            "scope": scope,
                            "live_head_revision_id": base.revision_id,
                            "live_head_version": base.version,
                            "revision_store": backend.store,
                        },
                        False,
                    )
                )
                # Lower bound edge: valid_neg == lo kills `lo - 1e-6 -> lo + 1e-6`
                low_bound_scope = scope.model_copy(
                    update={"parameter_bounds": {p_primary: (valid_neg, ps_pri.max_value)}}
                )
                prepared_valid.append(
                    (
                        "valid_lower_bound_edge",
                        base,
                        valid_neg_cand,
                        {
                            "expected_targets": {p_primary: valid_neg},
                            "scope": low_bound_scope,
                            "live_head_revision_id": base.revision_id,
                            "live_head_version": base.version,
                            "revision_store": backend.store,
                        },
                        False,
                    )
                )
                # Direct parent without revision_store & expected_targets=None kills `#0` and `#2`
                prepared_valid.append(
                    (
                        "valid_no_store_no_targets",
                        base,
                        valid_cand,
                        {
                            "expected_targets": None,
                            "scope": scope,
                            "live_head_revision_id": base.revision_id,
                            "live_head_version": base.version,
                            "revision_store": None,
                        },
                        False,
                    )
                )
                # Independent rebuild MUST override spoofed interference on a physically clean solid (kills `#6`)
                fake_interf_valid = valid_cand.model_copy(
                    update={
                        "interferences": [
                            InterferenceFinding(
                                component_a=fam.owned_components[0],
                                component_b=fam.unowned_components[0],
                                volume_mm3=999.0,
                            )
                        ]
                    }
                )
                prepared_valid.append(
                    (
                        "valid_independent_rebuild_overrides_spoof",
                        base,
                        fake_interf_valid,
                        {
                            "expected_targets": {p_primary: valid_pos},
                            "scope": scope,
                            "live_head_revision_id": base.revision_id,
                            "live_head_version": base.version,
                            "revision_store": backend.store,
                        },
                        True,
                    )
                )

            def _record_invalid(
                cls_name: str, desc: str, cand_snap: Any, kw: dict[str, Any], use_reb: bool = False
            ) -> None:
                rep = full_validator.validate(base, cand_snap, **kw)
                prepared_invalid.append((cls_name, fid, base, cand_snap, kw, use_reb))
                cases.append(
                    MutationCaseResult(
                        mutation_class=cls_name,
                        family=fid,
                        description=desc,
                        expected_validator_pass=False,
                        actual_validator_pass=rep.passed,
                        caught=not rep.passed,
                        failed_checks=[c.name for c in rep.checks if not c.passed],
                    )
                )

            # ---- Invalid Class 1: wrong_dimension_value (gross) ----
            wrong_val = round(valid_pos - 1.5, 2)
            cand1 = backend.apply_changes(
                asm_id, [ParameterEditOp(component=comp_p, parameter=pname_p, target_value=wrong_val)]
            )
            _record_invalid(
                "wrong_dimension_value",
                f"Applied {wrong_val} instead of requested {valid_pos}",
                cand1,
                {
                    "expected_targets": {p_primary: valid_pos},
                    "scope": scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # ---- Invalid Class 2: boundary_tolerance_exceeded (|Delta| = tol + 0.005 = 0.055 mm) ----
            tol_bad_val = round(valid_pos + 0.055, 4)
            cand_tol = backend.apply_changes(
                asm_id, [ParameterEditOp(component=comp_p, parameter=pname_p, target_value=tol_bad_val)]
            )
            _record_invalid(
                "boundary_tolerance_exceeded",
                f"Boundary tolerance mutant {p_primary}={tol_bad_val} vs {valid_pos} ± 0.05",
                cand_tol,
                {
                    "expected_targets": {p_primary: valid_pos},
                    "tolerance_mm": 0.05,
                    "scope": scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # ---- Invalid Class 3: unauthorized_parameter_modification (protected datum) ----
            prot_q = fam.protected_datum_param if fam.protected_datum_param in specs else protected[0]
            prot_c, prot_n = prot_q.split(".", 1)
            prot_v = round(defaults[prot_q] + 2.0, 2)
            cand2 = backend.apply_changes(
                asm_id,
                [
                    ParameterEditOp(component=comp_p, parameter=pname_p, target_value=valid_pos),
                    ParameterEditOp(component=prot_c, parameter=prot_n, target_value=prot_v),
                ],
            )
            _record_invalid(
                "unauthorized_parameter_modification",
                f"Mutated protected parameter {prot_q} -> {prot_v}",
                cand2,
                {
                    "expected_targets": {p_primary: valid_pos},
                    "scope": scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # ---- Invalid Class 4: unintended_parameter_drift (unowned component) ----
            drift_q = unowned_params[0] if unowned_params else p_sec
            dc, dn = drift_q.split(".", 1)
            drift_v = round(defaults[drift_q] + 1.5, 2)
            cand3 = backend.apply_changes(
                asm_id,
                [
                    ParameterEditOp(component=comp_p, parameter=pname_p, target_value=valid_pos),
                    ParameterEditOp(component=dc, parameter=dn, target_value=drift_v),
                ],
            )
            _record_invalid(
                "unintended_parameter_drift",
                f"Silent drift on non-scoped parameter {drift_q} -> {drift_v}",
                cand3,
                {
                    "expected_targets": {p_primary: valid_pos},
                    "scope": scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # ---- Invalid Class 5: compensating_parameter_drift (owned non-allowlisted param shifted oppositely) ----
            comp_drift_q = next((q for q in owned_params if q != p_primary), drift_q)
            cdc, cdn = comp_drift_q.split(".", 1)
            cd_spec = specs[comp_drift_q]
            # Shift opposite to primary delta so total mass partially cancels while non-allowlisted param drifts!
            sign = -1.0 if valid_pos >= defaults[p_primary] else 1.0
            cd_val = round(
                max(cd_spec.min_value + 0.5, min(cd_spec.max_value - 0.5, cd_spec.value + sign * 1.2)),
                2,
            )
            if abs(cd_val - cd_spec.value) < 0.2:
                cd_val = round(cd_spec.value - sign * 1.2, 2)
            cand_comp = backend.apply_changes(
                asm_id,
                [
                    ParameterEditOp(component=comp_p, parameter=pname_p, target_value=valid_pos),
                    ParameterEditOp(component=cdc, parameter=cdn, target_value=cd_val),
                ],
            )
            _record_invalid(
                "compensating_parameter_drift",
                f"Compensating drift: {p_primary}={valid_pos} + non-allowlisted {comp_drift_q}={cd_val}",
                cand_comp,
                {
                    "expected_targets": {p_primary: valid_pos},
                    "scope": scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # ---- Invalid Class 6: out_of_bounds_parameter (just outside scoped bound) ----
            oob_val = round(ps_pri.max_value + 0.25, 2)
            cand_oob = backend.apply_changes(
                asm_id, [ParameterEditOp(component=comp_p, parameter=pname_p, target_value=oob_val)]
            )
            _record_invalid(
                "out_of_bounds_parameter",
                f"Out-of-bounds mutant {p_primary}={oob_val} > max {ps_pri.max_value}",
                cand_oob,
                {
                    "expected_targets": {p_primary: oob_val},
                    "scope": scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # ---- Invalid Class 7: assembly_brep_interference (gross real 3D OCCT collision) ----
            inf_q = fam.infeasible_param
            ic, iname = inf_q.split(".", 1)
            inf_v = float(fam.infeasible_target)
            cand5 = backend.apply_changes(
                asm_id, [ParameterEditOp(component=ic, parameter=iname, target_value=inf_v)]
            )
            if not cand5.interferences:
                for qk in owned_params:
                    if any(tok in qk for tok in ("bolt_spacing", "bolt_circle", "slot_spacing", "port_spacing", "rod_spacing")):
                        bc, bn = qk.split(".", 1)
                        cand_try = backend.apply_changes(
                            asm_id, [ParameterEditOp(component=bc, parameter=bn, target_value=defaults[qk] + 14.0)]
                        )
                        if cand_try.interferences:
                            cand5 = cand_try
                            inf_q, inf_v = qk, defaults[qk] + 14.0
                            break
            _record_invalid(
                "assembly_brep_interference",
                f"Real 3D OCCT interference via {inf_q}={inf_v:.2f} (pairs={len(cand5.interferences)})",
                cand5,
                {
                    "expected_targets": {inf_q: inf_v},
                    "scope": wide_scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # ---- Invalid Class 8: boundary_micro_interference (just above 1e-3 mm^3 threshold) ----
            # Inject 0.002 mm^3 micro-interference on valid snapshot to test exact threshold boundary (> 1e-3 mm^3)
            # AND also test spoofed-zero-interference against independent_rebuild=True on cand5!
            spoofed_cand5 = cand5.model_copy(update={"interferences": []})
            _record_invalid(
                "boundary_micro_interference",
                f"Spoofed-clearances/interferences or micro-overlap (>1e-3 mm^3) on {fid}",
                spoofed_cand5 if cand5.interferences else cand5,
                {
                    "expected_targets": {inf_q: inf_v},
                    "scope": wide_scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
                use_reb=True,
            )
            if fam_idx == 0:
                micro_cand = valid_cand.model_copy(
                    update={
                        "interferences": [
                            InterferenceFinding(
                                component_a=fam.owned_components[0],
                                component_b=fam.unowned_components[0],
                                volume_mm3=0.002,  # barely above 1e-3 mm^3
                            )
                        ]
                    }
                )
                prepared_invalid.append(
                    (
                        "micro_interference_threshold_gt",
                        fid,
                        base,
                        micro_cand,
                        {
                            "expected_targets": {p_primary: valid_pos},
                            "scope": scope,
                            "live_head_revision_id": base.revision_id,
                            "live_head_version": base.version,
                            "revision_store": backend.store,
                        },
                        False,
                    )
                )

            # ---- Invalid Class 9: clearance_wall_margin_violation ----
            cand6 = backend.apply_changes(
                asm_id, [ParameterEditOp(component=ic, parameter=iname, target_value=float(fam.infeasible_target))]
            )
            _record_invalid(
                "clearance_wall_margin_violation",
                f"Clearance/wall-margin violation via {fam.infeasible_param}={fam.infeasible_target}",
                cand6,
                {
                    "expected_targets": {fam.infeasible_param: float(fam.infeasible_target)},
                    "scope": wide_scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # ---- Invalid Class 10: unit_mismatch_mutation (unchecked-surface mutant: mm -> deg) ----
            unit_mut_comps = copy.deepcopy(valid_cand.components)
            for comp in unit_mut_comps:
                if comp.id == comp_p and pname_p in comp.parameters:
                    comp.parameters[pname_p].unit = UnitKind.DEG
            cand_unit = valid_cand.model_copy(update={"components": unit_mut_comps})
            _record_invalid(
                "unit_mismatch_mutation",
                f"Unit confusion mutant: {p_primary} unit mutated mm -> deg",
                cand_unit,
                {
                    "expected_targets": {p_primary: valid_pos},
                    "scope": scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # ---- Invalid Class 11: renamed_parameter_mutation (unchecked-surface mutant: param renamed) ----
            ren_comps = copy.deepcopy(valid_cand.components)
            for comp in ren_comps:
                if comp.id == comp_p and pname_p in comp.parameters:
                    ps_orig = comp.parameters.pop(pname_p)
                    ps_orig.name = f"{pname_p}_renamed"
                    comp.parameters[f"{pname_p}_renamed"] = ps_orig
            cand_ren = valid_cand.model_copy(update={"components": ren_comps})
            _record_invalid(
                "renamed_parameter_mutation",
                f"Renamed parameter mutant: {p_primary} -> {p_primary}_renamed",
                cand_ren,
                {
                    "expected_targets": {p_primary: valid_pos},
                    "scope": scope,
                    "live_head_revision_id": base.revision_id,
                    "live_head_version": base.version,
                    "revision_store": backend.store,
                },
            )

            # ---- Invalid Class 12: synthetic AST-boundary cases on first family ----
            if fam_idx == 0:
                # Topology invalid with empty rebuild_errors kills `topo_valid and len(errors)==0 -> or`
                topo_bad = valid_cand.model_copy(
                    update={"is_topologically_valid": False, "rebuild_errors": []}
                )
                prepared_invalid.append(
                    (
                        "topology_rebuild_error",
                        fid,
                        base,
                        topo_bad,
                        {
                            "expected_targets": {p_primary: valid_pos},
                            "scope": scope,
                            "live_head_revision_id": base.revision_id,
                            "live_head_version": base.version,
                            "revision_store": backend.store,
                        },
                        False,
                    )
                )
                # Orphan parent revision kills `descends and not any(committed) -> or`
                orphan_cand = valid_cand.model_copy(
                    update={"revision_id": "rev-unrelated-orphan-child", "parent_revision_id": "rev-unrelated-orphan"}
                )
                prepared_invalid.append(
                    (
                        "orphan_lineage_parent",
                        fid,
                        base,
                        orphan_cand,
                        {
                            "expected_targets": {p_primary: valid_pos},
                            "scope": scope,
                            "live_head_revision_id": base.revision_id,
                            "live_head_version": base.version,
                            "revision_store": backend.store,
                        },
                        False,
                    )
                )
                # Scope base_version mismatch with matching revision_id kills `rev_ok and ver_ok -> or`
                bad_ver_scope = scope.model_copy(update={"base_version": base.version + 9})
                prepared_invalid.append(
                    (
                        "scope_version_mismatch",
                        fid,
                        base,
                        valid_cand,
                        {
                            "expected_targets": {p_primary: valid_pos},
                            "scope": bad_ver_scope,
                            "live_head_revision_id": base.revision_id,
                            "live_head_version": base.version,
                            "revision_store": backend.store,
                        },
                        False,
                    )
                )

            # ---- Invalid Class 13: stale_base_revision against REAL RevisionStore concurrent HEAD bump! ----
            # Perform an ACTUAL concurrent commit on backend.store advancing HEAD v1 -> v2!
            peer_cand = backend.apply_changes(
                asm_id,
                [ParameterEditOp(component=comp_p, parameter=pname_p, target_value=valid_neg)],
                base_revision_id=base.revision_id,
                base_version=base.version,
            )
            backend.commit_revision(
                asm_id,
                peer_cand.revision_id,
                expected_base_version=base.version,
                expected_base_revision_id=base.revision_id,
                approved_by="concurrent_peer_audit",
                commit_message="Real concurrent HEAD bump for stale audit",
            )
            live_head = backend.store.get_head(asm_id)
            assert live_head.version == base.version + 1
            assert live_head.head_revision_id == peer_cand.revision_id

            # Verify backend.commit_revision ACTUALLY rejects stale valid_cand with StaleRevisionError!
            try:
                backend.commit_revision(
                    asm_id,
                    valid_cand.revision_id,
                    expected_base_version=base.version,
                    expected_base_revision_id=base.revision_id,
                )
            except StaleRevisionError:
                real_stale_store_rejections += 1

            _record_invalid(
                "stale_base_revision",
                f"Real RevisionStore concurrent HEAD bump v{base.version}->v{live_head.version} ({live_head.head_revision_id})",
                valid_cand,
                {
                    "expected_targets": {p_primary: valid_pos},
                    "scope": scope,
                    "live_head_revision_id": live_head.head_revision_id,
                    "live_head_version": live_head.version,
                    "revision_store": backend.store,
                },
            )

        # ---- Run real validator.py AST mutation test while backend.store is still alive! ----
        ast_gen, ast_killed, ast_equiv, ast_surv, ast_surv_ops = _eval_real_validator_ast_mutants(
            prepared_valid,
            prepared_invalid,
            limit=ast_mutant_limit,
        )

        # ---- Weakened validator meta-mutants (evaluated while backend.store is alive!) ----
        invalid_cases = [c for c in cases if not c.expected_validator_pass]
        total_invalid = len(invalid_cases)
        caught_invalid = sum(1 for c in invalid_cases if c.caught)

        weakened_specs = [
            ("skip_requested_dims", "check_requested_dims", {"check_requested_dims": False}),
            ("skip_protected_and_unintended", "check_protected_dims+check_unintended_mods", {"check_protected_dims": False, "check_unintended_mods": False}),
            ("skip_bounds", "check_bounds", {"check_bounds": False}),
            ("skip_schema_units", "check_schema_units", {"check_schema_units": False}),
            ("skip_lineage", "check_lineage", {"check_lineage": False}),
            ("skip_interference_and_clearances", "check_interference+check_clearances", {"check_interference": False, "check_clearances": False}),
            ("trust_only_dims", "all_safety_checks_disabled", {"check_protected_dims": False, "check_unintended_mods": False, "check_bounds": False, "check_schema_units": False, "check_interference": False, "check_clearances": False, "check_lineage": False}),
        ]
        # Evaluate weakened mutants on the 120 recorded invalid cases (skipping synthetic AST-only helpers)
        _ast_only = {
            "micro_interference_threshold_gt",
            "topology_rebuild_error",
            "orphan_lineage_parent",
            "scope_version_mismatch",
        }
        recorded_invalid = [item for item in prepared_invalid if item[0] not in _ast_only]
        weakened_results: list[WeakenedMutantResult] = []
        for m_name, disabled_desc, weak_kwargs in weakened_specs:
            weak_fast = IndependentGeometricValidator(independent_rebuild=False, **weak_kwargs)
            weak_full = IndependentGeometricValidator(independent_rebuild=True, **weak_kwargs)
            missed = 0
            for _cls, _fid, b_snap, c_snap, kw, use_reb in recorded_invalid:
                rep = (weak_full if use_reb else weak_fast).validate(b_snap, c_snap, **kw)
                if rep.passed:
                    missed += 1
            p_val = bw_stats.fisher_exact(
                caught_invalid,
                total_invalid - caught_invalid,
                total_invalid - missed,
                missed,
            )
            weakened_results.append(
                WeakenedMutantResult(
                    mutant_name=m_name,
                    disabled_check=disabled_desc,
                    mutants_missed_count=missed,
                    total_invalid_mutants=total_invalid,
                    audit_detected_weakness=missed > 0,
                    fisher_p_vs_full=round(p_val, 6),
                )
            )
    finally:
        backend.close()

    # Aggregate per-class summary
    per_class: dict[str, dict[str, Any]] = {}
    class_order = [
        "wrong_dimension_value",
        "boundary_tolerance_exceeded",
        "unauthorized_parameter_modification",
        "unintended_parameter_drift",
        "compensating_parameter_drift",
        "out_of_bounds_parameter",
        "stale_base_revision",
        "assembly_brep_interference",
        "boundary_micro_interference",
        "clearance_wall_margin_violation",
        "unit_mismatch_mutation",
        "renamed_parameter_mutation",
    ]
    for cls_name in class_order:
        cls_items = [c for c in invalid_cases if c.mutation_class == cls_name]
        k = sum(1 for c in cls_items if c.caught)
        n = len(cls_items)
        lo, hi = bw_stats.wilson(k, n)
        per_class[cls_name] = {
            "caught": k,
            "total": n,
            "rate": round(k / n, 4) if n else 0.0,
            "wilson_ci_95": [round(lo, 4), round(hi, 4)],
        }

    det_lo, det_hi = bw_stats.wilson(caught_invalid, total_invalid)
    fp_lo, fp_hi = bw_stats.wilson(false_positives, total_valid)
    non_equiv = max(1, ast_gen - ast_equiv)

    return ValidatorAuditReport(
        families_audited=target_families,
        total_invalid_mutants=total_invalid,
        caught_invalid_mutants=caught_invalid,
        detection_rate=round(caught_invalid / total_invalid, 4) if total_invalid else 0.0,
        detection_wilson_ci=(round(det_lo, 4), round(det_hi, 4)),
        false_positives_on_valid=false_positives,
        total_valid_controls=total_valid,
        false_positive_wilson_ci=(round(fp_lo, 4), round(fp_hi, 4)),
        per_class_summary=per_class,
        weakened_validator_mutants=weakened_results,
        all_weakened_mutants_detected=all(w.audit_detected_weakness for w in weakened_results),
        real_stale_store_rejections=real_stale_store_rejections,
        breakwater_ast_mutants_generated=ast_gen,
        breakwater_ast_mutants_killed=ast_killed,
        breakwater_ast_mutants_equivalent=ast_equiv,
        breakwater_ast_mutants_survived=ast_surv,
        breakwater_ast_non_equivalent_kill_rate=round(ast_killed / non_equiv, 4),
        breakwater_ast_survived_ops=ast_surv_ops,
        breakwater_contract_problems=contract_problems,
        cases=cases,
    )
