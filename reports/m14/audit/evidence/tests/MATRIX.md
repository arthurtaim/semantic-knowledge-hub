# M14 — независимая карта T01–T56 / E01–E24 → тесты (аудитор «тестирование»)

Код: `b16b88b` (detached worktree `skh-m14-audit`), база `d190988`. Все прогоны — в одноразовой копии
`scratch/mut` (мутанты) и `scratch/e2e` (стек аудитора). Пути тестов — от `backend/tests/` (B) и `frontend/src/__tests__/` (F).

Вердикты: **TESTED** — тест утверждает наблюдаемое поведение строки на требуемом уровне; **PARTIAL** — чего-то не хватает
(указано); **EVAL_ONLY** — только оценка `m14_eval`/`m14_bench`; **NOT_RUN** — требуется live/стенд/данные, которых нет;
**NOT_TESTED** — теста нет. «Уровень» — из `05_TEST_MATRIX.md`. Ссылки на мутанты — `mutants/<ID>.diff|.log`, сводка — `mutants/run.log`, `run2.log`,
`results.json`, `results2.json`; TS-NN — в итоговом отчёте аудитора (FINDINGS.md харнесс записать не дал).

Принцип: строка уровня `live` или `E2E`, закрытая только unit/mock/vitest-прокси, — PARTIAL (developer чаще ставит TESTED).

## T01–T56

| ID | Тесты (file::test) | Вердикт аудитора | Developer | Комментарий / мутанты |
|---|---|---|---|---|
| T01 | gold-v2 text slice (`reports/m14/eval/dev.json`) | EVAL_ONLY | EVAL_ONLY | — |
| T02 | B test_m14_graph_ops::test_t02_resolution_follows_the_m9_rule_case_and_yo; B test_m14_graph_tool::test_resolve_names_aliases_and_unknown; B test_m14_0_baseline_controls::test_nc11_nc12_nc13_entity_resolution_never_guesses | TESTED | TESTED | — |
| T03 | B test_m14_graph_ops::test_t03_two_systems_sharing_an_alias_stay_ambiguous_and_scope_narrows; B test_m14_graph_specialist::test_an_ambiguous_label_is_named_never_picked | PARTIAL | TESTED | Уровень «integration / UI»: UI-проверки нет (неоднозначность видна только в тексте ответа) |
| T04 | B test_m14_graph_tool::test_t04_t33_a_reader_who_lost_the_declaration_sees_the_world_without_it | PARTIAL | TESTED | Два мира сравниваются, но случая «alias скрытой сущности совпадает с alias ВИДИМОЙ» нет: resolve идёт по alias, который есть только у скрытой (unknown в обоих мирах) |
| T05 | B test_m14_graph_ops::test_t05_an_unknown_label_is_unknown; B test_m14_graph_specialist::test_an_unknown_identifier_is_said_and_never_swapped_for_a_title_match | TESTED (unit/integration; live NOT_RUN) | TESTED | — |
| T06 | B test_m14_graph_ops::test_t06_* (2); B test_m14_graph_tool::test_t06_who_sends_data_into_the_catalog_is_two_derived_flows; B test_m14_graph_specialist::test_t06_one_entity_gives_its_declared_neighbours_and_two_derived_flows; F m14GraphLinks «shows derived flows…» | TESTED | TESTED | Мутанты DF1, DF2, DIR2 убиты. DF3/DF4 выжили (обратные/не касающиеся сущности потоки — нет фикстуры) |
| T07 | B test_m14_0_baseline_controls (nc04 направление пути) | PARTIAL | PARTIAL | Нет проверки «без лишних outgoing цитат» |
| T08 | B test_m14_graph_ops::test_t08_*; B baseline::test_nc01_*, test_nc02_* | TESTED | TESTED | wikilink_dep (M14.0) убит |
| T09 | B test_m14_graph_ops::test_t09_*; B baseline::test_nc06_* | PARTIAL | PARTIAL | «Отмечать логический вывод» A→C не утверждается |
| T10 | B test_m14_graph_ops::test_t10_structural_predicates_never_join_a_flow_path; B test_m14_graph_specialist::test_two_entities_give_a_flow_path_labelled_not_causality | TESTED | TESTED | DIR1 убит |
| T11 | B test_m14_graph_ops::test_t11_*; B test_m14_graph_tool::test_t11_*; B baseline::test_m10_hypotheses_never_become_edges_of_either_graph; F m14GraphLinks | PARTIAL | TESTED | SA3, SA8, SA6+SA7 убиты; однослойные SA1/SA2/SA4/SA5/SA6 выживают, двухслойный SA1+SA4 (граф документов, `include_unapproved` без черновиков в статусах читателя) тоже выживает — TS-15; метка неутверждённого выведенного потока в claims (EV3) и в UI (UI2) не покрыта — TS-16 |
| T12 | B test_m14_graph_ops::test_entity_documents_tell_a_declaration_from_relation_evidence; B test_m14_graph_specialist::test_declared_entity_links_without_a_quote_answer_the_question | TESTED | TESTED | — |
| T13 | B test_entity_graph::test_eg03_an_edge_with_two_sources_survives_losing_one; B test_impact::test_g2_04_* | TESTED (проекция) | TESTED | На уровне ответа M14 с двумя объявлениями — не проверено |
| T14 | B test_m13_orchestration::test_m13_document_changed_during_workflow_is_stale; B test_m131_r2_deadline (цитаты) | PARTIAL | TESTED | Для связей/потоков M14 смена ревизии не тестируется: T33b, T33c выжили; проба `probes/test_probe_t14_doclinks.py` (TS-06) |
| T15 | (нет M14-теста `assessed_revision`) | PARTIAL | PARTIAL | Мутант EV1 (актуальность чужой ревизии прикрепляется к цитате) выжил — TS-17 |
| T16 | B test_document_actuality::test_an_outdated_source_is_still_cited_*; F actuality.test.tsx | PARTIAL | TESTED | Нет утверждения, что статус утверждения показан отдельно; M14-поле `actuality` не проверяется |
| T17 | B test_document_actuality::test_the_model_gets_the_assessment_as_redacted_passage_metadata | PARTIAL | TESTED | Нет проверки «не меняет policy/инструменты/права» именно для комментария аналитика |
| T18 | B test_m14_evidence::test_scope_leaves_out_*; ::test_an_exclusive_scope_leaves_out_links_declared_elsewhere_with_their_quotes | PARTIAL | PARTIAL | Режима «запрет» нет; тест закрепляет показ стороны конфликта и при «только по X» (TS-11) |
| T19 | B test_m14_evidence (рамка документов) | PARTIAL | PARTIAL | live NOT_RUN |
| T20 | B test_m14_evidence::test_t20_* (2) | PARTIAL | TESTED | Только unit; gold-v2 real conflict 0/5 dev, 0/2 holdout |
| T21 | B test_m14_evidence::test_t20_a_draft_or_conditional_denial_*, ::test_a_conditional_value_*; B test_m13_research::test_m13_conditional_statement_is_not_a_fact | PARTIAL | TESTED | Уровень live — только unit-прокси |
| T22 | те же + ::test_text_claims_get_their_mapping_polarity_and_modality | PARTIAL | TESTED | Уровень live — только unit-прокси |
| T23 | B baseline::test_td_aud02r_no_new_loss_* + 17 strict xfail | TESTED | TESTED | Долг TD-AUD-02R закреплён, не закрыт |
| T24 | B baseline::test_td_aud02r_* | PARTIAL | PARTIAL | Пассив/negation внутри ID — нет |
| T25 | — (UI-дедупликации нет теста) | PARTIAL | PARTIAL | — |
| T26 | B test_m14_evidence::test_uniqueness_drops_a_contained_quote_of_the_same_revision_only, ::test_there_is_no_top_n; B test_m131_r4_evidence_focus::* | PARTIAL | TESTED | Unit; лимит `max_sources` со вторым источником не проверен |
| T27 | B test_m13_research::test_m13_invented_quote_is_dropped; B test_assistant::test_verified_quote_is_accepted_*; B test_m14_graph_ops::test_evidence_lookup_answers_only_items_of_the_projection | PARTIAL | TESTED | Выдуманная ревизия/edge id в ответе модели — нет; CV1/CV2 убиты (CV1 — падением `AttributeError`, не утверждением) |
| T28 | — | NOT_RUN | NOT_RUN | entailment NOT_MEASURED |
| T29 | gold-v2 | EVAL_ONLY | EVAL_ONLY | — |
| T30 | B test_m131_r4_evidence_focus::test_r4_an_absent_subject_is_reported_not_compensated; B test_m13_gaps::test_m13_no_bank_wide_absence_claim | PARTIAL | TESTED | Уровень live — mock-прокси |
| T31 | B test_m14_graph_ops::test_t31_*; B test_m14_review_fixes::test_a_failed_path_attempt_is_never_reported_as_no_path, ::test_a_neighbourhood_of_the_requested_depth_is_complete_not_truncated | PARTIAL | TESTED | Сообщение специалиста «остановлен на пределе обхода» и «показаны не полностью» в ответе не тестируется (мутанты T31a, T31b выжили — TS-07); UI обрезки — нет; тест пути документа принимает оба исхода (TS-07) |
| T32 | B baseline::test_gap_d6_*; B test_entity_graph_api::test_eg09_*; B test_entity_graph_contradiction::test_def16_* | PARTIAL | TESTED | Ответ M14 при stale-проекции + смена видимости — нет |
| T33 | B test_m14_graph_specialist::test_t33_* + mutation control; B test_m14_graph_tool::test_t04_t33_*; B test_m14_review_fixes::test_a_name_whose_document_was_lost_*, ::test_an_entity_link_whose_only_admitted_declaration_was_lost_* | PARTIAL | TESTED | Только граф сущностей. Для фактов графа документов `_names_lost_document` — единственный слой, не покрыт (T33e выжил, проба подтверждает утечку на мутанте, TS-01) |
| T34 | B test_m14_pre05_history (8); проба аудитора на реальном стеке (история) | PARTIAL | PARTIAL | export/stream не проверены |
| T35 | B test_m14_pre05_revocation (12); B test_m131_r2_hidden_source (5); B test_m14_pre05_more_surfaces (22) | PARTIAL | TESTED | P1–P12, PD6 убиты; PD1–PD5 выжили: зависимости предложений кроме закреплённых источников и фильтр-оракул не покрыты (TS-04, TS-05) |
| T36 | B baseline::test_gap_d9_*; B test_entity_graph_audit_fixes::test_o01_*; B test_m14_review_fixes::test_a_cached_profile_* | PARTIAL | PARTIAL | Независимые trace не утверждаются; см. CK1/CK2 |
| T37 | B test_m14_semantic_profiles::test_an_instruction_inside_a_profile_source_*; M13 injection tests | PARTIAL | PARTIAL | alias/tag/relation/comment — нет |
| T38 | B test_m13_research::test_m13_no_invented_url_*; B test_m12_def001_mr_attribution | PARTIAL | TESTED | Для ссылок/путей M14 — нет |
| T39 | B test_m131_r2_deadline (8); B test_m14_review_fixes::test_a_failed_path_attempt_* | PARTIAL | PARTIAL | T33i (графовые факты при невозможной перепроверке) выжил — TS-06 |
| T40 | B test_m13_orchestration::test_cancel_*; B test_m131_r6_worker_concurrency::*; B test_m14_review_fixes::test_a_cancelled_reader_never_cancels_* | PARTIAL | PARTIAL | Отмена внутри графового шага — нет |
| T41 | B test_m131_r6_worker_concurrency::test_one_request_runs_and_the_concurrent_ones_get_ai_busy_at_once, ::test_an_m13_workflow_with_a_busy_model_*; F ask.test.tsx; E2E m13_1.spec.ts | TESTED | TESTED | — |
| T42 | B test_m14_aud03_call_meter (11); B baseline::test_aud03_control_* | PARTIAL | TESTED | CM2, CM3, CM5, CM6 убиты; CM1 (retries) и CM4 (failed во вложенном) выжили (TS-08) |
| T43 | R5-01/def005 (старые) | PARTIAL | PARTIAL | Ряды 8–512 КБ для новых путей M14 не сняты |
| T44 | B test_m14_graph_ops::test_t44_* (4 + 3 параметра) + mutation control | PARTIAL | TESTED | Ограничения потоков (GL3/GL4) и флаг обрезки в инструменте (GL7) не покрыты; пагинация `cursor` не проверена; wall-clock < 1–2 с |
| T45 | B test_m14_graph_ops::test_t45_thousands_of_same_named_entities_resolve_bounded | TESTED | TESTED | wall-clock < 1 с в том же процессе |
| T46 | `make m14-bench` → `reports/m14/eval/bench.jsonl`; B test_m14_bench (только загрузка корпуса) | EVAL_ONLY | EVAL_ONLY | — |
| T47 | B test_m14_review_fixes::test_a_cancelled_reader_never_cancels_*; B test_entity_graph::test_eg02_* | PARTIAL | PARTIAL | — |
| T48 | B test_storage_busy; B test_m131_r1_idempotency::* | PARTIAL | PARTIAL | — |
| T49 | — | NOT_RUN | NOT_RUN | процедура |
| T50 | B test_m14_graph_tool::test_flag_off_*; B test_m14_graph_specialist::test_without_m14_*, ::test_a_document_question_keeps_the_m13_links_with_m14_on; B test_m14_semantic_profiles::test_without_m14_the_flag_alone_* | PARTIAL | PARTIAL | M14 on + M13 off для графа — только через контейнер; старый клиент — нет; E2E с M14 on — нет |
| T51 | F m14GraphLinks.test.tsx (5); прогон аудитора на своём стеке (PASS) | PARTIAL | PARTIAL | E2E-спецификации нет; ревизия декларации в карточке не показывается; раскрытие evidence/переход к цитате из карточки связи — нет (TS-10); UI2 (метка неутверждённого потока) выжил |
| T52 | E2E dictation/unifiedEditor/actuality/authoring (M14 off) | TESTED (по прогону разработчика, аудитором не повторялся) | TESTED | — |
| T53 | B test_entity_graph_api::test_gate_a_*; B baseline::test_m10_hypotheses_*; E2E entityGraph.spec.ts | PARTIAL | TESTED | Ответ M14 до/после sync не проверяется |
| T54 | — | NOT_TESTED | NOT_TESTED | Фиксированные порты gitlab-стека и общий `workspace/e2e-offline` исключают параллельный прогон двух деревьев |
| T55 | B test_m13_trace::*; B test_claude_cli_worker::test_child_environment_is_an_allowlist | PARTIAL | PARTIAL | Канарейки для m14_bench/m14_eval нет |
| T56 | `reports/m14/eval/*` | PARTIAL | PARTIAL | — |

**Итог T (аудитор, после мутантов):** TESTED 11 (T02, T05, T06, T08, T10, T12, T13, T23, T41, T45, T52) ·
PARTIAL 39 (в т. ч. T11 — SA1+SA4/EV3/UI2; T35 — PD1–PD5; T42 — CM1/CM4) · EVAL_ONLY 3 (T01, T29, T46) · NOT_RUN 2 (T28, T49) ·
NOT_TESTED 1 (T54). Developer: 31 / 19 / 3 / 2 / 1.
**Итог E (аудитор):** TESTED 5 (E01, E02, E09, E10, E12) · PARTIAL 9 · NOT_RUN 4 (E08, E15, E16, E19) · NOT_TESTED 6
(E03, E05, E06, E13, E14, E18). Developer: 5 / 14 / 0 / 4 / 1.
Мутанты: 94 (batch 1 — 86, batch 2 — 8), убито 49, выжило 45; таблица — `mutants/table.txt`.

## E01–E24

| ID | Тесты | Вердикт аудитора | Комментарий |
|---|---|---|---|
| E01 | B test_m14_semantic_profiles::test_a_system_profile_quotes_approved_sources_verbatim_* | TESTED | — |
| E02 | ::test_a_missing_aspect_is_a_gap_and_makes_the_profile_incomplete | TESTED | — |
| E03 | ::test_a_domain_profile_is_experimental_and_bounded | NOT_TESTED | Правило неоднозначности `mentioned()` не покрыто (SP7 выжил, TS-09) |
| E04 | ::test_a_system_profile_*, ::test_the_answer_carries_the_profile_as_derived_knowledge_* | PARTIAL | Направление/mention vs relation — нет |
| E05 | — | NOT_TESTED | Разделы «Назначение/Границы…» извлекаются как `asserted` независимо от условности/отрицания (код `_sections`, TS-12); SP6 (разделы из черновиков) выжил |
| E06 | — | NOT_TESTED | Противоречий в паспортах нет |
| E07 | ::test_a_system_profile_quotes_* (дословность) | PARTIAL | Валидатора поддержки нет (экстрактивно по построению); мутант SP6 (разделы из черновиков) выжил — TS-09 |
| E08 | — | NOT_RUN | D/E не запускались |
| E09 | ::test_two_worlds_*, ::test_a_source_lost_during_the_answer_*, ::test_a_revocation_after_a_build_*; B test_m14_review_fixes::test_a_cached_profile_* | TESTED | SP3–SP5, SP8–SP10 убиты; SP1/SP2 выжили (TS-09) |
| E10 | B test_m14_review_fixes::test_a_cached_profile_never_shows_a_name_*, ::test_a_profile_in_an_answer_keeps_to_the_statuses_* | TESTED | — |
| E11 | ::test_a_changed_source_revision_never_serves_the_old_text, ::test_two_worlds_* | PARTIAL | Смена «Актуальности» не входит ни в ключ, ни в манифест (не реализовано, TS-09); SP1 (ревизия в `still_visible`) выжил |
| E12 | B test_m14_review_fixes::test_a_stored_answer_*; паспорта не сохраняются | TESTED | — |
| E13 | — | NOT_TESTED | `ProfileStore.get` синхронный, гонки в одном цикле событий нет; риск низкий |
| E14 | ::test_a_source_lost_during_the_answer_* (только отзыв) | NOT_TESTED | Отмена/таймаут/ошибка сборки, `still_visible(None)` — SP2 выжил (TS-09) |
| E15 | — | NOT_RUN | — |
| E16 | — | NOT_RUN | — |
| E17 | ::test_an_instruction_inside_a_profile_source_*, ::test_the_plan_message_labels_* | PARTIAL | Инъекция через tags/aliases — нет |
| E18 | — | NOT_TESTED | Исключено построением |
| E19 | — | NOT_RUN | — |
| E20 | system/domain profile tests (≤ 8 документов) | PARTIAL | Нагрузки/c=4 — нет |
| E21 | B test_m14_aud03_call_meter::test_derived_generation_is_counted_separately | PARTIAL | cold/warm, refresh — нет |
| E22 | ::test_profiles_are_off_by_default_*, ::test_without_m14_*, ::test_the_plan_call_carries_profile_notes_only_with_profiles_on | PARTIAL | Примеры (E2) не реализованы |
| E23 | ::test_the_answer_carries_the_profile_as_derived_knowledge_*; F m14Profiles.test.tsx | PARTIAL | trace не утверждается; E2E нет; UI6 (пробел паспорта как утверждение) выжил |
| E24 | `reports/m14/eval` (C) | PARTIAL | D/E NOT_RUN; разметка не независимая |
