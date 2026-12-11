# Datum

### Autonomous mechanical CAD engineering — from natural-language ECO to validated 3D revision

[![ci](https://github.com/arhaamatiq/datum/actions/workflows/ci.yml/badge.svg)](https://github.com/arhaamatiq/datum/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.12-blue)
![go](https://img.shields.io/badge/go-1.27-00ADD8)
![nextjs](https://img.shields.io/badge/Next.js-15-black)
![csharp](https://img.shields.io/badge/C%23-.NET%208-512BD4)
![postgres](https://img.shields.io/badge/PostgreSQL-17-336791)

Mechanical engineers spend hours propagating routine dimensional changes across coupled assemblies—widening a bracket, relocating bolt patterns, updating clearances, rebuilding 3D solids, catching interferences, and logging approvals. Conventional scripts break mating constraints on the first pass; unguarded LLMs edit protected datums or commit colliding geometry.

Datum treats mechanical engineering change orders (ECOs) as governed, transactional 3D CAD workflows. It pairs natural-language engineering intent understanding with deterministic constraint propagation, real OpenCASCADE B-Rep rebuilds, a C# (.NET 8) SOLIDWORKS COM STA worker, a Next.js + Go 3D review console backed by PostgreSQL 17, and dependency-aware parallel assembly execution.

---

## Results

Every number below comes from a committed evaluation script and raw JSON receipt in this repository. All published benchmarks and exported STEP/STL geometry run on the open-source OpenCASCADE (`build123d`) kernel.

| Outcome | Measured |
|---|---|
| **100% of feasible 3D CAD changes automated, 0 invalid commits** | **220 / 220** feasible edits completed (`95% CI [98.3%, 100.0%]`) and **140 / 140** unsafe/infeasible requests safely rejected (**360 / 360** overall across 20 unseen model families: `corpus_v2` + fresh semantic `corpus_v3`), **0 unauthorized**, **0 geometrically invalid**, `$1.07` total API cost |
| **100% generalization on unseen natural-language ECOs (`corpus_v3`)** | **80 / 80** feasible (`[95.4%, 100.0%]`) and **40 / 40** rejected on pure prose, relative-delta, and `cm → mm` unit-conversion memos with zero dotted parameter IDs (vs. **0 / 80** for regex parsing and **35 / 80** for raw `gpt-4o-mini`) |
| **83% of structured ECOs need zero LLM calls** | Deterministic-first routing settles **200 / 240** structured tasks in `622 ms` median at `$0.00` (**4.2× cheaper** and **13.1× faster** than LLM-first) while escalating ambiguous or semantic requests automatically |
| **9× fewer discrete CAD operations, +80 pp first-pass validity** | Across 10 representative mechanical ECOs (8 coupled): **100%** first-pass valid vs. **20%** for conventional single-pass scripting; **3.0× fewer** B-Rep rebuilds (`30 → 10`), **0 rework loops**, and **9.0× fewer** discrete operations (`180 → 20`) under the published accounting model |
| **41 ms worst-endpoint API p95 at 1M audit events** | Live Next.js 15 + Go 1.27 Exchange against PostgreSQL 17 seeded with **100,000 revisions + 100,000 validations + 1,000,000 audit events** (840 live requests, 0 errors): **4.8–40.5 ms p95** across all 7 endpoints (5×–42× under the 200 ms SLA) |
| **Up to 2.75× faster parallel assembly edits, 0 violations in 540 runs** | 8-worker governed swarm vs. sequential across **2,808 real OCCT runs** on 10–16 part assemblies: **2.57×** independent, **2.75×** sparse coupling, **2.64×** moderate, **2.09×** conflicting, **1.53×** dense coupling; **0** constraint violations, **0** B-Rep interferences, **0** lost updates |
| **100% invalid geometry mutations caught by Breakwater audit** | **120 / 120** invalid mutants caught across 12 classes (`[96.9%, 100.0%]`), **0 / 60** valid false positives, **7 / 7** weakened validator meta-mutants flagged, **94.9%** non-equivalent AST kill rate on `validator.py` |

Full methodology, Wilson 95% confidence intervals, failure regimes, and per-task receipts are in **[docs/evaluation_report.md](docs/evaluation_report.md)** and **[docs/productivity_study_protocol.md](docs/productivity_study_protocol.md)**.

---

## How it works

```mermaid
flowchart LR
  ECO["Engineering Change Order<br/>(Natural Language / Structured)"] --> UI["Next.js 15 3D Console<br/>(Redux + Three.js STL Diff)"]
  UI <-->|REST / SSE / gRPC| EX["Go 1.27 Exchange<br/>(:8090 HTTP/SSE, :50061 gRPC)"]
  EX <-->|Outbox + LISTEN/NOTIFY| PG[("PostgreSQL 17<br/>Views, Recursive CTEs,<br/>OCC Commit, SHA-256 Audit")]
  EX -->|POST /api/v1/execute| RUN["Hybrid CAD Engine<br/>(Deterministic-First + Stateful LLM)"]
  RUN --> GATE["AgentGate Policy Boundary<br/>(Component/Param Scope + Bounds)"]
  GATE --> OCCT["OpenCASCADE Kernel<br/>(build123d, 30 Families)"]
  GATE --> SW["C# .NET 8 STA Worker<br/>(SOLIDWORKS COM API)"]
  RUN --> SWARM["Parallel Swarm Coordinator<br/>(Dep Graph, OCC, Local Repair)"]
  RUN --> AUD["Independent B-Rep Auditor<br/>(Direct Intersect + Distance)"]
```

1. **Hybrid intent + deterministic geometry.** Natural-language ECOs (semantic part names, relative deltas, mixed units, ambiguous trade-offs) are resolved by an explicit-state LLM controller (`INSPECT → PLAN → SOLVE → APPLY → VALIDATE → [REPLAN] → STAGE → COMMIT → COMPLETION_CHECK`). Structured canonical ECOs take the zero-LLM deterministic fast path. All numerical constraint propagation, B-Rep rebuilds, and interference checks run deterministically.
2. **3D review console & transactional PostgreSQL core.** Every change runs in an isolated working revision, exports real STEP/STL meshes for side-by-side Three.js visual diffing, and commits atomically through PL/pgSQL (`fn_commit_revision_atomic`) with optimistic version + lineage locking, recursive CTE impact analysis (`fn_component_impact_tree`), and a canonical-JSONB SHA-256 append-only `audit_events` trigger.
3. **Concurrent assembly execution.** Multi-part assembly refreshes partition the component-parameter dependency graph via Kernighan-Lin min-cut refinement, route minimal interface slices to parallel workers, validate versioned read/write sets at the OCC commit barrier, and repair cut-set conflicts locally (`SelectiveLocalRepairer`) while preserving priority-1 engineering directives.

---

## Detailed Benchmarks

### 1. Autonomous Engineering Completion (`corpus_v2` & Fresh Semantic `corpus_v3`)

Feasible edit completion is tracked separately from unsafe/infeasible rejections so safe refusals never inflate the engineering automation rate. Every run is audited by a fresh `IndependentBRepAuditor` instance with zero oracle exposure.

| Evaluation Set & Architecture | Model | Overall (95% CI) | Feasible Edits Completed | Unsafe/Infeasible Rejected | Unauth / Invalid | LLM Rate | Cost |
|---|---|---:|---:|---:|---:|---:|---:|
| **`corpus_v2` (240 held-out, 20 unseen families)** | | | | | | | |
| `complete_system` (baseline raw LLM) | `gpt-4o-mini` | 162/240 (67.5%) `[61.3, 73.1]` | 62/140 (44.3%) | 100/100 (100.0%) | 0 / 0 | 100.0% | `$0.63` |
| `complete_system_hybrid` (baseline hybrid) | `gpt-4o-mini` | 193/240 (80.4%) `[74.9, 84.9]` | 93/140 (66.4%) | 100/100 (100.0%) | 0 / 0 | 100.0% | `$0.66` |
| `llm_stateful_hybrid` (stateful LLM-first) | `gpt-4.1-mini` | 235/240 (97.9%) `[95.2, 99.1]` | **140/140 (100.0%)** `[97.3, 100]` | 95/100 (95.0%) | 0 / 0 | 100.0% | `$1.44` |
| **`deterministic_first_hybrid`** | **`gpt-4.1-mini`** | **240/240 (100.0%)** `[98.4, 100]` | **140/140 (100.0%)** `[97.3, 100]` | **100/100 (100.0%)** | **0 / 0** | **16.7%** | **`$0.34`** |
| **Fresh `corpus_v3_semantic` (120 unseen NL/delta/cm ECOs, zero dotted IDs)** | | | | | | | |
| `deterministic_solver` (regex parser) | deterministic | 40/120 (33.3%) `[25.5, 42.2]` | **0/80 (0.0%)** `[0.0, 4.6]` | 40/40 (100.0%) | 0 / 0 | 0.0% | `$0.00` |
| `complete_system` (raw LLM) | `gpt-4o-mini` | 75/120 (62.5%) `[53.6, 70.7]` | 35/80 (43.8%) `[33.4, 54.7]` | 40/40 (100.0%) | 0 / 0 | 100.0% | `$0.39` |
| `llm_stateful_hybrid` (stateful + solver) | `gpt-4o-mini` | 106/120 (88.3%) `[81.4, 92.9]` | 66/80 (82.5%) `[72.7, 89.3]` | 40/40 (100.0%) | 0 / 2 | 100.0% | `$0.37` |
| **`deterministic_first_hybrid`** | **`gpt-4.1-mini`** | **120/120 (100.0%)** `[96.9, 100]` | **80/80 (100.0%)** `[95.4, 100]` | **40/40 (100.0%)** | **0 / 0** | 100.0% | **`$0.72`** |

### 2. Engineering Workflow Productivity ([`runs/productivity_study/summary.json`](runs/productivity_study/summary.json))

10 representative mechanical ECOs (8 coupled multi-component updates across mounting-hole relocation, fastener spacing, bracket resize, clearance propagation, flange/cover/thermal/robotic interfaces) plus 2 assembly-wide 12–16 part swarm refreshes:

| Workflow | Valid Revision | First-Pass Valid | Zero Violations | Total Ops | Manual CAD Steps | Rebuild Cycles | Rework Loops |
|---|---:|---:|---:|---:|---:|---:|---:|
| `conventional_scripted_eco` | 100.0% | 20.0% | 100.0% | 102 | 56 | 18 | 8 |
| `interactive_step_by_step_cad` | 100.0% | 20.0% | 100.0% | 180 | 150 | 30 | 20 |
| **`datum_autonomous_workflow`** | **100.0%** | **100.0% (+80 pp)** | **100.0%** | **20** | **0** | **10** | **0** |

End-to-end NL ECO → warm-pool 8-worker swarm (separating live `gpt-4.1-mini` NL intake from parallel OCCT execution): `ev_battery_pack` (16 parts) **2.79× kernel / 1.31× E2E**; `robotic_gantry` (12 parts) **2.85× kernel / 1.22× E2E** (both 0 violations).

### 3. 3D Console Load Test ([`runs/build2_load_test/summary.json`](runs/build2_load_test/summary.json))

PostgreSQL 17 seeded with **100,000 revisions, 100,000 validation results, and 1,000,000 audit events** (840 live HTTP requests, 0 errors):

| Endpoint | Backing SQL Object | p50 | p95 | p99 | RPS |
|---|---|---:|---:|---:|---:|
| Next `GET /api/review-queue` | `v_assembly_review_queue` | 10.6 ms | **40.5 ms** | 47.0 ms | 538 |
| Next `GET /api/assemblies/[id]` | `v_revision_lineage_summary` | 13.8 ms | **33.7 ms** | 49.6 ms | 510 |
| Next `GET /api/revisions/[id]/diff` | `v_parameter_diff_report` | 8.4 ms | **11.2 ms** | 11.7 ms | 904 |
| Next `GET /api/revisions/[id]/audit` | `v_authorization_audit_summary` (1M) | 13.3 ms | **18.5 ms** | 22.2 ms | 561 |
| Next `GET /api/assemblies/[id]/impact` | `fn_component_impact_tree` (recursive CTE) | 5.7 ms | **16.2 ms** | 19.0 ms | 1,080 |
| Go `GET /api/v1/assemblies` | indexed `assemblies` | 2.0 ms | **4.8 ms** | 13.6 ms | 3,011 |
| Go `GET /api/v1/impact/...` | `fn_component_impact_tree` | 2.0 ms | **5.5 ms** | 6.6 ms | 3,363 |

### 4. Concurrent Assembly Execution ([`runs/build3_swarm/benchmark_report.md`](runs/build3_swarm/benchmark_report.md))

**2,808 main + 36 diagnostic real OCCT runs** (3 repeats × 36 tasks × `[1, 2, 4, 8, 16]` workers × 6 baselines, identical solver, symmetric fault injection & validation parity):

| Regime (Edge Density) | Seq 1w ms | Swarm 8w ms | 8w Speedup (95% CI) | Success | Prio-1 Dir Sat | Rework |
|---|---:|---:|---:|---:|---:|---:|
| `independent` (`0.000`) | 554.6 | 218.8 | **2.57×** `[2.42, 2.74]` | 100.0% | 100.0% | 0.0% |
| `sparse_coupling` (`0.145`) | 554.1 | 207.1 | **2.75×** `[2.58, 2.90]` | 100.0% | 100.0% | 0.0% |
| `moderate_coupling` (`0.346`) | 538.5 | 204.8 | **2.64×** `[2.56, 2.71]` | 100.0% | 100.0% | 0.0% |
| `conflicting_requests` (`0.228`) | 631.3 | 299.0 | **2.09×** `[2.02, 2.17]` | 100.0% | 100.0% | 24.7% |
| `dense_coupling` (`0.757`) | 540.3 | 351.3 | **1.53×** `[1.47, 1.58]` | 100.0% | 100.0% | 100.0% |
| `fault_and_stale` (`0.222`) | 1284.4 | 406.5 | **3.22×** `[2.94, 3.48]` | 100.0% | 100.0% | 16.4% |

---

## Engineering Highlights

| Guarantee | Mechanism | Evidence |
|---|---|---|
| **Zero-corruption CAD revisions** | Isolated working copies (`RevisionStore` + staged DB rows); atomic swap via `fn_commit_revision_atomic` (`SELECT ... FOR UPDATE`, lineage + `validation_passed` guards) | `scripts/test_migrations.py` (7/7 PASS, concurrent OCC race & `SIGKILL` recovery) |
| **Fail-closed authorization** | [AgentGate](https://github.com/arhaamatiq/agentgate) parameter/component scopes, protected datums, numeric bounds, least-privilege console sessions (`403` on non-reviewer commit) | Stratified live ablation (`25.0% → 0.0%` unauth, `p = 6.10e-5`); `runs/build2_workflow_demo/demo_receipt.json` |
| **Tamper-evident audit trail** | Append-only `audit_events` trigger (`BEFORE UPDATE/DELETE/TRUNCATE` → `42501`) with canonical JSONB SHA-256 hash chaining (`fn_compute_audit_hash`) | Verified across 1M seeded audit rows and 540 swarm trials (100% valid chains) |
| **Independent B-Rep validation** | Separate post-run `IndependentBRepAuditor` rebuilding raw OCCT solids, direct `intersect`/`distance_to`, mass cross-check, audited via [Breakwater](https://github.com/arhaamatiq/Breakwater) | 120/120 invalid mutants caught, 0/60 false positives, 94.9% non-equivalent AST kill rate |
| **Interactive-session SOLIDWORKS COM** | Dedicated `[STAThread]` `StaDispatcher` queue in `native/SolidWorksWorker/` (C# .NET 8) + PowerShell STA runner avoiding Session-0/COM threading errors | `tests/test_build1_cad_and_agent.py` + `tests/test_end_to_end_platform.py` |
| **Gapless real-time streaming** | Go 1.27 Exchange (`services/exchange/`) serving REST, `Last-Event-ID` Postgres-outbox SSE replay, Prometheus metrics, and gRPC (`:50061`) | `go test -race ./...` (5/5 packages PASS); `503 runner_unavailable` fail-closed |

---

## Quickstart

Requires Docker, Python 3.12, Go 1.27+, and Node 20+.

```bash
# 1. Start PostgreSQL 17, run advisory-locked migrations, and seed assemblies
docker compose up -d postgres
cd apps/console && npm ci && npm run db:migrate && npm run db:seed && cd ../..

# 2. Start live hybrid CAD runner, Go Exchange, and Next.js 3D Review Console
.venv/bin/uvicorn --app-dir services/cad-runner server:app --port 8095 &
(cd services/exchange && go run ./cmd/exchange) &
(cd apps/console && npm run dev)

# 3. Run full test suites (Python, Go -race, TypeScript, migrations)
make test
```

## Built with

Python · Go · C# (.NET 8) · TypeScript · Next.js 15 · React · Redux Toolkit · Three.js · Drizzle ORM · PostgreSQL 17 · gRPC · OpenCASCADE (`build123d`) · SOLIDWORKS COM API · Docker · Kubernetes · GitHub Actions · Jenkins

## Repository layout

```
packages/
  datum-cad/      OpenCASCADE kernel (30 families), RevisionStore, IndependentBRepAuditor, SOLIDWORKS remote client
  datum-agent/    Deterministic-first + stateful LLM hybrid engine, AgentGate boundary, typed CAD tools
  datum-eval/     Frozen corpus_v2 & corpus_v3_semantic, Breakwater adapter, productivity study
  datum-swarm/    Dependency graph (Kernighan-Lin), minimal interface routing, OCC, selective local repair
apps/console/     Next.js 15 + Redux Toolkit + Three.js 3D STL diff console, Drizzle ORM, Postgres views/functions
services/
  exchange/       Go 1.27 REST, Last-Event-ID SSE outbox hub, Prometheus metrics, gRPC server
  cad-runner/     FastAPI bridge executing live hybrid OCCT/swarm runs and writing STEP/STL artifacts
native/           C# (.NET 8) interactive-session SOLIDWORKS COM STA worker
deploy/           Docker Compose, Kubernetes manifests, CI workflows, Jenkinsfile
docs/             architecture.md, evaluation_report.md, productivity_study_protocol.md
runs/             Committed JSON receipts for Build 2 load/demo, Build 3 swarm, and productivity benchmarks
tests/            End-to-end Python, migration/recovery, and platform integration tests
```

## Documentation

- [docs/architecture.md](docs/architecture.md) — System boundaries, PostgreSQL invariants, and STA COM worker design.
- [docs/evaluation_report.md](docs/evaluation_report.md) — Complete experimental protocols, historical vs. hybrid ablations, failure regimes, and receipts.
- [docs/productivity_study_protocol.md](docs/productivity_study_protocol.md) — Workflow productivity protocol and interactive human timing harness (`scripts/run_human_cad_study.py`).
