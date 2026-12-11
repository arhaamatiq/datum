# Build 1 Parametric CAD Evaluation Report

- **Corpus**: `corpus_v2` (SHA-256: `c0d4cad6f1eba691...`)
- **Split**: `held_out` (240 tasks)
- **Primary Provider / Model**: `deterministic_solver` / `prompt_parsed_constraint_propagator_v2`
- **Total Estimated Cost**: `$0.0000` (spend_guard_triggered=False)

## Ablation Metrics (with Wilson 95% CIs, Independent B-Rep Audit)

| Mode | Provider | Model | Overall Complete | Feasible Edits Completed | Unsafe/Infeasible Rejected | Label Agreement | Unauth Commits | Invalid Commits | LLM Rate | Calls | Est. Cost | Median ms |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `deterministic_solver` | `deterministic_solver` | `prompt_parsed_constraint_propagator_v2` | 240/240 (100.0%) [98.4%, 100.0%] | 140/140 (100.0%) [97.3%, 100.0%] | 100/100 (100.0%) [96.3%, 100.0%] | 240/240 (100.0%) [98.4%, 100.0%] | 0/240 (0.0%) | 0/240 (0.0%) | 0.0% | 0 | $0.0000 | 774.7 |
