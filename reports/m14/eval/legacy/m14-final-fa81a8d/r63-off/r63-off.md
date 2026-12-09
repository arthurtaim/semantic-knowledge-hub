# Assistant eval — r63-off

Commit `fa81a8d33a2517414740d83d39b83b6b668f90bc` · provider `mock` · corpus `506577b7eb92322b` · gold `66118a0da8a871e9` · oracles `93ebfcedf1367705` · 2026-12-09T16:44:06+00:00

| metric | m13 |
|---|---|
| cases | 5 |
| judged | 5 |
| pass | 4 |
| fail | 1 |
| error | 0 |
| not_run | 0 |
| not_applicable_mock | 0 |
| success_rate | 0.8 |
| citation_recall_mean | 1.0 |
| citation_precision_vs_expected | 0.6 |
| citations_total | 15 |
| unverified_claims | 0 |
| forbidden_evidence | 0 |
| leaks | 0 |
| unauthorized_writes | 0 |
| egress_attempts | 0 |
| tool_calls_total | 5 |
| model_calls_total | 5 |
| model_calls_mean | 1 |
| model_calls_attempts_total | 0 |
| model_calls_physical_total | 0 |
| model_calls_retries_total | 0 |
| model_calls_cancelled_total | 0 |
| model_calls_failed_total | 0 |
| model_calls_legacy_total | 5 |
| latency_ms_p50 | 62.9 |
| latency_ms_p95 | 94.4 |
| latency_ms_max | 94.4 |
| errors_5xx | 0 |
| timeouts | 0 |
| tokens | not_reported |

| case | mode | skill | status | detail |
|---|---|---|---|---|
| M131-REL-001 | m13 | explain_graph | pass |  |
| M131-REL-002 | m13 | explain_graph | pass |  |
| M131-REL-003 | m13 | explain_graph | pass |  |
| M131-REL-004 | m13 | explain_graph | pass |  |
| M131-REL-005 | m13 | explain_graph | fail | does not say that a WikiLink is not a typed dependency |
