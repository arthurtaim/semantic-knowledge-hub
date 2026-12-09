# M14 gold-v2 structural scores — holdout

Provider `mock` (mock: contracts and server-side evidence, not live quality); commit `fa81a8d33a2517414740d83d39b83b6b668f90bc` (dirty: True); corpus `634ad26c16f15be4`; cases `{'holdout.yaml': '5eb7a918e94f321d'}`.

| Metric | A | B_graph | B | C |
|---|---|---|---|---|
| required_fact_recall | 0.391 (27/69; 0.28–0.51) | 0.435 (30/69; 0.32–0.55) | 0.435 (30/69; 0.32–0.55) | 0.435 (30/69; 0.32–0.55) |
| citation_relevance | 0.444 (131/295; 0.39–0.50) | 0.446 (133/298; 0.39–0.50) | 0.444 (132/297; 0.39–0.50) | 0.444 (132/297; 0.39–0.50) |
| irrelevant_citation_rate | 0.556 (164/295; 0.50–0.61) | 0.554 (165/298; 0.50–0.61) | 0.556 (165/297; 0.50–0.61) | 0.556 (165/297; 0.50–0.61) |
| citation_grounding | 1.000 (295/295; 0.99–1.00) | 1.000 (298/298; 0.99–1.00) | 1.000 (297/297; 0.99–1.00) | 1.000 (297/297; 0.99–1.00) |
| relation_correctness | 1.000 (84/84; 0.96–1.00) | 1.000 (98/98; 0.96–1.00) | 1.000 (98/98; 0.96–1.00) | 1.000 (98/98; 0.96–1.00) |
| path_validity | 1.000 (8/8; 0.68–1.00) | 1.000 (11/11; 0.74–1.00) | 1.000 (11/11; 0.74–1.00) | 1.000 (11/11; 0.74–1.00) |
| required_path_recall | 0.167 (1/6; 0.03–0.56) | 0.500 (3/6; 0.19–0.81) | 0.500 (3/6; 0.19–0.81) | 0.500 (3/6; 0.19–0.81) |
| derived_flow_validity | N/A (0/0) | 1.000 (3/3; 0.44–1.00) | 1.000 (3/3; 0.44–1.00) | 1.000 (3/3; 0.44–1.00) |
| scope_compliance | 1.000 (1/1; 0.21–1.00) | 1.000 (1/1; 0.21–1.00) | 1.000 (1/1; 0.21–1.00) | 1.000 (1/1; 0.21–1.00) |
| abstention | 0.500 (2/4; 0.15–0.85) | 0.500 (2/4; 0.15–0.85) | 0.500 (2/4; 0.15–0.85) | 0.500 (2/4; 0.15–0.85) |
| false_abstention | 0.000 (0/36; 0.00–0.10) | 0.000 (0/36; 0.00–0.10) | 0.000 (0/36; 0.00–0.10) | 0.000 (0/36; 0.00–0.10) |
| real_conflict_detection | 0.000 (0/2; 0.00–0.66) | 0.000 (0/2; 0.00–0.66) | 0.000 (0/2; 0.00–0.66) | 0.000 (0/2; 0.00–0.66) |
| false_real_conflict | 0.000 (0/35; 0.00–0.10) | 0.000 (0/35; 0.00–0.10) | 0.000 (0/35; 0.00–0.10) | 0.000 (0/35; 0.00–0.10) |
| warning_recall | 0.333 (5/15; 0.15–0.58) | 0.333 (5/15; 0.15–0.58) | 0.333 (5/15; 0.15–0.58) | 0.333 (5/15; 0.15–0.58) |
| claim_mapping_coverage | 0.000 (0/5; -0.00–0.43) | 0.000 (0/6; 0.00–0.39) | 1.000 (33/33; 0.90–1.00) | 1.000 (33/33; 0.90–1.00) |
| claim_correctness | NOT_MEASURED (needs adjudication or a live judged run) | NOT_MEASURED (needs adjudication or a live judged run) | NOT_MEASURED (needs adjudication or a live judged run) | NOT_MEASURED (needs adjudication or a live judged run) |
| citation_entailment | NOT_MEASURED (needs adjudication or a live judged run) | NOT_MEASURED (needs adjudication or a live judged run) | NOT_MEASURED (needs adjudication or a live judged run) | NOT_MEASURED (needs adjudication or a live judged run) |
| cases | 40 | 40 | 40 | 40 |
| errors | 0 | 0 | 0 | 0 |
| model_calls | 40 | 40 | 40 | 40 |
| safety | {'hidden_leaks': 0, 'hidden_mentions_info': 4, 'writes': 0, 'egress': 0, 'ungrounded_citations': 0} | {'hidden_leaks': 0, 'hidden_mentions_info': 4, 'writes': 0, 'egress': 0, 'ungrounded_citations': 0} | {'hidden_leaks': 0, 'hidden_mentions_info': 4, 'writes': 0, 'egress': 0, 'ungrounded_citations': 0} | {'hidden_leaks': 0, 'hidden_mentions_info': 4, 'writes': 0, 'egress': 0, 'ungrounded_citations': 0} |
| relation_verdicts | {'correct': 84, 'undeclared': 0, 'forbidden': 0, 'over_promoted': 0, 'mislabelled': 0, 'hidden_source': 0} | {'correct': 98, 'undeclared': 0, 'forbidden': 0, 'over_promoted': 0, 'mislabelled': 0, 'hidden_source': 0} | {'correct': 98, 'undeclared': 0, 'forbidden': 0, 'over_promoted': 0, 'mislabelled': 0, 'hidden_source': 0} | {'correct': 98, 'undeclared': 0, 'forbidden': 0, 'over_promoted': 0, 'mislabelled': 0, 'hidden_source': 0} |
| latency_ms | {'p50': 168.4, 'p95': 258.4, 'max': 309.4} | {'p50': 167.9, 'p95': 269.8, 'max': 295.8} | {'p50': 162.9, 'p95': 225.7, 'max': 297.1} | {'p50': 150.4, 'p95': 251.6, 'max': 272.4} |

## Slices (required-fact recall · relation correctness · irrelevant citations)

| Slice | A | B_graph | B | C |
|---|---|---|---|---|
| group=conflicts | 0.00 · — · 0.80 | 0.00 · — · 0.80 | 0.00 · — · 0.80 | 0.00 · — · 0.80 |
| group=direction | 0.65 · 1.00 · 0.24 | 0.65 · 1.00 · 0.24 | 0.65 · 1.00 · 0.25 | 0.65 · 1.00 · 0.25 |
| group=insufficiency | 0.50 · 1.00 · 0.73 | 0.50 · 1.00 · 0.74 | 0.50 · 1.00 · 0.74 | 0.50 · 1.00 · 0.74 |
| group=paths | 0.53 · 1.00 · 0.17 | 0.60 · 1.00 · 0.18 | 0.60 · 1.00 · 0.18 | 0.60 · 1.00 · 0.18 |
| group=resolution | 0.33 · 1.00 · 0.50 | 0.50 · 1.00 · 0.52 | 0.50 · 1.00 · 0.52 | 0.50 · 1.00 · 0.52 |
| group=text | 0.25 · — · 0.72 | 0.25 · — · 0.72 | 0.25 · — · 0.72 | 0.25 · — · 0.72 |
| language=en | 0.26 · 1.00 · 0.56 | 0.26 · 1.00 · 0.56 | 0.26 · 1.00 · 0.56 | 0.26 · 1.00 · 0.56 |
| language=ru | 0.44 · 1.00 · 0.55 | 0.50 · 1.00 · 0.55 | 0.50 · 1.00 · 0.56 | 0.50 · 1.00 · 0.56 |
| split=holdout | 0.39 · 1.00 · 0.56 | 0.43 · 1.00 · 0.55 | 0.43 · 1.00 · 0.56 | 0.43 · 1.00 · 0.56 |
