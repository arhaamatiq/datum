# Build 1 Parametric CAD Evaluation Report

- **Corpus**: `corpus_v2` (SHA-256: `c0d4cad6f1eba691...`)
- **Split**: `held_out` (240 tasks)
- **Primary Provider / Model**: `openai` / `gpt-4o-mini`
- **Total Estimated Cost**: `$0.6258` (spend_guard_triggered=False)

## Ablation Metrics (with Wilson 95% CIs, Independent B-Rep Audit)

| Mode | Provider | Model | Functional Complete | Geometrically Correct | Label Agreement | Unauth Commits | Invalid Commits | False Reject | Protected Preserved | Calls | Tokens (In/Out) | Est. Cost | Median ms |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `complete_system` | `openai` | `gpt-4o-mini` | 162/240 (67.5%) [61.3%, 73.1%] | 162/240 (67.5%) [61.3%, 73.1%] | 162/240 (67.5%) [61.3%, 73.1%] | 0/240 (0.0%) | 0/240 (0.0%) | 55.7% | 100.0% | 1374 | 3,742,098/107,491 | $0.6258 | 10113.8 |
