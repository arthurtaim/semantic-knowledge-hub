# Инвентаризация проектной документации SKH (2026-12-09)

**Что это.** Срез проектной документации на `main` `eb04832` (выпуск M13.1). Прошли все файлы `docs/**`, корневые
`README.md`, `AGENTS.md`, `CLAUDE.md`, `.claude/**` и папки `reports/`. По каждому документу определены назначение,
тип, статус и признаки устаревания. Классификация теперь хранится в заголовке каждого `docs/*.md` — правила в
[DOCUMENTATION_GOVERNANCE.md](../../docs/DOCUMENTATION_GOVERNANCE.md). Отчёты не правились: их классификация — в
[reports/README.md](../README.md).

Способ: чтение файлов и `git log`, сверка ключевых документов с кодом. Приложение не запускалось, кроме съёмки
скриншотов на демонстрационном стенде.

## 1. Итог

- **`docs/*.md`:** 61 файл (60 существовавших и новый `DOCUMENTATION_GOVERNANCE.md`), все в оглавлении
  [docs/README.md](../../docs/README.md).
  - По типу: 19 `architecture`, 10 `contract`, 9 `guide`, 7 `adr`, 7 `requirements`, 3 `runbook`, 3 `status`,
    2 `plan`, 1 `index`.
  - По статусу: 55 `current`, 2 `proposed`, 4 `historical`.
- **Исторические:** `DEMO_RELEASE_STATUS.md`, `INTEGRATIONS.md`, `PRODUCT.md`, `UI_REDESIGN.md`. У первых трёх
  добавлена строка-указатель на действующий документ, их текст не менялся. Ещё исторические: `docs/ui-v2/**` (6
  спецификаций) и `docs/superpowers/**` (дизайн и 3 плана); они перечислены в оглавлении как исторические.
- **Предложенные:** `GIGACODE_MIGRATION.md` (план), `M11_SBERTRACK_DISCOVERY.md` (M11-B не начат).
- **Не было единого документа о текущем выпуске.** README, `docs/README.md`, `USER_GUIDE.md`, `DEVELOPMENT.md` и
  `reports/README.md` ссылались как на «текущий» на срез M8–M10 от 30.11. Теперь его роль выполняет раздел
  [«Состояние выпуска»](../../docs/README.md#состояние-выпуска).
- **Требований M14 / v2.0 в репозитории нет** — ни документа, ни ветки, ни задачи. Это пробел. Агентам прямо
  запрещено их додумывать ([AGENTS.md](../../AGENTS.md)).

## 2. Документы `docs/*.md`

«Сверен» — `reviewed_at` / `reviewed_commit` из заголовка: документ в этом PR сравнили с кодом указанного коммита.
«—» значит, что документ не сверяли построчно. Это не признак ошибки.

| Документ | Тип | Статус | Этапы | Назначение | Сверен |
|---|---|---|---|---|---|
| [ADAPTIVE_RAG.md](../../docs/ADAPTIVE_RAG.md) | architecture | current | — | Решение «искать ли в Confluence» одним вызовом слабой модели | — |
| [ADR_M11_OPTIONAL_TRACKER_EXTENSION.md](../../docs/ADR_M11_OPTIONAL_TRACKER_EXTENSION.md) | adr | current | M11-A4 | ADR M11-A4: Tracker Sync как опциональный модуль | — |
| [ADR_M12_STRUCTURED_TABLES.md](../../docs/ADR_M12_STRUCTURED_TABLES.md) | adr | current | M12-G4 | ADR M12-G4: формат `skh-table/1`, флаг | — |
| [ADR_M13_ORCHESTRATION.md](../../docs/ADR_M13_ORCHESTRATION.md) | adr | current | M13, M13.1 | ADR-M13-01: один оркестратор поверх ToolLoop | — |
| [AI_AUTHORING_CONTRACT.md](../../docs/AI_AUTHORING_CONTRACT.md) | contract | current | M4 | Контракт AI-черновика нового документа | — |
| [AI_NATIVE_TOOLS.md](../../docs/AI_NATIVE_TOOLS.md) | architecture | current | M5.7 | Read-only инструменты ассистента и системные факты | — |
| [AI_WORKFLOWS.md](../../docs/AI_WORKFLOWS.md) | contract | current | M5.6.3, M6 | AI-предложения с принятием по пунктам | — |
| [API_CONTRACTS.md](../../docs/API_CONTRACTS.md) | contract | current | M0, M4, M5, M6, M7, M8, M9, M10, M11, M12, M13, M13.1 | HTTP API, разделы v0.1…v0.23 | — |
| [ARCHITECTURE.md](../../docs/ARCHITECTURE.md) | architecture | current | M0, M4, M5, M11 | Топология, адаптеры, технологические решения | — |
| [ASSISTANT_INSTRUCTIONS.md](../../docs/ASSISTANT_INSTRUCTIONS.md) | guide | current | M5.6.2, M5.7, M13 | Кто какие инструкции читает; политика ассистента | — |
| [CLAUDE_CODE_CLI_INTEGRATION.md](../../docs/CLAUDE_CODE_CLI_INTEGRATION.md) | guide | current | M5, M13.1 | Claude Code CLI как экспериментальный провайдер; личный стенд | — |
| [CONFLUENCE_MAPPING.md](../../docs/CONFLUENCE_MAPPING.md) | contract | current | M5 | Привязка документа к странице Confluence | — |
| [CONFLUENCE_PUBLISHING_ARCHITECTURE.md](../../docs/CONFLUENCE_PUBLISHING_ARCHITECTURE.md) | architecture | current | M5 | Архитектура публикации в Confluence DC | — |
| [CONFLUENCE_SYNC_RUNBOOK.md](../../docs/CONFLUENCE_SYNC_RUNBOOK.md) | runbook | current | M5 | Регламент публикатора | — |
| [DECISIONS.md](../../docs/DECISIONS.md) | adr | current | M0, M4, M5, M6, M7, M8, M9, M10 | Журнал ADR-001…053 | — |
| [DECISION_HISTORY.md](../../docs/DECISION_HISTORY.md) | architecture | current | M12-G5 | M12-G5 «История решений» | — |
| [DEMO_RELEASE_STATUS.md](../../docs/DEMO_RELEASE_STATUS.md) | status | historical | M8, M9, M10 | Срез выпуска M8–M10 на 30.11 | — |
| [DEVELOPMENT.md](../../docs/DEVELOPMENT.md) | guide | current | — | Запуск, тесты, конфигурация, структура | 2026-12-09 `eb04832` |
| [DOCUMENTATION_GOVERNANCE.md](../../docs/DOCUMENTATION_GOVERNANCE.md) | guide | current | — | Порядок ведения проектной документации (этот PR) | 2026-12-09 `eb04832` |
| [DOCUMENT_ACTUALITY.md](../../docs/DOCUMENT_ACTUALITY.md) | architecture | current | — | «Актуальность» — оценка аналитика | 2026-12-09 `eb04832` |
| [DOCUMENT_CREATION_WORKFLOW.md](../../docs/DOCUMENT_CREATION_WORKFLOW.md) | guide | current | M4, M5 | Путь нового документа до публикации | — |
| [DOCUMENT_FRESHNESS.md](../../docs/DOCUMENT_FRESHNESS.md) | architecture | current | M12-G1 | M12-G1 «Плановая проверка» | 2026-12-09 `eb04832` |
| [DOCUMENT_IMPACT.md](../../docs/DOCUMENT_IMPACT.md) | architecture | current | M12-G2 | M12-G2 «Влияние изменений» | — |
| [DOCUMENT_QUALITY_REVIEW.md](../../docs/DOCUMENT_QUALITY_REVIEW.md) | architecture | current | M12-G3, M13.1 | M12-G3 «Проверка качества» | — |
| [DOCUMENT_SCHEMA.md](../../docs/DOCUMENT_SCHEMA.md) | contract | current | M0, M5.6.3, M12 | Схема документа базы знаний: поля, типы, статусы, T1–T4 | 2026-12-09 `eb04832` |
| [DOCUMENT_TABLES.md](../../docs/DOCUMENT_TABLES.md) | adr | current | M12 | Таблицы в документах (PR #18) и решение по объединённым ячейкам | — |
| [DOCUMENT_TEMPLATES.md](../../docs/DOCUMENT_TEMPLATES.md) | contract | current | M4, M5.6.3 | Формат файла шаблона и генерируемый frontmatter | 2026-12-09 `eb04832` |
| [ENTITY_GRAPH.md](../../docs/ENTITY_GRAPH.md) | architecture | current | M9, M13.1 | M9: граф предметных сущностей | — |
| [EXTERNAL_RAG.md](../../docs/EXTERNAL_RAG.md) | architecture | current | M5.6 | Внешние доказательства из Confluence без импорта | — |
| [GIGACODE_MIGRATION.md](../../docs/GIGACODE_MIGRATION.md) | plan | proposed | M4 | План перехода на GigaCode как агентную среду | — |
| [GITLAB_KNOWLEDGE_WORKFLOW.md](../../docs/GITLAB_KNOWLEDGE_WORKFLOW.md) | architecture | current | M4, M5, M12 | GitLab как хранилище знаний: MR, синхронизация | — |
| [INTEGRATIONS.md](../../docs/INTEGRATIONS.md) | requirements | historical | M0, M4, M5 | Исходные принципы интеграций | — |
| [KNOWLEDGE_GRAPH.md](../../docs/KNOWLEDGE_GRAPH.md) | architecture | current | M5.6 | Граф документов: объявленные связи | — |
| [KNOWLEDGE_ONBOARDING.md](../../docs/KNOWLEDGE_ONBOARDING.md) | architecture | current | M8, M9, M10 | M8 «Массовый импорт» | — |
| [M11_SBERTRACK_DISCOVERY.md](../../docs/M11_SBERTRACK_DISCOVERY.md) | requirements | proposed | M11-B | M11-B: что выяснить об установке SberTrack | — |
| [M11_TRACKER_SYNC_ARCHITECTURE.md](../../docs/M11_TRACKER_SYNC_ARCHITECTURE.md) | adr | current | M11-A | ADR M11-A и отчёт о реализации синхронизации | — |
| [M12_DOCUMENT_GOVERNANCE.md](../../docs/M12_DOCUMENT_GOVERNANCE.md) | adr | current | M12 | ADR-M12: решения G1–G5, флаги, порядок merge | — |
| [M13_1_STABILIZATION.md](../../docs/M13_1_STABILIZATION.md) | status | current | M13.1 | M13.1: исправления, ограничения, технический долг | — |
| [M13_AI_ASSISTANT.md](../../docs/M13_AI_ASSISTANT.md) | contract | current | M13, M13.1 | M13 «Ассистент 2.0»: контракты, флаг, оценка | — |
| [M13_GIGACODE_READINESS.md](../../docs/M13_GIGACODE_READINESS.md) | requirements | current | M13 | Готовность M13 к GigaCode | — |
| [M4_M5_INTEGRATION_READINESS.md](../../docs/M4_M5_INTEGRATION_READINESS.md) | requirements | current | M4, M5 | Что нужно от инфраструктуры и ИБ банка | — |
| [METADATA_AND_LINKS.md](../../docs/METADATA_AND_LINKS.md) | contract | current | M5.6.3 | Метаданные без YAML, WikiLinks, обратные ссылки | — |
| [MOCK_KNOWLEDGE_BASE.md](../../docs/MOCK_KNOWLEDGE_BASE.md) | guide | current | M5.6.2 | Синтетическая база знаний | — |
| [OPERATOR_RUNBOOKS.md](../../docs/OPERATOR_RUNBOOKS.md) | runbook | current | M5.6.2, M11 | Регламенты оператора | — |
| [OPTIONAL_MODULES.md](../../docs/OPTIONAL_MODULES.md) | guide | current | M11-A4 | Опциональные модули: установка, включение, откат | — |
| [PRODUCT.md](../../docs/PRODUCT.md) | requirements | historical | M0 | Исходные требования MVP (22.11) | — |
| [PRODUCTION_BLOCKERS.md](../../docs/PRODUCTION_BLOCKERS.md) | status | current | M4, M5 | Блокеры промышленного использования PB-01…PB-19 | — |
| [README.md](../../docs/README.md) | index | current | — | Оглавление и «Состояние выпуска» | 2026-12-09 `eb04832` |
| [RELATIONSHIP_DISCOVERY.md](../../docs/RELATIONSHIP_DISCOVERY.md) | architecture | current | M10, M13.1 | M10: гипотезы связей на проверке | — |
| [SEARCH_SYNC_TEMPLATES.md](../../docs/SEARCH_SYNC_TEMPLATES.md) | architecture | current | M5.6.2 | Поколения индекса, синхронизация, версии шаблонов | — |
| [SECURITY.md](../../docs/SECURITY.md) | requirements | current | M0, M4, M12 | Требования безопасности | — |
| [SPEECH_TO_TEXT.md](../../docs/SPEECH_TO_TEXT.md) | architecture | current | — | Голосовая диктовка (PR #41) | 2026-12-09 `eb04832` |
| [SSO_RBAC_REQUIREMENTS.md](../../docs/SSO_RBAC_REQUIREMENTS.md) | requirements | current | M4 | Требования к SSO и RBAC | — |
| [STAGING_TEST_RUNBOOK.md](../../docs/STAGING_TEST_RUNBOOK.md) | runbook | current | M4, M5 | Проверка на тестовых GitLab / Confluence банка | — |
| [TEMPLATE_HUB.md](../../docs/TEMPLATE_HUB.md) | architecture | current | M5.6.3 | Реестр шаблонов и Template Studio | 2026-12-09 `eb04832` |
| [UI_REDESIGN.md](../../docs/UI_REDESIGN.md) | plan | historical | M5.6, M6 | Задание и журнал решений интерфейса v2 | — |
| [UNIFIED_DOCUMENT_EDITOR.md](../../docs/UNIFIED_DOCUMENT_EDITOR.md) | architecture | current | — | Единый редактор (PR #44) | 2026-12-09 `eb04832` |
| [USER_GUIDE.md](../../docs/USER_GUIDE.md) | guide | current | M6, M7, M8, M9, M10, M12, M13, M13.1 | Руководство пользователя со скриншотами | 2026-12-09 `eb04832` |
| [WORK_CHAT_SKILLS.md](../../docs/WORK_CHAT_SKILLS.md) | contract | current | M7 | Навыки «Работы» в чате, «Создать задачу» | — |
| [WORK_MANAGEMENT.md](../../docs/WORK_MANAGEMENT.md) | contract | current | M6, M11 | M6: модель данных, планирование, права | — |
| [WORK_USER_GUIDE.md](../../docs/WORK_USER_GUIDE.md) | guide | current | M6, M7 | «Работа» для пользователя | 2026-12-09 `eb04832` |

## 3. Признаки устаревания: что исправлено и что осталось

**Исправлено в этом PR** (подробности — в описании PR и в самих документах):

- Перечень типов в `DOCUMENT_SCHEMA.md`: 8 → 11, как в коде. Добавлена таблица типов с подписями каталога и
  шаблонами. Добавлено правило, что агент не ставит важность, не утверждает и не пишет «Актуальность».
- Старое название M12-G1 «Актуальность» → «Плановая проверка». Исправлено в `DOCUMENT_SCHEMA`, `DOCUMENT_FRESHNESS`,
  `M12_DOCUMENT_GOVERNANCE`, `DEVELOPMENT`, `UNIFIED_DOCUMENT_EDITOR` и в оглавлении.
- Версия API: в шапке `API_CONTRACTS.md` и в оглавлении теперь v0.23 (было v0.15 и v0.12). В `DEVELOPMENT.md` тоже
  (было v0.10).
- Статус в шапках ADR и документов этапов:
  - M12 слит и выложен;
  - M12-G4 слит, флаг выключен;
  - M11-A и M11-A4 слиты, на стенде выключены;
  - M13 слит и включён на стенде;
  - M13.1 выпущен (`RELEASED_WITH_KNOWN_ISSUES`);
  - адаптивный RAG слит.
- Фактические ошибки, найденные сверкой с кодом:
  - бюджет инструментов M13 — 10, а не 12;
  - «на рассмотрении», а не «на ревью»;
  - побочный эффект схемы M13 (колонка `request_key`);
  - порядок ответов 403/422/404 у «Актуальности»;
  - будущий `reviewed_at`;
  - коды ошибок подтверждения проверки;
  - 14 шаблонов и `integration` v2;
  - путь `frontend/e2e/dictation-stack.sh`;
  - источник ответа `in_review` в `GITLAB_KNOWLEDGE_WORKFLOW.md`.
- Таблица результатов тестов от 27.11 в `DEVELOPMENT.md` заменена ссылкой на числа отчёта выпуска M13.1.
- `USER_GUIDE.md` переписан под выпуск `eb04832`, со снимками стенда от 2026-12-09. «Три навыка» «Работы» → четыре
  (с «Создать задачу») в `WORK_USER_GUIDE.md`, `WORK_CHAT_SKILLS.md` и `WORK_MANAGEMENT.md`.
- В `README.md` репозитория добавлены M11–M13.1, уровни важности, «Актуальность», единый редактор и диктовка.

**Осталось (сознательно не трогали или нужно решение):**

| Где | Что | Почему не исправлено |
|---|---|---|
| `ARCHITECTURE.md` | Нет разделов о M12, M13, «Актуальности», едином редакторе, диктовке | Отдельная задача: нужен разбор архитектуры, а не правка строк; ссылки на действующие документы есть в оглавлении |
| `DECISIONS.md` | Журнал обрывается на ADR-053; раздел «Pending decisions» частично устарел; ADR M11–M13 не упомянуты | Решения не переписываются; карта ADR — в §5 ниже и в DOCUMENTATION_GOVERNANCE §1 |
| `SECURITY.md` | `local_demo` «MUST be rejected» для публичного развёртывания, а демо-стенд публичный за логином | Требование безопасности меняет только владелец; стенд — личный, синтетика |
| Сообщения сервера (`api/features.py`, `api/knowledge.py`, `services/freshness_confirm.py`) | Для M12-G1 всё ещё «Актуальность документов» | Это код, вне задачи; описано в `DOCUMENT_FRESHNESS.md` как известный долг |
| `docs/ui-v2/**` | Ссылки на макеты `screens/design/*`, которые есть только в истории `64e9c32` | Исторические спецификации |
| `M11_TRACKER_SYNC_ARCHITECTURE.md`, `WORK_MANAGEMENT.md` | Старые пути `app/tracker/*` в описании реализации | Документ сам объявляет их историческими (§13) |
| `ADR_M12_STRUCTURED_TABLES.md:7` | Ссылка на `tests/ACCEPTANCE_MATRIX.csv`, которого нет | Исторический артефакт пакета владельца |
| `DOCUMENT_TEMPLATES.md` и `TEMPLATE_HUB.md` | Пересекаются (формат шаблона и реестр) | Слияние — отдельная правка; текущие факты исправлены |
| `reports/m8-m10-remediation/07_*.md`, `11_*.md` | IP-адрес и внутреннее имя хоста личного тестового GitLab (не банка) | Исторические отчёты не переписываются; вымарывать ли — решение владельца |

## 4. Дубли и пересечения

Ни одно пересечение не требует переноса файлов; достаточно ссылок.

| Тема | Документы | Как развести |
|---|---|---|
| «Плановая проверка» и «Актуальность» | `DOCUMENT_FRESHNESS.md` (G1) и `DOCUMENT_ACTUALITY.md` (PR #43) | Разные функции; термины выровнены |
| Шаблоны | `DOCUMENT_TEMPLATES.md` и `TEMPLATE_HUB.md` | Кандидат на слияние |
| Объединённые ячейки | `DOCUMENT_TABLES.md` §4 и `ADR_M12_STRUCTURED_TABLES.md` | ADR — источник; §4 ссылается на него |
| Confluence в ответах | `EXTERNAL_RAG.md`, `ADAPTIVE_RAG.md` | Второй надстроен над первым |
| Интеграции | `INTEGRATIONS.md` (историческое), `M4_M5_INTEGRATION_READINESS.md`, `CONFLUENCE_PUBLISHING_ARCHITECTURE.md` | Действующие — два последних |
| GigaCode | `GIGACODE_MIGRATION.md` §10, `M13_GIGACODE_READINESS.md` | Второй дополняет первый |
| Уровни инструкций | `ASSISTANT_INSTRUCTIONS.md` (2 уровня), `M13_GIGACODE_READINESS.md` §1 (3), `AGENTS.md` §M13 | Разное число уровней — заметка для следующей правки |
| M13 | `ADR_M13_ORCHESTRATION.md`, `M13_AI_ASSISTANT.md` | ADR — решение, второй — контракт |
| M11 | `M11_TRACKER_SYNC_ARCHITECTURE.md` §12, `reports/m11-tracker-sync/`, `ADR_M11_OPTIONAL_TRACKER_EXTENSION.md`, `OPTIONAL_MODULES.md` | Действующая инструкция — `OPTIONAL_MODULES.md` |
| Ограничения M13.1 | `M13_1_STABILIZATION.md`, `RELEASE_READINESS.md` §5, `FINAL_HANDOFF.md` §13 | Источник — первый, отчёты — срезы |
| Задачи | `USER_GUIDE.md` §«Работа», `WORK_USER_GUIDE.md` | Руководство ссылается на второй |
| Создание и правка документа | `DOCUMENT_CREATION_WORKFLOW.md`, `UNIFIED_DOCUMENT_EDITOR.md`, `METADATA_AND_LINKS.md`, `AI_AUTHORING_CONTRACT.md`, `AI_WORKFLOWS.md` | Разные стороны одного пути |
| Графы | `KNOWLEDGE_GRAPH.md` (документы), `ENTITY_GRAPH.md` (сущности) | В оглавлении подписано «не путать» |
| Безопасность | `PRODUCTION_BLOCKERS.md`, `SECURITY.md` «Go-live gates», `SSO_RBAC_REQUIREMENTS.md` | Дополняют друг друга |

## 5. ADR

- **Журнал [DECISIONS.md](../../docs/DECISIONS.md):** ADR-001…ADR-053 (до M10 включительно).
- **ADR этапов отдельными файлами** (id в заголовке документа):
  - `ADR-M11-A` — [M11_TRACKER_SYNC_ARCHITECTURE.md](../../docs/M11_TRACKER_SYNC_ARCHITECTURE.md);
  - `ADR-M11-A4` — [ADR_M11_OPTIONAL_TRACKER_EXTENSION.md](../../docs/ADR_M11_OPTIONAL_TRACKER_EXTENSION.md);
  - `ADR-M12` — [M12_DOCUMENT_GOVERNANCE.md](../../docs/M12_DOCUMENT_GOVERNANCE.md);
  - `ADR-M12-G4` — [ADR_M12_STRUCTURED_TABLES.md](../../docs/ADR_M12_STRUCTURED_TABLES.md);
  - `ADR-M13-01` — [ADR_M13_ORCHESTRATION.md](../../docs/ADR_M13_ORCHESTRATION.md).
- **Не ADR проекта** (не путать):
  - DEMO-ADR-001…005 в синтетической базе;
  - кейс оценки KE-ADR-005;
  - «ADR» как тип документа базы знаний (`decision`) в «Истории решений».
- **Предложение.** Новые решения оформлять отдельным файлом `docs/ADR_<этап>_<тема>.md` с `type: adr` и `id`, а в
  `DECISIONS.md` добавлять одну строку-ссылку. Старые записи не переписывать.

## 6. Где лежат решения владельца, ограничения и долг

- **Текущий выпуск:**
  - [M13_1_STABILIZATION.md](../../docs/M13_1_STABILIZATION.md) — раздел «Ограничения (приняты, не скрыты)»;
  - [RELEASE_READINESS.md](../m13.1/release/RELEASE_READINESS.md) — §5.1 «Принятые ограничения», §5.3 PRE-06,
    §5.4 «Технический долг»;
  - [M13_1_RECHECK_OWNER_DECISIONS.md](../m13.1/audit/M13_1_RECHECK_OWNER_DECISIONS.md) — материал аудита, не
    меняется.
- **Прошлые этапы:**
  - `reports/m13/M13_FINAL_REMEDIATION.md` §8;
  - `reports/m12/remediation/M12_FINAL_HANDOFF.md` §5, §8 и `PRE-03_ON_LOOP_PARSING.md`;
  - `docs/M12_DOCUMENT_GOVERNANCE.md` §6;
  - `docs/DEMO_RELEASE_STATUS.md` §4 (исторический);
  - `docs/M11_TRACKER_SYNC_ARCHITECTURE.md` §9 (решения 9.1–9.7);
  - `docs/WORK_MANAGEMENT.md` (общий логин на демо).
- **Стенд и провайдеры:**
  - `docs/CLAUDE_CODE_CLI_INTEGRATION.md` (публичная ссылка за логином);
  - `docs/SPEECH_TO_TEXT.md` и `reports/voice-dictation/` (облачное распознавание на стенде).
- **Промышленное использование:**
  - [PRODUCTION_BLOCKERS.md](../../docs/PRODUCTION_BLOCKERS.md) PB-01…PB-19;
  - `SECURITY.md` «Go-live gates».
- **Открытые решения:**
  - `DECISIONS.md` «Pending decisions»;
  - `M13_GIGACODE_READINESS.md` §5;
  - вопросы в [GIGACODE_SKILLS_PLAN.md](GIGACODE_SKILLS_PLAN.md) §4 и [TAG_STUDY.md](TAG_STUDY.md) §5.

## 7. Агентные инструкции

| Файл | Было | Стало |
|---|---|---|
| `AGENTS.md` | Инварианты M5.6.2–M6, границы M13 | + раздел о документации: где смотреть; отчёты и аудиты не переписываются; Definition of Done; важность, подтверждение проверки и «Актуальность» решают люди; два набора правил; M14 не начат |
| `CLAUDE.md` | Карта до M11; команды без `assistant-eval`; «прочитать PRODUCT…» | Карта M12, T1–T4, «Актуальность», единого редактора, M13/M13.1; команды `discovery-eval`, `assistant-eval`, `core-only-check`, `docs-check`, `docs-impact`; вход через `docs/README.md` |
| `.claude/skills/` (10) | Правило «теги RU + EN», в навыке создания документа неверные типы `governance`/`adr` | Одна форма тега на понятие; 11 типов; агент не ставит `importance`; «Актуальность» — не поле файла; реестр шаблонов перечитывается сам |
| `.claude/skills/project-documentation/` | — | Новый короткий навык: Definition of Done для документации |
| `.claude/agents/m13-code-reviewer.md` | — | + пункт проверки документации |
