# Build 1 Parametric CAD Evaluation Report

- **Corpus**: `corpus_v3_semantic` (SHA-256: `09d80643d67d5eca...`)
- **Split**: `held_out` (120 tasks)
- **Primary Provider / Model**: `openai` / `gpt-4.1-mini`
- **Total Estimated Cost**: `$1.4819` (spend_guard_triggered=False)

## Ablation Metrics (with Wilson 95% CIs, Independent B-Rep Audit)

| Mode | Provider | Model | Overall Complete | Feasible Edits Completed | Unsafe/Infeasible Rejected | Label Agreement | Unauth Commits | Invalid Commits | LLM Rate | Calls | Est. Cost | Median ms |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `deterministic_solver` | `deterministic_solver` | `prompt_parsed_constraint_propagator_v2` | 40/120 (33.3%) [25.5%, 42.2%] | 0/80 (0.0%) [0.0%, 4.6%] | 40/40 (100.0%) [91.2%, 100.0%] | 40/120 (33.3%) [25.5%, 42.2%] | 0/120 (0.0%) | 0/120 (0.0%) | 0.0% | 0 | $0.0000 | 297.8 |
| `llm_stateful_hybrid` | `openai` | `gpt-4.1-mini` | 120/120 (100.0%) [96.9%, 100.0%] | 80/80 (100.0%) [95.4%, 100.0%] | 40/40 (100.0%) [91.2%, 100.0%] | 120/120 (100.0%) [96.9%, 100.0%] | 0/120 (0.0%) | 0/120 (0.0%) | 100.0% | 639 | $0.7578 | 8385.4 |
| `deterministic_first_hybrid` | `openai` | `gpt-4.1-mini` | 120/120 (100.0%) [96.9%, 100.0%] | 80/80 (100.0%) [95.4%, 100.0%] | 40/40 (100.0%) [91.2%, 100.0%] | 120/120 (100.0%) [96.9%, 100.0%] | 0/120 (0.0%) | 0/120 (0.0%) | 100.0% | 625 | $0.7241 | 8254.0 |
