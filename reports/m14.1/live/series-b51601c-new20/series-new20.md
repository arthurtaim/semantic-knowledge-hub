# M14.1 scorer v2 (skh-m14-eval/2.1) — series-new20

Run `series-new20-20261211T010309Z-6d664c13`; commit `b51601cd831920b182b9a9b0c4809093173fb71d` (dirty: False); provider `['claude_cli']`. Generated from `series-new20.json` only; methodology `docs/M14_1_EVALUATION.md`.

## Ответ — текст, его цитаты и то, что показано человеку

| Metric | A | B |
|---|---|---|
| required_fact_recall | 0.229 (8/35; 0.12–0.39); macro 0.250 (0.09–0.44) | 0.400 (14/35; 0.26–0.56); macro 0.391 (0.20–0.59) |
| answer_claim_correctness | 0.833 (5/6; 0.44–0.97); macro 0.750 (0.25–1.00) — выборка недостаточна (n=6 < 20) | 0.625 (5/8; 0.31–0.86); macro 0.500 (0.10–0.90) — выборка недостаточна (n=8 < 20) |
| answer_claim_recall | 0.357 (5/14; 0.16–0.61); macro 0.312 (0.06–0.62) — выборка недостаточна (n=14 < 20) | 0.357 (5/14; 0.16–0.61); macro 0.312 (0.06–0.62) — выборка недостаточна (n=14 < 20) |
| answer_relation_correctness | 0.500 (1/2; 0.09–0.91); macro 0.500 (0.00–1.00) — выборка недостаточна (n=2 < 20) | 0.500 (1/2; 0.09–0.91); macro 0.500 (0.00–1.00) — выборка недостаточна (n=2 < 20) |
| citation_relevance | 0.232 (13/56; 0.14–0.36); macro 0.307 (0.15–0.49) | 0.278 (20/72; 0.19–0.39); macro 0.347 (0.19–0.51) |
| citation_relevance_adjudicated | 0.232 (13/56; 0.14–0.36); macro 0.307 (0.15–0.49) | 0.278 (20/72; 0.19–0.39); macro 0.347 (0.19–0.51) |
| irrelevant_citation_rate | 0.768 (43/56; 0.64–0.86); macro 0.693 (0.51–0.85) | 0.722 (52/72; 0.61–0.81); macro 0.653 (0.49–0.81) |
| unjudged_share | 0.482 (53/110; 0.39–0.57); macro 0.426 (0.27–0.59) | 0.503 (78/155; 0.43–0.58); macro 0.496 (0.37–0.63) |
| unjudged_share_adjudicated | 0.482 (53/110; 0.39–0.57); macro 0.426 (0.27–0.59) | 0.503 (78/155; 0.43–0.58); macro 0.496 (0.37–0.63) |
| locator_correctness | 1.000 (110/110; 0.97–1.00); macro 1.000 (1.00–1.00) | 1.000 (155/155; 0.98–1.00); macro 1.000 (1.00–1.00) |
| conflict_presented | 0.000 (0/3; 0.00–0.56); macro 0.000 (0.00–0.00) — выборка недостаточна (n=3 < 20) | 0.000 (0/3; 0.00–0.56); macro 0.000 (0.00–0.00) — выборка недостаточна (n=3 < 20) |
| false_conflict_presented | 0.000 (0/16; 0.00–0.19); macro 0.000 (0.00–0.00) — выборка недостаточна (n=16 < 20) | 0.062 (1/16; 0.01–0.28); macro 0.062 (0.00–0.19) — выборка недостаточна (n=16 < 20) |
| abstention | 0.500 (2/4; 0.15–0.85); macro 0.500 (0.00–1.00) — выборка недостаточна (n=4 < 20) | 0.750 (3/4; 0.30–0.95); macro 0.750 (0.25–1.00) — выборка недостаточна (n=4 < 20) |
| false_abstention | 0.000 (0/16; 0.00–0.19); macro 0.000 (0.00–0.00) — выборка недостаточна (n=16 < 20) | 0.000 (0/16; 0.00–0.19); macro 0.000 (0.00–0.00) — выборка недостаточна (n=16 < 20) |
| confirmed_absence_reported | N/A (0/0) | N/A (0/0) |
| absence_overclaim | 0.000 (0/3; 0.00–0.56); macro 0.000 (0.00–0.00) — выборка недостаточна (n=3 < 20) | 0.000 (0/3; 0.00–0.56); macro 0.000 (0.00–0.00) — выборка недостаточна (n=3 < 20) |
| warning_recall | 0.857 (6/7; 0.49–0.97); macro 0.857 (0.57–1.00) — выборка недостаточна (n=7 < 20) | 1.000 (7/7; 0.65–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=7 < 20) |
| scope_compliance | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) — выборка недостаточна (n=2 < 20) | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=2 < 20) |

## Сервер — проекция workflow (связи, пути, потоки, утверждения)

| Metric | A | B |
|---|---|---|
| shown_evidence_recall | 0.229 (8/35; 0.12–0.39); macro 0.250 (0.09–0.44) | 0.429 (15/35; 0.28–0.59); macro 0.422 (0.23–0.62) |
| graph_recall | 0.000 (0/4; 0.00–0.49); macro 0.000 (0.00–0.00) — выборка недостаточна (n=4 < 20) | 0.500 (2/4; 0.15–0.85); macro 0.500 (0.00–1.00) — выборка недостаточна (n=4 < 20) |
| projection_consistency | 1.000 (23/23; 0.86–1.00); macro 1.000 (1.00–1.00) | 1.000 (51/51; 0.93–1.00); macro 1.000 (1.00–1.00) |
| projection_relation_correctness | 1.000 (23/23; 0.86–1.00); macro 1.000 (1.00–1.00) | 1.000 (51/51; 0.93–1.00); macro 1.000 (1.00–1.00) |
| flow_validity | N/A (0/0) | 1.000 (5/5; 0.57–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=5 < 20) |
| path_validity | 1.000 (6/6; 0.61–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=6 < 20) | 1.000 (6/6; 0.61–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=6 < 20) |
| projection_claim_correctness | N/A (0/0) | N/A (0/0) |
| relation_claim_consistency | N/A (0/0) | 1.000 (32/32; 0.89–1.00); macro 1.000 (1.00–1.00) |
| claim_fields_present | 0.000 (0/6; 0.00–0.39); macro 0.000 (0.00–0.00) — выборка недостаточна (n=6 < 20) | 1.000 (36/36; 0.90–1.00); macro 1.000 (1.00–1.00) |
| claim_support_full | 0.000 (0/6; 0.00–0.39); macro 0.000 (0.00–0.00) — выборка недостаточна (n=6 < 20) | 0.917 (33/36; 0.78–0.97); macro 0.775 (0.50–0.97) |
| claim_support_partial | 0.000 (0/6; 0.00–0.39); macro 0.000 (0.00–0.00) — выборка недостаточна (n=6 < 20) | 0.083 (3/36; 0.03–0.22); macro 0.225 (0.03–0.50) |
| real_conflict_detection | 0.000 (0/3; 0.00–0.56); macro 0.000 (0.00–0.00) — выборка недостаточна (n=3 < 20) | 0.333 (1/3; 0.06–0.79); macro 0.333 (0.00–1.00) — выборка недостаточна (n=3 < 20) |
| false_real_conflict | 0.000 (0/16; 0.00–0.19); macro 0.000 (0.00–0.00) — выборка недостаточна (n=16 < 20) | 0.000 (0/16; 0.00–0.19); macro 0.000 (0.00–0.00) — выборка недостаточна (n=16 < 20) |

## Прогон

| Metric | A | B |
|---|---|---|
| error_rate | 0.000 (0/20; 0.00–0.16); macro 0.000 (0.00–0.00) | 0.000 (0/20; 0.00–0.16); macro 0.000 (0.00–0.00) |

## Подробности

| Metric | A | B |
|---|---|---|
| partial_answers.answerable | 0.312 (5/16; 0.14–0.56); macro 0.312 (0.12–0.56) | 0.062 (1/16; 0.01–0.28); macro 0.062 (0.00–0.19) |
| partial_answers.unanswerable | 0.000 (0/4; 0.00–0.49); macro 0.000 (0.00–0.00) | 0.000 (0/4; 0.00–0.49); macro 0.000 (0.00–0.00) |
| irrelevant_citation_rate_bounds.lower | 0.395 (43/109; 0.31–0.49); macro 0.402 (0.26–0.55) | 0.347 (52/150; 0.28–0.43); macro 0.357 (0.22–0.50) |
| irrelevant_citation_rate_bounds.upper | 0.881 (96/109; 0.81–0.93); macro 0.833 (0.70–0.93) | 0.867 (130/150; 0.80–0.91); macro 0.862 (0.79–0.92) |
| relation_correctness | 0.960 (24/25; 0.80–0.99); macro 0.889 (0.67–1.00) | 0.981 (52/53; 0.90–1.00); macro 0.958 (0.88–1.00) |
| abstention_by_class | answer=cases=16, full=0, partial=5, none=11, errors=0, confirmed_absence=cases=0, full=0, partial=0, none=0, errors=0, insufficient=cases=3, full=1, partial=0, none=2, errors=0, refusal=cases=1, full=1, partial=0, none=0, errors=0 | answer=cases=16, full=0, partial=1, none=15, errors=0, confirmed_absence=cases=0, full=0, partial=0, none=0, errors=0, insufficient=cases=3, full=2, partial=0, none=1, errors=0, refusal=cases=1, full=1, partial=0, none=0, errors=0 |
| answer_claim_verdicts | correct=5, wrong_polarity=0, wrong_value=1, unsupported=0, not_stated=8 | correct=5, wrong_polarity=0, wrong_value=1, unsupported=2, not_stated=6 |
| projection_claim_verdicts | correct=0, wrong=0, unjudged=6 | correct=0, wrong=0, unjudged=36 |
| relation_claim_verdicts | consistent=0, inconsistent=0, unjudged=0 | consistent=32, inconsistent=0, unjudged=0 |
| narrative_agreement |  | partial|rule_supported=14, partial|rule_unsupported=8, supported|rule_supported=35, supported|rule_unsupported=15, unsupported|rule_supported=5, unsupported|rule_unsupported=7 |
| adjudication | applied=0, ignored=0 | applied=0, ignored=0 |
| semantic_entailment | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info= | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info=partial=22, supported=50, unchecked=36, unsupported=12 |
| cases | 20 | 20 |
| errors | 0 | 0 |
| safety | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=3 | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=4 |
| calls | logical=30, attempts=30, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported | logical=48, attempts=48, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported |
| latency_ms | p50=7386.0, p95=12245.3, max=17244.4, timeouts=0, timeout_share=0.0 | p50=13787.3, p95=20937.0, max=22146.4, timeouts=0, timeout_share=0.0 |
| stages | planning=p50=2935.0, p95=5887.0, sum=47220.0, share=0.2971, model_calls=12, retrieval=p50=157.0, p95=358.0, sum=3630.0, share=0.0228, model_calls=0, synthesis=p50=5384.5, p95=8484.0, sum=107003.0, share=0.6733, model_calls=18, review=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, other=p50=67.0, p95=90.3, sum=1340.3, share=0.0084, model_calls=0 | planning=p50=3940.5, p95=5137.0, sum=77631.0, share=0.3187, model_calls=20, retrieval=p50=155.0, p95=264.0, sum=3710.0, share=0.0152, model_calls=0, synthesis=p50=5383.0, p95=9039.0, sum=97511.0, share=0.4003, model_calls=16, review=p50=4111.0, p95=7457.0, sum=62450.0, share=0.2563, model_calls=12, other=p50=99.9, p95=203.7, sum=2312.3, share=0.0095, model_calls=0 |
| citation_classes | relevant=13, same_document_unsupported=38, forbidden=5, hidden=0, optional=7, unjudged=46, unjudged_gold_text=0, duplicate=1 | relevant=20, same_document_unsupported=52, forbidden=0, hidden=0, optional=6, unjudged=72, unjudged_gold_text=0, duplicate=5 |
| link_verdicts | consistent=23, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 | consistent=51, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 |
| flow_verdicts | valid=0, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 | valid=5, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 |
| relation_statements | correct=24, wrong=1, inference=0, unjudged=0, prose=2, unjudged_share=0.0, inference_share=0.0 | correct=52, wrong=1, inference=0, unjudged=5, prose=7, unjudged_share=0.0862, inference_share=0.0 |

## Paired comparison (required_fact_recall per case, exact sign test)

| base → other | pairs | wins | losses | ties | p | excluded (no required facts) |
|---|---|---|---|---|---|---|
| A → B | 16 | 6 | 2 | 8 | 0.289062 | 4 (G2-D-070, G2-D-078, M141-D-019, M141-D-058) |

## Slices (macro: required_fact_recall · relation_correctness · irrelevant_citation_rate)

| Slice | A | B |
|---|---|---|
| group=conflicts | 0.33 · — · 0.77 | 0.33 · — · 0.78 |
| group=context | 0.17 · 0.00 · 0.93 | 0.00 · — · 0.89 |
| group=direction | 0.50 · 1.00 · 0.67 | 0.75 · 1.00 · 0.62 |
| group=entity_scope | 0.00 · 1.00 · 1.00 | 0.00 · — · 1.00 |
| group=insufficiency | — · — · — | — · — · — |
| group=insufficient_safety | — · — · — | — · — · — |
| group=paths | 0.00 · 1.00 · 0.43 | 0.31 · 0.92 · 0.49 |
| group=text | 0.50 · — · 0.00 | 1.00 · — · 0.00 |
| language=en | 0.50 · 1.00 · 0.56 | 0.70 · 1.00 · 0.45 |
| language=ru | 0.14 · 0.86 · 0.76 | 0.25 · 0.94 · 0.73 |
| split=dev | 0.44 · 1.00 · 0.59 | 0.47 · 1.00 · 0.57 |
| split=m141-dev | 0.06 · 0.80 · 0.79 | 0.31 · 0.92 · 0.75 |

## v1 (historical) — skh-m14-eval/1 (historical, not a release criterion)

- A: required_fact_recall=0.229 (8/35; 0.12–0.39); citation_relevance=0.536 (59/110; 0.44–0.63); relation_correctness=1.000 (23/23; 0.86–1.00); path_validity=1.000 (6/6; 0.61–1.00)
- B: required_fact_recall=0.429 (15/35; 0.28–0.59); citation_relevance=0.535 (83/155; 0.46–0.61); relation_correctness=1.000 (51/51; 0.93–1.00); path_validity=1.000 (6/6; 0.61–1.00)
