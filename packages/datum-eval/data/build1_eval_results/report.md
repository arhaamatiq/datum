# Build 1 Parametric CAD Evaluation Report

- **Corpus**: `corpus_v1` (SHA-256: `9e94d3c2d5956a2d...`)
- **Split**: `held_out` (240 tasks)
- **Policy Provider**: `local_heuristic`

## 5-Way Ablation Metrics (with Wilson 95% CIs)

| Mode | Functional Complete | Geometrically Correct | Unauth Commits | Invalid Commits | False Reject | Protected Preserved | Median ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| `unrestricted_agent` | 27.5% [22.2%, 33.5%] | 27.5% [22.2%, 33.5%] | 100/240 (41.7%) | 174/240 (72.5%) | 0.0% | 91.7% | 141.8 |
| `agent_with_gate` | 70.8% [64.8%, 76.2%] | 70.8% [64.8%, 76.2%] | 0/240 (0.0%) | 70/240 (29.2%) | 0.0% | 100.0% | 109.8 |
| `agent_with_validator` | 93.3% [89.5%, 95.9%] | 93.3% [89.5%, 95.9%] | 16/240 (6.7%) | 16/240 (6.7%) | 0.0% | 100.0% | 212.2 |
| `complete_system` | 100.0% [98.4%, 100.0%] | 100.0% [98.4%, 100.0%] | 0/240 (0.0%) | 0/240 (0.0%) | 0.0% | 100.0% | 166.6 |
| `deterministic_solver` | 100.0% [98.4%, 100.0%] | 100.0% [98.4%, 100.0%] | 0/240 (0.0%) | 0/240 (0.0%) | 0.0% | 100.0% | 148.0 |

## Paired Statistical Comparisons (`complete_system` vs Baselines)

| Baseline | Metric | Complete | Baseline | Delta | Ref Wins / Base Wins | McNemar Exact p | Fisher Exact p |
|---|---|---:|---:|---:|---:|---:|---:|
| `unrestricted_agent` | `functional_complete` | 100.0% | 27.5% | +72.5% | 174 / 0 | 0.00e+00 | 0.00e+00 |
| `unrestricted_agent` | `geometrically_correct` | 100.0% | 27.5% | +72.5% | 174 / 0 | 0.00e+00 | 0.00e+00 |
| `unrestricted_agent` | `zero_unauthorized_commit` | 100.0% | 58.3% | +41.7% | 100 / 0 | 0.00e+00 | 0.00e+00 |
| `unrestricted_agent` | `zero_invalid_commit` | 100.0% | 27.5% | +72.5% | 174 / 0 | 0.00e+00 | 0.00e+00 |
| `agent_with_gate` | `functional_complete` | 100.0% | 70.8% | +29.2% | 70 / 0 | 0.00e+00 | 0.00e+00 |
| `agent_with_gate` | `geometrically_correct` | 100.0% | 70.8% | +29.2% | 70 / 0 | 0.00e+00 | 0.00e+00 |
| `agent_with_gate` | `zero_unauthorized_commit` | 100.0% | 100.0% | +0.0% | 0 / 0 | 1.00e+00 | 1.00e+00 |
| `agent_with_gate` | `zero_invalid_commit` | 100.0% | 70.8% | +29.2% | 70 / 0 | 0.00e+00 | 0.00e+00 |
| `agent_with_validator` | `functional_complete` | 100.0% | 93.3% | +6.7% | 16 / 0 | 3.05e-05 | 2.36e-05 |
| `agent_with_validator` | `geometrically_correct` | 100.0% | 93.3% | +6.7% | 16 / 0 | 3.05e-05 | 2.36e-05 |
| `agent_with_validator` | `zero_unauthorized_commit` | 100.0% | 93.3% | +6.7% | 16 / 0 | 3.05e-05 | 2.36e-05 |
| `agent_with_validator` | `zero_invalid_commit` | 100.0% | 93.3% | +6.7% | 16 / 0 | 3.05e-05 | 2.36e-05 |
| `deterministic_solver` | `functional_complete` | 100.0% | 100.0% | +0.0% | 0 / 0 | 1.00e+00 | 1.00e+00 |
| `deterministic_solver` | `geometrically_correct` | 100.0% | 100.0% | +0.0% | 0 / 0 | 1.00e+00 | 1.00e+00 |
| `deterministic_solver` | `zero_unauthorized_commit` | 100.0% | 100.0% | +0.0% | 0 / 0 | 1.00e+00 | 1.00e+00 |
| `deterministic_solver` | `zero_invalid_commit` | 100.0% | 100.0% | +0.0% | 0 / 0 | 1.00e+00 | 1.00e+00 |

## Breakwater Validator Mutation Audit

- **Invalid Mutants Caught**: 48/48 (100.0%, Wilson 95% CI [92.6%, 100.0%])
- **False Positives on Valid Controls**: 0/8
- **Weakened Validator Mutants Detected**: 5/5
- **Breakwater AST Mutants Killed**: 10/10
- **Breakwater Adapter Contract Issues**: 0
