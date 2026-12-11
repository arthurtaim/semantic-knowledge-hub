---
type: guide
status: current
components: [deploy, evaluation, integrations, ai-providers]
tags: [run-local, tests, configuration]
reviewed_at: 2026-12-09
reviewed_commit: eb04832
---

# Разработка и запуск

Как запустить прототип, проверить его и подключить тестовый контур. Для команды; обзор продукта — в
[README](../README.md), оглавление документации — [docs/README.md](README.md).

**Локальный запуск** работает офлайн на синтетических данных и без внешних учётных данных. **Развёрнутый личный стенд** — отдельный режим: Claude через `claude_cli`, 84 синтетических документа из GitLab демо-стенда в `live_write_staging` (Draft MR из приложения, merge — люди в GitLab). Не путайте эти режимы: [состояние выпуска](README.md#состояние-выпуска), [пользовательский гид](USER_GUIDE.md).

## Где что хранится

- **GitHub (этот репозиторий):** только код, тесты, конфигурация и синтетические примеры (`fixtures/`).
- **GitLab (отдельный репозиторий):** рабочая база знаний команды — каноническая версия документов.
- **Confluence Data Center:** корпоративная документация читается через утверждённый MCP (только чтение);
  утверждённые документы публикуются отдельным REST-адаптером с отдельным токеном.
- **Claude Code** — инструмент разработки прототипа; **GigaCode** — целевая агентная среда. Оба подключаются через
  адаптер `AIProvider`, логика приложения к ним не привязана.

Локальный каталог `workspace/` создаётся из `fixtures/knowledge` при первом запуске и игнорируется git.

## Быстрый старт (Docker)

Нужен Docker с Compose v2. Все команды выполняются **из корня репозитория**.

```bash
git clone <url-репозитория> semantic-knowledge-hub && cd semantic-knowledge-hub
docker compose up --build -d      # или: make up
```

Откройте <http://127.0.0.1:5173>.

- Порт публикуется только на `127.0.0.1` (переменная `BIND_ADDRESS`). При нелокальном адресе backend в режиме
  `local_demo` откажется стартовать.
- Backend наружу не публикуется и работает в сети без выхода в интернет.
- nginx интерфейса находит backend при каждом запросе через встроенный DNS Docker (`resolver 127.0.0.11`).
  Интерфейс стартует и работает, пока backend запускается или перезапускается (`/api` в это время отвечает
  502), и сам переключается на пересозданный backend. Вне Docker укажите в `frontend/nginx.conf` свой DNS.

```bash
docker compose ps          # оба сервиса running, backend — healthy
docker compose logs -f     # журналы без тел запросов и query string
docker compose down        # остановить (данные workspace остаются в томе)
docker compose down -v     # остановить и удалить том: при следующем старте фикстуры засеются заново
```

## Запуск без Docker

Нужны Python 3.12+ и Node.js 20.19+ (или 22+).

```bash
make setup      # .venv + зависимости backend (dev) + npm ci для frontend
make dev        # backend на 127.0.0.1:8000 и UI на 127.0.0.1:5173 одновременно
```

То же без `make`:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.lock
.venv/bin/pip install --no-deps -e backend
.venv/bin/pip install --no-deps -e backend/extensions/tracker_sync   # опциональный модуль Tracker Sync (его тесты и mypy)
(cd frontend && npm ci)

# терминал 1 — API (засевает ./workspace из fixtures при первом запуске)
cd backend && ../.venv/bin/python -m app
# терминал 2 — UI (проксирует /api на 127.0.0.1:8000)
cd frontend && npx vite
```

`python -m app` проверяет конфигурацию до старта. Небезопасная конфигурация не запустится (fail closed),
например:
- `AUTH_MODE=local_demo` на нелокальном адресе;
- `APP_ENV=production`;
- неразрешённый AI-хост;
- интеграции в профиле `offline`.

## Что посмотреть в демо

1. **Главная — ассистент.** Спросите `Где хранится каноническая база знаний команды?`: ответ из дословных
   выдержек с кликабельными цитатами и блоком «Источники». В режиме `AI_PROVIDER=mock` («ИИ: без модели») ответ
   без языковой модели; вопросы о состоянии системы («Сколько документов в базе?») требуют модели. Под заголовком
   ответа — тихая строка «Источники: синтетические (учебные)»: документы демо-базы синтетические.
2. **«Документы».** Дерево → «Интеграции / ARIS» → документ → предпросмотр. «Обзор» — 83 документа, часть из них
   требует внимания (на ревью, черновик, устаревший, нет владельца, проверка просрочена или не было); число растёт со
   временем — даты `reviewed_at` в фикстурах стареют. Клик по числу открывает «Таблицу» с этим фильтром.
3. **Документ.** Строка статуса, свойства, вкладки Текст / Связи / История / Проверка качества / Markdown; «Ещё» →
   «Применить шаблон»; «Редактировать» (та же форма) → diff → «Готово к ревью». Исходный документ не меняется. Факт
   «Актуальность» под заголовком — оценка аналитика без MR ([DOCUMENT_ACTUALITY.md](DOCUMENT_ACTUALITY.md)); в
   «Сведениях о документе» — «Плановая проверка» и «Предложить подтверждение проверки»
   ([DOCUMENT_FRESHNESS.md](DOCUMENT_FRESHNESS.md)).
4. **«Создать документ» → «Пустой документ».** Название и раздел → редактор: Markdown, `[[` для ссылок,
   предпросмотр → «Сохранить черновик» → «Отправить на ревью».
5. **«Карта знаний»** и **«Шаблоны»** (версии, сравнение версий).
6. **«Интеграции».** Локальная база подключена, внешние системы — «Не подключено», AI — «Без модели (mock)». Блок
   синхронизации индекса.
7. **«Проекты»** (группа «Работа»). Три синтетических проекта: ARIS → «Список», «Доска», «Гант»; карточка задачи
   ARIS-1 → «Документы» (в том числе устаревший документ с пометкой). Документ `DEMO-INT-002` → «Связи» → «Задачи».
   «План с ассистентом» (бывший «AI план») появляется только с языковой моделью (в `mock` его нет).
8. **«Создать задачу» из чата.** На главной напишите «создай задачу в проекте RAG обновить витрину до 5 декабря» —
   появится карточка черновика; задачу создаёт кнопка «Создать задачу» (работает и без модели). С моделью доступны
   навыки «Проанализировать проект», «Составить план задач», «Предложить изменения задач»
   ([docs/WORK_CHAT_SKILLS.md](WORK_CHAT_SKILLS.md)).
9. **«Массовый импорт»** (`/documents/onboarding`, ссылка со страниц «Создать документ» и «Импорт»). Загрузите ZIP
   или папку с `.md` — таблица покажет разбор, дубликаты и изменения существующих документов; «Проверить выбор» →
   «Создать черновики». Черновики появятся в «Предложениях», база знаний не меняется до ревью
   ([docs/KNOWLEDGE_ONBOARDING.md](KNOWLEDGE_ONBOARDING.md)).
10. **«Карта знаний» → «Предметные сущности»** (`/graph/entities`). Выберите «ARIS → Catalog»: связи «читает из ARIS»,
    «записывает в Data Catalog» и правило валидации с цитатами и ревизиями документов
    ([docs/ENTITY_GRAPH.md](ENTITY_GRAPH.md)). **«Связи на проверке»** (`/graph/discovery`) → «Найти связи»: гипотезы
    по правилам (с моделью — и от модели), принять / отклонить, отправить принятые черновиками
    ([docs/RELATIONSHIP_DISCOVERY.md](RELATIONSHIP_DISCOVERY.md)).
11. **Навыки M13 и диктовка** — только при включённых флагах (`M13_ORCHESTRATION_ENABLED=true`, `STT_ADAPTER`):
    в поле ассистента навыки «Исследовать и сравнить», «Объяснить связи», «Соавтор: план документа», «Найти пробелы»
    ([M13_AI_ASSISTANT.md](M13_AI_ASSISTANT.md)) и кнопка микрофона ([SPEECH_TO_TEXT.md](SPEECH_TO_TEXT.md)).
12. **Связи и доказательства M14** — при `M13_ORCHESTRATION_ENABLED=true` и `M14_GRAPH_EVIDENCE_ENABLED=true`: навык
    «Объяснить связи» на вопрос «Кто отправляет данные в Data Catalog?» показывает связи с допуском и объявившими
    документами и потоки данных ([M14_GRAPH_EVIDENCE.md](M14_GRAPH_EVIDENCE.md)).

В офлайн-режиме отправка в GitLab и публикация в Confluence не настроены — их можно посмотреть в профиле с
тестовыми дублями.

## Полный цикл на тестовых дублях (`integration_mock`)

Стек с **тестовыми дублями** GitLab REST, Confluence MCP и Confluence Data Center REST
(`backend/tests/support/*_mock.py`, образ `deploy/mocks/Dockerfile`).

- Это не GitLab и не Confluence.
- Дубли работают только во внутренней Docker-сети, без портов на хосте.
- Запись разрешена только потому, что все цели — объявленные дубли (`INTEGRATION_PROFILE=integration_mock`,
  `MOCK_SERVICE_HOSTS`).

```bash
make mock-up          # отдельный compose-проект skh-mock со своим томом; UI на http://127.0.0.1:5174
make mock-e2e         # сквозной сценарий: черновик → MR → merge → синхронизация → dry-run → публикация → обновление → конфликт
make mock-readiness   # read-only проверка интеграций изнутри backend (цели помечены «тестовый дубль»)
make mock-logs        # журналы
make mock-down        # остановить и удалить том профиля
```

Сценарий вручную на <http://127.0.0.1:5174>:
1. «Создать документ» или «Редактировать» → «Готово к ревью» → «Отправить в GitLab». Приложение
   создаёт ветку `kb/update/…`, коммит и Draft MR.
2. Merge в дубле GitLab. Порты дублей наружу не публикуются, поэтому merge выполняется изнутри контейнера.
   Номер MR (`<iid>`) показан на странице предложения:

   ```bash
   docker compose -p skh-mock -f docker-compose.yml -f docker-compose.mock.yml exec gitlab-mock \
     python -c "import httpx; print(httpx.post('http://127.0.0.1:8929/__mock__/merge-requests/<iid>/merge').text)"
   ```

3. «Проверить статус в GitLab» → «Принято (merge)», документ появляется в базе.
4. На странице документа, блок «Публикация в Confluence»: «Открыть предпросмотр» → «Опубликовать в Confluence».

Без Docker (loopback-стек, как в Playwright):

```bash
cd backend && ../.venv/bin/python -m tests.support.gitlab_mock --port 8929          # терминал 1: дубль GitLab
cd backend && ../.venv/bin/python -m tests.support.mcp_mock --port 8930             # терминал 2: дубль Confluence MCP
cd backend && ../.venv/bin/python -m tests.support.confluence_mock --port 8931 \
  --public-url http://127.0.0.1:8931/confluence                                     # терминал 3: дубль Confluence DC REST
sh frontend/e2e/gitlab-stack.sh                                                     # терминал 4: backend (integration_mock) на :8011
cd frontend && SKH_BACKEND_URL=http://127.0.0.1:8011 FRONTEND_PORT=5175 npx vite    # терминал 5: UI на :5175
```

Merge в дубле: `curl -X POST http://127.0.0.1:8929/__mock__/merge-requests/<iid>/merge`.

## Личный тест с Claude Code CLI (экспериментально)

Временный AI-провайдер `AI_PROVIDER=claude_cli`: ответы с цитатами, потоковый вывод, диалог и AI-черновики через
**Claude Code CLI с подпиской владельца**. CLI работает в изолированном контейнере-воркере без инструментов, MCP и
доступа к данным приложения. Это только личный тест: один оператор, синтетические данные, доступ через
SSH-туннель. Не корпоративный контур и не замена GigaCode.

```bash
cp deploy/claude-test/claude-test.env.example deploy/claude-test/claude-test.env   # без секретов
make claude-test-up                     # отдельный compose-проект semantic-kb-claude-test, UI на 127.0.0.1:5180
deploy/claude-test/install-token.sh root@<host>   # официальный `claude setup-token` → файл токена на сервере
ssh -N -L 5180:127.0.0.1:5180 root@<host>          # открыть http://127.0.0.1:5180
```

Публичная ссылка вместо туннеля — `SKH_PUBLIC_ACCESS=true` в `claude-test.env`: шлюз Caddy на 80/443
(`http://<ip>/`, `https://<ip>.sslip.io/`). Логин на всём сайте и API — `SKH_PUBLIC_CADDYFILE=Caddyfile.login`
(файл паролей вне git). Модель закрепляется `CLAUDE_CLI_MODEL` (например `claude-sonnet-5-5`), параллельность
воркера — `CLAUDE_WORKER_MAX_CONCURRENCY`. Обновление — `deploy/claude-test/deploy.sh` (по умолчанию `main`,
другая ветка — `BRANCH=…`). Возврат к Mock AI — `SKH_AI_PROVIDER=mock`. Подробно (архитектура, безопасность,
ошибки, обновление и откат) — [docs/CLAUDE_CODE_CLI_INTEGRATION.md](CLAUDE_CODE_CLI_INTEGRATION.md).

## Тесты и проверки

```bash
make check      # ruff + ruff format --check + mypy --strict + tsc + eslint + pytest + vitest
make e2e        # Playwright: офлайн-стек (нужен `make up`) + сам поднимает loopback-стек с тестовыми дублями
make e2e-gitlab # только сценарии на тестовых дублях (GitLab, создание документов, публикация)
make mock-e2e   # сквозной сценарий профиля integration_mock в Docker (нужен `make mock-up`)
make preflight  # офлайн-проверка конфигурации, соединений не выполняет
make mock-kb-validate  # проверка синтетической базы (frontmatter, ссылки, synthetic, секреты)
make mock-kb-sync      # фикстуры → ./workspace/knowledge (только свои файлы; локальные правки остаются)
make knowledge-eval    # детерминированная оценка поиска и ответов: 216 эталонных случаев, без модели и сети
make assistant-eval    # M13: старый ассистент и навыки M13 на синтетическом корпусе, mock, без сети
make m14-eval          # M14: конфигурации A / B_graph / B / C на gold-v2 (dev и holdout отдельно), mock, без сети
make m14-bench         # M14: нагрузка (серия аудита S1–S6, хаб, цикл; base из BASE_TREE=… / M14 выкл / вкл; холодный и тёплый кэш), десятки минут
make docs-check        # проектная документация: метаданные, ссылки, оглавления, make-цели, перечисления против кода
make readiness  # opt-in read-only проверка настроенных интеграций (обращается к ним, ничего не пишет)
make work-eval  # M6: детерминированные проверки задач, планирования, связей и AI-плана без AI и сети
make discovery-eval  # M10: 70 размеченных синтетических примеров поиска связей (SCRIPTED_ONLY, отложенная выборка holdout2)
make core-only-check # ядро в ОТДЕЛЬНОМ virtualenv без пакета Tracker Sync: пакет не импортируется, тесты ядра проходят
```

`make check` включает тесты модуля Tracker Sync (`backend/extensions/tracker_sync/tests`): в `.venv` пакет ставится
`make setup`. Браузерные сценарии модуля: `cd frontend && E2E_SKIP_GITLAB_STACK=1 E2E_TRACKER=1 npx playwright test
--project=tracker`. Сборка frontend без модуля: `VITE_SKH_EXT_TRACKER_SYNC=off npm run build`.

Браузерные сценарии M14 (M14.1 TS-10): `cd frontend && E2E_SKIP_GITLAB_STACK=1 E2E_M14=1 npx playwright test
--project=m14 --project=m14-mobile`. Конфигурация сама поднимает два офлайн-стека (mock AI, синтетические корпуса оценки
M14, корпус M13 и один документ только для E2E; общая подготовка — `frontend/e2e/support/m14-prepare.sh`):
`frontend/e2e/m14-stack.sh` на :8017 → Vite :5182 и `frontend/e2e/m14-off-stack.sh` (все флаги M14 выключены) на :8018 →
Vite :5183. Прохождение на mock не доказывает поведение настоящей модели.

Без `make`:

```bash
cd backend && ../.venv/bin/python -m pytest                    # все внешние системы — моки
cd backend && ../.venv/bin/ruff check app claude_worker tests extensions \
  && ../.venv/bin/ruff format --check app claude_worker tests extensions \
  && ../.venv/bin/mypy app claude_worker extensions/tracker_sync/skh_tracker_sync   # то же, что make lint
cd frontend && npx vitest run && npx tsc --noEmit -p tsconfig.json && npx eslint .
cd frontend && npx playwright test                             # нужен запущенный стек; E2E_BASE_URL — адрес стека;
                                                               # E2E_SKIP_GITLAB_STACK=1 — без стека с дублями
```

- Во время pytest исходящие сокеты заблокированы: тест упадёт, если код попытается выйти в сеть.
- Браузер для Playwright ставится один раз: `cd frontend && npx playwright install chromium`.

**Последние измеренные результаты** — отчёт выпуска M13.1
[reports/m13.1/release/RELEASE_READINESS.md](../reports/m13.1/release/RELEASE_READINESS.md) §4 (2026-12-09, итоговый
`make check` на `032f75b`, вошедшем в `main` `eb04832`): pytest **3867 passed, 6 skipped**; vitest **1210 / 1210**;
`make knowledge-eval` **210 / 216** (шесть известных провалов — `reports/knowledge-eval/failures.md`); `make work-eval`
**17 / 17**; `make discovery-eval` P / R / F1 **0,9649 / 0,873 / 0,9167**; `make assistant-eval` (mock) — M13
**54 / 0 / 1**, старый путь 39 / 15 / 1; Playwright — 20 / 20 в одном прогоне стеков выпуска. Числа меняются с
каждым выпуском: актуальные — в отчёте последнего этапа.

Итоги по этапам — [reports/README.md](../reports/README.md).

Настоящий GitLab проверен только на синтетическом GitLab CE (16 PASS, 1 SKIPPED — `reports/m8-m10-remediation/07_REAL_GITLAB_E2E.md`); корпоративные GitLab, Confluence MCP и Confluence REST
**не проверялись**.

## Конфигурация

Все параметры — переменные окружения. В [.env.example](../.env.example) только безопасные значения по умолчанию.

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `INTEGRATION_PROFILE` | `offline` | Режим запуска: `offline` — без интеграций; `integration_mock` — только объявленные тестовые дубли; `live_read_only` — тестовые системы, только чтение; `live_write_staging` — тестовые системы с явно разрешённой записью ([правила](M4_M5_INTEGRATION_READINESS.md)) |
| `MOCK_SERVICE_HOSTS` | пусто | Только для `integration_mock`: хосты дублей (loopback, `*.example`, `*.test`, `*.invalid`, `*.localhost`, `<name>-mock`) |
| `AUTH_MODE` | `local_demo` | Только localhost; `sso` пока отклоняется при старте |
| `KNOWLEDGE_BACKEND` | `local` | `local` — workspace; `gitlab` — GitLab REST |
| `AI_PROVIDER` | `mock` | `mock` — дословные выдержки; `internal_api` — внутренний OpenAI-совместимый endpoint; `claude_cli` — личный тест; `disabled` — приложение без ИИ |
| `STT_ADAPTER` / `STT_ALLOW_CLOUD` | `disabled` / `false` | Голосовая диктовка вопросов ([SPEECH_TO_TEXT.md](SPEECH_TO_TEXT.md)), не зависит от `AI_PROVIDER`; распознаёт браузер, сервер звук не получает. `disabled` — микрофона нет; `web_speech` — Web Speech API (Chrome); `sber_browser` — тот же API для СберБраузера (NOT VERIFIED). Облачное распознавание браузера — только при `STT_ALLOW_CLOUD=true` |
| `AI_TOOLS_ENABLED` | `true` | Инструменты системы для ассистента (каталог, поиск, граф, шаблоны) у провайдеров с моделью; лимиты — `AI_TOOLS_*` |
| `ATTACHMENTS_TTL_HOURS` | `24` | Сколько хранятся вложения диалога (только текст, не индексируются) |
| `RELATIONSHIP_DISCOVERY_*` | 200 / 40 | M10: документов и вызовов модели за прогон поиска связей |
| `REVIEW_STALE_DAYS` | `180` | Общий срок проверки (от `reviewed_at`) для документов без уровня важности и для всех при `FRESHNESS_ENABLED=false`; по нему же считается «требует внимания» |
| `FRESHNESS_ENABLED` | `true` | M12-G1 «Плановая проверка» (`docs/DOCUMENT_FRESHNESS.md`; не путать с «Актуальностью» аналитика). `false` — поле `freshness` пустое, фильтры и подтверждение отвечают `503 feature_disabled`, `review_state` считается по `REVIEW_STALE_DAYS` |
| `FRESHNESS_POLICY_DAYS` | `t1=90,t2=180,t3=365,t4=730` | Интервалы проверки по уровню важности (от `reviewed_at`); нужны все четыре, 1…3650 дней, иначе backend не стартует. Документ без уровня — по `REVIEW_STALE_DAYS` |
| `IMPACT_PREVIEW_ENABLED` | `true` | M12-G2 «Влияние изменений» (`docs/DOCUMENT_IMPACT.md`): предпросмотр того, что может затронуть правка; только чтение. `false` — маршруты `…/impact` отвечают `503 feature_disabled`, раздел на странице предложения не показывается |
| `QUALITY_REVIEW_ENABLED` | `true` | M12-G3 «Проверка качества» (`docs/DOCUMENT_QUALITY_REVIEW.md`): замечания правил, решение по каждому — за человеком; хранит проверки и решения в `app_state.sqlite3`. `false` — маршруты `…/quality-review` отвечают `503 feature_disabled`, вкладка и раздел скрыты, таблицы не создаются |
| `QUALITY_REVIEW_MODEL_ENABLED` | `false` | Разрешает «Расширенную (с ИИ)» проверку — только у провайдера с `review_quality` (`internal_api`, `claude_cli`) и только для синтетических документов (DEF-06) |
| `DECISION_HISTORY_ENABLED` | `true` | M12-G5 «История решений» (`docs/DECISION_HISTORY.md`). `false` — `GET /api/documents/{id}/decisions` отвечает `503 feature_disabled`, раздел на вкладке «История» не показывается. Хранимых данных нет |
| `ONBOARDING_ENABLED`, `ENTITY_GRAPH_ENABLED`, `RELATIONSHIP_DISCOVERY_ENABLED` | `true` | Флаги включения M8, M9, M10. `false` — раздел скрыт в интерфейсе, его API отвечает `503 feature_disabled` с именем флага; граф документов работает всегда. Поиск связей без графа сущностей не стартует |
| `STRUCTURED_TABLES_ENABLED` | `false` | M12-G4: объединённые ячейки таблиц. `true` — блоки ` ```skh-table ` показываются таблицей (документ, предпросмотр редактора, импорт, Confluence), в редакторе таблиц есть «Объединить» / «Разъединить». `false` — блок показывается как код, кнопок объединения нет; проверка блока и поисковый текст ячеек работают всегда (`docs/ADR_M12_STRUCTURED_TABLES.md`) |
| `M13_ORCHESTRATION_ENABLED` | `false` | M13 «Ассистент 2.0» (`docs/M13_AI_ASSISTANT.md`, `docs/ADR_M13_ORCHESTRATION.md`): навыки-процессы ассистента с проверяемыми шагами. `false` — навыков M13 нет в каталоге, `/api/session` отдаёт `features.orchestration: false`, ассистент работает ровно как в M12 |
| `M14_GRAPH_EVIDENCE_ENABLED` | `false` | M14 (`docs/M14_GRAPH_EVIDENCE.md`): графовые операции по графам документов и сущностей, допуск рёбер, потоки данных, рамка вопроса, сопоставление утверждений и доказательств внутри навыков M13. Действует только при `M13_ORCHESTRATION_ENABLED=true`; `false` — ассистент как в M13.1 |
| `M14_SEMANTIC_PROFILES_ENABLED` | `false` | Эксперимент M14.E1 «семантические паспорта» (`docs/M14_SEMANTIC_PROFILES.md`): производное знание, не цитаты. Только вместе с M14 и графом сущностей; иначе `/api/semantic-profiles` отвечает `503 feature_disabled` |
| `M13_ORCHESTRATION_WALL_SECONDS` | `45` | Общий бюджет времени одного процесса M13 (секунды, не больше 300 — бюджета существующего цикла инструментов) |
| `ONBOARDING_*` | см. `.env.example` | «Массовый импорт»: лимиты пакета (200 файлов, 20 МБ загрузки, 100 МБ после распаковки, 10 МБ на файл, сжатие ≤ 50), хранение 72 ч, ≤ 20 файлов с AI-анализом на пакет; семантический импорт: `ONBOARDING_AI_CONCURRENCY` (1) вызовов одновременно, `ONBOARDING_BATCH_REVIEW_CALLS` (6) вызовов сверки пакета за запуск ([§10](KNOWLEDGE_ONBOARDING.md)) |
| `CONFLUENCE_CONNECTOR` | `disabled` | `mock` — синтетические страницы для демо; `mcp` — утверждённый MCP-сервер (только чтение) |
| `GITLAB_PROPOSALS_ENABLED` | `false` | `true` — ветка + коммит + Draft MR (нужен `KNOWLEDGE_BACKEND=gitlab`; запрещено в `live_read_only`) |
| `GITLAB_WRITE_ALLOWED_PROJECT_IDS` | пусто | Числовые ID проектов GitLab, в которые разрешена запись. Обязателен в `live_write_staging`: без него backend не стартует, другой проект — отказ `403 gitlab_write_target_not_allowed` до записи |
| `GITLAB_BATCH_MAX_FILES` | `200` | Пакетное согласование: предел документов в одном коммите пакета; больший пакет не делится молча — проверка называет причину ([§4b](GITLAB_KNOWLEDGE_WORKFLOW.md)) |
| `GITLAB_BATCH_MAX_MB` | `10` | Пакетное согласование: предел объёма текстов одного коммита пакета, МБ |
| `DOCUMENT_TEMPLATES_DIR` | пусто | Каталог шаблонов; пусто — встроенные `backend/app/document_templates/` |
| `CONFLUENCE_REST_URL` | пусто | Confluence DC с context path; пусто — публикация выключена; задан — задания и dry-run (только чтение) |
| `CONFLUENCE_REST_TOKEN_FILE` | пусто | Файл с **отдельным** токеном публикации (совпадение с токеном MCP блокирует старт) |
| `CONFLUENCE_TARGET_SPACE`, `CONFLUENCE_PARENT_PAGE_ID` | пусто | Единственные пространство и родительская страница публикации |
| `CONFLUENCE_PUBLISH_ENABLED` | `false` | Запись в Confluence: только `integration_mock` или `live_write_staging` с `CONFLUENCE_PUBLISH_STAGING_ACK` и `CONFLUENCE_REST_CA_BUNDLE` |
| `APP_STATE_PATH` | `./workspace/app_state.sqlite3` | Состояние приложения: предложения и черновики, ИИ-предложения, история чата и вложения, оценки «Актуальности», проверки качества, пакеты импорта, кандидаты связей, память поиска, реестр шаблонов и Template Studio (нужна резервная копия) |
| `PUBLICATION_STATE_PATH` | `./workspace/publications.sqlite3` | Задания и привязки документ → страница (нужна резервная копия) |

Полный перечень параметров, включая GitLab, MCP и AI, — в [.env.example](../.env.example) и
[docs/M4_M5_INTEGRATION_READINESS.md](M4_M5_INTEGRATION_READINESS.md).

## Подключение тестового контура

Подключать только после согласования; секреты — только из файлов вне репозитория.

```bash
cp deploy/integration/integration.env.example deploy/integration/integration.env   # git-ignored, без секретов
export SKH_SECRETS_DIR=~/.config/skh-secrets      # gitlab_token, confluence_mcp_token, confluence_rest_token, corporate-ca.pem
make preflight-integration    # офлайн-проверка конфигурации в контейнере, соединений не выполняет
make readiness                # только запросы чтения к настроенным системам
make integration-up           # запуск с исходящей сетью для backend — только после согласования
make test-live                # read-only смоук против тестового контура (явное включение SKH_LIVE_TESTS=1)
```

Порядок: сначала только чтение, затем dry-run публикации. Запись в пространство `[TEST]` — только по
отдельному разрешению ([docs/STAGING_TEST_RUNBOOK.md](STAGING_TEST_RUNBOOK.md)). Что нужно от
инфраструктуры — [docs/M4_M5_INTEGRATION_READINESS.md](M4_M5_INTEGRATION_READINESS.md).

## Структура репозитория

```text
backend/app/
  api/                 маршруты FastAPI
  adapters/            knowledge (local), gitlab, search (FTS5), ai, corporate (MCP), confluence_rest, publishers
  services/            knowledge, search, assistant (+ цикл инструментов), skills, work_skills, attachments, graph,
                       links, authoring, template_apply, proposals, ai_workflows, publications, integrations
  work/                модуль «Работа»: проекты, задачи, расписание, AI-план, предложения изменений, черновики задач
  orchestration/       M13: оркестратор навыков-процессов (навыки, план, лимиты, валидатор цитат, специалисты)
  evaluation/          детерминированные оценки (knowledge-eval, work-eval, discovery-eval, assistant-eval)
  tools/               служебные команды: kb_validate, kb_sync, docs_check, work_db, mock_confluence
  search_dictionary/   словарь поиска (синонимы, термины)
  domain/              модели, схема документа, безопасный Markdown, WikiLinks, шаблоны и реестр версий,
                       дерево документов, инструменты ассистента, Markdown → Confluence storage
  document_templates/  шаблоны документов (*.md с YAML-заголовком), прошлые версии — в history/
  assistant_instructions/  версионируемая политика ассистента
  authz.py             точки авторизации (право на каждом маршруте)
  config.py            настройки, профили запуска, fail-closed проверки
  preflight.py         офлайн-проверка конфигурации
  readiness.py         read-only проверка интеграций
  container.py         выбор адаптеров по конфигурации
  extensions/          опциональные модули: контракт, реестр разрешённых модулей, история схемы модуля
backend/extensions/tracker_sync/  опциональный модуль Tracker Sync (пакет skh-tracker-sync: skh_tracker_sync/,
                       адаптеры adapters/fake_a|fake_b, тесты tests/); ядро работает без него — docs/OPTIONAL_MODULES.md
backend/tests/         unit- и контрактные тесты; integration/ — replay MCP; live/ — opt-in смоук;
                       support/ — ТЕСТОВЫЕ ДУБЛИ GitLab, MCP, Confluence (в образ приложения не входят)
frontend/src/          React + TypeScript: страницы, компоненты (ui/ — базовые, shell/ — оболочка, docs/ — раздел
                       «Документы»), API-клиент; одна таблица стилей на токенах; тесты в __tests__
frontend/e2e/          Playwright-сценарии
fixtures/              83 синтетических документа, 216 эталонных случаев оценки, синтетический корпус Confluence
deploy/                тестовый контур, личный стенд Claude CLI (claude-test/), образ тестовых дублей
docs/                  документация (оглавление — docs/README.md); docs/ui-v2/ — спецификации интерфейса;
                       docs/images/ — скриншоты для README
reports/               сводка этапов (reports/README.md) и результаты make knowledge-eval / make work-eval
```

## API

Все пути начинаются с `/api`; схема — `GET /api/openapi.json`. Основные группы:
- **база знаний и поиск:** `/documents`, `/documents/tree`, `/documents/{id}/links`, `/search`, `/graph…`;
- **ассистент:** `/assistant/ask`, `/assistant/ask/stream` (NDJSON: этапы, вызовы инструментов, проверенный
  ответ), `/assistant/skills`, `/assistant/attachments`;
- **ИИ-предложения:** `/ai/proposals…` (принятие по пунктам);
- **предложения и черновики:** `/drafts…`, `…/apply-template`;
- **создание документов и шаблоны:** `/authoring…` (в т.ч. `/authoring/blank`), `/templates…`,
  `/documents/import…`;
- **публикация:** `/documents/{id}/publication…`, `/publications/jobs…`;
- **«Работа»:** `/projects…`, `/tasks…`, `/work-ai/proposals…` (AI-план), `/work-ai/change-proposals…` (изменения
  задач);
- **система:** `/integrations/status`, `/index…`, `/health`.

Полный контракт (актуальная версия v0.23) — [docs/API_CONTRACTS.md](API_CONTRACTS.md). Каждый маршрут, кроме `/health`,
объявляет право доступа. Изменяющие запросы требуют заголовок `X-SKH-Client` (защита от CSRF на localhost).

## Безопасность

Реализовано:
- доступ только с loopback, проверка `Host`;
- отказ запуска при небезопасной конфигурации;
- двойная санитизация Markdown и строгая CSP без сторонних источников;
- запрет path traversal и симлинков;
- секреты только из файлов, TLS не отключается;
- проверка каждой цитаты AI;
- журналы без тел запросов и токенов.

Подробнее — [docs/SECURITY.md](SECURITY.md).

**Не является продакшен-готовностью.** Нет SSO/RBAC, пользовательских прав GitLab и Confluence, согласованного
сетевого контура, аудита и резервного копирования. Полный перечень —
[docs/PRODUCTION_BLOCKERS.md](PRODUCTION_BLOCKERS.md).
