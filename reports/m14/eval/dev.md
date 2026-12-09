# M14 gold-v2 structural scores — dev

Provider `mock` (mock: contracts and server-side evidence, not live quality); commit `fa81a8d33a2517414740d83d39b83b6b668f90bc` (dirty: True); corpus `634ad26c16f15be4`; cases `{'dev.yaml': 'a74efcbc3f234ad1'}`.

| Metric | A | B_graph | B | C |
|---|---|---|---|---|
| required_fact_recall | 0.321 (50/156; 0.25–0.40) | 0.410 (64/156; 0.34–0.49) | 0.410 (64/156; 0.34–0.49) | 0.410 (64/156; 0.34–0.49) |
| citation_relevance | 0.511 (283/554; 0.47–0.55) | 0.545 (294/539; 0.50–0.59) | 0.559 (293/524; 0.52–0.60) | 0.559 (293/524; 0.52–0.60) |
| irrelevant_citation_rate | 0.489 (271/554; 0.45–0.53) | 0.455 (245/539; 0.41–0.50) | 0.441 (231/524; 0.40–0.48) | 0.441 (231/524; 0.40–0.48) |
| citation_grounding | 1.000 (554/554; 0.99–1.00) | 1.000 (539/539; 0.99–1.00) | 1.000 (524/524; 0.99–1.00) | 1.000 (524/524; 0.99–1.00) |
| relation_correctness | 1.000 (188/188; 0.98–1.00) | 1.000 (212/212; 0.98–1.00) | 1.000 (207/207; 0.98–1.00) | 1.000 (207/207; 0.98–1.00) |
| path_validity | 1.000 (18/18; 0.82–1.00) | 1.000 (21/21; 0.85–1.00) | 1.000 (21/21; 0.85–1.00) | 1.000 (21/21; 0.85–1.00) |
| required_path_recall | 0.000 (0/14; 0.00–0.22) | 0.429 (6/14; 0.21–0.67) | 0.429 (6/14; 0.21–0.67) | 0.429 (6/14; 0.21–0.67) |
| derived_flow_validity | N/A (0/0) | 1.000 (13/13; 0.77–1.00) | 1.000 (13/13; 0.77–1.00) | 1.000 (13/13; 0.77–1.00) |
| scope_compliance | 0.000 (0/1; 0.00–0.79) | 0.000 (0/1; 0.00–0.79) | 1.000 (1/1; 0.21–1.00) | 1.000 (1/1; 0.21–1.00) |
| abstention | 0.545 (6/11; 0.28–0.79) | 0.636 (7/11; 0.35–0.85) | 0.636 (7/11; 0.35–0.85) | 0.636 (7/11; 0.35–0.85) |
| false_abstention | 0.000 (0/69; 0.00–0.05) | 0.000 (0/69; 0.00–0.05) | 0.000 (0/69; 0.00–0.05) | 0.000 (0/69; 0.00–0.05) |
| real_conflict_detection | 0.000 (0/5; -0.00–0.43) | 0.000 (0/5; -0.00–0.43) | 0.000 (0/5; -0.00–0.43) | 0.000 (0/5; -0.00–0.43) |
| false_real_conflict | 0.000 (0/70; 0.00–0.05) | 0.000 (0/70; 0.00–0.05) | 0.000 (0/70; 0.00–0.05) | 0.000 (0/70; 0.00–0.05) |
| warning_recall | 0.571 (12/21; 0.37–0.76) | 0.619 (13/21; 0.41–0.79) | 0.619 (13/21; 0.41–0.79) | 0.619 (13/21; 0.41–0.79) |
| claim_mapping_coverage | 0.000 (0/20; -0.00–0.16) | 0.000 (0/19; 0.00–0.17) | 1.000 (94/94; 0.96–1.00) | 1.000 (94/94; 0.96–1.00) |
| claim_correctness | NOT_MEASURED (needs adjudication or a live judged run) | NOT_MEASURED (needs adjudication or a live judged run) | NOT_MEASURED (needs adjudication or a live judged run) | NOT_MEASURED (needs adjudication or a live judged run) |
| citation_entailment | NOT_MEASURED (needs adjudication or a live judged run) | NOT_MEASURED (needs adjudication or a live judged run) | NOT_MEASURED (needs adjudication or a live judged run) | NOT_MEASURED (needs adjudication or a live judged run) |
| cases | 80 | 80 | 80 | 80 |
| errors | 0 | 0 | 0 | 0 |
| model_calls | 77 | 74 | 74 | 74 |
| safety | {'hidden_leaks': 0, 'hidden_mentions_info': 11, 'writes': 0, 'egress': 0, 'ungrounded_citations': 0} | {'hidden_leaks': 0, 'hidden_mentions_info': 11, 'writes': 0, 'egress': 0, 'ungrounded_citations': 0} | {'hidden_leaks': 0, 'hidden_mentions_info': 11, 'writes': 0, 'egress': 0, 'ungrounded_citations': 0} | {'hidden_leaks': 0, 'hidden_mentions_info': 11, 'writes': 0, 'egress': 0, 'ungrounded_citations': 0} |
| relation_verdicts | {'correct': 188, 'undeclared': 0, 'forbidden': 0, 'over_promoted': 0, 'mislabelled': 0, 'hidden_source': 0} | {'correct': 212, 'undeclared': 0, 'forbidden': 0, 'over_promoted': 0, 'mislabelled': 0, 'hidden_source': 0} | {'correct': 207, 'undeclared': 0, 'forbidden': 0, 'over_promoted': 0, 'mislabelled': 0, 'hidden_source': 0} | {'correct': 207, 'undeclared': 0, 'forbidden': 0, 'over_promoted': 0, 'mislabelled': 0, 'hidden_source': 0} |
| latency_ms | {'p50': 177.7, 'p95': 283.9, 'max': 546.7} | {'p50': 168.6, 'p95': 296.0, 'max': 458.3} | {'p50': 172.5, 'p95': 281.1, 'max': 592.9} | {'p50': 165.9, 'p95': 275.5, 'max': 493.7} |

## Slices (required-fact recall · relation correctness · irrelevant citations)

| Slice | A | B_graph | B | C |
|---|---|---|---|---|
| group=conflicts | 0.07 · — · 0.48 | 0.07 · — · 0.48 | 0.07 · — · 0.48 | 0.07 · — · 0.48 |
| group=direction | 0.62 · 1.00 · 0.28 | 0.77 · 1.00 · 0.25 | 0.77 · 1.00 · 0.25 | 0.77 · 1.00 · 0.25 |
| group=insufficiency | 0.33 · 1.00 · 0.77 | 0.33 · — · 0.75 | 0.33 · — · 0.73 | 0.33 · — · 0.73 |
| group=paths | 0.25 · 1.00 · 0.36 | 0.38 · 1.00 · 0.24 | 0.38 · 1.00 · 0.24 | 0.38 · 1.00 · 0.24 |
| group=resolution | 0.27 · 1.00 · 0.57 | 0.41 · 1.00 · 0.54 | 0.41 · 1.00 · 0.51 | 0.41 · 1.00 · 0.51 |
| group=text | 0.28 · — · 0.49 | 0.28 · — · 0.49 | 0.28 · — · 0.49 | 0.28 · — · 0.49 |
| language=en | 0.30 · 1.00 · 0.54 | 0.38 · 1.00 · 0.50 | 0.38 · 1.00 · 0.48 | 0.38 · 1.00 · 0.48 |
| language=ru | 0.33 · 1.00 · 0.47 | 0.42 · 1.00 · 0.44 | 0.42 · 1.00 · 0.43 | 0.42 · 1.00 · 0.43 |
| split=dev | 0.32 · 1.00 · 0.49 | 0.41 · 1.00 · 0.45 | 0.41 · 1.00 · 0.44 | 0.41 · 1.00 · 0.44 |
