# M11-A: двусторонняя синхронизация с внешним трекером — отчёт о реализации и готовности к аудиту

**Дата:** 30.11.2026 · **Ветка:** `feature/m11-tracker-sync-foundation` (от `main` `1780a5c`) · **Не слита, не развёрнута.**
**Итоговый статус:** `FOUNDATION_READY / FAKE_E2E_PASS / REAL_API_NOT_CONNECTED`.
Архитектура, решения, матрица T01–T24 и ограничения: [`docs/M11_TRACKER_SYNC_ARCHITECTURE.md`](../../docs/M11_TRACKER_SYNC_ARCHITECTURE.md), §12.

## Что есть

- Модуль «Работа» синхронизируется с внешним трекером через абстрактный порт. Проверено только на двух синтетических
  трекерах («Тестовый трекер A/B», `FAKE_ONLY`). Реального адаптера, URL, учётных данных и обращений к SberTrack нет.
- По умолчанию выключено (`TRACKER_SYNC=disabled`): модуль «Работа» ведёт себя как до M11. Включение на публичном
  стенде приложение отклоняет при старте.
- Outbox пишется в той же транзакции `work.sqlite3`, что и изменение задачи. Входящие изменения идут только через
  WorkService от служебного пользователя с узкими правами. Конфликты решает человек; last-write-wins нет.
- Первая синхронизация: предпросмотр, явный выбор строк, подтверждение. Демо-задачи заранее не выбираются; совпадение
  названия — только подсказка.
- Интерфейс оператора на странице проекта и метки в карточке задачи. API — `docs/API_CONTRACTS.md` v0.13. Ранбук —
  `docs/OPERATOR_RUNBOOKS.md` §8. Вопросы к установке SberTrack — `docs/M11_SBERTRACK_DISCOVERY.md`.

## Проверки (30.11.2026, итоговое дерево до docs-коммита)

| Команда | Результат |
|---|---|
| `make check` (ruff, ruff format, mypy strict, tsc, eslint, pytest, vitest) | exit 0; mypy — 202 файла без ошибок; pytest **2406 passed, 6 skipped**; vitest **859 passed** (79 файлов) |
| `backend/tests/tracker/` | **116 passed** (маппинг 20, контракт порта 12, хранилище 3, шов 7, сквозные 11, отказы 10, первая синхронизация 3, конфликты 8, API 6, исправления ревью 24) |
| `frontend/src/__tests__/trackerPanel.test.tsx` | 7 passed (в составе vitest) |
| `make work-eval` | 17/17 PASS, отчёт не изменился |

Не запускались: браузерный E2E (Playwright) для нового интерфейса и живые проверки с моделью; они к M11-A не относятся.

## Независимое ревью внутри этапа

Ревью backend со свежим контекстом нашло 16 дефектов, 15 подтверждены запуском. Все важные исправлены: сначала тест,
который падает, потом код (`test_review_fixes.py`). Из 17 сценариев ревьюера, которые доказывали дефект, 14 теперь
падают, остальные 3 только печатали состояние. Подробности — ADR §12.4.

## Что смотреть независимому аудиту

1. **Шов WorkService:** `backend/app/work/service.py` (`_audit`, `_authorize_integration`, `INTEGRATION_TASK_FIELDS`,
   `_refuse_integration`), `backend/app/work/permissions.py` (`IntegrationActor`, ветка в `allows`),
   `backend/app/work/observer.py`, `backend/app/tracker/observer.py`.
2. **Движок:** `backend/app/tracker/engine.py` — аренда и fencing, восстановление, сверка CREATE, inbox и дедупликация,
   трёхсторонняя сверка, read-after-write.
3. **Маппинг:** `backend/app/tracker/mapping.py`, `profile.py`, `richtext.py`.
4. **Действия оператора и права:** `backend/app/tracker/service.py`, `backend/app/api/tracker.py`,
   `backend/app/config.py` (`_tracker_violations`).
5. **Хранилище и откат:** `backend/app/work/migrations.py` (v5), `backend/app/tools/work_db.py` (`downgrade-tracker`).

Воспроизведение: `make check`; `cd backend && ../.venv/bin/python -m pytest tests/tracker -q`; локальная демонстрация —
`TRACKER_SYNC=fake TRACKER_SYNC_INTERVAL_SECONDS=0 make up`, кнопка «Внешний трекер» на странице проекта.

## Открытые пункты (из ADR §12.6)

- **Решение 9.5 реализовано не полностью:** нет предварительной проверки всей группы (Гант, AI-план) до первой
  отправки. Задачи группы уходят по одной.
- **Трекер без CAS:** остаётся узкое окно для устаревшей удалённой записи «уснувшего» воркера.
- **Полный скан:** удаление и перенос обнаруживаются, только если скан прошёл за один такт.
- **Откат стенда:** миграция v5 применяется и при выключенной синхронизации, поэтому перед откатом на версию до M11
  нужен `downgrade-tracker`.
- **Интерфейс:** нет ввода пар `link_existing`, нет экрана истории.
- **M11-B:** реальный адаптер — только после подтверждённой OpenAPI конкретной установки.
