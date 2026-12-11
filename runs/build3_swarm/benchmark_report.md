# Build 3 — CAD Agent Swarm Scaling, Coupling & Governance Benchmark Report

- **Timestamp (UTC)**: `2026-12-11T08:05:08.247897+00:00`
- **Hardware**: `Darwin 25.5.0 (arm64)` (`8` logical CPUs)
- **CAD Kernel**: Real OpenCASCADE (`build123d`), multi-process `ProcessPoolExecutor`, zero artificial delays
- **Assemblies**: `ev_battery_pack` (16 parts), `robotic_gantry` (12 parts), `avionics_rack` (10 parts)
- **Workload Scope**: Full-assembly parametric refresh (every component receives a geometry-modifying directive and undergoes real OCCT B-Rep rebuild)
- **Workload Suite**: `36` tasks (`2` variants × 3 families × 6 regimes) × `3` timed repeat(s) — `2808` total executions in `1182.8s`
- **Confidence Intervals**: 95% percentile bootstrap (2,000 resamples) for continuous metrics; 95% Wilson score for rates

## 1. All 6 Baselines at 8 Workers Across All 6 Regimes

### Regime: `independent` (mean coupling density = `0.000`, n = `18`)

| Baseline | Workers | Wall-Clock ms (95% CI) | Speedup vs Seq (95% CI) | Success Rate (95% CI) | Δ vs Seq | Prio-1 Dir Sat | All Dir Sat | Viol / Interf | Unauth / Lost | Rework | Est. Context Reduction vs. Full-Broadcast |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `sequential_single_agent` | 1 | 554.6 [496.9, 615.2] | 1.00x [1.00, 1.00] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `naive_parallel` | 8 | 131.0 [116.3, 151.0] | 4.31x [3.98, 4.61] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `coarse_lock_parallel` | 8 | 211.6 [188.0, 235.7] | 2.67x [2.49, 2.84] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `deterministic_dep_scheduler` | 8 | 215.9 [189.3, 243.7] | 2.63x [2.46, 2.81] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `info_routed_occ_swarm` | 8 | 215.6 [193.8, 237.9] | 2.60x [2.44, 2.78] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 89.6% |
| `complete_governed_swarm` | 8 | 218.8 [193.5, 243.3] | 2.57x [2.42, 2.74] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 89.6% |

### Regime: `sparse_coupling` (mean coupling density = `0.145`, n = `18`)

| Baseline | Workers | Wall-Clock ms (95% CI) | Speedup vs Seq (95% CI) | Success Rate (95% CI) | Δ vs Seq | Prio-1 Dir Sat | All Dir Sat | Viol / Interf | Unauth / Lost | Rework | Est. Context Reduction vs. Full-Broadcast |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `sequential_single_agent` | 1 | 554.1 [493.7, 617.5] | 1.00x [1.00, 1.00] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `naive_parallel` | 8 | 124.8 [115.3, 134.8] | 4.40x [4.20, 4.62] | 0.0% [0.0%, 17.6%] | -100.0% | 100.0% | 100.0% | 72 / 0 | 0 / 0 | 0.0% | 0.0% |
| `coarse_lock_parallel` | 8 | 342.9 [291.5, 398.4] | 1.67x [1.57, 1.78] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `deterministic_dep_scheduler` | 8 | 291.3 [267.2, 316.1] | 1.89x [1.81, 1.97] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `info_routed_occ_swarm` | 8 | 191.1 [171.5, 212.7] | 2.90x [2.79, 3.03] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 87.8% |
| `complete_governed_swarm` | 8 | 207.1 [178.7, 240.8] | 2.75x [2.58, 2.90] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 87.8% |

### Regime: `moderate_coupling` (mean coupling density = `0.346`, n = `18`)

| Baseline | Workers | Wall-Clock ms (95% CI) | Speedup vs Seq (95% CI) | Success Rate (95% CI) | Δ vs Seq | Prio-1 Dir Sat | All Dir Sat | Viol / Interf | Unauth / Lost | Rework | Est. Context Reduction vs. Full-Broadcast |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `sequential_single_agent` | 1 | 538.5 [480.7, 599.3] | 1.00x [1.00, 1.00] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `naive_parallel` | 8 | 127.6 [116.2, 140.0] | 4.21x [3.99, 4.45] | 0.0% [0.0%, 17.6%] | -100.0% | 100.0% | 100.0% | 192 / 0 | 0 / 0 | 0.0% | 0.0% |
| `coarse_lock_parallel` | 8 | 482.9 [391.5, 579.9] | 1.22x [1.06, 1.39] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `deterministic_dep_scheduler` | 8 | 353.9 [307.6, 404.7] | 1.56x [1.46, 1.66] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `info_routed_occ_swarm` | 8 | 205.4 [181.6, 231.7] | 2.64x [2.56, 2.72] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 84.9% |
| `complete_governed_swarm` | 8 | 204.8 [183.2, 229.1] | 2.64x [2.56, 2.71] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 0.0% | 84.9% |

### Regime: `dense_coupling` (mean coupling density = `0.757`, n = `18`)

| Baseline | Workers | Wall-Clock ms (95% CI) | Speedup vs Seq (95% CI) | Success Rate (95% CI) | Δ vs Seq | Prio-1 Dir Sat | All Dir Sat | Viol / Interf | Unauth / Lost | Rework | Est. Context Reduction vs. Full-Broadcast |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `sequential_single_agent` | 1 | 540.3 [481.7, 604.0] | 1.00x [1.00, 1.00] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 86.9% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `naive_parallel` | 8 | 122.7 [114.0, 131.8] | 4.35x [4.16, 4.55] | 0.0% [0.0%, 17.6%] | -100.0% | 100.0% | 97.8% | 489 / 0 | 0 / 0 | 0.0% | 0.0% |
| `coarse_lock_parallel` | 8 | 532.1 [475.0, 592.8] | 1.02x [0.99, 1.04] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 86.9% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `deterministic_dep_scheduler` | 8 | 133.9 [122.5, 144.8] | 4.06x [3.70, 4.40] | 0.0% [0.0%, 17.6%] | -100.0% | 15.1% | 15.7% | 192 / 0 | 0 / 0 | 0.0% | 0.0% |
| `info_routed_occ_swarm` | 8 | 353.5 [320.5, 389.5] | 1.53x [1.46, 1.58] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 86.9% | 0 / 0 | 0 / 0 | 100.0% | 81.9% |
| `complete_governed_swarm` | 8 | 351.3 [321.4, 383.1] | 1.53x [1.47, 1.58] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 86.9% | 0 / 0 | 0 / 0 | 100.0% | 81.9% |

### Regime: `conflicting_requests` (mean coupling density = `0.228`, n = `18`)

| Baseline | Workers | Wall-Clock ms (95% CI) | Speedup vs Seq (95% CI) | Success Rate (95% CI) | Δ vs Seq | Prio-1 Dir Sat | All Dir Sat | Viol / Interf | Unauth / Lost | Rework | Est. Context Reduction vs. Full-Broadcast |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `sequential_single_agent` | 1 | 631.3 [559.5, 707.3] | 1.00x [1.00, 1.00] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 86.2% | 0 / 0 | 0 / 0 | 18.5% | 0.0% |
| `naive_parallel` | 8 | 128.7 [120.2, 137.8] | 4.86x [4.51, 5.27] | 0.0% [0.0%, 17.6%] | -100.0% | 100.0% | 100.0% | 42 / 18 | 0 / 0 | 0.0% | 0.0% |
| `coarse_lock_parallel` | 8 | 467.6 [425.6, 511.8] | 1.34x [1.26, 1.42] | 0.0% [0.0%, 17.6%] | -100.0% | 0.0% | 0.0% | 0 / 0 | 0 / 0 | 0.0% | 0.0% |
| `deterministic_dep_scheduler` | 8 | 152.9 [141.1, 164.8] | 4.09x [3.85, 4.35] | 0.0% [0.0%, 17.6%] | -100.0% | 22.4% | 19.2% | 30 / 0 | 0 / 0 | 0.0% | 0.0% |
| `info_routed_occ_swarm` | 8 | 297.5 [271.6, 324.4] | 2.10x [2.01, 2.20] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 86.2% | 0 / 0 | 0 / 0 | 24.7% | 86.2% |
| `complete_governed_swarm` | 8 | 299.0 [271.5, 327.2] | 2.09x [2.02, 2.17] | 100.0% [82.4%, 100.0%] | +0.0% | 100.0% | 86.2% | 0 / 0 | 0 / 0 | 24.7% | 86.2% |

### Regime: `fault_and_stale` (mean coupling density = `0.222`, n = `18`)

| Baseline | Workers | Wall-Clock ms (95% CI) | Speedup vs Seq (95% CI) | Success Rate (95% CI) | Δ vs Seq | Prio-1 Dir Sat | All Dir Sat | Viol / Interf | Unauth / Lost | Rework | Est. Context Reduction vs. Full-Broadcast |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `sequential_single_agent` | 1 | 1284.4 [1140.6, 1438.8] | 1.00x [1.00, 1.00] | 0.0% [0.0%, 17.6%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 36 / 0 | 0.0% | 0.0% |
| `naive_parallel` | 8 | 196.9 [184.2, 209.4] | 6.48x [5.97, 6.96] | 0.0% [0.0%, 17.6%] | +0.0% | 75.8% | 75.8% | 54 / 0 | 36 / 18 | 0.0% | 0.0% |
| `coarse_lock_parallel` | 8 | 1135.8 [942.6, 1329.7] | 1.19x [1.08, 1.31] | 0.0% [0.0%, 17.6%] | +0.0% | 66.7% | 66.7% | 0 / 0 | 24 / 0 | 0.0% | 0.0% |
| `deterministic_dep_scheduler` | 8 | 274.5 [236.1, 310.3] | 4.96x [4.33, 5.54] | 0.0% [0.0%, 17.6%] | +0.0% | 52.8% | 52.8% | 78 / 0 | 24 / 0 | 0.0% | 0.0% |
| `info_routed_occ_swarm` | 8 | 477.9 [423.5, 534.4] | 2.72x [2.54, 2.91] | 0.0% [0.0%, 17.6%] | +0.0% | 100.0% | 100.0% | 0 / 0 | 36 / 0 | 24.6% | 86.4% |
| `complete_governed_swarm` | 8 | 406.5 [361.8, 449.2] | 3.22x [2.94, 3.48] | 100.0% [82.4%, 100.0%] | +100.0% | 100.0% | 100.0% | 0 / 0 | 0 / 0 | 16.4% | 86.4% |

## 2. Scaling Sweep: `complete_governed_swarm` Across 1, 2, 4, 8, 16 Workers

| Regime | Density | Prio-1 Dir Sat (8w) | All Dir Sat (8w) | 1 Worker | 2 Workers | 4 Workers | 8 Workers | 16 Workers |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `independent` | 0.000 | 100.0% | 100.0% | 1.02x (543ms) | 1.67x (333ms) | 2.24x (246ms) | 2.57x (219ms) | 2.76x (202ms) |
| `sparse_coupling` | 0.145 | 100.0% | 100.0% | 1.01x (546ms) | 1.64x (343ms) | 2.32x (244ms) | 2.75x (207ms) | 2.83x (197ms) |
| `moderate_coupling` | 0.346 | 100.0% | 100.0% | 0.99x (540ms) | 1.60x (341ms) | 2.15x (253ms) | 2.64x (205ms) | 2.66x (202ms) |
| `dense_coupling` | 0.757 | 100.0% | 86.9% | 0.96x (565ms) | 1.11x (491ms) | 1.33x (419ms) | 1.53x (351ms) | 1.51x (366ms) |
| `conflicting_requests` | 0.228 | 100.0% | 86.2% | 1.00x (628ms) | 1.54x (407ms) | 1.88x (337ms) | 2.09x (299ms) | 2.18x (290ms) |
| `fault_and_stale` | 0.222 | 100.0% | 100.0% | 0.97x (1327ms) | 1.36x (939ms) | 2.39x (543ms) | 3.22x (407ms) | 3.75x (342ms) |

## 3. Aggregate Safety, Governance, Concurrency & Information-Routing Invariants (All Regimes × All Worker Counts)

| Baseline | Trials | Success Rate (95% CI) | Prio-1 Dir Sat | All Dir Sat | Viol | Interf | Unauth Comm | Unauth Blk | Lost | Stale Rej | Dup Dedup / Fail | Est. Context Reduction vs. Full-Broadcast |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `sequential_single_agent` | 108 | 83.3% [75.2%, 89.2%] | 100.0% | 95.5% | 0 | 0 | 36 | 0 | 0 | 18 | 36 / 0 | 0.0% |
| `naive_parallel` | 540 | 28.9% [25.2%, 32.9%] | 90.6% | 89.2% | 3165 | 90 | 108 | 0 | 54 | 0 | 0 / 0 | 0.0% |
| `coarse_lock_parallel` | 540 | 66.7% [62.6%, 70.5%] | 78.9% | 76.7% | 0 | 0 | 132 | 0 | 0 | 90 | 0 / 0 | 0.0% |
| `deterministic_dep_scheduler` | 540 | 50.0% [45.8%, 54.2%] | 65.0% | 64.6% | 1500 | 0 | 120 | 0 | 0 | 60 | 0 / 0 | 0.0% |
| `info_routed_occ_swarm` | 540 | 85.6% [82.3%, 88.3%] | 100.0% | 95.5% | 0 | 0 | 150 | 0 | 0 | 162 | 180 / 0 | 64.9% |
| `complete_governed_swarm` | 540 | 100.0% [99.3%, 100.0%] | 100.0% | 95.5% | 0 | 0 | 0 | 180 | 0 | 162 | 180 / 0 | 64.9% |

## 4. Amdahl Serial Commit-Barrier Decomposition (Sequential vs. 8-Worker Swarm)

| Regime | Baseline | Wall-Clock ms | Worker OCCT ms | Serial Validation ms | Repair ms | Coord / Residual ms | Prio-1 Dir Sat | All Dir Sat |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `independent` | `sequential_single_agent` (1w) | 554.6 | 467.8 | 40.1 | 0.0 | 46.7 | 100.0% | 100.0% |
| `independent` | `info_routed_occ_swarm` (8w) | 215.6 | 130.7 | 38.6 | 0.0 | 46.4 | 100.0% | 100.0% |
| `independent` | `complete_governed_swarm` (8w) | 218.8 | 130.2 | 38.9 | 0.0 | 49.7 | 100.0% | 100.0% |
| `sparse_coupling` | `sequential_single_agent` (1w) | 554.1 | 467.0 | 39.9 | 0.0 | 47.3 | 100.0% | 100.0% |
| `sparse_coupling` | `info_routed_occ_swarm` (8w) | 191.1 | 104.4 | 38.7 | 0.0 | 48.0 | 100.0% | 100.0% |
| `sparse_coupling` | `complete_governed_swarm` (8w) | 207.1 | 117.5 | 39.3 | 0.0 | 50.3 | 100.0% | 100.0% |
| `moderate_coupling` | `sequential_single_agent` (1w) | 538.5 | 452.7 | 38.4 | 0.0 | 47.4 | 100.0% | 100.0% |
| `moderate_coupling` | `info_routed_occ_swarm` (8w) | 205.4 | 116.3 | 39.1 | 0.0 | 50.0 | 100.0% | 100.0% |
| `moderate_coupling` | `complete_governed_swarm` (8w) | 204.8 | 115.3 | 37.7 | 0.0 | 51.8 | 100.0% | 100.0% |
| `dense_coupling` | `sequential_single_agent` (1w) | 540.3 | 450.4 | 39.6 | 0.0 | 50.3 | 100.0% | 86.9% |
| `dense_coupling` | `info_routed_occ_swarm` (8w) | 353.5 | 122.7 | 81.1 | 155.6 | 1.7 | 100.0% | 86.9% |
| `dense_coupling` | `complete_governed_swarm` (8w) | 351.3 | 123.6 | 76.8 | 154.0 | 2.1 | 100.0% | 86.9% |
| `conflicting_requests` | `sequential_single_agent` (1w) | 631.3 | 456.7 | 90.2 | 94.0 | 0.4 | 100.0% | 86.2% |
| `conflicting_requests` | `info_routed_occ_swarm` (8w) | 297.5 | 125.8 | 87.8 | 91.3 | 1.1 | 100.0% | 86.2% |
| `conflicting_requests` | `complete_governed_swarm` (8w) | 299.0 | 123.1 | 89.1 | 93.0 | 0.9 | 100.0% | 86.2% |
| `fault_and_stale` | `sequential_single_agent` (1w) | 1284.4 | 1190.0 | 39.6 | 0.0 | 54.7 | 100.0% | 100.0% |
| `fault_and_stale` | `info_routed_occ_swarm` (8w) | 477.9 | 261.6 | 127.5 | 86.2 | 5.2 | 100.0% | 100.0% |
| `fault_and_stale` | `complete_governed_swarm` (8w) | 406.5 | 256.4 | 85.5 | 0.0 | 64.6 | 100.0% | 100.0% |

## 5. Conflict-Cluster Sizing Diagnostic: Curated Localized vs. Uncurated Graph (8 Workers)

| Family | Graph Mode | Density | Mean Cluster `|S|/|V|` | Rework % | Speedup vs Seq | Success Rate | Prio-1 Dir Sat | All Dir Sat | Viol / Interf |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ev_battery_pack` | `curated_localized` | 0.250 | 6.0/16 (37.5%) | 37.5% | 1.99x | 100.0% | 100.0% | 90.0% | 0 / 0 |
| `ev_battery_pack` | `uncurated_moderate_graph` | 0.350 | 16.0/16 (100.0%) | 100.0% | 1.76x | 100.0% | 100.0% | 90.0% | 0 / 0 |
| `robotic_gantry` | `curated_localized` | 0.212 | 2.0/12 (16.7%) | 16.7% | 1.79x | 100.0% | 100.0% | 87.5% | 0 / 0 |
| `robotic_gantry` | `uncurated_moderate_graph` | 0.333 | 2.0/12 (16.7%) | 16.7% | 1.98x | 100.0% | 100.0% | 87.5% | 0 / 0 |
| `avionics_rack` | `curated_localized` | 0.222 | 2.0/10 (20.0%) | 20.0% | 1.89x | 100.0% | 100.0% | 81.2% | 0 / 0 |
| `avionics_rack` | `uncurated_moderate_graph` | 0.356 | 7.0/10 (70.0%) | 70.0% | 2.02x | 100.0% | 100.0% | 81.2% | 0 / 0 |

## 6. Data-Bound Findings & Methodology Disclosures

1. **Measured Parallel Scaling & Directive Satisfaction (`complete_governed_swarm` at 8 workers)**: Mean paired speedups vs. `sequential_single_agent` are **2.57x** (`independent`), **2.75x** (`sparse_coupling`, density `0.145`), **2.64x** (`moderate_coupling`, density `0.346`), **2.09x** (`conflicting_requests`), and **3.22x** (`fault_and_stale`, where symmetric crash+timeout retries penalize the serial baseline). Aggregate directive satisfaction is **100.0%** on priority-1 requirements and **95.5%** across all directives; across all `540` governed runs, measured safety totals were `0` constraint violations, `0` B-Rep interferences, `0` unauthorized commits, `0` lost updates, `0` idempotency failures, and `all_audit_chains_valid=True`, with estimated context reduction vs. simulated full-broadcast of **84.9%–89.6%**.
2. **Dense-Coupling Crossover (`dense_coupling`, density `0.757`)**: With competing fastener-bus directives across a >70% density graph, measured rework rate reaches **100.0%**, compressing 8-worker speedup to **1.53x** (down from **2.57x** on `independent`), with **100.0%** priority-1 satisfaction and **86.9%** overall directive satisfaction.
3. **16-Worker Oversubscription Behavior (`independent`)**: Measured speedup increased further from **2.57x** (8 workers) to **2.76x** (16 workers, wall `201.7ms` vs `218.8ms`), reflecting finer part-level load balance across 10–16 components despite oversubscribing `8` logical CPUs.
4. **Apples-to-Apples AgentGate Governance Ablation (`info_routed_occ_swarm` vs. `complete_governed_swarm`)**: Both ablations execute through the identical `SwarmCoordinator` runtime with `independent_geom_validation=True`. Ablating AgentGate (`info_routed_occ_swarm`) allowed `150` unauthorized modification(s) to commit (similarly, ungoverned `sequential_single_agent` committed `36` unauthorized modification(s)), whereas `complete_governed_swarm` blocked `180` unauthorized attempt(s) fail-closed with `0` unauthorized commits (and `all_audit_chains_valid=True`). Under merge-order replay without OCC, `naive_parallel` suffered `54` measured lost update(s) vs. `0` for governed OCC.

### Methodology Footnotes & Disclosures

- **(a) Full-Assembly Parametric Refresh Scope**: Every task assigns a geometry-modifying directive to all 10–16 components so every part undergoes a real OpenCASCADE B-Rep rebuild. Speedup numbers apply to full-assembly parametric refreshes; narrow engineering change orders touching only 1–2 parts have less parallelizable compute relative to the serial commit barrier.
- **(b) Amdahl Serial Commit-Barrier & Coordination Residual**: At the commit barrier, the parent process deserializes and independently validates every modified B-Rep solid plus pairwise OCCT interference serially (`Serial Validation ms`), which bounds maximum achievable multi-worker speedup (Amdahl's Law). `Coord / Residual ms` is computed as `max(0, wall_clock_ms - occt_rebuild_ms - validation_ms - repair_ms)`, which attributes IPC serialization, ProcessPool dispatch, synchronization, AND any non-overlapped straggler worker compute (load imbalance) to coordination overhead.
- **(c) Est. Context Reduction vs. Full-Broadcast**: Computed by comparing the deterministic BPE-calibrated token count of each worker's MICoSys routed JSON slice against the counterfactual full-assembly JSON broadcast computed by the same router (an analytical context-budget metric, not measured LLM provider billing tokens).
- **(d) Conflict-Cluster Sizing Disclosure**: In the primary `conflicting_requests` regime, equality edges touching the competing cluster are localized to 4–5 components (~25–40% of assembly) to evaluate localized selective repair. Section 5 explicitly reports the uncurated moderate-graph variant (`conflicting_uncurated`) where competing bolt-pitch directives cascade across the full untrimmed fastener graph.
- **(e) Symmetric Adversity & Replay Accounting**: In `fault_and_stale`, `sequential_single_agent` and all parallel baselines receive identical crash, timeout, and unauthorized-edit injections paid in real wall-clock retries. `naive_parallel` lost updates are counted strictly by replaying concurrent writes in merge order against per-parameter committed versions. Every fencing-token and stale-revision rejection submits the worker's real computed non-empty `proposed_edits`.
