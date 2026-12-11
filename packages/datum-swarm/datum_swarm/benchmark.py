"""Reproducible Build 3 scaling & coupling benchmark runner with 95% bootstrap & Wilson CIs.

Evaluates all 6 baselines across 1, 2, 4, 8, and 16 workers and all 6 coupling/fault regimes
over 3 real 3D OpenCASCADE multi-component assembly families (10–16 parts each), with 3 timed
repeats per task (n = 18 per regime x worker count) plus an uncurated conflict-cluster diagnostic.
Saves raw JSON receipts, aggregated summary statistics, and a data-bound Markdown report to
`runs/build3_swarm/`.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from datum_swarm.baselines import run_baseline
from datum_swarm.models import BaselineKind, CouplingRegime, SwarmRunResult
from datum_swarm.worker_pool import WorkerPoolManager
from datum_swarm.workloads import (
    build_benchmark_task_suite,
    create_swarm_task,
    create_uncurated_conflicting_task,
)

WORKER_COUNTS: list[int] = [1, 2, 4, 8, 16]
PARALLEL_BASELINES: list[BaselineKind] = [
    BaselineKind.NAIVE_PARALLEL,
    BaselineKind.COARSE_LOCK_PARALLEL,
    BaselineKind.DETERMINISTIC_DEP_SCHEDULER,
    BaselineKind.INFO_ROUTED_OCC_SWARM,
    BaselineKind.COMPLETE_GOVERNED_SWARM,
]


def bootstrap_ci(
    values: list[float],
    *,
    n_resamples: int = 2000,
    alpha: float = 0.05,
    seed: int = 42,
) -> tuple[float, float, float]:
    """Return (mean, ci_low, ci_high) via deterministic percentile bootstrap."""
    if not values:
        return 0.0, 0.0, 0.0
    arr = np.asarray(values, dtype=np.float64)
    mean = float(np.mean(arr))
    if len(arr) == 1:
        return round(mean, 4), round(mean, 4), round(mean, 4)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_resamples, len(arr)))
    means = np.mean(arr[idx], axis=1)
    lo = float(np.quantile(means, alpha / 2.0))
    hi = float(np.quantile(means, 1.0 - alpha / 2.0))
    return round(mean, 4), round(lo, 4), round(hi, 4)


def wilson_ci(
    successes: int,
    total: int,
    *,
    z: float = 1.959963984540054,
) -> tuple[float, float, float]:
    """Return (rate, ci_low, ci_high) via exact 95% Wilson score interval."""
    if total <= 0:
        return 0.0, 0.0, 0.0
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    margin = (z / denom) * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)
    return round(p, 4), round(max(0.0, center - margin), 4), round(min(1.0, center + margin), 4)


def _summarize_group(
    runs: list[SwarmRunResult],
    seq_time_by_task_rep: dict[tuple[str, int], float],
    seq_mean_time_by_task: dict[str, float],
    seq_success_by_task_rep: dict[tuple[str, int], bool],
) -> dict[str, Any]:
    n = len(runs)
    wall_ms = [r.wall_clock_ms for r in runs]
    occt_ms = [r.occt_rebuild_ms for r in runs]
    speedups = [
        seq_time_by_task_rep.get((r.task_id, r.repeat_index), seq_mean_time_by_task[r.task_id])
        / max(0.01, r.wall_clock_ms)
        for r in runs
    ]
    coord_ms = [r.coordination_overhead_ms for r in runs]
    val_ms = [r.validation_ms for r in runs]
    repair_ms = [r.repair_ms for r in runs]
    rework_rates = [r.rework_rate for r in runs]
    routed_tokens = [float(r.routed_tokens_total) for r in runs]
    tok_red = [r.token_reduction_ratio for r in runs]
    densities = [r.coupling_density for r in runs]
    prio_dir_rates = [r.priority_directive_satisfaction_rate for r in runs]
    all_dir_rates = [r.directive_satisfaction_rate for r in runs]

    succ_count = sum(1 for r in runs if r.success)
    seq_succ_count = sum(
        1 for r in runs if seq_success_by_task_rep.get((r.task_id, r.repeat_index), False)
    )

    total_conflicts_det = sum(r.conflicts_detected for r in runs)
    total_conflicts_rep = sum(r.conflicts_repaired for r in runs)
    repair_rate, rep_lo, rep_hi = (
        wilson_ci(total_conflicts_rep, total_conflicts_det)
        if total_conflicts_det > 0
        else (1.0, 1.0, 1.0)
    )

    succ_rate, succ_lo, succ_hi = wilson_ci(succ_count, n)
    seq_succ_rate = seq_succ_count / max(1, n)

    w_mean, w_lo, w_hi = bootstrap_ci(wall_ms)
    o_mean, o_lo, o_hi = bootstrap_ci(occt_ms)
    s_mean, s_lo, s_hi = bootstrap_ci(speedups)
    c_mean, c_lo, c_hi = bootstrap_ci(coord_ms)
    v_mean, v_lo, v_hi = bootstrap_ci(val_ms)
    rp_mean, rp_lo, rp_hi = bootstrap_ci(repair_ms)
    t_mean, t_lo, t_hi = bootstrap_ci(routed_tokens)
    tr_mean, tr_lo, tr_hi = bootstrap_ci(tok_red)
    rw_mean, rw_lo, rw_hi = bootstrap_ci(rework_rates)
    pdr_mean, pdr_lo, pdr_hi = bootstrap_ci(prio_dir_rates)
    adr_mean, adr_lo, adr_hi = bootstrap_ci(all_dir_rates)

    prio_sat_tot = sum(r.priority_directives_satisfied for r in runs)
    prio_tot = sum(r.priority_directives_total for r in runs)
    all_sat_tot = sum(r.directives_satisfied for r in runs)
    all_tot = sum(r.directives_total for r in runs)

    return {
        "n_trials": n,
        "mean_coupling_density": round(float(np.mean(densities)), 4) if densities else 0.0,
        "wall_clock_ms": {"mean": w_mean, "ci95_low": w_lo, "ci95_high": w_hi},
        "occt_rebuild_ms": {"mean": o_mean, "ci95_low": o_lo, "ci95_high": o_hi},
        "validation_ms": {"mean": v_mean, "ci95_low": v_lo, "ci95_high": v_hi},
        "repair_ms": {"mean": rp_mean, "ci95_low": rp_lo, "ci95_high": rp_hi},
        "coordination_overhead_ms": {"mean": c_mean, "ci95_low": c_lo, "ci95_high": c_hi},
        "speedup_vs_seq": {"mean": s_mean, "ci95_low": s_lo, "ci95_high": s_hi},
        "success_rate": {
            "rate": succ_rate,
            "ci95_low": succ_lo,
            "ci95_high": succ_hi,
            "delta_vs_seq": round(succ_rate - seq_succ_rate, 4),
        },
        "priority_directive_satisfaction_rate": {
            "mean": pdr_mean,
            "ci95_low": pdr_lo,
            "ci95_high": pdr_hi,
            "satisfied_total": prio_sat_tot,
            "total": prio_tot,
        },
        "all_directive_satisfaction_rate": {
            "mean": adr_mean,
            "ci95_low": adr_lo,
            "ci95_high": adr_hi,
            "satisfied_total": all_sat_tot,
            "total": all_tot,
        },
        "committed_constraint_violations_total": sum(r.committed_constraint_violations for r in runs),
        "committed_interferences_total": sum(r.committed_interferences for r in runs),
        "unauthorized_committed_mods_total": sum(r.unauthorized_committed_mods for r in runs),
        "unauthorized_blocked_attempts_total": sum(r.unauthorized_blocked_attempts for r in runs),
        "lost_updates_total": sum(r.lost_updates for r in runs),
        "stale_commits_rejected_total": sum(r.stale_commits_rejected for r in runs),
        "conflicts_detected_total": total_conflicts_det,
        "conflicts_repaired_total": total_conflicts_rep,
        "selective_repair_rate": {"rate": repair_rate, "ci95_low": rep_lo, "ci95_high": rep_hi},
        "rework_rate": {"mean": rw_mean, "ci95_low": rw_lo, "ci95_high": rw_hi},
        "validation_ms_mean": round(float(np.mean(val_ms)), 3) if val_ms else 0.0,
        "repair_ms_mean": round(float(np.mean(repair_ms)), 3) if repair_ms else 0.0,
        "routed_tokens": {"mean": t_mean, "ci95_low": t_lo, "ci95_high": t_hi},
        "token_reduction_ratio": {"mean": tr_mean, "ci95_low": tr_lo, "ci95_high": tr_hi},
        "estimated_context_reduction_vs_broadcast": {"mean": tr_mean, "ci95_low": tr_lo, "ci95_high": tr_hi},
        "crashes_recovered_total": sum(r.worker_crashes_recovered for r in runs),
        "timeouts_recovered_total": sum(r.timeouts_recovered for r in runs),
        "duplicates_deduplicated_total": sum(r.duplicates_deduplicated for r in runs),
        "duplicate_idempotency_failures_total": sum(r.duplicate_idempotency_failures for r in runs),
        "all_audit_chains_valid": all(r.audit_chain_valid for r in runs),
    }


def _fmt_ci(stat: dict[str, Any], *, fmt: str = ".2f", suffix: str = "") -> str:
    if "mean" in stat:
        return f"{stat['mean']:{fmt}}{suffix} [{stat['ci95_low']:{fmt}}, {stat['ci95_high']:{fmt}}]"
    return f"{stat['rate'] * 100:.1f}% [{stat['ci95_low'] * 100:.1f}%, {stat['ci95_high'] * 100:.1f}%]"


def _fmt_pct(val: float) -> str:
    return f"{val * 100.0:.1f}%"


def render_markdown_report(
    summary: dict[str, Any],
    metadata: dict[str, Any],
) -> str:
    """Render a publication-grade, strictly data-bound Markdown scaling & governance report."""
    lines: list[str] = []
    lines.append("# Build 3 — CAD Agent Swarm Scaling, Coupling & Governance Benchmark Report")
    lines.append("")
    lines.append(f"- **Timestamp (UTC)**: `{metadata['timestamp_utc']}`")
    lines.append(f"- **Hardware**: `{metadata['platform']}` (`{metadata['cpu_count']}` logical CPUs)")
    lines.append("- **CAD Kernel**: Real OpenCASCADE (`build123d`), multi-process `ProcessPoolExecutor`, zero artificial delays")
    lines.append("- **Assemblies**: `ev_battery_pack` (16 parts), `robotic_gantry` (12 parts), `avionics_rack` (10 parts)")
    lines.append("- **Workload Scope**: Full-assembly parametric refresh (every component receives a geometry-modifying directive and undergoes real OCCT B-Rep rebuild)")
    lines.append(
        f"- **Workload Suite**: `{metadata['num_tasks']}` tasks "
        f"(`{metadata['variants_per_cell']}` variants × 3 families × 6 regimes) × `{metadata.get('repeats', 1)}` timed repeat(s) "
        f"— `{metadata['total_runs']}` total executions in `{metadata['total_benchmark_seconds']:.1f}s`"
    )
    lines.append("- **Confidence Intervals**: 95% percentile bootstrap (2,000 resamples) for continuous metrics; 95% Wilson score for rates")
    lines.append("")

    # Section 1: 8-Worker Head-to-Head Across All 6 Baselines & All 6 Regimes
    lines.append("## 1. All 6 Baselines at 8 Workers Across All 6 Regimes")
    lines.append("")
    for regime in CouplingRegime:
        rkey = regime.value
        seq_stat = summary["by_cell"].get(f"{BaselineKind.SEQUENTIAL_SINGLE_AGENT.value}|{rkey}|1")
        if not seq_stat:
            continue
        lines.append(
            f"### Regime: `{rkey}` (mean coupling density = `{seq_stat['mean_coupling_density']:.3f}`, n = `{seq_stat['n_trials']}`)"
        )
        lines.append("")
        lines.append(
            "| Baseline | Workers | Wall-Clock ms (95% CI) | Speedup vs Seq (95% CI) | Success Rate (95% CI) | "
            "Δ vs Seq | Prio-1 Dir Sat | All Dir Sat | Viol / Interf | Unauth / Lost | Rework | Est. Context Reduction vs. Full-Broadcast |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")

        lines.append(
            f"| `{BaselineKind.SEQUENTIAL_SINGLE_AGENT.value}` | 1 | "
            f"{_fmt_ci(seq_stat['wall_clock_ms'], fmt='.1f')} | "
            f"1.00x [1.00, 1.00] | "
            f"{_fmt_ci(seq_stat['success_rate'])} | "
            f"+0.0% | "
            f"{_fmt_pct(seq_stat['priority_directive_satisfaction_rate']['mean'])} | "
            f"{_fmt_pct(seq_stat['all_directive_satisfaction_rate']['mean'])} | "
            f"{seq_stat['committed_constraint_violations_total']} / {seq_stat['committed_interferences_total']} | "
            f"{seq_stat['unauthorized_committed_mods_total']} / {seq_stat['lost_updates_total']} | "
            f"{_fmt_pct(seq_stat['rework_rate']['mean'])} | "
            f"{_fmt_pct(seq_stat['token_reduction_ratio']['mean'])} |"
        )
        for b in PARALLEL_BASELINES:
            st = summary["by_cell"].get(f"{b.value}|{rkey}|8")
            if not st:
                continue
            delta_pct = st["success_rate"]["delta_vs_seq"] * 100.0
            sign = "+" if delta_pct >= 0 else ""
            lines.append(
                f"| `{b.value}` | 8 | "
                f"{_fmt_ci(st['wall_clock_ms'], fmt='.1f')} | "
                f"{_fmt_ci(st['speedup_vs_seq'], fmt='.2f', suffix='x')} | "
                f"{_fmt_ci(st['success_rate'])} | "
                f"{sign}{delta_pct:.1f}% | "
                f"{_fmt_pct(st['priority_directive_satisfaction_rate']['mean'])} | "
                f"{_fmt_pct(st['all_directive_satisfaction_rate']['mean'])} | "
                f"{st['committed_constraint_violations_total']} / {st['committed_interferences_total']} | "
                f"{st['unauthorized_committed_mods_total']} / {st['lost_updates_total']} | "
                f"{_fmt_pct(st['rework_rate']['mean'])} | "
                f"{_fmt_pct(st['token_reduction_ratio']['mean'])} |"
            )
        lines.append("")

    # Section 2: Scaling Sweep (1, 2, 4, 8, 16 workers) for Complete Governed Swarm
    lines.append("## 2. Scaling Sweep: `complete_governed_swarm` Across 1, 2, 4, 8, 16 Workers")
    lines.append("")
    lines.append(
        "| Regime | Density | Prio-1 Dir Sat (8w) | All Dir Sat (8w) | 1 Worker | 2 Workers | 4 Workers | 8 Workers | 16 Workers |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for regime in CouplingRegime:
        rkey = regime.value
        seq_st = summary["by_cell"].get(f"{BaselineKind.SEQUENTIAL_SINGLE_AGENT.value}|{rkey}|1")
        if not seq_st:
            continue
        st8 = summary["by_cell"].get(f"{BaselineKind.COMPLETE_GOVERNED_SWARM.value}|{rkey}|8")
        p_sat_8 = _fmt_pct(st8["priority_directive_satisfaction_rate"]["mean"]) if st8 else "—"
        a_sat_8 = _fmt_pct(st8["all_directive_satisfaction_rate"]["mean"]) if st8 else "—"
        cells = []
        for w in WORKER_COUNTS:
            st = summary["by_cell"].get(f"{BaselineKind.COMPLETE_GOVERNED_SWARM.value}|{rkey}|{w}")
            if st:
                cells.append(f"{st['speedup_vs_seq']['mean']:.2f}x ({st['wall_clock_ms']['mean']:.0f}ms)")
            else:
                cells.append("—")
        lines.append(
            f"| `{rkey}` | {seq_st['mean_coupling_density']:.3f} | {p_sat_8} | {a_sat_8} | "
            + " | ".join(cells)
            + " |"
        )
    lines.append("")

    # Section 3: Aggregate Safety, Governance, Concurrency & Context-Routing Invariants
    lines.append(
        "## 3. Aggregate Safety, Governance, Concurrency & Information-Routing Invariants (All Regimes × All Worker Counts)"
    )
    lines.append("")
    lines.append(
        "| Baseline | Trials | Success Rate (95% CI) | Prio-1 Dir Sat | All Dir Sat | Viol | Interf | "
        "Unauth Comm | Unauth Blk | Lost | Stale Rej | Dup Dedup / Fail | Est. Context Reduction vs. Full-Broadcast |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for b in [BaselineKind.SEQUENTIAL_SINGLE_AGENT, *PARALLEL_BASELINES]:
        st = summary["by_baseline"].get(b.value)
        if not st:
            continue
        lines.append(
            f"| `{b.value}` | {st['n_trials']} | "
            f"{_fmt_ci(st['success_rate'])} | "
            f"{_fmt_pct(st['priority_directive_satisfaction_rate']['mean'])} | "
            f"{_fmt_pct(st['all_directive_satisfaction_rate']['mean'])} | "
            f"{st['committed_constraint_violations_total']} | "
            f"{st['committed_interferences_total']} | "
            f"{st['unauthorized_committed_mods_total']} | "
            f"{st['unauthorized_blocked_attempts_total']} | "
            f"{st['lost_updates_total']} | "
            f"{st['stale_commits_rejected_total']} | "
            f"{st['duplicates_deduplicated_total']} / {st['duplicate_idempotency_failures_total']} | "
            f"{_fmt_pct(st['token_reduction_ratio']['mean'])} |"
        )
    lines.append("")

    # Section 4: Amdahl Serial Commit-Barrier Decomposition (8 Workers vs Sequential)
    lines.append("## 4. Amdahl Serial Commit-Barrier Decomposition (Sequential vs. 8-Worker Swarm)")
    lines.append("")
    lines.append(
        "| Regime | Baseline | Wall-Clock ms | Worker OCCT ms | Serial Validation ms | Repair ms | "
        "Coord / Residual ms | Prio-1 Dir Sat | All Dir Sat |"
    )
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for regime in CouplingRegime:
        rkey = regime.value
        for b, w in (
            (BaselineKind.SEQUENTIAL_SINGLE_AGENT, 1),
            (BaselineKind.INFO_ROUTED_OCC_SWARM, 8),
            (BaselineKind.COMPLETE_GOVERNED_SWARM, 8),
        ):
            st = summary["by_cell"].get(f"{b.value}|{rkey}|{w}")
            if not st:
                continue
            lines.append(
                f"| `{rkey}` | `{b.value}` ({w}w) | "
                f"{st['wall_clock_ms']['mean']:.1f} | "
                f"{st['occt_rebuild_ms']['mean']:.1f} | "
                f"{st['validation_ms']['mean']:.1f} | "
                f"{st['repair_ms']['mean']:.1f} | "
                f"{st['coordination_overhead_ms']['mean']:.1f} | "
                f"{_fmt_pct(st['priority_directive_satisfaction_rate']['mean'])} | "
                f"{_fmt_pct(st['all_directive_satisfaction_rate']['mean'])} |"
            )
    lines.append("")

    # Section 5: Curated vs. Uncurated Conflict-Cluster Sizing Diagnostic
    uncurated_diag = summary.get("uncurated_conflicting_diagnostic", [])
    if uncurated_diag:
        lines.append("## 5. Conflict-Cluster Sizing Diagnostic: Curated Localized vs. Uncurated Graph (8 Workers)")
        lines.append("")
        lines.append(
            "| Family | Graph Mode | Density | Mean Cluster `|S|/|V|` | Rework % | Speedup vs Seq | "
            "Success Rate | Prio-1 Dir Sat | All Dir Sat | Viol / Interf |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
        for row in uncurated_diag:
            lines.append(
                f"| `{row['assembly_family']}` | `{row['graph_mode']}` | "
                f"{row['coupling_density']:.3f} | "
                f"{row['mean_cluster_components']:.1f}/{row['num_components']} ({row['mean_cluster_fraction'] * 100:.1f}%) | "
                f"{row['rework_rate_mean'] * 100:.1f}% | "
                f"{row['speedup_vs_seq_mean']:.2f}x | "
                f"{row['success_rate'] * 100:.1f}% | "
                f"{row['priority_directive_satisfaction_rate'] * 100:.1f}% | "
                f"{row['all_directive_satisfaction_rate'] * 100:.1f}% | "
                f"{row['violations_total']} / {row['interferences_total']} |"
            )
        lines.append("")

    # Section 6: Strictly Data-Bound Empirical Analysis & Methodology Disclosures
    lines.append("## 6. Data-Bound Findings & Methodology Disclosures")
    lines.append("")

    gov_agg = summary["by_baseline"].get(BaselineKind.COMPLETE_GOVERNED_SWARM.value)
    info_agg = summary["by_baseline"].get(BaselineKind.INFO_ROUTED_OCC_SWARM.value)
    seq_agg = summary["by_baseline"].get(BaselineKind.SEQUENTIAL_SINGLE_AGENT.value)
    naive_agg = summary["by_baseline"].get(BaselineKind.NAIVE_PARALLEL.value)

    gov_ind_8 = summary["by_cell"].get(f"{BaselineKind.COMPLETE_GOVERNED_SWARM.value}|{CouplingRegime.INDEPENDENT.value}|8")
    gov_sp_8 = summary["by_cell"].get(f"{BaselineKind.COMPLETE_GOVERNED_SWARM.value}|{CouplingRegime.SPARSE_COUPLING.value}|8")
    gov_mod_8 = summary["by_cell"].get(f"{BaselineKind.COMPLETE_GOVERNED_SWARM.value}|{CouplingRegime.MODERATE_COUPLING.value}|8")
    gov_den_8 = summary["by_cell"].get(f"{BaselineKind.COMPLETE_GOVERNED_SWARM.value}|{CouplingRegime.DENSE_COUPLING.value}|8")
    gov_con_8 = summary["by_cell"].get(f"{BaselineKind.COMPLETE_GOVERNED_SWARM.value}|{CouplingRegime.CONFLICTING_REQUESTS.value}|8")
    gov_flt_8 = summary["by_cell"].get(f"{BaselineKind.COMPLETE_GOVERNED_SWARM.value}|{CouplingRegime.FAULT_AND_STALE.value}|8")
    gov_ind_16 = summary["by_cell"].get(f"{BaselineKind.COMPLETE_GOVERNED_SWARM.value}|{CouplingRegime.INDEPENDENT.value}|16")

    if gov_agg and gov_ind_8 and gov_sp_8 and gov_mod_8 and gov_con_8 and gov_flt_8:
        g_viol = gov_agg["committed_constraint_violations_total"]
        g_interf = gov_agg["committed_interferences_total"]
        g_unauth = gov_agg["unauthorized_committed_mods_total"]
        g_lost = gov_agg["lost_updates_total"]
        g_dup_fail = gov_agg["duplicate_idempotency_failures_total"]
        g_audit = gov_agg["all_audit_chains_valid"]
        g_pdir = gov_agg["priority_directive_satisfaction_rate"]["mean"]
        g_adir = gov_agg["all_directive_satisfaction_rate"]["mean"]

        if (
            g_viol == 0
            and g_interf == 0
            and g_unauth == 0
            and g_lost == 0
            and g_dup_fail == 0
            and g_audit
        ):
            invariant_clause = (
                f"across all `{gov_agg['n_trials']}` governed runs, measured safety totals were "
                f"`{g_viol}` constraint violations, `{g_interf}` B-Rep interferences, `{g_unauth}` unauthorized commits, "
                f"`{g_lost}` lost updates, `{g_dup_fail}` idempotency failures, and `all_audit_chains_valid=True`"
            )
        else:
            invariant_clause = (
                f"WARNING — invariant regression detected across `{gov_agg['n_trials']}` governed runs: "
                f"`{g_viol}` constraint violations, `{g_interf}` B-Rep interferences, `{g_unauth}` unauthorized commits, "
                f"`{g_lost}` lost updates, `{g_dup_fail}` idempotency failures, `all_audit_chains_valid={g_audit}`"
            )

        ctx_lo = min(
            gov_ind_8["token_reduction_ratio"]["mean"],
            gov_sp_8["token_reduction_ratio"]["mean"],
            gov_mod_8["token_reduction_ratio"]["mean"],
        )
        ctx_hi = max(
            gov_ind_8["token_reduction_ratio"]["mean"],
            gov_sp_8["token_reduction_ratio"]["mean"],
            gov_mod_8["token_reduction_ratio"]["mean"],
        )
        lines.append(
            f"1. **Measured Parallel Scaling & Directive Satisfaction (`complete_governed_swarm` at 8 workers)**: "
            f"Mean paired speedups vs. `sequential_single_agent` are "
            f"**{gov_ind_8['speedup_vs_seq']['mean']:.2f}x** (`independent`), "
            f"**{gov_sp_8['speedup_vs_seq']['mean']:.2f}x** (`sparse_coupling`, density `{gov_sp_8['mean_coupling_density']:.3f}`), "
            f"**{gov_mod_8['speedup_vs_seq']['mean']:.2f}x** (`moderate_coupling`, density `{gov_mod_8['mean_coupling_density']:.3f}`), "
            f"**{gov_con_8['speedup_vs_seq']['mean']:.2f}x** (`conflicting_requests`), and "
            f"**{gov_flt_8['speedup_vs_seq']['mean']:.2f}x** (`fault_and_stale`, where symmetric crash+timeout retries penalize the serial baseline). "
            f"Aggregate directive satisfaction is **{_fmt_pct(g_pdir)}** on priority-1 requirements and **{_fmt_pct(g_adir)}** across all directives; "
            f"{invariant_clause}, with estimated context reduction vs. simulated full-broadcast of **{_fmt_pct(ctx_lo)}–{_fmt_pct(ctx_hi)}**."
        )

    if gov_den_8 and gov_ind_8:
        den_s = gov_den_8["speedup_vs_seq"]["mean"]
        ind_s = gov_ind_8["speedup_vs_seq"]["mean"]
        den_rw = gov_den_8["rework_rate"]["mean"]
        if den_s < ind_s:
            trend_msg = (
                f"compressing 8-worker speedup to **{den_s:.2f}x** (down from **{ind_s:.2f}x** on `independent`)"
            )
        else:
            trend_msg = (
                f"yielding **{den_s:.2f}x** at 8 workers (vs. **{ind_s:.2f}x** on `independent`)"
            )
        lines.append(
            f"2. **Dense-Coupling Crossover (`dense_coupling`, density `{gov_den_8['mean_coupling_density']:.3f}`)**: "
            f"With competing fastener-bus directives across a >70% density graph, measured rework rate reaches **{_fmt_pct(den_rw)}**, "
            f"{trend_msg}, with **{_fmt_pct(gov_den_8['priority_directive_satisfaction_rate']['mean'])}** priority-1 satisfaction "
            f"and **{_fmt_pct(gov_den_8['all_directive_satisfaction_rate']['mean'])}** overall directive satisfaction."
        )

    if gov_ind_8 and gov_ind_16:
        s8 = gov_ind_8["speedup_vs_seq"]["mean"]
        s16 = gov_ind_16["speedup_vs_seq"]["mean"]
        if s16 > s8 * 1.03:
            scaling_16_msg = (
                f"increased further from **{s8:.2f}x** (8 workers) to **{s16:.2f}x** (16 workers, wall `{gov_ind_16['wall_clock_ms']['mean']:.1f}ms` vs `{gov_ind_8['wall_clock_ms']['mean']:.1f}ms`), "
                f"reflecting finer part-level load balance across 10–16 components despite oversubscribing `{metadata['cpu_count']}` logical CPUs"
            )
        elif s16 >= s8 * 0.97:
            scaling_16_msg = (
                f"remained approximately flat from **{s8:.2f}x** (8 workers) to **{s16:.2f}x** (16 workers) on `{metadata['cpu_count']}` logical CPUs "
                f"as the serial commit-validation barrier and IPC overhead bound further gains"
            )
        else:
            scaling_16_msg = (
                f"decreased from **{s8:.2f}x** (8 workers) to **{s16:.2f}x** (16 workers) on `{metadata['cpu_count']}` logical CPUs "
                f"due to oversubscription, context switching, and commit-barrier overhead"
            )
        lines.append(f"3. **16-Worker Oversubscription Behavior (`independent`)**: Measured speedup {scaling_16_msg}.")

    if info_agg and gov_agg and seq_agg and naive_agg:
        info_unauth = info_agg["unauthorized_committed_mods_total"]
        gov_unauth = gov_agg["unauthorized_committed_mods_total"]
        gov_blk = gov_agg["unauthorized_blocked_attempts_total"]
        seq_unauth = seq_agg["unauthorized_committed_mods_total"]
        naive_lost = naive_agg["lost_updates_total"]
        lines.append(
            f"4. **Apples-to-Apples AgentGate Governance Ablation (`info_routed_occ_swarm` vs. `complete_governed_swarm`)**: "
            f"Both ablations execute through the identical `SwarmCoordinator` runtime with `independent_geom_validation=True`. "
            f"Ablating AgentGate (`info_routed_occ_swarm`) allowed `{info_unauth}` unauthorized modification(s) to commit "
            f"(similarly, ungoverned `sequential_single_agent` committed `{seq_unauth}` unauthorized modification(s)), "
            f"whereas `complete_governed_swarm` blocked `{gov_blk}` unauthorized attempt(s) fail-closed with `{gov_unauth}` unauthorized commits "
            f"(and `all_audit_chains_valid={gov_agg['all_audit_chains_valid']}`). Under merge-order replay without OCC, "
            f"`naive_parallel` suffered `{naive_lost}` measured lost update(s) vs. `{gov_agg['lost_updates_total']}` for governed OCC."
        )

    lines.append("")
    lines.append("### Methodology Footnotes & Disclosures")
    lines.append("")
    lines.append(
        "- **(a) Full-Assembly Parametric Refresh Scope**: Every task assigns a geometry-modifying directive to all 10–16 components "
        "so every part undergoes a real OpenCASCADE B-Rep rebuild. Speedup numbers apply to full-assembly parametric refreshes; "
        "narrow engineering change orders touching only 1–2 parts have less parallelizable compute relative to the serial commit barrier."
    )
    lines.append(
        "- **(b) Amdahl Serial Commit-Barrier & Coordination Residual**: At the commit barrier, the parent process deserializes and "
        "independently validates every modified B-Rep solid plus pairwise OCCT interference serially (`Serial Validation ms`), which "
        "bounds maximum achievable multi-worker speedup (Amdahl's Law). `Coord / Residual ms` is computed as "
        "`max(0, wall_clock_ms - occt_rebuild_ms - validation_ms - repair_ms)`, which attributes IPC serialization, ProcessPool "
        "dispatch, synchronization, AND any non-overlapped straggler worker compute (load imbalance) to coordination overhead."
    )
    lines.append(
        "- **(c) Est. Context Reduction vs. Full-Broadcast**: Computed by comparing the deterministic BPE-calibrated token count of "
        "each worker's MICoSys routed JSON slice against the counterfactual full-assembly JSON broadcast computed by the same router "
        "(an analytical context-budget metric, not measured LLM provider billing tokens)."
    )
    lines.append(
        "- **(d) Conflict-Cluster Sizing Disclosure**: In the primary `conflicting_requests` regime, equality edges touching the "
        "competing cluster are localized to 4–5 components (~25–40% of assembly) to evaluate localized selective repair. Section 5 "
        "explicitly reports the uncurated moderate-graph variant (`conflicting_uncurated`) where competing bolt-pitch directives "
        "cascade across the full untrimmed fastener graph."
    )
    lines.append(
        "- **(e) Symmetric Adversity & Replay Accounting**: In `fault_and_stale`, `sequential_single_agent` and all parallel baselines "
        "receive identical crash, timeout, and unauthorized-edit injections paid in real wall-clock retries. `naive_parallel` lost "
        "updates are counted strictly by replaying concurrent writes in merge order against per-parameter committed versions. "
        "Every fencing-token and stale-revision rejection submits the worker's real computed non-empty `proposed_edits`."
    )
    lines.append("")
    return "\n".join(lines)


def _run_uncurated_conflicting_diagnostic(
    *,
    repeats: int,
    pool: WorkerPoolManager,
    verbose: bool = True,
) -> list[dict[str, Any]]:
    """Compare curated localized vs. uncurated moderate-graph conflicting requests at 8 workers."""
    families = ["ev_battery_pack", "robotic_gantry", "avionics_rack"]
    rows: list[dict[str, Any]] = []

    for fam in families:
        for mode_name, task_fn in (
            ("curated_localized", lambda f=fam: create_swarm_task(f, CouplingRegime.CONFLICTING_REQUESTS, variant=0)),
            ("uncurated_moderate_graph", lambda f=fam: create_uncurated_conflicting_task(f, variant=0)),
        ):
            task = task_fn()
            seq_runs: list[SwarmRunResult] = []
            gov_runs: list[SwarmRunResult] = []
            for rep in range(repeats):
                s_res = run_baseline(BaselineKind.SEQUENTIAL_SINGLE_AGENT, task, 1, pool=None)
                s_res.repeat_index = rep
                seq_runs.append(s_res)
                g_res = run_baseline(BaselineKind.COMPLETE_GOVERNED_SWARM, task, 8, pool=pool)
                g_res.repeat_index = rep
                gov_runs.append(g_res)

            speedups = [
                s.wall_clock_ms / max(0.01, g.wall_clock_ms)
                for s, g in zip(seq_runs, gov_runs)
            ]
            n_comps = len(task.base_snapshot.components)
            mean_cluster = float(np.mean([g.rework_components for g in gov_runs]))
            rows.append(
                {
                    "assembly_family": fam,
                    "graph_mode": mode_name,
                    "coupling_density": task.coupling_density,
                    "num_components": n_comps,
                    "n_repeats": repeats,
                    "mean_cluster_components": round(mean_cluster, 2),
                    "mean_cluster_fraction": round(mean_cluster / max(1, n_comps), 4),
                    "rework_rate_mean": round(float(np.mean([g.rework_rate for g in gov_runs])), 4),
                    "wall_clock_ms_mean": round(float(np.mean([g.wall_clock_ms for g in gov_runs])), 2),
                    "seq_wall_clock_ms_mean": round(float(np.mean([s.wall_clock_ms for s in seq_runs])), 2),
                    "speedup_vs_seq_mean": round(float(np.mean(speedups)), 4),
                    "success_rate": round(sum(1 for g in gov_runs if g.success) / max(1, len(gov_runs)), 4),
                    "priority_directive_satisfaction_rate": round(
                        float(np.mean([g.priority_directive_satisfaction_rate for g in gov_runs])), 4
                    ),
                    "all_directive_satisfaction_rate": round(
                        float(np.mean([g.directive_satisfaction_rate for g in gov_runs])), 4
                    ),
                    "violations_total": sum(g.committed_constraint_violations for g in gov_runs),
                    "interferences_total": sum(g.committed_interferences for g in gov_runs),
                }
            )
    if verbose:
        print(f"  [diagnostic] curated vs uncurated conflicting_requests finished ({len(rows) * repeats * 2} runs)")
    return rows


def run_benchmark_sweep(
    *,
    variants_per_cell: int = 2,
    repeats: int = 3,
    worker_counts: list[int] | None = None,
    output_dir: str | Path = "runs/build3_swarm",
    include_uncurated_diagnostic: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    """Run the complete reproducible scaling & coupling sweep and write receipts + report."""
    t_start = time.perf_counter()
    workers_list = worker_counts or WORKER_COUNTS
    tasks = build_benchmark_task_suite(variants_per_cell=variants_per_cell)

    all_results: list[SwarmRunResult] = []
    seq_time_by_task_rep: dict[tuple[str, int], float] = {}
    seq_times_by_task: dict[str, list[float]] = defaultdict(list)
    seq_success_by_task_rep: dict[tuple[str, int], bool] = {}

    if verbose:
        print(
            f"[Build 3 Benchmark] {len(tasks)} tasks × {repeats} repeats × worker counts {workers_list} across 6 baselines"
        )

    # 1) Run strong sequential baseline (1 worker, in-process, zero IPC) across all tasks × repeats
    for rep in range(repeats):
        for task in tasks:
            res = run_baseline(BaselineKind.SEQUENTIAL_SINGLE_AGENT, task, 1, pool=None)
            res.repeat_index = rep
            all_results.append(res)
            seq_time_by_task_rep[(task.task_id, rep)] = res.wall_clock_ms
            seq_times_by_task[task.task_id].append(res.wall_clock_ms)
            seq_success_by_task_rep[(task.task_id, rep)] = res.success
    seq_mean_time_by_task = {tid: float(np.mean(vals)) for tid, vals in seq_times_by_task.items()}
    if verbose:
        print(f"  [1/6] sequential_single_agent finished ({len(tasks) * repeats} runs)")

    uncurated_diag: list[dict[str, Any]] = []

    # 2) Run each worker count with its own dedicated warm pool across all repeats
    for w in workers_list:
        t_w = time.perf_counter()
        with WorkerPoolManager() as pool:
            if w > 1:
                pool.get_pool(w)  # warm up exact w OS worker processes once before timing
            for rep in range(repeats):
                for task in tasks:
                    for b in PARALLEL_BASELINES:
                        res = run_baseline(b, task, w, pool=pool)
                        res.repeat_index = rep
                        all_results.append(res)
            if include_uncurated_diagnostic and w == 8:
                uncurated_diag = _run_uncurated_conflicting_diagnostic(
                    repeats=repeats, pool=pool, verbose=verbose
                )
        if verbose:
            print(
                f"  [workers={w:2d}] finished {len(tasks) * repeats * len(PARALLEL_BASELINES)} runs "
                f"in {time.perf_counter() - t_w:.1f}s"
            )

    # If 8 wasn't in workers_list but diagnostic was requested, run with a dedicated 8-worker pool
    if include_uncurated_diagnostic and not uncurated_diag:
        with WorkerPoolManager() as pool:
            pool.get_pool(8)
            uncurated_diag = _run_uncurated_conflicting_diagnostic(
                repeats=repeats, pool=pool, verbose=verbose
            )

    total_sec = time.perf_counter() - t_start

    # Aggregate statistics by (baseline, regime, num_workers) and by baseline overall
    by_cell_raw: dict[str, list[SwarmRunResult]] = defaultdict(list)
    by_baseline_raw: dict[str, list[SwarmRunResult]] = defaultdict(list)
    for r in all_results:
        by_cell_raw[f"{r.baseline.value}|{r.regime.value}|{r.num_workers}"].append(r)
        by_baseline_raw[r.baseline.value].append(r)

    summary = {
        "by_cell": {
            k: _summarize_group(v, seq_time_by_task_rep, seq_mean_time_by_task, seq_success_by_task_rep)
            for k, v in sorted(by_cell_raw.items())
        },
        "by_baseline": {
            k: _summarize_group(v, seq_time_by_task_rep, seq_mean_time_by_task, seq_success_by_task_rep)
            for k, v in sorted(by_baseline_raw.items())
        },
        "uncurated_conflicting_diagnostic": uncurated_diag,
    }

    metadata = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "platform": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "cpu_count": os.cpu_count() or 1,
        "variants_per_cell": variants_per_cell,
        "repeats": repeats,
        "worker_counts": workers_list,
        "num_tasks": len(tasks),
        "total_runs": len(all_results),
        "total_benchmark_seconds": round(total_sec, 2),
    }

    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    raw_payload = {
        "metadata": metadata,
        "receipts": [r.model_dump(mode="json") for r in all_results],
    }
    (out_path / "raw_receipts.json").write_text(json.dumps(raw_payload, indent=2), encoding="utf-8")
    (out_path / "summary_stats.json").write_text(
        json.dumps({"metadata": metadata, "summary": summary}, indent=2), encoding="utf-8"
    )
    report_md = render_markdown_report(summary, metadata)
    (out_path / "benchmark_report.md").write_text(report_md, encoding="utf-8")

    if verbose:
        print(f"[Build 3 Benchmark] Saved receipts & report to {out_path} ({total_sec:.1f}s total)")

    return {"metadata": metadata, "summary": summary, "output_dir": str(out_path)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Build 3 CAD Swarm scaling & coupling benchmark.")
    parser.add_argument("--variants", type=int, default=2, help="Variants per (family, regime) cell (default: 2 => 36 tasks)")
    parser.add_argument("--repeats", type=int, default=3, help="Timed repeats per task (default: 3 => n=18 per cell)")
    parser.add_argument("--workers", type=int, nargs="+", default=WORKER_COUNTS, help="Worker counts to sweep")
    parser.add_argument("--output-dir", type=str, default="runs/build3_swarm", help="Output directory for receipts and report")
    args = parser.parse_args()
    run_benchmark_sweep(
        variants_per_cell=args.variants,
        repeats=args.repeats,
        worker_counts=args.workers,
        output_dir=args.output_dir,
        verbose=True,
    )


if __name__ == "__main__":
    main()
