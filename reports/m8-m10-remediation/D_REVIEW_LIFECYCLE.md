# Исправления M10 по аудиту: жизненный цикл кандидата, контракт ревью M8×M10, приватность (подагент D)

**Ветка:** `rem/d-m10-lifecycle` от `eb02747` (интеграционная ветка: этап 1, GitLab, DEF-53, G, H, E, A, C).
**Дата:** 29.11.2026. **Аудит:** `skh-m8-m10-independent-audit/` — только чтение; пробы запускались через зеркала
`make_replay.sh` (`replay/D-1` — база, `D-2` — промежуточное дерево, `D-3` — итоговое). Ожидания проб не менялись.
Слияние, push, развёртывание не делались.

## 1. Итог по дефектам

| DEF | Статус | Причина | Исправление | Тесты |
|---|---|---|---|---|
| DEF-16 | **Исправлен** (часть M8 — этап 1, подтверждена) | Проекция M9 проверяла только собственную цитату объявления (O-12), но не тексты других утверждённых документов: после merge оспоренная связь была `verified`, замечаний 0 | Замечание `entity_relation_contradicted` (предупреждение): `verified`-связь явно отрицается в тексте другого утверждённого документа. Отрицание ищется правилами M10 (`extract_rules`: маскирование имён, части предложения, опровержения). `document_id` — отрицающий документ, `label` — ID связи, `candidates` — оба конца, текст называет оба документа и цитату. Видно в `/api/entity-graph/diagnostics` и в карточках обеих сущностей. Связь остаётся `verified` — граф ничего не решает сам | `test_entity_graph_contradiction.py` (8); M8: `test_def16_*` в `test_onboarding_remediation.py` (2) проходят |
| DEF-25 | **Уже исправлен** (этап 1), подтверждён | — | Без изменений по сути. Проверен и новый путь DEF-45: черновик отклонён → повторное принятие → отправка | Пробы `test_double_and_concurrent_submit…`, `test_concurrent_http_submit…` — XPASS до и после; `test_def25_*` (3) + `test_def25_after_a_rejected_draft_concurrent_reaccepts_and_resubmits_converge` |
| DEF-30 | **Исправлен** | `conflicts` — только отрицательные свидетельства той же тройки (полярность) | Конфликты из утверждений ДРУГИХ документов (живые кандидаты текущей ревизии и доказательства `verified`-связей), как их видит читатель: `opposite_direction` (`reads_from` ↔ `writes_to` на той же паре; принять — только с причиной) и `competing_constraint` (другое ограничение на ту же цель; предупреждение, причина не обязательна — система не знает, исключают ли они друг друга). Сравниваются только твёрдо названные концы; два направления в одном документе — не конфликт; отклонённая гипотеза ничему не противоречит | Проба `test_rd06_opposing_directions_are_flagged` — XPASS; `test_def30_*` (4) |
| DEF-31 | **Исправлен** (+ наблюдение O5) | Лимит вызовов модели кончался молча (`completed`, заметки нет); ошибка адаптера не `AIProviderError` и ошибка правил одного документа роняли весь прогон | Счётчики прогона `documents_model` / `documents_rules_only` / `documents_failed` (каждый завершённый документ — ровно в одном); заметка называет причину и числа («Модель проверила 3 из 12 документов: исчерпан лимит 3 вызовов модели за прогон, остальные 9 — только по правилам»). Неожиданная ошибка адаптера останавливает модель до конца прогона, правила идут дальше; документ с ошибкой правил назван в заметке, прогон продолжается (`failed` — только если упали все). `completed_rules_only` — модельный прогон, где модель не прочитала ни одного документа | Пробы `test_model_call_budget_exhaustion_is_silent`, `test_rd11_unexpected_provider_exception_fails_the_whole_run` (O5) — XPASS; `test_def31_*` (4), `test_o5_*` |
| DEF-44 | **Исправлен** | API считал причину отклонения необязательной | `reject` без непустой причины → `422 rejection_reason_required`, ничего не пишется (ни события, ни запрета). Ответ о гонке (`candidate_stale`, `stale_revision`) — раньше | Проба `test_reject_requires_a_reason_as_documented` — XPASS; `test_def44_*` (2) |
| DEF-45 | **Исправлен** | `_state` превращал `submitted` с отклонённым черновиком в `accepted_for_submission` без записи в журнал; удалённый черновик оставлял кандидата `submitted` навсегда | Вычисляемое состояние `draft_rejected` (в открытой очереди): черновик закрыт без merge — отклонён, MR закрыт в GitLab, конфликт, удалён (`stale`, если источник с тех пор изменился). Одно событие `draft_rejected` на пару кандидат–черновик: автор, время и комментарий из журнала самого черновика, `after.draft_outcome`. Уникальный индекс схемы 2 сводит одновременных читателей к одной записи. Повторная отправка — только после нового решения (`409 candidate_not_accepted`). Хук в `proposals.py` не понадобился: источник — журнал предложения | Проба `test_rejected_draft_flips_candidate_back_to_accepted_without_event` — XPASS; `test_def45_*` (6) |
| DEF-46 | **Исправлен** | Отклонение писало `rd_suppressions`, но ни одно решение его не снимало | Решение, его событие и изменение запрета — одна транзакция (`review_candidate`): уход из `rejected` (accept / needs_more_evidence / edit) снимает запрет; повторное отклонение ставит снова | Проба `test_reopened_candidate_keeps_its_suppression` — XPASS; `test_def46_*` (3) |
| DEF-47 | **Исправлен** | Уникальность (документ, ревизия, тройка), а правка меняла тройку кандидата на месте — исходная тройка снова свободна | Правка записывает заменённую тройку в `rd_superseded` для этой ревизии; прогон её пропускает (счётчик `superseded`). Новая ревизия читается заново, новая гипотеза ссылается на исправленную (`supersedes_candidate`) | Проба `test_edited_candidate_original_triple_reappears_on_rerun` — XPASS; `test_def47_*` (2) |
| DEF-48 | **Исправлен** | `_reader_endpoint` убирал ID скрытой сущности, но оставлял `kind`; хеш `triple_key` считался по сохранённой тройке с ID скрытой сущности (оракул угадывания ключа); число подтверждений, противоречия и правило причины сравнивали неотфильтрованные тройки (видимое отрицание по ключу показывалось конфликтом видимого псевдонима — раскрывало скрытое соответствие) | `_ReaderScope` на запрос: каждый конец фильтруется для читателя (скрытая сущность → неизвестное имя: без ID, вида, ключа, кандидатов неоднозначности; частично скрытая неоднозначность — только видимые варианты). Хеш, `supporting_documents`, конфликты и `conflict_reason_required` считаются по отфильтрованной тройке. Для читателя, который видит всё, хеш прежний | Проба `test_hidden_entity_does_not_leak_through_a_visible_candidate` — XPASS; `test_def48_*` |

**Просьбы других агентов.**
- **H (интерфейс): ВЫПОЛНЕНО.** `EndpointOut` в `GET /api/relationship-discovery/candidates[/{id}]`: `entity_name`,
  `entity_scope` у разрешённого конца; `candidate_entities: [{id, name, scope, kind}]` у неоднозначного. Всё — из графа
  читателя. Аддитивно: `candidates: list[str]` сохранён (замена его на объекты сломала бы текущий `<select>`).
- **E: ВЫПОЛНЕНО.** `PROMPT_VERSION = "skh-relations/2"`; `prompt_version` прогона берётся из `discovery_protocol.py`,
  а не из второй строки в коде; тест и `RELATIONSHIP_DISCOVERY.md` обновлены. **Не сделано:** `docs/DECISIONS.md`
  (ADR-053) ещё называет `skh-relations/1` — файл вне зоны агента D, оставлен интегратору.

## 2. Коммиты

| Коммит | Что |
|---|---|
| `1e0a088` | DEF-44 |
| `c2599b9` | Схема хранилища кандидатов 2 (аддитивно) + `review_candidate` — одна транзакция на решение |
| `d4fe612` | DEF-46, DEF-47 |
| `9cf69f1` | DEF-31 (+ O5) |
| `d9f34c2` | DEF-45 |
| `579f049` | DEF-48 + поля концов для страницы (H) |
| `95d9e30` | DEF-30 (+ адаптация `test_def33_an_edit_after_the_preview_invalidates_it`: после правки на `reads_from` документ B всё ещё говорит «пишет» — принятие теперь с причиной) |
| `fbada58` | DEF-16 (граф сущностей) |
| `8e8a523` | `skh-relations/2` (просьба E) |
| `49aaaf3` | DEF-25: проверка на пути DEF-45 под конкуренцией |
| `6c4ec0f` | Документация: `RELATIONSHIP_DISCOVERY.md`, `ENTITY_GRAPH.md`, `API_CONTRACTS.md` (v0.12) |
| (следующий) | `test_i7_…` (прошлый аудит M9+M10) закреплял тихий возврат в «принят», то есть DEF-45; переписан под новый контракт, смысл сохранён: новый черновик после нового решения |

Изменённые файлы кода: `relationship_discovery/service.py`, `relationship_discovery/store.py`,
`api/relationship_discovery.py`, `services/entity_graph.py` (только DEF-16), `adapters/ai/discovery_protocol.py`
(константа). `extract.py`, `offload.py`, `onboarding/*`, `proposals.py`, фронтенд и аудит не менялись. Изменения агента C
в `_run` (`extract_rules_async`, заметка о пределах) сохранены.

## 3. Миграция и откат

- **Схема `rd_meta.schema_version` 1 → 2, только добавления, одна транзакция:** четыре счётчика `rd_runs`
  (`documents_model`, `documents_rules_only`, `documents_failed`, `superseded`, `DEFAULT 0`); таблица `rd_superseded`;
  `rd_events.proposal_id` (NULL) и частичный уникальный индекс `rd_events_draft_outcome` (`action = 'draft_rejected'`).
- Данные версии 1 сохраняются (тест на базе с прогоном, кандидатом, событием и запретом); сбой шага 1 → 2 оставляет базу
  версии 1 нетронутой (тест с внедрённой ошибкой); `integrity_check` и `foreign_key_check` чисты.
- **Откат на сборку со схемой 1:** она откажется открыть базу версии 2 (защита от записи в более новую схему). Варианты:
  резервная копия app-state до обновления или `UPDATE rd_meta SET value = '1' WHERE key = 'schema_version'` — изменения
  только добавляют, старая сборка их не читает. Откат к сборке до M10 безопасен, как и раньше.
- Граф сущностей: миграции нет (проекция). Отпечаток графа без противоречий не меняется (`sources` в отпечатке — только
  если не пусто).

## 4. Изменения API (для интерфейса)

Все аддитивные:
- `Run`: `documents_model`, `documents_rules_only`, `documents_failed`, `superseded`.
- `Candidate.review_state`: новое значение `draft_rejected` (в открытой очереди). Событие журнала `draft_rejected` с
  `after = {review_state, draft_outcome: rejected|merge_request_closed|conflict|deleted, proposal_id}`.
- `EndpointOut`: `entity_name`, `entity_scope`, `candidate_entities[{id, name, scope, kind}]`.
- `ConflictOut`: `kind` (`negation|opposite_direction|competing_constraint`), `requires_reason`, `message`;
  `start_offset` / `end_offset` могут быть `null` (объявление без цитаты).
- Ошибки: `422 rejection_reason_required`; `409 candidate_not_accepted` для отправки из `draft_rejected`.
- Граф сущностей: код замечания `entity_relation_contradicted` (`label` = ID связи).

**Нужно в интерфейсе (H / интегратор):** подпись состояния `draft_rejected` («Черновик отклонён») и кнопки решения по
нему (сейчас `open` в `RelationshipDiscoveryPage.tsx` — только `pending_review` и `needs_more_evidence`, поэтому кнопок
нет); вид противоречия по `kind` и необязательность комментария при `requires_reason: false` (сейчас все конфликты
показываются как «Противоречит:»).

## 5. Проверки

Все команды — реальные прогоны в этом worktree (машина делилась с другим агентом; времена ориентировочные).

| Команда | Результат |
|---|---|
| Целевые: `pytest tests/test_relationship_lifecycle.py tests/test_entity_graph_contradiction.py` | **29 + 8 passed** (каждый тест дефекта сначала падал по нужной причине) |
| Целевые: `test_relationship_discovery.py`, `test_relationship_remediation.py`, `test_entity_graph*.py`, `test_onboarding_remediation.py`, `test_m9_m10_audit_fixes.py` | все проходят |
| Полный бэкенд `../.venv/bin/python -m pytest` | **2009 passed, 6 skipped, 1 failed**: `test_repo_hygiene.py::test_no_secrets_or_private_files_would_be_committed` — эвристика секретов срабатывает на `reports/m8-m10-remediation/E_SECURITY_PRIVACY.md` (отчёт агента E); **падает и на базе `eb02747` без изменений D**, к D не относится |
| `ruff check app tests`, `ruff format --check app tests`, `mypy app` (strict) | чисто (321 файл формата, 176 файлов mypy) |
| `make discovery-eval` | без изменений: holdout2 P/R/F1 0,9231 / 0,9231 / 0,9231; все 70 — 0,9649 / 0,873 / 0,9167; враждебный двойник 0 / 0 / 0, верных 56 из 63. Изменилась только строка времени — `reports/relationship-eval/*` восстановлены |
| Пробы `audit_tests/m10` | база `D-1`: 21 passed, 13 XPASS(strict), 8 xfail → итог `D-3`: **20 passed, 21 XPASS(strict), 0 xfail, 1 failed** — все 8 xfail агента D (DEF-30, 31, 44, 45, 46, 47, 48, O5) стали XPASS. Единственное падение — `test_rejected_candidate_never_reappears_across_reruns_and_revisions`: проба отклоняет **без причины** и ждёт `200`; после DEF-44 это `422` (пробы DEF-44 и эта противоречат друг другу; ожидания проб не менялись) |
| Проба ACL `test_e2e08_acl_inprocess.py` | база: 9 passed, 1 failed → итог: **9 passed, 1 failed** — то же падение `test_guest_drafts_shared_link` (список черновиков, зона DEF-36 / агента E); `test_guest_discovery` проходит |
| Пробы `audit_tests/m9` (граф сущностей менялся) | база: 5 failed / 39 passed → итог: **5 failed / 39 passed** — те же пять имён на базе и в итоге: пробы, которые закрепляют старое поведение, уже исправленное агентом A (кеш проекции O-01 ×2, поля происхождения DEF-19, смещения упоминаний DEF-43), и `test_gate_a_round_trip_on_gitlab_double`. Новых падений нет |
| Пробы `audit_tests/m8` | не перезапускались (код M8 не менялся; тесты M8 репозитория проходят) |
| Шум противоречий на демо-базе (83 документа, прогон «Только правила») | кандидатов 0, конфликтов 0, замечаний графа 0 — демо-база не даёт ложных `entity_relation_contradicted` |
| Стоимость DEF-16 | проверка добавляет ≈ 17 мс к сборке проекции на демо-базе (медиана 15 прогонов; сама проекция ≈ 1,5–4 мс); проекция строится вне цикла событий |

## 6. Что осталось

- `docs/DECISIONS.md` (ADR-053) — `skh-relations/1` → `/2` (вне зоны D).
- Интерфейс для `draft_rejected` и видов противоречий (раздел 4).
- «Другое ограничение» — эвристика (несколько ограничений на одну цель); исключают ли они друг друга, решает человек.
- Модель читает не больше 3 кусков документа; такой документ считается прочитанным моделью (пометки о частичном чтении
  нет).
- Скрытая сущность: конец становится «неизвестным именем». Метка (текст из видимого документа) остаётся; если без
  скрытой сущности такое имя не было бы найдено вовсе, кандидат всё равно виден — его источник читатель видит.
- Запись `draft_rejected` вносится при первом чтении кандидата после закрытия черновика (а не в момент отклонения);
  автор и время — из журнала черновика.
- Проба аудита `test_rejected_candidate_never_reappears_across_reruns_and_revisions` отклоняет кандидата **без причины**
  и ждёт `200` — после DEF-44 это `422`; пробы DEF-44 и эта противоречат друг другу. Поведение подавления (что проба
  проверяет дальше) покрыто тестами репозитория с причиной: `test_rd08…`, `test_def46_…`.
