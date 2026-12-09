# Документация Semantic Knowledge Hub

Оглавление для команды. Обзор продукта и скриншоты — в [README репозитория](../README.md), итоги этапов — в
[reports/README.md](../reports/README.md). Правила для агентов разработки — [CLAUDE.md](../CLAUDE.md) и
[AGENTS.md](../AGENTS.md).

**Актуальный вход:** [Единый гид со скриншотами](USER_GUIDE.md) · [Состояние демонстрационного выпуска M8–M10](DEMO_RELEASE_STATUS.md).

Документы с пометками M4…M10 описывают систему на момент соответствующего этапа и дополнялись по ходу работы. Исторические
отчёты фиксируют результаты соответствующей ревизии, не всегда актуальное состояние стенда. Для статуса выпуска
используйте `DEMO_RELEASE_STATUS.md`, для подробностей — самые поздние отчёты и руководство конкретного модуля.

## С чего начать

| Документ | О чём |
|---|---|
| [PRODUCT.md](PRODUCT.md) | Требования к продукту: для кого, какие задачи решает |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Архитектура, адаптеры, технологические решения |
| [DECISIONS.md](DECISIONS.md) | Журнал архитектурных решений (ADR-001…053) |
| [API_CONTRACTS.md](API_CONTRACTS.md) | HTTP API; актуальная версия контракта — последний раздел (v0.12) |
| [SECURITY.md](SECURITY.md) | Требования безопасности и допущения |
| [PRODUCTION_BLOCKERS.md](PRODUCTION_BLOCKERS.md) | Что не позволяло промышленное использование прототипа |

## Пользователю

| Документ | О чём |
|---|---|
| [USER_GUIDE.md](USER_GUIDE.md) | **Начните здесь:** единый пользовательский путь, M8–M10, Claude, задачи и скриншоты |
| [DEMO_RELEASE_STATUS.md](DEMO_RELEASE_STATUS.md) | Подтверждённые возможности, ограничения, проверенные SHA и статус веток |
| [WORK_USER_GUIDE.md](WORK_USER_GUIDE.md) | «Работа»: проекты, задачи, Гант, навыки «Работы» в чате, «Создать задачу» |
| [DOCUMENT_CREATION_WORKFLOW.md](DOCUMENT_CREATION_WORKFLOW.md) | Новый документ: черновик → ревью → база знаний → публикация |
| [UNIFIED_DOCUMENT_EDITOR.md](UNIFIED_DOCUMENT_EDITOR.md) | «Редактировать»: существующий документ в той же форме, что и новый; меняются только изменённые поля, связи и служебный YAML сохраняются |
| [KNOWLEDGE_ONBOARDING.md](KNOWLEDGE_ONBOARDING.md) | Массовый импорт: ZIP, папка или файлы → проверка → черновики (руководство, безопасность, лимиты, M9/M10) |
| [ENTITY_GRAPH.md](ENTITY_GRAPH.md) | «Предметные сущности»: системы, интеграции, датасеты и связи с доказательствами (M9) |
| [RELATIONSHIP_DISCOVERY.md](RELATIONSHIP_DISCOVERY.md) | «Связи на проверке»: поиск связей, ревью, отправка через черновики, оценка (M10) |
| [TEMPLATE_HUB.md](TEMPLATE_HUB.md) | Каталог шаблонов документов |

## Как устроено

**Знания и поиск**

| Документ | О чём |
|---|---|
| [M12_DOCUMENT_GOVERNANCE.md](M12_DOCUMENT_GOVERNANCE.md) | ADR-M12: актуальность, влияние изменений, проверка качества, таблицы, история решений — решения, флаги, порядок merge |
| [DOCUMENT_SCHEMA.md](DOCUMENT_SCHEMA.md) | Схема документа: поля, статусы, жизненный цикл |
| [METADATA_AND_LINKS.md](METADATA_AND_LINKS.md) | Метаданные без YAML, WikiLinks, обратные ссылки |
| [DOCUMENT_ACTUALITY.md](DOCUMENT_ACTUALITY.md) | «Актуальность»: оценка аналитика (Не оценён / Актуален / Требует уточнения / Неактуален) с комментарием и историей — без MR и новой ревизии; фильтр каталога, контекст ассистента |
| [DOCUMENT_FRESHNESS.md](DOCUMENT_FRESHNESS.md) | M12-G1 «Плановая проверка»: сроки проверки по уровню важности, «Требует проверки», подтверждение проверки через MR |
| [DOCUMENT_QUALITY_REVIEW.md](DOCUMENT_QUALITY_REVIEW.md) | M12-G3 «Проверка качества»: замечания правил и (на синтетике) модели с проверенными цитатами; решение по каждому — за человеком |
| [DOCUMENT_IMPACT.md](DOCUMENT_IMPACT.md) | M12-G2 «Влияние изменений»: какие видимые документы, сущности и задачи может затронуть правка — с доказательствами, только чтение |
| [DECISION_HISTORY.md](DECISION_HISTORY.md) | M12-G5 «История решений»: MR текущей ревизии только при точном совпадении, ADR и явные замены `supersedes`, «неизвестно» вместо догадок |
| [DOCUMENT_TABLES.md](DOCUMENT_TABLES.md) | Таблицы в документах: редактор таблиц, выравнивание столбцов, таблицы с объединёнными ячейками (`skh-table`) |
| [ADR_M12_STRUCTURED_TABLES.md](ADR_M12_STRUCTURED_TABLES.md) | ADR M12-G4: формат `skh-table/1`, проверка, каноническая форма, объединение и разъединение, флаг `STRUCTURED_TABLES_ENABLED` |
| [ADR_M13_ORCHESTRATION.md](ADR_M13_ORCHESTRATION.md) | ADR M13: один оркестратор поверх ToolLoop и SystemToolExecutor, бюджеты «строже из двух», типы доказательств, отклонённые SDK |
| [M13_AI_ASSISTANT.md](M13_AI_ASSISTANT.md) | M13 «Ассистент 2.0»: инвентаризация, контракты, флаг `M13_ORCHESTRATION_ENABLED`, оценка `make assistant-eval` |
| [M13_1_STABILIZATION.md](M13_1_STABILIZATION.md) | M13.1 «Стабилизация ассистента»: исправления M13, независимый аудит и решения владельца, принятые ограничения и технический долг (TD-AUD-02R, PRE-05, PRE-06), готовность к выпуску |
| [DOCUMENT_TEMPLATES.md](DOCUMENT_TEMPLATES.md) | Шаблоны и генерируемый frontmatter |
| [SEARCH_SYNC_TEMPLATES.md](SEARCH_SYNC_TEMPLATES.md) | Поиск, синхронизация индекса, версии шаблонов |
| [KNOWLEDGE_GRAPH.md](KNOWLEDGE_GRAPH.md) | Граф знаний: типизированные связи и их источники |
| [MOCK_KNOWLEDGE_BASE.md](MOCK_KNOWLEDGE_BASE.md) | Синтетическая база знаний для демо и тестов |

**Ассистент**

| Документ | О чём |
|---|---|
| [ASSISTANT_INSTRUCTIONS.md](ASSISTANT_INSTRUCTIONS.md) | Политика встроенного ассистента: кто какие инструкции читает |
| [AI_WORKFLOWS.md](AI_WORKFLOWS.md) | AI-предложения с принятием по пунктам |
| [AI_AUTHORING_CONTRACT.md](AI_AUTHORING_CONTRACT.md) | Создание документа с помощью AI |
| [AI_NATIVE_TOOLS.md](AI_NATIVE_TOOLS.md) | Инструменты системы, которыми пользуется ассистент |
| [EXTERNAL_RAG.md](EXTERNAL_RAG.md) | Внешние источники из Confluence без импорта |
| [ADAPTIVE_RAG.md](ADAPTIVE_RAG.md) | Решение «искать ли в Confluence» для слабой модели |
| [SPEECH_TO_TEXT.md](SPEECH_TO_TEXT.md) | Голосовая диктовка вопросов: адаптер распознавания в браузере, настройка, приватность, браузеры |

**«Работа» (проекты и задачи)**

| Документ | О чём |
|---|---|
| [WORK_MANAGEMENT.md](WORK_MANAGEMENT.md) | Модель данных, планирование, права, производительность |
| [WORK_CHAT_SKILLS.md](WORK_CHAT_SKILLS.md) | Навыки «Работы» в чате и «Создать задачу» |
| [OPTIONAL_MODULES.md](OPTIONAL_MODULES.md) | Опциональные модули: ядро без модуля, установлен, включён; установка и удаление, независимые миграции, базы с исторической v5, откат, frontend |
| [ADR_M11_OPTIONAL_TRACKER_EXTENSION.md](ADR_M11_OPTIONAL_TRACKER_EXTENSION.md) | ADR M11-A4: Tracker Sync как опциональный модуль, сохранение исторической миграции v5 |
| [M11_TRACKER_SYNC_ARCHITECTURE.md](M11_TRACKER_SYNC_ARCHITECTURE.md) | M11: синхронизация задач с внешним трекером — архитектура, реализация M11-A, проверки T01–T24 (только тестовые трекеры, реальный не подключён) |
| [M11_SBERTRACK_DISCOVERY.md](M11_SBERTRACK_DISCOVERY.md) | M11-B: что выяснить о конкретной установке SberTrack и куда это ляжет в коде |

## Интеграция в контур банка

| Документ | О чём |
|---|---|
| [INTEGRATIONS.md](INTEGRATIONS.md) | GitHub, GitLab, Confluence DC, AI: режимы и параметры |
| [M4_M5_INTEGRATION_READINESS.md](M4_M5_INTEGRATION_READINESS.md) | Что нужно от инфраструктуры, ИБ и администраторов систем |
| [GITLAB_KNOWLEDGE_WORKFLOW.md](GITLAB_KNOWLEDGE_WORKFLOW.md) | GitLab как хранилище базы знаний: MR, ревью, синхронизация |
| [CONFLUENCE_PUBLISHING_ARCHITECTURE.md](CONFLUENCE_PUBLISHING_ARCHITECTURE.md) | Публикация документов в Confluence |
| [CONFLUENCE_MAPPING.md](CONFLUENCE_MAPPING.md) | Привязка документ → страница, версии |
| [CONFLUENCE_SYNC_RUNBOOK.md](CONFLUENCE_SYNC_RUNBOOK.md) | Регламент публикации для оператора |
| [STAGING_TEST_RUNBOOK.md](STAGING_TEST_RUNBOOK.md) | Проверка на тестовых GitLab и Confluence |
| [SSO_RBAC_REQUIREMENTS.md](SSO_RBAC_REQUIREMENTS.md) | Требования к единому входу и ролям |
| [GIGACODE_MIGRATION.md](GIGACODE_MIGRATION.md) | GigaCode как агентная среда разработки |
| [M13_GIGACODE_READINESS.md](M13_GIGACODE_READINESS.md) | M13: готовность к GigaCode — три уровня инструкций, что проверить на установке банка (без предположений об API) |
| [OPERATOR_RUNBOOKS.md](OPERATOR_RUNBOOKS.md) | Регламенты оператора: документы, шаблоны, оценка и откат поколения индекса, ссылки |

## Разработка

| Документ | О чём |
|---|---|
| [DEVELOPMENT.md](DEVELOPMENT.md) | Запуск, демо-сценарий, тестовые двойники, тесты, конфигурация, структура репозитория, API |
| [CLAUDE_CODE_CLI_INTEGRATION.md](CLAUDE_CODE_CLI_INTEGRATION.md) | Личный тестовый стенд с Claude Code CLI (только синтетика) |
| [UI_REDESIGN.md](UI_REDESIGN.md) | Задание и решения по интерфейсу v2 (исторический документ) |
| [ui-v2/specs/](ui-v2/specs/) | Спецификации интерфейса v2: визуальная система, ассистент, экраны, граф |
| [ui-v2/documents/specs/](ui-v2/documents/specs/), [ui-v2/planner/specs/](ui-v2/planner/specs/) | Спецификации «Документов» v2 и планировщика v2 |
| [superpowers/](superpowers/) | Дизайн и план последней функции («Создать задачу»), образец процесса |
| [../.claude/skills/](../.claude/skills/) | Навыки агента разработки: документы, синхронизация, шаблоны, оценка поиска |

## Официальные API

- GitLab: [repository files](https://docs.gitlab.com/api/repository_files/),
  [commits](https://docs.gitlab.com/api/commits/), [merge requests](https://docs.gitlab.com/api/merge_requests/).
- Confluence Data Center: [REST API и CQL](https://developer.atlassian.com/server/confluence/rest/),
  [версионное обновление страниц](https://developer.atlassian.com/server/confluence/rest/v1000/api-group-content-resource/).
- Claude Code: [инструкции проекта](https://code.claude.com/docs/en/memory), [настройки](https://code.claude.com/docs/en/settings).

Интеграция зависит от версий систем, установленных в банке. Учётных данных и внутренних адресов в репозитории нет.
