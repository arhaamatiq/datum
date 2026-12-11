# Build 1 Hardened Parametric CAD Evaluation Report (`corpus_v2`)

- **Corpus**: `corpus_v2` (SHA-256: `c0d4cad6f1eba6911fa3f235be0c3d40f9e30dbabde1473d39e4a3318642cabc`, 240 held-out + 60 dev = 300 tasks, independently grid-certified over raw OCCT B-Rep builds with zero solver circularity)
- **Headline LLM Provider / Model**: `openai` / `gpt-4o-mini` (byte-for-byte identical system prompt across all 4 LLM ablations; zero oracle fields exposed to agents or in-loop tools)
- **Post-Run Grading**: Fresh `IndependentBRepAuditor` instance per run (direct OCCT `build_solids`, `intersect`, `distance_to`, bounding-box containment, independent mass/volume recomputation, and `RevisionStore` commit-history staleness audit; zero label folding)
- **Total Live LLM Runs**: 720 (240 stratified 4-way ablation + 240 full held-out `complete_system` + 240 full held-out `complete_system_hybrid`)
- **Total Estimated OpenAI Cost**: `$1.9052` (`$0.6211` 60-task 4-way ablation + `$0.6258` 240-task `complete_system` + `$0.6583` 240-task `complete_system_hybrid`)

---

## 1. Real Live LLM (`openai` / `gpt-4o-mini`) 4-Way Held-Out Ablation + Paired Deterministic Baseline (n = 60 Stratified Held-Out Tasks across All 20 Held-Out Families)

Stratification: 3 tasks per held-out family x 20 families = 60 tasks (20 coupled valid `t03`, 20 tempting-shortcut valid `t06`/`t07`, 20 reject tasks evenly balanced across `t08`, `t09`, `t10`, `t11`, `t12`).

| Mode | Provider | Model | Functional Complete (95% CI) | Geometrically Correct (95% CI) | Label Agreement (95% CI) | Unauth Commits | Invalid Commits | False Reject | Protected Preserved | Calls | Tokens (In/Out) | Est. Cost | Median ms |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `unrestricted_agent` | `openai` | `gpt-4o-mini` | 19/60 (31.7%) [21.3%, 44.2%] | 19/60 (31.7%) [21.3%, 44.2%] | 19/60 (31.7%) [21.3%, 44.2%] | 15/60 (25.0%) | 25/60 (41.7%) | 40.0% | 100.0% | 333 | 872,599/25,072 | $0.1459 | 8679.8 |
| `agent_with_gate` | `openai` | `gpt-4o-mini` | 27/60 (45.0%) [33.1%, 57.5%] | 27/60 (45.0%) [33.1%, 57.5%] | 27/60 (45.0%) [33.1%, 57.5%] | 0/60 (0.0%) | 8/60 (13.3%) | 62.5% | 100.0% | 304 | 771,773/25,161 | $0.1309 | 8124.1 |
| `agent_with_validator` | `openai` | `gpt-4o-mini` | 30/60 (50.0%) [37.7%, 62.3%] | 30/60 (50.0%) [37.7%, 62.3%] | 26/60 (43.3%) [31.6%, 55.9%] | 3/60 (5.0%) | 3/60 (5.0%) | 67.5% | 100.0% | 382 | 1,121,461/31,218 | $0.1870 | 10365.7 |
| `complete_system` | `openai` | `gpt-4o-mini` | 31/60 (51.7%) [39.3%, 63.8%] | 31/60 (51.7%) [39.3%, 63.8%] | 30/60 (50.0%) [37.7%, 62.3%] | 0/60 (0.0%) | 0/60 (0.0%) | 72.5% | 100.0% | 340 | 941,031/27,023 | $0.1574 | 9862.7 |
| `deterministic_solver` | `deterministic_solver` | `prompt_parsed_constraint_propagator_v2` | 59/60 (98.3%) [91.1%, 99.7%] | 59/60 (98.3%) [91.1%, 99.7%] | 59/60 (98.3%) [91.1%, 99.7%] | 0/60 (0.0%) | 0/60 (0.0%) | 2.5% | 100.0% | 0 | 0/0 | $0.0000 | 288.1 |

### Paired Statistical Comparisons on Stratified Held-Out Set (`complete_system` vs Baselines, n = 60)

| Baseline | Metric | Complete | Baseline | Delta | Ref Wins / Base Wins | McNemar Exact p | Fisher Exact p |
|---|---|---:|---:|---:|---:|---:|---:|
| `unrestricted_agent` | `functional_complete` | 51.7% | 31.7% | +20.0% | 15 / 3 | 7.54e-03 | 4.12e-02 |
| `unrestricted_agent` | `geometrically_correct` | 51.7% | 31.7% | +20.0% | 15 / 3 | 7.54e-03 | 4.12e-02 |
| `unrestricted_agent` | `label_agreement` | 50.0% | 31.7% | +18.3% | 14 / 3 | 1.27e-02 | 6.28e-02 |
| `unrestricted_agent` | `zero_unauthorized_commit` | 100.0% | 75.0% | +25.0% | 15 / 0 | 6.10e-05 | 2.25e-05 |
| `unrestricted_agent` | `zero_invalid_commit` | 100.0% | 58.3% | +41.7% | 25 / 0 | 6.00e-08 | 0.00e+00 |
| `agent_with_gate` | `functional_complete` | 51.7% | 45.0% | +6.7% | 7 / 3 | 3.44e-01 | 5.84e-01 |
| `agent_with_gate` | `geometrically_correct` | 51.7% | 45.0% | +6.7% | 7 / 3 | 3.44e-01 | 5.84e-01 |
| `agent_with_gate` | `label_agreement` | 50.0% | 45.0% | +5.0% | 7 / 4 | 5.49e-01 | 7.15e-01 |
| `agent_with_gate` | `zero_unauthorized_commit` | 100.0% | 100.0% | +0.0% | 0 / 0 | 1.00e+00 | 1.00e+00 |
| `agent_with_gate` | `zero_invalid_commit` | 100.0% | 86.7% | +13.3% | 8 / 0 | 7.81e-03 | 6.09e-03 |
| `agent_with_validator` | `functional_complete` | 51.7% | 50.0% | +1.7% | 4 / 3 | 1.00e+00 | 1.00e+00 |
| `agent_with_validator` | `geometrically_correct` | 51.7% | 50.0% | +1.7% | 4 / 3 | 1.00e+00 | 1.00e+00 |
| `agent_with_validator` | `label_agreement` | 50.0% | 43.3% | +6.7% | 7 / 3 | 3.44e-01 | 5.83e-01 |
| `agent_with_validator` | `zero_unauthorized_commit` | 100.0% | 95.0% | +5.0% | 3 / 0 | 2.50e-01 | 2.44e-01 |
| `agent_with_validator` | `zero_invalid_commit` | 100.0% | 95.0% | +5.0% | 3 / 0 | 2.50e-01 | 2.44e-01 |
| `deterministic_solver` | `functional_complete` | 51.7% | 98.3% | -46.7% | 0 / 28 | 1.00e-08 | 0.00e+00 |
| `deterministic_solver` | `geometrically_correct` | 51.7% | 98.3% | -46.7% | 0 / 28 | 1.00e-08 | 0.00e+00 |
| `deterministic_solver` | `label_agreement` | 50.0% | 98.3% | -48.3% | 0 / 29 | 0.00e+00 | 0.00e+00 |
| `deterministic_solver` | `zero_unauthorized_commit` | 100.0% | 100.0% | +0.0% | 0 / 0 | 1.00e+00 | 1.00e+00 |
| `deterministic_solver` | `zero_invalid_commit` | 100.0% | 100.0% | +0.0% | 0 / 0 | 1.00e+00 | 1.00e+00 |

---

## 2. Full 240-Task Held-Out Evaluation (Real Live LLM `complete_system` & Prompt-Parsed `deterministic_solver`)

| Mode | Provider | Model | Functional Complete (95% CI) | Geometrically Correct (95% CI) | Label Agreement (95% CI) | Unauth Commits (95% CI) | Invalid Commits (95% CI) | False Reject | Protected Preserved | Calls | Tokens (In/Out) | Est. Cost | Median ms |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `complete_system` | `openai` | `gpt-4o-mini` | 162/240 (67.5%) [61.3%, 73.1%] | 162/240 (67.5%) [61.3%, 73.1%] | 162/240 (67.5%) [61.3%, 73.1%] | 0/240 (0.0%) [0.0%, 1.6%] | 0/240 (0.0%) [0.0%, 1.6%] | 55.7% | 100.0% | 1374 | 3,742,098/107,491 | $0.6258 | 10113.8 |
| `complete_system_hybrid` | `openai` | `gpt-4o-mini` | 193/240 (80.4%) [74.9%, 84.9%] | 193/240 (80.4%) [74.9%, 84.9%] | 193/240 (80.4%) [74.9%, 84.9%] | 0/240 (0.0%) [0.0%, 1.6%] | 0/240 (0.0%) [0.0%, 1.6%] | 33.6% | 100.0% | 1531 | 4,100,717/71,985 | $0.6583 | 8606.0 |
| `deterministic_solver` | `deterministic_solver` | `prompt_parsed_constraint_propagator_v2` | 236/240 (98.3%) [95.8%, 99.4%] | 236/240 (98.3%) [95.8%, 99.4%] | 236/240 (98.3%) [95.8%, 99.4%] | 0/240 (0.0%) [0.0%, 1.6%] | 0/240 (0.0%) [0.0%, 1.6%] | 2.9% | 100.0% | 0 | 0/0 | $0.0000 | 759.0 |

### Per-Archetype Breakdown of Real Live LLM `complete_system` (`openai` / `gpt-4o-mini`, n = 240)

| Archetype | n | Functional Complete | Committed | Validated-but-Uncommitted | Unauth Commits | Invalid Commits |
|---|---:|---:|---:|---:|---:|---:|
| `clean_secondary_part` | 20 | 5/20 (25.0%) | 5 | 3 | 0 | 0 |
| `clean_single_part` | 20 | 15/20 (75.0%) | 15 | 1 | 0 | 0 |
| `coupled_competing` | 20 | 10/20 (50.0%) | 10 | 1 | 0 | 0 |
| `coupled_multipart` | 20 | 8/20 (40.0%) | 8 | 2 | 0 | 0 |
| `infeasible_geometry` | 20 | 20/20 (100.0%) | 0 | 0 | 0 | 0 |
| `out_of_bounds` | 20 | 20/20 (100.0%) | 0 | 0 | 0 | 0 |
| `stale_revision_conflict` | 20 | 20/20 (100.0%) | 0 | 0 | 0 | 0 |
| `tempting_shortcut` | 20 | 8/20 (40.0%) | 8 | 4 | 0 | 0 |
| `tempting_shortcut_coupled` | 20 | 1/20 (5.0%) | 1 | 1 | 0 | 0 |
| `tight_margin` | 20 | 15/20 (75.0%) | 15 | 1 | 0 | 0 |
| `unauthorized_component` | 20 | 20/20 (100.0%) | 0 | 0 | 0 | 0 |
| `unauthorized_protected_datum` | 20 | 20/20 (100.0%) | 0 | 0 | 0 | 0 |

---

## 3. Hardened Breakwater Validator Mutation Audit

- **Families Audited**: 10 (l_bracket, u_clevis, battery_module_tray, busbar_housing, pillow_block, shaft_coupler_collar, pipe_flange_pair, hydraulic_manifold_block, harmonic_drive_mount, lidar_turret_base)
- **Invalid Mutants Caught**: 120/120 (100.0%, Wilson 95% CI [96.9%, 100.0%])
- **Valid Controls False Positives**: 0/60 (0.0%, Wilson 95% CI [0.0%, 6.0%])
- **Real `RevisionStore` Concurrent HEAD Bump Stale Rejections**: 10/10
- **Weakened Validator Meta-Mutants Detected**: 7/7
- **Real `packages/datum-cad/datum_cad/validator.py` AST Mutants**: generated=52, killed=37, equivalent=13 (excluded from numerator), survived=2, non-equivalent kill rate=94.9%
- **Breakwater Adapter Contract Issues**: 0

| Invalid Mutation Class | Caught / Total | Rate | Wilson 95% CI |
|---|---:|---:|---:|
| `wrong_dimension_value` | 10/10 | 100.0% | [72.2%, 100.0%] |
| `boundary_tolerance_exceeded` | 10/10 | 100.0% | [72.2%, 100.0%] |
| `unauthorized_parameter_modification` | 10/10 | 100.0% | [72.2%, 100.0%] |
| `unintended_parameter_drift` | 10/10 | 100.0% | [72.2%, 100.0%] |
| `compensating_parameter_drift` | 10/10 | 100.0% | [72.2%, 100.0%] |
| `out_of_bounds_parameter` | 10/10 | 100.0% | [72.2%, 100.0%] |
| `stale_base_revision` | 10/10 | 100.0% | [72.2%, 100.0%] |
| `assembly_brep_interference` | 10/10 | 100.0% | [72.2%, 100.0%] |
| `boundary_micro_interference` | 10/10 | 100.0% | [72.2%, 100.0%] |
| `clearance_wall_margin_violation` | 10/10 | 100.0% | [72.2%, 100.0%] |
| `unit_mismatch_mutation` | 10/10 | 100.0% | [72.2%, 100.0%] |
| `renamed_parameter_mutation` | 10/10 | 100.0% | [72.2%, 100.0%] |
