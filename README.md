# Datum

Autonomous parametric CAD engineering platform that automates repetitive mechanical assembly changes, accelerates concurrent multi-part modifications, and delivers an interactive 3D engineering review application while preserving design integrity.

## Overview

Datum automates the mechanical engineering change workflow end-to-end by pairing natural-language engineering intent understanding with deterministic CAD geometry kernels, constraint propagation, transactional revision management, and dependency-aware parallel execution:

1. **Autonomous Mechanical Engineering Change Engine (`packages/datum-cad`, `packages/datum-agent`, `packages/datum-eval`)**
   - **Hybrid Deterministic-First + Stateful LLM Architecture**: Routes structured canonical engineering change orders directly through deterministic constraint propagation (`~0.6s`, `$0.00`) and escalates natural-language, relative-delta, mixed-unit (`cm -> mm`), or ambiguous trade-off memos to an explicit-state LLM controller (`INSPECT -> PLAN -> SOLVE -> APPLY -> VALIDATE -> [REPLAN] -> STAGE -> COMMIT -> COMPLETION_CHECK`).
   - **Dual-Backend Typed CAD Interface**: Portable LGPL **OpenCASCADE (`build123d`)** kernel spanning 30 multi-part mechanical assembly families (10 `dev`, 20 `held_out`) plus an interactive-session **C# (.NET 8) SOLIDWORKS COM STA worker** (`native/SolidWorksWorker/`) and zero-admin PowerShell STA harness (`scripts/solidworks/Run-DatumNativeSolidWorks.ps1`) verified against mock HTTP/token contract tests (live SOLIDWORKS execution kept strictly off published benchmarks per license terms).
   - **Design Integrity Mechanisms**: Fail-closed component/parameter authorization via [AgentGate](https://github.com/arhaamatiq/agentgate) (`30c541c`), independent post-run B-Rep geometry verification (`IndependentBRepAuditor`), and validator mutation auditing via [Breakwater](https://github.com/arhaamatiq/Breakwater) (`b2f87ad`, 120/120 invalid mutants caught, 0/60 false positives, 94.9% non-equivalent AST kill rate).

2. **3D Engineering Review Application & Exchange (`apps/console`, `services/exchange`, `services/cad-runner`)**
   - **Next.js 15 (App Router) + React + TypeScript + Redux Toolkit** console (`reviewSlice`, `viewportSlice`, `executionSlice`) with interactive **Three.js** before/after STL diff visualization, section clipping, wireframe diff, and role-gated reviewer approval.
   - **Drizzle ORM + PostgreSQL 17** 11-table schema with advisory-locked transactional migrations (`pg_advisory_lock`), 4 SQL views (`v_assembly_review_queue`, `v_revision_lineage_summary`, `v_parameter_diff_report`, `v_authorization_audit_summary`), recursive CTE component impact function (`fn_component_impact_tree`), atomic OCC commit & restore functions (`fn_commit_revision_atomic`, `fn_restore_revision_atomic`), and an append-only canonical-JSONB SHA-256 `audit_events` trigger.
   - **Go 1.27 Exchange Service (`services/exchange/`)** serving REST, `Last-Event-ID` gapless SSE event replay, Prometheus metrics, and wire-compatible gRPC (`:50061`), proxying live natural-language ECO executions to `services/cad-runner/server.py` (`deterministic_first_hybrid`) and failing closed (`503 runner_unavailable`) when offline.

3. **Concurrent Assembly Modification Engine (`packages/datum-swarm`)**
   - Dependency-subgraph partitioning (`DependencyGraph` with Kernighan-Lin min-cut refinement), minimal interface information routing (`route_worker_slices`), per-worker ownership enforcement, versioned read/write-set Optimistic Concurrency Control (`OCCTransactionManager`), runtime stale-rebase recovery (`SwarmCoordinator`), and selective local conflict repair (`SelectiveLocalRepairer`) preserving priority-1 directives.

## Measured Results (OpenCASCADE Backend)

All published benchmarks and exported STEP/STL geometry run exclusively on the LGPL OpenCASCADE (`build123d`) kernel. See [docs/evaluation_report.md](docs/evaluation_report.md) and [docs/productivity_study_protocol.md](docs/productivity_study_protocol.md) for full methodology, statistical intervals, and failure regimes.

### 1. Autonomous Engineering Change Completion (`corpus_v2` + Fresh Semantic `corpus_v3`)

Feasible engineering change completion is reported **separately** from unsafe/infeasible rejection accuracy across **360 held-out tasks** spanning 20 unseen mechanical assembly families (`220` feasible edits + `140` unsafe/infeasible/stale rejections), audited by a fresh `IndependentBRepAuditor` with zero oracle leakage. *(Note: `corpus_v2` informed the 47-failure diagnosis and state-machine redesign; **`corpus_v3_semantic`** was generated strictly after engine freeze as the untouched generalization benchmark.)*

| Evaluation Set & Architecture | Model | Overall Complete (95% CI) | Feasible Edits Completed (95% CI) | Unsafe/Infeasible Rejected | Unauth / Invalid | LLM Rate | Cost |
|---|---|---:|---:|---:|---:|---:|---:|
| **`corpus_v2` (240 held-out, structured ECOs)** | | | | | | | |
| `complete_system` (historical baseline, raw tools) | `gpt-4o-mini` | 162/240 (67.5%) `[61.3, 73.1]` | 62/140 (44.3%) | 100/100 (100.0%) | **0 / 0** | 100.0% | `$0.63` |
| `complete_system_hybrid` (historical baseline) | `gpt-4o-mini` | 193/240 (80.4%) `[74.9, 84.9]` | 93/140 (66.4%) | 100/100 (100.0%) | **0 / 0** | 100.0% | `$0.66` |
| `llm_stateful_hybrid` (explicit state + replan) | `gpt-4.1-mini` | 235/240 (97.9%) `[95.2, 99.1]` | **140/140 (100.0%)** `[97.3, 100.0]` | 95/100 (95.0%) | **0 / 0** | 100.0% | `$1.44` |
| **`deterministic_first_hybrid` (production)** | **`gpt-4.1-mini`** | **240/240 (100.0%)** `[98.4, 100.0]` | **140/140 (100.0%)** `[97.3, 100.0]` | **100/100 (100.0%)** | **0 / 0** | **16.7%** | **`$0.34`** |
| **Fresh `corpus_v3_semantic` (120 unseen NL/delta/cm ECOs, zero dotted IDs)** | | | | | | | |
| `deterministic_solver` (regex parser baseline) | deterministic | 40/120 (33.3%) `[25.5, 42.2]` | **0/80 (0.0%)** `[0.0, 4.6]` | 40/40 (100.0%) | 0 / 0 | 0.0% | `$0.00` |
| `complete_system` (raw LLM, no state/solver) | `gpt-4o-mini` | 75/120 (62.5%) `[53.6, 70.7]` | 35/80 (43.8%) `[33.4, 54.7]` | 40/40 (100.0%) | 0 / 0 | 100.0% | `$0.39` |
| `llm_stateful_hybrid` (stateful + solver) | `gpt-4o-mini` | 106/120 (88.3%) `[81.4, 92.9]` | 66/80 (82.5%) `[72.7, 89.3]` | 40/40 (100.0%) | 0 / 2* | 100.0% | `$0.37` |
| **`deterministic_first_hybrid` (production)** | **`gpt-4.1-mini`** | **120/120 (100.0%)** `[96.9, 100.0]` | **80/80 (100.0%)** `[95.4, 100.0]` | **40/40 (100.0%)** | **0 / 0** | 100.0% | **`$0.72`** |
| **Combined Held-Out Total (`v2 + v3`, n = 360)** | **`gpt-4.1-mini`** | **360/360 (100.0%)** `[98.9, 100.0]` | **220/220 (100.0%)** `[98.3, 100.0]` | **140/140 (100.0%)** | **0 / 0** | 44.4% | **`$1.07`** |

*\*The 2 `gpt-4o-mini` misses were `cm → mm` arithmetic conversions on geometrically valid solids; upgrading to `gpt-4.1-mini` eliminated both (`0/120` invalid).*

### 2. Measured Engineering Workflow Productivity (`runs/productivity_study/summary.json`)

Executed across **10 representative single-assembly mechanical ECOs** (8/10 requiring coupled multi-component updates across mounting-hole relocation, fastener spacing, bracket resize, clearance propagation, flange/cover/thermal/robotic interfaces) plus **2 assembly-wide 12–16 part swarm refreshes** on identical starting assemblies and `IndependentBRepAuditor` criteria. Rebuilds, coupled-mate rework loops, first-pass validity, and LLM/OCCT latencies are directly executed; discrete operation counts are deterministically executed and counted under the published operation-accounting model (`docs/productivity_study_protocol.md`) with **zero fabricated human clock time** (ready-to-run human participant harness at `scripts/run_human_cad_study.py`):

| Workflow | Valid Revision | First-Pass Valid | Zero Violations | Total Ops | Mean Ops/ECO | Manual CAD Steps | Rebuild Cycles | Rework Loops |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `conventional_scripted_eco` | 100.0% | 20.0% | 100.0% | 102 | 10.2 | 56 | 18 | 8 |
| `interactive_step_by_step_cad` | 100.0% | 20.0% | 100.0% | 180 | 18.0 | 150 | 30 | 20 |
| **`datum_autonomous_workflow`** | **100.0%** | **100.0% (+80 pp)** | **100.0%** | **20** | **2.0** | **0** | **10** | **0** |

- **9.00× fewer discrete CAD operations** vs. interactive step-by-step CAD (`180 → 20`) and **5.10× fewer** vs. conventional single-pass scripting (`102 → 20`), with **3.00× fewer B-Rep rebuild cycles** and **0 rework loops** (conventional single-pass scripts broke coupled mates on 8/10 ECOs).
- **End-to-End NL ECO → Parallel Swarm** (separating live `gpt-4.1-mini` NL intake from warm-pool 8-worker OCCT execution): `ev_battery_pack` (16 parts) **2.79× kernel speedup** (`739.4 → 264.6 ms`) / **1.31× E2E with live LLM intake** (`2,006.9 → 1,532.1 ms`, 0 violations); `robotic_gantry` (12 parts) **2.85× kernel** / **1.22× E2E** (0 violations).

### 3. 3D Engineering Review Console & PostgreSQL Load Test (`runs/build2_load_test/summary.json`)

Seeded PostgreSQL 17 with **100,000 revisions, 100,000 validation checks, and 1,000,000 audit events** (`scripts/load_test_console.py`, 840 live HTTP requests, 0 errors):

| Endpoint | Backing SQL Object | p50 | p95 | p99 | RPS |
|---|---|---:|---:|---:|---:|
| Next `GET /api/review-queue` | `v_assembly_review_queue` | 10.6 ms | **40.5 ms** | 47.0 ms | 538 |
| Next `GET /api/assemblies/[id]` | `v_revision_lineage_summary` | 13.8 ms | **33.7 ms** | 49.6 ms | 510 |
| Next `GET /api/revisions/[id]/diff` | `v_parameter_diff_report` | 8.4 ms | **11.2 ms** | 11.7 ms | 904 |
| Next `GET /api/revisions/[id]/audit` | `v_authorization_audit_summary` (1M) | 13.3 ms | **18.5 ms** | 22.2 ms | 561 |
| Next `GET /api/assemblies/[id]/impact` | `fn_component_impact_tree` (recursive CTE) | 5.7 ms | **16.2 ms** | 19.0 ms | 1,080 |
| Go `GET /api/v1/assemblies` | indexed `assemblies` | 2.0 ms | **4.8 ms** | 13.6 ms | 3,011 |
| Go `GET /api/v1/impact/...` | `fn_component_impact_tree` | 2.0 ms | **5.5 ms** | 6.6 ms | 3,363 |

Verified live end-to-end console ECO workflow (`runs/build2_workflow_demo/demo_receipt.json`): natural-language `23.4 cm` ECO → `deterministic_first_hybrid` + OCCT rebuild + STL export → `403` fail-closed engineer denial → reviewer elevation & atomic OCC commit `v2 → v3` (`9.37 s`). Passed 7/7 migration, `SIGKILL` recovery, OCC race, lineage/validation guard, and fail-closed auth tests (`scripts/test_migrations.py`) plus all Go `-race` tests.

### 4. Concurrent Assembly Modification Engine (`runs/build3_swarm/benchmark_report.md`)

**2,808 main + 36 uncurated diagnostic real OCCT runs** (3 repeats × 36 tasks × `[1, 2, 4, 8, 16]` workers × 6 deterministic worker baselines on 10–16 part full-assembly parametric refreshes, symmetric fault injection & validation parity):

| Regime (Edge Density) | Seq 1w ms | Swarm 8w ms | 8w Speedup (95% CI) | Success | Prio-1 Dir Sat | All Dir Sat | Rework |
|---|---:|---:|---:|---:|---:|---:|---:|
| `independent` (`0.000`) | 554.6 | 218.8 | **2.57×** `[2.42, 2.74]` | 100.0% | 100.0% | 100.0% | 0.0% |
| `sparse_coupling` (`0.145`) | 554.1 | 207.1 | **2.75×** `[2.58, 2.90]` | 100.0% | 100.0% | 100.0% | 0.0% |
| `moderate_coupling` (`0.346`) | 538.5 | 204.8 | **2.64×** `[2.56, 2.71]` | 100.0% | 100.0% | 100.0% | 0.0% |
| `conflicting_requests` (`0.228`) | 631.3 | 299.0 | **2.09×** `[2.02, 2.17]` | 100.0% | 100.0% | 86.2% | 24.7% |
| `dense_coupling` (`0.757`) | 540.3 | 351.3 | **1.53×** `[1.47, 1.58]` | 100.0% | 100.0% | 86.9% | 100.0% |
| `fault_and_stale` (`0.222`) | 1284.4 | 406.5 | **3.22×** `[2.94, 3.48]` | 100.0% | 100.0% | 100.0% | 16.4% |

Across all **540** `complete_governed_swarm` trials: **100.0%** `[99.3%, 100.0%]` success, **0** constraint violations, **0** B-Rep interferences, **0** unauthorized commits (**180/180** blocked), **0** lost updates (**162** stale rejected, **180/180** deduplicated), and **100%** valid SHA-256 audit chains.

## Quickstart

```bash
# 1. Start PostgreSQL 17, apply advisory-locked migrations, and seed assemblies
docker compose up -d postgres
cd apps/console && npm ci && npm run db:migrate && npm run db:seed && cd ..

# 2. Start live hybrid CAD runner + Go Exchange + Next.js 3D Review Console
.venv/bin/uvicorn --app-dir services/cad-runner server:app --port 8095 &
(cd services/exchange && go run ./cmd/exchange) &
(cd apps/console && npm run dev)

# 3. Run verification suites
make test
```

## Documentation

- [docs/architecture.md](docs/architecture.md) — System architecture, hybrid deterministic/LLM state controller, PostgreSQL invariants, and interactive SOLIDWORKS STA COM design.
- [docs/evaluation_report.md](docs/evaluation_report.md) — Experimental protocols, historical vs. hybrid ablations, fresh semantic generalization results, failure regimes, and raw receipts.
- [docs/productivity_study_protocol.md](docs/productivity_study_protocol.md) — Workflow productivity methodology, zero-fabrication disclosures, and human-subject study harness (`scripts/run_human_cad_study.py`).
