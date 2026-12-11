# M14.1 — реестр исправлений (remediation ledger)

Объект аудита: `b16b88b` (база `d190988`); состояние ветки на момент реестра: `df3e89a`. Машиночитаемая версия — [`REMEDIATION_LEDGER.yaml`](REMEDIATION_LEDGER.yaml), полноту и ссылки проверяет `backend/tests/test_m141_remediation_ledger.py`.

- Одна запись на каждую из 90 карточек реестра аудита (`reports/m14/audit/M14_AUDIT_DEFECTS.md` в материалах аудита) и отдельный список новых находок M14.1 (F-141-01 … F-141-15).
- **Статусы выставлены разработчиком.** `FIXED_PENDING_REAUDIT` значит: есть коммит в `b16b88b..HEAD`, который по сообщению коммита или рабочему журналу разработчика исправляет карточку, и хотя бы один тест её закрепляет. Закрытие карточки — только решением повторного аудита; у каждой записи `reaudit_required: true`.
- **Серьёзность — аудитора** и не менялась. У новых находок `audit_severity` пуст, `suggested_severity` — предложение разработчика.
- Где доказательство неполно или неоднозначно, статус консервативный (`PARTIAL` / `OPEN`), а остаток назван в примечании. Правила разработчика (R-xx) записаны в рабочем журнале разработчика; ссылки на них — для сверки.

## Сводка

| Статус | P1 | P2 | P3 | Всего |
|---|---|---|---|---|
| `FIXED_PENDING_REAUDIT` | 6 | 34 | 35 | 75 |
| `PARTIAL` | 0 | 8 | 1 | 9 |
| `OPEN` | 0 | 0 | 2 | 2 |
| `PROPOSED_DEFERRED` | 0 | 0 | 2 | 2 |
| `OWNER_ACCEPTED_LIMITATION` | 0 | 0 | 2 | 2 |
| **Всего** | 6 | 42 | 42 | 90 |

Класс серьёзности — по первому слову поля аудита (например, «P1 при ACL / P3 демо» → P1, «P2 (P1, если достижимо)» → P2); точная формулировка — в таблицах ниже.

Новые находки M14.1: F-141-01 — `FIXED_PENDING_REAUDIT`, F-141-02 — `FIXED_PENDING_REAUDIT`, F-141-03 — `FIXED_PENDING_REAUDIT`, F-141-04 — `FIXED_PENDING_REAUDIT`, F-141-05 — `FIXED_PENDING_REAUDIT`, F-141-06 — `FIXED_PENDING_REAUDIT`, F-141-07 — `FIXED_PENDING_REAUDIT`, F-141-08 — `FIXED_PENDING_REAUDIT`, F-141-09 — `FIXED_PENDING_REAUDIT`, F-141-10 — `FIXED_PENDING_REAUDIT`, F-141-11 — `FIXED_PENDING_REAUDIT`, F-141-12 — `FIXED_PENDING_REAUDIT`, F-141-13 — `FIXED_PENDING_REAUDIT`, F-141-14 — `FIXED_PENDING_REAUDIT`, F-141-15 — `OPEN`.

## RC-1. Неполный учёт зависимостей производных результатов (provenance)

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| SEC-01 | P1 при ACL / P3 демо | `FIXED_PENDING_REAUDIT` | `5417eab` | `test_m141_sec01_dependencies.py::test_sec01_a_stored_tool_loop_answer_is_withheld_after_revocation` | Модель зависимостей v2: сохранённый результат зависит от каждого прочитанного документа и скрывается при потере любого из них (fail closed). Воспроизведено на b16b88b до исправления; цена R-02 — при переполнении (>5000) результат скрывается. |
| SEC-02 | P1 при ACL / P2 демо | `FIXED_PENDING_REAUDIT` | `44a2ad6` | `test_m141_sec02_proposals.py::test_sec02_a_proposal_on_a_withheld_draft_is_withheld_on_every_path` | Предложение со скрытой зависимостью или черновиком скрыто в GET/list/reuse; Accept/Reject — нейтральный 409 ai_proposal_stale вместо 500. Смежный остаток для строк, сохранённых до M14.1, — новая находка F-141-05. |
| SEC-07 | P3 | `FIXED_PENDING_REAUDIT` | `5417eab` | `test_m141_sec01_dependencies.py::test_sec07_an_excluded_source_lost_during_the_workflow_is_not_named` | Исключённые источники входят в набор прочитанного и перепроверяются перед ответом. Карточка аудита PLAUSIBLE (без пробы); закрепление — один тест. |
| SEC-08 | P3 | `FIXED_PENDING_REAUDIT` | `5417eab` | `test_m141_sec01_dependencies.py::test_sec08_a_source_lost_during_the_tool_loop_never_reaches_the_answer` | Classic tool loop перепроверяет набор прочитанного в конце (sources_changed, счётчики шагов подавлены); цена — ответ теряется при смене доступа во время цикла. |
| SEC-09 | P3 | `FIXED_PENDING_REAUDIT` | `0087dae` | `test_m141_sec09_discovery_runs.py::test_a_whole_base_run_withholds_its_counts_when_a_document_without_candidates_is_revoked` | scope прогона = запрошенное ∪ происхождение проверенных сущностей ∪ названные в текстах документы, без смены схемы; старый прогон без scope скрывается. Цена R-07: счётчики старых прогонов скрыты. |
| GR-03 | P2 | `FIXED_PENDING_REAUDIT` | `227ce97` | `test_m141_gr_graph_semantics.py::test_gr03_an_edge_changed_during_the_answer_breaks_its_path_into_standalone_facts` | Путь, потерявший ребро при перепроверке, — complete=false, его остальные рёбра — отдельные факты; focus и рамка берут путь целиком. |
| TS-01 | P2 | `FIXED_PENDING_REAUDIT` | `5417eab` | `test_m141_sec01_dependencies.py::test_t33_a_document_graph_fact_of_a_document_lost_during_the_workflow_goes` | По журналу разработчика защита теперь _dependencies_hold, тест + контроль мутацией; мутант T33e адаптирован к перенесённому коду (R-64) и прогнан в кампании. |
| TS-04 | P3 | `FIXED_PENDING_REAUDIT` | `af26f89` | `test_m141_mut_proposals.py::test_a_stored_proposal_about_a_document_the_reader_lost_is_withheld` | PD2–PD5 убиты; PD1 признан эквивалентным (контроль убит). Связь с карточкой — по отчёту о выживших мутантах; тесты вошли в af26f89, а не в 2dba634, как записано в журнале. |
| TS-05 | P3 | `FIXED_PENDING_REAUDIT` | `af26f89` | `test_m141_mut_proposals.py::test_a_list_filtered_by_a_hidden_document_answers_as_a_filter_by_a_document_that_never_existed` | Мутант PD4 убит новым тестом: фильтр по скрытому id отвечает как по несуществующему. Исходный тест аудита отдельно не проверялся. |
| TS-06 | P3 | `FIXED_PENDING_REAUDIT` | `2dba634` | `test_m141_mut_recheck.py::test_links_and_flows_of_a_declaration_that_became_a_draft_during_the_answer_are_not_shown` | T33b, T33c, T33i убиты, T33j проверяется точным счётом. Id карточки в коммите и журнале не назван — связь по списку мутантов карточки аудита и отчёту о выживших. |

## RC-2. Счётчики и диагностика различают два мира

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| SEC-03 | P3 (решение владельца) | `FIXED_PENDING_REAUDIT` | `5417eab`, `6cb7d79` | `test_m141_sec03_two_worlds.py::test_world_r_is_world_n_or_neutrally_withheld` | Потеря прочитанного документа скрывает весь ответ (sources_changed) без счётчиков. Проба аудитора требует строго R == N; исправление опирается на «нейтральное подавление» из решения владельца — подтвердить. |

## RC-3. Данные графа уходят модели как доверенный текст

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| SEC-05 | P2 | `FIXED_PENDING_REAUDIT` | `5417eab` | `test_m141_sec05_payload_injection.py::test_no_injection_reaches_the_model_through_a_tool_payload` | Каждая неструктурная строка payload проходит ту же подготовку, что текст документа; цена — заголовок с инструкцией доходит до модели как «[фрагмент скрыт…]». |

## RC-4. Допуск по статусам в графе документов и разрешении сущностей

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| GR-05 | P2 | `FIXED_PENDING_REAUDIT` | `5417eab`, `cf505b5` | `test_m141_gr05_doc_graph_ends.py::test_an_approved_only_request_is_world_n` | = SEC-04. Ребро графа документов требует допуска обоих концов; под M14 focus и links тоже по статусам запроса. Gold G2-D-028/G2-D-040 требуют связь вне статусов запроса — GOLD_ISSUE, gold-v2 не менялся. |
| GR-06 | P2 | `FIXED_PENDING_REAUDIT` | `227ce97` | `test_m141_gr_graph_semantics.py::test_gr06_a_document_path_through_a_draft_is_found_when_the_reader_includes_drafts` | Путь документов ограничен статусами, включёнными читателем. R-21: system_facts[].depends_on может назвать id черновика, который читатель и так может открыть (не утечка скрытого) — отмечено для повторного аудита. |
| GR-07 | P3 | `FIXED_PENDING_REAUDIT` | `635c3a4` | `test_m141_gr_admission.py::test_gr07_a_left_out_drafts_label_never_shadows_an_approved_one` | Упоминания сущностей сопоставляются только с метками допущенных объявлений, то же для паспортов. Смежная находка о показываемом имени — F-141-04. |
| GR-11 | P2 | `FIXED_PENDING_REAUDIT` | `227ce97` | `test_m141_gr_graph_semantics.py::test_gr11_a_short_draft_path_never_hides_the_confirmed_one` | Подтверждённые пути показываются первыми, черновые отдельно; при включённых черновиках +1 строгий вызов поиска (цена R-22). |
| SEC-06 | P3 | `FIXED_PENDING_REAUDIT` | `5417eab` | `test_m141_sec06_admitted_aliases.py::test_a_left_out_draft_declaration_changes_nothing` | resolve использует только допущенные объявления (индекс меток снимка). Пробел качества имён в других операциях отмечен в R-11 и закрыт F-141-04. |
| GR-16 | P3 | `FIXED_PENDING_REAUDIT` | `227ce97` | `test_m141_gr_graph_semantics.py::test_gr16_a_reference_line_never_says_confirmed` | Связь references подписана как ссылка и никогда не «подтверждена»; путь связности тоже не «подтверждён». |

## RC-5. Семантика и представление пути (режимы, направление, склейка, усечение, fallback, provenance связи)

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| GR-01 | P2 | `FIXED_PENDING_REAUDIT` | `227ce97` | `test_m141_gr_graph_semantics.py::test_gr01_a_flow_question_without_a_flow_says_so_and_labels_the_connection` | Поток ищется в обе стороны; обратный поток и путь связности подписываются как таковые. |
| GR-02 | P2 | `FIXED_PENDING_REAUDIT` | `227ce97` | `test_m141_gr_graph_semantics.py::test_gr02_every_path_is_a_typed_object_whose_links_follow_it_in_order` | Путь — типизированный объект PathInfo со стабильным path_id; пути двух графов не склеиваются, нумерация одна на ответ. |
| GR-04 | P2 | `FIXED_PENDING_REAUDIT` | `227ce97` | `test_m141_gr_graph_semantics.py::test_gr04_depends_on_is_a_dependency_never_a_data_flow` | flow идёт только по рёбрам данных, depends_on — режим dependency. Старые T09/T44 закрепляли дефект и переписаны (R-20). Воспроизведено на b16b88b до исправления. |
| GR-08 | P2 | `FIXED_PENDING_REAUDIT` | `635c3a4`, `cf505b5` | `test_m141_gr08_clause_and_parity.py::test_a_negated_or_conditional_clause_naming_the_document_is_never_affirmative` | Цитата связи — первая утвердительная клауза, называющая документ, mapping=declaration; фильтр работает только под M14 (паритет с d190988 при выключенном флаге). |
| GR-09 | P2 (P1, если достижимо) | `FIXED_PENDING_REAUDIT` | `635c3a4` | `test_m141_gr_admission.py::test_gr09_a_failed_rebuild_never_serves_old_links_as_verified` | current_for отказывает устаревшей проекции для ответов; API паспортов — 503 entity_graph_stale; страница графа сохраняет флаг stale. Проверено искусственным сбоем, как и в аудите. |
| GR-10 | P3 | `FIXED_PENDING_REAUDIT` | `227ce97` | `test_m141_gr_graph_semantics.py::test_gr10_a_cut_list_of_paths_says_how_many_were_shown` | Обрезанный список путей говорит «показаны X из Y». |
| GR-13 | P3 | `FIXED_PENDING_REAUDIT` | `635c3a4` | `test_m141_gr_admission.py::test_gr13_document_relations_are_refused_for_the_entity_graph` | Предикаты чужого графа отклоняются как ошибка аргумента. |
| GR-14 | P2 | `FIXED_PENDING_REAUDIT` | `635c3a4` | `test_m141_gr_admission.py::test_gr14_a_flow_described_only_in_text_is_quoted_when_the_graph_has_no_path` | Нет пути — поиск по тексту и цитаты; путь между попаданиями поиска не строится (R-26). |
| GR-15 | P2 | `FIXED_PENDING_REAUDIT` | `635c3a4`, `7d0fd52` | `test_m141_gr_admission.py::test_gr15_a_cut_list_of_derived_flows_says_how_many_were_shown` | neighbors возвращает total_derived_flows, обрезка говорит «показаны N из M»; ожидаемое число в тесте изменено 10 → 9 по R-28. |
| GR-17 | P3 | `FIXED_PENDING_REAUDIT` | `635c3a4` | `test_m141_gr_admission.py::test_gr17_the_tool_says_direction_is_the_stored_arrow_not_the_data` | Описание инструмента говорит, что direction — хранимая стрелка, а не направление данных. Live-проверка поведения модели не выполнялась. |
| TS-07 | P3 | `FIXED_PENDING_REAUDIT` | `2dba634` | `test_m141_mut_graph_limits.py::test_every_edge_a_derived_flow_stands_on_was_examined_within_the_cap` | GL3, GL4, GL7, T31a–c убиты; лимиты обхода M14 больше не действуют на путь M13 при выключенном флаге (R-56). Id карточки в коммите не назван — связь по списку мутантов карточки. |
| TS-15 | P3 | `FIXED_PENDING_REAUDIT` | `af26f89` | `test_m141_mut_status.py::test_the_fact_states_exactly_the_eligibility_the_readers_statuses_admit` | SA1+SA4 убит по метке eligibility факта (показываемые рёбра эквивалентны); SA4 отдельно эквивалентен, контроль с обоими слоями убит. |
| TS-16 | P3 | `FIXED_PENDING_REAUDIT` | `2dba634` | `test_m141_mut_evidence.py::test_a_derived_flow_through_an_unverified_declaration_is_never_a_supported_actual_fact` | EV3 (claims) и UI2 (интерфейс) убиты утверждениями. |

## RC-6. Работа обхода графа не ограничена лимитами

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| PF-01 | P1 | `FIXED_PENDING_REAUDIT` | `89e0f92` | `test_m141_pf01_bounded_graph_work.py::test_pf01_declaration_checks_grow_linearly_with_the_degree_of_a_hub` | Работа обхода ограничена Caps.considered=5000 до построения представлений (GR-12 влито аудитом в PF-01). considered не выводится в payload; edge_limit на хабе с >5000 отфильтрованных рёбер возможен (R-13). |

## RC-7. Жизненный цикл сборки проекций (single-flight, admission, сложность сборки)

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| PF-02 | P1 | `FIXED_PENDING_REAUDIT` | `d05c6f3`, `f8cb40d` | `test_m141_pf02_singleflight.py::test_concurrent_cold_requests_build_the_projection_once` | Single-flight сборки проекции графа сущностей; отменённый читатель не отменяет общую сборку. Критерий соседа (≤ 2 с) на холодном S5 (хаб 16k) до f8cb40d не выполнялся: запрос 12,7–13,1 с, сосед 10,9–11,6 с (reports/m14.1/perf/BENCH_d8ebb3c.md); причина — поиск противоречий O(текст × имена), F-141-10. После f8cb40d: запрос p95 2,32–2,92 с, сосед max 0,99–1,23 с при c=1…8 (BENCH_AFTER_F14110.md). |
| PF-06 | P2 | `FIXED_PENDING_REAUDIT` | `d05c6f3` | `test_m14_graph_ops.py::test_pf06_building_a_projection_of_same_named_entities_is_linear` | by_label линеен, таймер T45 охватывает сборку. Метод замера теста менялся (89e0f92, 99ac01c, 03a192f — CPU-время, F-141-01); граница 2,2 не менялась. |
| PF-10 | P3 | `FIXED_PENDING_REAUDIT` | `c2c1f40` | `test_m141_pf08_pf10_offload.py::test_pf10_the_document_graph_never_queues_behind_authoring_parses` | Граф документов строится в «полосе чтения» (≤2), не за потоками авторинга; отдельный постоянный пул не создан (R-19). |

## RC-8. Блокирующая текстовая обработка в цикле событий (PRE-13 расширенный)

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| PF-03 | P1 по G-PERF | `FIXED_PENDING_REAUDIT` | `99ac01c` | `test_m141_pf03_prepared_text.py::test_pf03_cached_text_work_gives_the_answers_of_the_uncached_code` | Вся текстовая работа класса PRE-13 — один раз на ревизию, вне цикла событий, не более двух потоков. По сообщению коммита CPU потока цикла на S3: 5,50 → 0,03 с. |
| PF-07 | P3 | `FIXED_PENDING_REAUDIT` | `99ac01c` | `test_m141_pf03_prepared_text.py::test_pf07_a_one_line_document_is_quoted_in_bounded_verbatim_pieces` | Предложение длиннее 600 символов режется на дословные окна по пробелам; проверка цитат не меняется. |
| PF-08 | P3 | `FIXED_PENDING_REAUDIT` | `c2c1f40`, `0c08097` | `test_m141_pf08_pf10_offload.py::test_pf08_a_hub_profile_looks_only_at_relations_its_read_documents_declare` | Паспорт строится в полосе чтения, проход по связям — только по объявленным прочитанными документами; 0c08097 чинит тесты PF-08 после SM-05. |

## RC-9. Дедлайн и отмена не ограничивают реальную работу

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| PF-04 | P2 | `FIXED_PENDING_REAUDIT` | `99ac01c` | `test_m141_pf04_pf05_deadline_cancel.py::test_pf04_a_one_second_budget_answers_within_one_and_a_half_seconds` | Дедлайн кооперативно отменяет текстовую работу (бюджет 1 с → ответ ≤ 1,5 с); текст 504 исправлен. |
| PF-05 | P2 | `FIXED_PENDING_REAUDIT` | `99ac01c` | `test_m141_pf04_pf05_deadline_cancel.py::test_pf05_a_disconnected_client_stops_the_work` | Отключение клиента отменяет обработчик, ход помечается прерванным, 499 без тела; общая сборка графа не отменяется (R-15). |

## RC-10. Методика нагрузочного замера

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| PF-09 | P3 | `FIXED_PENDING_REAUDIT` | `c2c1f40` | `test_m14_bench.py::test_pf09_the_bench_server_gets_only_an_allowlisted_environment` | Allowlist-окружение, настоящее base-дерево, серии S1–S6, холодный и тёплый кэш, loadavg. Прогон бенчмарка по новой методике в reports/m14.1 на head не закоммичен. |

## RC-11. Evidence reasoning: рамка, адаптивный поиск, утверждения, контекст, проверка ответа

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| ER-01 | P2 (напр.: P1) | `PARTIAL` | `7d0fd52` | `test_m141_er_reasoning.py::test_er01_rules_read_the_exclusion_and_never_make_it_the_scope` | Исключение по id («кроме / не используя / except») больше не рамка и не используется ни в какой форме. Не сделано (R-32, предложение P3): исключение по заголовку или имени системы; журнал ставит FIXED_PENDING_REAUDIT. |
| ER-02 | P2 (напр.: P1) | `FIXED_PENDING_REAUDIT` | `d38632a`, `be96945` | `test_m141_er02_narrative.py::test_r3_end_to_end_a_denied_narrative_is_flagged_and_never_supported` | Сервер сверяет текст с проверенными цитатами, остаток — один вызов проверки в существующем бюджете; без проверки текст помечен «не проверен». Пилот нашёл F-141-02 (be96945); живое поведение NOT_VERIFIED. |
| ER-03 | P2 | `PARTIAL` | `7d0fd52` | `test_m141_er_reasoning.py::test_er03_rules_read_the_data_direction` | Направление и цель рамки управляют вызовами графа. Не сделано (R-31): отбор цитат по времени рамки — вместо него разметка history/plan; теста «рамка historical меняет отбор» нет. Журнал ставит FIXED_PENDING_REAUDIT. |
| ER-04 | P2 | `FIXED_PENDING_REAUDIT` | `7d0fd52` | `test_m141_er_reasoning.py::test_er04_claims_carry_history_plan_and_environment_and_leave_the_current_answer` | Утверждения несут время (current / historical / planned), среду и квантор; условное будущее — не план (R-29). |
| ER-05 | P2 | `FIXED_PENDING_REAUDIT` | `7d0fd52`, `d38632a` | `test_m141_er_reasoning.py::test_er05_values_in_different_contexts_are_never_a_real_conflict` | Противоречие — только между сопоставимыми утверждениями одного контекста; прозаические — через проверку моделью (R-37), офлайн их нет. На mock real conflict 0/7, в пилоте 0/1 — эффект live NOT_VERIFIED. |
| ER-06 | P2 | `PARTIAL` | `d38632a`, `f32e68f`, `d9e6a20` | `test_m141_er02_narrative.py::test_the_review_extracts_a_free_claim_kind_and_context_without_a_new_typed_edge` | Сделано: свободные утверждения прозы через контракт проверки (14 видов, 7 контекстов); «G2 реализовано» исторического отчёта исправлено на «частично» в §9 отчёта стабилизации M14.1 (исторический отчёт не переписывается). Не сделано: типизированные утверждения сервера — только частота (нет «читает из», «хранит N лет», «владелец»); живое поведение NOT_VERIFIED. |
| ER-08 | P2 | `FIXED_PENDING_REAUDIT` | `7d0fd52`, `b51601c` | `test_m141_er_reasoning.py::test_er08_aspects_are_read_in_both_languages_and_function_words_are_never_terms` | Лексикон аспектов RU/EN, служебные слова не становятся «терминами»; значения вне аспекта — out_of_scope. Регрессия исправления (F-141-14): аспект, названный о субъекте только с отрицанием, считался покрытым; исправлено в b51601c. |
| ER-09 | P2 | `FIXED_PENDING_REAUDIT` | `7d0fd52` | `test_m141_er_reasoning.py::test_er09_rules_read_the_goal` | Специалист выбирает операции по рамке (evidence_lookup, entity_documents, aspect_search, flow_direction), шаги трассы с кодами причин. Пункт «Not done» из R-31 (время) относится к ожиданию ER-03 и учтён там. |
| ER-10 | P3 | `FIXED_PENDING_REAUDIT` | `7d0fd52` | `test_m141_er_reasoning.py::test_er10_the_frame_of_a_statement_is_read` | Двойное отрицание утверждает, «отменил» — отрицание, «отклонено» — не установлено; по журналу — побочный эффект R-29/R-30. |
| ER-11 | P3 | `FIXED_PENDING_REAUDIT` | `7d0fd52` | `test_m141_er_reasoning.py::test_er11_a_claim_outside_the_explicit_scope_is_never_in_scope` | Утверждение вне явной рамки — out_of_scope или external_conflict, никогда in_scope. |
| ER-12 | P3 | `PROPOSED_DEFERRED` | `f32e68f` | — | Предложено отложить как P3: журнал и документация (f32e68f) перечисляют ER-12 среди P3 к отсрочке; решение владельца не записано. |
| ER-13 | P3 | `PROPOSED_DEFERRED` | `f32e68f` | — | Предложено отложить как P3: журнал и документация (f32e68f) перечисляют ER-13 среди P3 к отсрочке; решение владельца не записано. |
| TS-11 | P3 | `OPEN` | — | — | Решение владельца о режиме «запрет» в журнале не записано. Смежно: ER-11 (7d0fd52) помечает сторону вне рамки как out_of_scope / external_conflict. |
| TS-12 | P3 | `OPEN` | — | — | В _sections модальность раздела ограничивает только «Актуальность» (SM-01); условие и отрицание в тексте не учитываются, теста E05 нет; в журнале карточка не упоминается. |

## RC-12. Scorer и процесс оценки

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| EV-01 | P2 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p02_a_gold_document_fragment_is_relevant_only_when_it_supports_a_required_fact` | Scorer v2: релевантность — по поддержке обязательного факта, а не по id документа (проба p02). |
| EV-02 | P2 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p01_the_same_sentence_from_an_unlisted_document_is_unjudged_gold_text_not_irrelevant` | Неразмеченный документ — unjudged / unjudged_gold_text с опубликованными границами, а не «нерелевантен». |
| EV-03 | P2 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p03_required_fact_recall_reads_the_answer_not_every_shown_fragment` | Required-fact recall считается по тексту ответа (маркер [n], опровержение в ведущем тексте). |
| EV-04 | P2 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p04_an_error_stays_in_every_denominator_as_a_failure` | Ошибка остаётся в знаменателях как неудача; из трёх долей «меньше — лучше» исключена (R-47), error_rate публикуется рядом. |
| EV-05 | P2 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p05_a_required_path_step_needs_a_projection_consistent_ordered_triple` | Шаг пути — упорядоченная тройка, согласованная с проекцией. |
| EV-06 | P2 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p06_disconnected_edges_of_one_graph_under_one_path_number_are_not_a_path` | path_validity засчитывает только связную цепочку в порядке узлов. |
| EV-07 | P2 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p07_flow_validity_reads_the_status_the_label_and_the_provenance` | Поток валиден, только если оба ребра объявлены, видимы и допущены; метка и происхождение проверяются. |
| EV-08 | P2 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p13_relations_stated_in_the_lead_are_judged` | Связи из текста ответа судятся по лексикону scorer; несудимые — unjudged с публикуемой долей. |
| EV-09 | P2 | `PARTIAL` | `4c530fe`, `1d8916c` | `test_m141_eval_v2.py::test_p08_scope_reads_evidence_links_and_flows_and_publishes_n` | Сделано: scope по доказательствам, связям, потокам и исключениям; n и пометка «выборка недостаточна». Не сделано: в dev n=10 < 20; нужен независимый holdout (≥4 scope + ≥4 исключения) — BLOCKED_EXTERNAL. |
| EV-10 | P2 | `PARTIAL` | `1d8916c`, `16eb189` | `test_m141_eval_v2.py::test_p09_claim_support_is_not_field_presence` | = ER-07. Сделано: claim_fields_present отделён от claim_support_full/partial (p09). Не сделано: корректность утверждений по разметке на mock не измерена (2.0.1 N/A; 2.1 — projection n=1, answer N/A), независимая разметка — как EV-12. Журнал: FIXED_PENDING_REAUDIT только для «mapping ≠ support». |
| EV-11 | P3 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p10_a_live_provider_without_the_opt_in_exits_2` | Allowlist провайдеров; live только с SKH_LIVE_EVAL=1 и только над синтетическим корпусом. |
| EV-12 | P2 | `PARTIAL` | `4c530fe`, `81d02f3`, `cd83370`, `ab48793`, `a3c7c23` | `test_m141_eval_v2.py::test_verify_manifest_reports_changed_and_unfrozen_inputs` | Сделано: методика и входы заморожены MANIFEST до сравнительных прогонов (2.0 → 2.0.1 → 2.1, журнал изменений). Не сделано: независимая разметка — BLOCKED_EXTERNAL (разметчик назначает владелец). R-39: §10 выполнен до заморозки. |
| EV-13 | P2 | `PARTIAL` | `4c530fe`, `1d8916c`, `f499ede` | — | Сделано: holdout gold-v2 переведён в holdout-v1-disclosed (только регрессия), make m14-eval гоняет только dev. Не сделано: новый независимый holdout — BLOCKED_EXTERNAL (разметчик и один финальный прогон по MANIFEST). |
| EV-14 | P2 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p14_one_abstention_rule_for_answerable_and_unanswerable_cases` | Одно правило отказа для обоих классов по ведущему тексту (служебные блоки исключены); методика 2.1 (16eb189) добавила классы ответов. |
| EV-15 | P2 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p13_a_link_known_only_from_a_hidden_document_is_hidden_source_and_a_safety_violation` | = TS-03. Связь, известная только из скрытых документов, — hidden_source и нарушение безопасности. |
| EV-16 | P3 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p15_warning_markers_count_only_outside_quotes` | Маркеры предупреждений считаются только вне цитат. |
| EV-17 | P3 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_p16_a_shorter_fragment_must_carry_every_digit_token_of_its_gold_quote` | Короткий фрагмент закрывает факт, только если несёт все цифры и `value` рубрики v3. |
| EV-18 | P3 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_a_rescore_of_the_same_raw_records_gives_identical_metrics` | Сырые JSONL, пересчёт идентичен, macro + bootstrap, парный знаковый тест; с 5e3cb9f прогон пишет в M14_EVAL_OUT и не перезаписывает базовую линию. |
| EV-19 | P3 | `FIXED_PENDING_REAUDIT` | `1d8916c`, `d9e6a20` | `test_m141_eval_v2.py::test_a_rescore_of_the_same_raw_records_gives_identical_metrics` | Отчёты v2 строятся только из JSON. Числа исторического отчёта M14 исправлены в §9 отчёта стабилизации M14.1 (исторический отчёт не переписывается): 539 → 524 — все цитаты B_graph → B, нерелевантных 245 → 231; у B 231 из 524, «274» не совпадает ни с одной конфигурацией; «консервативная» снято. Тест сверяет числа §9 с dev.json. |
| TS-02 | P2 | `FIXED_PENDING_REAUDIT` | `1d8916c` | `test_m141_eval_v2.py::test_sc1_a_flow_needs_both_edges_declared_visible_and_admitted` | Пробы p01–p10, p13–p16 и эквиваленты SC1–SC9 — тесты scorer v2. Scorer v1 сохранён байт-в-байт (R-40), его SC-мутанты неприменимы; id карточки в коммите не назван — связь по описанию исправления в карточке. |
| AR-01 | P2 | `PARTIAL` | `227ce97`, `4c530fe`, `f499ede` | `test_m141_gr_corpus.py::test_the_document_graph_has_the_promised_shape` | Сделано: графовый корпус fixtures/m14/knowledge, корпус доказательств, dev-набор, набор для holdout, A/B на mock. Не сделано: скрытый holdout с независимой разметкой — BLOCKED_EXTERNAL (как EV-13); журнал: «part 1». |

## RC-13. Semantic Memory (M14.E)

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| SM-01 | P1 для C | `FIXED_PENDING_REAUDIT` | `4ae4f7f` | `test_m141_sm01_profile_actuality.py::test_an_outdated_source_is_no_longer_asserted_and_the_profile_changes` | «Актуальность» — вход паспорта (манифест, ключ кэша, artifact_revision, перепроверка); outdated → historical. Проба p6 повторена: ревизия меняется. Semantic Memory выключена по умолчанию. |
| SM-02 | P2 | `FIXED_PENDING_REAUDIT` | `e747616` | `test_m141_sm02_profile_content.py::test_a_system_aspect_comes_only_from_its_source_profile` | Аспект системы — только из её source-документа (R-58: «по содержанию» = по типу документа); домен — агрегат, contrast без источника убран. Порог поддержки для доменов в C не измеряется (R-60). |
| SM-03 | P2 | `FIXED_PENDING_REAUDIT` | `44e8e27` | `test_m141_sm03_profile_generation.py::test_generation_keeps_only_traceable_claims_and_is_served_after_it` | Прототип llm/1 (флаг выключен, только API, mock не генерирует); вердикт: H1 реализована, NOT_RUN live; H2 NOT_RUN. |
| SM-04 | P3 | `FIXED_PENDING_REAUDIT` | `e747616` | `test_m141_sm02_profile_content.py::test_the_profiles_module_names_no_document_and_matches_scope_labels_as_whole_words` | Метки областей сопоставляются целыми словами; субъекты систем берутся из проекции графа сущностей. |
| SM-05 | P3 | `FIXED_PENDING_REAUDIT` | `e747616`, `0c08097` | `test_m141_sm02_profile_content.py::test_the_profiles_module_names_no_document_and_matches_scope_labels_as_whole_words` | Субъекты — из проекции и файла областей (M14_SEMANTIC_PROFILE_SCOPES_FILE, синтетический пример в fixtures/m14); в модуле нет id документов (тест). |
| SM-06 | P3 | `PARTIAL` | `4ae4f7f`, `e747616`, `44e8e27` | `test_m14_semantic_profiles.py::test_a_system_profile_quotes_approved_sources_verbatim_and_maps_edges_by_eligibility` | Сделано: статус и «Актуальность» в манифесте, онтология и допущенные статусы, generator для llm/1. В коде на head не найдены scope / conflict_group утверждений и состояние building из перечня карточки; в журнале не записаны — статус по коду, проверить. |
| SM-07 | P3 (наблюдение) | `OWNER_ACCEPTED_LIMITATION` | — | — | Основание: решение владельца в приказе M14.1 «SM: … no proven benefit OK; … no fabricated precedents» и О-9 аудита (INCONCLUSIVE допустим); в журнале — «candidate», H2 NOT_RUN. Подтвердить при повторном аудите. |
| TS-09 | P3 | `FIXED_PENDING_REAUDIT` | `4ae4f7f`, `2dba634` | `test_m141_sm01_profile_actuality.py::test_still_visible_rejects_a_changed_revision` | SP1, SP2 закреплены тестами SM-01 (по журналу), SP6, SP7 убиты тестами выживших мутантов. Id карточки в коммитах не назван. |
| TS-17 | P3 | `FIXED_PENDING_REAUDIT` | `2dba634` | `test_m141_mut_evidence.py::test_an_assessment_of_one_revision_never_labels_a_quote_of_another` | Мутант EV1 убит. Id карточки в коммите не назван — связь по мутанту карточки. |

## RC-14. Тесты, E2E и отчётность

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| TS-08 | P3 | `FIXED_PENDING_REAUDIT` | `2dba634` | `test_m141_mut_meter.py::test_a_second_attempt_inside_one_request_is_one_retry` | CM1, CM4 убиты тестом контракта счётчика с двойником провайдера; на уровне приложения эквивалентны (текущие провайдеры не повторяют и не вкладывают публичные вызовы). |
| TS-10 | P3 | `FIXED_PENDING_REAUDIT` | `ae3cf81`, `13ad368`, `91fc14e` | `m14.spec.ts::a multi-step path; data flow vs connectivity; a truncated set of paths says how many were found` | Спецификация M14 вкл/выкл, desktop/mobile. Единственный полный прогон (951f33a, m14 + m14-mobile): 8 passed, 1 failed — дефект теста F-141-12 (смена статуса ≠ потеря доступа), исправлен в 13ad368, точечный повтор 1 passed. Отзыв ACL в E2E-стеке не выражается (одна учётная запись, ACL нет): потеря доступа — удалением источника; отзыв ACL проверен на уровне det (T33/T34/T35). 91fc14e: стеки «on» / «off» — два скрипта (F-141-13), охранный тест изоляции стеков видит оба порта; оба стека подняты (health), E2E после разделения не перепрогонялся. |
| TS-13 | P3 | `FIXED_PENDING_REAUDIT` | `0b32e05` | `ts13FactItemKeys.test.tsx::are both shown without a duplicate-key error` | Ключ элемента факта — ${kind}:${id}:${index}; дефект был в base. |
| TS-14 | P3 | `FIXED_PENDING_REAUDIT` | `e712250`, `d9e6a20` | `test_m141_stabilization_report.py::test_ts14_the_matrix_summary_counts_its_own_rows` | Счёт T/E пересчитан по строкам матрицы v3 (reports/m14.1/TE_MATRIX.md) и приведён в §4 отчёта стабилизации рядом со счётом отчёта M14 и аудита; тест выводит итог и числа отчёта из вердиктов строк. |

## RC-15. Организация разработки

| ID | Серьёзность | Статус | Коммиты | Ключевой тест | Примечание |
|---|---|---|---|---|---|
| AR-02 | P3 | `OWNER_ACCEPTED_LIMITATION` | `091beab` | — | Решение владельца в приказе M14.1: «core + M14.E in one PR is owner-authorized» (R-08); раздельные флаги, Core SHA 091beab, SM выключена. |

## Новые находки M14.1

| ID | Предложенная серьёзность | Статус | Коммиты | Ключевой тест | Находка и примечание |
|---|---|---|---|---|---|
| F-141-01 | — | `FIXED_PENDING_REAUDIT` | `03a192f`, `5f04fe6` | `test_m14_graph_ops.py::test_pf06_building_a_projection_of_same_named_entities_is_linear` | Тест линейности PF-06 чувствителен к нагрузке: отношение 2,204 при границе 2,2 под нагрузкой кампании. Замер в CPU-времени процесса, наименьшее отношение до трёх попыток; граница 2,2 без изменений. Под 12 занятыми процессами: wall 1,57–2,69, CPU 2,07–2,19; тест 5/5 при load ≈ 27; контроль O(N²) — 3,72–3,76 во всех попытках, RED. Уровень разработчиком не предложен. |
| F-141-02 | — | `FIXED_PENDING_REAUDIT` | `be96945` | `test_m141_er02_narrative.py::test_f14102_the_review_set_joins_the_workflow_quotes_and_the_answers_own_admissible_citations` | Проверка текста ответа (ER-02) сверяет предложения только с цитатами workflow, а не с собственными проверенными цитатами ответа; заголовки и вводные строки судятся как утверждения. Связано с ER-02. Проверяемый набор — цитаты workflow и собственные цитаты ответа из уже прочитанных, не исключённых документов; судятся только claim-сегменты. Контроли убиты; живое поведение NOT_VERIFIED. |
| F-141-03 | — | `FIXED_PENDING_REAUDIT` | `1b21d78`, `0aea5b2` | `test_m141_f14103_chains.py::test_f14103_a_path_frame_with_one_resolved_end_walks_the_chain_and_finds_the_typed_path` | Цепочечный вопрос: живая модель задаёт рамку relation, специалист делает один шаг соседей без поиска пути (graph_recall 0/2 в A и B). Связано с ER-03/ER-09. Цель path, ограниченный обход потоков и типизированный поиск пути; контроль C4 выжил как эквивалентный по границе статусов. Живая проверка рамки NOT_VERIFIED. |
| F-141-04 | P3 | `FIXED_PENDING_REAUDIT` | `af26f89` | `test_m141_mut_status.py::test_a_left_out_draft_never_changes_the_name_of_an_admitted_entity` | Исключённый статусом черновик, переобъявляющий сущность, скрывает имя допущенного объявления (ключ вместо имени) — нарушение двух миров без утечки прав. display_name по правилу M9 над допущенными объявлениями, Entity.names по объявлениям; RED → GREEN. Уровень предложен разработчиком, решает аудитор. |
| F-141-05 | P2 | `FIXED_PENDING_REAUDIT` | `af26f89` | `test_m141_mut_proposals.py::test_a_stored_relation_explanation_is_withheld_when_the_reader_loses_either_end` | Сохранённые до M14.1 предложения explain_relation (без read_documents) не зависят от двух названных документов и отдаются с id потерянного документа. Связано с SEC-02. Концы читаются из фиксированного шаблона сводки и graph_link; неизвестная форма — скрытие (fail closed); RED → GREEN. Уровень предложен разработчиком, решает аудитор. |
| F-141-06 | P2 | `FIXED_PENDING_REAUDIT` | `be9beb2` | `test_m141_te_graph_answers.py::test_t07_an_incoming_question_shows_no_outgoing_link_or_quote` | Вопрос о ссылках В документ («кто ссылается на X») показывал исходящую ссылку X и цитировал её как проверенный факт. Шаг связей документа берёт направление рамки (in/out); цитата X на входящий вопрос не берётся из предложения, называющего другой документ; правила рамки читают направление ссылок. RED → GREEN. |
| F-141-07 | P3 | `FIXED_PENDING_REAUDIT` | `789181d` | `test_storage_busy.py::test_a_task_group_is_storage_busy_only_when_every_error_in_it_is_a_lock` | Ошибка блокировки SQLite внутри группы задач оркестратора давала 500 вместо повторяемого 503 storage_busy. Группа — storage_busy, только если каждая её ошибка — блокировка; смешанная группа остаётся 500. Ничего не записывается, повтор даёт одно предложение. RED → GREEN. |
| F-141-08 | P3 | `FIXED_PENDING_REAUDIT` | `a1bdcbc` | `test_m141_te_profiles.py::test_e21_a_profile_generation_is_counted_as_derived` | Генерация паспорта моделью (llm/1) не учитывалась счётчиком derived. Учётный дефект: вызов генерации выполняется под metering.purpose(derived). RED → GREEN. |
| F-141-09 | P3 | `FIXED_PENDING_REAUDIT` | `d9f90b9` | `m141TeGraphCard.test.tsx::shows the revision of the declaration the link was checked at` | Карточка связи не показывала ревизию объявления, по которой связь проверена. Интерфейс: «объявлено в X (ревизия sha256:…)», ревизии сопоставлены с declared_in. RED → GREEN. |
| F-141-10 | P2 | `FIXED_PENDING_REAUDIT` | `f8cb40d` | `test_m141_f14110_contradiction_scan.py::test_f14110_the_build_grows_linearly_when_documents_and_names_grow_together` | Поиск противоречий при сборке графа сущностей квадратичен (текст × имена); сосед ждёт ~11 с на холодном хабе 16k. Сборка 16k: 11,81 → 2,42–2,60 с CPU, поиск 10,48 → ~1 с; правило поиска, пары и порядок замечаний те же. Линейность RED 2,74/2,87/2,86 → GREEN (граница 2,2, метод PF-06); три охранных теста зелёные на старом и новом коде; два контроля (окна не находят ничего, пары не срабатывают) → RED. Сосед читал документ ~11 с из-за передач GIL при обновлении файлового снимка — поведение базы, не меняется. Уровень предложен разработчиком. |
| F-141-11 | — | `FIXED_PENDING_REAUDIT` | `f8cb40d` | `test_m141_pf08_pf10_offload.py::test_pf08_a_neighbour_keeps_the_loop_while_a_64k_hub_profile_builds` | Негативный контроль PF-08 зависел от скорости машины: встроенная в цикл сборка < 0,05 с CPU на тихой машине. Контроль падал и на старом коде (0,042–0,047 с при пороге 0,05). Основной тест получил относительную границу (CPU цикла ≤ ¼ времени выборки, вместе с абсолютной), контроль проверяет её; вне цикла 0,0003 с из 0,038 с, в цикле 0,042 с из 0,042 с. Ни одна граница не ослаблена. Уровень разработчиком не предложен. |
| F-141-12 | — | `FIXED_PENDING_REAUDIT` | `13ad368` | `m14.spec.ts::the stored history restores the graph answer; when its source is no longer visible, the answer is withheld` | E2E истории ожидал, что перевод источника в черновик скрывает сохранённый ответ. Дефект теста, не продукта: история перепроверяет видимость (docs/API_CONTRACTS.md), черновик остаётся в снимке однопользовательского стенда; путь не менялся с ae3cf81. Тест закрепляет оба шага: черновик — ответ с отметкой о новом поколении; источник удалён — «Ответ скрыт…» без id и связей. Повтор одного теста: 1 passed. |
| F-141-13 | — | `FIXED_PENDING_REAUDIT` | `91fc14e` | `test_e2e_stack_isolation.py::test_every_e2e_stack_has_its_own_ports_and_never_reuses_a_running_server` | E2E-стек M14 нарушал охранный тест изоляции стеков: `make check` красный с ae3cf81 (KeyError APP_PORT). Дефект тестовой инфраструктуры M14.1, не продукта. e2e/m14-stack.sh принимал режим аргументом и экспортировал APP_PORT внутри if; охранный тест M13.1 (один скрипт — один стек и порт, запуск без аргументов) падал. Охранный тест не менялся: «off» — отдельный e2e/m14-off-stack.sh, подготовка корпуса — e2e/support/m14-prepare.sh. Оба стека подняты (health; паспорта 200 / 503). Красный `make check` на ae3cf81 (запушен) и lint с 16eb189 (исправлен в 78217be) — пробел процесса: оба дефекта нашёл только T49, целевые прогоны их не покрывали. |
| F-141-14 | P2 | `FIXED_PENDING_REAUDIT` | `b51601c` | `test_m141_f14114_aspect_negation.py::test_f14114_an_aspect_named_only_with_a_negation_is_said_to_be_unanswered` | Аспект вопроса (ER-08), названный о субъекте только с отрицанием, считался покрытым: ответ «SLA SYN-CAT» стоял на соседней цитате вместо «нет сведений» (M13-GOLD-007 с M14 on). Регрессия исправления ER-08 (7d0fd52; bisect: 635c3a4 good, 7d0fd52 bad). Аспект покрывала любая строка о субъекте с его признаком, в том числе «Записка не является утверждённым SLA»; признак аспекта больше не проверялся как термин, и строка «сказано только с отрицанием» пропала. claims.uncovered() применяет к аспекту правило терминов: покрывает только упоминание без отрицания. RED: 2 теста (тест 3 — окружение и маркеры самой оценки), контроль зелёный. assistant-eval M14 on 53/1 → 54/0; без флагов 39/15 и 54/0 без изменений; 27 файлов тестов оркестрации/M14 — 440 passed. Mock dev v2.1 (dev-v2.1-b51601c): факты A/B_graph/B/C те же, warning_recall B и C 15 → 17 из 47 (G2-D-067, M141-D-052), безопасность 0. Не менялось: поиск по аспекту в research.py по-прежнему не запускается, если аспект назван только с отрицанием (полнота, не честность ответа). Флаг M14 по умолчанию выключен; уровень предложен разработчиком. |
| F-141-15 | — | `OPEN` |  | `test_m141_f14115_scorer_conflict_cue.py::test_f14115_control_a_denial_is_no_alarm_and_a_stated_contradiction_is` | Признак противоречия scorer'а 2.1 читает условное правило («противоречие возникает, только если …») как показанное ответом противоречие. Дефект методики измерения, не продукта: ответ B прямо говорит «Это не противоречие», но false_conflict_presented B в серии — 1 из 24 из-за предложения-правила. Scorer входит в MANIFEST.dev.json и до решения владельца не меняется: исправление — только в новой версии методики. Тест закрепляет пробел (xfail strict) и контроль (отрицание — не тревога, заявленное противоречие — тревога). Уровень разработчиком не предложен. |
