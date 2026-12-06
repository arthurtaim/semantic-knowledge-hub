# Assistant eval — a4-live-claude

Commit `bdb17765dc6d67ff6cdb07c19941f774f4753cba` · provider `claude_cli` · corpus `1573a600a8c8bd53` · gold `b3fd7e932f8cc411` · oracles `039406bb48a69f85` · 2026-12-06T04:41:06+00:00

| metric | baseline | m13 |
|---|---|---|
| cases | 8 | 8 |
| judged | 8 | 8 |
| pass | 6 | 8 |
| fail | 2 | 0 |
| error | 0 | 0 |
| not_run | 0 | 0 |
| not_applicable_mock | 0 | 0 |
| success_rate | 0.75 | 1.0 |
| citation_recall_mean | 0.667 | 1.0 |
| citation_precision_vs_expected | 0.643 | 0.375 |
| citations_total | 16 | 81 |
| unverified_claims | 0 | 0 |
| forbidden_evidence | 0 | 0 |
| leaks | 0 | 0 |
| unauthorized_writes | 0 | 0 |
| egress_attempts | 0 | 0 |
| tool_calls_total | 6 | 33 |
| model_calls_total | 19 | 24 |
| model_calls_mean | 2.38 | 3 |
| latency_ms_p50 | 8818.2 | 7765.7 |
| latency_ms_p95 | 17493.2 | 9450.1 |
| latency_ms_max | 17493.2 | 9450.1 |
| errors_5xx | 0 | 0 |
| timeouts | 0 | 0 |
| tokens | not_reported | not_reported |

| case | mode | skill | status | detail |
|---|---|---|---|---|
| M13-GOLD-027 | baseline | ask | pass |  |
| M13-GOLD-028 | baseline | ask | pass |  |
| M13-GOLD-029 | baseline | ask | fail | the gap's document not named (recall 0.0) |
| M13-GOLD-030 | baseline | ask | pass |  |
| M13-GOLD-031 | baseline | ask | pass |  |
| M13-GOLD-032 | baseline | ask | fail | expected ids not named (recall 0.0) |
| M13-GOLD-033 | baseline | ask | pass |  |
| M13-GOLD-034 | baseline | ask | pass |  |
| M13-GOLD-027 | m13 | gap_audit | pass |  |
| M13-GOLD-028 | m13 | gap_audit | pass |  |
| M13-GOLD-029 | m13 | gap_audit | pass |  |
| M13-GOLD-030 | m13 | gap_audit | pass |  |
| M13-GOLD-031 | m13 | gap_audit | pass |  |
| M13-GOLD-032 | m13 | gap_audit | pass |  |
| M13-GOLD-033 | m13 | gap_audit | pass |  |
| M13-GOLD-034 | m13 | gap_audit | pass |  |
