---
id: ADR-M11-A
type: adr
status: current
milestones: [M11-A]
components: [tracker-sync, work, security]
tags: [outbox, mapping-engine]
---

# M11 — архитектура синхронизации задач с внешним трекером (ADR, этап A1)

**Статус:** ACCEPTED — A1 утверждён владельцем 30.11.2026 (решения 9.1–9.7). A2 реализован, факты и проверки — §12.
**Релиз M11-A:** `M11_A_MERGED` — PR #15 слит в `main` 30.11.2026 (merge commit `4996ef6`); §12.12.
**Текущее состояние (2026-12-09):** код (с M11-A4 — опциональный модуль) входит в развёрнутую на демо-стенде версию
`main`, синхронизация там выключена (`TRACKER_SYNC=disabled`, по умолчанию); реальный трекер не подключён.
**M11-A4:** синхронизация выделена в опциональный модуль (пакет `skh_tracker_sync`, `backend/extensions/tracker_sync/`); пути `app/tracker/...` ниже — исторические, см. §13.
**Дата:** 30.11.2026 · **Ветка:** `feature/m11-tracker-sync-foundation` от `main` `1780a5c`
**Решают:** владелец SKH
**Основание:** требования M11 v3 (`00_M11_FOUNDATION_V3_RU.md`, T01–T24), вспомогательный пакет M11-A (не источник API), фактический
код `main`.
**Итоговый статус M11-A после A2 (цель):** `FOUNDATION_READY / FAKE_E2E_PASS / REAL_API_NOT_CONNECTED`. SberTrack не подключается, не
вызывается и нигде не объявляется подключённым.

---

## 0. Коротко

1. **Шов найден в коде, условия остановки не сработали.** Строки `work_tasks` меняют только две функции:
   `store.insert_task` и `store.update_task` (`backend/app/work/store.py:222`, `:397`). Их вызывает только `WorkService` (плюс
   стартовый демо-сид и офлайн-бенчмарк), всегда внутри `WorkDatabase.write()`, то есть одной транзакции `BEGIN IMMEDIATE` в
   `work.sqlite3` (`backend/app/work/db.py:119`). За каждой такой записью в той же транзакции идёт `WorkService._audit(...,
   entity_type="task")` (`service.py:674`). Поэтому outbox можно писать **атомарно в той же БД и транзакции**, а inbound
   провести **через существующий WorkService** со всеми проверками.
2. **Решение.** Все таблицы M11 аддитивно добавляются в `work.sqlite3` миграцией **v5**. В `WorkService` появляется один
   необязательный наблюдатель `TaskWriteObserver`, его вызывает `_audit` для задачных событий. Inbound выполняется
   серверным **integration principal** через обычные `create_task` / `update_task`. Фоновый `SyncWorker` с арендой (lease) и
   fencing в SQLite. `MappingEngine` — чистые функции. `TrackerPort` — абстрактный порт возможностей. Две **разные** фейковые
   реализации («Тестовый трекер A/B», `FAKE_ONLY`).
3. **Выключено по умолчанию:** `TRACKER_SYNC=disabled` — наблюдатель не устанавливается, воркер не стартует, API отвечает 503.
   Поведение M6/M7 не меняется (T20).
4. **Решения владельца** собраны в §9. Без них A2 не начинаю.

---

## 1. Границы и фактические точки записи

### 1.1 Что подтверждено в коде (`main` `1780a5c`)

- **БД работы** — отдельный файл `work.sqlite3`, схема **v4** (`work_task_change_proposals`), миграции только добавляются, у каждой
  checksum. Перед миграцией существующей базы делается online-backup `work.sqlite3.pre-v<N>-<UTC>.bak` (`db.py`,
  `migrations.py`).
- **Каждая мутация — одна транзакция** `with self.db.write() as conn:`. Внутри: актор с сервера, гейт проекта, CAS по
  `version`, идемпотентность `client_request_id`, append-only аудит, `plan_revision += 1`. При любом исключении откатывается
  всё.
- **SQL-запись задач** есть только в `store.insert_task` и `store.update_task`. Других `INSERT/UPDATE work_tasks` в `backend/app` нет
  (проверено поиском). `ai.py` и `changes.py` открывают `db.write()` только чтобы сохранить или отклонить **предложение**; задачи
  они не меняют, применение идёт через `WorkService.apply_task_plan` / `apply_task_change_set`.
- **Фронтенд**: карточка, Kanban и чат-карточка «Создать задачу» (`AskTaskDraft.tsx:184`) вызывают обычные `POST /api/projects/{id}/tasks`
  и `PATCH /api/tasks/{id}` (`frontend/src/api/client.ts:845–850`). Отдельного пути записи нет.
- **Права**: двухслойный гейт (`app/authz.py` + `app/work/permissions.py`). Режимы `local_operator`, `read_only`, `shared_login`,
  `membership`, `disabled`. Роль или актор **никогда** не берутся из запроса.
- **Статус** модуля задач в `GET /api/integrations/status` даёт `TaskSystemAdapter` (`adapters/tasks/native.py`). Внешних трекеров
  нет, это сказано прямо.

### 1.2 Пути изменения WorkTask (шаблон 08 §1)

| Путь изменения WorkTask | Точка DB-транзакции | Запись задачи | Как будет записан outbox | Регрессия |
|---|---|---|---|---|
| Ручное создание, в т.ч. чат-карточка «Создать задачу» | `WorkService.create_task` `service.py:1129` | `insert_task` → `_audit("task_created")` :1202 | наблюдатель из `_audit`, `operation=create` | `test_work_api.py`, `createTask.test.tsx` |
| Ручной PATCH / Kanban (статус) / inline-правка | `update_task` :1221 | `update_task` → `_audit("task_updated")` :1313 | `operation=update`, изменённые поля из профиля | `test_work_api.py` |
| Архив (с каскадом) | `archive_task` :1395 | `update_task(archived_at)` × N → `_audit("task_archived")` :1459 | `operation=archive` на каждую задачу, общий `correlation_id` | `test_work_api.py` |
| Восстановление | `restore_task` :1522 | → `_audit("task_restored")` :1566 | `operation=restore` | `test_work_restore.py` |
| Гант: preview → apply | `apply` :1915 | `update_task(start,end)` × N → `_audit("schedule_applied")` :2034 | `operation=update` (даты плана, если профиль их синхронизирует), `correlation_id=preview_id` | `test_work_schedule_api.py` |
| AI-план (M6 «AI план», чат M7 «план») | `apply_task_plan` :2433 | `insert_task` × N → `_audit("task_created")` :2531 | `operation=create` × N, `correlation_id=proposal_id` | `test_work_ai.py`, `test_work_chat_skills.py` |
| Набор изменений M7 (WCP) | `apply_task_change_set` :2754 | `update_task` × N → `_audit("task_updated")` :2817 | `operation=update` × N, `correlation_id=proposal_id` | `test_work_changes.py` |
| Зависимости FS add/remove | `add_dependency` :1673, `remove_dependency` :1755, а также внутри archive/apply/plan | задачу не меняют | **не синхронизируются** (FS — `local_only`, §4); событие наблюдатель видит, outbox не пишет | `test_work_scheduler.py` |
| Демо-сид при старте | `seed.py:382` (свой `db.write`) | `insert_task` **мимо** WorkService | **не попадает в outbox намеренно**: сид не экспортируется (T18) | `test_work_db.py` |
| Офлайн-бенчмарк | `evaluation/work_bench.py` | мимо сервиса | вне продукта, привязок нет | `make work-eval` |

**Почему наблюдатель вызывается из `_audit`, а не из `store`.** У `store` нет принципала, `correlation_id` и происхождения
изменения. В `_audit` всё это есть, и аудит **уже** обязателен для каждой мутации задачи: это инвариант M6. Покрытие outbox
становится равно покрытию аудита, а это проверяемое свойство (§10, T16): «для привязанного проекта каждое событие аудита
`entity_type=task` имеет ровно одну строку outbox». Плюс статический guard-тест: каждый вызов
`store.insert_task|update_task` в `service.py` в том же блоке сопровождается `_audit(entity_type="task")`.

### 1.3 Схема границ

```text
 Карточка · Kanban · Гант · чат «Создать задачу» · AI-план · набор изменений M7
                               │ (существующие HTTP-маршруты, без изменений)
                               ▼
                     WorkService — единственный
 ┌───────── with db.write():  BEGIN IMMEDIATE  ·  work.sqlite3 ───────────────────────────────┐
 │  гейт → CAS → FS/locks → store.insert_task | store.update_task → plan_revision++           │
 │  _audit(entity_type="task") ──► TaskWriteObserver.task_written(conn, event)                │
 │        origin = человек/AI (SKH)       → INSERT work_sync_outbox (только поля профиля)      │
 │        origin = tracker:<connection>   → UPDATE tracker_task_links.last_common,             │
 │                                          tracker_inbox.state = applied   (без outbox: эха нет)│
 └──────────────────────────────────── COMMIT ────────────────────────────────────────────────┘
          ▲  inbound: WorkService.create_task / update_task               │ outbound
          │  (IntegrationPrincipal, CAS, FS, date_locked, аудит)          ▼
 ┌──────────────────── SyncWorker  (lease + fencing-token в work.sqlite3) ─────────────────────┐
 │ outbox → MappingEngine (чистые функции) → TrackerPort → FakeTrackerA | FakeTrackerB         │
 │ list_changes | scan_scope → tracker_inbox (dedupe) + checkpoint (одна транзакция)          │
 │ inbox → MappingEngine → WorkService  |  conflict / needs_mapping / workflow_blocked →       │
 │ tracker_conflicts → окно оператора                                                          │
 └──────────────────────────────────────────────────────────────────────────────────────────────┘
       Фейки хранят своё состояние отдельно (это «другая система»), в work.sqlite3 их нет.
```

Транзакционная граница проходит только там, где пишется WorkTask. Общей транзакции с удалённой системой нет и не
обещается: удалённая сторона согласуется в конечном счёте (eventually consistent), цель — at-least-once доставка с
дедупликацией, то есть фактически однократный результат там, где фейк или будущий API дают нужные гарантии.

---

## 2. Выбор архитектуры (шаблон 08 §2)

| Вопрос | Решение |
|---|---|
| Почему один WorkService | Все бизнес-инварианты (CAS, FS DAG, глубина ≤ 4, `date_locked`, лимиты, идемпотентность, аудит) живут в нём. Второй путь записи дублировал бы их и разошёлся бы с ними. Inbound вызывает те же публичные методы `create_task` / `update_task`. |
| Где outbox и почему атомарен | Таблица `work_sync_outbox` в `work.sqlite3`. Строку вставляет наблюдатель **на том же `conn`** внутри `db.write()` после записи задачи. COMMIT фиксирует обе записи, ROLLBACK откатывает обе. Тест с инъекцией сбоя (`_after_*_write`) это доказывает. |
| Как inbound проходит доменные инварианты и аудит | SyncWorker строит `WorkPrincipal` с полем `integration` (только на сервере, никогда из HTTP). Гейт пускает его **только** к `create_task` / `edit_task` и **только** в проект с активной привязкой, где разрешён inbound. Дальше обычный путь: CAS (`expected_version`), FS-проверка (422 → конфликт `local_schedule_conflict`, без сдвига соседей), `date_locked`, лимиты, `_check_assignee`, аудит с `actor_id = tracker:<connection_id>`. |
| Таблицы и миграции; backup/restore | Миграция **v5 `tracker_sync_foundation`**: только `CREATE TABLE` / `CREATE INDEX` / триггеры append-only на новых таблицах, **ни одного `ALTER` существующих**. Перед миграцией делается штатный online-backup. Откат кода: новый `python -m app.tools.work_db downgrade-tracker` (backup → `DROP` таблиц v5 → удалить строку v5 → `user_version = 4`); данные M6/M7 не трогаются. Вариант «восстановить `.pre-v5` backup» тоже остаётся, но теряет правки после обновления. |
| Capability UNKNOWN, версия, space/type | `CapabilityDescriptor`: у каждой возможности состояние `supported / unsupported / unknown / requires_permission` + evidence. Отсутствие доказательства ≠ `supported`. Профиль привязан к `(connection, remote_space, unit_type)` и хранит fingerprint схемы и workflow. Расхождение fingerprint → привязка `paused_schema_changed` (T19). |
| Первичное связывание ≠ auto-import | Включение подключения **ничего не копирует**. Нужен scoped dry-run → preview с количествами `create_local / create_remote / link_existing / update / skip / mapping_required / conflict / unsupported` → явный apply по `preview_id` + fingerprint (как предпросмотр Ганта). `link_existing` — только по явной паре оператора с проверкой remote id через `get_task`, **никогда по названию**. Демо-задачи (`is_demo=1`, 32 шт.) по умолчанию исключены (T18, T22). |
| Outbound ACK неизвестен | **До** удалённого CREATE в отдельной транзакции фиксируется связь `create_pending` + `create_operation_key`. Таймаут, обрыв или падение процесса → `needs_reconciliation`. Автоматического второго CREATE нет. Выход только через `find_by_operation_key` (если capability `supported`) или явное решение оператора: «привязать к remote id X» (проверка `get_task`) либо «подтверждаю, что не создано → повторить» (T14). |
| Защита от эха и повторов | (1) Inbound-коммит не создаёт outbox для своего connection: наблюдатель видит `principal.integration`. (2) Сравнение с last-common: outbound, не меняющий значений, завершается как `skipped`. Inbound со снимком, равным last-common, получает `no_change`. (3) `tracker_inbox` уникален по `(connection_id, event_identity)`. (4) Checkpoint сдвигается в той же транзакции, что сохраняет пачку в inbox; inbox обрабатывается at-least-once идемпотентно (T15). |
| Несколько воркеров | Одна активная аренда на connection: `tracker_worker_leases(name, owner, token, expires_at)`. Каждое изменение состояния воркером проверяет `token` в той же транзакции (fencing); устаревший воркер ничего не закоммитит. Зависший `in_flight` после истечения аренды → обратно `pending`, **кроме CREATE**: тогда `needs_reconciliation`. |
| Security / ACL | Новый `Action.manage_tracker_sync`: подключения, привязки, профили, preview/apply, разрешение конфликтов, ручной retry, сверка. `local_operator` — оператор; `membership` — admin проекта; `read_only` / `shared_login` — запрещено. **При `WORK_PUBLIC_EXPOSURE=true` и `TRACKER_SYNC≠disabled` приложение не стартует** (`security_violations`, fail closed): публичному демо новые полномочия не даются. Обычный пользователь видит в карточке только метку и общий статус синхронизации, без внутренних ошибок. Учётных данных в M11-A нет вовсе; в M11-B — только ссылка на файл секрета в конфигурации, не в БД. |

---

## 3. Схема хранения (миграция v5, всё в `work.sqlite3`)

Имена проверены на отсутствие коллизий со схемой v1–v4. Все id — TEXT от приложения, даты — ISO TEXT, без JSON1-запросов
(переносимость в PostgreSQL, как требует `migrations.py`). JSON хранится как TEXT и разбирается в Python.

| Таблица | Ключевые столбцы | Ограничения и инварианты |
|---|---|---|
| `tracker_connections` | `id`, `title`, `kind` (`fake`), `adapter_id` (`fake_a` / `fake_b`), `mode` CHECK (`disabled`, `read_only`, `fake_write`, `real_write`), `state` (`draft`, `active`, `paused`, `paused_auth`, `disabled`), `capabilities_json`, `capabilities_fingerprint`, `checked_at`, `version`, `created_*`/`updated_*` | M11-A код принимает только `disabled` / `fake_write` и `kind=fake`. Значения M11-B есть в CHECK, чтобы потом не перестраивать таблицу. Столбцов для секретов нет. |
| `tracker_project_bindings` | `id`, `connection_id` FK, `project_id` FK `work_projects`, `remote_space_id`, `remote_space_code`, `direction` (`bidirectional`, `inbound_only`, `outbound_only`), `state` (`draft`, `active`, `paused`, `paused_schema_changed`, `disabled`), `pause_reason`, `create_unit_type_id`, `initial_preview_id`, `initial_applied_at`, `approved_by`/`approved_at`, `version` | `UNIQUE(connection_id, project_id)`, `UNIQUE(connection_id, remote_space_id)` (N:1 и 1:N запрещены, §4). В M11-A — одна активная привязка на проект (проверка в коде). |
| `tracker_mapping_profiles` | `id`, `binding_id` FK, `unit_type_id`, `version`, `state` (`draft`, `approved`, `superseded`), `profile_json`, `profile_hash`, `schema_fingerprint`, `workflow_fingerprint`, `created_*`, `approved_by`/`approved_at` | `UNIQUE(binding_id, unit_type_id, version)`; частичный уникальный индекс `(binding_id, unit_type_id) WHERE state='approved'`. Версия неизменяема после approve. |
| `tracker_task_links` | `id`, `connection_id`, `binding_id`, `project_id`, `task_id` FK `work_tasks`, `remote_space_id`, `remote_task_id` (NULL пока `create_pending`), `remote_code`, `remote_url`, `unit_type_id`, `origin` (`skh_export`, `remote_import`, `manual_link`), `profile_id`, `sync_state`, `create_operation_key`, `last_local_version`, `last_remote_revision`, `last_common_local_json`, `last_common_remote_json`, `last_synced_at`, `error_code`, `error_detail`, `version` | `UNIQUE(connection_id, task_id)`, `UNIQUE(connection_id, remote_space_id, remote_task_id)`. NULL для pending допустим в обеих СУБД. `remote_url` строится только из проверенного базового URL подключения + opaque id. |
| `work_sync_outbox` | `seq` AUTOINCREMENT, `id` UNIQUE, `created_at`, `connection_id`, `binding_id`, `project_id`, `task_id`, `task_version`, `operation` (`create`, `update`, `archive`, `restore`), `fields_json`, `payload_json`, `correlation_id`, `actor_id`, `source` CHECK (`SKH`), `profile_id`, `state` (`pending`, `in_flight`, `done`, `skipped`, `blocked`, `dead`), `attempts`, `next_attempt_at`, `lease_token`, `last_error_code`, `done_at` | Индексы `(state, next_attempt_at, seq)`, `(task_id, seq)`. В `payload_json` — **только поля, которые профиль разрешает отправлять**: без `local_only`, ссылок на документы и зависимостей. Строки `done`/`skipped` чистятся через `RETENTION_DAYS`; история остаётся в `tracker_sync_events`. |
| `tracker_inbox` | `seq`, `id` UNIQUE, `connection_id`, `binding_id`, `remote_space_id`, `remote_task_id`, `remote_revision`, `snapshot_fingerprint`, `event_identity`, `source` (`change_feed`, `scan`, `read_after_write`), `snapshot_json` (≤ 32 КБ, только разрешённые поля), `state` (`pending`, `applied`, `no_change`, `needs_mapping`, `conflict`, `blocked`, `dead`), `attempts`, `received_at`, `processed_at`, `result_code`, `task_id` | `UNIQUE(connection_id, event_identity)`, где identity = id события ленты, иначе `remote_task_id@revision`, иначе `@fingerprint`. Повтор того же снимка не создаёт строку. |
| `tracker_checkpoints` | `binding_id`, `scope_key`, `mode` (`change_feed`, `scan`), `cursor`, `scan_generation`, `updated_at` | PK `(binding_id, scope_key)`. Сдвигается в одной транзакции с вставкой пачки в inbox. |
| `tracker_conflicts` | `id`, `binding_id`, `link_id`, `task_id`, `kind`, `fields_json` (`[{field, last_common, local, remote, profile_version}]`), `detail_json`, `state` (`open`, `resolved`, `dismissed`), `resolution_json`, `source_outbox_id`/`source_inbox_id`, `created_at`, `resolved_by`/`resolved_at` | Всё, что требует человека: `field_conflict`, `local_schedule_conflict`, `workflow_blocked`, `mapping_required`, `loss_requires_decision`, `validation_error`, `remote_create_uncertain`, `external_missing`, `remote_moved`, `permission_denied`, `dead_letter`. |
| `tracker_remote_snapshots` | `link_id` PK, `snapshot_json` (≤ 32 КБ), `fingerprint`, `fetched_at` | Последний снимок для окна конфликтов и read-after-write. Здесь же `remote_only` и неизвестные поля; **обратно не отправляются**. Сверх лимита — маркер `omitted_fields`. |
| `tracker_previews` | `id`, `binding_id`, `kind` (`initial_sync`, `profile_change`), `actor_id`, `input_fingerprint`, `result_json`, `counts_json`, `created_at`, `expires_at`, `applied_at` | Apply только своего, непросроченного, неприменённого preview с совпадающим fingerprint (паттерн `work_schedule_previews`). |
| `tracker_worker_leases` | `name` PK (`sync:<connection_id>`), `owner`, `token` (монотонный), `acquired_at`, `expires_at` | Захват — `UPDATE … WHERE expires_at < now OR owner = me`, `token = token + 1`. |
| `tracker_sync_events` | `seq`, `id`, `at`, `actor_id`, `connection_id`, `binding_id`, `task_id`, `operation`, `outcome`, `details_json` | Append-only, триггеры как у `work_audit_events`. Без тел описаний и секретов. |

**Почему не отдельная БД для части таблиц (разрешено v3 §9.4).** Inbound должен атомарно зафиксировать задачу, связь
(новый remote id ↔ новый UUID), last-common и отметку inbox. Иначе падение между двумя файлами даёт дубль при повторе
(T02) или ложный конфликт. Одна БД убирает двухфазную координацию, а backup/restore остаётся одним файлом.

**Транзакции.**

- *Local → remote:* (1) транзакция WorkService: задача + outbox. (2) Воркер: захват (`in_flight`, `attempts+1`, `lease_token`).
  (3) Для CREATE: связь `create_pending` + `operation_key`, COMMIT, затем вызов порта. (4) Read-after-write `get_task`.
  (5) Одна транзакция: связь (`remote_task_id`, revision, last-common), снимок, outbox `done`, событие журнала.
- *Remote → local:* (1) Одна транзакция: пачка снимков в inbox + checkpoint. (2) MappingEngine. (3) Транзакция WorkService
  (integration principal): задача + наблюдатель (связь / last-common / inbox `applied`) — атомарно. Ветки
  `needs_mapping` / `conflict` пишутся одной транзакцией воркера, без частичного обновления задачи.

---

## 4. Mapping rules (шаблон 08 §3)

**Политики поля** (одно перечисление вместо двух словарей v3):
`bidirectional` · `skh_to_remote` (SKH владеет) · `remote_to_skh` (REMOTE владеет) · `local_only` · `remote_mirror` (= READ_ONLY_MIRROR:
только снимок и показ). Значение по умолчанию для любого поля без явного правила — `local_only` / `remote_mirror`, **никогда**
не `bidirectional`.

| Поле | Authority (по умолчанию) | Local → remote | Remote → local | Потери / ошибки |
|---|---|---|---|---|
| `id`, `key` (`ARIS-12`) | SKH, никогда не отправляются как ключ | — | новый UUID и `PROJ-N` выдаёт WorkService | внешний code хранится в связи, в `Task.key` не попадает |
| `title` | bidirectional | `max_length` поля схемы; превышение → `validation_error(title_too_long)` | > 200 символов SKH → `mapping_required` | **никогда не обрезается** (T09) |
| `description` (Markdown) | bidirectional | конвертер подмножества Markdown → формат поля (`plain_text`, `rich_text_subset_v1`); неподдержанная конструкция → `loss_requires_decision` | обратный конвертер; неизвестная разметка → `loss_requires_decision`; > 20 000 → `mapping_required` | вложения, таблицы, неизвестные теги молча не удаляются |
| `status` | bidirectional | целевое состояние по `to_remote_target`; запись **только** действием workflow из **текущего** состояния в один шаг; нет прямого действия → `workflow_blocked` + маршрут для показа; `required_on_transition` — только из одобренных `remote_defaults` или ввода оператора | `from_remote`; неизвестное состояние (например `CANCELLED`) → `mapping_required`, **не `done`** | many-to-one (`QUEUED`, `BACKLOG` → `todo`): обратно неоднозначно. Если текущее удалённое состояние уже входит в прообраз, ничего не делать; иначе нужен явный `to_remote_preferred`, без него `mapping_required` (T08) |
| `priority` | bidirectional | `to_remote` | `from_remote`; неизвестное значение → `mapping_required` | many-to-one помечается в отчёте профиля как `roundtrip_loss` |
| `assignee` | **local_only по умолчанию** | только через `identity_map` (подтверждённые пары id) | только через `identity_map`; неизвестный пользователь → `mapping_required`; по имени не ищем; демо-исполнитель не назначается сам собой | демо-акторы никогда не сопоставляются с настоящими учётками (T04) |
| `due_date` (включительный дедлайн) | bidirectional | `date` ↔ `date`; удалённый `datetime` → дата в **часовом поясе проекта** по `date_policy` | то же; `datetime` без явной `date_policy` → `mapping_required` | дедлайн никогда не смешивается с планом Ганта (T10) |
| `start_date`, `end_exclusive` (план `[start, end)`, Пн–Пт) | **local_only по умолчанию**; можно включить `remote_to_skh` / `bidirectional` | удалённый `finish` (включительный) = последний рабочий день `[start, end)` | `end_exclusive` = следующий день после `finish` → канонизация WorkService. Если канонизация меняет интервал (выходные) → `loss_requires_decision`; нарушение FS или `date_locked` → `local_schedule_conflict` с превью, соседей не сдвигаем | off-by-one проверяется тестом на границах недели (T10, T17) |
| `parent_task_id` / декомпозиция | local_only | — | внешняя декомпозиция остаётся в снимке (`remote_mirror`) и не становится parent или FS (T11) | — |
| FS-зависимости | local_only | не экспортируются | не импортируются | — |
| ссылки на документы | local_only | никогда | — | — |
| `estimate`, `is_milestone`, `date_locked`, `sort_order` | local_only | — | — | — |
| архив / удаление | политика `archive_policy`, по умолчанию `flag_only` | локальный архив → связь `local_archived` + конфликт для оператора; **удалённо ничего не закрываем** | удалённый объект пропал (404 / нет в полном скане) → `external_missing`; перенесён в другой space → `remote_moved`; локально не архивируем | ничего разрушительного автоматически (T23) |
| неизвестные удалённые поля, sprint, closed_at | remote_mirror | никогда | в `tracker_remote_snapshots` (≤ 32 КБ) | — |

**Правило без частичного применения (v3 §7.2, пакет 04 п.5).** Если хоть одно поле inbound-снимка даёт `mapping_required` /
`loss_requires_decision`, событие целиком уходит в staging. Задача не меняется частично (решение владельца 9.4).

**`MappingProfile` (версионированный JSON, схема `skh.tracker.mapping/1`):**
`scope` (connection, space, unit_type), `fingerprints` (schema, workflow), `direction`, `fields{…}` (политика, удалённое имя,
enum-карты, формат, лимиты), `status{from_remote, to_remote_target, to_remote_preferred?, unknown: mapping_required, multi_step:
blocked}`, `identity_map`, `required_on_create` (источник каждого поля: `field:title`, `constant`, `default`),
`remote_defaults` (только поля, обязательные по проверенной схеме, с `approved_by` / `approved_at`), `required_on_transition`,
`date_policy`, `rich_text_policy`, `archive_policy`, `remote_mirror_fields`. `validate_profile(profile, schema, workflow)` даёт
отчёт: непокрытые обязательные поля, неизвестные enum, many-to-one и обратная неоднозначность, переходы без пути,
расхождение fingerprint. Профиль без зелёного отчёта не одобряется.

**Многошаговые переходы** (например `CREATED → FINISHED` через три действия) **не выполняются**. Конфликт `workflow_blocked`
показывает найденный маршрут (BFS по графу workflow) и что нужен ручной шаг (T06).

---

## 5. Контракт порта и движка (интерфейсы для A2)

```python
# app/tracker/port.py — порт возможностей, НЕ маршруты SberTrack. Асинхронный, как остальные сетевые адаптеры (httpx.AsyncClient).
class CapabilityState(StrEnum): supported, unsupported, unknown, requires_permission
@dataclass(frozen=True) class Capability: state; evidence: str | None; limits: Mapping[str, int | str]
@dataclass(frozen=True) class CapabilityDescriptor:            # create, update_fields, transition, get_task, scan_scope,
    capabilities: Mapping[str, Capability]                     # list_changes, pagination, cas, idempotency_key,
    schema_version: str | None; fingerprint: str               # find_by_operation_key, webhooks, list_users, link_tasks …
@dataclass(frozen=True) class RemoteTaskSnapshot:
    remote_task_id: str; remote_code: str | None; space_id: str; unit_type_id: str
    state: str; revision: str | None; updated_at: str | None   # updated_at НЕ считается монотонной ревизией
    fields: Mapping[str, JsonValue]                             # сырые значения, opaque
class TrackerPort(Protocol):
    async def capabilities(self) -> CapabilityDescriptor
    async def list_spaces(self) -> list[RemoteSpace]
    async def list_unit_types(self, space_id: str) -> list[RemoteUnitType]
    async def schema(self, space_id: str, unit_type_id: str) -> RemoteSchema          # поля, required_on_{create,update}, enum, лимиты, fingerprint
    async def workflow(self, space_id: str, unit_type_id: str) -> WorkflowDescriptor # состояния, действия from→to, required_fields, fingerprint
    async def list_changes(self, scope: RemoteScope, checkpoint: str | None) -> ChangePage   # только при capability supported
    async def scan_scope(self, scope: RemoteScope, cursor: str | None) -> ScanPage
    async def get_task(self, remote_task_id: str) -> RemoteTaskSnapshot
    async def create_task(self, command: RemoteCreateCommand, operation_key: str | None) -> RemoteTaskSnapshot
    async def update_fields(self, remote_task_id: str, patch: RemotePatch, expected_revision: str | None) -> RemoteTaskSnapshot
    async def transition(self, remote_task_id: str, action_code: str, arguments: Mapping[str, JsonValue],
                         expected_revision: str | None) -> RemoteTaskSnapshot
    async def find_by_operation_key(self, operation_key: str) -> RemoteTaskSnapshot | None  # Unsupported, если capability не supported
```

**Типизированные ошибки** (`TrackerError(code, retryable, retry_after, safe_detail)`): `auth_denied` (401 → подключение `paused_auth`,
без повторов), `permission_denied` (403 → конфликт), `schema_changed`, `workflow_blocked`, `validation_error`,
`version_conflict` (CAS → перечитать, пересчитать 3-way), `rate_limited` (429 → повтор после `retry_after`), `temporary_unavailable`
(5xx / таймаут не-CREATE → экспоненциальный backoff, максимум 6 попыток, затем `dead`), `not_found`, `remote_create_uncertain`
(никогда не повторяется сам), `unsupported`, `scope_violation`. Ошибки движка (`mapping_required`, `loss_requires_decision`,
`local_schedule_conflict`) — отдельный тип результата, а не исключения порта.

**Чистые функции `MappingEngine`** (`app/tracker/mapping.py`, без I/O):
`validate_profile` · `project_local(task_row, profile) → LocalProjection` · `project_remote(snapshot, profile) →
RemoteProjection | MappingIssues` · `diff3(last_common, local, remote) → {field: unchanged | local | remote | same | conflict}` (local
сравнивается в терминах SKH, remote — в сырых удалённых значениях, поэтому many-to-one не даёт ложных конфликтов) ·
`plan_outbound(...) → CreatePlan | PatchPlan(+TransitionStep) | Blocked | NoOp` · `plan_inbound(...) → TaskCreate | TaskUpdate | Staged |
NoOp` · `plan_transition(workflow, current, target) → Action | WorkflowBlocked(route)` · конвертеры текста и дат с отчётом о
потерях.

**Изменения существующего кода (минимальные, аддитивные):**

- `WorkService.__init__(…, observer: TaskWriteObserver | None = None)`. `_audit` при `entity_type == "task"` вызывает
  `observer.task_written(conn, TaskWriteEvent(principal, operation, task_id, project_id, correlation_id, at))`. Если `None`,
  поведение прежнее.
- `WorkPrincipal.integration: IntegrationActor | None = None`. Создаёт только `SyncWorker`; в HTTP-зависимостях
  (`api/work.py`) всегда `None`.
- `WorkAccessGate.allows`: первая ветка для `integration` разрешает только `{create_task, edit_task}`, не в `disabled` и не в
  `read_only`. `WorkService._project_for` / `_task_for`: для integration-принципала проверка `observer.authorize(conn,
  principal, project_id)` (активная привязка, разрешён inbound), иначе 404 как «чужой проект». Правила для людей **не
  меняются**.
- `Action.manage_tracker_sync` в `app/authz.py`; `Settings.tracker_sync: Literal["disabled", "fake"] = "disabled"`; правило в
  `security_violations` (fake + public exposure → отказ старта); `TaskSystemAdapter` получает соседа `TrackerSyncStatus` в
  `/api/integrations/status`: `name="task_tracker_sync"`, `state="disabled"` или `"mock"`, `target="mock"`, текст «Тестовый
  трекер (FAKE_ONLY) — реальный трекер не подключён». Состояние `connected` для фейка **недостижимо** по типам.

---

## 6. Фейковые трекеры (улучшено относительно `examples/`)

Фейки описывают **только удалённую систему**. Профиль сопоставления — конфигурация на стороне SKH. В примерах пакета они были
перемешаны в одном JSON, это исправлено. Оба фейка проходят **один общий контрактный набор тестов** порта, бизнес-логика
про них ничего не знает (T05: guard-тест ищет в `app/tracker/{engine,mapping,worker}.py` имена `ALPHA`, `QA-SPACE`, `fake_a`
и т.п. и падает, если находит).

| Свойство | «Тестовый трекер A» (`fake_a`) | «Тестовый трекер B» (`fake_b`) |
|---|---|---|
| Space / тип | `ALPHA` / `Task` | `QA-SPACE` / `ChangeRequest` + второй тип `Incident` без профиля (→ `mapping_required`, T04) |
| ID / код | числовая строка `502` / `ALPHA-502` | opaque `unit-7f1` / `QAX-9001` |
| Статусы | прямое изменение поля; `QUEUED`, `BACKLOG`, `ACTIVE`, `QA`, `CLOSED` (`QUEUED` и `BACKLOG` → `todo`, many-to-one) | только действия: `CREATED → EXECUTING → ACCEPTANCE → FINISHED`, `CANCELLED`; `approve` требует `resolution_code`; post-function ставит `closed_at` и **меняет `priority`** (T07) |
| Обязательные поля | `name` | `summary`, `unitType`, `service_component` (T03) |
| Описание | `plain_text` | `rich_text_subset_v1` (HTML-подмножество) |
| Даты | `deadline: date` | `deadline: datetime` со смещением, `planned_start` / `planned_finish` включительно (T10) |
| Пользователи | логины `u.alpha.*` | opaque `usr-*` (никогда не совпадают с демо-акторами SKH) |
| Иерархия | нет | `decomposition_parent` (T11) |
| CAS / ревизия | да (`rev-N`) | нет, `updated_at` не монотонен |
| Изменения | лента с курсором | только полный скан с пагинацией (страница 2) |
| Идемпотентность CREATE | нет | нет (`find_by_operation_key` = unsupported) |
| Версия схемы | фиксирована | тест-хук «поднять версию» → новый fingerprint (T19) |
| Инъекция сбоев | 401 / 403 / 429(`retry_after`) / 5xx / таймаут **после** записи — общий механизм обоих фейков | то же |

Хранилище фейков в тестах — в памяти. В режиме `TRACKER_SYNC=fake` для локальной демонстрации — отдельный файл
`workspace/fake_trackers.sqlite3`: это «другая система», в `work.sqlite3` его нет.

---

## 7. Сложные края (A1 п.5)

| Край | Поведение |
|---|---|
| Ответ на удалённый CREATE потерян (таймаут или падение после вызова) | Связь уже `create_pending` с `operation_key` → `needs_reconciliation`, outbox `blocked`, конфликт `remote_create_uncertain`. Второго CREATE нет. Если позже скан находит объект с нашим маркером корреляции — только при подтверждённой capability, у фейков её нет — оператор видит кандидата, но привязка всё равно явная (T14). |
| Повтор webhook / poll, падение воркера | Уникальный `event_identity` в inbox; checkpoint вместе с пачкой; обработка inbox идемпотентна (наблюдатель отмечает `applied` атомарно с задачей); `in_flight` после истечения аренды → `pending` (не CREATE) (T15). Webhook не реализуется: ни в одном фейке его нет, и в контракте он не подтверждён. |
| Мульти-тенант, права | Одно подключение = один tenant. Привязка явно разрешает space; объект из другого space → `scope_violation`, в inbox не попадает. 403 на объект → конфликт `permission_denied`, без повтора. Integration-принципал ограничен проектом привязки. |
| Изменение workflow или схемы | Fingerprint в capabilities и профиле. Расхождение → `paused_schema_changed`; outbox и inbox копятся, не теряются и не применяются старой логикой. Возобновление — dry-run, новая версия профиля, approve (T19). |
| Переходы с post-functions | После `transition` / `update_fields` всегда `get_task`. Изменения, которые сделал workflow, сравниваются с last-common как удалённые: локально не изменённое поле применяется inbound, изменённое локально → `field_conflict`. Наши значения не затирают побочные (T07, T13). |
| Разные форматы дат | `date_policy` профиля: часовой пояс проекта, включительность конца, точность. `datetime` без политики → `mapping_required`. Тесты на границе суток (`23:59+03:00`), DST-нейтральный пояс, конец недели (T10). |
| Поле есть только в одной системе | SKH-only → `local_only`, не отправляется. Remote-only → снимок, не пишется в WorkTask и не возвращается обратно. Обязательное удалённое поле без аналога → только `remote_defaults`, одобренные владельцем, иначе CREATE заблокирован (T03). |
| FS-зависимости | Не синхронизируются. Inbound-даты, нарушающие FS или `date_locked`, отклоняются самим WorkService (422) → `local_schedule_conflict` с превью; соседи не сдвигаются (T17). |
| Локальная правка во время outbound | Изменение — новая строка outbox. Воркер сливает подряд идущие `pending` одной задачи (берёт последнее состояние) и сравнивает с last-common. CAS WorkService на inbound даёт 409 → повтор с перечитыванием. |
| Группа задач (Гант, AI-план) | Удалённой мульти-задачной транзакции нет. Перед первой отправкой группа (`correlation_id`) **целиком** проходит валидацию маппинга; при ошибке ничего не отправляется. Сбой в середине (сеть) даёт видимый статус «опубликовано частично (3/5)» и повтор до завершения (решение владельца 9.5). |
| Проект SKH архивирован | Привязка `paused` (WorkService всё равно запретит запись); ничего не удаляется. |
| Удалённый тип задачи сменился | Снимок с типом без профиля → `mapping_required`. |

---

## 8. Принятые решения и альтернативы (шаблон 08 §4, ADR)

### 8.1 Точка захвата outbox

| Вариант | Оценка |
|---|---|
| **A. Наблюдатель из `WorkService._audit` (выбран)** | Одна строка в общем пути, принципал, `correlation_id` и происхождение известны; покрытие равно покрытию обязательного аудита и проверяется инвариантом. Минус: outbox зависит от дисциплины «каждая мутация задачи аудируется» — она уже инвариант M6 и закрепляется guard-тестом. |
| B. Явный вызов в каждом из 9 мест `insert/update_task` | Легко забыть в новом пути — именно то, от чего предостерегает v3. Отклонён. |
| C. SQLite-триггеры на `work_tasks` | Ловят всё, но не знают актора, корреляцию и origin, фильтр полей профиля пришлось бы писать на SQL, захватили бы и демо-сид. Противоречит правилу переносимости `migrations.py`. Отклонён. |
| D. Хук в HTTP-маршрутах / фронтенде | Прямо запрещён v3 §7.1. |
| E. Опрос `work_tasks.version` без outbox | Это не transactional outbox, теряется корреляция и происхождение. Отклонён. |

### 8.2 Хранилище

| Вариант | Оценка |
|---|---|
| **Всё аддитивно в `work.sqlite3` v5 (выбран)** | Атомарность outbox и inbound, один backup. Минус: старая версия приложения откажется работать с v5 → нужен `downgrade-tracker` (или restore). |
| Outbox в `work.sqlite3`, остальное в `tracker.sqlite3` | Inbound «задача + связь + inbox» разносится на две БД: дубль или ложный конфликт при падении. Отклонён. |
| Всё в отдельной БД | Запрещено v3 §9.4. |

### 8.3 Воркер

| Вариант | Оценка |
|---|---|
| **В процессе backend: asyncio-цикл (только при `TRACKER_SYNC=fake`, интервал из настроек) + кнопка «Синхронизировать сейчас» (выбран)** | Без нового контейнера и деплоя. Аренда в SQLite уже готова к нескольким процессам; БД и WorkService вызываются через `asyncio.to_thread`, чтобы не блокировать event loop на `busy_timeout`. |
| Отдельный сервис / контейнер | Больше поверхность развёртывания; имеет смысл в M11-B. Дизайн аренды это позволяет без переделки. |

### 8.4 Прочее

| Вопрос | Выбрано | Альтернатива | Почему |
|---|---|---|---|
| Inbound | WorkService + integration principal | прямой SQL; HTTP-loopback | SQL запрещён; loopback требует учётки и сети и ничего не добавляет |
| Модель согласования | 3-way по полям с last-common в двух терминах | LWW; повтор журнала операций | LWW запрещён; повтор журнала хрупок при many-to-one и post-functions |
| Хранить сырой удалённый снимок? | Да, ограниченный по размеру, только разрешённые поля, отдельно от WorkTask | полный raw; не хранить | полный raw — неограниченный объём и неизвестные данные; без снимка нет окна конфликтов и read-after-write |
| Ограничить статус workflow? | Да: одно действие из текущего состояния, иначе `workflow_blocked` | прямой PATCH; автоцепочка | запрещено v3 §5–6 |
| Нужен внешний сервис / worker? | Нет в M11-A (воркер в процессе) | отдельный контейнер | см. 8.3 |

### 8.5 Последствия

- **Проще:** любой новый путь записи задач, который аудируется, автоматически попадает в outbox. Реальный адаптер M11-B —
  ещё одна реализация `TrackerPort` + профиль, движок не меняется.
- **Сложнее:** откат кода требует `downgrade-tracker`. Гейт получает третий тип принципала, это нужно держать в
  security-ревью.
- **Пересмотреть в M11-B:** idempotency и поиск по корреляции у реального API, ленту изменений вместо скана, отдельный процесс
  воркера, политику 1:N / N:1 для space.

---

## 9. Решения, которые требуют владельца

| # | Вопрос | Моё предложение |
|---|---|---|
| 9.1 | Ввести узкий **integration principal** в гейт задач (только `create_task` / `edit_task`, только в проекте с активной привязкой и разрешённым inbound; правила для людей не меняются) и новое действие `manage_tracker_sync` (оператор в локальном режиме, admin проекта в командном). | Принять: без этого inbound нельзя провести через WorkService с верной атрибуцией в аудите. |
| 9.2 | Миграция **v5 в `work.sqlite3`** (только новые таблицы) + инструмент отката `downgrade-tracker`. | Принять. Альтернатива — только restore `.pre-v5` backup с потерей правок после обновления. |
| 9.3 | **Демо-стенд Hetzner:** при `WORK_PUBLIC_EXPOSURE=true` включение M11 запрещено на старте; фейк на стенде не показываем. | Принять для M11-A. Показ фейка на стенде — отдельное решение позже. |
| 9.4 | Inbound с **хотя бы одним** неотображаемым полем: событие целиком в `needs_mapping` (строго по v3) или применять отображаемые поля. | Строго, целиком. |
| 9.5 | **Группы** (Гант, AI-план): удалённо атомарности нет. Предварительно валидируем всю группу, отправляем по одной задаче, частичное состояние видно оператору. | Принять как известный компромисс. |
| 9.6 | Начальная синхронизация: существующие локальные задачи экспортируются только отмеченные; **демо-задачи по умолчанию исключены** (явная отметка возможна). | Принять. |
| 9.7 | Архив, удаление, пропажа, перенос: по умолчанию `flag_only` (ничего не закрываем и не архивируем автоматически ни с одной стороны). | Принять. |

Мои решения в рамках задания, их можно поправить:

- Исполнитель и плановые даты по умолчанию `local_only`. Включаются в профиле, для тестов есть профиль с `identity_map`.
- Фейки в режиме `fake` хранят состояние в `workspace/fake_trackers.sqlite3`.
- UI: вкладка «Внешний трекер» в настройках проекта (подключение, привязка, профиль, preview / apply, очередь, конфликты, связи) +
  метка «Тестовый трекер: QAX-9001» и статус синхронизации в карточке задачи.
- Порт асинхронный, как остальные сетевые адаптеры.

**Блокеры A1:** нет. Нерешённое о реальном SberTrack (endpoint, auth, ID, workflow, обязательные поля, webhooks,
idempotency, CAS, лента изменений, Jira-совместимость) остаётся `UNKNOWN` и переходит в опросник M11-B. В код ничего из этого
не зашивается.

---

## 10. План A2 и матрица доказательств T01–T24 (шаблон 08 §6)

### 10.1 Шаги A2 (каждый — свои тесты и коммит)

1. **Домен и движок:** `app/tracker/{port,models,errors,mapping,richtext,dates}.py` — типы, профиль, чистые функции.
2. **Фейки A/B:** `app/tracker/fakes/` + общий контрактный набор + инъекция сбоев.
3. **Хранилище:** миграция v5, `app/tracker/store.py`, `downgrade-tracker` в `app/tools/work_db.py`, тест backup → migrate → downgrade на
   копии.
4. **Шов WorkService:** наблюдатель, `IntegrationActor`, гейт, `Action.manage_tracker_sync`, guard-тест, инвариант «аудит = outbox».
5. **Движок синхронизации:** `app/tracker/{engine,worker,lease}.py` — outbound, inbound, read-after-write, сверка, повторы, пауза,
   журнал.
6. **Начальная синхронизация и версии профиля:** preview / apply, dry-run смены профиля, пауза по fingerprint.
7. **API и статус:** `app/api/tracker.py`, `/api/integrations/status`, настройки, `security_violations`, 503 при `disabled`.
8. **UI:** вкладка проекта, окно конфликтов, preview, метка в карточке; маркировка «Тестовый трекер» / `FAKE_ONLY`.
9. **Документация и отчёт:** этот ADR (статус ACCEPTED + факты), `API_CONTRACTS.md`, `WORK_MANAGEMENT.md`, runbook подключения и
   отката, опросник SberTrack, `docs/README.md`, матрица T01–T24 с результатами, Draft PR в `main` (без merge и deploy).

### 10.2 Матрица

«Сквозной» здесь — настоящий путь `WorkService` → `work.sqlite3` → `SyncWorker` → `MappingEngine` → фейк и обратно, без моков
движка. Проверка JSON-примеров к доказательствам **не относится**.

| ID | Тест (файл `backend/tests/tracker/…`) | Среда | Чем доказывается |
|---|---|---|---|
| T01 | `test_sync_e2e.py::test_outbound_create_fake_a` | fake_a | один объект с id фейка, одна строка связи, повторный tick ничего не создаёт |
| T02 | `…::test_inbound_create_fake_a` | fake_a | новый UUID и `ARIS-N` ≠ remote code; повтор того же снимка и падение до COMMIT не дают дубля |
| T03 | `…::test_fake_b_required_fields_block_create` | fake_b | без одобренного `service_component` CREATE не вызывается (счётчик вызовов фейка = 0), конфликт `validation_error` |
| T04 | `…::test_unknown_type_status_enum_user_staged` | fake_b | inbox `needs_mapping`, задача не создана и не изменена, `CANCELLED` ≠ `done`, исполнитель не назначен |
| T05 | `test_port_contract.py` (оба фейка) + `test_no_vendor_branches.py` | A + B | один оркестратор; guard по исходникам движка |
| T06 | `…::test_workflow_blocked_no_chain` | fake_b | `workflow_blocked` + маршрут; у фейка 0 переходов |
| T07 | `…::test_post_function_detected_not_overwritten` | fake_b | после `approve` новое `priority` приходит inbound, outbound его не затирает |
| T08 | `test_mapping.py::test_many_to_one_lossiness` | A + B | отчёт профиля `roundtrip_loss`; outbound `todo` при `BACKLOG` — no-op, при `ACTIVE` без `to_remote_preferred` — `mapping_required` |
| T09 | `test_mapping.py::test_title_and_rich_text_loss` | fake_b | 111 символов → блок, не обрезка; таблица Markdown → `loss_requires_decision` |
| T10 | `test_dates.py` + `…::test_dates_roundtrip` | A + B | граница суток, конец недели, дедлайн ≠ план, без сдвига на день |
| T11 | `…::test_decomposition_not_imported` | fake_b | `parent_task_id` и FS не изменились; значение лежит в снимке |
| T12 | `…::test_same_field_conflict` | A + B | `field_conflict` с last-common, local и remote; ни одна сторона не перезаписана |
| T13 | `…::test_different_fields_merge_after_raw` | fake_b | разные поля сливаются; при пересечении с post-function — конфликт |
| T14 | `…::test_create_ack_lost_no_second_create` | fake_b | после таймаута-после-записи у фейка ровно 1 объект, связь `needs_reconciliation`, повторные tick не создают второй |
| T15 | `…::test_replay_restart_no_echo` | A + B | повтор пачки, «падение» между шагами (инъекция), смена владельца аренды; нет эха и дублей, события не потеряны |
| T16 | `test_outbox_capture.py` | SKH | каждый путь §1.2 на привязанном проекте даёт ровно одну строку outbox на задачу; инвариант «аудит task = outbox»; откат по инъекции сбоя убирает обе записи; демо-сид не попадает в outbox |
| T17 | `…::test_inbound_dates_fs_locked_conflict` | fake_b | 422 WorkService → `local_schedule_conflict` с превью, даты соседей не изменились |
| T18 | `test_initial_sync.py` | A + B | без apply — 0 вызовов create у фейка и 0 новых задач; демо-задачи исключены по умолчанию |
| T19 | `…::test_schema_change_pauses_binding` | fake_b | `paused_schema_changed`, очередь сохранена, ничего не применено до нового профиля |
| T20 | существующие тесты M6/M7 без изменений + `test_disabled.py` | SKH | `make check` зелёный; при `disabled` нет наблюдателя, воркера, строк в таблицах v5; API 503 |
| T21 | `…::test_error_matrix` | A + B | 401 → `paused_auth`; 403 → конфликт; 429 → повтор после `retry_after`; 5xx → ограниченный backoff → `dead`; ни один не помечен успехом |
| T22 | `test_initial_sync.py::test_title_match_never_links` | A + B | одинаковое название → строка `create`, не `link_existing` |
| T23 | `…::test_archive_delete_move_missing_flag_only` | A + B | у фейка ничего не закрыто, локально ничего не архивировано; конфликты `local_archived` / `external_missing` / `remote_moved` |
| T24 | `test_tracker_api.py` + vitest `TrackerPanel.test.tsx` | SKH | статус `mock`, `FAKE_ONLY`, «Тестовый трекер»; слов «SberTrack подключён» и состояния `connected` нет; публичная экспозиция отказывает на старте |

Регрессии: `make check` (ruff, mypy strict, tsc, eslint, pytest, vitest), `make work-eval`; один прогон `make e2e` в конце этапа.
Ни один шаг не обращается к сети, SberTrack или Hetzner.

---

## 11. Финал A1 (шаблон 08 §7)

- **A1:** APPROVED владельцем 30.11.2026 (решения 9.1–9.7 и дополнительные требования 1–7, §12.2).
- **A2:** реализован в той же ветке, §12.
- **REAL API CONNECTED: NO** — банковской OpenAPI нет.
- **Ветка / SHA:** `feature/m11-tracker-sync-foundation`, коммит этого документа (локально, без push).

---

## 12. Реализация A2 (факты на 30.11.2026)

Статус до независимого аудита: **`FOUNDATION_READY / FAKE_E2E_PASS / REAL_API_NOT_CONNECTED`** (аудит — §12.11,
статус релиза — §12.12). Все T01–T24 проходят на двух
синтетических трекерах. Обращений к SberTrack, сети и демо-стенду нет. Слово «подключён» к реальному трекеру
не используется нигде.

### 12.1 Что построено (сверх описанного в §2–§6)

- `backend/app/tracker/`: `models`, `errors`, `port`, `profile`, `mapping`, `richtext` (чистые функции), `fakes/` (A и B,
  общий контрактный набор), `store`, `observer` (шов), `engine` (воркер), `service` (действия оператора), `module`
  (подключение в приложение). `backend/app/api/tracker.py`. Миграция v5: 13 таблиц. Против §3 добавлена
  `tracker_ignored_remote` — список удалённых задач, которые оператор не выбрал при первой синхронизации.
- Интерфейс: кнопка «Внешний трекер» на странице проекта (только для тех, кто может менять задачи) и метки в карточке
  задачи.

### 12.2 Дополнительные требования владельца к A2 и чем они доказаны

| # | Требование | Доказательство (`backend/tests/tracker/…`) |
|---|---|---|
| 1 | Нет эха; цепочка A ↔ SKH ↔ B сходится | `test_sync_e2e::test_owner_req1_a_skh_b_relay_converges_without_a_loop`, `test_review_fixes::test_relay_a_b_a_converges`, `test_outbox_capture::test_an_inbound_write_is_audited_once_never_echoes_and_relays_to_the_other_tracker` |
| 2 | Идемпотентность: потерянный ответ, повторная доставка, рестарт, истечение аренды, конкурирующие воркеры — без дублей | `test_sync_failures::test_t14_*` (2), `::test_owner_req2_lost_answer_after_a_successful_update_is_not_written_twice`, `::test_owner_req2_competing_workers_and_a_lease_takeover_never_duplicate`, `test_sync_e2e::test_t15_*`, `test_review_fixes::test_overlapping_ticks_*`, `::test_a_long_tick_renews_its_lease`, `::test_a_stale_worker_is_fenced_before_its_remote_write`, `::test_an_operation_key_match_in_another_space_is_never_recreated` |
| 3 | Конфликты без last-write-wins, обе версии, решение оператора | `test_sync_e2e::test_t12_*`, `test_conflict_resolution.py` (8 тестов: «оставить SKH» / «взять трекер» / «оставить как есть» / сверка создания / повтор / смена схемы / права) |
| 4 | Служебный пользователь только в разрешённых проектах; данные трекера не расширяют прав | `test_outbox_capture::test_the_integration_principal_is_narrow`, `::test_the_gate_admits_the_integration_principal_only_in_safe_modes` (5 режимов), `test_tracker_api::test_owner_req4_http_never_yields_the_integration_principal`, `test_review_fixes::test_a_conflict_of_one_binding_cannot_act_on_a_link_of_another`, `::test_viewers_and_strangers_see_no_raw_fields_or_foreign_bindings` |
| 5 | При `TRACKER_SYNC=disabled` стенд работает как раньше; блокируется только включение M11 на публичном стенде | `test_tracker_api::test_owner_req5_a_public_stand_starts_unchanged_while_m11_is_disabled`, `::test_owner_req5_enabling_m11_on_a_public_stand_is_refused`, `::test_t20_disabled_by_default_nothing_of_m11_runs` |
| 6 | Нет рекурсивного аудита и outbox; ошибка постановки в очередь откатывает исходную транзакцию; синхронизация прослеживаема | `test_outbox_capture::test_an_outbox_failure_rolls_the_task_change_back`, `::test_an_inbound_write_is_audited_once_*`, журнал `tracker_sync_events` (append-only, `test_storage::test_sync_event_log_is_append_only`), аудит с `actor_id = tracker:<connection>` |
| 7 | Первая синхронизация: только выбранные задачи, предпросмотр, подтверждение; без массового экспорта при включении | `test_initial_sync.py` (3 теста), `test_outbox_capture::test_pre_existing_and_demo_tasks_are_never_exported_implicitly`, `test_review_fixes::test_a_draft_binding_cannot_be_activated_around_the_preview`, `::test_a_preview_that_would_be_truncated_is_refused`, `::test_a_selected_import_survives_auto_import_off` |

### 12.3 Матрица T01–T24

Среда: настоящий `WorkService` и `work.sqlite3`, `SyncEngine`, синтетические трекеры в процессе. Сети нет, сам движок
не подменяется. Проверка JSON-примеров пакета к доказательствам не относится.

| ID | Тесты | Среда | Итог |
|---|---|---|---|
| T01 | `test_sync_e2e::test_t01_*`; `test_review_fixes::test_a_task_created_in_a_later_status_gets_its_transition` | A | PASS |
| T02 | `test_sync_e2e::test_t02_*` (в т.ч. повтор ленты с начала) | A | PASS |
| T03 | `test_sync_failures::test_t03_*`; `test_mapping::test_create_is_blocked_until_every_required_field_has_a_value` | B | PASS |
| T04 | `test_sync_e2e::test_t04_*`; `test_mapping::test_unknown_state_enum_and_user_are_issues_never_a_guess` | B | PASS |
| T05 | `test_port_contract.py` (оба трекера), `test_sync_failures::test_t05_no_vendor_branches_in_the_orchestrator` | A + B | PASS |
| T06 | `test_sync_e2e::test_t06_*`; `test_review_fixes::test_a_status_the_workflow_cannot_reach_at_create_is_flagged`; `test_mapping::test_no_direct_transition_*` | B | PASS |
| T07 | `test_sync_e2e::test_t07_*` | B | PASS |
| T08 | `test_sync_e2e::test_t08_*`; `test_mapping::test_profile_report_*`, `::test_many_to_one_*` | A | PASS |
| T09 | `test_sync_e2e::test_t09_t10_t11_*`; `test_mapping::test_a_title_over_*`, `::test_markdown_*`, `::test_plain_text_*`; `test_review_fixes::test_html_text_that_looks_like_markdown_*` | B | PASS |
| T10 | `test_sync_e2e::test_t09_t10_t11_*`; `test_mapping::test_deadline_*`, `::test_inclusive_remote_finish_*` | B | PASS |
| T11 | `test_sync_e2e::test_t09_t10_t11_*`; `test_mapping::test_a_profile_cannot_map_hierarchy_*`, `::test_remote_decomposition_*` | B | PASS |
| T12 | `test_sync_e2e::test_t12_*`; `test_conflict_resolution.py`; `test_review_fixes::test_returning_*`, `::test_a_tracker_without_revisions_*`, `::test_a_field_added_by_a_new_profile_version_*` | A + B | PASS |
| T13 | `test_sync_e2e::test_t13_*`, `::test_t07_*` (пересечение с post-function) | A + B | PASS |
| T14 | `test_sync_failures::test_t14_*` (2), `::test_owner_req2_competing_workers_*`; `test_review_fixes::test_an_operation_key_match_in_another_space_*`, `::test_link_remote_recomputes_the_baseline` | B, A | PASS |
| T15 | `test_sync_e2e::test_t15_*`, `::test_t02_*`; `test_review_fixes::test_a_tracker_without_revisions_*`, `::test_overlapping_ticks_*` | A + B | PASS |
| T16 | `test_group_preflight.py` (9, групповая проверка 9.5); `test_outbox_capture::test_every_local_write_path_captures_exactly_one_outbox_row` (ручное создание, PATCH, Гант, архив и восстановление); `test_tracker_api::test_t16_*` (HTTP: карточка «Создать задачу», Kanban PATCH, «AI план», набор изменений M7, повтор без дублей); `test_review_fixes::test_an_edit_while_the_create_is_still_queued_*` | SKH | PASS |
| T17 | `test_sync_failures::test_t17_*` (FS и `date_locked`) | B | PASS |
| T18 | `test_initial_sync.py`; `test_outbox_capture::test_pre_existing_and_demo_*`; `test_review_fixes::test_a_draft_binding_*`, `::test_a_preview_that_would_be_truncated_*` | A + B | PASS |
| T19 | `test_sync_failures::test_t19_*`; `test_conflict_resolution::test_a_schema_change_resumes_only_through_a_new_approved_profile_version` | B | PASS |
| T20 | `test_outbox_capture::test_without_tracker_sync_*`, `test_tracker_api::test_t20_*`; полный регресс: `make check` | SKH | PASS |
| T21 | `test_sync_failures::test_t21_*` (429, 403, 5xx → dead letter, 401 → пауза); `test_port_contract::test_faults_*` | A | PASS |
| T22 | `test_initial_sync::test_t18_*` (совпавшее название — только подсказка); `::test_an_explicit_pair_*` | A | PASS |
| T23 | `test_sync_failures::test_t23_*`; `test_review_fixes::test_a_move_seen_in_a_change_feed_is_flagged`, `::test_a_task_moved_into_another_bound_space_*` | A + B | PASS |
| T24 | `test_tracker_api::test_t24_*`; `frontend/src/__tests__/trackerPanel.test.tsx` (7); браузер: `frontend/e2e/tracker.spec.ts` (4) | SKH | PASS |

### 12.4 Независимое ревью внутри этапа и почему скрипты ревьюера теперь падают

Ревью backend со свежим контекстом нашло 16 дефектов: 15 подтверждены запуском, 1 — чтением. Главные: молчаливое
расхождение данных, возможный второй CREATE, обход первой синхронизации, действия над связью чужой привязки, сырые
поля трекера у роли «просмотр».

**Почему исходные скрипты ревьюера теперь падают.** Каждый из них утверждал ДЕФЕКТНОЕ поведение. Например:
`assert remote["state"] == "QUEUED" and fake.calls["transition"] == 0 and world.conflicts() == []` — задача создана
«в работе», а переход не выполнен. После исправления утверждение ложно, поэтому тест падает. Это и есть
доказательство, что дефект устранён. Из 17 скриптов 14 теперь падают. Остальные 3 ничего не утверждали (только
печатали состояние), их сценарии покрыты нашими тестами. Скрипты в репозиторий не входят.

**Положительные регрессионные тесты** (утверждают правильное поведение): `backend/tests/tracker/test_review_fixes.py` —
24 теста. 22 прошли путь RED → GREEN, 2 были зелёными сразу и оставлены как регрессия. Результат на итоговом дереве —
§12.10.

### 12.5 Принятые решения: что проверено на тестовых трекерах и что остаётся политикой для SberTrack

| Решение | Как работает в M11-A (проверено на тестовых трекерах) | Будущая политика для SberTrack (M11-B, требует подтверждения) |
|---|---|---|
| Независимые id SKH и трекера | `ARIS-12` и внешний id/code хранятся отдельно; ключ SKH не копируется | Стабильность id при переносе между space, формат кода и URL — `UNKNOWN` до OpenAPI |
| Несколько привязок | Проект можно явно привязать к нескольким подключениям; цепочка A ↔ SKH ↔ B сходится, связи разделены по привязкам | Нужна ли такая схема в банке, решает владелец; по умолчанию одна привязка на проект |
| Консервативная первая синхронизация | Только явно выбранные строки после предпросмотра; невыбранные удалённые задачи игнорируются; демо-задачи не выбираются заранее | Фильтры области, кто разрешает массовое создание — из опросника M11-B |
| Ограниченный снимок полей | Хранятся только удалённые поля, на которые ссылаются одобренные профили (≤ 32 КБ) | Какие поля трекера можно хранить вообще — по требованиям безопасности банка |
| Сверка после неопределённого CREATE | Второго CREATE нет; поиск по ключу операции — только при подтверждённой возможности (у фейков выключено по умолчанию, в тестах включается); иначе решает оператор; импорт этой привязки ждёт сверки | Есть ли у установки идемпотентный CREATE или поиск по полю корреляции — `UNKNOWN` |
| Групповая проверка (9.5) | Группа проверяется целиком до первой записи: §12.7 | Транзакций между задачами у трекера нет; поведение при частичном сбое показывается оператору |
| JSON-хранилище тестовых трекеров | Состояние фейка — JSON-файл на подключение в `TRACKER_FAKE_STATE_DIR`, вне `work.sqlite3` | Неприменимо: реальный трекер хранит данные сам |

Прочие решения исполнителя: опрашиваются все типы задач пространства, чтобы несопоставленные попадали в staging;
автоэкспорт — только задач, созданных после включения привязки.

### 12.6 Известные остаточные риски

1. **Нет атомарности между задачами.** Группа уходит по одной задаче. Сетевой сбой посреди отправки оставляет её
   частичной, но с явным прогрессом «отправлено N из M» и безопасным продолжением; распределённой транзакции нет.
2. **Трекер без CAS.** Если воркер «засыпает» между проверкой аренды перед удалённой записью и самой отправкой (или сам
   удалённый вызов длится дольше срока аренды, 60 с), его устаревшая запись может дойти после записи нового владельца. Тогда трекер получает старое значение, а следующий
   опрос вернёт его и в SKH как удалённое изменение: свежая правка в SKH будет потеряна без конфликта (аудит, D8). С CAS
   (трекер A) такую запись отклонит условие ревизии. Для установки без CAS это ограничение нужно принять явно или
   требовать CAS (вопрос в `docs/M11_SBERTRACK_DISCOVERY.md`).
3. **Полный скан.** Удаление и перенос обнаруживаются, только если весь скан прошёл за один такт (≤ 200 страниц).
4. **Идентификатор задачи.** Считается уникальным в пределах подключения (для SberTrack — `UNKNOWN`).
5. **Откат стенда.** Миграция v5 применяется и при `TRACKER_SYNC=disabled`; откат на версию до M11 требует
   `downgrade-tracker` (проверено, §12.9).
6. **Строка статуса.** В `/api/integrations/status` появилась строка `task_tracker_sync` (при выключенной синхронизации —
   `disabled`).
7. **Один процесс.** Воркер работает в процессе backend; работа нескольких процессов с арендой нагрузочно не
   проверялась.
8. **Пробелы интерфейса.** Нет ввода пар `link_existing` (есть в API) и экрана истории синхронизации (есть в API).
9. **Командный режим.** Подключения создаёт только локальный оператор: глобальной роли администратора нет.
10. **Шаг статуса после создания — на следующем такте.** Задача, созданная сразу не в начальном статусе, уходит в
    трекер в начальном состоянии, а переход (или элемент о его невозможности) — следующим тактом воркера или повторным
    «Синхронизировать сейчас». Это цена исправления P1: шаг идёт обычным путём с повтором и отказом.

### 12.7 Групповая проверка (решение 9.5)

- **Группа.** Операция, которая в одной транзакции меняет несколько задач под явной корреляцией: применение Ганта
  (`preview_id`), «AI план» и набор изменений M7 (`proposal_id`), экспорт при первой синхронизации (`preview_id`).
  WorkService отмечает такое событие флагом `grouped`, в outbox пишется `group_key`, группа — это две и более задачи.
  Одиночные правки групп не образуют.
- **Единица.** Пересекающиеся группы (задача входит в две и более) проверяются и отправляются как одна единица, по
  цепочке общих участников. Один провалившийся участник держит их все.
- **Проверка до первой записи.** Для каждого участника проверяются:
  - одобренный профиль и тип задачи;
  - обязательные поля, длины и потери при преобразовании;
  - достижимость статуса одним действием workflow;
  - состояние связи и открытые конфликты;
  - для связанных задач — текущее состояние в трекере (только чтение) и трёхсторонняя сверка.
- **Если хоть один участник не прошёл:**
  - в трекер не уходит ни одной записи;
  - все ожидающие строки всех участников (и их последующие правки) задерживаются с кодом `group_preflight_failed`;
  - успешными никто не помечается;
  - для провалившегося участника открывается конфликт с кодом причины, `group` и `group_size`.
- **Если группа прошла:**
  - запись идёт по одной задаче;
  - на первой неудачной записи отправка останавливается;
  - после окончательного отказа трекера по участнику единица ждёт решения человека, даже если другие участники
    правятся;
  - на время паузы перед повтором и до сверки неопределённого CREATE единица ждёт;
  - пауза привязки посреди такта ничего не отправляет.
  Прогресс «отправлено / всего» есть в `/api/tracker/status` (`connections[].groups`) и в интерфейсе.
- **Решения человека по участнику.** Каждое решение действует только на свой элемент: на его отклонённые строки
  outbox (id хранятся в элементе) и на его поля, но не на другие элементы той же задачи.
  - «Повторить» — участник проверяется снова вместе с единицей.
  - «Оставить как есть» по задаче, которая ещё не создана в трекере, — она исключается из группы, остальные
    проверяются снова. Её создание ждёт вне группы и уходит отдельно после следующей правки задачи.
  - «Оставить как есть» по связанной задаче — она остаётся в группе (её групповое изменение никогда не уходит
    отдельно), а поля этого элемента принимаются как есть: повторной отправки нет, пока одна из сторон не изменится.
  - «Отвязать» исключает участника.
  - Отклонённые трекером строки участника держат его в единице и тогда, когда его правят снова.
- **Правки при выключенной синхронизации.** Задача, чья версия ушла вперёд без ожидающих строк, сравнивается с последним
  общим состоянием и отправляется. Это не касается задач, удержанных в группе.
- **Без распределённой транзакции.** Сетевой сбой может оставить единицу частичной; это видно оператору.
- **Тесты.** `test_group_preflight.py` (9) и `test_audit_fixes.py` (D1, D6, D7, N1, N3 и др.).

### 12.8 Браузерный E2E

`frontend/e2e/tracker.spec.ts`, проект Playwright `tracker`:
`E2E_SKIP_GITLAB_STACK=1 E2E_TRACKER=1 npx playwright test --project=tracker`. Стенд офлайн
(`frontend/e2e/tracker-stack.sh`): backend с `TRACKER_SYNC=fake` на 127.0.0.1:8013, Vite на :5177, всё состояние — в
`workspace/e2e-tracker`. Ни реального трекера, ни общего демо-стенда.

Результат: **4 passed, 0 failed, 0 skipped**:
- подключение тестового трекера, привязка, синтетический профиль, предпросмотр без заранее выбранных строк,
  подтверждение одной задачи, статус и метка в карточке;
- ошибка маппинга видна как конфликт и после исправления уходит через «Повторить»;
- блок процесса трекера виден и закрывается «Оставить как есть». После исправления P1 (§12.11) шаг статуса
  после создания — отдельная строка outbox, поэтому блок появляется на следующем такте: тест вызывает «Синхронизировать
  сейчас» дважды. Движок для этого не менялся;
- через публичный шлюз панель не предлагается, API оператора отвечает 403.

### 12.9 Проверка миграции и отката

Скрипт `reports/m11-tracker-sync/rollback_check.py`, лог — `reports/m11-tracker-sync/rollback_check.log`. Одноразовая
копия, предыдущая ревизия `main` `1780a5c` в отдельном worktree. Результат **PASS**:
- предыдущая ревизия создаёт базу v4 (34 задачи);
- M11 обновляет её до v5, а резервная копия `.pre-v5` — валидная v4;
- тестовая синхронизация создаёт строки outbox, связи, события;
- предыдущая ревизия отказывается открывать v5 («newer than this application»);
- `downgrade-tracker` возвращает v4;
- предыдущая ревизия стартует на откаченном файле: все строки «Работы» совпадают по хешу с состоянием под v5
  (включая задачу, созданную при включённой синхронизации), новая задача создаётся, таблиц M11 не осталось.

На живом демо-стенде откат не выполнялся.

### 12.10 Итоговая проверка (дерево после аудита, код `67ac96d`)

| Проверка | Результат |
|---|---|
| `backend/tests/tracker` + `test_e2e_stack_isolation.py` | **155 passed** (из них `test_audit_fixes.py` 28, `test_group_preflight.py` 9, `test_review_fixes.py` 24) |
| `make check` (ruff, ruff format 371 файл, mypy strict 202 файла, tsc, eslint, pytest, vitest) | exit 0; pytest **2444 passed, 6 skipped**; vitest **859 passed** (79 файлов) |
| 6 пропусков pytest | живые тесты по флагу `SKH_LIVE_TESTS=1`: 4 в `tests/live/test_claude_cli_live.py`, 2 в `tests/live/test_live_readonly.py`; к M11 не относятся |
| `make work-eval` | 17/17 PASS, отчёт не изменился |
| Playwright `tracker` | первый прогон: 3 passed, 1 failed (блок процесса — см. §12.8); после правки теста: **4 passed, 0 failed, 0 skipped** |
| Миграция v4 → v5, `downgrade-tracker`, запуск предыдущей ревизии `1780a5c` | **PASS** (`reports/m11-tracker-sync/rollback_check.log`) |

### 12.11 Независимый аудит

**Раунд 1 (отдельный агент без контекста реализации, свои пробы):** вердикт **AUDIT_FAIL**. Найдено 4 важных дефекта,
все подтверждены пробами:
- D1 — пересекающиеся группы нарушали «ноль записей»;
- D2 — отклонённая и закрытая «оставить как есть» строка скрывала возврат к прежнему значению;
- D3 — «Повторить» в одном проекте помечало связь другого проекта как перенесённую;
- D4 — конфликт разрешался по устаревшим значениям.

Мелкие: D5–D13. Области «атомарность outbox/inbox», «идемпотентность после неопределённых записей», «откат» и
«публичный стенд» получили PASS.

**Исправления** — коммит `57d77f5`, тесты `backend/tests/tracker/test_audit_fixes.py` (13: 12 RED → GREEN, тест D12
усилен):
- D1: пересекающиеся группы проверяются и отправляются как одна единица;
- D2: «ожидающими» считаются только строки, которые ещё будут отправлены;
- D3: перенос помечается только при выходе задачи из пространства связи, повтор читает только свою привязку;
- D4: решение принимается только по показанным значениям, иначе 409 `stale_conflict` и обновлённые значения;
- D5: вытеснение событий — в пределах привязки;
- D6: окончательный отказ участника задерживает остальных до решения;
- D7: решение по участнику освобождает его группы;
- D9: правки при выключенной синхронизации обнаруживаются по версии и отправляются;
- D10: счётчики статуса — только по своим проектам;
- D11: корреляция в событиях отправки;
- D12: `downgrade-tracker` сообщает, что удаляет;
- D13: пауза посреди такта не превращает входящие события в «мёртвые».

D8 (трекер без CAS) остаётся риском, §12.6 п. 2.

**Раунд 2 (тот же независимый агент, повторный прогон всех проб и новые пробы):** вердикт **AUDIT_FAIL**.
- Из 13 дефектов исправлены 11, D6 — частично, описание D8 признано точным.
- Новый важный дефект N1: «Оставить как есть» по постороннему конфликту связанного участника вместе с проверкой
  расхождений отправлял его групповое изменение отдельно.
- Мелкие N2–N6: N2 — «как есть» не держался для устойчивого отказа; N3 — правка оставшегося участника обходила
  удержание после отказа; N4 — гонка между проверкой свежести и решением; N5 — устаревший `remote_as_local`; N6 —
  устаревший §12.7.

**Исправления раунда 2** — тесты `test_audit_fixes.py::test_n1_*`, `::test_n2_*`, `::test_n3_*`, `::test_n4_n5_*` (4,
RED → GREEN):
- связанный участник при «как есть» остаётся в группе, отклонённые поля принимаются, версия считается
  синхронизированной;
- отказ любого участника держит единицу;
- локальное значение перепроверяется внутри транзакции решения;
- `remote_as_local` пересчитывается;
- §12.7 обновлён.

**Раунд 3:** вердикт **AUDIT_FAIL**.
- Все D1–D13 и N1–N6 закрыты; D8 — принятый риск, описание точное.
- Новый важный дефект M1: «Оставить как есть» по одному элементу задачи принимало и закрывало отказ другого её
  элемента, и последующее «Повторить» ничего не отправляло.
- Мелкие: M2 — исключённая несозданная задача больше никогда не экспортировалась; M3 — связанный участник с отказом
  после правки уходил отдельно.

**Исправления раунда 3** — тесты `test_audit_fixes.py::test_m1_*`, `::test_m2_*`, `::test_m3_*` (3, RED → GREEN):
- решение действует только на строки и поля своего элемента;
- исключённое создание уходит отдельно после следующей правки задачи;
- отклонённые строки держат участника в единице.

**Раунд 4:** вердикт **AUDIT_FAIL**.
- Все дефекты раундов 1–3 закрыты; D8 — принятый риск.
- Важный дефект P1: если шаг статуса сразу после создания падал, такт обрывался. При окончательном отказе статус
  оставался несинхронизированным без элемента для оператора.
- Важный дефект P2: «Оставить как есть» по `dead_letter` связанного участника не освобождало единицу, и остальные
  участники больше не отправлялись.
- Мелкие: P3 — то же зависание для элемента старого формата без `outbox_ids`; P4 — элемент групповой проверки не
  закрывался сам после исправления участника.

**Исправления раунда 4** — тесты `test_audit_fixes.py::test_p1_*` (2 варианта), `::test_p2_p3_*` (2 варианта),
`::test_p4_*` (5, RED → GREEN):
- P1: шаг статуса после создания — отдельная строка outbox. Её повторяет, отклоняет или переводит в `dead_letter`
  обычный путь обновления, такт не обрывается;
- P2: `dead_letter` хранит задачу и `outbox_ids`, поэтому решение по нему действует на свои строки и освобождает
  единицу;
- P3: элемент без `outbox_ids` действует на свою строку `source_outbox_id`;
- P4: групповая проверка перепроверяет собственные прежние элементы единицы, а не останавливается на них. Когда
  единица проходит, такие элементы закрываются с `resolved_by = system:tracker-sync`.

**Раунд 5:** вердикт **AUDIT_FAIL**.
- P1 и P3 закрыты, P2 и P4 — частично; регрессий в D1–D13, N1–N6, M1–M3 нет.
- Важный дефект R1: единица, прошедшая проверку на одном подключении, закрывала элемент групповой проверки той же
  задачи на другом подключении. Ключ группы общий для всех подключений проекта. В итоге единица второго трекера
  молча стояла, а запись «решено» была ложной.
- Важный дефект R2: если чтение из трекера при групповой проверке исчерпывало попытки, открывался один `dead_letter`
  на первого участника без связи. «Повторить» возвращало в очередь только его строки, «Оставить как есть» не
  закрывало ни одной, и единица стояла.
- Замечание: запасной вариант P3 берёт только `source_outbox_id`. Это касается лишь баз этой ветки, созданных до
  `081c821`.

**Исправления раунда 5** — тесты `test_audit_fixes.py::test_r1_*`, `::test_r2_*` (3, RED → GREEN):
- R1: прошедшая единица закрывает элементы проверки только своего подключения;
- R2: исчерпанные попытки открывают отдельный `dead_letter` на каждого участника, со своей связью и своими
  `outbox_ids`, поэтому каждое решение действует на своего участника.

**Раунд 6:** вердикт **AUDIT_PASS_WITH_NOTES**.
- R1 и R2 исправлены; регрессий в D1–D13, N1–N6, M1–M3, P1–P4 нет; новых дефектов не найдено.
- Открытых критических и важных дефектов нет.
- Замечания, не дефекты:
  1. D8 — трекер без CAS, принятый риск (§12.6 п. 2);
  2. запасной вариант P3 берёт только `source_outbox_id`; касается лишь баз ветки до `081c821`;
  3. правка участника в окне между проверкой и записью даёт частичную единицу, видимую в прогрессе и элементе;
  4. значения элемента групповой проверки устаревают, если трекер откатил своё значение; при решении они
     обновляются через 409;
  5. «Оставить как есть» по связанной задаче — принятое расхождение до следующего изменения любой стороны;
  6. браузерный E2E аудитор не запускал, проверял API.
- Вердикт по областям: «групповая проверка», «конкурирующие воркеры», «сохранение конфликтов» — PASS_WITH_NOTES,
  остальные семь — PASS.

После аудита изменён только `frontend/e2e/tracker.spec.ts` (вторая синхронизация, §12.8); код приложения тот же,
что проверил аудитор (`67ac96d`).

### 12.12 Статус релиза M11-A

Владелец принял результат независимого аудита и разрешил слияние. PR #15 переведён из Draft и слит в `main` 30.11.2026
обычным merge commit `4996ef6` (родители `1780a5c` и `dd04ac5`).
- Перед слиянием проверено:
  - `main` не двигалась с `1780a5c`, конфликтов нет;
  - после проверенного аудитом кода `67ac96d` менялись только документы, отчёты и `frontend/e2e/tracker.spec.ts`;
  - обязательных проверок GitHub в репозитории нет: CI-воркфлоу не настроены, защиты `main` нет.
- Дерево merge commit совпадает с `dd04ac5`, на котором выполнена итоговая проверка §12.10.

**Статус:** `M11_A_MERGED` · `FOUNDATION_READY` · `FAKE_E2E_PASS` · `AUDIT_PASS_WITH_NOTES` · `REAL_API_NOT_CONNECTED`.

Вердикт аудита остаётся `AUDIT_PASS_WITH_NOTES`. Шесть замечаний финального раунда — §12.11 (раунд 6), остаточные
риски — §12.6.

**Не сделано по решению владельца:**
- деплоя на Hetzner не было;
- `TRACKER_SYNC` нигде не включён (по умолчанию `disabled`);
- миграция v5 к действующему стенду не применялась.

Стенд обновится до v5 при первом развёртывании любой ревизии после `4996ef6`. Откат на версию до M11 после этого —
только через `downgrade-tracker` (§12.6 п. 5, §12.9).

**Ограничения, которые переходят в M11-B** (M11-B не начат):
- нет реального адаптера, URL, способа авторизации, идентификаторов статусов, обязательных полей и webhooks.
  Все пункты опросника `docs/M11_SBERTRACK_DISCOVERY.md` — `UNKNOWN`. Адаптер — только по подтверждённой OpenAPI
  конкретной установки;
- для трекера без CAS нужно явно принять окно устаревшей записи или потребовать CAS (D8, §12.6 п. 2);
- полный скан замечает удаление и перенос, только если прошёл за один такт;
- шаг статуса после создания уходит на следующем такте;
- нагрузочно не проверены несколько процессов воркера; нет глобальной роли администратора для командного режима;
- в интерфейсе нет ввода пар `link_existing` и экрана истории (в API есть);
- нет атомарности между задачами группы.

## 13. M11-A4: синхронизация как опциональный модуль

Решение и обоснование — `docs/ADR_M11_OPTIONAL_TRACKER_EXTENSION.md`, руководство — `docs/OPTIONAL_MODULES.md`.

- **Код.** `backend/app/tracker/` перенесён в пакет `skh-tracker-sync` (`backend/extensions/tracker_sync/skh_tracker_sync/`).
  - `app/api/tracker.py` стал `skh_tracker_sync/api.py`.
  - Синтетические трекеры лежат в `skh_tracker_sync/adapters/fake_a.py` и `fake_b.py`.
  - Тесты перенесены в `backend/extensions/tracker_sync/tests/`.
  - Логика синхронизации не менялась: менялись только пути импорта и получение runtime модуля от хоста расширений.
    Механизмы §2–§12 — outbox, inbox, групповая проверка, конфликты, служебный пользователь — остались прежними.
- **Хранилище.** Миграция v5 из §3 — историческая. Ядро хранит её неизменной только для проверки, а модуль ведёт свою
  историю (`work_extension_schema`, компонент `tracker_sync`).
  - v1 модуля совпадает с v5 байт в байт.
  - На базе M11-A v5 принимается без DDL.
  - Новая база без включённого модуля таблиц трекера не получает.
- **Откат** (§12.9) дополнен: `downgrade-tracker` работает и для баз, созданных модулем; для отката на M11-A есть
  `mark-legacy-v5`. Проверка — `reports/m11-optional-extension/rollback_check.py`.
