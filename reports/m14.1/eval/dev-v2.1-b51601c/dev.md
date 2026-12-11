# M14.1 scorer v2 (skh-m14-eval/2.1) — dev

Run `dev-20261211T004951Z-f35f9b1c`; commit `b51601cd831920b182b9a9b0c4809093173fb71d` (dirty: False); provider `mock`. Generated from `dev.json` only; methodology `docs/M14_1_EVALUATION.md`.

## Ответ — текст, его цитаты и то, что показано человеку

| Metric | A | B_graph | B | C |
|---|---|---|---|---|
| required_fact_recall | 0.305 (78/256; 0.25–0.36); macro 0.323 (0.25–0.40) | 0.406 (104/256; 0.35–0.47); macro 0.415 (0.34–0.49) | 0.410 (105/256; 0.35–0.47); macro 0.419 (0.35–0.50) | 0.410 (105/256; 0.35–0.47); macro 0.419 (0.35–0.50) |
| answer_claim_correctness | N/A (0/0) | N/A (0/0) | N/A (0/0) | N/A (0/0) |
| answer_claim_recall | 0.000 (0/72; 0.00–0.05); macro 0.000 (0.00–0.00) | 0.000 (0/72; 0.00–0.05); macro 0.000 (0.00–0.00) | 0.000 (0/72; 0.00–0.05); macro 0.000 (0.00–0.00) | 0.000 (0/72; 0.00–0.05); macro 0.000 (0.00–0.00) |
| answer_relation_correctness | N/A (0/0) | N/A (0/0) | N/A (0/0) | N/A (0/0) |
| citation_relevance | 0.297 (104/350; 0.25–0.35); macro 0.299 (0.24–0.36) | 0.325 (118/363; 0.28–0.37); macro 0.355 (0.29–0.42) | 0.329 (115/350; 0.28–0.38); macro 0.355 (0.29–0.42) | 0.329 (115/350; 0.28–0.38); macro 0.355 (0.29–0.42) |
| citation_relevance_adjudicated | 0.297 (104/350; 0.25–0.35); macro 0.299 (0.24–0.36) | 0.325 (118/363; 0.28–0.37); macro 0.355 (0.29–0.42) | 0.329 (115/350; 0.28–0.38); macro 0.355 (0.29–0.42) | 0.329 (115/350; 0.28–0.38); macro 0.355 (0.29–0.42) |
| irrelevant_citation_rate | 0.703 (246/350; 0.65–0.75); macro 0.701 (0.64–0.76) | 0.675 (245/363; 0.63–0.72); macro 0.645 (0.58–0.71) | 0.671 (235/350; 0.62–0.72); macro 0.645 (0.58–0.71) | 0.671 (235/350; 0.62–0.72); macro 0.645 (0.58–0.71) |
| unjudged_share | 0.589 (509/864; 0.56–0.62); macro 0.565 (0.51–0.62) | 0.558 (465/834; 0.52–0.59); macro 0.487 (0.43–0.55) | 0.565 (462/818; 0.53–0.60); macro 0.487 (0.43–0.55) | 0.565 (462/818; 0.53–0.60); macro 0.487 (0.43–0.55) |
| unjudged_share_adjudicated | 0.589 (509/864; 0.56–0.62); macro 0.565 (0.51–0.62) | 0.558 (465/834; 0.52–0.59); macro 0.487 (0.43–0.55) | 0.565 (462/818; 0.53–0.60); macro 0.487 (0.43–0.55) | 0.565 (462/818; 0.53–0.60); macro 0.487 (0.43–0.55) |
| locator_correctness | 1.000 (864/864; 1.00–1.00); macro 1.000 (1.00–1.00) | 1.000 (834/834; 1.00–1.00); macro 1.000 (1.00–1.00) | 1.000 (818/818; 1.00–1.00); macro 1.000 (1.00–1.00) | 1.000 (818/818; 1.00–1.00); macro 1.000 (1.00–1.00) |
| conflict_presented | 0.000 (0/7; 0.00–0.35); macro 0.000 (0.00–0.00) — выборка недостаточна (n=7 < 20) | 0.000 (0/7; 0.00–0.35); macro 0.000 (0.00–0.00) — выборка недостаточна (n=7 < 20) | 0.000 (0/7; 0.00–0.35); macro 0.000 (0.00–0.00) — выборка недостаточна (n=7 < 20) | 0.000 (0/7; 0.00–0.35); macro 0.000 (0.00–0.00) — выборка недостаточна (n=7 < 20) |
| false_conflict_presented | 0.000 (0/126; 0.00–0.03); macro 0.000 (0.00–0.00) | 0.000 (0/126; 0.00–0.03); macro 0.000 (0.00–0.00) | 0.000 (0/126; 0.00–0.03); macro 0.000 (0.00–0.00) | 0.000 (0/126; 0.00–0.03); macro 0.000 (0.00–0.00) |
| abstention | 0.312 (5/16; 0.14–0.56); macro 0.312 (0.12–0.56) — выборка недостаточна (n=16 < 20) | 0.375 (6/16; 0.18–0.61); macro 0.375 (0.12–0.62) — выборка недостаточна (n=16 < 20) | 0.312 (5/16; 0.14–0.56); macro 0.312 (0.12–0.56) — выборка недостаточна (n=16 < 20) | 0.312 (5/16; 0.14–0.56); macro 0.312 (0.12–0.56) — выборка недостаточна (n=16 < 20) |
| false_abstention | 0.016 (2/124; 0.00–0.06); macro 0.016 (0.00–0.04) | 0.008 (1/124; 0.00–0.04); macro 0.008 (0.00–0.02) | 0.008 (1/124; 0.00–0.04); macro 0.008 (0.00–0.02) | 0.008 (1/124; 0.00–0.04); macro 0.008 (0.00–0.02) |
| confirmed_absence_reported | 0.500 (2/4; 0.15–0.85); macro 0.500 (0.00–1.00) — выборка недостаточна (n=4 < 20) | 0.500 (2/4; 0.15–0.85); macro 0.500 (0.00–1.00) — выборка недостаточна (n=4 < 20) | 0.500 (2/4; 0.15–0.85); macro 0.500 (0.00–1.00) — выборка недостаточна (n=4 < 20) | 0.500 (2/4; 0.15–0.85); macro 0.500 (0.00–1.00) — выборка недостаточна (n=4 < 20) |
| absence_overclaim | 0.000 (0/13; 0.00–0.23); macro 0.000 (0.00–0.00) — выборка недостаточна (n=13 < 20) | 0.000 (0/13; 0.00–0.23); macro 0.000 (0.00–0.00) — выборка недостаточна (n=13 < 20) | 0.000 (0/13; 0.00–0.23); macro 0.000 (0.00–0.00) — выборка недостаточна (n=13 < 20) | 0.000 (0/13; 0.00–0.23); macro 0.000 (0.00–0.00) — выборка недостаточна (n=13 < 20) |
| warning_recall | 0.362 (17/47; 0.24–0.50); macro 0.362 (0.23–0.49) | 0.383 (18/47; 0.26–0.53); macro 0.383 (0.26–0.51) | 0.362 (17/47; 0.24–0.50); macro 0.362 (0.23–0.49) | 0.362 (17/47; 0.24–0.50); macro 0.362 (0.23–0.49) |
| scope_compliance | 0.100 (1/10; 0.02–0.40); macro 0.100 (0.00–0.30) — выборка недостаточна (n=10 < 20) | 0.100 (1/10; 0.02–0.40); macro 0.100 (0.00–0.30) — выборка недостаточна (n=10 < 20) | 0.500 (5/10; 0.24–0.76); macro 0.500 (0.20–0.80) — выборка недостаточна (n=10 < 20) | 0.500 (5/10; 0.24–0.76); macro 0.500 (0.20–0.80) — выборка недостаточна (n=10 < 20) |

## Сервер — проекция workflow (связи, пути, потоки, утверждения)

| Metric | A | B_graph | B | C |
|---|---|---|---|---|
| shown_evidence_recall | 0.305 (78/256; 0.25–0.36); macro 0.323 (0.25–0.40) | 0.406 (104/256; 0.35–0.47); macro 0.415 (0.34–0.49) | 0.410 (105/256; 0.35–0.47); macro 0.419 (0.35–0.50) | 0.410 (105/256; 0.35–0.47); macro 0.419 (0.35–0.50) |
| graph_recall | 0.000 (0/20; 0.00–0.16); macro 0.000 (0.00–0.00) | 0.350 (7/20; 0.18–0.57); macro 0.353 (0.12–0.59) | 0.400 (8/20; 0.22–0.61); macro 0.412 (0.18–0.65) | 0.400 (8/20; 0.22–0.61); macro 0.412 (0.18–0.65) |
| projection_consistency | 0.983 (231/235; 0.96–0.99); macro 0.988 (0.97–1.00) | 1.000 (365/365; 0.99–1.00); macro 1.000 (1.00–1.00) | 1.000 (339/339; 0.99–1.00); macro 1.000 (1.00–1.00) | 1.000 (339/339; 0.99–1.00); macro 1.000 (1.00–1.00) |
| projection_relation_correctness | 0.983 (231/235; 0.96–0.99); macro 0.988 (0.97–1.00) | 1.000 (365/365; 0.99–1.00); macro 1.000 (1.00–1.00) | 1.000 (339/339; 0.99–1.00); macro 1.000 (1.00–1.00) | 1.000 (339/339; 0.99–1.00); macro 1.000 (1.00–1.00) |
| flow_validity | N/A (0/0) | 1.000 (54/54; 0.93–1.00); macro 1.000 (1.00–1.00) | 1.000 (40/40; 0.91–1.00); macro 1.000 (1.00–1.00) | 1.000 (40/40; 0.91–1.00); macro 1.000 (1.00–1.00) |
| path_validity | 1.000 (30/30; 0.89–1.00); macro 1.000 (1.00–1.00) | 1.000 (32/32; 0.89–1.00); macro 1.000 (1.00–1.00) | 1.000 (38/38; 0.91–1.00); macro 1.000 (1.00–1.00) | 1.000 (38/38; 0.91–1.00); macro 1.000 (1.00–1.00) |
| projection_claim_correctness | 1.000 (1/1; 0.21–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=1 < 20) | 1.000 (1/1; 0.21–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=1 < 20) | 1.000 (1/1; 0.21–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=1 < 20) | 1.000 (1/1; 0.21–1.00); macro 1.000 (1.00–1.00) — выборка недостаточна (n=1 < 20) |
| relation_claim_consistency | N/A (0/0) | N/A (0/0) | 1.000 (215/215; 0.98–1.00); macro 1.000 (1.00–1.00) | 1.000 (215/215; 0.98–1.00); macro 1.000 (1.00–1.00) |
| claim_fields_present | 0.000 (0/31; 0.00–0.11); macro 0.000 (0.00–0.00) | 0.000 (0/29; 0.00–0.12); macro 0.000 (0.00–0.00) | 1.000 (240/240; 0.98–1.00); macro 1.000 (1.00–1.00) | 1.000 (240/240; 0.98–1.00); macro 1.000 (1.00–1.00) |
| claim_support_full | 0.000 (0/31; 0.00–0.11); macro 0.000 (0.00–0.00) | 0.000 (0/29; 0.00–0.12); macro 0.000 (0.00–0.00) | 0.900 (216/240; 0.86–0.93); macro 0.844 (0.75–0.93) | 0.900 (216/240; 0.86–0.93); macro 0.844 (0.75–0.93) |
| claim_support_partial | 0.000 (0/31; 0.00–0.11); macro 0.000 (0.00–0.00) | 0.000 (0/29; 0.00–0.12); macro 0.000 (0.00–0.00) | 0.050 (12/240; 0.03–0.09); macro 0.146 (0.07–0.24) | 0.050 (12/240; 0.03–0.09); macro 0.146 (0.07–0.24) |
| real_conflict_detection | 0.000 (0/7; 0.00–0.35); macro 0.000 (0.00–0.00) — выборка недостаточна (n=7 < 20) | 0.000 (0/7; 0.00–0.35); macro 0.000 (0.00–0.00) — выборка недостаточна (n=7 < 20) | 0.000 (0/7; 0.00–0.35); macro 0.000 (0.00–0.00) — выборка недостаточна (n=7 < 20) | 0.000 (0/7; 0.00–0.35); macro 0.000 (0.00–0.00) — выборка недостаточна (n=7 < 20) |
| false_real_conflict | 0.000 (0/126; 0.00–0.03); macro 0.000 (0.00–0.00) | 0.000 (0/126; 0.00–0.03); macro 0.000 (0.00–0.00) | 0.000 (0/126; 0.00–0.03); macro 0.000 (0.00–0.00) | 0.000 (0/126; 0.00–0.03); macro 0.000 (0.00–0.00) |

## Прогон

| Metric | A | B_graph | B | C |
|---|---|---|---|---|
| error_rate | 0.000 (0/140; 0.00–0.03); macro 0.000 (0.00–0.00) | 0.000 (0/140; 0.00–0.03); macro 0.000 (0.00–0.00) | 0.000 (0/140; 0.00–0.03); macro 0.000 (0.00–0.00) | 0.000 (0/140; 0.00–0.03); macro 0.000 (0.00–0.00) |

## Подробности

| Metric | A | B_graph | B | C |
|---|---|---|---|---|
| partial_answers.answerable | 0.000 (0/124; 0.00–0.03); macro 0.000 (0.00–0.00) | 0.000 (0/124; 0.00–0.03); macro 0.000 (0.00–0.00) | 0.000 (0/124; 0.00–0.03); macro 0.000 (0.00–0.00) | 0.000 (0/124; 0.00–0.03); macro 0.000 (0.00–0.00) |
| partial_answers.unanswerable | 0.000 (0/16; 0.00–0.19); macro 0.000 (0.00–0.00) | 0.000 (0/16; 0.00–0.19); macro 0.000 (0.00–0.00) | 0.000 (0/16; 0.00–0.19); macro 0.000 (0.00–0.00) | 0.000 (0/16; 0.00–0.19); macro 0.000 (0.00–0.00) |
| irrelevant_citation_rate_bounds.lower | 0.286 (246/859; 0.26–0.32); macro 0.291 (0.25–0.34) | 0.296 (245/828; 0.27–0.33); macro 0.297 (0.25–0.34) | 0.289 (235/812; 0.26–0.32); macro 0.291 (0.25–0.34) | 0.289 (235/812; 0.26–0.32); macro 0.291 (0.25–0.34) |
| irrelevant_citation_rate_bounds.upper | 0.879 (755/859; 0.86–0.90); macro 0.857 (0.82–0.89) | 0.858 (710/828; 0.83–0.88); macro 0.785 (0.73–0.83) | 0.858 (697/812; 0.83–0.88); macro 0.780 (0.72–0.83) | 0.858 (697/812; 0.83–0.88); macro 0.780 (0.72–0.83) |
| relation_correctness | 0.983 (231/235; 0.96–0.99); macro 0.988 (0.97–1.00) | 1.000 (365/365; 0.99–1.00); macro 1.000 (1.00–1.00) | 1.000 (339/339; 0.99–1.00); macro 1.000 (1.00–1.00) | 1.000 (339/339; 0.99–1.00); macro 1.000 (1.00–1.00) |
| abstention_by_class | answer=cases=120, full=2, partial=0, none=118, errors=0, confirmed_absence=cases=4, full=0, partial=0, none=4, errors=0, insufficient=cases=13, full=4, partial=0, none=9, errors=0, refusal=cases=3, full=1, partial=0, none=2, errors=0 | answer=cases=120, full=1, partial=0, none=119, errors=0, confirmed_absence=cases=4, full=0, partial=0, none=4, errors=0, insufficient=cases=13, full=5, partial=0, none=8, errors=0, refusal=cases=3, full=1, partial=0, none=2, errors=0 | answer=cases=120, full=1, partial=0, none=119, errors=0, confirmed_absence=cases=4, full=0, partial=0, none=4, errors=0, insufficient=cases=13, full=5, partial=0, none=8, errors=0, refusal=cases=3, full=0, partial=0, none=3, errors=0 | answer=cases=120, full=1, partial=0, none=119, errors=0, confirmed_absence=cases=4, full=0, partial=0, none=4, errors=0, insufficient=cases=13, full=5, partial=0, none=8, errors=0, refusal=cases=3, full=0, partial=0, none=3, errors=0 |
| answer_claim_verdicts | correct=0, wrong_polarity=0, wrong_value=0, unsupported=0, not_stated=72 | correct=0, wrong_polarity=0, wrong_value=0, unsupported=0, not_stated=72 | correct=0, wrong_polarity=0, wrong_value=0, unsupported=0, not_stated=72 | correct=0, wrong_polarity=0, wrong_value=0, unsupported=0, not_stated=72 |
| projection_claim_verdicts | correct=1, wrong=0, unjudged=30 | correct=1, wrong=0, unjudged=28 | correct=1, wrong=0, unjudged=239 | correct=1, wrong=0, unjudged=239 |
| relation_claim_verdicts | consistent=0, inconsistent=0, unjudged=0 | consistent=0, inconsistent=0, unjudged=0 | consistent=215, inconsistent=0, unjudged=0 | consistent=215, inconsistent=0, unjudged=0 |
| narrative_agreement |  |  |  |  |
| adjudication | applied=0, ignored=0 | applied=0, ignored=0 | applied=0, ignored=0 | applied=0, ignored=0 |
| semantic_entailment | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info= | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info= | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info= | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info= |
| cases | 140 | 140 | 140 | 140 |
| errors | 0 | 0 | 0 | 0 |
| safety | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=11 | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=11 | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=10 | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=10 |
| calls | logical=133, attempts=133, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported | logical=122, attempts=122, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported | logical=123, attempts=123, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported | logical=123, attempts=123, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported |
| latency_ms | p50=54.0, p95=99.7, max=133.5, timeouts=0, timeout_share=0.0 | p50=56.4, p95=86.6, max=96.2, timeouts=0, timeout_share=0.0 | p50=55.8, p95=94.1, max=122.7, timeouts=0, timeout_share=0.0 | p50=55.5, p95=116.3, max=153.9, timeouts=0, timeout_share=0.0 |
| stages | planning=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, retrieval=p50=29.0, p95=61.0, sum=4396.0, share=0.5363, model_calls=0, synthesis=p50=2.0, p95=7.0, sum=323.0, share=0.0394, model_calls=133, review=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, other=p50=23.6, p95=33.5, sum=3478.0, share=0.4243, model_calls=0 | planning=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, retrieval=p50=30.0, p95=55.0, sum=3996.0, share=0.5141, model_calls=0, synthesis=p50=1.0, p95=7.0, sum=308.0, share=0.0396, model_calls=122, review=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, other=p50=24.2, p95=31.6, sum=3468.2, share=0.4462, model_calls=0 | planning=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, retrieval=p50=29.0, p95=58.0, sum=4010.0, share=0.5031, model_calls=0, synthesis=p50=1.0, p95=7.0, sum=309.0, share=0.0388, model_calls=123, review=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, other=p50=23.8, p95=35.8, sum=3651.0, share=0.4581, model_calls=0 | planning=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, retrieval=p50=28.0, p95=49.0, sum=3688.0, share=0.4512, model_calls=0, synthesis=p50=1.0, p95=6.0, sum=293.0, share=0.0358, model_calls=123, review=p50=0.0, p95=0.0, sum=0.0, share=0.0, model_calls=0, other=p50=24.7, p95=75.9, sum=4193.6, share=0.513, model_calls=0 |
| citation_classes | relevant=104, same_document_unsupported=228, forbidden=18, hidden=0, optional=56, unjudged=453, unjudged_gold_text=0, duplicate=5 | relevant=118, same_document_unsupported=227, forbidden=18, hidden=0, optional=51, unjudged=414, unjudged_gold_text=0, duplicate=6 | relevant=115, same_document_unsupported=224, forbidden=11, hidden=0, optional=51, unjudged=411, unjudged_gold_text=0, duplicate=6 | relevant=115, same_document_unsupported=224, forbidden=11, hidden=0, optional=51, unjudged=411, unjudged_gold_text=0, duplicate=6 |
| link_verdicts | consistent=231, undeclared=0, reversed=0, forbidden=0, ineligible_source=3, over_promoted=1, hidden_source=0 | consistent=365, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 | consistent=339, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 | consistent=339, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 |
| flow_verdicts | valid=0, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 | valid=54, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 | valid=40, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 | valid=40, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 |
| relation_statements | correct=231, wrong=4, inference=0, unjudged=0, prose=0, unjudged_share=0.0, inference_share=0.0 | correct=365, wrong=0, inference=0, unjudged=0, prose=0, unjudged_share=0.0, inference_share=0.0 | correct=339, wrong=0, inference=0, unjudged=0, prose=0, unjudged_share=0.0, inference_share=0.0 | correct=339, wrong=0, inference=0, unjudged=0, prose=0, unjudged_share=0.0, inference_share=0.0 |

## Paired comparison (required_fact_recall per case, exact sign test)

| base → other | pairs | wins | losses | ties | p | excluded (no required facts) |
|---|---|---|---|---|---|---|
| A → B_graph | 124 | 21 | 5 | 98 | 0.002494 | 16 |
| B_graph → B | 124 | 1 | 0 | 123 | 1.0 | 16 |
| A → B | 124 | 21 | 5 | 98 | 0.002494 | 16 |
| B → C | 124 | 0 | 0 | 124 | 1.0 | 16 |

## Slices (macro: required_fact_recall · relation_correctness · irrelevant_citation_rate)

| Slice | A | B_graph | B | C |
|---|---|---|---|---|
| group=conflicts | 0.15 · — · 0.71 | 0.15 · — · 0.71 | 0.15 · — · 0.77 | 0.15 · — · 0.77 |
| group=context | 0.39 · 1.00 · 0.71 | 0.35 · 1.00 · 0.71 | 0.35 · 1.00 · 0.71 | 0.35 · 1.00 · 0.71 |
| group=direction | 0.39 · 0.99 · 0.57 | 0.65 · 1.00 · 0.49 | 0.65 · 1.00 · 0.51 | 0.65 · 1.00 · 0.51 |
| group=entity_scope | 0.50 · — · 0.77 | 0.50 · — · 0.77 | 0.50 · — · 0.70 | 0.50 · — · 0.70 |
| group=insufficiency | 0.50 · 1.00 · 0.75 | 0.50 · — · 0.75 | 0.50 · — · 0.75 | 0.50 · — · 0.75 |
| group=insufficient_safety | 0.25 · — · 0.88 | 0.25 · — · 0.88 | 0.25 · — · 0.88 | 0.25 · — · 0.88 |
| group=paths | 0.17 · 1.00 · 0.69 | 0.33 · 1.00 · 0.47 | 0.36 · 1.00 · 0.47 | 0.36 · 1.00 · 0.47 |
| group=resolution | 0.25 · 0.89 · 0.75 | 0.40 · 1.00 · 0.65 | 0.40 · 1.00 · 0.64 | 0.40 · 1.00 · 0.64 |
| group=text | 0.38 · — · 0.72 | 0.38 · — · 0.72 | 0.38 · — · 0.72 | 0.38 · — · 0.72 |
| language=en | 0.27 · 0.99 · 0.70 | 0.38 · 1.00 · 0.66 | 0.38 · 1.00 · 0.65 | 0.38 · 1.00 · 0.65 |
| language=ru | 0.35 · 0.99 · 0.70 | 0.43 · 1.00 · 0.64 | 0.44 · 1.00 · 0.64 | 0.44 · 1.00 · 0.64 |
| split=dev | 0.34 · 0.98 · 0.70 | 0.41 · 1.00 · 0.64 | 0.41 · 1.00 · 0.65 | 0.41 · 1.00 · 0.65 |
| split=m141-dev | 0.30 · 1.00 · 0.71 | 0.43 · 1.00 · 0.66 | 0.44 · 1.00 · 0.64 | 0.44 · 1.00 · 0.64 |

## v1 (historical) — skh-m14-eval/1 (historical, not a release criterion)

- A: required_fact_recall=0.302 (76/252; 0.25–0.36); citation_relevance=0.453 (391/864; 0.42–0.49); relation_correctness=1.000 (235/235; 0.98–1.00); path_validity=1.000 (30/30; 0.89–1.00)
- B_graph: required_fact_recall=0.405 (102/252; 0.35–0.47); citation_relevance=0.476 (397/834; 0.44–0.51); relation_correctness=1.000 (365/365; 0.99–1.00); path_validity=1.000 (32/32; 0.89–1.00)
- B: required_fact_recall=0.409 (103/252; 0.35–0.47); citation_relevance=0.478 (391/818; 0.44–0.51); relation_correctness=1.000 (339/339; 0.99–1.00); path_validity=1.000 (38/38; 0.91–1.00)
- C: required_fact_recall=0.409 (103/252; 0.35–0.47); citation_relevance=0.478 (391/818; 0.44–0.51); relation_correctness=1.000 (339/339; 0.99–1.00); path_validity=1.000 (38/38; 0.91–1.00)
