# Исправления M8 «Массовый импорт» — этап 2, агент B (onboarding)

**Ветка:** `rem/b-onboarding` от `576a483` (этап 1 `798f02b` + стабилизация GitLab `8a63517`). **Дата:** 29.11.2026.
**Аудит:** `skh-m8-m10-independent-audit` (`04_DEFECTS.md`, `07_SECURITY_PERFORMANCE_REGRESSION.md`) — папка не
менялась, пробы запускались в зеркалах `make_replay.sh` (B-1 … B-3). Не делалось: слияние, push, развёртывание.
Черновики по-прежнему только черновики: ничего не становится `approved`, ничего не сливается само.

## 1. Итог по дефектам

| DEF | Статус | Причина (кратко) | Исправление | Тесты |
|---|---|---|---|---|
| 02 | Уже исправлен (823bdef) | Лимит имени 255 против 200 | — проверено | пробы `test_defect_long_basename_…`, `hostile[P15]` проходят |
| 03 | Уже исправлен (823bdef) | Нет блокировки пакета в отмене/правке | — проверено | пробы `test_defect_cancel_during_confirm_*` проходят |
| 04 | Уже исправлен (823bdef) | Лимит владельца 300 против 100 | — проверено | проба `test_defect_owner_over_100_chars_…` проходит |
| 05 | Уже исправлен + усилен | Цитаты гипотез в анализе (этап 1); текст оставался в свободных страницах файла БД | `PRAGMA secure_delete = ON` | `test_def05_no_staged_quote_survives_in_any_table_or_in_the_file[cancel/expire]` — все таблицы и сырые байты файла |
| 07 | Исправлен | Сжатие проверялось только > 1 МиБ; DOCX по лимитам вложений; весь разбор в цикле событий | Сжатие каждой записи > 64 КиБ и архива целиком; число записей до разбора каталога; бюджет всех архивов до распаковки; DOCX по частям; `WorkerPool` (потоки), срок на файл, `503 onboarding_busy` | `test_def07_*` (11) в `test_onboarding_resources.py` |
| 08 | Исправлен | Текст хранился ~5 раз, квот нет, закрытые строки вечны | Текст один раз, окно предпросмотра; `staged_bytes` + квоты в транзакции; удаление закрытых пакетов; миграция | `test_def08_*` (7) |
| 09 | Исправлен | Совпадение по тексту искалось только внутри пакета | Тело файла без YAML сверяется с открытыми черновиками автора (`open_draft`) и документами базы (`existing_content`) | `test_def09_*` (4) в `test_onboarding_lifecycle.py` |
| 37 | Исправлен | ID сравнивались с учётом регистра | Ключ — `lower()` в пакете, против черновиков, в плане | `test_def37_*` (2) |
| 38 | Исправлен | NUL искался в первых 8 КиБ | NUL где угодно → `binary_content`; прочие C0 удаляются с `control_characters_removed` | `test_def38_*` (2) |
| 39 | Исправлен | Сбой посреди подтверждения уходил в общий обработчик | `503 storage_busy` / `500 confirm_interrupted` с «создано N из M», `created/pending/created_item_ids`; результат не сохраняется — повтор долечивает | `test_def39_*` (3) |
| 40 | Исправлен | PATCH возвращал точную копию в импорт | `422 item_duplicate` в PATCH, блок в плане | `test_def40_*` (2) |
| 14 (backend) | Исправлен | Санитайзер молчал | Предупреждение `risky_markup` по всему тексту + `ItemSummary.risky_markup` | `test_def14_*` (2) |
| 15 (backend) | Исправлен | Байты упавших файлов не хранились | `raw` только для исправимых ошибок, `retryable`, `POST …/reparse` | `test_def15_*` (4) |

## 2. Замеры (in-process, синтетика, `scratchpad/probe/probe.py`)

Самый долгий простой цикла событий (задержка 10-мс сна) и рост БД на мегабайт текста:

| Сценарий | Простой цикла до → после | Худший ping health до → после | Рост БД / МБ до → после |
|---|---|---|---|
| 480 КБ Markdown (ID, WikiLinks) | 0,35 → 0,03 с | 0,02 → 0,16 с | 3,49 → 1,27 |
| ZIP 150 × 20 КБ | 1,59 → 0,04 с | 0,60 → 0,18 с | 4,58 → 2,58 |
| ZIP 10 × 400 КБ (обычный текст) | 1,62 → 0,04 с | 1,63 → 0,21 с | 3,52 → 1,30 |
| DOCX 400 абзацев | 0,12 → 0,01 с | 0,00 → 0,05 с | 6,98 → 2,70 (на МБ файла) |

Ping health ~0,2 с — общий GIL с рабочим потоком (раньше запрос ждал конца разбора; в первой строке он не попадал
на разбор вовсе). Время загрузки почти прежнее (150 файлов 2,26 → 2,33 с, 10 × 400 КБ 3,14 → 3,66 с). Проба
аудита «цикл событий» (`< 1,0 с`): 3,22 с → 0,03 с (её файлы теперь отклоняются по степени сжатия; реальную
разгрузку цикла показывают строки выше и `test_def07_a_heavy_upload_does_not_stall_other_requests`).

Команды: `make_replay.sh B-N … && ./run_audit_tests.sh audit_tests/m8 -rfEX`; замер
`.venv/bin/python -I scratchpad/probe/probe.py backend out.json` (вне репозитория).

## 3. Пробы аудита `audit_tests/m8` (172)

| Прогон | Результат |
|---|---|
| B-1, база `576a483` | 2 падают: DEF-37 (`test_defect_case_variant_ids…`), DEF-07 (`test_defect_heavy_upload_blocks_the_event_loop`) |
| B-3, итог | 1 падает: `test_staging_db_amplification_and_no_quota` — **ожидаемо**: её архив 39 КБ → 8 МБ (203:1) — ровно случай DEF-07(a), теперь `413 archive_ratio_exceeded`. DEF-08 измерен новым тестом проекта на тексте с обычной степенью сжатия (`test_def08_the_staged_text_is_stored_once`) |

Пробы, проверяющие задуманное поведение (сбой инфраструктуры → 500/503 и повтор с тем же ключом долечивает:
`test_partial_failure_mid_confirm_then_retry`, `test_real_sqlite_lock_during_confirm`,
`test_partial_db_lock_message_says_nothing_saved`), проходят. B07 (общий бюджет двух архивов) — по-прежнему
`archive_too_large`: бюджет всех частей загрузки проверяется до степени сжатия. B08 (99 × 1 МиБ нулей) — теперь 413.

## 4. Миграция и конфигурация

- SQLite (app-state), аддитивно и идемпотентно при старте: `onboarding_batches.staged_bytes INTEGER NOT NULL
  DEFAULT 0` (заполняется один раз для открытых пакетов), индекс `(state, expires_ts)`, `onboarding_items.raw
  BLOB`. VACUUM не выполняется. Тест: `test_def08_an_old_staging_database_gains_the_size_column`.
- Новые ключи (`.env.example`, `config.py`): `ONBOARDING_ANALYSIS_WORKERS=2`, `ONBOARDING_FILE_SECONDS=20`,
  `ONBOARDING_USER_QUOTA_MB=300`, `ONBOARDING_TOTAL_QUOTA_MB=1000`, `ONBOARDING_RETENTION_DAYS=30`.
  `container.py` только передаёт их сервису (вне списка разрешённых файлов, 5 строк).

## 5. API (аддитивно) — для интерфейса

- `ItemSummary` (и `ItemDetail`): `risky_markup: bool`, `retryable: bool`.
- Диагностики: `risky_markup` (warning), `control_characters_removed` (warning), `preview_truncated` (info),
  `analysis_timeout`, `docx_expansion_exceeded` (error).
- `POST /api/onboarding/batches/{batch_id}/reparse` `{item_ids: [..≤200], expected_revisions: {item_id: int}}` →
  `200 BatchOut`; `409 stale_revision` (`details.item_id`, `current_revision`), `422 item_not_retryable`,
  `409 batch_closed`, `422 item_unknown`, `503 onboarding_busy`.
- Новые ошибки: `413 staging_quota_exceeded`, `503 staging_full`, `503 onboarding_busy` (все с `details`),
  `422 item_duplicate` (PATCH), `500 confirm_interrupted` / `503 storage_busy` с `details.created/pending`.
- Поведение: точная копия больше не возвращается в импорт; предпросмотр длинного файла — первые 20 000 символов.

## 6. Изменённый тест проекта

`test_several_archives_share_one_expanded_size_budget`: архивы из одной буквы теперь (верно) zip-бомба — заменены
текстом с обычной степенью сжатия, проверка общего бюджета не изменилась.

## 7. Остаётся

- Блокировки пакета и пул потоков — внутри одного процесса (как весь прототип). Поток с превышенным сроком
  доделывает текущий этап; один патологический документ в поиске связей M10 (DEF-32) теперь не блокирует цикл,
  но занимает поток.
- Файл SQLite сам не уменьшается (место используется повторно); уменьшить — `VACUUM` при остановленном backend.
- Совпадение текста с документом базы ищется только для файлов без YAML (файлы с ID — по ID, как раньше).
- Отменённый пакет после срока показывается как `expired` (поведение до этапа 2).

## 8. Проверки

- Целевые: `pytest tests/test_onboarding*.py` — 102 passed.
- Полный backend: `pytest` — **1868 passed, 6 skipped** (130 с).
- `ruff check app tests`, `ruff format --check app tests`, `mypy app` (strict, 174 файла) — чисто.
- Frontend, Playwright, `make check` не запускались (по условиям задачи; фронтенд не менялся).

## 9. Коммиты (`git log --oneline 576a483..HEAD`)

`44a7023` DEF-38 · `b36fcfa` DEF-09/37/40 · `1bc53da` DEF-39 · `87fc24f` DEF-05 · `2cc9e9e` DEF-07 ·
`7fa9837` DEF-08 · `baa5b55` DEF-14 · `8ec2de5` DEF-15 · `c2ba4b8` документация · этот отчёт.
