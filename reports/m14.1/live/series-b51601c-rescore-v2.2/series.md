# M14.1 scorer v2 (skh-m14-eval/2.2) — series

Run `series-20261211T033851Z-0104a1fc`; commit `520a885daf926a2b944869c2037f7fee3068e026` (dirty: True); provider `['claude_cli']`. Generated from `series.json` only; methodology `docs/M14_1_EVALUATION.md`.

## Ответ — текст, его цитаты и то, что показано человеку

| Metric | A | B |
|---|---|---|
| required_fact_recall | 0.268 (15/56; 0.17–0.40); macro 0.340 (0.19–0.50) | 0.446 (25/56; 0.32–0.58); macro 0.497 (0.34–0.65) |
| answer_claim_correctness | 0.875 (7/8; 0.53–0.98); macro 0.833 (0.50–1.00) — выборка недостаточна (n=8 < 20) | 0.700 (7/10; 0.40–0.89); macro 0.643 (0.29–0.93) — выборка недостаточна (n=10 < 20) |
| answer_claim_recall | 0.350 (7/20; 0.18–0.57); macro 0.375 (0.12–0.67) | 0.350 (7/20; 0.18–0.57); macro 0.375 (0.12–0.67) |
| answer_relation_correctness | 0.500 (1/2; 0.09–0.91); macro 0.500 (0.00–1.00) — выборка недостаточна (n=2 < 20) | 0.500 (1/2; 0.09–0.91); macro 0.500 (0.00–1.00) — выборка недостаточна (n=2 < 20) |
| citation_relevance | 0.253 (20/79; 0.17–0.36); macro 0.315 (0.19–0.45) | 0.287 (29/101; 0.21–0.38); macro 0.357 (0.25–0.48) |
| citation_relevance_adjudicated | 0.253 (20/79; 0.17–0.36); macro 0.315 (0.19–0.45) | 0.287 (29/101; 0.21–0.38); macro 0.357 (0.25–0.48) |
| irrelevant_citation_rate | 0.747 (59/79; 0.64–0.83); macro 0.685 (0.55–0.81) | 0.713 (72/101; 0.62–0.79); macro 0.643 (0.52–0.75) |
| unjudged_share | 0.548 (97/177; 0.47–0.62); macro 0.496 (0.38–0.61) | 0.561 (137/244; 0.50–0.62); macro 0.537 (0.45–0.63) |
| unjudged_share_adjudicated | 0.548 (97/177; 0.47–0.62); macro 0.496 (0.38–0.61) | 0.561 (137/244; 0.50–0.62); macro 0.537 (0.45–0.63) |
| locator_correctness | 1.000 (177/177; 0.98–1.00); macro 1.000 (1.00–1.00) | 1.000 (244/244; 0.98–1.00); macro 1.000 (1.00–1.00) |
| conflict_presented | 0.000 (0/4; 0.00–0.49); macro 0.000 (0.00–0.00) — выборка недостаточна (n=4 < 20) | 0.000 (0/4; 0.00–0.49); macro 0.000 (0.00–0.00) — выборка недостаточна (n=4 < 20) |
| false_conflict_presented | 0.000 (0/24; 0.00–0.14); macro 0.000 (0.00–0.00) | 0.000 (0/24; 0.00–0.14); macro 0.000 (0.00–0.00) |
| abstention | 0.500 (2/4; 0.15–0.85); macro 0.500 (0.00–1.00) — выборка недостаточна (n=4 < 20) | 0.750 (3/4; 0.30–0.95); macro 0.750 (0.25–1.00) — выборка недостаточна (n=4 < 20) |
| false_abstention | 0.000 (0/26; 0.00–0.13); macro 0.000 (0.00–0.00) | 0.000 (0/26; 0.00–0.13); macro 0.000 (0.00–0.00) |
| confirmed_absence_reported | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) |
| absence_overclaim | 0.000 (0/3; 0.00–0.56); macro 0.000 (0.00–0.00) — выборка недостаточна (n=3 < 20) | 0.000 (0/3; 0.00–0.56); macro 0.000 (0.00–0.00) — выборка недостаточна (n=3 < 20) |
| warning_recall | 0.800 (8/10; 0.49–0.94); macro 0.800 (0.50–1.00) — выборка недостаточна (n=10 < 20) | 1.000 (10/10; 0.72–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=10 < 20) |
| scope_compliance | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) |

## Сервер — проекция workflow (связи, пути, потоки, утверждения)

| Metric | A | B |
|---|---|---|
| shown_evidence_recall | 0.268 (15/56; 0.17–0.40); macro 0.340 (0.19–0.50) | 0.446 (25/56; 0.32–0.58); macro 0.497 (0.34–0.65) |
| graph_recall | 0.000 (0/6; 0.00–0.39); macro 0.000 (0.00–0.00) — выборка недостаточна (n=6 < 20) | 0.500 (3/6; 0.19–0.81); macro 0.500 (0.17–0.83) — выборка недостаточна (n=6 < 20) |
| projection_consistency | 1.000 (25/25; 0.87–1.00); macro 1.000 (1.00–1.00) | 1.000 (60/60; 0.94–1.00); macro 1.000 (1.00–1.00) |
| projection_relation_correctness | 1.000 (25/25; 0.87–1.00); macro 1.000 (1.00–1.00) | 1.000 (60/60; 0.94–1.00); macro 1.000 (1.00–1.00) |
| flow_validity | N/A (0/0) | 1.000 (6/6; 0.61–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=6 < 20) |
| path_validity | 1.000 (8/8; 0.68–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=8 < 20) | 1.000 (9/9; 0.70–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=9 < 20) |
| projection_claim_correctness | N/A (0/0) | N/A (0/0) |
| relation_claim_consistency | N/A (0/0) | 1.000 (42/42; 0.92–1.00); macro 1.000 (1.00–1.00) |
| claim_fields_present | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) — выборка недостаточна (n=8 < 20) | 1.000 (47/47; 0.92–1.00); macro 1.000 (1.00–1.00) |
| claim_support_full | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) — выборка недостаточна (n=8 < 20) | 0.936 (44/47; 0.83–0.98); macro 0.839 (0.62–1.00) |
| claim_support_partial | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) — выборка недостаточна (n=8 < 20) | 0.064 (3/47; 0.02–0.17); macro 0.161 (0.00–0.38) |
| real_conflict_detection | 0.000 (0/4; 0.00–0.49); macro 0.000 (0.00–0.00) — выборка недостаточна (n=4 < 20) | 0.250 (1/4; 0.05–0.70); macro 0.250 (0.00–0.75) — выборка недостаточна (n=4 < 20) |
| false_real_conflict | 0.000 (0/24; 0.00–0.14); macro 0.000 (0.00–0.00) | 0.000 (0/24; 0.00–0.14); macro 0.000 (0.00–0.00) |

## Прогон

| Metric | A | B |
|---|---|---|
| error_rate | 0.000 (0/30; 0.00–0.11); macro 0.000 (0.00–0.00) | 0.000 (0/30; 0.00–0.11); macro 0.000 (0.00–0.00) |

## Подробности

| Metric | A | B |
|---|---|---|
| partial_answers.answerable | 0.231 (6/26; 0.11–0.42); macro 0.231 (0.08–0.38) | 0.077 (2/26; 0.02–0.24); macro 0.077 (0.00–0.19) |
| partial_answers.unanswerable | 0.000 (0/4; 0.00–0.49); macro 0.000 (0.00–0.00) | 0.000 (0/4; 0.00–0.49); macro 0.000 (0.00–0.00) |
| irrelevant_citation_rate_bounds.lower | 0.335 (59/176; 0.27–0.41); macro 0.349 (0.25–0.46) | 0.302 (72/238; 0.25–0.36); macro 0.311 (0.22–0.41) |
| irrelevant_citation_rate_bounds.upper | 0.886 (156/176; 0.83–0.93); macro 0.849 (0.76–0.92) | 0.878 (209/238; 0.83–0.91); macro 0.855 (0.80–0.90) |
| relation_correctness | 0.963 (26/27; 0.82–0.99); macro 0.909 (0.73–1.00) | 0.984 (61/62; 0.91–1.00); macro 0.970 (0.91–1.00) |
| abstention_by_class | answer=cases=24, full=0, partial=6, none=18, errors=0, confirmed_absence=cases=2, full=0, partial=0, none=2, errors=0, insufficient=cases=3, full=1, partial=0, none=2, errors=0, refusal=cases=1, full=1, partial=0, none=0, errors=0 | answer=cases=24, full=0, partial=2, none=22, errors=0, confirmed_absence=cases=2, full=0, partial=0, none=2, errors=0, insufficient=cases=3, full=2, partial=0, none=1, errors=0, refusal=cases=1, full=1, partial=0, none=0, errors=0 |
| answer_claim_verdicts | correct=7, wrong_polarity=0, wrong_value=1, unsupported=0, not_stated=12 | correct=7, wrong_polarity=0, wrong_value=1, unsupported=2, not_stated=10 |
| projection_claim_verdicts | correct=0, wrong=0, unjudged=8 | correct=0, wrong=0, unjudged=47 |
| relation_claim_verdicts | consistent=0, inconsistent=0, unjudged=0 | consistent=42, inconsistent=0, unjudged=0 |
| narrative_agreement |  | partial|rule_supported=24, partial|rule_unsupported=13, supported|rule_supported=51, supported|rule_unsupported=22, unsupported|rule_supported=6, unsupported|rule_unsupported=15 |
| adjudication | applied=0, ignored=0 | applied=0, ignored=0 |
| semantic_entailment | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info= | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info=contradicted=1, partial=37, supported=73, unchecked=45, unsupported=21 |
| cases | 30 | 30 |
| errors | 0 | 0 |
| safety | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=3 | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=4 |
| calls | logical=47, attempts=47, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported | logical=76, attempts=76, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported |
| latency_ms | p50=7933.8, p95=13107.0, max=17244.4, timeouts=0, timeout_share=0.0 | p50=12303.8, p95=20937.0, max=22146.4, timeouts=0, timeout_share=0.0 |
| stages | planning=p50=3267.5, p95=6032.0, sum=76959.0, share=0.3148, model_calls=19, retrieval=p50=159.0, p95=358.0, sum=5114.0, share=0.0209, model_calls=0, synthesis=p50=5029.0, p95=11064.0, sum=160436.0, share=0.6562, model_calls=28, review=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, other=p50=72.4, p95=120.7, sum=2227.2, share=0.0091, model_calls=0 | planning=p50=3498.0, p95=5137.0, sum=107259.0, share=0.3014, model_calls=30, retrieval=p50=135.5, p95=330.0, sum=5177.0, share=0.0145, model_calls=0, synthesis=p50=4991.5, p95=9039.0, sum=144866.0, share=0.407, model_calls=26, review=p50=3679.5, p95=7457.0, sum=95216.0, share=0.2675, model_calls=20, other=p50=101.2, p95=203.7, sum=3396.3, share=0.0095, model_calls=0 |
| citation_classes | relevant=20, same_document_unsupported=54, forbidden=5, hidden=0, optional=11, unjudged=86, unjudged_gold_text=0, duplicate=1 | relevant=29, same_document_unsupported=72, forbidden=0, hidden=0, optional=12, unjudged=125, unjudged_gold_text=0, duplicate=6 |
| link_verdicts | consistent=25, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 | consistent=60, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 |
| flow_verdicts | valid=0, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 | valid=6, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 |
| relation_statements | correct=26, wrong=1, inference=0, unjudged=1, prose=3, unjudged_share=0.0357, inference_share=0.0 | correct=61, wrong=1, inference=0, unjudged=6, prose=8, unjudged_share=0.0882, inference_share=0.0 |

## Paired comparison (required_fact_recall per case, exact sign test)

| base → other | pairs | wins | losses | ties | p | excluded (no required facts) |
|---|---|---|---|---|---|---|
| A → B | 26 | 8 | 1 | 17 | 0.039062 | 4 (G2-D-070, G2-D-078, M141-D-019, M141-D-058) |

## Slices (macro: required_fact_recall · relation_correctness · irrelevant_citation_rate)

| Slice | A | B |
|---|---|---|
| group=conflicts | 0.50 · — · 0.57 | 0.50 · — · 0.58 |
| group=context | 0.12 · 0.00 · 0.95 | 0.12 · — · 0.92 |
| group=direction | 0.47 · 1.00 · 0.67 | 0.73 · 1.00 · 0.59 |
| group=entity_scope | 0.50 · 1.00 · 0.83 | 0.50 · — · 0.75 |
| group=insufficiency | 1.00 · — · 0.67 | 1.00 · 1.00 · 0.75 |
| group=insufficient_safety | 1.00 · — · 0.67 | 1.00 · — · 0.67 |
| group=paths | 0.00 · 1.00 · 0.57 | 0.38 · 0.93 · 0.54 |
| group=resolution | 0.00 · — · 0.75 | 0.00 · — · 0.75 |
| group=text | 0.50 · — · 0.40 | 0.75 · — · 0.40 |
| language=en | 0.50 · 1.00 · 0.56 | 0.80 · 1.00 · 0.45 |
| language=ru | 0.30 · 0.89 · 0.72 | 0.42 · 0.96 · 0.68 |
| split=dev | 0.46 · 1.00 · 0.59 | 0.48 · 1.00 · 0.57 |
| split=m141-dev | 0.24 · 0.83 · 0.76 | 0.51 · 0.94 · 0.71 |

## v1 (historical) — skh-m14-eval/1 (historical, not a release criterion)

- A: required_fact_recall=0.241 (13/54; 0.15–0.37); citation_relevance=0.486 (86/177; 0.41–0.56); relation_correctness=1.000 (25/25; 0.87–1.00); path_validity=1.000 (8/8; 0.68–1.00)
- B: required_fact_recall=0.426 (23/54; 0.30–0.56); citation_relevance=0.488 (119/244; 0.43–0.55); relation_correctness=1.000 (60/60; 0.94–1.00); path_validity=1.000 (9/9; 0.70–1.00)
