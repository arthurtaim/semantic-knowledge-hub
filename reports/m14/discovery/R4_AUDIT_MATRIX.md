# M14.0 — R4: уроки аудитов M12 / M13 / M13.1 и матрица предотвращения для M14

| | |
|---|---|
| Дерево | worktree `<worktree>`, `main` `5e96f7e` (код = выпуск `eb04832`; после него в `main` только docs-governance) |
| Дата | 2026-12-09 |
| Объём | только чтение: код, тесты, отчёты аудитов в дереве; исходный аудит M12 — `git show b4e88e5:m12-independent-audit-af0da2f/…` (ветка не извлекалась); пакет владельца `M14_Graph_Intelligence_Package/` 01 §2, 03, 05, 06 §1/§7 |
| Не делалось | правки, коммиты, полный `make check`, E2E, live-модель, сеть, стенд |
| Метки | **[F]** — факт: проверен чтением кода/отчёта или запуском; **[I]** — вывод/оценка, не проверен прогоном; **[P]** — подтверждён моей read-only пробой |

## 0. Что проверено запуском

Из `backend/` worktree, `PYTHONPATH=.`, `app.__file__` = `<worktree>/backend/app/__init__.py`, общий venv
(симлинк `skh-m14/.venv`). Все — EXIT 0, `git status` после прогонов пуст.

| Прогон | Файлы | Итог |
|---|---|---|
| 1 | `test_m131_r6_typed_relations.py`, `test_m131_r2_hidden_source.py`, `test_m13_research.py` | 40 passed (4,9 с) |
| 2 | `test_assistant_tools.py`, `test_entity_graph.py`, `test_entity_graph_api.py`, `test_entity_graph_audit_fixes.py`, `test_m131_r4_evidence_focus.py`, `test_m131_aud02_relation_roles.py`, `test_m13_unapproved_quotes.py`, `test_m13_orchestration.py`, `test_sync_and_graph.py` | 266 passed (27,5 с) |
| 3 | `test_m131_aud01_attribution_linear.py`, `test_m131_r6_worker_concurrency.py`, `test_conversation_history.py`, `test_m131_kq_prov_07_oracle.py`, `test_e2e_stack_isolation.py`, `test_m131_r2_deadline.py`, `test_m131_r1_idempotency.py` | 160 passed (100,7 с) |
| 4 | `test_pre01_yaml_isolation.py`, `test_m12_def001_mr_attribution.py`, `test_m12_def001_legacy_rows.py`, `test_m12_def002_table_echo.py`, `test_m12_def003_004_quality_sentences.py`, `test_m131_r6_frequency_attribution.py`, `test_m131_claim_attribution.py`, `test_document_actuality.py` | 226 passed (25,2 с) |
| Проба | `scratchpad/m14/probes/draft_edges.py ../fixtures/knowledge` (вне репозитория, только чтение) | 20 рёбер графа документов объявлены неутверждёнными документами и имеют `verified=True` (§1, C3) |

Итого 26 файлов, 692 теста — **PASS**. Это подтверждение существования и зелёности, а не полный регресс.

## 1. Повторяющиеся классы дефектов (задача 1)

Статус «в `main`» = на `5e96f7e`/`eb04832`. «Закрыт» — только если есть тест-страж в `backend/tests` и вердикт
аудитора/владельца.

### C1. Сверхлинейная работа / блокировка event loop (CPU, GIL)

| Экземпляры | Статус в `main` | Доказательство |
|---|---|---|
| DEF-M12-005 (G2: скан цитат + двойной разбор WikiLink) | **закрыт** [F] | `test_m12_def005_impact_bounds.py` (8, вкл. `test_def005_the_quote_scan_of_large_linking_documents_never_blocks_the_event_loop`); `M12_FINAL_HANDOFF.md` §3 «PASS (порог 10 с — решение владельца)» |
| PRE-02 / RA3-01/02 / RA4-01/02/03 / R5-01..03 (regex-семейство, импорт, грамматика M10, секреты) | **закрыт самопроверкой**; независимо проверен лишь до №4 [F] | `test_pre02_heading_backtracking.py`, `test_pre02_regex_family.py`, `test_pre02_import_superlinear.py`, `test_pre02_round5_grammar_secrets.py`; `M12_FINAL_HANDOFF.md` §3, §8 («Нет независимого вердикта по пятому кругу») |
| DEF-M12-018 (попарное сравнение утверждений G3) | закрыт [F] | `test_m12_def018_frequency_bound.py` |
| **AUD-01** (P1, M13.1: `attribution.py` — откат regex, O(R·D), O(n²) дедупликация) | **закрыт** [F] | `test_m131_aud01_attribution_linear.py` (5, вкл. `test_aud01_a_bulk_import_of_the_worst_document_does_not_stop_the_app`) — прогон 3 PASS; `M13_1_TARGETED_RECHECK.md` §2: 78/78 серий линейны, сосед ≤ 0,79 с; `RELEASE_READINESS.md` §4 — 78/78 на интеграции. Развёртки аудитора лежат в дереве: `reports/m13.1/audit/recheck_evidence/probes/sweep.py`, `shapes.py` |
| **PRE-03** c=1 (разбор на маршрутах автора) | **закрыт для c=1** [F] | `test_m131_r5_pre03_off_loop.py` (`test_r5_no_route_parses_markdown_on_the_event_loop`, `test_r5_a_large_body_never_blocks_the_event_loop`); аудит §3: 0,82–1,18 с |
| **PRE-03 c=4 / AUD-05** (GIL convoy, неограниченная очередь) | **открыт, принят** [F] | `app/services/offload.py:27-28` — `ThreadPoolExecutor(max_workers=2)` без admission/лимита очереди; `M13_1_STABILIZATION.md:110-113`; аудит: до 12,4 с у соседа |
| **AUD-09** (CPU в event loop на путях записи) | **открыт, принят** [F] | `app/services/proposals.py:1626` — `validate_proposal` в `submit` на цикле; `M13_1_STABILIZATION.md:114` |
| Новое наблюдение: построение графа документов на event loop | **не зарегистрировано** [F]/[I] | `app/services/graph.py:445` — `build_canonical_graph(...)` синхронно внутри `async def graph`; кэш на один ключ (`graph.py:440-446`): чередование читателей с разной видимостью — пересборка каждый раз [I]. Граф сущностей строится вне цикла (`entity_graph.py:844`, `asyncio.to_thread`) |
| AUD-14 / PRE-06 (хрупкие временные тесты) | **закрыты** [F] | `test_pre02_round5_grammar_secrets.py:56` `R5_01_LIMIT = 1.0`; `test_m12_def005_impact_bounds.py:33,226-237` `UNCLOSED_LIMIT = 3.0` в дочернем интерпретаторе (`tests/timing.py` `growth_ratio_in_child`); `RELEASE_READINESS.md` §5.2–5.3 |

**Урок для M14:** каждый закрытый экземпляр закрыт тестом *роста* + сквозной пробой соседа; новые функции M14
(обход графа, разрешение алиасов, отображение claim→evidence, `focus.py`, который уже читает «каждое имя в каждом
документе на event loop», `focus.py:52-55`) таких стражей пока не имеют.

### C2. Потеря субъекта / рамки при атрибуции и разборе предложения

| Экземпляры | Статус | Доказательство |
|---|---|---|
| DEF-M12-003 / -004 (отрицание/условие на предыдущей строке; сокращение режет предложение) | **закрыт** (остаток NEW-3 — P3) [F] | `test_m12_def003_004_quality_sentences.py` (26) — прогон 4 PASS; `M12_FINAL_HANDOFF.md` §3, §5 («Остаток NEW-3 — сокращения вне списка режут предложение») |
| R2-02 («два ID, одна частота» в закрытой скобке) | **открыт P3** [F] | `M12_FINAL_HANDOFF.md` §5 |
| CLAIM-ATTRIBUTION / R6.1 (частота каждому ID) | **закрыт** [F] | `test_m131_claim_attribution.py` (22), `test_m131_r6_frequency_attribution.py` (17) — прогон 4 PASS |
| **AUD-02** (слишком широкие слова связи) | **закрыт в заявленных формах** [F] | `test_m131_aud02_relation_roles.py` (15) — прогон 2 PASS; recheck §3.1: 28/30 = `1db00b6`, 12/12 контрольных случаев исходного дефекта не вернулись |
| **TD-AUD-02R** (15 форм теряют субъект) | **открыт, принят P2** [F] | `M13_1_STABILIZATION.md:126-142`; `M13_1_RECHECK_OWNER_DECISIONS.md` §2; эталон только в JSONL (`recheck_evidence/aud02x_*.jsonl`, `release/evidence/aud02x_integrated.jsonl`). **В `backend/tests` формы не заморожены** — grep «Вместо этого / Без противоречий / Unlike others / См.:» по `tests/*.py` пуст [F] |
| Неоднозначный субъект → утверждения нет (M12/M13) | принят [F] | `M13_1_STABILIZATION.md:117-118`; `test_m131_aud02_relation_roles.py::test_two_free_names_that_are_not_coordinated_are_an_ambiguous_subject_not_a_guess` |
| M10 `uncertain` на всё предложение | принят (решение владельца) [F] | `test_m131_r6_m10_uncertain.py` (3) |
| M8–M10 DEF-27 / O-12 (цитата модели через границу предложения) | **PARTIAL P3 демо** [F] | `reports/m8-m10-remediation/01_DEFECT_REGISTRY.csv` DEF-27 «остались ложный конец после сокращения или двоеточия, сокращение внутри отрицания»; стражи `test_entity_graph_audit_fixes.py::test_o12_*` |

**Урок:** M10, M12 и M13 делят `app/domain/attribution.py` (`M13_1_STABILIZATION.md:69`); любое расширение правила
— одновременно три потребителя. Инструмент эквивалентности есть: `app/evaluation/attribution_equivalence.py`.

### C3. Выдуманная / неверно приписанная provenance (MR, статус, «verified»)

| Экземпляры | Статус | Доказательство |
|---|---|---|
| **DEF-M12-001** (P1: «Слита через MR X» по совпадению текста) + NEW-1 (legacy-строки) | **закрыт на GitLab-дублёре; LIVE_NOT_VERIFIED** [F] | `test_m12_def001_mr_attribution.py` (15), `test_m12_def001_legacy_rows.py` (6) — прогон 4 PASS; `M12_FINAL_HANDOFF.md` §4 «настоящий GitLab — LIVE_NOT_VERIFIED», §8 |
| M8–M10 DEF-19 (остаток P3: атрибуция по тексту при открытом MR) | открыт P3 [F] | registry DEF-19 final_verification |
| **DEF-M13-001** (цитата черновика как `verified_fact`) | **закрыт** [F] | `test_m13_unapproved_quotes.py` (9) — прогон 2 PASS; `reports/m13/M13_FINAL_REMEDIATION.md` §2–3 (`unapproved_quote`) |
| DEF-M13-004 (неверная производная метрика в отчёте A6) | документ, не код [F] | `M13_INTEGRATION_AUDIT.md` §3 |
| **Новое: рёбра графа документов от неутверждённых документов помечены `verified`** | **не зарегистрировано** [P] | `graph.py:173-217`: `build_canonical_graph` берёт рёбра всех документов снимка, `verified=True` безусловно (`graph.py:211`); `assistant_tools.py:752` отдаёт `"confirmed": edge.verified`. Проба: 20 рёбер, напр. `DEMO-INT-017` (draft) `depends_on DEMO-INT-013`, `DEMO-GOV-012` (in_review) `depends_on DEMO-GOV-001`. `LinkInfo.status` — статус *другого* конца (`domain/workflow.py:217`), у шага пути статуса нет. Для сравнения G5 уже делает правильно: `test_decision_history.py:338-339` (`supersedes_confirmed False` у неутверждённого объявления) |

### C4. Утечка скрытого источника / действие отзыва доступа

| Экземпляры | Статус | Доказательство |
|---|---|---|
| DEF-M13-005 (409 Accept называет ID) | **закрыт** [F] | `test_m131_r2_hidden_source.py` (5) — прогон 1 PASS; `ai_workflows.py:1157-1159` (`SOURCE_CHANGED` без ID) |
| **PRE-05 / AUD-04** (GET/list/reuse предложений после отзыва) | **открыт** [F] | `ai_workflows.py:1120-1133` (`get`, `find_open`, `list_proposals` — без снимка читателя); `api/ai.py:33-49`; повторное использование по ключу `orchestration/specialists/coauthor.py:77,94`. Теста-стража «после отзыва GET/list не отдают ID/цитату» нет (есть только Accept) |
| История диалогов (образец правильного поведения) | работает [F] | `conversations.py:957-962` `_withhold(turn, "sources_unavailable")`; `test_conversation_history.py::test_hidden_documents_named_by_facts_or_chosen_as_context_withhold_too` — прогон 3 PASS |
| **Новое: счётчик `last_sources` в списке диалогов не перепроверяется** | не зарегистрировано, P3-класс [F]/[I] | `conversations.py:834-855`: `document` и `context` сверяются со снимком (`836-843`), `last_sources=row.last_sources` (`854`) — нет; тест только на прямое значение (`test_conversation_history.py:99`). В однопользовательском демо — лишь число [I] |
| DEF-48 (M10, существование скрытой сущности) | PARTIAL P3 [F] | registry DEF-48 «остались два канала существования … P3, только многопользовательский режим» |
| IDF общего FTS-индекса | наблюдение, не дефект M13 [F] | `M13_INTEGRATION_AUDIT.md` §3 «теоретический побочный канал через IDF … существовал и до M13» |
| Нет персональных ACL вообще | блокер промышленного режима [F] | `docs/PRODUCTION_BLOCKERS.md:22` PB-03; скрытие в тестах — двойник `RestrictedTagRepository` |

### C5. Смешение снимков / пробелы повторной проверки

| Экземпляры | Статус | Доказательство |
|---|---|---|
| DEF-M12-007, DEF-M12-014 (несколько снимков в одном ответе) | закрыты [F] | `test_m12_def007_one_snapshot.py`, `test_m12_def014_one_snapshot.py` |
| DEF-M13-006 (снимок и SQLite вне дедлайна 45 с) | **закрыт** [F] | `test_m131_r2_deadline.py` (8) — прогон 3 PASS |
| Повторная проверка цитат по текущему снимку | работает [F] | `orchestration/validator.py:1-9`; `test_m13_orchestration.py::test_m13_document_changed_during_workflow_is_stale` |
| Связи и system facts после отзыва в середине workflow | **не проверено** [I] | валидатор перепроверяет цитаты; отдельного теста на `LinkInfo` / `system_facts` после отзыва не найдено |
| PRE-05 | см. C4 | — |
| O-01 (общая проекция при разной видимости) | закрыт [F] | `graph.py:441-446` (ключ = поколение + версия + `reader_scope`); `test_entity_graph_audit_fixes.py::test_o01_*` (3) |
| `LinkService._reverse` кэшируется по `snapshot.version` без `reader_scope` | наблюдение [F]/[I] | `links.py:140`; утечки нет — обратные ссылки фильтруются снимком читателя (`links.py:196-198`); возможна неполнота при общей версии и разной видимости [I] |

### C6. Методология измерений

| Экземпляры | Статус | Доказательство |
|---|---|---|
| **AUD-03** (`answer()` → `stream_answer()` считается дважды) | **открыт** [F] | `evaluation/assistant_eval.py:438-465` оборачивает все публичные async-методы; `adapters/ai/claude_cli.py:328-332` `answer` вызывает `self.stream_answer`. 123 по счётчику против 82 запусков worker (`M13_1_STABILIZATION.md:166-167`). Теста нет |
| DEF-M13-004 (числитель по 21 кейсу, знаменатель по 55) | отчёт исправлен в M13.1 [F] | `M13_INTEGRATION_AUDIT.md` §3 |
| AUD-12 (`PERFORMANCE.md` называет не тот документ) | **открыт** [F] | `reports/m13.1/PERFORMANCE.md:26` `DEMO-ADR-002` против `evaluation/loop_bench.py:42` `NEIGHBOUR_DOC = "DEMO-PROC-009"` |
| AUD-13 (бенч копирует весь env) | **открыт** [F] | `loop_bench.py:130` `env = dict(os.environ)`; правильный образец — `attribution_bench.py:247-248` (allowlist PATH/HOME) |
| R4 / неполный gold (BL-Q1) | **PARTIAL ACCEPTED** [F] | `M13_1_INDEPENDENT_AUDIT.md` §2.1: 12 нужны / 9 допустимы / 12 не нужны; gold 002, 006, 011, 015 неполон |
| KQ-PROV-07 (смена оракула) | закрыт решением владельца [F] | `test_m131_kq_prov_07_oracle.py` (5) — прогон 3 PASS; recheck §4 (`cases_hash 395a…` → `ba95…`) |
| AUD-10 (`_assert_nothing_unverified` почти пуст) | **открыт** [F] | `tests/test_m131_r2_deadline.py:89-93` проверяет только «у `verified_fact` есть revision» при `budget_exhausted` |

### C7. Кодировка / вход → 500; SQLite

| Экземпляры | Статус | Доказательство |
|---|---|---|
| **DEF-M12-002** (одиночный суррогат → 500, потеря партии M8) | **закрыт** [F] | `test_m12_def002_table_echo.py` (9) — прогон 4 PASS |
| **PRE-01** + NEW-2 (невозможная дата / глубокий YAML роняют каталог и старт) | **закрыт** [F] | `test_pre01_yaml_isolation.py` (18) — прогон 4 PASS |
| DEF-M12-015 (глубокий YAML → 500 в превью), DEF-M12-021 (эхо ключа 60 КБ) | закрыты [F] | `test_m12_def015_impact_details.py`, `test_m12_def002_table_echo.py::test_every_echo_is_bounded` |
| **AUD-06** (SQLite lock в ключе соавтора → 500) | **открыт P3** [F]/[I] | воспроизведён ревьюером аудита; глобальный обработчик `errors.py:128-146` превращает HTTP-уровневый `database is locked` в 503, но покрывает ли он путь шага workflow/потока NDJSON — **не проверено** [I]; `test_storage_busy.py` (5) — только `work.sqlite3` |

### C8. Перецитирование / релевантность доказательств

| Экземпляры | Статус | Доказательство |
|---|---|---|
| Перецитирование M13 (0,377) → R4 0,492 | PARTIAL ACCEPTED [F] | `QUALITY_EVALUATION.md` §4; `test_m131_r4_evidence_focus.py` (30) — прогон 2 PASS |
| **BL-Q1** (12 ненужных цитат: условие вне вопроса об условиях, «не правило», исходящие ссылки на входящий вопрос, вне явной рамки) | **открыт** [F] | `AUD01_AUD02_REMEDIATION.md` §5; `focus.py` не менялся |
| Связь подкрепляется любой фразой с упоминанием ID | дизайн M13 [F] | `orchestration/specialists/graph.py:31-38` `_mentioning`, `127-140`: цитата связи = первое предложение источника/цели с ID другого конца — не подтверждение типизированного ребра |
| Выбор «вопрос о связях» — по списку основ слов | дизайн M13.1 [F] | `focus.py:60-72` `_LINK_CUE_PREFIXES`; единственный типизированный предикат — `frequency` (`focus.py:58`) |

### C9. Конкурентность / идемпотентность / ленивое состояние

| Экземпляры | Статус | Доказательство |
|---|---|---|
| DEF-M13-002 (окна отмены вокруг ключа) | **закрыт** [F] | `test_m131_r1_idempotency.py` (14) — прогон 3 PASS |
| DEF-M12-011 (двойное подтверждение) | закрыт [F] | `test_m12_def011_double_confirm.py` |
| AUD-07 (`partially_applied` держит ключ) | **открыт P3** [F] | аудит §7.3; индекс `ai_proposals_open_request_key` |
| AUD-08 (гонка ленивого кэша markdown-it) | **открыт P3** [F] | аудит §7.3; теста нет |
| Повторная сборка проекции без single-flight | наблюдение [I] | `entity_graph.py:834-845`: проверка-затем-сборка без блокировки → два холодных запроса строят дважды (результат детерминирован: `test_entity_graph.py::test_eg02_two_builds_of_one_snapshot_are_identical`) |

### C10. Сырые статусы в UI

| Экземпляры | Статус | Доказательство |
|---|---|---|
| DEF-M13-007 | **закрыт** [F] | `test_m131_r3_status_labels.py` (15) + vitest |
| **AUD-11** (остатки) | **открыт P3** [F] | `frontend/src/components/work/TaskDocuments.tsx:170` «Документ устарел (deprecated)»; «на ревью» — `AnswerParts.tsx:409`, `Composer.tsx:1035` |

### C11. E2E: изоляция, следы падений

| Экземпляры | Статус | Доказательство |
|---|---|---|
| **H-06** (`chatHistory.spec.ts:180`) | **неподтверждённая нестабильность** [F] | аудит §5.1 (81/6/0, H-06 прошёл); trace у разработчика не сохранён. `playwright.config.ts:56` `trace: "retain-on-failure"`, `retries` не задан, `outputDir` не задан → общий `test-results/` [F], который Playwright по умолчанию очищает в начале каждого запуска [I] |
| Конфликт портов PR #41 / M13.1 | **закрыт** [F] | `test_e2e_stack_isolation.py::test_every_e2e_stack_has_its_own_ports_and_never_reuses_a_running_server` — прогон 3 PASS; реестр: 8011/5175 GitLab, 8013/5177 tracker, 8014/5178 M13, 8015/5179 диктовка, 8016/5181 офлайн, 8929–8931 двойники; запрещены 8000/5173/5174/5180 (`RELEASE_READINESS.md` §2) |
| Двойник диктовки, таймаут доски | закрыты (только тесты) [F] | `RELEASE_READINESS.md` §2 (`1414cc1`, `032f75b`) |
| `scripted` / `scripted-mobile` | NOT_RUN всеми [F] | аудит §5.1, исключение 4 |

### C12. Отрицание и условие в семантике конфликтов

| Экземпляры | Статус | Доказательство |
|---|---|---|
| Отрицание никогда не сторона конфликта (M13) | **дизайн** [F] | `orchestration/claims.py:25` «A negated sentence is never a side»; тест закрепляет: `test_m13_research.py::test_compare_classifies_real_possible_and_ignores_negations` |
| Условная цитата — сторона «возможного» противоречия | дизайн, источник 7 из 12 ненужных цитат [F] | `claims.py:180-190`; аудит §2.1 «наблюдение P3» |
| Граф сущностей: отрицающее утверждённое — предупреждение | закрыт [F] | `test_entity_graph_contradiction.py::test_def16_*` (6) |

## 2. Матрица пакета 03 §2 (задача 2)

Колонки: старый долг (фактический статус в `main`) → новый риск M14 → существующие тесты → тесты из 05 → заметки.

| ID | Старый долг в `main` | Новый риск M14 | Существующие тесты | Предлагаемые (05) | Заметки |
|---|---|---|---|---|---|
| AUD-01 | Закрыт [F] (C1) | обход графа, разрешение алиасов, claim→evidence, `focus.py` — новый CPU на event loop; граф документов строится на цикле (`graph.py:445`) | `test_m131_aud01_attribution_linear.py` (5); `test_pre02_*`; `test_m12_def005_impact_bounds.py`; `test_m13_orchestration.py::test_m13_adversarial_input_does_not_block_the_event_loop`; пробы `recheck_evidence/probes/sweep.py` | T43, T44, T45, T46; мутант «без visited» | 78 серий аудитора переиспользуемы; новые функции добавить в те же развёртки, не писать новый бенч |
| AUD-02 / TD-AUD-02R | Частично; 15 форм не заморожены в тестах [F] | claim-mapping M14 соблазнит «дописать правило» в `attribution.py` → сдвиг M10/M12/M13 | `test_m131_aud02_relation_roles.py` (15); `test_m131_claim_attribution.py` (22); `test_m131_r6_frequency_attribution.py` (17); `attribution_equivalence.py` | T23, T24; **новый** тест 15 форм как «принятое состояние» + эквивалентность против `eb04832`; `make discovery-eval` | В 03 «восстановленные 12 форм» расходится с recheck §3.1: восстановлено 15 (M13/M12) + 8 (M10); 12 — контрольные *управляемые* случаи исходного дефекта |
| AUD-03 | Открыт [F] | M14 добавит вызовы (планирование графа, маппинг утверждений) — «стоимость» будет завышена; 01 §4 G5 требует исправить до использования | нет | T42, E21 | Чинить на границе провайдера (флаг повторного входа или счёт в worker); отдельно logical / attempt / physical; пересчёт A6/M13.1 или пометка «одинаково завышено» |
| AUD-04 / PRE-05 | Открыт [F] | сохранённые графовые ответы/пути/предложения унаследуют обход отзыва | только Accept: `test_m131_r2_hidden_source.py` (5); образец: `test_conversation_history.py::test_hidden_documents_named_by_facts_or_chosen_as_context_withhold_too` | T33, T34, T35, T36; E09, E12 | Образец исправления — `conversations.py:957-962`; если M14 не трогает предложения, не подключать к `ai_workflows.get/list/find_open` до исправления |
| AUD-05 / PRE-03 c=4 | Принят [F]; очередь не ограничена (`offload.py:28`) | тяжёлые графовые/текстовые операции в той же модели потоков | `test_m131_r5_pre03_off_loop.py` (вкл. `test_r5_heavy_parses_are_bounded_by_the_authoring_workers`); `loop_bench` (настоящий uvicorn) | T46, E20 | c=1 ≤ 2 с — гейт; c=4 сравнить с базой аудитора (6,6–12,4 с), не объявлять закрытым |
| AUD-06 | Открыт P3 [F]; HTTP-обработчик 503 есть (`errors.py:128-146`) [F] | новые чтения `app_state` в потоке | `test_storage_busy.py` (5, только `work.sqlite3`) | T48 | Проверить именно путь шага/NDJSON |
| AUD-07 | Открыт P3 [F] | только если M14 использует coauthor | `test_m131_r1_idempotency.py` (14) | T48, E13 | Не менять lifecycle без нужды |
| AUD-08 | Открыт P3 [F] | общие ленивые кэши графа (одно-слотовый кэш `graph.py:440`) | нет | T47 | Холодный параллельный старт ×N, сравнение ответов |
| AUD-09 | Принят [F] + новое: граф документов на цикле [F] | `graph_inspect` под нагрузкой блокирует health | `test_m131_r6_worker_concurrency.py::test_health_and_an_ordinary_document_stay_available_while_the_worker_runs` | T46 (сосед `/api/health` во время проекции графа) | Карта CPU-функций M14 и всех callers до PR |
| AUD-10 | Открыт [F] | проверки M14 «существует профиль/путь» вместо «нет непроверенного» | `test_m131_r2_deadline.py` (8; хелпер `:89-93` слабый) | T39 (мутант с одной вставленной цитатой → RED), E07 | Утверждать отсутствие всех видов цитат при `budget_exhausted` |
| AUD-11 | Частично открыт [F] | новые подписи пути/ребра/статуса | `test_m131_r3_status_labels.py` (15) | T51 | Один источник подписей: `frontend/src/lib/labels.ts`, `backend/app/domain/status_labels.py` |
| AUD-12 | Открыт [F] | отчёт M14 о замерах | — | T56 | Харнесс пишет target/вход/команду/SHA сам |
| AUD-13 | Открыт [F] | бенч графа унаследует `dict(os.environ)` | allowlist-образец `attribution_bench.py:247-248` | T55 | Canary-секрет в env |
| AUD-14 | Закрыт [F] | новые временные тесты M14 с жёсткими порогами | `test_pre02_round5_grammar_secrets.py::test_r5_01_relation_grammar_is_linear_at_the_limit` (`R5_01_LIMIT = 1.0`) | T49 | Методика `tests/timing.py`; не поднимать пороги |
| PRE-06 / def005 | Закрыт [F] | глубина стека в новых тестах | `test_m12_def005_impact_bounds.py::test_def005_unclosed_wikilink_brackets_are_parsed_in_linear_time` | T43, T49 | `growth_ratio_in_child` |
| H-06 | Нестабильность не подтверждена [F] | одновременный E2E M14/M13/STT | `chatHistory.spec.ts:180` | T54 | Уникальный `outputDir` на прогон, копировать `test-results/` до retry |
| R4 / BL-Q1 | PARTIAL ACCEPTED / открыт [F] | граф добавит «лишних» связей/цитат; соблазн top-N | `test_m131_r4_evidence_focus.py` (30); `reports/m13.1/r4/*` | T18, T19, T21, T22, T25, T26, T56, E24 | 01 §5 прямо запрещает искусственный top-N |
| KQ-PROV-07 | Закрыт сменой оракула [F] | — | `test_m131_kq_prov_07_oracle.py` (5) | T56 | В отчётах M14 держать «смена оракула» ≠ «смена системы» |
| PR #41 E2E / порты | Закрыт [F] | новый стек M14 | `test_e2e_stack_isolation.py` (2) | T54 | Взять порт вне реестра (§1 C11) и добавить стек в этот тест |

**Дополнительно (в 03 §2 нет, но класс повторялся):**

| ID | Статус | Риск M14 | Тесты | 05 |
|---|---|---|---|---|
| DEF-M12-001 / NEW-1 (MR-атрибуция) | закрыт на дублёре, LIVE_NOT_VERIFIED [F] | путь/ответ ссылается на MR/ревизию | `test_m12_def001_*` (21) | T38 |
| DEF-M12-002, PRE-01 | закрыты [F] | новые поля (алиас, имя ребра) в JSON/YAML | `test_m12_def002_table_echo.py`, `test_pre01_yaml_isolation.py` | T37, T43 |
| DEF-M12-003/004, NEW-3 | закрыт / P3 [F] | отрицание через строку в claim-mapping | `test_m12_def003_004_quality_sentences.py` | T24 |
| DEF-M13-001 | закрыт [F] | рёбра от неутверждённых документов как «confirmed» (§1 C3) | `test_m13_unapproved_quotes.py` | T11 |

## 3. Риски, специфичные для графа (03 §3)

| Риск 03 §3 | Что в коде сейчас | Существующие тесты | Пробел | 05 / стадия |
|---|---|---|---|---|
| Fan-out / циклы | Граф документов: BFS с `seen` (`graph.py:331-345`), глубина ≤ 2, вывод ≤ 200; путь — BFS с `previous`, глубина ≤ 6 (инструмент — 4, `assistant_tools.py:785-787`) [F]. **Нет лимита на посещённые вершины/рёбра до пагинации**: `order` собирает всю окрестность, затем полный скан `graph.edges` (`graph.py:348`) [F]. Граф сущностей — то же (`api/entity_graph.py:613-624`) [F] | `test_sync_and_graph.py::test_overview_is_capped_and_typed`; `test_entity_graph_api.py::test_eg07_more_than_250_documents_page_with_a_stable_cursor`; `test_entity_graph_audit_fixes.py::test_def17_paged_neighbours_deliver_every_edge_of_the_full_neighbourhood_once` | нет плотных/циклических графов V=10³–10⁴, нет замера памяти и причины остановки | T44, T45, T46 / M14.1, M14.4 |
| Семантика: направление, storage vs data-flow, WikiLink ≠ dependency, path ≠ транзитивность | `graph_inspect path` — **ненаправленный** (`graph.py:363-372` `directed=False` по умолчанию, вызов без `directed`) [F]; рёбра сохраняют `from/to` (`assistant_tools.py:745-754`). `reads_from`/`writes_to` есть **только** в графе сущностей (`domain/entities.py:37-50`); граф документов — `consumes/produces/depends_on/…` (`domain/models.py:34-50`) [F]. У ассистента инструмента графа сущностей нет (`orchestration/skills.py:16`) [F] | `test_m131_r6_typed_relations.py` (16, вкл. `test_a_wikilink_is_a_reference_never_a_typed_dependency`, `test_relations_across_several_documents_form_a_typed_path`); `test_m13_research.py::test_m13_wikilink_is_not_a_typed_dependency` | путь из рёбер разных направлений не помечается; нет «логический вывод» для A→B→C; нет T06 на уровне ассистента | T06, T07, T08, T09, T10 / M14.1 |
| Provenance drift | Цитаты перепроверяются по текущему снимку (`validator.py:1-9`); граф пересобирается на каждый новый снимок (`graph.py:441-446`) [F]; цитата связи = любое предложение с упоминанием ID (`specialists/graph.py:31-38`) [F] | `test_m13_orchestration.py::test_m13_document_changed_during_workflow_is_stale`; `test_m131_r2_deadline.py::test_r2_a_slow_recheck_snapshot_never_presents_unchecked_quotes`; `test_entity_graph.py::test_eg03_*` | ребро без цитаты показывается с «цитатой-упоминанием», а не как структурированное объявление; рёбра неутверждённых документов `confirmed=True` [P] | T11, T12, T13, T14 / M14.1–M14.2 |
| Prompt injection в графе | Заголовки в промпт плана чистятся (`workflow_protocol._clean`, аудит M13 §4 п.7); комментарий аналитика маскируется (`test_document_actuality.py::test_the_model_gets_the_assessment_as_redacted_passage_metadata`) [F] | `test_m13_skills.py::test_m13_document_injection_cannot_alter_skill_permissions`; `test_assistant_tools.py::test_read_respects_eligibility_and_redacts_injection`; `test_prompt_input_safety.py::test_def42_*` | алиасы, теги, имена рёбер, `labels` WikiLink (`links.py:189-193`) в выводе инструмента — не проверены на injection | T17, T37 / M14.2 |
| Неявное расширение scope | Граф и ссылки строятся из снимка читателя (`graph.py:436-446`, `links.py:162-164`) [F]; рамка вопроса («из X», «в двух документах») в `focus.py` не реализована — BL-Q1 [F] | `test_assistant_tools.py::test_graph_neighbourhood_never_contains_hidden_nodes_even_from_the_cache`; `test_m13_research.py::test_m13_graph_never_shows_a_hidden_backlink` | рамка вопроса и «внешняя оговорка» | T18, T19, T36 / M14.2 |
| Доказательная петля | Источник цитат — только снимок документов (`validator.py`), ответы модели не индексируются [I]; история диалогов хранит ответы, но перепроверяет источники (`conversations.py:957-962`) [F] | — | нет теста, что сохранённый ответ/предложение не становится кандидатом доказательства | T27, E18 / M14.2, E1 |

## 4. Риски M14.E (03 §5)

| Риск | Исторический аналог — статус | Существующее, что можно переиспользовать | Тесты 05 | Заметки |
|---|---|---|---|---|
| E-AUD-01 / AUD-01, AUD-05, AUD-09 | AUD-01 закрыт; AUD-05, AUD-09 приняты [F] | развёртки `recheck_evidence/probes/sweep.py`, `loop_bench`, `tests/timing.py` | E20 | генерация паспорта не должна идти на event loop (образец `entity_graph.py:844`) |
| E-AUD-02 / AUD-02, R4 | TD-AUD-02R, BL-Q1 открыты [F] | `attribution_equivalence.py`; контрастные пары `test_m131_aud02_relation_roles.py` | E03–E08 | паспорт не должен «резюмировать» условие/отрицание (C12) |
| E-AUD-03 / AUD-03 | открыт [F] | — | E21 | без исправления счётчика E-эксперимент не может заявлять стоимость |
| E-AUD-04 / PRE-05 | открыт [F] | `conversations.py:957-962` (withhold), `reader_scope` (`graph.py:401-410`) | E09–E12 | паспорт = агрегат многих источников: видимость **всех** зависимостей; иначе — повтор PRE-05 |
| E-AUD-05 / AUD-06–08 | открыты P3 [F] | R1: вставка с ключом + частичный уникальный индекс (`REMEDIATION.md` R1) | E13–E15 | — |
| E-AUD-06 / AUD-10, R4 | AUD-10 открыт [F] | holdout-поле в `fixtures/eval` (`knowledge_eval`), хэши корпусов (`assistant_eval.py:468-478`) | E07, E16–E19, E24 | E16: образец — G5 `supersedes_confirmed` / `evidence_eligible` (`test_decision_history.py:338-339`) |
| E-AUD-07 / AUD-11–14, H-06 | AUD-11/12/13 открыты, AUD-14 закрыт, H-06 не подтверждён [F] | `labels.ts`, `status_labels.py`, `test_e2e_stack_isolation.py` | E21–E23 | — |

## 5. Покрытие 05 T01–T56 и E01–E24 / E-AUD (задача 3)

Легенда: **ЕСТЬ** — существующие тесты стерегут текущее поведение (для M14 — регресс, новый путь всё равно
нужно покрыть); **ЧАСТИЧНО** — есть аналог на другом уровне (M9 API вместо ассистента, mock вместо live, одна ветвь);
**НОВЫЙ** — тестов нет; **КОНФЛИКТ** — 05 требует обратного тому, что код и тест закрепляют сейчас.

### M14.1 — Graph tools & snapshot

| ID | Статус | Существующие тесты / факт |
|---|---|---|
| T02 | ЧАСТИЧНО | M9: `test_entity_graph_audit_fixes.py::test_def43_yo_and_spacing_do_not_hide_a_mention_and_no_word_means_no_span`, `test_entity_graph.py::test_eg10_alternate_aliases_resolve_to_one_stable_id`; документы: `test_m13_research.py::test_m13_moved_document_keeps_its_stable_id`. У ассистента разрешения сущностей нет — путь НОВЫЙ |
| T03 | ЧАСТИЧНО | `test_entity_graph.py::test_eg04_same_name_in_two_systems_never_merges_and_an_alias_is_ambiguous`; `EntityGraph.resolve` → `ambiguous` (`entity_graph.py:202-217`). Ассистент/UI — НОВЫЙ |
| T04 | ЧАСТИЧНО | `test_entity_graph_api.py::test_eg06_a_hidden_document_leaks_nothing`; `test_post_audit_m10_submit.py::test_def48_*`; `test_assistant_tools.py::test_hidden_and_unknown_ids_are_indistinguishable`. Остаток DEF-48 и IDF-канал — дифференциальный тест НОВЫЙ |
| T05 | ЧАСТИЧНО | `resolve` → `unknown`; `test_m13_research.py::test_m13_named_term_without_a_positive_statement_is_reported_unknown`; `specialists/graph.py:47-48` (неизвестный ID → unknowns) |
| T06 | НОВЫЙ | предикаты только в графе сущностей (`entities.py:39-40`); аналог графа документов: `test_m131_r6_typed_relations.py::test_a_typed_relation_goes_from_the_declaring_document_with_its_provenance`, `::test_relations_across_several_documents_form_a_typed_path`; M10: `::test_m10_direction_negation_and_ambiguity` |
| T07 | ЧАСТИЧНО | `test_m13_research.py::test_m13_backlinks_of_a_document_are_explained`; `test_assistant_tools.py::test_graph_backlinks_types_and_hidden_sources`. Live R4 кейсы 011/012 — исходящие цитаты на входящий вопрос (аудит §2.1) |
| T08 | ЕСТЬ | `test_m131_r6_typed_relations.py::test_a_wikilink_is_a_reference_never_a_typed_dependency`; `test_m13_research.py::test_m13_wikilink_is_not_a_typed_dependency`; `test_m131_r4_evidence_focus.py::test_r4_wikilinks_stay_references`; live R6.3 REL-002 |
| T09 | ЧАСТИЧНО | `test_sync_and_graph.py::test_required_chain_is_a_path`; `test_m131_r6_typed_relations.py::test_relations_across_several_documents_form_a_typed_path`. Метка «логический вывод» и запрет прямого A–C в ответе — НОВЫЙ; путь ненаправленный (§3) |
| T10 | НОВЫЙ | — |
| T11 | ЧАСТИЧНО | граф сущностей: `test_entity_graph.py::test_a_draft_source_is_declared_not_verified`, `test_entity_graph_api.py::test_gate_a_a_declaration_becomes_verified_only_after_review_merge_and_sync`, `test_m131_r6_m10_uncertain.py::test_no_candidate_is_a_relation_of_the_entity_graph_by_itself`; цитаты: `test_m13_unapproved_quotes.py`. **Граф документов: рёбра неутверждённых документов `confirmed=True` [P]** |
| T12 | НОВЫЙ | `specialists/graph.py:127-140` подставляет предложение-упоминание как цитату связи |
| T13 | ЧАСТИЧНО | `test_entity_graph.py::test_eg03_an_edge_with_two_sources_survives_losing_one`, `::test_eg03_modify_deprecate_and_delete_retire_evidence_and_edges`; граф документов: `test_sync_and_graph.py::test_graph_follows_sync_and_reports_dangling_links` |
| T31 | ЧАСТИЧНО | бюджет: `test_m13_research.py::test_m13_partial_result_is_marked_in_the_answer`. **Усечение графа не доходит до ответа**: специалист игнорирует `total`/`truncated` (`specialists/graph.py:113,127`), путь не найден → «не найдено (до 4 шагов)» как unknown, не partial (`:108`) |
| T32 | ЧАСТИЧНО | `test_entity_graph_contradiction.py::test_def16_a_stale_projection_drops_a_warning_naming_a_document_the_reader_cannot_see`; `test_entity_graph_api.py::test_eg09_a_failed_rebuild_serves_the_last_healthy_projection`; `test_sync_and_graph.py::test_failed_sync_rolls_back_to_the_previous_generation` |
| T36 | ЧАСТИЧНО | `test_entity_graph_audit_fixes.py::test_o01_readers_with_one_version_but_different_visibility_never_share_a_projection`, `::test_o01_an_acl_change_without_a_new_generation_or_version_reprojects`; `test_assistant_tools.py::test_graph_neighbourhood_never_contains_hidden_nodes_even_from_the_cache`. `links.py:140` — кэш по версии (§1 C5) |
| T44 | НОВЫЙ | ограничения глубины/вывода есть, лимита работы нет (§3) |
| T45 | НОВЫЙ | `resolve` — словарь (O(1)), но список `ambiguous` не ограничен [F] (`entity_graph.py:202-219`) |
| T47 | ЧАСТИЧНО | `test_entity_graph.py::test_eg02_two_builds_of_one_snapshot_are_identical`; `test_entity_graph_api.py::test_eg09_a_restart_rebuilds_the_same_projection`; параллельная холодная сборка — НОВЫЙ |

### M14.2 — Evidence reasoning

| ID | Статус | Существующие тесты / факт |
|---|---|---|
| T01 | ЕСТЬ (регресс) | `make knowledge-eval` 210/216; `assistant_eval` mock M13 54/0/1, старый путь 39/15/1 (`RELEASE_READINESS.md` §4) |
| T14 | ЧАСТИЧНО | `test_m13_orchestration.py::test_m13_document_changed_during_workflow_is_stale`; `test_m131_r2_deadline.py::test_r2_a_slow_recheck_snapshot_never_presents_unchecked_quotes`. Рёбра/факты графа — НОВЫЙ |
| T15 | ЧАСТИЧНО | `test_document_actuality.py::test_a_new_revision_keeps_the_assessment_and_marks_it_as_one_of_an_earlier_revision`, `::test_the_model_gets_the_assessment_as_redacted_passage_metadata` (`assessed_revision: "earlier"`) |
| T16 | ЧАСТИЧНО | `test_document_actuality.py::test_an_outdated_source_is_still_cited_and_its_limitation_is_reported`, `::test_an_orchestrated_answer_marks_the_limitation_under_the_right_source`; live — НОВЫЙ |
| T17 | ЧАСТИЧНО | `test_document_actuality.py::test_the_model_gets_the_assessment_as_redacted_passage_metadata` (враждебный комментарий); `test_m13_skills.py::test_m13_document_injection_cannot_alter_skill_permissions` |
| T18 | ЧАСТИЧНО | `test_m131_r4_evidence_focus.py::test_r4_a_named_document_stays_represented`; правило рамки — BL-Q1, НОВЫЙ |
| T19 | НОВЫЙ | BL-Q1 (кейс 001) |
| T20 | **КОНФЛИКТ** | `claims.py:25` — отрицание никогда не сторона; закреплено `test_m13_research.py::test_compare_classifies_real_possible_and_ignores_negations`. T20 требует «реальное противоречие, обе стороны» — нужен ADR/решение, не правка теста |
| T21 | ЧАСТИЧНО | `test_m13_research.py::test_m13_conditional_statement_is_not_a_fact`; но условная цитата — сторона «возможного» противоречия (`claims.py:180-190`) — источник BL-Q1 |
| T22 | ЧАСТИЧНО | `test_m131_r4_evidence_focus.py::test_r4_frequency_conflicts_keep_both_sides_and_drop_an_off_topic_gap`; live R4 кейс 010 |
| T23 | ЧАСТИЧНО | `test_m131_aud02_relation_roles.py` (15); замороженного теста 15 форм TD-AUD-02R нет — НОВЫЙ |
| T24 | ЧАСТИЧНО | `test_m131_aud02_relation_roles.py::test_a_negated_sentence_after_a_source_word_keeps_its_subject_and_negation`; `test_m12_def003_004_quality_sentences.py`; `test_entity_graph_audit_fixes.py::test_o12_negation_belongs_to_its_clause_and_a_key_with_not_is_not_a_negation`; дифференциал M10/M12/M13 — `attribution_equivalence.py` (не в pytest) |
| T25 | ЧАСТИЧНО | `test_m131_r4_evidence_focus.py::test_r4_a_quote_inside_a_cited_excerpt_is_one_citation`, `::test_r4_a_shorter_model_excerpt_of_the_same_quote_is_one_citation` |
| T26 | ЧАСТИЧНО | `::test_r4_different_sentences_of_one_section_stay_two_citations`, `::test_r4_a_conflict_about_the_question_keeps_both_sides` |
| T27 | ЧАСТИЧНО | `test_m13_research.py::test_m13_invented_quote_is_dropped`, `::test_m13_evidence_carries_the_revision_of_the_reader_snapshot`, `::test_m13_no_invented_url_and_confluence_is_never_called`; выдуманный ID ребра/ревизии — НОВЫЙ |
| T28 | НОВЫЙ | `validator.py:1-9`: существование, дословность ≥ 12 знаков, ревизия — поддержки утверждения нет |
| T29 | ЧАСТИЧНО | `explain_graph`: план из одного шага `graph_analysis`, `model_planning=False` (`skills.py:123-137`) — шаг `research` не запускается; добавляется только лучшая цитата фокусного документа (`specialists/graph.py:142-149`) |
| T30 | ЧАСТИЧНО | `test_m131_r4_evidence_focus.py::test_r4_an_absent_subject_is_reported_not_compensated`; `test_m13_gaps.py::test_m13_no_bank_wide_absence_claim`; live R4: 9 кейсов `insufficient_evidence` (`QUALITY_EVALUATION.md`) |
| T33 | ЧАСТИЧНО | `test_m13_orchestration.py::test_m13_document_changed_during_workflow_is_stale`; `test_assistant_tool_loop.py::test_revoked_access_between_turns_is_rechecked`; `LinkInfo`/facts и мутант — НОВЫЙ |
| T34 | ЧАСТИЧНО | `test_conversation_history.py::test_hidden_documents_named_by_facts_or_chosen_as_context_withhold_too`; экспорта в API нет [F]; `last_sources` не перепроверяется [F] |
| T35 | НОВЫЙ | PRE-05; есть только Accept (`test_m131_r2_hidden_source.py`) |
| T37 | ЧАСТИЧНО | `test_m13_skills.py::test_m13_document_injection_cannot_alter_skill_permissions`; `test_assistant_tools.py::test_read_respects_eligibility_and_redacts_injection`; `test_prompt_input_safety.py::test_def42_*`; алиас/тег/имя ребра — НОВЫЙ |
| T38 | ЧАСТИЧНО | `test_m13_research.py::test_m13_no_invented_url_and_confluence_is_never_called`; `test_m12_def001_*` (21) |
| T39 | ЧАСТИЧНО | `test_m131_r2_deadline.py` (8), хелпер слабый (AUD-10); дедлайн в обходе графа — НОВЫЙ |
| T40 | ЧАСТИЧНО | `test_m13_orchestration.py::test_cancel_stops_the_workflow_and_saves_nothing`; `test_m131_r6_worker_concurrency.py::test_a_cancelled_request_frees_the_slot_for_the_next_one`; `test_m131_r5_pre03_off_loop.py::test_r5_a_cancelled_draft_create_writes_nothing`; admission slot — НОВЫЙ |

### M14.3 — Integration & UX

| ID | Статус | Существующие тесты / факт |
|---|---|---|
| T41 | ЕСТЬ | `test_m131_r6_worker_concurrency.py` (4, вкл. `test_an_m13_workflow_with_a_busy_model_says_so_and_stores_nothing`); `frontend/e2e/m13_1.spec.ts:117` (ai_busy, повтор того же навыка) |
| T50 | ЧАСТИЧНО | `test_m13_orchestration.py::test_m13_flag_on_leaves_the_ordinary_ask_identical`, `::test_flag_off_makes_an_m13_skill_unknown`; `test_m13_unapproved_quotes.py::test_flag_off_keeps_the_old_assistant`; `test_m13_compose_flag.py` (4); `make core-only-check`. Флаг M14 — НОВЫЙ |
| T51 | НОВЫЙ | карточка пути; ближайшее — `m13_1.spec.ts:72` (статус под цитатой), `graph.spec.ts`, `entityGraph.spec.ts` |
| T52 | ЧАСТИЧНО (регресс) | `dictation.spec.ts`, `unifiedEditor.spec.ts`, `actuality.spec.ts`, `m13_1.spec.ts`; одновременный прогон 20/20 на `5434405` (`RELEASE_READINESS.md` §4) |
| T53 | ЧАСТИЧНО | `test_entity_graph_api.py::test_gate_a_a_declaration_becomes_verified_only_after_review_merge_and_sync`; `test_sync_and_graph.py::test_graph_follows_sync_and_reports_dangling_links`; E2E `gitlab-mock` |
| T54 | ЧАСТИЧНО | `test_e2e_stack_isolation.py` (2); уникальный каталог результатов и сохранение trace до retry — НОВЫЙ (`playwright.config.ts:56`, `outputDir` не задан) |

### M14.4 — Evaluation & Stabilization

| ID | Статус | Существующие тесты / факт |
|---|---|---|
| T42 | НОВЫЙ | AUD-03 (`assistant_eval.py:438-465`, `claude_cli.py:328-332`) |
| T43 | ЧАСТИЧНО | `test_m131_aud01_attribution_linear.py` (5); `test_pre02_*`; `test_m12_def005_impact_bounds.py` (8); `test_m13_orchestration.py::test_m13_adversarial_input_does_not_block_the_event_loop`; новые функции M14 — НОВЫЙ |
| T46 | ЧАСТИЧНО | `loop_bench` (uvicorn, c=1/c=4); `test_m131_r5_pre03_off_loop.py::test_r5_heavy_parses_are_bounded_by_the_authoring_workers`; c=2/8 и графовые операции — НОВЫЙ |
| T48 | ЧАСТИЧНО | `test_storage_busy.py` (5, work DB); `test_m131_r1_idempotency.py` (14); путь AUD-06/07 — НОВЫЙ |
| T49 | ЕСТЬ (методика) | `test_m131_r5_timing_method.py` (4); `tests/timing.py` |
| T55 | ЧАСТИЧНО | `test_m13_trace.py::test_m13_trace_and_logs_hold_no_raw_text_or_hidden_identifiers`; `test_prompt_input_safety.py::test_def06_*`; env-canary бенчей — НОВЫЙ (AUD-13) |
| T56 | ЧАСТИЧНО | хэши корпуса/оракулов в харнессах (`assistant_eval.py:468-478`; `knowledge_eval` `cases_hash`/`kb_snapshot_hash`, recheck §4); gold-v2 и A/B — НОВЫЙ |

**Сводка T01–T56 (56):** ЕСТЬ — 4 (T01, T08, T41, T49); КОНФЛИКТ — 1 (T20); НОВЫЙ — 10 (T06, T10, T12, T19, T28, T35, T42, T44, T45, T51); ЧАСТИЧНО — 41 (в каждом новый путь M14 требует своего теста). По стадиям: M14.1 — 18, M14.2 — 25, M14.3 — 6, M14.4 — 7.

### M14.E — E1 / E2 / E3 (стадии по `06_IMPLEMENTATION_AND_RELEASE.md` §7)

Кода semantic memory в `main` нет [F] (`docs/README.md:50` «Не начато: M14 (Semantic Memory…)»). Все E — НОВЫЙ;
ниже — что можно переиспользовать как образец.

| ID | Стадия | Статус | Образец в `main` |
|---|---|---|---|
| E01, E02 | E1 | НОВЫЙ | `test_m13_gaps.py::test_m13_recovery_time_is_not_invented`, `::test_m13_no_bank_wide_absence_claim` |
| E03, E04 | E1 | НОВЫЙ | `test_entity_graph.py::test_eg04_*`; `test_m131_r6_typed_relations.py` |
| E05 | E1 | НОВЫЙ | `test_m13_research.py::test_m13_conditional_statement_is_not_a_fact`, `::test_m13_negative_statement_is_not_positive` |
| E06 | E1 | НОВЫЙ | `test_m13_gaps.py::test_m13_conflicting_gap_carries_both_quotes`; `test_entity_graph_contradiction.py::test_def16_*` |
| E07 | E1 | НОВЫЙ | валидатор цитат (`validator.py`); мутант — как R6.3 «мутация, отключающая атрибуцию, роняет 7 тестов» (`REMEDIATION.md` R6.3) |
| E08 | E1/E2 | НОВЫЙ | — |
| E09–E12 | E1/E2 | НОВЫЙ | `conversations.py:957-962`; `reader_scope` (`graph.py:401-410`); `test_m13_orchestration.py::test_hidden_document_never_surfaces_in_a_workflow`. Блокирующий долг — PRE-05 |
| E13, E14 | E1/E2 | НОВЫЙ | R1: `test_m131_r1_idempotency.py` |
| E15, E16 | E2 | НОВЫЙ | G5: `test_decision_history.py:338-339` (`supersedes_confirmed`/`evidence_eligible`) |
| E17 | E1/E2 | НОВЫЙ | `test_document_actuality.py::test_the_model_gets_the_assessment_as_redacted_passage_metadata` |
| E18 | E1/E2 | НОВЫЙ | — |
| E19 | E2 | НОВЫЙ | поле `holdout` в `fixtures/eval` (recheck §2.2 KQ-PROV-07 «не holdout») |
| E20 | E1/E2 | НОВЫЙ | `loop_bench`, `sweep.py` |
| E21 | E1 | НОВЫЙ | блокирован AUD-03 |
| E22 | E1 | НОВЫЙ | флаги M13 off (`test_m13_compose_flag.py`) |
| E23 | E1 | НОВЫЙ | `unapproved_quote` UI (`M13_FINAL_REMEDIATION.md` §2) |
| E24 | E3 | НОВЫЙ | хэши корпуса/оракулов в харнессах |
| E-AUD-01…07 | E1–E3 | см. §4 | — |

## 6. Реестр открытых ограничений (задача 4)

«Должна адресовать» — стадия, без которой соответствующая цель M14 недоказуема; «не вправе заявлять закрытым» —
стадия, которая может улучшить, но не закрывает без отдельного подтверждения (01 §2: «Нельзя считать их устранёнными
только потому, что появляется графовый поиск»).

| ID | Определение | Где задокументировано | Доказательство в коде | M14: должна адресовать / не вправе заявлять |
|---|---|---|---|---|
| **TD-AUD-02R** (P2) | однозначное предложение с одним ID теряет субъект в 15 формах (двоеточие/тире после слова связи; «вместо этого», «unlike others»; «без противоречий»); консервативно | `docs/M13_1_STABILIZATION.md:126-142`; `reports/m13.1/audit/M13_1_RECHECK_OWNER_DECISIONS.md` §2 | `domain/attribution.py`; эталон — `recheck_evidence/aud02x_*.jsonl`; в тестах не заморожено | M14.2 — заморозить 15 форм + «никаких новых потерь» (T23); закрыть — только отдельным подтверждением (03 §2), новые частные правила запрещены решением владельца |
| **PRE-05** (P3 демо / P1 при ACL) | сохранённое AI-предложение (GET, list, повтор по ключу) отдаёт ID, название, цитаты после отзыва доступа | `M13_1_STABILIZATION.md:123-125`; аудит §4, §8 P-5 | `ai_workflows.py:1120-1133`, `api/ai.py:33-49`, `coauthor.py:77,94` | M14.2 — обязательно, если новый путь хранит/переиспользует предложения или ответы (T33–T35); иначе изолировать и записать. Не вправе разрешать ACL/multi-user |
| **PRE-03 c=4 / AUD-05** (P2) | 4 тяжёлых разбора — сосед до 12,4 с; очередь пула не ограничена | `M13_1_STABILIZATION.md:110-113`; аудит §3 | `services/offload.py:27-28` | M14.4 — замер c=1/2/4/8 с графом (T46); c=1 ≤ 2 с — гейт; c=4 — сравнение с базой, не закрытие (03 §2) |
| **AUD-03** (P3) | счётчик harness считает `answer()` дважды | `M13_1_STABILIZATION.md:166-167`; `AUD01_AUD02_REMEDIATION.md` §5 (BL-AUD03) | `assistant_eval.py:438-465`; `claude_cli.py:328-332` | M14.4 — **исправить до** использования как evidence (01 §4 G5, T42, E21) |
| **BL-Q1** | 12 ненужных цитат финального live R4: условие вне вопроса об условиях, «не правило», исходящие ссылки на входящий вопрос, вне явной рамки | `QUALITY_EVALUATION.md` §4 (стр. 95-108); `AUD01_AUD02_REMEDIATION.md` §5 | `orchestration/focus.py`, `claims.py:180-190` | M14.2 — «сначала решить принципиально» (01 §4 G2); проверять вне исходных gold-кейсов; без top-N |
| **R4** | live precision 0,492 < 0,50 при recall 0,952 (PARTIAL ACCEPTED); gold неполон в 002, 006, 011, 015 | `M13_1_STABILIZATION.md:105-109`; `reports/m13.1/r4/live-final-83ca477.md` | — | M14.4 — frozen legacy + gold-v2 (T56); не вправе сравнивать с 0,492 на другой конфигурации/без live (01 §3.5) |
| **H-06** | единичное падение `chatHistory.spec.ts` без trace, не воспроизведено | аудит §5.1, §7.4 п.7 | `playwright.config.ts:56`; `outputDir` не задан | M14.3 — уникальный каталог результатов, сохранять trace (T54); не вправе объявлять причину |
| **KQ-PROV-07** | 209 → 210/216 — смена контракта проверки, не поиска | `M13_1_STABILIZATION.md:119-122`; recheck §4 | `fixtures/eval/cases_answer_quality.yaml`; `test_m131_kq_prov_07_oracle.py` | M14.4 — держать раздельно «смена оракула» / «смена системы» (T56); новых смен оракула без решения владельца нет |
| AUD-06 (P3) | SQLite lock в ключе соавтора → 500 | аудит §7.3 | `orchestration/keys.py:85`; `errors.py:128-146` | M14.4 — только если новый путь пишет в `app_state` (T48) |
| AUD-07 (P3) | `partially_applied` занимает ключ навсегда | аудит §7.3 | индекс `ai_proposals_open_request_key` | не трогать без необходимости |
| AUD-08 (P3) | гонка ленивого кэша markdown-it | аудит §7.3 | — | M14.1 — не добавлять общий lazy state (T47) |
| AUD-09 (P3, принят) | CPU в event loop на путях записи | `M13_1_STABILIZATION.md:114` | `proposals.py:1626`; плюс граф документов `graph.py:445` | M14.1 — не переносить проблему в графовые маршруты (T46) |
| AUD-10 (P3) | хелпер почти ничего не утверждает | аудит §7.3, P-7 | `tests/test_m131_r2_deadline.py:89-93` | M14.2 — тесты M14 должны падать на мутанте (T39) |
| AUD-11 (P3) | остатки сырых подписей | аудит §7.3 | `TaskDocuments.tsx:170`, `AnswerParts.tsx:409`, `Composer.tsx:1035` | M14.3 — новые подписи из одного источника (T51) |
| AUD-12 (P3) | отчёт называет не тот документ | `AUD01_AUD02_REMEDIATION.md` §5 | `PERFORMANCE.md:26` vs `loop_bench.py:42` | M14.4 — авто-метаданные в отчётах |
| AUD-13 (P3) | бенч копирует весь env | `FINAL_HANDOFF.md` §13 | `loop_bench.py:130` | M14.4 — allowlist (T55) |
| M10 `uncertain` | условие в части помечает всё предложение | `M13_1_STABILIZATION.md:115-116`; `docs/RELATIONSHIP_DISCOVERY.md` | `test_m131_r6_m10_uncertain.py` | не менять (решение владельца) |
| Неоднозначный субъект → нет утверждения | M12/M13 | `M13_1_STABILIZATION.md:117-118` | `attribution.py` | M14.2 — при неоднозначности не угадывать (03 §2) |
| Одна модель на стенд, `ai_busy` | `CLAUDE_WORKER_MAX_CONCURRENCY=1` | `M13_1_STABILIZATION.md:62-63,168` | `test_m131_r6_worker_concurrency.py` | M14: больше вызовов на вопрос = больше `ai_busy`; не менять конфигурацию стенда (01 §2) |
| M12 P3: DEF-M12-013, -022, -023, NEW-3, R2-02, R2-04, комментарий `.env.example` у `DECISION_HISTORY_ENABLED` | бэклог M12 | `M12_FINAL_HANDOFF.md` §5 | — | вне M14 (R2-02/NEW-3 — тот же класс C2: не усиливать) |
| M8–M10 PARTIAL: DEF-06 (секреты), DEF-27/O-12 (границы предложения), DEF-48 (существование скрытой сущности); остатки DEF-05/16/19/33 | реестр | `reports/m8-m10-remediation/01_DEFECT_REGISTRY.csv` | — | M14.1/M14.2 — граф сущностей и цитаты M10 наследуют DEF-27/DEF-48 при подключении к ассистенту |
| IDF-канал общего FTS / нет персональных ACL | наблюдение / PB-03 | `M13_INTEGRATION_AUDIT.md` §3; `docs/PRODUCTION_BLOCKERS.md:22` | — | не вправе заявлять «нет side channel» шире двойника `RestrictedTagRepository` (T04) |
| Независимой проверки 5-го круга M12 нет | RA4-01…03, R5-01…03 только самопроверкой | `M12_FINAL_HANDOFF.md` §8 | тесты `test_pre02_*` | не опираться как на независимо подтверждённое |
| `scripted`/`scripted-mobile` E2E | NOT_RUN | аудит §5.1 | — | M14.3 — перечислить NOT_RUN со scope (05 «Сводка») |
| **Новое (не зарегистрировано)**: рёбра от неутверждённых документов `confirmed=True`; `last_sources` без перепроверки; граф документов на event loop; специалист не видит усечения | этот отчёт | `graph.py:211`, `assistant_tools.py:752`; `conversations.py:854`; `graph.py:445`; `specialists/graph.py:108,113,127` | проба §0 / чтение | M14.1/M14.2 — предложить владельцу зарегистрировать до старта реализации |

## 7. Расхождения пакета 03/05 с кодом и уже сделанное

1. **T06 и 01 §3.3** смешивают графы: `reads_from`/`writes_to` — предикаты графа сущностей (`domain/entities.py:39-40`), а единственный графовый инструмент ассистента `graph_inspect` читает граф документов (`consumes/produces/depends_on…`, `domain/models.py:41-50`). Набор инструментов заморожен тестом `test_m13_skills.py:133` (`READ_ONLY_TOOLS == {catalog_query, knowledge_search, graph_inspect, templates_inspect}`). M14.1: либо новые операции внутри `graph_inspect` над проекцией сущностей, либо осознанное изменение этого стража с ADR. [F]
2. **T20 противоречит закреплённому дизайну** `claims.py:25` и тесту `test_compare_classifies_real_possible_and_ignores_negations`. Нужно решение (ADR), а не тихая правка теста. [F]
3. **03 §2 AUD-02 «восстановленные 12 форм»**: по recheck §3.1 восстановлено 15 форм (M13/M12) и 8 (M10); 12 — контрольные случаи исходного дефекта, которые должны остаться *исправленными*. [F]
4. **G1 «не по списку ключевых слов»** против текущего кода: «вопрос о связях» определяется основами слов (`focus.py:60-72`), `explain_graph` — фиксированный план без планирования моделью (`skills.py:134`). M14 должна заменять, а не расширять. [F]
5. **Путь ненаправленный** (`graph.py:363-372`, `assistant_tools.py:785-787`) — 01 §3.3 это предвидит; T09/T10 на этом коде упадут без доработки. [F]
6. **Уже сделано (не планировать заново):** AUD-14 (`R5_01_LIMIT = 1.0`), PRE-06 (`UNCLOSED_LIMIT = 3.0`, дочерний процесс), KQ-PROV-07 (5 тестов оракула), реестр портов E2E и страж (`test_e2e_stack_isolation.py`), T41 (`ai_busy` + повтор того же навыка), T08 (WikiLink ≠ depends_on), O-01 (кэш проекций по видимости), DEF-M13-001 (`unapproved_quote`). [F]
