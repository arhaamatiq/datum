# Datum System Architecture

## Component Boundaries

```mermaid
flowchart LR
  UI["Next.js 15 Console<br/>(Redux Toolkit + Three.js)"] -->|REST / Drizzle| PG[("PostgreSQL 17<br/>Views, Recursive CTEs, OCC, Audit Trigger")]
  UI -->|SSE + REST| EX["Go Exchange Service<br/>(:8090 REST/SSE, :50061 gRPC)"]
  EX -->|LISTEN/NOTIFY + Outbox| PG
  EX -->|POST /api/v1/execute| RUN["Python CAD Runner<br/>(:8095 FastAPI)"]
  RUN --> AG["AgentGate Boundary<br/>(Fail-Closed Scopes + Hash Chain)"]
  AG --> OCCT["OpenCASCADE Backend<br/>(build123d, 30 Families)"]
  AG --> SW["SolidWorksRemoteBackend<br/>(X-Datum-Token HTTP)"]
  SW -->|Tailscale / SSH Tunnel| WIN["C# .NET 8 STA Worker<br/>(Session 1 SldWorks.Application)"]
  RUN --> SWARM["SwarmCoordinator<br/>(Dep Graph, Router, OCC, Selective Repair)"]
  RUN --> VAL["IndependentGeometricValidator<br/>+ IndependentBRepAuditor"]
```

## Core Invariants

1. **Revision Isolation**: Source CAD documents are never mutated in place. Every edit executes in an isolated working directory (`RevisionStore` on disk; staged `revisions` row in PostgreSQL) and commits atomically via `os.replace` / `fn_commit_revision_atomic`.
2. **Fail-Closed Authorization**: Every CAD tool call passes through `AgentGateCADBoundary` (`agentgate` commit `30c541c`). Shell execution, raw filesystem writes, protected interface datums, unowned components, out-of-bounds values, and read-only commit attempts fail closed.
3. **Database-Enforced Integrity**:
   - `fn_commit_revision_atomic` acquires `SELECT ... FOR UPDATE` on `assemblies`, verifies `current_version == expected_version` AND `parent_revision_id == current_revision_id` (SQLSTATE `40001`), and requires `validation_passed IS TRUE` (SQLSTATE `22023`).
   - `fn_restore_revision_atomic` permits restoring only previously `committed` or `superseded` revisions.
   - `audit_events` enforces append-only immutability via `BEFORE UPDATE OR DELETE OR TRUNCATE` triggers (SQLSTATE `42501`) and hashes canonical JSONB via `fn_compute_audit_hash` (immune to delimiter injection, covering `reasoning` and `payload_json`).
   - Migrations execute under `pg_advisory_lock(742819042)` with per-file transactions and SHA-256 checksum verification.
4. **Independent Geometric Validation**: Post-run grading instantiates a separate `IndependentBRepAuditor` that rebuilds 3D OCCT solids directly from committed parameters, recomputes mass/volume/bboxes independently, measures direct B-Rep solid intersections (`intersect`) and distances (`distance_to`), and walks revision lineage.
5. **Interactive-Session Native CAD Worker**: `native/SolidWorksWorker/` uses a dedicated `[STAThread]` `StaDispatcher` queue inside interactive Windows Session 1 (scheduled via `/IT`) to prevent COM `RPC_E_WRONG_THREAD` and Session 0 failures, while enforcing constant-time `X-Datum-Token` authentication and isolated working-copy saves.
6. **Dependency-Subgraph Parallelism**: `SwarmCoordinator` partitions the component-parameter dependency graph $G=(V,E)$ via Kernighan-Lin min-cut refinement, routes minimal per-worker interface slices, validates versioned read/write sets at the OCC commit barrier, and invokes `SelectiveLocalRepairer` strictly on minimal conflict subgraphs $S \subset G$ while preserving priority-1 engineering directives.

## Reused Components (Pinned Commits)

- **AgentGate** (`arhaamatiq/agentgate` @ `30c541c`): `PolicyEngine`, `ScopePolicy`, `ToolCall`, `VerdictType`, `FirewallBlockedError`, `register_tools`.
- **Breakwater** (`arhaamatiq/Breakwater` @ `b2f87ad`): `Benchmark` adapter contract (`breakwater.adapters.check` clean), falsification/mutation audit patterns, receipts, and Wilson CI accounting.
- **Kepler** (`arhaamatiq/kepler` @ `36947a7`): Advisory-locked Postgres migrations, transactional outbox + SSE hub, append-only hash-chained audit trigger, and selective local-repair design philosophy.
