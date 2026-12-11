# Datum Evaluation & Research Report

## 1. What Is Novel vs. Established Engineering Practice

- **Established practice**: Transactional PostgreSQL schemas, advisory-locked migrations, outbox-backed SSE, gRPC services, Redux state management, optimistic concurrency control (OCC), and STA COM wrappers.
- **Targeted differentiation**: Combining (1) action- and parameter-level fail-closed authorization (`AgentGate`), (2) independently Breakwater-audited deterministic B-Rep validation, and (3) dependency-subgraph partitioning + minimal interface information routing + selective local conflict repair under shared physical 3D CAD constraints—rather than static Planner/Coder/Reviewer role decomposition.

## 2. Build 1 — Reliable CAD Agent (`corpus_v2`)

### Protocol & Anti-Leakage Guarantees
- **Frozen corpus**: `packages/datum-eval/data/corpus_v2.json` (SHA-256 `c0d4cad6f1eba6911fa3f235be0c3d40f9e30dbabde1473d39e4a3318642cabc`), 300 tasks across 30 parametric 3D OCCT families strictly split by model family (10 `dev`, 20 `held_out`; zero family overlap).
- **Zero circularity**: Targets and infeasibility certificates are computed via an independent bounded coordinate/grid verifier over raw OCCT B-Rep builds (zero imports or calls to `DeterministicParametricSolver`).
- **Zero oracle exposure**: Agents receive `AgentTaskInput` (prompt text only); `expected_targets` never enters agent code or in-loop tools. All 4 LLM ablations share a byte-identical system prompt.
- **Non-tautological grading**: A fresh `IndependentBRepAuditor` computes `unauthorized_commits` and `invalid_commits` strictly from independent OCCT geometry rebuilds, scope checks, and `RevisionStore` commit history (never folding `expected_outcome` labels into violation counts).

### Key Findings & Failure Modes
1. **Safety impact of AgentGate + Independent Validation (`gpt-4o-mini`, n = 60 stratified)**:
   - `unrestricted_agent` committed **15/60 (25.0%)** unauthorized changes and **25/60 (41.7%)** geometrically invalid revisions.
   - `complete_system` reduced both to **0/60 (0.0%)** (`p = 6.10e-5` unauth; `p = 6.00e-8` invalid, exact McNemar).
   - Across all **540** full-system live-LLM runs (`60 + 240 + 240`), observed unauthorized and invalid commits were **0/540 (0.0%)**.
2. **Where raw small LLMs struggle—and why hybrid tooling matters (n = 240 held-out)**:
   - Raw `gpt-4o-mini` (`complete_system`) achieved **162/240 (67.5%)**: 100/100 on unsafe/infeasible/stale rejection, but only 62/140 (44.3%) on valid coupled geometric edits because manual multi-turn floating-point trial-and-error failed coupled mating equations.
   - Equipping the same `gpt-4o-mini` agent with a scoped, AgentGate-governed `solve_coupled_constraints` tool (`complete_system_hybrid`, zero oracle access) raised held-out completion by **+12.9 pp** to **193/240 (80.4%, 95% CI [74.9%, 84.9%])** with **0/240** unsafe commits (`$0.66`). Remaining 47 misses were conservative abstentions on ambiguous trade-off prompts after AgentGate blocked an unowned shortcut (18 tasks) or stopping after validation without invoking commit.
   - The prompt-parsed `deterministic_solver` achieved **236/240 (98.3%, [95.8%, 99.4%])** at `0` unsafe commits, missing 4 grid-solvable multi-parameter coupled tasks (confirming non-circular corpus difficulty).
3. **Breakwater Validator Integrity**:
   - **120/120 (100.0%, [96.9%, 100.0%])** invalid mutants caught across 12 classes (including tolerance boundary, micro-interference `1e-3 mm^3`, compensating drift, unit/name mismatch, and real `RevisionStore` concurrent HEAD bumps).
   - **0/60 (0.0%, [0.0%, 6.0%])** false positives across 60 varied real OCCT valid edits.
   - **7/7** weakened validator meta-mutants detected; **94.9%** non-equivalent AST kill rate (`37/39`, `13` equivalent excluded) on `validator.py`.

## 3. Build 2 — Engineering Review Console

- Load-tested on live PostgreSQL 17 seeded with **100,000 revisions, 100,000 validation results, and 1,000,000 audit events** (`scripts/load_test_console.py`, archived in `runs/build2_load_test/summary.json`): all 7 Next.js & Go metadata endpoints achieved **4.8–40.5 ms p95** (0 errors across 840 requests; 5×–42× faster than the 200 ms SLA).
- Hardened against concurrent migrations (8 parallel processes), mid-migration `SIGKILL` recovery, concurrent OCC commit races, stale-lineage commits (`40001`), unvalidated commits (`22023`), invalid restores (`22023`), `|` hash-injection, and unauthenticated reviewer elevation.

## 4. Build 3 — Parallel CAD Agent Swarm

### Protocol & Scope Disclosures
- **Scale**: 3 timed repeats × 36 tasks × `[1, 2, 4, 8, 16]` workers × 6 baselines = **2,808 main runs** + 36 uncurated conflict diagnostic runs across 3 multi-part OpenCASCADE assemblies (10–16 components).
- **Workload scope**: Full-assembly parametric refreshes where every component carries an engineering directive; single-part ECOs will not exhibit multi-worker speedups.
- **Fairness**: Both sequential and parallel baselines invoke identical `solve_context_slice`, run `independent_geom_validation=True`, and receive symmetric crash/timeout/unauthorized injections (sequential pays real serial retry time on crash). Success mandates both zero safety/constraint violations AND per-directive target satisfaction (`Prio-1 Dir Sat == 100%`).

### Key Findings & Failure Regimes
- **Where parallelism wins**: At 8 workers, `complete_governed_swarm` achieves **2.57×** (`independent`), **2.75×** (`sparse_coupling`, vs. `1.89×` DAG scheduler), **2.64×** (`moderate_coupling`), **2.09×** (`conflicting_requests`, preserving 100% of priority-1 targets while repairing 24.7% conflict subgraphs), and **3.22×** (`fault_and_stale`, where sequential pays full serial crash retry).
- **Where parallelism diminishes (Amdahl & dense coupling)**:
  1. Serial commit-barrier B-Rep deserialization and global interference validation cap 8-worker speedup to ~2.5–2.8× and flatten 16-worker scaling (`2.66–2.83×`).
  2. On `dense_coupling` (`0.757` edge density), cut-set conflicts force 100% selective repair, reducing 8-worker speedup to **1.53×** `[1.47, 1.58]`.
  3. On uncurated full-assembly conflict cascades (`ev_battery_pack`, 16/16 components in conflict subgraph), speedup narrows to **1.76×** while still preserving 100% priority-1 directives and 0 violations.

## 5. Raw Artifacts

- Build 1 receipts & reports: `packages/datum-eval/data/build1_v2_results/`
- Build 2 load & migration scripts + archived receipt: `scripts/load_test_console.py`, `scripts/test_migrations.py`, `runs/build2_load_test/summary.json`
- Build 3 receipts & report: `runs/build3_swarm/benchmark_report.md`, `summary_stats.json`, `raw_receipts.json`
