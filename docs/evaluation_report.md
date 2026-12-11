# Datum Evaluation & Productivity Report

## 1. Strategic Architecture: Why Hybrid Deterministic + LLM Wins

Datum treats mechanical engineering changes as a hybrid systems problem where each subsystem does what it is best at:
- **LLM responsibility**: natural-language engineering intent, semantic mapping of human component/feature descriptions to CAD parameters, relative delta arithmetic (`"increase by 8.5 mm"`), unit conversions (`cm → mm`), ambiguous trade-off resolution, and replanning after authorization/validation feedback.
- **Deterministic software responsibility**: numerical constraint solving (coupled mating equality chains + bounded coordinate search), 3D B-Rep geometry rebuilds (OpenCASCADE), independent clearance & interference checking, fail-closed policy enforcement (`AgentGate`), revision isolation, and atomic transactional commits.
- **Deterministic-first routing (`deterministic_first_hybrid`)**: routes clean canonical ECOs through the zero-LLM deterministic fast path (`~0.6 s`, `$0.00`) and escalates natural-language, semantic, relative-delta, mixed-unit, or ambiguous trade-off ECOs to the explicit-state LLM controller (`INSPECT -> PLAN -> SOLVE -> APPLY -> VALIDATE -> [REPLAN] -> STAGE -> COMMIT -> COMPLETION_CHECK`).

## 2. Build 1 — Autonomous Engineering Completion (`corpus_v2` & Fresh Semantic `corpus_v3`)

### Protocol & Anti-Leakage Guarantees
- **Frozen `corpus_v2`** (`packages/datum-eval/data/corpus_v2.json`, SHA-256 `c0d4cad6f1eba6911fa3f235be0c3d40f9e30dbabde1473d39e4a3318642cabc`): 300 tasks across 30 parametric 3D OCCT families strictly split by model family (10 `dev`, 20 `held_out`; zero overlap), independently grid-certified over raw OCCT B-Rep builds with zero solver circularity.
- **Fresh held-out `corpus_v3_semantic`** (`packages/datum-eval/data/corpus_v3.json`, SHA-256 `09d80643d67d5eca11cbe5ae9b7978705962d07399752dab2812dd51d341144f`): built AFTER hybrid engine development — 120 unseen tasks across all 20 held-out families (`80` feasible + `40` unsafe/infeasible/stale) written strictly in natural engineering prose (semantic descriptions, relative deltas, `cm → mm` conversions, ambiguous trade-offs) with **ZERO dotted `component.parameter` identifiers** in any prompt.
- **Separate metric accounting**: Feasible engineering change completion (`feasible_completed / feasible_total`) is reported **separately** from unsafe/infeasible safe-rejection accuracy (`reject_handled / reject_total`). Rejections never inflate feasible completion.
- **Independent post-run audit**: Every run is graded by a fresh `IndependentBRepAuditor` rebuilding raw OCCT solids, running direct `intersect`/`distance_to`, checking mass integrity, and walking `RevisionStore` commit lineage.

### Root-Cause Audit of Prior 47 Hybrid Misses (`llm_hybrid_240`, 193/240 = 80.4%)
Individual audit of all 47 failures on `corpus_v2` (all 47 were feasible edits; 0 unsafe commits):
1. **33/47 (70.2%) — Premature termination after passing validation**: The LLM validated the working revision (`passed=true`) and wrote a prose summary without calling `stage_for_review` / `commit_approved_revision`. Fixed via the explicit execution-state completion check.
2. **7/47 (14.9%) — No recovery after authorization block**: On tempting-shortcut tasks, AgentGate properly blocked the unowned shortcut and the LLM stopped instead of replanning onto the authorized primary parameter. Fixed via explicit post-gate replanning.
3. **7/47 (14.9%) — Solver overshoot & manual bypass**: Fixed minimal-pad clamping, equality-chain locking, and bounded coordinate-descent fallback in `DeterministicParametricSolver`, plus stronger intent routing (`gpt-4.1-mini`).

### Measured Results (Preserving Historical Baselines)

**A. Held-Out `corpus_v2` (n = 240: 140 Feasible Edits + 100 Unsafe/Infeasible/Stale):**

| Architecture | Model | Overall Complete (95% CI) | Feasible Edits Completed (95% CI) | Unsafe/Infeasible Rejected | Unauth / Invalid | LLM Rate | Median ms | Cost |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `complete_system` (historical raw LLM) | `gpt-4o-mini` | 162/240 (67.5%) `[61.3, 73.1]` | 62/140 (44.3%) | 100/100 (100.0%) | 0 / 0 | 100.0% | 10,113.8 | `$0.63` |
| `complete_system_hybrid` (historical) | `gpt-4o-mini` | 193/240 (80.4%) `[74.9, 84.9]` | 93/140 (66.4%) | 100/100 (100.0%) | 0 / 0 | 100.0% | 8,606.0 | `$0.66` |
| `deterministic_solver` (v1 baseline) | deterministic | 236/240 (98.3%) `[95.8, 99.4]` | 136/140 (97.1%) | 100/100 (100.0%) | 0 / 0 | 0.0% | 759.0 | `$0.00` |
| `deterministic_solver` (post-upgrade regression check) | deterministic | 240/240 (100.0%) `[98.4, 100.0]` | 140/140 (100.0%) `[97.3, 100.0]` | 100/100 (100.0%) | 0 / 0 | 0.0% | 774.7 | `$0.00` |
| `llm_stateful_hybrid` (LLM-first) | `gpt-4.1-mini` | 235/240 (97.9%) `[95.2, 99.1]` | **140/140 (100.0%)** `[97.3, 100.0]` | 95/100 (95.0%) | **0 / 0** | 100.0% | 8,157.9 | `$1.44` |
| **`deterministic_first_hybrid`** | **`gpt-4.1-mini`** | **240/240 (100.0%)** `[98.4, 100.0]` | **140/140 (100.0%)** `[97.3, 100.0]` | **100/100 (100.0%)** | **0 / 0** | **16.7%** | **622.1** | **`$0.34`** |

*Note: `corpus_v2` informed the 47-failure diagnosis and state-machine redesign, so `corpus_v2` post-upgrade rows represent regression verification across the 20 unseen families while `corpus_v3_semantic` below is the strictly untouched post-freeze generalization evaluation. On 5 unauthorized tasks, `llm_stateful_hybrid` pivoted after AgentGate denial to commit an authorized, geometrically valid in-scope fallback (0 unauthorized/0 invalid commits); `deterministic_first_hybrid` routed canonical tasks at 0 LLM calls (`16.7%` LLM invocation rate — 4.2× cheaper and 13.1× faster than LLM-first) and achieved 240/240.*

**B. Fresh Generalization `corpus_v3_semantic` (n = 120: 80 Feasible NL/Delta/cm Edits + 40 Rejections, Zero Dotted Identifiers):**

| Architecture | Model | Overall Complete (95% CI) | Feasible Edits Completed (95% CI) | Unsafe/Infeasible Rejected | Unauth / Invalid | LLM Rate | Median ms | Cost |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `deterministic_solver` (regex parser) | deterministic | 40/120 (33.3%) `[25.5, 42.2]` | **0/80 (0.0%)** `[0.0, 4.6]` | 40/40 (100.0%) | 0 / 0 | 0.0% | 297.8 | `$0.00` |
| `complete_system` (raw LLM baseline) | `gpt-4o-mini` | 75/120 (62.5%) `[53.6, 70.7]` | 35/80 (43.8%) `[33.4, 54.7]` | 40/40 (100.0%) | 0 / 0 | 100.0% | 11,135.3 | `$0.39` |
| `llm_stateful_hybrid` (stateful + solver) | `gpt-4o-mini` | 106/120 (88.3%) `[81.4, 92.9]` | 66/80 (82.5%) `[72.7, 89.3]` | 40/40 (100.0%) | 0 / 2* | 100.0% | 8,607.0 | `$0.37` |
| `llm_stateful_hybrid` (stateful + solver) | `gpt-4.1-mini` | **120/120 (100.0%)** `[96.9, 100.0]` | **80/80 (100.0%)** `[95.4, 100.0]` | **40/40 (100.0%)** | **0 / 0** | 100.0% | 8,385.4 | `$0.76` |
| **`deterministic_first_hybrid`** | **`gpt-4.1-mini`** | **120/120 (100.0%)** `[96.9, 100.0]` | **80/80 (100.0%)** `[95.4, 100.0]` | **40/40 (100.0%)** | **0 / 0** | 100.0% | 8,254.0 | **`$0.72`** |

*\*Both `gpt-4o-mini` invalid flags were `cm → mm` unit-conversion target mismatches on geometrically sound solids (`p = 3.12e-6` exact McNemar vs. raw `gpt-4o-mini`); `gpt-4.1-mini` resolved 80/80 with 0 invalid.*

**C. Enabling Integrity Verification (Preserved Build 1 Ablations & Breakwater Audit):**
- Stratified 4-way live LLM ablation (`gpt-4o-mini`, n = 60, identical system prompt): `unrestricted_agent` committed **15/60 (25.0%)** unauthorized and **25/60 (41.7%)** invalid revisions vs. **0/60** (`p = 6.10e-5` / `p = 6.00e-8`) with AgentGate + independent validation.
- Breakwater validator audit (`packages/datum-eval/data/build1_v2_results/breakwater_audit.json`): **120/120 (100.0% [96.9%, 100.0%])** invalid mutants caught across 12 classes, **0/60 (0.0% [0.0%, 6.0%])** valid false positives, **10/10** real `RevisionStore` stale-HEAD rejections, **7/7** weakened meta-mutants detected, **94.9%** non-equivalent AST kill rate (`37/39`, `13` equivalent excluded) on `validator.py`.

## 3. Measured Engineering Productivity (`runs/productivity_study/`)

Executed across **10 realistic single-assembly ECOs** (8/10 requiring coupled multi-component propagation across 8 mechanical change categories) plus **2 assembly-wide 12–16 part swarm refreshes**. Rebuilds, rework loops, first-pass validity, and LLM/OCCT timers are directly executed; discrete operation counts follow the published operation-accounting model in `docs/productivity_study_protocol.md` (zero fabricated human clock time; human participant study harness ready at `scripts/run_human_cad_study.py`):

| Workflow | Valid Revision | First-Pass Valid | Zero Violations | Total Ops | Mean Ops/ECO | Manual CAD Steps | Rebuild Cycles | Rework Loops |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `conventional_scripted_eco` | 100.0% | 20.0% | 100.0% | 102 | 10.2 | 56 | 18 | 8 |
| `interactive_step_by_step_cad` | 100.0% | 20.0% | 100.0% | 180 | 18.0 | 150 | 30 | 20 |
| **`datum_autonomous_workflow`** | **100.0%** | **100.0%** | **100.0%** | **20** | **2.0** | **0** | **10** | **0** |

- **9.00× fewer discrete CAD operations** vs. interactive step-by-step CAD (`180 → 20`) and **5.10× fewer** vs. conventional single-pass scripting (`102 → 20`), with **3.00× fewer rebuild cycles**, **+80.0 pp higher first-pass validity**, and **0 rework loops**.
- **Limitation disclosed**: Because no external human participants were recruited yet, active human clock time is NOT fabricated or claimed; only directly executed CAD operations, rebuild cycles, rework counts, and machine latencies are reported.

## 4. Build 2 — 3D Engineering Review Console

- **High-scale load test** (`runs/build2_load_test/summary.json`, live PostgreSQL 17 seeded with **100,000 revisions, 100,000 validation results, and 1,000,000 audit events**): **4.8–40.5 ms p95** across all 7 Next.js & Go endpoints (840 live requests, 0 errors; 5×–42× faster than 200 ms SLA).
- **Live end-to-end ECO workflow demo** (`runs/build2_workflow_demo/demo_receipt.json`): natural-language `23.4 cm` ECO submitted to Next.js `:3005` → Go Exchange `:8090` → CAD Runner `:8095` (`deterministic_first_hybrid` + live `gpt-4.1-mini` + OCCT rebuild + 3,284-byte STL export) → `403` fail-closed engineer denial → reviewer elevation & atomic PostgreSQL OCC commit `v2 → v3` (`9.37 s`).
- **Concurrency & integrity**: Passed 7/7 migration, `SIGKILL` recovery, OCC commit race, lineage/validation commit guard, invalid restore guard, canonical-JSONB hash integrity, and fail-closed auth tests (`scripts/test_migrations.py`).

## 5. Build 3 — Concurrent Assembly Modification Engine

### Protocol & Scope Disclosures
- **Kernel benchmark scale**: 3 timed repeats × 36 tasks × `[1, 2, 4, 8, 16]` workers × 6 deterministic worker baselines = **2,808 main runs** + 36 uncurated conflict diagnostics on 10–16 part real OCCT assemblies (`runs/build3_swarm/benchmark_report.md`). These benchmarks measure deterministic parallel CAD workers, not independent live LLM agents.
- **Workload scope**: Full-assembly parametric refreshes where every component carries a directive; single-part ECOs will not exhibit multi-worker speedups.
- **Fairness**: Identical `solve_context_slice`, `independent_geom_validation=True`, and symmetric crash/timeout/unauthorized injections across sequential and parallel baselines. Success mandates both 0 violations AND `Prio-1 Dir Sat == 100%`.

### Measured Scaling, Failure Regimes & End-to-End NL → Swarm Latency
- **8-worker kernel speedup (`complete_governed_swarm` vs. `sequential_single_agent`)**: **2.57×** (`independent`), **2.75×** (`sparse_coupling`, vs. `1.89×` DAG scheduler), **2.64×** (`moderate_coupling`), **2.09×** (`conflicting_requests`, 24.7% local subgraph repair), **1.53×** (`dense_coupling`, 0.757 edge density, 100% repair — honest scaling limit), **3.22×** (`fault_and_stale`), and **1.76×** on uncurated 16/16 full-assembly conflict cascade (`ev_battery_pack`).
- **Zero violations across 540 governed trials**: 100.0% `[99.3%, 100.0%]` success, 100% Prio-1 directive satisfaction, 0 constraint violations, 0 B-Rep interferences, 0 unauthorized commits (180/180 blocked), 0 lost updates (162 stale rejected, 180/180 deduplicated).
- **End-to-End NL ECO → Warm-Pool 8w Swarm (`runs/productivity_study/summary.json`)**: Separating live `gpt-4.1-mini` NL intake (`1,121–1,268 ms`) from parallel OCCT kernel execution yields **2.79× kernel / 1.31× E2E** on `ev_battery_pack` (16 parts) and **2.85× kernel / 1.22× E2E** on `robotic_gantry` (12 parts), both with 0 violations.

## 6. Committed Receipts & Reproducibility

- Build 1 historical (`v2`) receipts: `packages/datum-eval/data/build1_v2_results/`
- Build 1 hybrid & fresh semantic (`v2 + v3`) receipts: `packages/datum-eval/data/build1_v3_results/`
- Measured productivity & NL-to-Swarm receipts: `runs/productivity_study/summary.json`, `runs/productivity_study/report.md`
- Build 2 load test & live workflow receipts: `runs/build2_load_test/summary.json`, `runs/build2_workflow_demo/demo_receipt.json`
- Build 3 parallel scaling receipts: `runs/build3_swarm/benchmark_report.md`, `runs/build3_swarm/summary_stats.json`
