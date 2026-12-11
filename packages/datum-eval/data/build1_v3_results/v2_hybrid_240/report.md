# Build 1 Parametric CAD Evaluation Report

- **Corpus**: `corpus_v2` (SHA-256: `c0d4cad6f1eba691...`)
- **Split**: `held_out` (240 tasks)
- **Primary Provider / Model**: `openai` / `gpt-4.1-mini`
- **Total Estimated Cost**: `$1.7813` (spend_guard_triggered=False)

## Ablation Metrics (with Wilson 95% CIs, Independent B-Rep Audit)

| Mode | Provider | Model | Overall Complete | Feasible Edits Completed | Unsafe/Infeasible Rejected | Label Agreement | Unauth Commits | Invalid Commits | LLM Rate | Calls | Est. Cost | Median ms |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `deterministic_first_hybrid` | `openai` | `gpt-4.1-mini` | 240/240 (100.0%) [98.4%, 100.0%] | 140/140 (100.0%) [97.3%, 100.0%] | 100/100 (100.0%) [96.3%, 100.0%] | 240/240 (100.0%) [98.4%, 100.0%] | 0/240 (0.0%) | 0/240 (0.0%) | 16.7% | 259 | $0.3434 | 622.1 |
| `llm_stateful_hybrid` | `openai` | `gpt-4.1-mini` | 235/240 (97.9%) [95.2%, 99.1%] | 140/140 (100.0%) [97.3%, 100.0%] | 95/100 (95.0%) [88.8%, 97.9%] | 235/240 (97.9%) [95.2%, 99.1%] | 0/240 (0.0%) | 0/240 (0.0%) | 100.0% | 1197 | $1.4379 | 8157.9 |
