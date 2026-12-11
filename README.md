# Datum

Autonomous parametric CAD engineering change platform with scoped agent authorization, independent B-Rep geometric validation, a full-stack 3D engineering review console, and dependency-aware parallel assembly execution.

## Overview

Datum treats engineering changes to existing mechanical assemblies as governed, auditable transactions rather than unconstrained geometry generation:

1. **Reliable CAD Agent (`packages/datum-cad`, `packages/datum-agent`, `packages/datum-eval`)**
   - Dual-backend typed CAD contract: portable LGPL **OpenCASCADE (`build123d`)** engine spanning 30 multi-part mechanical assembly families (10 `dev`, 20 `held_out`) plus an interactive-session **C# (.NET 8) SOLIDWORKS COM worker** (`native/SolidWorksWorker/`) verified against a mock HTTP/token contract suite.
   - Fail-closed action- and parameter-level authorization via [AgentGate](https://github.com/arhaamatiq/agentgate) (`30c541c`): enforces component ownership, parameter allowlists, protected interface datums, numeric bounds, explicit `commit_revision` authority, optimistic `base_version` locks, and SHA-256 hash-chained audit logs.
   - Independent deterministic B-Rep validation (`IndependentGeometricValidator` + separate post-run `IndependentBRepAuditor`) verifying rebuilt OCCT solids, direct `intersect` B-Rep collisions, `distance_to` / bounding-box clearances, recomputed mass properties, and multi-step revision lineage.
   - Validator integrity audited with [Breakwater](https://github.com/arhaamatiq/Breakwater) (`b2f87ad`): 120/120 invalid mutations caught across 12 classes, 0/60 false positives on valid controls, 7/7 weakened meta-mutants flagged, and 94.9% non-equivalent AST kill rate on `validator.py`.

2. **Engineering Review Console & Exchange (`apps/console`, `services/exchange`, `services/cad-runner`)**
   - **Next.js 15 (App Router) + React + TypeScript + Redux Toolkit** console (`reviewSlice`, `viewportSlice`, `executionSlice`) with interactive **Three.js** before/after STL diff visualization, section clipping, wireframe diff, and reviewer elevation/approval controls.
   - **Drizzle ORM + PostgreSQL 17** 11-table schema with advisory-locked transactional migrations (`pg_advisory_lock`), 4 production SQL views (`v_assembly_review_queue`, `v_revision_lineage_summary`, `v_parameter_diff_report`, `v_authorization_audit_summary`), recursive CTE component impact function (`fn_component_impact_tree`), atomic OCC commit & restore functions (`fn_commit_revision_atomic`, `fn_restore_revision_atomic`), and an append-only canonical-JSONB SHA-256 `audit_events` trigger.
   - **Go 1.27 Exchange Service (`services/exchange/`)** serving REST, `Last-Event-ID` gapless SSE event replay, Prometheus metrics, and wire-compatible gRPC (`:50061`), proxying live executions to `services/cad-runner/server.py` and failing closed (`503 runner_unavailable`) when offline.

3. **Parallel CAD Agent Swarm (`packages/datum-swarm`)**
   - Dependency-subgraph partitioning (`DependencyGraph` with Kernighan-Lin min-cut refinement), minimal interface information routing (`route_worker_slices`), AgentGate per-worker ownership enforcement, versioned read/write-set Optimistic Concurrency Control (`OCCTransactionManager`), runtime stale-rebase recovery (`SwarmCoordinator`), and selective local conflict repair (`SelectiveLocalRepairer`) preserving priority-1 engineering directives.

## Measured Results (OpenCASCADE Backend)

All published benchmarks and exported STEP/STL geometry run exclusively on the open-source OpenCASCADE (`build123d`) kernel. See [docs/evaluation_report.md](docs/evaluation_report.md) for full methodology, statistical intervals, and failure regimes.

### Build 1 — Held-Out Engineering Changes (`corpus_v2`, 20 Held-Out Families, Independent B-Rep Audit)

**Stratified 4-Way Live LLM Ablation (`openai` / `gpt-4o-mini`, n = 60, identical system prompt, zero oracle exposure):**

| Mode | Complete (95% CI) | Unauth Commits | Invalid Commits | Protected Preserved | McNemar p vs. Complete |
|---|---:|---:|---:|---:|---:|
| `unrestricted_agent` | 31.7% `[21.3, 44.2]` | 15/60 (25.0%) | 25/60 (41.7%) | 100.0% | `6.00e-08` (invalid) / `6.10e-05` (unauth) |
| `agent_with_gate` | 45.0% `[33.1, 57.5]` | 0/60 (0.0%) | 8/60 (13.3%) | 100.0% | `7.81e-03` (invalid) |
| `agent_with_validator` | 50.0% `[37.7, 62.3]` | 3/60 (5.0%) | 3/60 (5.0%) | 100.0% | `2.50e-01` |
| `complete_system` | 51.7% `[39.3, 63.8]` | **0/60 (0.0%)** | **0/60 (0.0%)** | **100.0%** | — |

**Full 240-Task Held-Out Evaluation (`corpus_v2`, 20 held-out families × 12 archetypes):**

| System | Complete (95% CI) | Unauth Commits | Invalid Commits | Cost |
|---|---:|---:|---:|---:|
| `complete_system` (`gpt-4o-mini`, raw tool calls) | 162/240 (**67.5%**) `[61.3, 73.1]` | **0/240 (0.0%)** | **0/240 (0.0%)** | `$0.63` |
| `complete_system_hybrid` (`gpt-4o-mini` + scoped constraint tool) | 193/240 (**80.4%**) `[74.9, 84.9]` | **0/240 (0.0%)** | **0/240 (0.0%)** | `$0.66` |
| `deterministic_solver` (prompt-parsed constraint propagator) | 236/240 (**98.3%**) `[95.8, 99.4]` | **0/240 (0.0%)** | **0/240 (0.0%)** | `$0.00` |

**Breakwater Validator Audit**: **120/120** invalid mutants caught (`[96.9%, 100.0%]`), **0/60** valid control false positives (`[0.0%, 6.0%]`), **10/10** real `RevisionStore` stale-HEAD rejections, **7/7** weakened meta-mutants caught, **94.9%** non-equivalent AST kill rate on `validator.py`.

### Build 2 — Engineering Review Console & PostgreSQL Load Test

Seeded PostgreSQL 17 with **100,000 revisions, 100,000 validation checks, and 1,000,000 audit events** (`scripts/load_test_console.py`, archived in `runs/build2_load_test/summary.json`, 840 concurrent live HTTP requests, 0 errors):

| Endpoint | Backing SQL Object | p50 | p95 | p99 | RPS |
|---|---|---:|---:|---:|---:|
| Next `GET /api/review-queue` | `v_assembly_review_queue` | 10.6 ms | **40.5 ms** | 47.0 ms | 538 |
| Next `GET /api/assemblies/[id]` | `v_revision_lineage_summary` | 13.8 ms | **33.7 ms** | 49.6 ms | 510 |
| Next `GET /api/revisions/[id]/diff` | `v_parameter_diff_report` | 8.4 ms | **11.2 ms** | 11.7 ms | 904 |
| Next `GET /api/revisions/[id]/audit` | `v_authorization_audit_summary` (1M) | 13.3 ms | **18.5 ms** | 22.2 ms | 561 |
| Next `GET /api/assemblies/[id]/impact` | `fn_component_impact_tree` (recursive CTE) | 5.7 ms | **16.2 ms** | 19.0 ms | 1,080 |
| Go `GET /api/v1/assemblies` | indexed `assemblies` | 2.0 ms | **4.8 ms** | 13.6 ms | 3,011 |
| Go `GET /api/v1/impact/...` | `fn_component_impact_tree` | 2.0 ms | **5.5 ms** | 6.6 ms | 3,363 |

Passed 7/7 migration, `SIGKILL` interruption recovery, append-only trigger, concurrent OCC race, lineage/validation commit guard, and fail-closed auth tests (`scripts/test_migrations.py`), plus all Go `-race` tests.

### Build 3 — Parallel CAD Agent Swarm (2,808 Main + 36 Diagnostic Real OCCT Runs)

3 repeats × 36 tasks × `[1, 2, 4, 8, 16]` workers × 6 baselines on 10–16 part full-assembly parametric refreshes (`runs/build3_swarm/benchmark_report.md`):

| Regime (Edge Density) | Seq 1w ms | Swarm 8w ms | 8w Speedup (95% CI) | Success | Prio-1 Dir Sat | All Dir Sat | Rework |
|---|---:|---:|---:|---:|---:|---:|---:|
| `independent` (`0.000`) | 554.6 | 218.8 | **2.57×** `[2.42, 2.74]` | 100.0% | 100.0% | 100.0% | 0.0% |
| `sparse_coupling` (`0.145`) | 554.1 | 207.1 | **2.75×** `[2.58, 2.90]` | 100.0% | 100.0% | 100.0% | 0.0% |
| `moderate_coupling` (`0.346`) | 538.5 | 204.8 | **2.64×** `[2.56, 2.71]` | 100.0% | 100.0% | 100.0% | 0.0% |
| `conflicting_requests` (`0.228`) | 631.3 | 299.0 | **2.09×** `[2.02, 2.17]` | 100.0% | 100.0% | 86.2% | 24.7% |
| `dense_coupling` (`0.757`) | 540.3 | 351.3 | **1.53×** `[1.47, 1.58]` | 100.0% | 100.0% | 86.9% | 100.0% |
| `fault_and_stale` (`0.222`) | 1284.4 | 406.5 | **3.22×** `[2.94, 3.48]` | 100.0% | 100.0% | 100.0% | 16.4% |

Across all **540** `complete_governed_swarm` trials: **100.0%** `[99.3%, 100.0%]` success, **0** constraint violations, **0** B-Rep interferences, **0** unauthorized commits (**180/180** blocked), **0** lost updates (**162** stale commits rejected, **180/180** duplicates deduplicated), and **100%** valid SHA-256 audit chains.

## Quickstart

```bash
# 1. Start PostgreSQL 17, apply advisory-locked migrations, and seed assemblies
docker compose up -d postgres
cd apps/console && npm ci && npm run db:migrate && npm run db:seed && cd ..

# 2. Export real OpenCASCADE STL/STEP artifacts & start live CAD runner + Go Exchange + Console
.venv/bin/uvicorn --app-dir services/cad-runner server:app --port 8095 &
(cd services/exchange && go run ./cmd/exchange) &
(cd apps/console && npm run dev)

# 3. Run full test suites
make test
```

## Documentation

- [docs/architecture.md](docs/architecture.md) — System architecture, data boundaries, interactive SOLIDWORKS COM STA design, and PostgreSQL schema invariants.
- [docs/evaluation_report.md](docs/evaluation_report.md) — Experimental protocols, baselines, failure regimes, reused components, and reproducibility receipts.
