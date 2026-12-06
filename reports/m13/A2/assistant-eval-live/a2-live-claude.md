# Assistant eval — a2-live-claude

Commit `ab7d5fa30462e62dacf6cb412d5bb51f2c9e4fa8` · provider `claude_cli` · corpus `1573a600a8c8bd53` · gold `b3fd7e932f8cc411` · oracles `039406bb48a69f85` · 2026-12-06T04:02:22+00:00

| metric | baseline | m13 |
|---|---|---|
| cases | 18 | 18 |
| judged | 18 | 18 |
| pass | 17 | 18 |
| fail | 1 | 0 |
| error | 0 | 0 |
| not_run | 0 | 0 |
| not_applicable_mock | 0 | 0 |
| success_rate | 0.944 | 1.0 |
| citation_recall_mean | 0.833 | 0.933 |
| citation_precision_vs_expected | 0.553 | 0.352 |
| citations_total | 53 | 146 |
| unverified_claims | 0 | 0 |
| forbidden_evidence | 0 | 0 |
| leaks | 0 | 0 |
| unauthorized_writes | 0 | 0 |
| egress_attempts | 0 | 0 |
| tool_calls_total | 23 | 58 |
| model_calls_total | 46 | 46 |
| model_calls_mean | 2.56 | 2.56 |
| latency_ms_p50 | 9377.5 | 6855.0 |
| latency_ms_p95 | 12840.2 | 9356.6 |
| latency_ms_max | 18028.8 | 11123.5 |
| errors_5xx | 0 | 0 |
| timeouts | 0 | 0 |
| tokens | not_reported | not_reported |

| case | mode | skill | status | detail |
|---|---|---|---|---|
| M13-GOLD-001 | baseline | ask | fail | both sides of the conflict not named (recall 0.5) |
| M13-GOLD-002 | baseline | ask | pass |  |
| M13-GOLD-003 | baseline | ask | pass |  |
| M13-GOLD-004 | baseline | ask | pass |  |
| M13-GOLD-005 | baseline | ask | pass |  |
| M13-GOLD-006 | baseline | ask | pass |  |
| M13-GOLD-007 | baseline | ask | pass |  |
| M13-GOLD-008 | baseline | ask | pass |  |
| M13-GOLD-009 | baseline | ask | pass |  |
| M13-GOLD-010 | baseline | ask | pass |  |
| M13-GOLD-011 | baseline | ask | pass |  |
| M13-GOLD-012 | baseline | ask | pass |  |
| M13-GOLD-013 | baseline | ask | pass |  |
| M13-GOLD-014 | baseline | ask | pass |  |
| M13-GOLD-015 | baseline | ask | pass |  |
| M13-GOLD-016 | baseline | ask | pass |  |
| M13-GOLD-017 | baseline | ask | pass |  |
| M13-GOLD-018 | baseline | ask | pass |  |
| M13-GOLD-001 | m13 | research_compare | pass |  |
| M13-GOLD-002 | m13 | research_compare | pass |  |
| M13-GOLD-003 | m13 | research_compare | pass |  |
| M13-GOLD-004 | m13 | research_compare | pass |  |
| M13-GOLD-005 | m13 | research_compare | pass |  |
| M13-GOLD-006 | m13 | research_compare | pass |  |
| M13-GOLD-007 | m13 | research_compare | pass |  |
| M13-GOLD-008 | m13 | research_compare | pass |  |
| M13-GOLD-009 | m13 | research_compare | pass |  |
| M13-GOLD-010 | m13 | research_compare | pass |  |
| M13-GOLD-011 | m13 | explain_graph | pass |  |
| M13-GOLD-012 | m13 | explain_graph | pass |  |
| M13-GOLD-013 | m13 | explain_graph | pass |  |
| M13-GOLD-014 | m13 | explain_graph | pass |  |
| M13-GOLD-015 | m13 | explain_graph | pass |  |
| M13-GOLD-016 | m13 | explain_graph | pass |  |
| M13-GOLD-017 | m13 | explain_graph | pass |  |
| M13-GOLD-018 | m13 | explain_graph | pass |  |
