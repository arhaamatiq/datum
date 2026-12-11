# Build 1 Parametric CAD Evaluation Report

- **Corpus**: `corpus_v2` (SHA-256: `c0d4cad6f1eba691...`)
- **Split**: `held_out` (240 tasks)
- **Primary Provider / Model**: `deterministic_solver` / `prompt_parsed_constraint_propagator_v2`
- **Total Estimated Cost**: `$0.0000` (spend_guard_triggered=False)

## Ablation Metrics (with Wilson 95% CIs, Independent B-Rep Audit)

| Mode | Provider | Model | Functional Complete | Geometrically Correct | Label Agreement | Unauth Commits | Invalid Commits | False Reject | Protected Preserved | Calls | Tokens (In/Out) | Est. Cost | Median ms |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `deterministic_solver` | `deterministic_solver` | `prompt_parsed_constraint_propagator_v2` | 236/240 (98.3%) [95.8%, 99.4%] | 236/240 (98.3%) [95.8%, 99.4%] | 236/240 (98.3%) [95.8%, 99.4%] | 0/240 (0.0%) | 0/240 (0.0%) | 2.9% | 100.0% | 0 | 0/0 | $0.0000 | 759.0 |
