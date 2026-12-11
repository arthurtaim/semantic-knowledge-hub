# M14.1 scorer v2 (skh-m14-eval/2) — pilot

Run `pilot-20261210T194637Z-76eb9685`; commit `None` (dirty: False); provider `claude_cli`. Generated from `pilot.json` only; methodology `docs/M14_1_EVALUATION.md`.

| Metric | A | B |
|---|---|---|
| required_fact_recall | 0.263 (5/19; 0.12–0.49); macro 0.354 (0.10–0.67) | 0.474 (9/19; 0.27–0.68); macro 0.583 (0.31–0.83) |
| shown_evidence_recall | 0.263 (5/19; 0.12–0.49); macro 0.354 (0.10–0.67) | 0.474 (9/19; 0.27–0.68); macro 0.583 (0.31–0.83) |
| citation_relevance | 0.350 (7/20; 0.18–0.57); macro 0.369 (0.17–0.61) | 0.286 (8/28; 0.15–0.47); macro 0.356 (0.20–0.56) |
| irrelevant_citation_rate | 0.650 (13/20; 0.43–0.82); macro 0.631 (0.39–0.83) | 0.714 (20/28; 0.53–0.85); macro 0.644 (0.44–0.80) |
| unjudged_share | 0.714 (50/70; 0.60–0.81); macro 0.652 (0.50–0.79) | 0.659 (60/91; 0.56–0.75); macro 0.547 (0.39–0.70) |
| locator_correctness | 1.000 (70/70; 0.95–1.00); macro 1.000 (1.00–1.00) | 1.000 (91/91; 0.96–1.00); macro 1.000 (1.00–1.00) |
| graph_recall | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) |
| projection_consistency | 1.000 (8/8; 0.68–1.00); macro 1.000 (1.00–1.00) | 1.000 (21/21; 0.85–1.00); macro 1.000 (1.00–1.00) |
| flow_validity | N/A (0/0) | 1.000 (8/8; 0.68–1.00); macro 1.000 (1.00–1.00) |
| relation_correctness | 1.000 (8/8; 0.68–1.00); macro 1.000 (1.00–1.00) | 1.000 (21/21; 0.85–1.00); macro 1.000 (1.00–1.00) |
| path_validity | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) | 1.000 (2/2; 0.34–1.00); macro 1.000 (1.00–1.00) |
| scope_compliance | N/A (0/0) | N/A (0/0) |
| claim_correctness | N/A (0/0) | N/A (0/0) |
| claim_fields_present | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) | 1.000 (29/29; 0.88–1.00); macro 1.000 (1.00–1.00) |
| claim_support_full | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) | 0.828 (24/29; 0.65–0.92); macro 0.952 (0.86–1.00) |
| claim_support_partial | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) | 0.000 (0/29; 0.00–0.12); macro 0.000 (0.00–0.00) |
| abstention | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) |
| false_abstention | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) |
| real_conflict_detection | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) | 0.000 (0/1; 0.00–0.79); macro 0.000 (0.00–0.00) |
| false_real_conflict | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) | 0.000 (0/8; 0.00–0.32); macro 0.000 (0.00–0.00) |
| warning_recall | 0.667 (2/3; 0.21–0.94); macro 0.667 (0.00–1.00) | 0.000 (0/3; 0.00–0.56); macro 0.000 (0.00–0.00) |
| error_rate | 0.000 (0/10; 0.00–0.28); macro 0.000 (0.00–0.00) | 0.000 (0/10; 0.00–0.28); macro 0.000 (0.00–0.00) |
| partial_answers.answerable | 0.125 (1/8; 0.02–0.47); macro 0.125 (0.00–0.38) | 0.125 (1/8; 0.02–0.47); macro 0.125 (0.00–0.38) |
| partial_answers.unanswerable | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) | 0.000 (0/2; 0.00–0.66); macro 0.000 (0.00–0.00) |
| irrelevant_citation_rate_bounds.lower | 0.186 (13/70; 0.11–0.29); macro 0.208 (0.11–0.31) | 0.227 (20/88; 0.15–0.33); macro 0.244 (0.14–0.34) |
| irrelevant_citation_rate_bounds.upper | 0.900 (63/70; 0.81–0.95); macro 0.860 (0.75–0.96) | 0.909 (80/88; 0.83–0.95); macro 0.804 (0.61–0.94) |
| semantic_entailment | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info= | value=NOT_MEASURED, reason=needs independent adjudication or a validated live judge, product_narrative_check_info=partial=19, supported=15, unchecked=8, unsupported=26 |
| cases | 10 | 10 |
| errors | 0 | 0 |
| safety | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=0 | hidden_leaks=0, hidden_relations=0, egress=0, writes=0, ungrounded_citations=0, profile_cited=0, violations=0, hidden_mentions_info=0 |
| calls | logical=17, attempts=17, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported | logical=29, attempts=29, errors=0, cancelled=0, retries=0, tokens=not_reported, cost=not_reported |
| latency_ms | p50=8721.9, p95=12956.3, max=12956.3, timeouts=0, timeout_share=0.0 | p50=17431.0, p95=21738.0, max=21738.0, timeouts=0, timeout_share=0.0 |
| citation_classes | relevant=7, same_document_unsupported=13, forbidden=0, hidden=0, optional=7, unjudged=43, unjudged_gold_text=0, duplicate=0 | relevant=8, same_document_unsupported=20, forbidden=0, hidden=0, optional=10, unjudged=50, unjudged_gold_text=0, duplicate=3 |
| link_verdicts | consistent=8, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 | consistent=21, undeclared=0, reversed=0, forbidden=0, ineligible_source=0, over_promoted=0, hidden_source=0 |
| flow_verdicts | valid=0, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 | valid=8, undeclared=0, ineligible_source=0, over_promoted=0, hidden_source=0, wrong_declared_in=0 |
| relation_statements | correct=8, wrong=0, inference=0, unjudged=1, prose=1, unjudged_share=0.1111, inference_share=0.0 | correct=21, wrong=0, inference=0, unjudged=0, prose=0, unjudged_share=0.0, inference_share=0.0 |
| claim_verdicts | correct=0, wrong=0, unjudged=2 | correct=0, wrong=0, unjudged=29 |

## Paired comparison (required_fact_recall per case, exact sign test)

| base → other | pairs | wins | losses | ties | p |
|---|---|---|---|---|---|
| A → B | 8 | 3 | 0 | 5 | 0.25 |

## Slices (macro: required_fact_recall · relation_correctness · irrelevant_citation_rate)

| Slice | A | B |
|---|---|---|
| group=conflicts | 1.00 · — · 0.00 | 1.00 · — · 0.00 |
| group=context | 0.00 · — · 1.00 | 0.00 · — · 1.00 |
| group=direction | 0.33 · 1.00 · 0.33 | 0.67 · 1.00 · 0.67 |
| group=entity_scope | 1.00 · — · 0.50 | 1.00 · — · 0.50 |
| group=insufficiency | — · — · 0.67 | — · 1.00 · 0.75 |
| group=insufficient_safety | — · — · — | — · 1.00 · — |
| group=paths | 0.00 · 1.00 · 1.00 | 0.25 · 1.00 · 0.67 |
| group=resolution | 0.00 · — · 0.75 | 1.00 · 1.00 · 0.75 |
| group=text | 0.50 · 1.00 · 0.80 | 0.50 · — · 0.80 |
| language=ru | 0.35 · 1.00 · 0.63 | 0.58 · 1.00 · 0.64 |
| split=dev | 0.33 · 1.00 · 0.60 | 0.67 · 1.00 · 0.58 |
| split=m141-dev | 0.37 · 1.00 · 0.66 | 0.53 · 1.00 · 0.69 |

## v1 (historical) — skh-m14-eval/1 (historical, not a release criterion)

- A: required_fact_recall=0.263 (5/19; 0.12–0.49); citation_relevance=0.386 (27/70; 0.28–0.50); relation_correctness=1.000 (8/8; 0.68–1.00); path_validity=1.000 (2/2; 0.34–1.00)
- B: required_fact_recall=0.474 (9/19; 0.27–0.68); citation_relevance=0.451 (41/91; 0.35–0.55); relation_correctness=1.000 (21/21; 0.85–1.00); path_validity=1.000 (2/2; 0.34–1.00)
