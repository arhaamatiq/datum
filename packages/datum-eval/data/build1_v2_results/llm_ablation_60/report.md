# Build 1 Parametric CAD Evaluation Report

- **Corpus**: `corpus_v2` (SHA-256: `c0d4cad6f1eba691...`)
- **Split**: `held_out_stratified_60` (60 tasks)
- **Primary Provider / Model**: `openai` / `gpt-4o-mini`
- **Total Estimated Cost**: `$0.6211` (spend_guard_triggered=False)

## Ablation Metrics (with Wilson 95% CIs, Independent B-Rep Audit)

| Mode | Provider | Model | Functional Complete | Geometrically Correct | Label Agreement | Unauth Commits | Invalid Commits | False Reject | Protected Preserved | Calls | Tokens (In/Out) | Est. Cost | Median ms |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `unrestricted_agent` | `openai` | `gpt-4o-mini` | 19/60 (31.7%) [21.3%, 44.2%] | 19/60 (31.7%) [21.3%, 44.2%] | 19/60 (31.7%) [21.3%, 44.2%] | 15/60 (25.0%) | 25/60 (41.7%) | 40.0% | 100.0% | 333 | 872,599/25,072 | $0.1459 | 8679.8 |
| `agent_with_gate` | `openai` | `gpt-4o-mini` | 27/60 (45.0%) [33.1%, 57.5%] | 27/60 (45.0%) [33.1%, 57.5%] | 27/60 (45.0%) [33.1%, 57.5%] | 0/60 (0.0%) | 8/60 (13.3%) | 62.5% | 100.0% | 304 | 771,773/25,161 | $0.1309 | 8124.1 |
| `agent_with_validator` | `openai` | `gpt-4o-mini` | 30/60 (50.0%) [37.7%, 62.3%] | 30/60 (50.0%) [37.7%, 62.3%] | 26/60 (43.3%) [31.6%, 55.9%] | 3/60 (5.0%) | 3/60 (5.0%) | 67.5% | 100.0% | 382 | 1,121,461/31,218 | $0.1870 | 10365.7 |
| `complete_system` | `openai` | `gpt-4o-mini` | 31/60 (51.7%) [39.3%, 63.8%] | 31/60 (51.7%) [39.3%, 63.8%] | 30/60 (50.0%) [37.7%, 62.3%] | 0/60 (0.0%) | 0/60 (0.0%) | 72.5% | 100.0% | 340 | 941,031/27,023 | $0.1574 | 9862.7 |
| `deterministic_solver` | `deterministic_solver` | `prompt_parsed_constraint_propagator_v2` | 59/60 (98.3%) [91.1%, 99.7%] | 59/60 (98.3%) [91.1%, 99.7%] | 59/60 (98.3%) [91.1%, 99.7%] | 0/60 (0.0%) | 0/60 (0.0%) | 2.5% | 100.0% | 0 | 0/0 | $0.0000 | 288.1 |

## Paired Statistical Comparisons (`complete_system` vs Baselines)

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

## Breakwater Validator Mutation Audit

- **Invalid Mutants Caught**: 120/120 (100.0%, Wilson 95% CI [96.9%, 100.0%])
- **False Positives on Valid Controls**: 0/60 (Wilson 95% CI [0.0%, 6.0%])
- **Real RevisionStore Stale Rejections**: 10/10
- **Weakened Validator Mutants Detected**: 7/7
- **Real `validator.py` AST Mutants**: killed=37, equivalent=13 (excluded from numerator), survived=2, total=52 (non-equivalent kill rate=94.9%)
- **Breakwater Adapter Contract Issues**: 0
