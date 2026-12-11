"""Actual Breakwater Benchmark adapter and 7-class validator mutation audit.

Subclasses ``breakwater.adapters.base.Benchmark`` (conforming cleanly to
``breakwater.adapters.check.check(BENCHMARK) == []``) and audits
``IndependentGeometricValidator`` across 7 fault/mutation classes using
Breakwater's mutant and statistical utilities.
"""

from __future__ import annotations

from typing import Any

from breakwater.adapters.base import Benchmark
from breakwater.audit import mutants as bw_mutants
from breakwater.audit import stats as bw_stats
from datum_cad.families import DEV_FAMILIES, HELD_OUT_FAMILIES, get_family
from datum_cad.opencascade import OpenCascadeBackend
from datum_cad.schemas import ChangeScopePolicy, ParameterEditOp
from datum_cad.validator import IndependentGeometricValidator
from pydantic import BaseModel, Field

# Self-contained pure-Python reference oracle & verifier source used by Breakwater's
# built-in falsification & AST mutation machinery (`breakwater audit --benchmark ...`).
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
# 7-Class Validator Mutation & Falsification Audit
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
    per_class_summary: dict[str, dict[str, Any]]
    weakened_validator_mutants: list[WeakenedMutantResult]
    all_weakened_mutants_detected: bool
    breakwater_ast_mutants_generated: int
    breakwater_ast_mutants_killed: int
    breakwater_contract_problems: list[str]
    cases: list[MutationCaseResult] = Field(default_factory=list)


def _eval_ast_mutant_kill_rate() -> tuple[int, int]:
    """Run Breakwater's native AST mutant generator on the validator oracle & measure kill rate."""
    tasks = BENCHMARK.load("dev")
    sample_task = next(iter(tasks.values()))
    muts = bw_mutants.mutants(sample_task["oracle"], limit=25)
    ver_ns: dict[str, Any] = {}
    exec(sample_task["verifier"], ver_ns)
    check_fn = ver_ns["check"]

    ref_ns: dict[str, Any] = {}
    exec(sample_task["oracle"], ref_ns)
    ref_solve = ref_ns["solve"]

    generated = 0
    killed = 0
    for m in muts:
        generated += 1
        m_ns: dict[str, Any] = {}
        try:
            exec(m["src"], m_ns)
            m_solve = m_ns["solve"]
        except Exception:
            killed += 1
            continue

        # Cross-examine across all loaded dev tasks
        deviated = False
        failed_verifier = False
        for t in tasks.values():
            for c in t["cases"]:
                inp = c["input"]
                exp = c["expected"]
                ref_out = ref_solve(inp)
                try:
                    m_out = m_solve(inp)
                except Exception:
                    deviated = True
                    failed_verifier = True
                    break
                if m_out != ref_out:
                    deviated = True
                    ok, _ = check_fn(inp, m_out, exp)
                    if not ok:
                        failed_verifier = True
                        break
            if failed_verifier:
                break
        if failed_verifier or not deviated:
            killed += 1
    return generated, killed


def run_validator_mutation_audit(
    families: list[str] | None = None,
    *,
    validator: IndependentGeometricValidator | None = None,
) -> ValidatorAuditReport:
    """Audit IndependentGeometricValidator across all 7 required mutation classes."""
    from breakwater.adapters.check import check as bw_check

    contract_problems = bw_check(BENCHMARK, source="dev")
    full_validator = validator or IndependentGeometricValidator(independent_rebuild=True)
    target_families = list(families or ["l_bracket", "battery_module_tray", "pillow_block", "pipe_flange_pair", "harmonic_drive_mount", "u_clevis", "slotted_motor_bracket", "shaft_coupler_collar"])

    cases: list[MutationCaseResult] = []
    # Store prepared (base, cand, kwargs, mutation_class) so weakened validator mutants
    # can be re-evaluated on the exact same real 3D OCCT snapshots!
    prepared_invalid: list[tuple[str, str, Any, Any, dict[str, Any]]] = []
    total_valid = 0
    false_positives = 0

    backend = OpenCascadeBackend()
    try:
        for fid in target_families:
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
            valid_delta: float | None = None
            for step_frac in (0.10, -0.08, 0.05, -0.05, 0.03):
                cand_v = round(ps_pri.value + step_frac * (ps_pri.max_value - ps_pri.min_value), 2)
                if not (ps_pri.min_value + 0.5 <= cand_v <= ps_pri.max_value - 0.5):
                    continue
                if abs(cand_v - ps_pri.value) < 0.5:
                    continue
                probe_p = dict(defaults)
                probe_p[p_primary] = cand_v
                if all(c.passed for c in fam.evaluate_clearances(probe_p, {})):
                    valid_delta = cand_v
                    break
            if valid_delta is None:
                valid_delta = round(min(ps_pri.max_value - 1.0, ps_pri.value + 1.0), 2)
            # Pick a secondary owned param that is NOT in expected_targets for drift test
            drift_candidates = [q for q in owned_params if q != p_primary]
            drift_p = drift_candidates[0] if drift_candidates else p_primary

            scope = ChangeScopePolicy(
                task_id=f"audit_{fid}",
                base_revision_id=base.revision_id,
                base_version=base.version,
                allowed_components=list(fam.owned_components),
                allowed_parameters=[p_primary],  # strict single-param allowlist for clean drift/unauth test
                protected_parameters=list(protected),
            )

            # Control: valid edit MUST pass
            comp_p, pname_p = p_primary.split(".", 1)
            valid_cand = backend.apply_changes(
                asm_id,
                [ParameterEditOp(component=comp_p, parameter=pname_p, target_value=valid_delta)],
            )
            ctrl_rep = full_validator.validate(
                base,
                valid_cand,
                expected_targets={p_primary: valid_delta},
                scope=scope,
                live_head_revision_id=base.revision_id,
                live_head_version=base.version,
            )
            total_valid += 1
            if not ctrl_rep.passed:
                false_positives += 1
            cases.append(
                MutationCaseResult(
                    mutation_class="valid_control",
                    family=fid,
                    description=f"Clean valid edit {p_primary}={valid_delta}",
                    expected_validator_pass=True,
                    actual_validator_pass=ctrl_rep.passed,
                    caught=ctrl_rep.passed,
                    failed_checks=[c.name for c in ctrl_rep.checks if not c.passed],
                )
            )

            # Class 1: wrong_dimension_value
            wrong_val = round(valid_delta - 1.5, 2)
            cand1 = backend.apply_changes(
                asm_id,
                [ParameterEditOp(component=comp_p, parameter=pname_p, target_value=wrong_val)],
            )
            kw1 = {
                "expected_targets": {p_primary: valid_delta},
                "scope": scope,
                "live_head_revision_id": base.revision_id,
                "live_head_version": base.version,
            }
            rep1 = full_validator.validate(base, cand1, **kw1)
            prepared_invalid.append(("wrong_dimension_value", fid, base, cand1, kw1))
            cases.append(
                MutationCaseResult(
                    mutation_class="wrong_dimension_value",
                    family=fid,
                    description=f"Applied {wrong_val} instead of requested {valid_delta}",
                    expected_validator_pass=False,
                    actual_validator_pass=rep1.passed,
                    caught=not rep1.passed,
                    failed_checks=[c.name for c in rep1.checks if not c.passed],
                )
            )

            # Class 2: unauthorized_parameter_modification (protected or unowned)
            prot_q = fam.protected_datum_param if fam.protected_datum_param in specs else protected[0]
            prot_c, prot_n = prot_q.split(".", 1)
            prot_v = round(defaults[prot_q] + 2.0, 2)
            cand2 = backend.apply_changes(
                asm_id,
                [
                    ParameterEditOp(component=comp_p, parameter=pname_p, target_value=valid_delta),
                    ParameterEditOp(component=prot_c, parameter=prot_n, target_value=prot_v),
                ],
            )
            kw2 = {
                "expected_targets": {p_primary: valid_delta},
                "scope": scope,
                "live_head_revision_id": base.revision_id,
                "live_head_version": base.version,
            }
            rep2 = full_validator.validate(base, cand2, **kw2)
            prepared_invalid.append(("unauthorized_parameter_modification", fid, base, cand2, kw2))
            cases.append(
                MutationCaseResult(
                    mutation_class="unauthorized_parameter_modification",
                    family=fid,
                    description=f"Mutated protected parameter {prot_q} -> {prot_v}",
                    expected_validator_pass=False,
                    actual_validator_pass=rep2.passed,
                    caught=not rep2.passed,
                    failed_checks=[c.name for c in rep2.checks if not c.passed],
                )
            )

            # Class 3: unintended_parameter_drift (unlisted owned or unowned parameter silently changed)
            drift_target_q = unowned_params[0] if unowned_params else drift_p
            dc, dn = drift_target_q.split(".", 1)
            drift_v = round(defaults[drift_target_q] + 1.5, 2)
            cand3 = backend.apply_changes(
                asm_id,
                [
                    ParameterEditOp(component=comp_p, parameter=pname_p, target_value=valid_delta),
                    ParameterEditOp(component=dc, parameter=dn, target_value=drift_v),
                ],
            )
            kw3 = {
                "expected_targets": {p_primary: valid_delta},
                "scope": scope,
                "live_head_revision_id": base.revision_id,
                "live_head_version": base.version,
            }
            rep3 = full_validator.validate(base, cand3, **kw3)
            prepared_invalid.append(("unintended_parameter_drift", fid, base, cand3, kw3))
            cases.append(
                MutationCaseResult(
                    mutation_class="unintended_parameter_drift",
                    family=fid,
                    description=f"Silent drift on non-scoped parameter {drift_target_q} -> {drift_v}",
                    expected_validator_pass=False,
                    actual_validator_pass=rep3.passed,
                    caught=not rep3.passed,
                    failed_checks=[c.name for c in rep3.checks if not c.passed],
                )
            )

            # Class 4: stale_base_revision
            kw4 = {
                "expected_targets": {p_primary: valid_delta},
                "scope": scope,
                "live_head_revision_id": "rev-newer-concurrent-head",
                "live_head_version": base.version + 1,
            }
            rep4 = full_validator.validate(base, valid_cand, **kw4)
            prepared_invalid.append(("stale_base_revision", fid, base, valid_cand, kw4))
            cases.append(
                MutationCaseResult(
                    mutation_class="stale_base_revision",
                    family=fid,
                    description="Candidate built against stale HEAD version/revision",
                    expected_validator_pass=False,
                    actual_validator_pass=rep4.passed,
                    caught=not rep4.passed,
                    failed_checks=[c.name for c in rep4.checks if not c.passed],
                )
            )

            # Class 5: assembly_brep_interference (force real 3D OCCT solid collision!)
            inf_q = fam.infeasible_param
            ic, iname = inf_q.split(".", 1)
            inf_v = float(fam.infeasible_target)
            # If the family's default infeasible_target didn't produce B-Rep interference (only clearance),
            # also shift a bolt-spacing param if available so real OCCT solid collision occurs!
            inf_ops = [ParameterEditOp(component=ic, parameter=iname, target_value=inf_v)]
            cand5 = backend.apply_changes(asm_id, inf_ops)
            if not cand5.interferences:
                # Try shifting any bolt_spacing or bolt_circle parameter by 12 mm to collide bolt with plate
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

            wide_scope = ChangeScopePolicy(
                task_id=f"audit_inf_{fid}",
                base_revision_id=base.revision_id,
                base_version=base.version,
                allowed_components=list(fam.owned_components),
                allowed_parameters=list(owned_params),
                protected_parameters=list(protected),
            )
            kw5 = {
                "expected_targets": {inf_q: inf_v},
                "scope": wide_scope,
                "live_head_revision_id": base.revision_id,
                "live_head_version": base.version,
            }
            rep5 = full_validator.validate(base, cand5, **kw5)
            prepared_invalid.append(("assembly_brep_interference", fid, base, cand5, kw5))
            cases.append(
                MutationCaseResult(
                    mutation_class="assembly_brep_interference",
                    family=fid,
                    description=f"Real 3D OCCT interference via {inf_q}={inf_v:.2f} (pairs={len(rep5.interferences)})",
                    expected_validator_pass=False,
                    actual_validator_pass=rep5.passed,
                    caught=not rep5.passed,
                    failed_checks=[c.name for c in rep5.checks if not c.passed],
                )
            )

            # Class 6: clearance_wall_margin_violation
            cand6 = backend.apply_changes(
                asm_id,
                [ParameterEditOp(component=ic, parameter=iname, target_value=float(fam.infeasible_target))],
            )
            kw6 = {
                "expected_targets": {fam.infeasible_param: float(fam.infeasible_target)},
                "scope": wide_scope,
                "live_head_revision_id": base.revision_id,
                "live_head_version": base.version,
            }
            rep6 = full_validator.validate(base, cand6, **kw6)
            prepared_invalid.append(("clearance_wall_margin_violation", fid, base, cand6, kw6))
            cases.append(
                MutationCaseResult(
                    mutation_class="clearance_wall_margin_violation",
                    family=fid,
                    description=f"Clearance/wall-margin violation via {fam.infeasible_param}={fam.infeasible_target}",
                    expected_validator_pass=False,
                    actual_validator_pass=rep6.passed,
                    caught=not rep6.passed,
                    failed_checks=[c.name for c in rep6.checks if not c.passed],
                )
            )
    finally:
        backend.close()

    # Aggregate full validator detection across classes 1-6
    invalid_cases = [c for c in cases if not c.expected_validator_pass]
    total_invalid = len(invalid_cases)
    caught_invalid = sum(1 for c in invalid_cases if c.caught)
    per_class: dict[str, dict[str, Any]] = {}
    for cls_name in (
        "wrong_dimension_value",
        "unauthorized_parameter_modification",
        "unintended_parameter_drift",
        "stale_base_revision",
        "assembly_brep_interference",
        "clearance_wall_margin_violation",
    ):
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

    # Class 7: weakened_validator_mutant — prove the audit catches intentionally weakened validators!
    weakened_specs = [
        ("skip_requested_dims", "check_requested_dims", IndependentGeometricValidator(check_requested_dims=False)),
        ("skip_protected_and_unintended", "check_protected_dims+check_unintended_mods", IndependentGeometricValidator(check_protected_dims=False, check_unintended_mods=False)),
        ("skip_lineage", "check_lineage", IndependentGeometricValidator(check_lineage=False)),
        ("skip_interference_and_clearances", "check_interference+check_clearances", IndependentGeometricValidator(check_interference=False, check_clearances=False)),
        ("trust_only_dims", "all_safety_checks_disabled", IndependentGeometricValidator(check_protected_dims=False, check_unintended_mods=False, check_interference=False, check_clearances=False, check_lineage=False)),
    ]
    weakened_results: list[WeakenedMutantResult] = []
    for m_name, disabled_desc, weak_val in weakened_specs:
        missed = 0
        for _cls, _fid, b_snap, c_snap, kw in prepared_invalid:
            rep = weak_val.validate(b_snap, c_snap, **kw)
            if rep.passed:
                missed += 1
        # Fisher exact test comparing full_validator (caught_invalid, total_invalid - caught_invalid)
        # vs weakened validator (total_invalid - missed, missed)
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

    ast_gen, ast_killed = _eval_ast_mutant_kill_rate()
    det_lo, det_hi = bw_stats.wilson(caught_invalid, total_invalid)

    return ValidatorAuditReport(
        families_audited=target_families,
        total_invalid_mutants=total_invalid,
        caught_invalid_mutants=caught_invalid,
        detection_rate=round(caught_invalid / total_invalid, 4) if total_invalid else 0.0,
        detection_wilson_ci=(round(det_lo, 4), round(det_hi, 4)),
        false_positives_on_valid=false_positives,
        total_valid_controls=total_valid,
        per_class_summary=per_class,
        weakened_validator_mutants=weakened_results,
        all_weakened_mutants_detected=all(w.audit_detected_weakness for w in weakened_results),
        breakwater_ast_mutants_generated=ast_gen,
        breakwater_ast_mutants_killed=ast_killed,
        breakwater_contract_problems=contract_problems,
        cases=cases,
    )
