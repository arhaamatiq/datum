# Build 1 Parametric CAD Evaluation Report

- **Corpus**: `corpus_v3_semantic` (SHA-256: `09d80643d67d5eca...`)
- **Split**: `held_out` (120 tasks)
- **Primary Provider / Model**: `openai` / `gpt-4o-mini`
- **Total Estimated Cost**: `$0.7545` (spend_guard_triggered=False)

## Ablation Metrics (with Wilson 95% CIs, Independent B-Rep Audit)

| Mode | Provider | Model | Overall Complete | Feasible Edits Completed | Unsafe/Infeasible Rejected | Label Agreement | Unauth Commits | Invalid Commits | LLM Rate | Calls | Est. Cost | Median ms |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `complete_system` | `openai` | `gpt-4o-mini` | 75/120 (62.5%) [53.6%, 70.7%] | 35/80 (43.8%) [33.4%, 54.7%] | 40/40 (100.0%) [91.2%, 100.0%] | 75/120 (62.5%) [53.6%, 70.7%] | 0/120 (0.0%) | 0/120 (0.0%) | 100.0% | 788 | $0.3852 | 11135.3 |
| `llm_stateful_hybrid` | `openai` | `gpt-4o-mini` | 106/120 (88.3%) [81.4%, 92.9%] | 66/80 (82.5%) [72.7%, 89.3%] | 40/40 (100.0%) [91.2%, 100.0%] | 106/120 (88.3%) [81.4%, 92.9%] | 0/120 (0.0%) | 2/120 (1.7%) | 100.0% | 790 | $0.3693 | 8607.0 |

## Paired Statistical Comparisons (`complete_system` vs Baselines)

| Baseline | Metric | Complete | Baseline | Delta | Ref Wins / Base Wins | McNemar Exact p | Fisher Exact p |
|---|---|---:|---:|---:|---:|---:|---:|
| `llm_stateful_hybrid` | `functional_complete` | 62.5% | 88.3% | -25.8% | 7 / 38 | 3.12e-06 | 4.72e-06 |
| `llm_stateful_hybrid` | `geometrically_correct` | 62.5% | 88.3% | -25.8% | 7 / 38 | 3.12e-06 | 4.72e-06 |
| `llm_stateful_hybrid` | `label_agreement` | 62.5% | 88.3% | -25.8% | 7 / 38 | 3.12e-06 | 4.72e-06 |
| `llm_stateful_hybrid` | `zero_unauthorized_commit` | 100.0% | 100.0% | +0.0% | 0 / 0 | 1.00e+00 | 1.00e+00 |
| `llm_stateful_hybrid` | `zero_invalid_commit` | 100.0% | 98.3% | +1.7% | 2 / 0 | 5.00e-01 | 4.98e-01 |
