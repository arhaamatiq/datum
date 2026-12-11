# datum

Parametric CAD engineering change platform with scoped agent authorization, independent B-Rep geometric validation, a Next.js + PostgreSQL engineering review console, native SOLIDWORKS automation, and dependency-aware parallel assembly execution.

## Architecture

- `packages/datum-cad/` — Common typed CAD backend contract, portable OpenCASCADE (`build123d` / OCCT) parametric assembly engine (30 model families), independent deterministic B-Rep geometric validator, STEP/STL/glTF mesh exporter, and remote client for native SOLIDWORKS.
- `native/SolidWorksWorker/` — C# (.NET 8) Windows interactive-session worker driving native SOLIDWORKS COM (`SldWorks.Application`), dimension updates, `ForceRebuild3`, `InterferenceDetectionMgr`, isolated revision saves, and STEP/STL exports over an authenticated HTTP bridge tunneled via Tailscale/SSH.
- `packages/datum-agent/` — Autonomous CAD engineering change agent wrapping every CAD tool call behind `agentgate` (`arhaamatiq/agentgate` @ `30c541c`) fail-closed part/parameter/operation/revision-lock policies, isolated working revisions, and hash-chained audit logs.
- `packages/datum-eval/` — Reproducible evaluation harness + `breakwater` (`arhaamatiq/Breakwater` @ `b2f87ad`) benchmark adapter for falsification/mutation auditing of geometric validators, 5-way single-agent ablations, and multi-agent scaling studies.
- `packages/datum-swarm/` — Dependency-subgraph partitioning, information-routed parallel CAD workers, optimistic concurrency control (versioned read/write sets), coupled constraint checking, and selective local conflict repair.
- `services/exchange/` — Go gRPC + REST + SSE engineering exchange service (assemblies, change actions, optimistic revision commits, event stream, transactional outbox).
- `apps/console/` — Next.js (App Router) + React + TypeScript + Redux Toolkit + Drizzle ORM + PostgreSQL 17 engineering review console with Three.js 3D before/after diff visualization, SQL views, recursive CTE component impact functions, and approval/rework workflows.

## Commands

- `make test` — Run unit and integration tests across Python, Go, and TypeScript.
- `make db-up` — Start PostgreSQL 17 and apply Drizzle + SQL view/function migrations (advisory-locked).
- `make eval-build1` — Run Build 1 held-out single-agent + ablation + Breakwater validator audit.
- `make eval-build3` — Run Build 3 parallel swarm scaling & coupling benchmark (1/2/4/8/16 agents).
- `make console-dev` — Start Next.js review console + Go exchange service.

## Engineering Rules

- Never mutate source CAD models in place; every edit runs in an isolated working revision and commits atomically only after independent geometric validation and explicit reviewer approval.
- Never place secrets, license serials, recruiting notes, or `priv/` files in tracked git history.
- Keep `priv/` strictly excluded from git.
- Do not include AI attribution or promotional language in commits or public documentation.
