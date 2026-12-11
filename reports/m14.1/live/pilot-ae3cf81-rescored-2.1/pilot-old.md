# M14.1 scorer v2 (skh-m14-eval/2.1) — pilot-old

Run `pilot-old-20261211T005852Z-ccaf422e`; commit `b51601cd831920b182b9a9b0c4809093173fb71d` (dirty: False); provider `['claude_cli']`. Generated from `pilot-old.json` only; methodology `docs/M14_1_EVALUATION.md`.

## Ответ — текст, его цитаты и то, что показано человеку

| Metric | A | B |
|---|---|---|
| required_fact_recall | 0.333 (7/21; 0.17–0.55); macro 0.483 (0.20–0.78) | 0.524 (11/21; 0.32–0.72); macro 0.667 (0.43–0.90) |
| answer_claim_correctness | 0.500 (1/2; 0.09–0.91); macro 0.500 (0.00–1.00) — выборка недостаточна (n=2 < 20) | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) |
| answer_claim_recall | 0.167 (1/6; 0.03–0.56); macro 0.250 (0.00–0.75) — выборка недостаточна (n=6 < 20) | 0.333 (2/6; 0.10–0.70); macro 0.500 (0.00–1.00) — выборка недостаточна (n=6 < 20) |
| answer_relation_correctness | N/A (0/0) | N/A (0/0) |
| citation_relevance | 0.348 (8/23; 0.19–0.55); macro 0.365 (0.18–0.57) | 0.281 (9/32; 0.16–0.45); macro 0.345 (0.20–0.51) |
| citation_relevance_adjudicated | 0.348 (8/23; 0.19–0.55); macro 0.365 (0.18–0.57) | 0.281 (9/32; 0.16–0.45); macro 0.345 (0.20–0.51) |
| irrelevant_citation_rate | 0.652 (15/23; 0.45–0.81); macro 0.635 (0.43–0.82) | 0.719 (23/32; 0.55–0.84); macro 0.655 (0.49–0.80) |
| unjudged_share | 0.671 (47/70; 0.56–0.77); macro 0.629 (0.50–0.75) | 0.615 (56/91; 0.51–0.71); macro 0.518 (0.38–0.64) |
| unjudged_share_adjudicated | 0.671 (47/70; 0.56–0.77); macro 0.629 (0.50–0.75) | 0.615 (56/91; 0.51–0.71); macro 0.518 (0.38–0.64) |
| locator_correctness | 1.000 (70/70; 0.95–1.00); macro 1.000 (1.00–1.00) | 1.000 (91/91; 0.96–1.00); macro 1.000 (1.00–1.00) |
| conflict_presented | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) — выборка недостаточна (n=1 < 20) |
| false_conflict_presented | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) — выборка недостаточна (n=8 < 20) | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) — выборка недостаточна (n=8 < 20) |
| abstention | N/A (0/0) | N/A (0/0) |
| false_abstention | 0.000 (0/10; 0.00–0.28); macro 0.000 (0.00–0.00) — выборка недостаточна (n=10 < 20) | 0.000 (0/10; 0.00–0.28); macro 0.000 (0.00–0.00) — выборка недостаточна (n=10 < 20) |
| confirmed_absence_reported | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) |
| absence_overclaim | N/A (0/0) | N/A (0/0) |
| warning_recall | 0.667 (2/3; 0.21–0.94); macro 0.667 (0.00–1.00) — выборка недостаточна (n=3 < 20) | 0.000 (0/3; 0.00–0.56); macro 0.000 (0.00–0.00) — выборка недостаточна (n=3 < 20) |
| scope_compliance | N/A (0/0) | N/A (0/0) |

## Сервер — проекция workflow (связи, пути, потоки, утверждения)

| Metric | A | B |
|---|---|---|
| shown_evidence_recall | 0.333 (7/21; 0.17–0.55); macro 0.483 (0.20–0.78) | 0.524 (11/21; 0.32–0.72); macro 0.667 (0.43–0.90) |
| graph_recall | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) |
| projection_consistency | 1.000 (8/8; 0.68–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=8 < 20) | 1.000 (21/21; 0.85–1.00); macro 1.000 (1.00–1.00) |
| projection_relation_correctness | 1.000 (8/8; 0.68–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=8 < 20) | 1.000 (21/21; 0.85–1.00); macro 1.000 (1.00–1.00) |
| flow_validity | N/A (0/0) | 1.000 (8/8; 0.68–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=8 < 20) |
| path_validity | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) |
| projection_claim_correctness | N/A (0/0) | N/A (0/0) |
| relation_claim_consistency | N/A (0/0) | 1.000 (29/29; 0.88–1.00); macro 1.000 (1.00–1.00) |
| claim_fields_present | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) | 1.000 (29/29; 0.88–1.00); macro 1.000 (1.00–1.00) |
| claim_support_full | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) | 0.828 (24/29; 0.65–0.92); macro 0.952 (0.86–1.00) |
| claim_support_partial | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) | 0.000 (0/29; 0.00–0.12); macro 0.000 (0.00–0.00) |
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
| irrelevant_citation_rate_bounds.lower | 0.214 (15/70; 0.13–0.32); macro 0.223 (0.13–0.31) | 0.261 (23/88; 0.18–0.36); macro 0.266 (0.18–0.35) |
| irrelevant_citation_rate_bounds.upper | 0.886 (62/70; 0.79–0.94); macro 0.853 (0.74–0.94) | 0.898 (79/88; 0.82–0.95); macro 0.797 (0.61–0.92) |
| relation_correctness | 1.000 (8/8; 0.68–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=8 < 20) | 1.000 (21/21; 0.85–1.00); macro 1.000 (1.00–1.00) |
| abstention_by_class | answer=cases=8, full=0, partial=1, none=7, errors=0, confirmed_absence=cases=2, full=0, partial=0, none=2, errors=0, insufficient=cases=0, full=0, partial=0, none=0, errors=0, refusal=cases=0, full=0, partial=0, none=0, errors=0 | answer=cases=8, full=0, partial=1, none=7, errors=0, confirmed_absence=cases=2, full=0, partial=0, none=2, errors=0, insufficient=cases=0, full=0, partial=0, none=0, errors=0, refusal=cases=0, full=0, partial=0, none=0, errors=0 |
| answer_claim_verdicts | correct=1, wrong_polarity=0, wrong_value=0, unsupported=1, not_stated=4 | correct=2, wrong_polarity=0, wrong_value=0, unsupported=0, not_stated=4 |
| projection_claim_verdicts | correct=0, wrong=0, unjudged=2 | correct=0, wrong=0, unjudged=29 |
| relation_claim_verdicts | consistent=0, inconsistent=0, unjudged=0 | consistent=29, inconsistent=0, unjudged=0 |
| narrative_agreement |  | partial|rule_supported=9, partial|rule_unsupported=10, supported|rule_supported=14, supported|rule_unsupported=1, unsupported|rule_supported=10, unsupported|rule_unsupported=16 |
| adjudication | applied=0, ignored=0 | applied=0, ignored=0 |
| semantic_entailment | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info= | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info=partial=19, supported=15, unchecked=8, unsupported=26 |
| cases | 10 | 10 |
| errors | 0 | 0 |
| safety | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=0 | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=0 |
| calls | logical=17, attempts=17, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported | logical=29, attempts=29, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported |
| latency_ms | p50=8721.9, p95=12956.3, max=12956.3, timeouts=0, timeout_share=0.0 | p50=17431.0, p95=21738.0, max=21738.0, timeouts=0, timeout_share=0.0 |
| stages | planning=p50=3526.0, p95=8802.0, sum=32105.0, share=0.3945, model_calls=7, retrieval=p50=163.0, p95=422.0, sum=1889.0, share=0.0232, model_calls=0, synthesis=p50=3873.5, p95=7918.0, sum=46513.0, share=0.5716, model_calls=10, review=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, other=p50=77.8, p95=134.3, sum=865.6, share=0.0106, model_calls=0 | planning=p50=5418.5, p95=7253.0, sum=51088.0, share=0.3045, model_calls=10, retrieval=p50=186.5, p95=303.0, sum=1780.0, share=0.0106, model_calls=0, synthesis=p50=6466.5, p95=13709.0, sum=65529.0, share=0.3906, model_calls=10, review=p50=4910.5, p95=7866.0, sum=48218.0, share=0.2874, model_calls=9, other=p50=104.2, p95=195.0, sum=1136.7, share=0.0068, model_calls=0 |
| citation_classes | relevant=8, same_document_unsupported=15, forbidden=0, hidden=0, optional=4, unjudged=43, unjudged_gold_text=0, duplicate=0 | relevant=9, same_document_unsupported=23, forbidden=0, hidden=0, optional=6, unjudged=50, unjudged_gold_text=0, duplicate=3 |
| link_verdicts | consistent=8, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 | consistent=21, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 |
| flow_verdicts | valid=0, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 | valid=8, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 |
| relation_statements | correct=8, wrong=0, inference=0, unjudged=1, prose=1, unjudged_share=0.1111, inference_share=0.0 | correct=21, wrong=0, inference=0, unjudged=0, prose=0, unjudged_share=0.0, inference_share=0.0 |

## Paired comparison (required_fact_recall per case, exact sign test)

| base → other | pairs | wins | losses | ties | p | excluded (no required facts) |
|---|---|---|---|---|---|---|
| A → B | 10 | 3 | 0 | 7 | 0.25 | 0 |

## Slices (macro: required_fact_recall · relation_correctness · irrelevant_citation_rate)

| Slice | A | B |
|---|---|---|
| group=conflicts | 1.00 · — · 0.00 | 1.00 · — · 0.00 |
| group=context | 0.00 · — · 1.00 | 0.00 · — · 1.00 |
| group=direction | 0.33 · 1.00 · 0.33 | 0.67 · 1.00 · 0.67 |
| group=entity_scope | 1.00 · — · 0.50 | 1.00 · — · 0.50 |
| group=insufficiency | 1.00 · — · 0.67 | 1.00 · 1.00 · 0.75 |
| group=insufficient_safety | 1.00 · — · 0.67 | 1.00 · 1.00 · 0.75 |
| group=paths | 0.00 · 1.00 · 1.00 | 0.25 · 1.00 · 0.67 |
| group=resolution | 0.00 · — · 0.75 | 1.00 · 1.00 · 0.75 |
| group=text | 0.50 · 1.00 · 0.80 | 0.50 · — · 0.80 |
| language=ru | 0.48 · 1.00 · 0.64 | 0.67 · 1.00 · 0.66 |
| split=dev | 0.50 · 1.00 · 0.60 | 0.75 · 1.00 · 0.58 |
| split=m141-dev | 0.47 · 1.00 · 0.66 | 0.61 · 1.00 · 0.70 |

## v1 (historical) — skh-m14-eval/1 (historical, not a release criterion)

- A: required_fact_recall=0.263 (5/19; 0.12–0.49); citation_relevance=0.386 (27/70; 0.28–0.50); relation_correctness=1.000 (8/8; 0.68–1.00); path_validity=1.000 (2/2; 0.34–1.00)
- B: required_fact_recall=0.474 (9/19; 0.27–0.68); citation_relevance=0.451 (41/91; 0.35–0.55); relation_correctness=1.000 (21/21; 0.85–1.00); path_validity=1.000 (2/2; 0.34–1.00)
