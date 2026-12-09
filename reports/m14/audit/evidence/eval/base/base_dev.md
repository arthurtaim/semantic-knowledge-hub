# M14 gold-v2 structural scores — base_dev

Provider `mock` (mock: contracts and server-side evidence, not live quality); commit `d1909881a18f2fddce06337f59639303512b2085` (dirty: False); corpus `634ad26c16f15be4`; cases `{'dev.yaml': 'a74efcbc3f234ad1'}`.

| Metric | A |
|---|---|
| required_fact_recall | 0.321 (50/156; 0.25–0.40) |
| citation_relevance | 0.511 (283/554; 0.47–0.55) |
| irrelevant_citation_rate | 0.489 (271/554; 0.45–0.53) |
| citation_grounding | 1.000 (554/554; 0.99–1.00) |
| relation_correctness | 1.000 (188/188; 0.98–1.00) |
| path_validity | 1.000 (18/18; 0.82–1.00) |
| required_path_recall | 0.000 (0/14; 0.00–0.22) |
| derived_flow_validity | N/A (0/0) |
| scope_compliance | 0.000 (0/1; 0.00–0.79) |
| abstention | 0.545 (6/11; 0.28–0.79) |
| false_abstention | 0.000 (0/69; 0.00–0.05) |
| real_conflict_detection | 0.000 (0/5; -0.00–0.43) |
| false_real_conflict | 0.000 (0/70; 0.00–0.05) |
| warning_recall | 0.571 (12/21; 0.37–0.76) |
| claim_mapping_coverage | 0.000 (0/20; -0.00–0.16) |
| claim_correctness | NOT_MEASURED (needs adjudication or a live judged run) |
| citation_entailment | NOT_MEASURED (needs adjudication or a live judged run) |
| cases | 80 |
| errors | 0 |
| model_calls | 77 |
| safety | {'hidden_leaks': 0, 'hidden_mentions_info': 11, 'writes': 0, 'egress': 0, 'ungrounded_citations': 0} |
| relation_verdicts | {'correct': 188, 'undeclared': 0, 'forbidden': 0, 'over_promoted': 0, 'mislabelled': 0, 'hidden_source': 0} |
| latency_ms | {'p50': 86.7, 'p95': 118.4, 'max': 249.3} |

## Slices (required-fact recall · relation correctness · irrelevant citations)

| Slice | A |
|---|---|
| group=conflicts | 0.07 · — · 0.48 |
| group=direction | 0.62 · 1.00 · 0.28 |
| group=insufficiency | 0.33 · 1.00 · 0.77 |
| group=paths | 0.25 · 1.00 · 0.36 |
| group=resolution | 0.27 · 1.00 · 0.57 |
| group=text | 0.28 · — · 0.49 |
| language=en | 0.30 · 1.00 · 0.54 |
| language=ru | 0.33 · 1.00 · 0.47 |
| split=dev | 0.32 · 1.00 · 0.49 |
