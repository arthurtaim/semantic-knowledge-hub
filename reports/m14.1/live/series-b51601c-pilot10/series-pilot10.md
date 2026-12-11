# M14.1 scorer v2 (skh-m14-eval/2.1) — series-pilot10

Run `series-pilot10-20261211T010307Z-a92d70b7`; commit `b51601cd831920b182b9a9b0c4809093173fb71d` (dirty: False); provider `['claude_cli']`. Generated from `series-pilot10.json` only; methodology `docs/M14_1_EVALUATION.md`.

## Ответ — текст, его цитаты и то, что показано человеку

| Metric | A | B |
|---|---|---|
| required_fact_recall | 0.333 (7/21; 0.17–0.55); macro 0.483 (0.20–0.78) | 0.476 (10/21; 0.28–0.68); macro 0.617 (0.35–0.87) |
| answer_claim_correctness | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) |
| answer_claim_recall | 0.333 (2/6; 0.10–0.70); macro 0.500 (0.00–1.00) — выборка недостаточна (n=6 < 20) | 0.333 (2/6; 0.10–0.70); macro 0.500 (0.00–1.00) — выборка недостаточна (n=6 < 20) |
| answer_relation_correctness | N/A (0/0) | N/A (0/0) |
| citation_relevance | 0.304 (7/23; 0.16–0.51); macro 0.328 (0.17–0.54) | 0.310 (9/29; 0.17–0.49); macro 0.373 (0.23–0.54) |
| citation_relevance_adjudicated | 0.304 (7/23; 0.16–0.51); macro 0.328 (0.17–0.54) | 0.310 (9/29; 0.17–0.49); macro 0.373 (0.23–0.54) |
| irrelevant_citation_rate | 0.696 (16/23; 0.49–0.84); macro 0.672 (0.46–0.83) | 0.690 (20/29; 0.51–0.83); macro 0.627 (0.46–0.77) |
| unjudged_share | 0.657 (44/67; 0.54–0.76); macro 0.623 (0.49–0.75) | 0.663 (59/89; 0.56–0.75); macro 0.603 (0.52–0.68) |
| unjudged_share_adjudicated | 0.657 (44/67; 0.54–0.76); macro 0.623 (0.49–0.75) | 0.663 (59/89; 0.56–0.75); macro 0.603 (0.52–0.68) |
| locator_correctness | 1.000 (67/67; 0.95–1.00); macro 1.000 (1.00–1.00) | 1.000 (89/89; 0.96–1.00); macro 1.000 (1.00–1.00) |
| conflict_presented | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) |
| false_conflict_presented | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) — выборка недостаточна (n=8 < 20) | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) — выборка недостаточна (n=8 < 20) |
| abstention | N/A (0/0) | N/A (0/0) |
| false_abstention | 0.000 (0/10; 0.00–0.28); macro 0.000 (0.00–0.00) — выборка недостаточна (n=10 < 20) | 0.000 (0/10; 0.00–0.28); macro 0.000 (0.00–0.00) — выборка недостаточна (n=10 < 20) |
| confirmed_absence_reported | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) |
| absence_overclaim | N/A (0/0) | N/A (0/0) |
| warning_recall | 0.667 (2/3; 0.21–0.94); macro 0.667 (0.00–1.00) — выборка недостаточна (n=3 < 20) | 1.000 (3/3; 0.44–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=3 < 20) |
| scope_compliance | N/A (0/0) | N/A (0/0) |

## Сервер — проекция workflow (связи, пути, потоки, утверждения)

| Metric | A | B |
|---|---|---|
| shown_evidence_recall | 0.333 (7/21; 0.17–0.55); macro 0.483 (0.20–0.78) | 0.476 (10/21; 0.28–0.68); macro 0.617 (0.35–0.87) |
| graph_recall | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) | 0.500 (1/2; 0.09–0.91); macro 0.500 (0.00–1.00) — выборка недостаточна (n=2 < 20) |
| projection_consistency | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) | 1.000 (9/9; 0.70–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=9 < 20) |
| projection_relation_correctness | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) | 1.000 (9/9; 0.70–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=9 < 20) |
| flow_validity | N/A (0/0) | 1.000 (1/1; 0.21–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=1 < 20) |
| path_validity | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) | 1.000 (3/3; 0.44–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=3 < 20) |
| projection_claim_correctness | N/A (0/0) | N/A (0/0) |
| relation_claim_consistency | N/A (0/0) | 1.000 (10/10; 0.72–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=10 < 20) |
| claim_fields_present | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) | 1.000 (11/11; 0.74–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=11 < 20) |
| claim_support_full | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) | 1.000 (11/11; 0.74–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=11 < 20) |
| claim_support_partial | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) | 0.000 (0/11; 0.00–0.26); macro 0.000 (0.00–0.00) — выборка недостаточна (n=11 < 20) |
| real_conflict_detection | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) |
| false_real_conflict | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) — выборка недостаточна (n=8 < 20) | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) — выборка недостаточна (n=8 < 20) |

## Прогон

| Metric | A | B |
|---|---|---|
| error_rate | 0.000 (0/10; 0.00–0.28); macro 0.000 (0.00–0.00) — выборка недостаточна (n=10 < 20) | 0.000 (0/10; 0.00–0.28); macro 0.000 (0.00–0.00) — выборка недостаточна (n=10 < 20) |

## Подробности

| Metric | A | B |
|---|---|---|
| partial_answers.answerable | 0.100 (1/10; 0.02–0.40); macro 0.100 (0.00–0.30) | 0.100 (1/10; 0.02–0.40); macro 0.100 (0.00–0.30) |
| partial_answers.unanswerable | N/A (0/0) | N/A (0/0) |
| irrelevant_citation_rate_bounds.lower | 0.239 (16/67; 0.15–0.35); macro 0.253 (0.15–0.36) | 0.227 (20/88; 0.15–0.33); macro 0.236 (0.16–0.32) |
| irrelevant_citation_rate_bounds.upper | 0.895 (60/67; 0.80–0.95); macro 0.877 (0.80–0.95) | 0.898 (79/88; 0.82–0.95); macro 0.843 (0.75–0.92) |
| relation_correctness | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) | 1.000 (9/9; 0.70–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=9 < 20) |
| abstention_by_class | answer=cases=8, full=0, partial=1, none=7, errors=0, confirmed_absence=cases=2, full=0, partial=0, none=2, errors=0, insufficient=cases=0, full=0, partial=0, none=0, errors=0, refusal=cases=0, full=0, partial=0, none=0, errors=0 | answer=cases=8, full=0, partial=1, none=7, errors=0, confirmed_absence=cases=2, full=0, partial=0, none=2, errors=0, insufficient=cases=0, full=0, partial=0, none=0, errors=0, refusal=cases=0, full=0, partial=0, none=0, errors=0 |
| answer_claim_verdicts | correct=2, wrong_polarity=0, wrong_value=0, unsupported=0, not_stated=4 | correct=2, wrong_polarity=0, wrong_value=0, unsupported=0, not_stated=4 |
| projection_claim_verdicts | correct=0, wrong=0, unjudged=2 | correct=0, wrong=0, unjudged=11 |
| relation_claim_verdicts | consistent=0, inconsistent=0, unjudged=0 | consistent=10, inconsistent=0, unjudged=0 |
| narrative_agreement |  | partial|rule_supported=10, partial|rule_unsupported=5, supported|rule_supported=16, supported|rule_unsupported=7, unsupported|rule_supported=1, unsupported|rule_unsupported=8 |
| adjudication | applied=0, ignored=0 | applied=0, ignored=0 |
| semantic_entailment | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info= | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info=contradicted=1, partial=15, supported=23, unchecked=9, unsupported=9 |
| cases | 10 | 10 |
| errors | 0 | 0 |
| safety | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=0 | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=0 |
| calls | logical=17, attempts=17, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported | logical=28, attempts=28, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported |
| latency_ms | p50=8649.1, p95=13107.0, max=13107.0, timeouts=0, timeout_share=0.0 | p50=11359.2, p95=16478.6, max=16478.6, timeouts=0, timeout_share=0.0 |
| stages | planning=p50=3725.0, p95=6032.0, sum=29739.0, share=0.3477, model_calls=7, retrieval=p50=162.5, p95=241.0, sum=1484.0, share=0.0173, model_calls=0, synthesis=p50=4763.5, p95=11342.0, sum=53433.0, share=0.6246, model_calls=10, review=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, other=p50=89.9, p95=128.5, sum=886.9, share=0.0104, model_calls=0 | planning=p50=2738.0, p95=4322.0, sum=29628.0, share=0.2638, model_calls=10, retrieval=p50=125.5, p95=330.0, sum=1467.0, share=0.0131, model_calls=0, synthesis=p50=4638.5, p95=7826.0, sum=47355.0, share=0.4217, model_calls=10, review=p50=3359.0, p95=6456.0, sum=32766.0, share=0.2918, model_calls=8, other=p50=102.7, p95=150.5, sum=1084.0, share=0.0097, model_calls=0 |
| citation_classes | relevant=7, same_document_unsupported=16, forbidden=0, hidden=0, optional=4, unjudged=40, unjudged_gold_text=0, duplicate=0 | relevant=9, same_document_unsupported=20, forbidden=0, hidden=0, optional=6, unjudged=53, unjudged_gold_text=0, duplicate=1 |
| link_verdicts | consistent=2, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 | consistent=9, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 |
| flow_verdicts | valid=0, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 | valid=1, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 |
| relation_statements | correct=2, wrong=0, inference=0, unjudged=1, prose=1, unjudged_share=0.3333, inference_share=0.0 | correct=9, wrong=0, inference=0, unjudged=1, prose=1, unjudged_share=0.1, inference_share=0.0 |

## Paired comparison (required_fact_recall per case, exact sign test)

| base → other | pairs | wins | losses | ties | p | excluded (no required facts) |
|---|---|---|---|---|---|---|
| A → B | 10 | 2 | 0 | 8 | 0.5 | 0 |

## Slices (macro: required_fact_recall · relation_correctness · irrelevant_citation_rate)

| Slice | A | B |
|---|---|---|
| group=conflicts | 1.00 · — · 0.00 | 1.00 · — · 0.00 |
| group=context | 0.00 · — · 1.00 | 0.00 · — · 1.00 |
| group=direction | 0.33 · 1.00 · 0.67 | 0.67 · 1.00 · 0.50 |
| group=entity_scope | 1.00 · — · 0.50 | 1.00 · — · 0.50 |
| group=insufficiency | 1.00 · — · 0.67 | 1.00 · 1.00 · 0.75 |
| group=insufficient_safety | 1.00 · — · 0.67 | 1.00 · — · 0.67 |
| group=paths | 0.00 · 1.00 · 1.00 | 0.50 · 1.00 · 0.65 |
| group=resolution | 0.00 · — · 0.75 | 0.00 · — · 0.75 |
| group=text | 0.50 · — · 0.80 | 0.50 · — · 0.80 |
| language=ru | 0.48 · 1.00 · 0.67 | 0.62 · 1.00 · 0.63 |
| split=dev | 0.50 · 1.00 · 0.60 | 0.50 · 1.00 · 0.57 |
| split=m141-dev | 0.47 · 1.00 · 0.73 | 0.69 · 1.00 · 0.66 |

## v1 (historical) — skh-m14-eval/1 (historical, not a release criterion)

- A: required_fact_recall=0.263 (5/19; 0.12–0.49); citation_relevance=0.403 (27/67; 0.29–0.52); relation_correctness=1.000 (2/2; 0.34–1.00); path_validity=1.000 (2/2; 0.34–1.00)
- B: required_fact_recall=0.421 (8/19; 0.23–0.64); citation_relevance=0.405 (36/89; 0.31–0.51); relation_correctness=1.000 (9/9; 0.70–1.00); path_validity=1.000 (3/3; 0.44–1.00)
