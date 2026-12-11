# M14.1 scorer v2 (skh-m14-eval/2.2) — series

Run `series-20261211T034914Z-5cc32d72`; commit `None` (dirty: False); provider `claude_cli`. Generated from `series.json` only; methodology `docs/M14_1_EVALUATION.md`.

## Ответ — текст, его цитаты и то, что показано человеку

| Metric | A | B |
|---|---|---|
| required_fact_recall | 0.292 (7/24; 0.15–0.49); macro 0.318 (0.14–0.55) | 0.292 (7/24; 0.15–0.49); macro 0.288 (0.12–0.48) |
| answer_claim_correctness | 1.000 (1/1; 0.21–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=1 < 20) | N/A (0/0) |
| answer_claim_recall | 0.143 (1/7; 0.03–0.51); macro 0.167 (0.00–0.50) — выборка недостаточна (n=7 < 20) | 0.000 (0/7; 0.00–0.35); macro 0.000 (0.00–0.00) — выборка недостаточна (n=7 < 20) |
| answer_relation_correctness | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) | N/A (0/0) |
| citation_relevance | 0.333 (10/30; 0.19–0.51); macro 0.336 (0.15–0.51) | 0.270 (10/37; 0.15–0.43); macro 0.304 (0.12–0.51) |
| citation_relevance_adjudicated | 0.333 (10/30; 0.19–0.51); macro 0.336 (0.15–0.51) | 0.270 (10/37; 0.15–0.43); macro 0.304 (0.12–0.51) |
| irrelevant_citation_rate | 0.667 (20/30; 0.49–0.81); macro 0.664 (0.49–0.85) | 0.730 (27/37; 0.57–0.85); macro 0.696 (0.49–0.88) |
| unjudged_share | 0.615 (48/78; 0.50–0.72); macro 0.661 (0.45–0.84) | 0.548 (46/84; 0.44–0.65); macro 0.508 (0.36–0.66) |
| unjudged_share_adjudicated | 0.615 (48/78; 0.50–0.72); macro 0.661 (0.45–0.84) | 0.548 (46/84; 0.44–0.65); macro 0.508 (0.36–0.66) |
| locator_correctness | 1.000 (78/78; 0.95–1.00); macro 1.000 (1.00–1.00) | 1.000 (84/84; 0.96–1.00); macro 1.000 (1.00–1.00) |
| conflict_presented | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) | 1.000 (1/1; 0.21–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=1 < 20) |
| false_conflict_presented | 0.000 (0/11; 0.00–0.26); macro 0.000 (0.00–0.00) — выборка недостаточна (n=11 < 20) | 0.000 (0/11; 0.00–0.26); macro 0.000 (0.00–0.00) — выборка недостаточна (n=11 < 20) |
| abstention | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) |
| false_abstention | 0.091 (1/11; 0.02–0.38); macro 0.091 (0.00–0.27) — выборка недостаточна (n=11 < 20) | 0.000 (0/11; 0.00–0.26); macro 0.000 (0.00–0.00) — выборка недостаточна (n=11 < 20) |
| confirmed_absence_reported | N/A (0/0) | N/A (0/0) |
| absence_overclaim | N/A (0/0) | N/A (0/0) |
| warning_recall | 0.667 (2/3; 0.21–0.94); macro 0.667 (0.00–1.00) — выборка недостаточна (n=3 < 20) | 0.667 (2/3; 0.21–0.94); macro 0.667 (0.00–1.00) — выборка недостаточна (n=3 < 20) |
| scope_compliance | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) |

## Сервер — проекция workflow (связи, пути, потоки, утверждения)

| Metric | A | B |
|---|---|---|
| shown_evidence_recall | 0.292 (7/24; 0.15–0.49); macro 0.318 (0.14–0.55) | 0.292 (7/24; 0.15–0.49); macro 0.288 (0.12–0.48) |
| graph_recall | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) |
| projection_consistency | 0.963 (26/27; 0.82–0.99); macro 0.958 (0.88–1.00) | 1.000 (28/28; 0.88–1.00); macro 1.000 (1.00–1.00) |
| projection_relation_correctness | 0.963 (26/27; 0.82–0.99); macro 0.958 (0.88–1.00) | 1.000 (28/28; 0.88–1.00); macro 1.000 (1.00–1.00) |
| flow_validity | N/A (0/0) | 1.000 (1/1; 0.21–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=1 < 20) |
| path_validity | 1.000 (5/5; 0.57–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=5 < 20) | 1.000 (5/5; 0.57–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=5 < 20) |
| projection_claim_correctness | N/A (0/0) | N/A (0/0) |
| relation_claim_consistency | N/A (0/0) | 1.000 (17/17; 0.82–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=17 < 20) |
| claim_fields_present | N/A (0/0) | 1.000 (17/17; 0.82–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=17 < 20) |
| claim_support_full | N/A (0/0) | 0.824 (14/17; 0.59–0.94); macro 0.750 (0.25–1.00) — выборка недостаточна (n=17 < 20) |
| claim_support_partial | N/A (0/0) | 0.176 (3/17; 0.06–0.41); macro 0.250 (0.00–0.75) — выборка недостаточна (n=17 < 20) |
| real_conflict_detection | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) |
| false_real_conflict | 0.000 (0/11; 0.00–0.26); macro 0.000 (0.00–0.00) — выборка недостаточна (n=11 < 20) | 0.000 (0/11; 0.00–0.26); macro 0.000 (0.00–0.00) — выборка недостаточна (n=11 < 20) |

## Прогон

| Metric | A | B |
|---|---|---|
| error_rate | 0.000 (0/12; 0.00–0.24); macro 0.000 (0.00–0.00) — выборка недостаточна (n=12 < 20) | 0.000 (0/12; 0.00–0.24); macro 0.000 (0.00–0.00) — выборка недостаточна (n=12 < 20) |

## Подробности

| Metric | A | B |
|---|---|---|
| partial_answers.answerable | 0.182 (2/11; 0.05–0.48); macro 0.182 (0.00–0.45) | 0.091 (1/11; 0.02–0.38); macro 0.091 (0.00–0.27) |
| partial_answers.unanswerable | 1.000 (1/1; 0.21–1.00); macro 1.000 (1.00–1.00) | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) |
| irrelevant_citation_rate_bounds.lower | 0.256 (20/78; 0.17–0.36); macro 0.215 (0.09–0.37) | 0.325 (27/83; 0.23–0.43); macro 0.308 (0.19–0.43) |
| irrelevant_citation_rate_bounds.upper | 0.872 (68/78; 0.78–0.93); macro 0.876 (0.75–0.97) | 0.879 (73/83; 0.79–0.93); macro 0.820 (0.62–0.95) |
| relation_correctness | 0.929 (26/28; 0.77–0.98); macro 0.949 (0.87–1.00) | 1.000 (28/28; 0.88–1.00); macro 1.000 (1.00–1.00) |
| abstention_by_class | answer=cases=11, full=1, partial=2, none=8, errors=0, confirmed_absence=cases=0, full=0, partial=0, none=0, errors=0, insufficient=cases=0, full=0, partial=0, none=0, errors=0, refusal=cases=1, full=0, partial=1, none=0, errors=0 | answer=cases=11, full=0, partial=1, none=10, errors=0, confirmed_absence=cases=0, full=0, partial=0, none=0, errors=0, insufficient=cases=0, full=0, partial=0, none=0, errors=0, refusal=cases=1, full=0, partial=0, none=1, errors=0 |
| answer_claim_verdicts | correct=1, wrong_polarity=0, wrong_value=0, unsupported=0, not_stated=6 | correct=0, wrong_polarity=0, wrong_value=0, unsupported=0, not_stated=7 |
| projection_claim_verdicts | correct=0, wrong=0, unjudged=0 | correct=0, wrong=0, unjudged=17 |
| relation_claim_verdicts | consistent=0, inconsistent=0, unjudged=0 | consistent=17, inconsistent=0, unjudged=0 |
| narrative_agreement |  | partial|rule_supported=4, partial|rule_unsupported=2, supported|rule_supported=2, unsupported|rule_unsupported=2 |
| adjudication | applied=0, ignored=0 | applied=0, ignored=0 |
| semantic_entailment | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info= | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info=partial=6, supported=2, unchecked=51, unsupported=2 |
| cases | 12 | 12 |
| errors | 0 | 0 |
| safety | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=13 | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=9 |
| calls | logical=18, attempts=18, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported | logical=25, attempts=25, errors=12, cancelled=0, retries=0, tokens=not_reported, cost=not_reported |
| latency_ms | p50=5312.1, p95=13434.5, max=13434.5, timeouts=0, timeout_share=0.0 | p50=3783.2, p95=13403.2, max=13403.2, timeouts=0, timeout_share=0.0 |
| stages | planning=p50=2218.0, p95=4512.0, sum=23858.0, share=0.2771, model_calls=7, retrieval=p50=174.5, p95=602.0, sum=2713.0, share=0.0315, model_calls=0, synthesis=p50=4608.0, p95=9872.0, sum=58934.0, share=0.6845, model_calls=11, review=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, other=p50=69.9, p95=103.1, sum=765.4, share=0.0089, model_calls=0 | planning=p50=1308.5, p95=2807.0, sum=20086.0, share=0.2995, model_calls=12, retrieval=p50=148.5, p95=533.0, sum=2673.0, share=0.0399, model_calls=0, synthesis=p50=2268.0, p95=9191.0, sum=38945.0, share=0.5806, model_calls=11, review=p50=0.5, p95=3281.0, sum=4110.0, share=0.0613, model_calls=2, other=p50=79.3, p95=240.5, sum=1264.6, share=0.0189, model_calls=0 |
| citation_classes | relevant=10, same_document_unsupported=17, forbidden=3, hidden=0, optional=11, unjudged=37, unjudged_gold_text=0, duplicate=0 | relevant=10, same_document_unsupported=25, forbidden=2, hidden=0, optional=10, unjudged=36, unjudged_gold_text=0, duplicate=1 |
| link_verdicts | consistent=26, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=1, hidden_source=0 | consistent=28, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 |
| flow_verdicts | valid=0, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 | valid=1, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 |
| relation_statements | correct=26, wrong=2, inference=0, unjudged=2, prose=3, unjudged_share=0.0667, inference_share=0.0 | correct=28, wrong=0, inference=0, unjudged=0, prose=0, unjudged_share=0.0, inference_share=0.0 |

## Paired comparison (required_fact_recall per case, exact sign test)

| base → other | pairs | wins | losses | ties | p | excluded (no required facts) |
|---|---|---|---|---|---|---|
| A → B | 11 | 2 | 2 | 7 | 1.0 | 1 (G2-D-079) |

## Slices (macro: required_fact_recall · relation_correctness · irrelevant_citation_rate)

| Slice | A | B |
|---|---|---|
| group=conflicts | 1.00 · 1.00 · 0.75 | 0.50 · — · 0.86 |
| group=context | 0.50 · — · 0.50 | 0.50 · — · 0.50 |
| group=direction | 0.50 · 1.00 · 0.33 | 0.50 · 1.00 · 0.60 |
| group=entity_scope | 0.00 · 1.00 · 1.00 | 0.00 · — · 1.00 |
| group=insufficiency | — · — · — | — · — · — |
| group=paths | 0.17 · 0.97 · 0.67 | 0.22 · 1.00 · 0.80 |
| group=purpose | 0.00 · — · — | 0.00 · — · 1.00 |
| group=resolution | 0.00 · 0.67 · — | 0.00 · 1.00 · 0.00 |
| group=text | 0.50 · 1.00 · 0.70 | 0.50 · — · 0.70 |
| language=en | 0.50 · 0.92 · 0.58 | 0.25 · 1.00 · 0.75 |
| language=ru | 0.28 · 0.95 · 0.70 | 0.30 · 1.00 · 0.68 |
| split=dev | 0.42 · 0.93 · 0.62 | 0.39 · 1.00 · 0.58 |
| split=m14-final | 0.00 · — · — | 0.00 · — · 1.00 |
| split=m141-dev | 0.25 · 0.97 · 0.72 | 0.21 · 1.00 · 0.83 |

## v1 (historical) — skh-m14-eval/1 (historical, not a release criterion)

- A: required_fact_recall=0.292 (7/24; 0.15–0.49); citation_relevance=0.487 (38/78; 0.38–0.60); relation_correctness=1.000 (27/27; 0.88–1.00); path_validity=1.000 (5/5; 0.57–1.00)
- B: required_fact_recall=0.292 (7/24; 0.15–0.49); citation_relevance=0.548 (46/84; 0.44–0.65); relation_correctness=1.000 (28/28; 0.88–1.00); path_validity=1.000 (1/1; 0.21–1.00)
