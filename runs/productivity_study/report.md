# Datum Engineering Productivity & Workflow Benchmark Report

- **Timestamp (UTC)**: `2026-12-11T09:46:05.007799+00:00`
- **Scenarios**: 12 total (10 single-assembly ECOs across 8 categories + 2 assembly-wide 10–16 part swarm refreshes)
- **Methodology Disclosure**: All operation counts, rebuild cycles, rework loops, first-pass validation rates, and CAD/LLM latencies are directly executed on OpenCASCADE (build123d) and verified by IndependentBRepAuditor. No human think-time or manual GUI timing was fabricated; use scripts/run_human_cad_study.py with consented CAD engineers to measure live human clock time.

## 1. Workflow Comparison (10 Representative Mechanical Engineering ECOs)

| Workflow | Valid Revision | First-Pass Valid | Zero Violations | Total Ops | Mean Ops/ECO | Manual CAD Steps | Rebuild Cycles | Rework Loops | Median ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `conventional_scripted_eco` | 100.0% | 20.0% | 100.0% | 102 | 10.2 | 56 | 18 | 8 | 508.4 |
| `interactive_step_by_step_cad` | 100.0% | 20.0% | 100.0% | 180 | 18.0 | 150 | 30 | 20 | 755.1 |
| `datum_autonomous_workflow` | 100.0% | 100.0% | 100.0% | 20 | 2.0 | 0 | 10 | 0 | 11342.3 |

### Measured Workflow Efficiency Ratios

- **Discrete CAD Operation Reduction (Datum vs. Interactive Step-by-Step CAD)**: **9.00×** fewer operations (180 → 20)
- **Discrete Operation Reduction (Datum vs. Conventional Single-Pass Scripting)**: **5.10×** fewer operations (102 → 20)
- **B-Rep Rebuild Cycle Reduction (Datum vs. Interactive Step-by-Step CAD)**: **3.00×** fewer rebuild cycles
- **First-Pass Valid Revision Gain (Datum vs. Conventional Scripting)**: **+80.0 pp** (conventional scripting broke coupled mates on 8/10 ECOs)

## 2. End-to-End Natural-Language ECO → Parallel Swarm Execution (Separated NL vs. Kernel Latency)

| Assembly (Parts) | NL Intake ms | Seq 1w Kernel ms | Swarm 8w Kernel ms | Kernel Speedup | E2E (NL+Seq) ms | E2E (NL+Swarm) ms | E2E Speedup | Violations |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ev_battery_pack` (18) | 1105.1 | 770.7 | 306.8 | **2.51×** | 1875.8 | 1411.9 | **1.33×** | 0 |
| `robotic_gantry` (14) | 1353.7 | 520.7 | 328.7 | **1.58×** | 1874.3 | 1682.4 | **1.11×** | 0 |
