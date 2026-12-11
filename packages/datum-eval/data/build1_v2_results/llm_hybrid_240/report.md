# Build 1 Parametric CAD Evaluation Report

- **Corpus**: `corpus_v2` (SHA-256: `c0d4cad6f1eba691...`)
- **Split**: `held_out` (240 tasks)
- **Primary Provider / Model**: `openai` / `gpt-4o-mini`
- **Total Estimated Cost**: `$0.6583` (spend_guard_triggered=False)

## Ablation Metrics (with Wilson 95% CIs, Independent B-Rep Audit)

| Mode | Provider | Model | Functional Complete | Geometrically Correct | Label Agreement | Unauth Commits | Invalid Commits | False Reject | Protected Preserved | Calls | Tokens (In/Out) | Est. Cost | Median ms |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `complete_system_hybrid` | `openai` | `gpt-4o-mini` | 193/240 (80.4%) [74.9%, 84.9%] | 193/240 (80.4%) [74.9%, 84.9%] | 193/240 (80.4%) [74.9%, 84.9%] | 0/240 (0.0%) | 0/240 (0.0%) | 33.6% | 100.0% | 1531 | 4,100,717/71,985 | $0.6583 | 8606.0 |
