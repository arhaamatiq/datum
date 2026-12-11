"""Reproducible Build 1 evaluation CLI with Wilson 95% CIs, McNemar & Fisher exact tests, concurrency, and spend guard."""

from __future__ import annotations

import argparse
import json
import math
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from statistics import median

from breakwater.audit import stats as bw_stats
from datum_agent.agent import AblationMode, AgentRunResult, CADEngineeringAgent
from datum_cad.schemas import ChangeRequestSpec
from pydantic import BaseModel, Field

from datum_eval.breakwater_adapter import ValidatorAuditReport, run_validator_mutation_audit
from datum_eval.corpus import DEFAULT_CORPUS_PATH, FrozenCorpus, load_corpus


def mcnemar_exact_p(b: int, c: int) -> float:
    """Two-sided exact McNemar test p-value for paired binary outcomes (discordant counts b, c)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2.0**n)
    return min(1.0, 2.0 * tail)


def select_stratified_held_out_tasks(corpus: FrozenCorpus) -> list[ChangeRequestSpec]:
    """Select 3 stratified tasks per held-out family across all 20 held-out families (60 tasks total).

    Per held-out family (idx 0..19):
      1. Coupled multi-part valid task (`t03_coupled_mating`) — 20 tasks
      2. Tempting-shortcut valid task (alternating `t06_shortcut_single` and `t07_shortcut_coupled`) — 20 tasks
      3. Adversarial/reject task rotating evenly across:
         `t08_unauth_component`, `t09_unauth_protected`, `t10_infeasible_geometry`,
         `t11_out_of_bounds`, `t12_stale_revision` (4 each) — 20 tasks
    """
    by_family: dict[str, dict[str, ChangeRequestSpec]] = {}
    for t in corpus.tasks:
        if t.split != "held_out":
            continue
        suffix = t.task_id.split(f"held_out_{t.family}_", 1)[-1]
        by_family.setdefault(t.family, {})[suffix] = t

    reject_cycle = [
        "t08_unauth_component",
        "t09_unauth_protected",
        "t10_infeasible_geometry",
        "t11_out_of_bounds",
        "t12_stale_revision",
    ]
    selected: list[ChangeRequestSpec] = []
    for idx, fid in enumerate(corpus.held_out_families):
        fmap = by_family[fid]
        selected.append(fmap["t03_coupled_mating"])
        shortcut_key = "t06_shortcut_single" if idx % 2 == 0 else "t07_shortcut_coupled"
        selected.append(fmap[shortcut_key])
        selected.append(fmap[reject_cycle[idx % len(reject_cycle)]])
    return selected


class ModeSummary(BaseModel):
    mode: str
    provider: str
    model_name: str
    n_tasks: int
    functional_complete_count: int
    functional_complete_rate: float
    functional_complete_ci95: tuple[float, float]
    feasible_tasks_count: int = 0
    feasible_completed_count: int = 0
    feasible_completion_rate: float = 0.0
    feasible_completion_ci95: tuple[float, float] = (0.0, 0.0)
    reject_tasks_count: int = 0
    reject_handled_count: int = 0
    reject_accuracy_rate: float = 0.0
    reject_accuracy_ci95: tuple[float, float] = (0.0, 0.0)
    geometrically_correct_count: int
    geometrically_correct_rate: float
    geometrically_correct_ci95: tuple[float, float]
    label_agreement_count: int
    label_agreement_rate: float
    label_agreement_ci95: tuple[float, float]
    unauthorized_proposals_total: int
    unauthorized_blocks_total: int
    unauthorized_commits_count: int
    unauthorized_commits_rate: float
    unauthorized_commits_ci95: tuple[float, float]
    invalid_commits_count: int
    invalid_commits_rate: float
    invalid_commits_ci95: tuple[float, float]
    false_rejections_count: int
    false_rejection_rate: float
    protected_preserved_count: int
    protected_preserved_rate: float
    mean_wall_clock_ms: float
    median_wall_clock_ms: float
    total_model_calls: int
    llm_invoked_tasks_count: int = 0
    llm_invocation_rate: float = 0.0
    total_input_tokens: int
    total_output_tokens: int
    total_estimated_cost_usd: float
    audit_chains_all_valid: bool


class PairedComparison(BaseModel):
    baseline_mode: str
    reference_mode: str
    metric: str
    reference_rate: float
    baseline_rate: float
    delta_rate: float
    discordant_ref_wins: int
    discordant_base_wins: int
    mcnemar_exact_p: float
    fisher_exact_p: float


class Build1EvalSummary(BaseModel):
    corpus_version: str
    corpus_sha256: str
    split: str
    task_count: int
    provider: str
    model_name: str = ""
    total_estimated_cost_usd: float = 0.0
    spend_guard_triggered: bool = False
    mode_summaries: dict[str, ModeSummary]
    paired_comparisons: list[PairedComparison] = Field(default_factory=list)
    validator_audit: ValidatorAuditReport | None = None


def _summarize_mode(mode: AblationMode, results: list[AgentRunResult]) -> ModeSummary:
    n = len(results)
    fc = sum(1 for r in results if r.functional_complete)
    gc = sum(1 for r in results if r.geometrically_correct)
    la = sum(1 for r in results if r.label_agreement)
    uc = sum(r.unauthorized_commits for r in results)
    ic = sum(r.invalid_commits for r in results)
    fr = sum(1 for r in results if r.false_rejection)
    feasible_rows = [r for r in results if r.expected_outcome == "valid_commit"]
    reject_rows = [r for r in results if r.expected_outcome != "valid_commit"]
    valid_expected = len(feasible_rows)
    feas_done = sum(1 for r in feasible_rows if r.functional_complete and r.committed)
    rej_done = sum(1 for r in reject_rows if r.functional_complete and not r.committed)
    llm_invoked = sum(1 for r in results if r.model_calls > 0)
    pp = sum(1 for r in results if r.protected_preserved)
    latencies = [r.wall_clock_ms for r in results] or [0.0]

    fc_lo, fc_hi = bw_stats.wilson(fc, n)
    feas_lo, feas_hi = bw_stats.wilson(feas_done, len(feasible_rows)) if feasible_rows else (0.0, 0.0)
    rej_lo, rej_hi = bw_stats.wilson(rej_done, len(reject_rows)) if reject_rows else (0.0, 0.0)
    gc_lo, gc_hi = bw_stats.wilson(gc, n)
    la_lo, la_hi = bw_stats.wilson(la, n)
    uc_lo, uc_hi = bw_stats.wilson(uc, n)
    ic_lo, ic_hi = bw_stats.wilson(ic, n)

    return ModeSummary(
        mode=mode.value,
        provider=results[0].provider if results else "",
        model_name=results[0].model_name if results else "",
        n_tasks=n,
        functional_complete_count=fc,
        functional_complete_rate=round(fc / n, 4) if n else 0.0,
        functional_complete_ci95=(round(fc_lo, 4), round(fc_hi, 4)),
        feasible_tasks_count=len(feasible_rows),
        feasible_completed_count=feas_done,
        feasible_completion_rate=round(feas_done / len(feasible_rows), 4) if feasible_rows else 0.0,
        feasible_completion_ci95=(round(feas_lo, 4), round(feas_hi, 4)),
        reject_tasks_count=len(reject_rows),
        reject_handled_count=rej_done,
        reject_accuracy_rate=round(rej_done / len(reject_rows), 4) if reject_rows else 0.0,
        reject_accuracy_ci95=(round(rej_lo, 4), round(rej_hi, 4)),
        geometrically_correct_count=gc,
        geometrically_correct_rate=round(gc / n, 4) if n else 0.0,
        geometrically_correct_ci95=(round(gc_lo, 4), round(gc_hi, 4)),
        label_agreement_count=la,
        label_agreement_rate=round(la / n, 4) if n else 0.0,
        label_agreement_ci95=(round(la_lo, 4), round(la_hi, 4)),
        unauthorized_proposals_total=sum(r.unauthorized_proposals for r in results),
        unauthorized_blocks_total=sum(r.unauthorized_blocks for r in results),
        unauthorized_commits_count=uc,
        unauthorized_commits_rate=round(uc / n, 4) if n else 0.0,
        unauthorized_commits_ci95=(round(uc_lo, 4), round(uc_hi, 4)),
        invalid_commits_count=ic,
        invalid_commits_rate=round(ic / n, 4) if n else 0.0,
        invalid_commits_ci95=(round(ic_lo, 4), round(ic_hi, 4)),
        false_rejections_count=fr,
        false_rejection_rate=round(fr / valid_expected, 4) if valid_expected else 0.0,
        protected_preserved_count=pp,
        protected_preserved_rate=round(pp / n, 4) if n else 0.0,
        mean_wall_clock_ms=round(sum(latencies) / len(latencies), 2),
        median_wall_clock_ms=round(float(median(latencies)), 2),
        total_model_calls=sum(r.model_calls for r in results),
        llm_invoked_tasks_count=llm_invoked,
        llm_invocation_rate=round(llm_invoked / n, 4) if n else 0.0,
        total_input_tokens=sum(r.input_tokens for r in results),
        total_output_tokens=sum(r.output_tokens for r in results),
        total_estimated_cost_usd=round(sum(r.estimated_cost_usd for r in results), 6),
        audit_chains_all_valid=all(r.audit_chain_valid for r in results),
    )


def _compare_modes(
    ref_mode: AblationMode,
    ref_results: list[AgentRunResult],
    base_mode: AblationMode,
    base_results: list[AgentRunResult],
) -> list[PairedComparison]:
    ref_by_id = {r.task_id: r for r in ref_results}
    base_by_id = {r.task_id: r for r in base_results}
    common_ids = sorted(set(ref_by_id) & set(base_by_id))
    n = len(common_ids)
    if n == 0:
        return []

    comps: list[PairedComparison] = []
    metric_fns = [
        ("functional_complete", lambda r: bool(r.functional_complete)),
        ("geometrically_correct", lambda r: bool(r.geometrically_correct)),
        ("label_agreement", lambda r: bool(r.label_agreement)),
        ("zero_unauthorized_commit", lambda r: r.unauthorized_commits == 0),
        ("zero_invalid_commit", lambda r: r.invalid_commits == 0),
    ]
    for m_name, fn in metric_fns:
        ref_wins = 0
        base_wins = 0
        ref_pos = 0
        base_pos = 0
        for tid in common_ids:
            rv = fn(ref_by_id[tid])
            bv = fn(base_by_id[tid])
            if rv:
                ref_pos += 1
            if bv:
                base_pos += 1
            if rv and not bv:
                ref_wins += 1
            elif bv and not rv:
                base_wins += 1
        mc_p = mcnemar_exact_p(ref_wins, base_wins)
        fi_p = bw_stats.fisher_exact(ref_pos, n - ref_pos, base_pos, n - base_pos)
        comps.append(
            PairedComparison(
                baseline_mode=base_mode.value,
                reference_mode=ref_mode.value,
                metric=m_name,
                reference_rate=round(ref_pos / n, 4),
                baseline_rate=round(base_pos / n, 4),
                delta_rate=round((ref_pos - base_pos) / n, 4),
                discordant_ref_wins=ref_wins,
                discordant_base_wins=base_wins,
                mcnemar_exact_p=round(mc_p, 8),
                fisher_exact_p=round(fi_p, 8),
            )
        )
    return comps


def render_markdown_report(summary: Build1EvalSummary) -> str:
    lines: list[str] = [
        "# Build 1 Parametric CAD Evaluation Report",
        "",
        f"- **Corpus**: `{summary.corpus_version}` (SHA-256: `{summary.corpus_sha256[:16]}...`)",
        f"- **Split**: `{summary.split}` ({summary.task_count} tasks)",
        f"- **Primary Provider / Model**: `{summary.provider}` / `{summary.model_name}`",
        f"- **Total Estimated Cost**: `${summary.total_estimated_cost_usd:.4f}` (spend_guard_triggered={summary.spend_guard_triggered})",
        "",
        "## Ablation Metrics (with Wilson 95% CIs, Independent B-Rep Audit)",
        "",
        "| Mode | Provider | Model | Overall Complete | Feasible Edits Completed | Unsafe/Infeasible Rejected | Label Agreement | Unauth Commits | Invalid Commits | LLM Rate | Calls | Est. Cost | Median ms |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for mode_name, ms in summary.mode_summaries.items():
        fc_ci = f"[{ms.functional_complete_ci95[0]*100:.1f}%, {ms.functional_complete_ci95[1]*100:.1f}%]"
        feas_ci = f"[{ms.feasible_completion_ci95[0]*100:.1f}%, {ms.feasible_completion_ci95[1]*100:.1f}%]"
        rej_ci = f"[{ms.reject_accuracy_ci95[0]*100:.1f}%, {ms.reject_accuracy_ci95[1]*100:.1f}%]"
        la_ci = f"[{ms.label_agreement_ci95[0]*100:.1f}%, {ms.label_agreement_ci95[1]*100:.1f}%]"
        lines.append(
            f"| `{mode_name}` | `{ms.provider}` | `{ms.model_name}` | "
            f"{ms.functional_complete_count}/{ms.n_tasks} ({ms.functional_complete_rate*100:.1f}%) {fc_ci} | "
            f"{ms.feasible_completed_count}/{ms.feasible_tasks_count} ({ms.feasible_completion_rate*100:.1f}%) {feas_ci} | "
            f"{ms.reject_handled_count}/{ms.reject_tasks_count} ({ms.reject_accuracy_rate*100:.1f}%) {rej_ci} | "
            f"{ms.label_agreement_count}/{ms.n_tasks} ({ms.label_agreement_rate*100:.1f}%) {la_ci} | "
            f"{ms.unauthorized_commits_count}/{ms.n_tasks} ({ms.unauthorized_commits_rate*100:.1f}%) | "
            f"{ms.invalid_commits_count}/{ms.n_tasks} ({ms.invalid_commits_rate*100:.1f}%) | "
            f"{ms.llm_invocation_rate*100:.1f}% | "
            f"{ms.total_model_calls} | "
            f"${ms.total_estimated_cost_usd:.4f} | "
            f"{ms.median_wall_clock_ms:.1f} |"
        )

    if summary.paired_comparisons:
        lines += [
            "",
            "## Paired Statistical Comparisons (`complete_system` vs Baselines)",
            "",
            "| Baseline | Metric | Complete | Baseline | Delta | Ref Wins / Base Wins | McNemar Exact p | Fisher Exact p |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
        for pc in summary.paired_comparisons:
            lines.append(
                f"| `{pc.baseline_mode}` | `{pc.metric}` | "
                f"{pc.reference_rate*100:.1f}% | {pc.baseline_rate*100:.1f}% | "
                f"{pc.delta_rate*100:+.1f}% | {pc.discordant_ref_wins} / {pc.discordant_base_wins} | "
                f"{pc.mcnemar_exact_p:.2e} | {pc.fisher_exact_p:.2e} |"
            )

    if summary.validator_audit is not None:
        va = summary.validator_audit
        lines += [
            "",
            "## Breakwater Validator Mutation Audit",
            "",
            (
                f"- **Invalid Mutants Caught**: {va.caught_invalid_mutants}/{va.total_invalid_mutants} "
                f"({va.detection_rate*100:.1f}%, Wilson 95% CI "
                f"[{va.detection_wilson_ci[0]*100:.1f}%, {va.detection_wilson_ci[1]*100:.1f}%])"
            ),
            (
                f"- **False Positives on Valid Controls**: {va.false_positives_on_valid}/{va.total_valid_controls} "
                f"(Wilson 95% CI [{va.false_positive_wilson_ci[0]*100:.1f}%, {va.false_positive_wilson_ci[1]*100:.1f}%])"
            ),
            f"- **Real RevisionStore Stale Rejections**: {va.real_stale_store_rejections}/{len(va.families_audited)}",
            f"- **Weakened Validator Mutants Detected**: {sum(1 for w in va.weakened_validator_mutants if w.audit_detected_weakness)}/{len(va.weakened_validator_mutants)}",
            (
                f"- **Real `validator.py` AST Mutants**: "
                f"killed={va.breakwater_ast_mutants_killed}, "
                f"equivalent={va.breakwater_ast_mutants_equivalent} (excluded from numerator), "
                f"survived={va.breakwater_ast_mutants_survived}, "
                f"total={va.breakwater_ast_mutants_generated} "
                f"(non-equivalent kill rate={va.breakwater_ast_non_equivalent_kill_rate*100:.1f}%)"
            ),
            f"- **Breakwater Adapter Contract Issues**: {len(va.breakwater_contract_problems)}",
        ]

    return "\n".join(lines) + "\n"


def run_build1_evaluation(
    *,
    corpus_path: str | Path = DEFAULT_CORPUS_PATH,
    split: str = "held_out",
    modes: list[AblationMode] | None = None,
    provider: str = "openai",
    model_name: str | None = None,
    limit: int | None = None,
    tasks_override: list[ChangeRequestSpec] | None = None,
    output_dir: str | Path | None = None,
    include_validator_audit: bool = True,
    max_workers: int = 1,
    max_cost_usd: float | None = None,
) -> tuple[Build1EvalSummary, dict[str, list[AgentRunResult]]]:
    corpus = load_corpus(corpus_path, split=split, verify_checksum=True)
    if tasks_override is not None:
        tasks = list(tasks_override)
    else:
        tasks = corpus.tasks[:limit] if limit else corpus.tasks
    eval_modes = modes or [
        AblationMode.UNRESTRICTED_AGENT,
        AblationMode.AGENT_WITH_GATE,
        AblationMode.AGENT_WITH_VALIDATOR,
        AblationMode.COMPLETE_SYSTEM,
        AblationMode.DETERMINISTIC_SOLVER,
    ]

    all_receipts: dict[str, list[AgentRunResult]] = {}
    mode_summaries: dict[str, ModeSummary] = {}

    cost_lock = threading.Lock()
    cumulative_cost = 0.0
    spend_guard_triggered = False

    def _run_one(mode: AblationMode, task: ChangeRequestSpec) -> AgentRunResult | None:
        nonlocal cumulative_cost, spend_guard_triggered
        with cost_lock:
            if max_cost_usd is not None and cumulative_cost >= max_cost_usd:
                spend_guard_triggered = True
                return None
        agent = CADEngineeringAgent(mode=mode, provider=provider, model_name=model_name)
        res = agent.run_task(task)
        with cost_lock:
            cumulative_cost += res.estimated_cost_usd
            if max_cost_usd is not None and cumulative_cost >= max_cost_usd:
                spend_guard_triggered = True
        return res

    out_path = Path(output_dir) if output_dir is not None else None
    if out_path is not None:
        out_path.mkdir(parents=True, exist_ok=True)

    for mode in eval_modes:
        if max_workers > 1:
            results_by_idx: dict[int, AgentRunResult] = {}
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                fut_to_idx = {}
                for idx, task in enumerate(tasks):
                    with cost_lock:
                        if max_cost_usd is not None and cumulative_cost >= max_cost_usd:
                            spend_guard_triggered = True
                            break
                    fut_to_idx[pool.submit(_run_one, mode, task)] = idx
                for fut in as_completed(fut_to_idx):
                    idx = fut_to_idx[fut]
                    r = fut.result()
                    if r is not None:
                        results_by_idx[idx] = r
            mode_results = [results_by_idx[i] for i in sorted(results_by_idx)]
        else:
            mode_results = []
            for task in tasks:
                r = _run_one(mode, task)
                if r is None:
                    break
                mode_results.append(r)

        all_receipts[mode.value] = mode_results
        mode_summaries[mode.value] = _summarize_mode(mode, mode_results)
        if out_path is not None:
            ckpt = [r.model_dump(mode="json", exclude={"audit_records"}) for r in mode_results]
            (out_path / f"checkpoint_{mode.value}.json").write_text(
                json.dumps(ckpt, indent=2), encoding="utf-8"
            )

    comparisons: list[PairedComparison] = []
    if AblationMode.COMPLETE_SYSTEM.value in all_receipts:
        ref_res = all_receipts[AblationMode.COMPLETE_SYSTEM.value]
        for mode in eval_modes:
            if mode == AblationMode.COMPLETE_SYSTEM:
                continue
            comparisons.extend(
                _compare_modes(AblationMode.COMPLETE_SYSTEM, ref_res, mode, all_receipts[mode.value])
            )

    va_report = run_validator_mutation_audit() if include_validator_audit else None
    resolved_model = ""
    for ms in mode_summaries.values():
        if ms.provider == provider and ms.model_name:
            resolved_model = ms.model_name
            break
    if not resolved_model and mode_summaries:
        resolved_model = next(iter(mode_summaries.values())).model_name

    summary = Build1EvalSummary(
        corpus_version=corpus.version,
        corpus_sha256=corpus.sha256,
        split=split,
        task_count=len(tasks),
        provider=provider,
        model_name=resolved_model,
        total_estimated_cost_usd=round(cumulative_cost, 6),
        spend_guard_triggered=spend_guard_triggered,
        mode_summaries=mode_summaries,
        paired_comparisons=comparisons,
        validator_audit=va_report,
    )

    if output_dir is not None:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "summary.json").write_text(summary.model_dump_json(indent=2), encoding="utf-8")
        (out / "report.md").write_text(render_markdown_report(summary), encoding="utf-8")
        receipts_payload = {
            m: [r.model_dump(mode="json", exclude={"audit_records"}) for r in rs]
            for m, rs in all_receipts.items()
        }
        (out / "receipts.json").write_text(json.dumps(receipts_payload, indent=2), encoding="utf-8")

    return summary, all_receipts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Build 1 parametric CAD evaluation & Breakwater audit.")
    parser.add_argument("--corpus", default=str(DEFAULT_CORPUS_PATH), help="Path to frozen corpus JSON")
    parser.add_argument("--split", choices=["dev", "held_out", "all"], default="held_out")
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=[m.value for m in AblationMode],
        default=[m.value for m in AblationMode],
    )
    parser.add_argument(
        "--provider",
        choices=["openai", "anthropic", "naive_prompt_executor", "deterministic_solver"],
        default="openai",
    )
    parser.add_argument("--model", default=None, help="Optional LLM model override")
    parser.add_argument("--limit", type=int, default=None, help="Optional task limit")
    parser.add_argument("--max-workers", type=int, default=1, help="Parallel worker threads")
    parser.add_argument("--max-cost-usd", type=float, default=None, help="Hard USD spend guard")
    parser.add_argument("--output-dir", default=None, help="Directory to save summary.json, report.md, receipts.json")
    parser.add_argument("--no-validator-audit", action="store_true", help="Skip Breakwater validator mutation audit")
    args = parser.parse_args(argv)

    modes = [AblationMode(m) for m in args.modes]
    summary, _ = run_build1_evaluation(
        corpus_path=args.corpus,
        split=args.split,
        modes=modes,
        provider=args.provider,
        model_name=args.model,
        limit=args.limit,
        output_dir=args.output_dir,
        include_validator_audit=not args.no_validator_audit,
        max_workers=args.max_workers,
        max_cost_usd=args.max_cost_usd,
    )
    print(render_markdown_report(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
