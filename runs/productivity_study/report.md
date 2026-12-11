# Datum Engineering Productivity & Workflow Benchmark Report

- **Timestamp (UTC)**: `2026-12-11T09:59:48.243504+00:00`
- **Scenarios**: 12 total (10 single-assembly ECOs across 8 categories + 2 assembly-wide 10–16 part swarm refreshes)
- **Methodology Disclosure**: Rebuilds, coupled-mate rework loops, first-pass validation rates, LLM API latencies, and OCCT CAD kernel latencies are directly executed on OpenCASCADE (build123d) and verified by IndependentBRepAuditor across 10 ECOs (8 of which require coupled multi-component updates). Discrete operation counts follow the published operation-accounting model in docs/productivity_study_protocol.md (Datum fixed at 2 human review/submit actions). No human think-time or manual GUI timing was fabricated; use scripts/run_human_cad_study.py with consented CAD engineers to measure live human clock time.

## 1. Workflow Comparison (10 Representative Mechanical Engineering ECOs)

| Workflow | Valid Revision | First-Pass Valid | Zero Violations | Total Ops | Mean Ops/ECO | Manual CAD Steps | Rebuild Cycles | Rework Loops | Median ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `conventional_scripted_eco` | 100.0% | 20.0% | 100.0% | 102 | 10.2 | 56 | 18 | 8 | 498.0 |
| `interactive_step_by_step_cad` | 100.0% | 20.0% | 100.0% | 180 | 18.0 | 150 | 30 | 20 | 778.3 |
| `datum_autonomous_workflow` | 100.0% | 100.0% | 100.0% | 20 | 2.0 | 0 | 10 | 0 | 10700.8 |

### Measured Workflow Efficiency Ratios

- **Discrete CAD Operation Reduction (Datum vs. Interactive Step-by-Step CAD)**: **9.00×** fewer operations (180 → 20)
- **Discrete Operation Reduction (Datum vs. Conventional Single-Pass Scripting)**: **5.10×** fewer operations (102 → 20)
- **B-Rep Rebuild Cycle Reduction (Datum vs. Interactive Step-by-Step CAD)**: **3.00×** fewer rebuild cycles
- **First-Pass Valid Revision Gain (Datum vs. Conventional Scripting)**: **+80.0 pp** (conventional scripting broke coupled mates on 8/10 ECOs)

## 2. End-to-End Natural-Language ECO → Parallel Swarm Execution (Separated NL vs. Kernel Latency)

| Assembly (Parts) | NL Intake ms | Seq 1w Kernel ms | Swarm 8w Kernel ms | Kernel Speedup | E2E (NL+Seq) ms | E2E (NL+Swarm) ms | E2E Speedup | Violations |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ev_battery_pack` (18) | 1267.5 | 739.4 | 264.6 | **2.79×** | 2006.9 | 1532.1 | **1.31×** | 0 |
| `robotic_gantry` (14) | 1121.3 | 439.8 | 154.3 | **2.85×** | 1561.1 | 1275.6 | **1.22×** | 0 |
