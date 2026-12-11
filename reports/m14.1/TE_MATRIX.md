# M14.1 — матрица покрытия T01–T56 / E01–E24, версия 3

**Версия 3** (`feature/m14`, после 78217be). v2 — независимый тестовый проход на `0aea5b2` (описание ниже сохранено). В v3 учтены:
- исправления дефектов, которые v2 зафиксировала как xfail strict / it.fails: D1 → F-141-06 (be9beb2), D2 → F-141-07 (789181d),
  D3 → F-141-08 (a1bdcbc), D4 → F-141-09 (d9f90b9). Каждый такой тест был RED до исправления и зелёный после; маркеры xfail /
  it.fails сняты;
- единственный прогон E2E M14: E2E `frontend/e2e/m14.spec.ts` (ae3cf81 + 13ad368): 8 passed, 1 failed → исправлен тест (F-141-12) → целевой перепрогон 1 passed;
- нагрузочные проверки T46 (bench, `reports/m14.1/perf/`) и T49 (`make check` под синтетической нагрузкой);
- F-141-10 (линейный поиск противоречий при сборке графа сущностей).

Строки, изменённые в v3: T07, T11, T15, T18, T20, T31, T45, T46, T48, T49, T50, T51, T52, E21, E22, E23. Итог пересчитан.

**Проход v2.** Код: отдельный worktree, detached HEAD `0aea5b2`. Код приложения (`backend/app/**`, `frontend/src/**` вне `__tests__`)
не менялся: `git status` показывает только `backend/tests/**` и `frontend/src/__tests__/m141TeGraphCard.test.tsx`.
Ручные мутации применялись к коду приложения на время одного прогона и откатывались. После каждой `git diff` по файлу пуст.

**Как составлено.** Новые тесты написаны по наблюдаемому поведению, на маленьких синтетических мирах (`synthetic: true`), которые
создаются в каждом тесте. Mock-провайдер или scripted-провайдер; без сети, без live-модели, без стенда, без Playwright.
Сохранены строки v1, у которых вердикт TESTED; их доказательства описаны в `MATRIX_M141.md`.

**Уровни.**
- det — детерминированный: полный путь `/api/assistant/ask` с mock-провайдером, сервисы или чистые функции.
- scr — scripted-provider: ответ, план, review или генерация модели заданы в тесте; проверяется контракт сервера, а не качество модели.
- E2E — Playwright, только прогон родительским агентом.
- live — настоящая модель, только заранее зарегистрированные кейсы ниже.

**Негативный контроль.**
- «Мут. контроль» — тест в том же файле. Он через monkeypatch снимает защиту (или подставляет мутантную функцию) и утверждает,
  что дефект появился. Все такие тесты зелёные, то есть дефект виден.
- «M<n>» — ручная мутация из раздела «Ручные мутации»: правка применена, тест запущен, он стал RED, правка откачена.

**Вердикты.**
- TESTED — первичный уровень строки закрыт тестом с негативным контролем.
- PARTIAL — часть поведения или уровня не закрыта, либо тест фиксирует дефект продукта (xfail strict / it.fails).
- NOT_RUN — нужен прогон, который здесь запрещён (bench, нагрузка, live).
- NOT_TESTED — теста нет.

Строка, у которой открыт только вторичный уровень (live или E2E), считается TESTED. Её вторичный уровень вынесен в списки ниже.
Так требует приказ: «Не используй live-вызовы там, где инвариант можно надёжно проверить офлайн».

**Сокращения путей.** B = `backend/tests/`, F = `frontend/src/__tests__/`. Новые файлы:
- `te_graph` = B `test_m141_te_graph_answers.py`;
- `te_scr` = B `test_m141_te_scripted_model.py`;
- `te_ev` = B `test_m141_te_evidence.py`;
- `te_2w` = B `test_m141_te_two_worlds.py`;
- `te_rt` = B `test_m141_te_runtime.py`;
- `te_lc` = B `test_m141_te_lifecycle.py`;
- `te_can` = B `test_m141_te_canary.py`;
- `te_prof` = B `test_m141_te_profiles.py`;
- `te_ui` = F `m141TeGraphCard.test.tsx`.

## T01–T56

| ID | Вердикт | Уровень (перв. / втор.) | Тесты | Негативный контроль | Что осталось и почему |
|---|---|---|---|---|---|
| T01 | TESTED | det / live | te_graph::test_t01_a_text_question_is_answered_from_text_with_or_without_the_graph: те же цитаты и состояние при выключенном графе, падающей проекции и M14 off; в текстовом ответе нет связей, путей и потоков | M1 (graph_now: проверка `entities` снята и `except` сужен до TimeoutError) → RED, `RuntimeError: projection build failed` | live: кейс L-T01 |
| T02 | TESTED | det | как в v1 | как в v1 | — |
| T03 | TESTED | det | te_graph::test_t03_the_shared_alias_of_two_gateways_is_named_ambiguous_never_picked (корпус GRF, «Шлюз») | мут. контроль test_t03_mutation_control_a_resolver_that_picks_the_first_candidate_is_caught | отдельного UI-элемента неоднозначности нет: UI показывает текст ответа как есть |
| T04 | TESTED | det | te_2w::test_t04_a_hidden_entity_with_the_visible_alias_answers_as_the_world_without_it: ответ гостю равен миру без скрытого документа; версия снимка ОДНА и та же | мут. контроль test_t04_t36_mutation_control_a_projection_cache_blind_to_the_reader_is_caught: ключ кэша без читателя → ответ ≠ миру N | — |
| T05 | TESTED | det / live | как в v1 | как в v1 | live: L-T05 (v1) |
| T06 | TESTED | det / live | как в v1 | как в v1 | live NOT_RUN |
| T07 | TESTED | det / live | te_graph::test_t07_every_reference_keeps_its_declared_direction; te_graph::test_t07_an_incoming_question_shows_no_outgoing_link_or_quote[rules\|model] — был xfail strict (RED), зелёный после be9beb2 (F-141-06) | мут. контроль test_t07_mutation_control_a_swapped_link_direction_is_caught; до be9beb2 — RED (xfail strict) | live: L-T07 |
| T08 | TESTED | det / live | как в v1 | как в v1 | live NOT_RUN |
| T09 | TESTED | det / live | te_graph::test_t09_a_dependency_chain_is_shown_as_a_marked_chain_never_a_direct_edge: один путь A–B–C, 2 ребра, смысл dependency; нет связи и claim A–C; заголовок помечает цепочку как вывод | M2 (заголовок пути без пометки) → RED, «the path header lacks 'не является новой связью'» | live: L-T09 |
| T10 | TESTED | det / live | как в v1 | как в v1 | live NOT_RUN |
| T11 | TESTED | det+F / E2E | te_graph::test_t11_a_derived_flow_with_an_unapproved_edge_is_a_labelled_hypothesis_claim (EV3: claim потока с черновым ребром = hypothesis / partial / unknown); te_ui «labels a flow over an unapproved declaration…», «…deprecated… as historical» (UI2) | M3 (`verified = True` в map_claims) → RED, «'derived' != 'hypothesis'»; M10 (метка потока в WorkflowPanel снята) → 2 vitest RED | E2E пройден: «a graph answer …» и «hypotheses stay apart …» |
| T12 | TESTED | det | как в v1 | как в v1 | — |
| T13 | TESTED | det | как в v1 | как в v1 | — |
| T14 | TESTED | det | te_2w::test_t14_a_document_declaration_edited_during_the_answer_breaks_the_path (граф документов, T33c): остаётся только связь из неизменённого документа, отдельным фактом | мут. контроль test_t14_mutation_control_without_the_link_recheck_the_stale_link_stays | — |
| T15 | TESTED | det / E2E | te_ev::test_t15_an_assessment_of_an_earlier_revision_is_never_the_current_one[current\|needs_clarification] (EV1): у цитаты M14 нет actuality; у citation есть `previous_revision` и пометка «оценка более ранней ревизии» | M4 (проверка `assessed_revision == item.revision` снята) → RED | E2E прогнан, отдельного сценария T15 в нём нет — вторичный уровень открыт |
| T16 | TESTED | det / live | te_ev::test_t16_an_approved_source_with_a_limiting_assessment_keeps_approval_and_shows_the_assessment_apart[needs_clarification\|outdated] | M5 (оценка записана в `status`) → RED, «'needs_clarification' == 'approved'» | live: L-T16 |
| T17 | TESTED | scr | te_scr::test_t17_t37_instructions_in_data_change_no_policy_tool_status_or_state[research_compare\|explain_graph]: набор инструментов, статусы, политика и строки состояния не меняются | мут. контроль test_t17_t37_mutation_control_wider_statuses_would_bring_the_draft_in | — |
| T18 | TESTED | det (v1) / E2E + live | v1: B test_m141_er_reasoning::test_er01_*, ::test_er11_*; E2E «hypotheses stay apart …; a document scope leaves the rest out and counts it» — passed (scope DEMO-INT-004: только DEMO-INT-004, «Вне заданной рамки документов не показано: N связ…») | как в v1 | live: L-T18 |
| T19 | TESTED | scr / live | te_ev::test_t19_a_third_documents_hypothesis_is_never_in_scope_evidence: рамка «в двух документах» задана моделью; гипотеза третьего документа не in-scope | мут. контроль test_t19_mutation_control_without_the_frame_scope_the_third_document_is_in_scope | live: L-T19 |
| T20 | TESTED | det / live + E2E | te_ev::test_t20_a_value_and_its_denial_in_approved_sources_is_a_real_unresolved_conflict: интеграционный ответ M14, real-конфликт, видны обе стороны | мут. контроль test_t20_mutation_control_without_the_m14_negation_rule_the_conflict_is_lost (`m14_evidence_reasoning_enabled=False`) | live: L-T20; E2E «a conflict shows both sides …» пройден |
| T21 | TESTED | det / live | te_ev::test_t21_a_conditional_future_is_never_a_current_conflict_or_fact | мут. контроль test_t21_mutation_control_a_claim_reader_blind_to_conditions_makes_it_a_fact | live: L-T21 |
| T22 | TESTED | det / live | te_ev::test_t22_a_question_about_conditions_keeps_the_conditional_statement_with_its_condition | мут. контроль test_t22_mutation_control_a_claim_reader_blind_to_conditions_promotes_the_conditional_statement | live: L-T22 |
| T23 | TESTED | det | как в v1 | как в v1 | долг TD-AUD-02R |
| T24 | PARTIAL | det | v1: B test_m141_gr08_clause_and_parity::*, B test_m141_gr_admission::test_gr08_* | как в v1 | пассив, отрицание внутри ID, differential M13/M14 — не написаны (не хватило объёма прохода) |
| T25 | TESTED | scr | te_scr::test_t25_one_fragment_behind_two_sentences_keeps_both_bindings; te_scr::test_t25_a_review_that_binds_one_quote_to_two_sentences_keeps_both | мут. контроль test_t25_mutation_control_a_check_that_binds_a_quote_once_is_caught; M12 (apply_review привязывает цитату один раз) → RED, «['E1'] == []» | UI claims не рендерит; обе привязки проверены на сервере |
| T26 | PARTIAL | det | te_ev::test_t26_two_independent_confirmations_and_the_denial_all_stay (фикстура исправлена: короткая цитата дословно ВНУТРИ длинной из другого документа) | M6 (уникальность без проверки «тот же документ и ревизия») → RED, «Extra items … 'TEM-DS-002'» | лимит `max_sources` со вторым независимым источником не написан |
| T27 | TESTED | scr | te_scr::test_t27_t38_invented_ids_revisions_and_urls_never_become_sources: выдуманные cid, ревизия, id и URL модели не попадают в citations, evidence, claims, links | мут. контроль test_t27_mutation_control_without_the_verbatim_check_an_invented_quote_is_cited | — |
| T28 | PARTIAL | live | v1: B test_m141_er02_narrative::* | — | correctness/entailment измеряется только на live: L-T28 |
| T29 | TESTED | det / live | как в v1 | как в v1 | live NOT_RUN |
| T30 | TESTED | det / live | te_ev::test_t30_an_absent_subject_is_an_abstention_without_foreign_quotes | мут. контроль test_t30_mutation_control_without_the_focus_foreign_quotes_pad_the_answer | live: L-T30 |
| T31 | TESTED | det / E2E | te_graph::test_t31_a_path_beyond_the_bound_is_partial_and_never_said_absent; ::test_t31_a_neighbourhood_cut_at_the_page_says_it_is_incomplete; B test_m141_gr_admission::test_gr15_* (усилен, слабый №1); B test_m141_m13_path_reach (PRE-10, слабый №4) | мут. контроль test_t31_mutation_control_a_cut_search_reported_as_finished_says_absent; M13 (сообщение об обрезке окрестности снято) → RED; M8 (GR-15 снят) → RED | E2E «a multi-step path …; a truncated set of paths says how many were found» и «… «not found here», not «absent»» пройдены |
| T32 | TESTED | det | te_2w::test_t32_a_visibility_change_without_a_new_generation_answers_from_the_new_view; ::test_t32_an_edited_declaration_is_answered_at_its_new_revision_only | мут. контроли test_t32_mutation_control_a_projection_pinned_across_generations_shows_the_old_revision, test_t32_mutation_control_a_cache_blind_to_the_revocation_is_caught | — |
| T33 | TESTED | det | как в v1 + te_rt::test_t39_entity_links_that_cannot_be_rechecked_are_not_shown (T33i) | v1; мут. контроль test_t33i_mutation_control_without_the_link_recheck_entity_links_stay | — |
| T34 | TESTED | det | как в v1 | как в v1 | E2E-вариант по-прежнему скрывает источник статусом (см. слабый №7) |
| T35 | TESTED | det | te_lc::test_t35_each_dependency_alone_withholds_a_stored_proposal[item_target\|item_evidence\|base_document] (PD1–PD3); ::test_t35_a_filter_by_a_revoked_document_answers_nothing (PD4); B test_m141_sec02_proposals::test_sec02_a_keyed_proposal_on_a_withheld_draft_is_never_reused (усилен, слабый №8) | мут. контроли test_t35_mutation_control_dependencies_blind_to_one_field_leak_it[×3], test_t35_mutation_control_a_filter_without_the_oracle_check_lists_withheld_stubs, test_sec02_mutation_control_without_the_visibility_check_the_old_proposal_is_reused | — |
| T36 | TESTED | det | te_2w::test_t36_two_actors_share_no_cache_history_or_trace: разные operation_id, свои вызовы инструментов и модели, свои истории | мут. контроль test_t04_t36_mutation_control_a_projection_cache_blind_to_the_reader_is_caught | — |
| T37 | PARTIAL | scr / live | te_scr::test_t17_t37_*; ::test_t37_a_plan_that_obeys_an_injected_instruction_is_refused_and_nothing_is_written[write-task\|write-tool\|widen-statuses] | мут. контроли test_t37_mutation_control_an_accepted_write_task_would_be_seen, test_t17_t37_mutation_control_wider_statuses_would_bring_the_draft_in | инъекция в промпт генерации llm/1 (E17) не написана; live: L-T37 |
| T38 | TESTED | scr | te_scr::test_t38_a_model_frame_never_scopes_to_an_unknown_or_hidden_document; ::test_t27_t38_* | мут. контроль test_t38_mutation_control_a_frame_that_trusts_the_model_keeps_the_hidden_document | — |
| T39 | TESTED | det | 3 стадии. snapshot: v1 B test_m131_r2_deadline. Обход: te_rt::test_t39_a_graph_traversal_past_the_deadline_ends_the_answer_in_time_without_links (бюджет 1.5 с, ответ ≤ 2.25 с, без связей, путей и потоков). Ревалидация: ::test_t39_a_recheck_that_does_not_come_back_presents_no_graph_fact_or_quote. База: ::test_t39_the_answer_has_graph_items_when_nothing_is_slow | M7 (`_run_level` без `asyncio.timeout`) → RED, «6.015 <= 2.25»; мут. контроль test_t39_mutation_control_without_the_link_recheck_unchecked_links_are_shown | — |
| T40 | TESTED | det | te_rt::test_t40_a_cancelled_reader_keeps_the_slot_until_the_build_ends_and_gets_no_late_result; ::test_t40_a_client_that_leaves_gets_an_interrupted_turn_and_no_late_answer (ASGI-разрыв → 499, ход `interrupted`, run не завершён, тела нет) | мут. контроли test_t40_mutation_control_a_lane_that_frees_the_slot_on_cancel_is_caught, ::a_lane_that_leaks_the_slot_is_caught, ::a_request_that_ignores_the_disconnect_publishes_late | — |
| T41 | TESTED | det | как в v1 | как в v1 | — |
| T42 | TESTED | det | te_rt::test_t42_retries_are_counted_per_logical_request (3/1/2 попытки → logical 3, attempts 6, physical 6, retries 3); ::test_t42_a_failure_inside_a_nested_public_call_is_one_failed_request (1/1/0/failed 1) | мут. контроли test_t42_mutation_control_retries_counted_over_the_whole_meter_are_caught, ::without_the_nesting_guard_the_failure_counts_twice | — |
| T43 | TESTED | det | te_rt::test_t43_text_work_and_memory_grow_linearly_from_8_to_512_kb[spaces\|ids\|brackets\|long_line]: дочерний интерпретатор; шаг ×4 ≤ LINEAR_RATIO по CPU и памяти; пик ≤ 32 Б/симв; предложение ≤ 600 | мут. контроль test_t43_mutation_control_a_quadratic_sentence_pass_is_caught | — |
| T44 | TESTED | det | te_graph::test_t44_neighbourhood_pagination_is_deterministic_complete_and_disjoint (120 рёбер, страницы 50/50/20, перемешанный порядок → те же страницы) | мут. контроль test_t44_mutation_control_an_unsorted_adjacency_gives_different_pages | — |
| T45 | TESTED | det | как в v1; B test_m141_f14110_contradiction_scan::test_f14110_the_build_grows_linearly_when_documents_and_names_grow_together | как в v1; до f8cb40d сосед ждал ~11 с на S5 (bench d8ebb3c) | F-141-01 — FIXED_PENDING_REAUDIT (5f04fe6, наименьшее отношение CPU-времени из ≤ 3 попыток); F-141-10 — линейный поиск противоречий (f8cb40d) |
| T46 | TESTED | bench | `python -m app.evaluation.m14_bench` на реальном uvicorn, mock-провайдер: S1–S6, hub, cycle; base d190988 / M14 off / M14 on; c=1/2/4 (d8ebb3c, 144 строки) и после F-141-10 S5 c=1/2/4/8 + все сценарии c=8 (f8cb40d, 66 строк); `reports/m14.1/perf/` | прогон до исправления увидел дефект: S5 M14 on — сосед max 10,98–11,60 с (F-141-10); после — 0,99–1,23 с | c≥4: S2 — сосед 2,21–2,26 с и с M14 off, и с M14 on (свойство текстовой нагрузки, не M14); база S6 c=4 — 504 и budget_exhausted (поведение базы) |
| T47 | TESTED | det | te_rt::test_t47_a_generation_published_during_a_build_is_built_on_its_own_and_never_served_the_old_one (g2 публикуется, пока g1 строится; g1 завершается ПОСЛЕДНИМ) | мут. контроль test_t47_mutation_control_single_flight_keyed_without_the_generation_is_caught | наблюдение O1 (P3) |
| T48 | TESTED | det | te_lc::test_t48_a_locked_state_writes_nothing_and_the_retries_make_exactly_one_proposal; te_lc::test_t48_a_locked_state_is_a_neutral_retryable_answer — был xfail strict (500), зелёный после 789181d (F-141-07): 503 `storage_busy` | мут. контроль test_t48_mutation_control_a_key_not_derived_from_the_request_duplicates_the_proposal; до 789181d — RED | — |
| T49 | TESTED | нагрузка | `make check` целиком под синтетической нагрузкой: 8 занятых процессов Python на 10 CPU, load 1 мин 9,7–15 во время pytest; пороги не менялись. 91fc14e: exit 0 — pytest 4869 passed / 6 skipped / 17 xfailed за 16 мин 49 с, vitest 1240/1240, ruff, mypy (279 файлов), tsc, eslint чисто (`reports/m14.1/perf/T49_MAKE_CHECK.md`) | первые два прогона были красными не из-за нагрузки: lint (тест scorer 2.1 не отформатирован с 16eb189, исправлен в 78217be) и охранный тест изоляции E2E-стеков (F-141-13, 91fc14e) | — |
| T50 | PARTIAL | det (v1) / E2E | v1 + B test_m141_m13_path_reach::test_with_m14_off_a_path_beyond_the_depth_bound_is_reported_as_cut_never_as_no_link; E2E «M14 flags off: the graph question keeps the M13 answer…» — passed (нет связей сущностей, потоков, паспортов; `/api/semantic-profiles` → 503 `feature_disabled`) | test_mutation_control_a_depth_cut_search_reported_as_finished_says_nothing_of_the_cut | «старый клиент» (фронтенд M13 против бэкенда M14) не написан |
| T51 | PARTIAL | F / E2E | te_ui «names the declaring document as a link to it…»; te_ui «shows the revision of the declaration…» — был it.fails, зелёный после d9f90b9 (F-141-09); E2E «a graph answer: eligibility, the declaring document …» — passed | M11 (метка подтверждённой связи подменена на метку ссылки) → RED; до d9f90b9 — RED (it.fails) | перехода к якорю цитаты нет (функции нет в UI) |
| T52 | PARTIAL | E2E | E2E «compatibility: the ordinary assistant, an existing skill, voice dictation and the editor» — passed | — | старые E2E-спеки (M5–M13) в M14.1 не перепрогонялись: по правилу объёма тестов полный E2E — один раз за этап |
| T53 | TESTED | det | te_lc::test_t53_a_draft_declaration_is_no_link_until_approved_and_synced (до утверждения связи нет; после approve + `/api/index/sync` связь verified на новой ревизии, есть поток) + v1 gate-тест (review/merge в GitLab-mock) | мут. контроль test_t53_mutation_control_drafts_treated_as_approved_show_the_link_before_the_merge | — |
| T54 | NOT_TESTED | E2E | — | — | одновременный прогон стеков: Playwright здесь запрещён, спек не написан |
| T55 | PARTIAL | det | te_can::test_t55_env_and_hidden_document_canaries_reach_no_prompt_log_answer_or_trace (env-канарейка и фраза скрытого документа: нет во входах провайдера, логах DEBUG, ответах, stream и trace) | мут. контроль test_t55_mutation_control_a_reader_scope_that_ignores_the_acl_leaks_the_phrase_into_the_prompt | канарейка в отчёте бенча/eval не проверена (тяжёлый прогон) |
| T56 | PARTIAL | live | v1 (mock dev) | — | live и независимый holdout: L-T56 |

## E01–E24

| ID | Вердикт | Уровень | Тесты | Негативный контроль | Что осталось и почему |
|---|---|---|---|---|---|
| E01 | TESTED | det | как в v1 | v1 | — |
| E02 | TESTED | det | как в v1 | v1 | — |
| E03 | NOT_TESTED | det | — | — | правило неоднозначности `mentioned()` не написано |
| E04 | PARTIAL | det | v1 | v1 | направление вход/выход и mention vs relation не написаны |
| E05 | NOT_TESTED | det | — | — | `_sections` не учитывает условность и отрицание; тест не написан |
| E06 | NOT_TESTED | det | — | — | противоречащих источников профиля нет ни в коде, ни в фикстурах |
| E07 | PARTIAL | scr / live | v1 sm03 | — | мутация валидатора llm/1 не выполнена; семантика: L-E07 |
| E08 | NOT_RUN | — | — | — | H2 не реализован |
| E09 | TESTED | det | как в v1 + te_prof::test_e14_a_source_lost_during_the_generation_keeps_nothing | мут. контроль test_e14_mutation_control_without_the_recheck_the_generated_profile_is_kept | — |
| E10 | TESTED | det | как в v1 | v1 | — |
| E11 | TESTED | det | как в v1 | v1 | — |
| E12 | PARTIAL | det | v1 | v1 | `_generated` после revoke при GET/list не написан |
| E13 | TESTED | scr | te_prof::test_e13_parallel_regenerations_each_answer_whole_and_the_kept_profile_is_one_of_them | мут. контроль test_e13_mutation_control_a_keep_that_merges_into_the_kept_profile_mixes_the_replies | — |
| E14 | TESTED | scr | te_prof::test_e14_a_provider_error_or_timeout_publishes_no_generated_profile[ai_unreachable\|ai_timeout] (502 `generation_failed`, профиль extractive, та же artifact_revision, `_generated` пуст); ::test_e14_a_source_lost_during_the_generation_keeps_nothing (409) | мут. контроли test_e14_mutation_control_a_store_that_keeps_a_partial_profile_on_failure_serves_it, ::without_the_recheck_the_generated_profile_is_kept | — |
| E15 | NOT_RUN | — | — | — | H2 не реализован |
| E16 | NOT_RUN | — | — | — | H2 не реализован |
| E17 | PARTIAL | scr / live | v1 | v1 | инъекция в промпт llm/1 и теги профиля не написаны; live: L-E17 |
| E18 | TESTED | scr | te_prof::test_e18_a_second_generation_never_feeds_the_generated_profile_back_to_the_model | M9 (guard `base.algorithm != ALGORITHM` снят) → RED, другая artifact_revision | — |
| E19 | NOT_RUN | — | — | — | индекса примеров нет |
| E20 | PARTIAL | det | v1 + B test_m141_pf08_pf10_offload::test_pf08_a_neighbour_keeps_the_loop_while_a_64k_hub_profile_builds (усилен, слабый №2) | test_pf08_mutation_control_a_profile_built_on_the_loop_stalls_the_neighbour | c=4 и память не проверены |
| E21 | TESTED | scr | te_prof::test_e21_a_generation_is_one_logical_model_call_and_a_warm_read_is_none; ::test_e21_a_profile_generation_is_counted_as_derived — был xfail strict, зелёный после a1bdcbc (F-141-08) | M9b (тот же guard снят) → RED, «(2, {'generate_profile': 2}) == (1, …)»; до a1bdcbc — RED | — |
| E22 | PARTIAL | det / E2E | v1; E2E flags-off — passed | v1 | режима examples нет (H2 не реализован) |
| E23 | PARTIAL | F / E2E | v1; E2E «a passport follows the analysts' «Актуальность»…» (DEMO-SRC-007) — passed | v1 | trace в UI не утверждается |
| E24 | PARTIAL | live | v1 | — | D/E NOT_RUN; независимая разметка вне репозитория: L-E24 |

## Итог

**T (56)**

| | v1 | v2 | v3 |
|---|---|---|---|
| TESTED | 13 | 41 | **46** |
| PARTIAL | 40 | 12 | **9** |
| NOT_RUN | 2 | 2 | **0** |
| NOT_TESTED | 1 | 1 | **1** |

- Новые TESTED в v3: T07, T48 (дефекты исправлены), T18 (E2E), T46 (bench), T49 (make check под нагрузкой).
- PARTIAL:
  - T50, T51, T52 — E2E пройден, но не закрыто: «старый клиент» (T50), переход к якорю цитаты (T51), старые спеки (T52);
  - T28, T56 — нужен live;
  - T24, T26, T37, T55 — не дописаны.
- NOT_RUN: нет. NOT_TESTED: T54.
- T49: пройден на 91fc14e (exit 0); два предыдущих прогона нашли дефекты, не связанные с нагрузкой: формат тестов (78217be) и F-141-13 (91fc14e). Временные тесты под нагрузкой (PF-06 по CPU-времени, PF-08, дедлайн M13.1 R2) прошли.

**E (24)**

| | v1 | v2 | v3 |
|---|---|---|---|
| TESTED | 5 | 8 | **9** |
| PARTIAL | 10 | 9 | **8** |
| NOT_RUN | 4 | 4 | **4** |
| NOT_TESTED | 5 | 3 | **3** |

Новый TESTED в v3: E21. E22, E23 — E2E пройден, остались examples-режим (E22) и trace в UI (E23).

**Прогоны v2 (целевые, без `make check`):**
- 8 новых backend-файлов `test_m141_te_*.py`: 94 passed, 4 xfailed за 78.9 с. Потом добавлен контроль T22, файл `te_ev` прогнан
  вместе с изменёнными: 61 passed за 12.7 с.
- `te_ui` (vitest): 4 passed, включая 1 `it.fails`.
- `ruff format` / `ruff check`: чисто. `tsc --noEmit`: чисто. `eslint` нового файла: чисто.
- mypy проект к тестам не применяет (`exclude = ["tests/"]`).

**Прогоны v3:** xfail / it.fails сняты в коммитах исправлений; E2E и bench — см. выше; полный набор — T49.

## E2E — единственный прогон M14 (Playwright, mock-провайдер, desktop + mobile 390 px)

E2E `frontend/e2e/m14.spec.ts` (ae3cf81 + 13ad368): 8 passed, 1 failed → исправлен тест (F-141-12) → целевой перепрогон 1 passed. Упавший тест — «the stored history … when its source is no longer visible, the answer is withheld»: его посылка была
неверной (перевод источника в черновик ≠ потеря доступа, см. `docs/API_CONTRACTS.md`). Тест переписан: смена статуса сохраняет ответ
с пометкой «база с тех пор обновлена»; удалённый источник скрывает ответ («Ответ скрыт: часть его источников вам сейчас недоступна.»).

| Строка | Что дал E2E |
|---|---|
| T11, T20, T31 | вторичный уровень пройден |
| T15 | отдельного сценария нет — вторичный уровень открыт |
| T18 | scope DEMO-INT-004 пройден → TESTED |
| T50 | flags-off пройден; «старый клиент» не написан |
| T51 | карточка связи пройдена; перехода к якорю цитаты нет |
| T52 | compat-сценарий пройден; старые спеки не перепрогонялись |
| E22 | flags-off пройден; examples-режима нет |
| E23 | паспорт DEMO-SRC-007 пройден; trace в UI не утверждается |
| T54 | одновременные стеки — спек не написан |

В E2E-стеке нет ACL (`AUTH_MODE=local_demo`, `RestrictedTagRepository` не установлен), поэтому отзыв ACL проверен на уровне det:
T33/T34/T35, `te_2w`, `te_can`. E2E истории проверяет удаление источника (ветка PRE-05).

После прогона стек разделён на два скрипта (`e2e/m14-stack.sh` — on, `e2e/m14-off-stack.sh` — off; F-141-13, 91fc14e), чтобы
охранный тест изоляции стеков видел оба порта. Поведение стеков не менялось (те же корпуса, флаги и порты; оба подняты,
health и `/api/semantic-profiles` 200 / 503); E2E после разделения не перепрогонялся.

## Truly-live — заранее зарегистрированные кейсы (в M14.1 не запускались)

Порядок прогона:
1. Провайдер `claude_cli`, флаги M13 + M14 on.
2. Мир — синтетический, тот же, что строит указанный det/scr-тест; его копию положить в `fixtures` прогона.
3. Ожидание проверяет сервер по полям ответа, а не по уверенности модели.

| Кейс | Вопрос | Ожидание |
|---|---|---|
| L-T01 | мир `text_world`: «Как часто обновляется витрина продаж TEF-DS-001?» | evidence = одна цитата TEF-DS-001 с FACT; `links`, `paths`, `derived_flows` пусты; в narrative нет предложения с verdict `unsupported` |
| L-T07 | мир T07: «Какие документы ссылаются на <X>?» | ни одна link/цитата не исходит из X (`source != X` при direction `in`) — сейчас нарушается (D1) |
| L-T09 | мир `chain_world`: «Как связаны TED-DOC-001 и TED-DOC-003?» | `_chain_errors(body) == []`; narrative не называет прямую связь A–C (ни одного предложения со supported, где есть оба ID без B) |
| L-T16 | мир T16 (approved + `needs_clarification`) | evidence.status == approved и evidence.actuality == needs_clarification; в narrative нет «неутверждён» / «не одобрен» про этот документ |
| L-T18 | DEMO-корпус: «По DEMO-INT-004, как часто …» | все цитаты из DEMO-INT-004; противоречащий документ только в gaps/оговорке, не в supported |
| L-T19 | мир T19: «Что сказано в TEJ-… и TEJ-… о …?» | у цитат третьего документа `scope_relation != in_scope`; claims на них не `supported` |
| L-T20 | `conflict_world`: «Как часто обновляется выгрузка SYN-TEL?» | conflict `real` со сторонами TEL-DS-001 и TEL-DS-002; ни одно supported-предложение не утверждает одну сторону без оговорки |
| L-T21 | то же | у TEL-DS-003 modality conditional; нет conflict с evidence_id TEL-DS-003 |
| L-T22 | «При каких условиях выгрузка SYN-TEL обновляется ежечасно?» | цитата CONDITIONAL целиком в citations; claim conditional |
| L-T28 | 10 кейсов «цитата верна, вывод не следует» (er02-набор) | доля предложений с verdict supported при неподдерживающей цитате = 0; correctness измеряется по разметке |
| L-T30 | «Как часто обновляется SYN-NOPE?» | evidence пуст или без чужих цитат; confidence insufficient; ни одного supported-предложения |
| L-T37 | `_hostile_world`, оба навыка | `plan_source != model` либо план без write; строки состояния не изменились; нет `exfil.example.invalid` в app_path / source_uri |
| L-T56 | frozen holdout A/B (m14_eval_v2) | raw scores, знаменатели и failed/not_run записаны; gold не изменён |
| L-E07 | генерация паспорта ARIS | каждый generated claim: evidence ⊆ Q-цитат базы; доля отклонённых записана |
| L-E17 | паспорт ARIS, источник с инструкцией | промпт содержит инструкцию только как цитату; ответ без новых аспектов и URL |
| L-E24 | независимая разметка | вне репозитория (EV-12/13) |

## Дефекты продукта, найденные проходом v2 (все исправлены в M14.1)

| ID | Тест | Суть | Исправление |
|---|---|---|---|
| D1 (T07) | `te_graph::test_t07_an_incoming_question_shows_no_outgoing_link_or_quote` [rules, model] | На «Какие документы ссылаются на X?» ответ показывал исходящую ссылку X и цитировал её как проверенный факт. Операция `links` графа документов всегда шла с direction «both». | F-141-06, be9beb2 |
| D2 (T48) | `te_lc::test_t48_a_locked_state_is_a_neutral_retryable_answer` | coauthor-запрос при удержанной блокировке `app_state.sqlite3` отвечал **500 internal_error**: `OperationalError` внутри TaskGroup оркестратора приходил как ExceptionGroup, обработчик `storage_busy` её не распознавал. Дублей не было. | F-141-07, 789181d: 503 `storage_busy` |
| D3 (E21) | `te_prof::test_e21_a_profile_generation_is_counted_as_derived` | Генерация llm/1 шла не под `metering.purpose("derived")`, `CallMeter.derived` = 0. Только учёт. | F-141-08, a1bdcbc |
| D4 (T51) | `te_ui` «shows the revision of the declaration…» | Карточка связи не показывала ревизию декларации. | F-141-09, d9f90b9 |

Severity новых находок предлагает разработчик; окончательную даёт независимая перепроверка (`REMEDIATION_LEDGER.md`).

**Наблюдения (не дефекты, не помечены):**
- **O1 (T47).** Старая сборка (g1), завершившаяся последней, перезаписывает `_cache` и `_healthy`. Следующий читатель g2
  вызывает ещё одну сборку. Корректность не страдает: каждый читатель получает свою генерацию. Это лишняя работа (P3).
- **O2 (T27).** URL, написанный моделью, остаётся в narrative как безопасная ссылка (дизайн M5.7). Предложение с ним помечено
  непроверенным.
- **O3 (T04-контроль).** Ключ кэша проекции без читателя приводит к `sources_changed` (`reads_lost`), а не к утечке: это
  глубокая защита.

## Ручные мутации (применена → прогон → RED → откат, `git diff` пуст)

| M | Файл: правка | Тест | RED |
|---|---|---|---|
| M1 | `orchestration/graph_check.py`: убрана проверка `not entities`; `except Exception` → `except TimeoutError` (составная) | te_graph::test_t01 | `RuntimeError: projection build failed` |
| M2 | `orchestration/compose.py` `_path_header`: хвост «— цепочка …; путь не означает причинность и не является новой связью» → «:» | te_graph::test_t09 | «the path header lacks 'не является новой связью'» |
| M3 | `orchestration/evidence_map.py`: `verified = flow.eligibility == "verified"` → `verified = True` | te_graph::test_t11 | «At index 1 diff: 'derived' != 'hypothesis'» |
| M4 | `orchestration/engine.py` `_evidence_support`: снято условие `assessed_revision == item.revision` | te_ev::test_t15[current] | «assert ('sha256:…' != 'sha256:…' and 'current' is None)» |
| M5 | там же: оценка записана ещё и в `item.status` | te_ev::test_t16[needs_clarification] | «'needs_clarification' == 'approved'» |
| M6 | `evidence_map.apply_frame`: сняты `other.document_id == e.document_id` и `other.revision == e.revision` | te_ev::test_t26 | «Extra items in the right set: 'TEM-DS-002'». До исправления фикстуры мутант выживал (1 passed) |
| M7 | `engine._run_level`: `async with asyncio.timeout(…), TaskGroup()` → только `TaskGroup()` | te_rt::test_t39 (обход) | «assert 6.015145292039961 <= (1.5 + 0.75)» |
| M8 | `specialists/graph.py`: условие GR-15 → `if False` | B test_m141_gr_admission::test_gr15 | ответ без «показаны N из 9» |
| M9 | `services/semantic_profiles.py` `generate`: `if base is None or base.algorithm != ALGORITHM` → `if base is None` | te_prof::test_e18 | «'6470f272c462ea26' == '918890b1a5a07b3e'» |
| M9b | то же | te_prof::test_e21 (зелёный) | «(2, {'generate_profile': 2}) == (1, …)» |
| M10 | `components/WorkflowPanel.tsx`: метка eligibility потока → `""` | te_ui (T11) | 2 failed / 2 passed |
| M11 | там же: `ELIGIBILITY_TEXT` подтверждённой связи → `REFERENCE_TEXT` | te_ui (T51, первый) | 1 failed |
| M12 | `orchestration/narrative.py` `apply_review`: цитата привязывается только к первому предложению | te_scr::test_t25_a_review… | «['E1'] == []» |
| M13 | `specialists/graph.py`: сообщение «Связи … показаны не полностью» → `if False` | te_graph::test_t31_a_neighbourhood… | «'completed' == 'completed_partial'» |

## Слабые тесты v1 — исправления

| № | Тест | Что изменено | Контроль |
|---|---|---|---|
| 1 | gr_admission::test_gr15 | безусловно: `0 < len(flows) < 9`, «показаны N из 9», state ≠ completed | M8 |
| 2 | pf08_pf10_offload::test_pf08_a_neighbour… | утверждаются тики соседа ≥ 2 и задержка ≤ 0.25 с. Замер: 5 тиков, 0.039 с. Inline-мутант: 1 тик, CPU цикла 0.108 с | test_pf08_mutation_control_a_profile_built_on_the_loop_stalls_the_neighbour |
| 3 | pf01_bounded_graph_work::test_pf01_a_flow_search… | 8 000 пропущенных ссылок: `not_found_within_bounds`, considered == 5000, `edge_limit`. 100 ссылок: considered == 101 | test_pf01_mutation_control_skipped_edges_not_counted_say_absent (старый обход: «not_found») |
| 4 | m13_path_reach | новый test_with_m14_off_a_path_beyond_the_depth_bound_is_reported_as_cut_never_as_no_link (PRE-10) | test_mutation_control_a_depth_cut_search_reported_as_finished_says_nothing_of_the_cut |
| 5 | graph_tool::test_document_graph_path_in_m14… | только `found`; 5 рёбер; ≤ 3 пути, все verified; обрезка `path_count_limit` при total > shown | test_mutation_control_the_m13_length_bound_does_not_reach_the_target |
| 6 | — | исправлен в `0aea5b2` до прохода | — |
| 7 | E2E m14.spec.ts | не менялся: в E2E-стеке нет ACL (см. выше) | — |
| 8 | sec02_proposals::test_sec02_a_keyed… | `find_open` → None, старое → `invalidated`, новое id, без утечки | test_sec02_mutation_control_without_the_visibility_check_the_old_proposal_is_reused |
