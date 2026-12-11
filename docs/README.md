---
type: index
status: current
tags: [docs-index]
reviewed_at: 2026-12-09
reviewed_commit: eb04832
---

# Документация Semantic Knowledge Hub

Оглавление для команды. Обзор продукта — в [README репозитория](../README.md), итоги этапов — в
[reports/README.md](../reports/README.md). Правила для агентов-разработчиков — [AGENTS.md](../AGENTS.md) и
[CLAUDE.md](../CLAUDE.md). Как устроена и когда обновляется сама документация (заголовок документа, Definition of Done,
`make docs-check`) — [DOCUMENTATION_GOVERNANCE.md](DOCUMENTATION_GOVERNANCE.md).

**Начните с** [руководства пользователя](USER_GUIDE.md) и раздела «Состояние выпуска» ниже. У каждого файла в
`docs/` есть заголовок со статусом: `current` описывает `main`, `historical` — срез прошлого. Отчёты в `reports/` —
срезы своих ревизий, их не переписывают.

## Состояние выпуска

**Выпуск:** единый `main` (2026-12-11, поручение владельца «Unified Main») — M13.1 «Стабилизация ассистента»
(`eb04832`, статус `RELEASED_WITH_KNOWN_ISSUES`), семантический импорт (PR #51), пакетное согласование (PR #54) и Core
M14 «Graph Intelligence & Evidence Reasoning» (PR #50, экспериментальный выпуск); развёрнут на демонстрационном
стенде (только синтетические данные). Подробности — [M13_1_STABILIZATION.md](M13_1_STABILIZATION.md),
[отчёт о готовности](../reports/m13.1/release/RELEASE_READINESS.md),
[KNOWLEDGE_ONBOARDING.md §10](KNOWLEDGE_ONBOARDING.md#10-семантический-импорт-ai-knowledge-onboarding-20),
[GITLAB_KNOWLEDGE_WORKFLOW.md §4b](GITLAB_KNOWLEDGE_WORKFLOW.md) и [M14_GRAPH_EVIDENCE.md](M14_GRAPH_EVIDENCE.md).

Что выпущено (по этапам, ссылки — на действующие документы):

| Этап | Возможность | Документ |
|---|---|---|
| M0–M5 | База знаний из Markdown + YAML, поиск FTS5, ассистент с проверенными цитатами, GitLab MR, публикация в Confluence | [ARCHITECTURE.md](ARCHITECTURE.md), [GITLAB_KNOWLEDGE_WORKFLOW.md](GITLAB_KNOWLEDGE_WORKFLOW.md) |
| M5.6–M5.7 | Граф документов, шаблоны с версиями, AI-предложения, внешние источники Confluence, адаптивный RAG, инструменты ассистента | [KNOWLEDGE_GRAPH.md](KNOWLEDGE_GRAPH.md), [TEMPLATE_HUB.md](TEMPLATE_HUB.md), [AI_WORKFLOWS.md](AI_WORKFLOWS.md), [ADAPTIVE_RAG.md](ADAPTIVE_RAG.md) |
| M6–M7 | «Работа»: проекты, задачи, Гант; навыки «Работы» в чате; «Создать задачу» | [WORK_USER_GUIDE.md](WORK_USER_GUIDE.md), [WORK_CHAT_SKILLS.md](WORK_CHAT_SKILLS.md) |
| M8 | Массовый импорт | [KNOWLEDGE_ONBOARDING.md](KNOWLEDGE_ONBOARDING.md) |
| M9–M10 | Граф предметных сущностей; гипотезы связей на проверке | [ENTITY_GRAPH.md](ENTITY_GRAPH.md), [RELATIONSHIP_DISCOVERY.md](RELATIONSHIP_DISCOVERY.md) |
| M11-A, M11-A4 | Синхронизация с трекером как опциональный модуль (на стенде выключен, реальный трекер не подключён) | [OPTIONAL_MODULES.md](OPTIONAL_MODULES.md), [M11_TRACKER_SYNC_ARCHITECTURE.md](M11_TRACKER_SYNC_ARCHITECTURE.md) |
| PR #18–#19 | Удобство редактора документов; уровни важности T1–T4 (ставит человек) | [DOCUMENT_TABLES.md](DOCUMENT_TABLES.md), [DOCUMENT_SCHEMA.md](DOCUMENT_SCHEMA.md) |
| M12 | Плановая проверка, влияние изменений, проверка качества, таблицы `skh-table` (флаг выключен), история решений | [M12_DOCUMENT_GOVERNANCE.md](M12_DOCUMENT_GOVERNANCE.md) |
| M13, M13.1 | «Ассистент 2.0»: навыки, оркестратор, трассировка ответа; стабилизация | [M13_AI_ASSISTANT.md](M13_AI_ASSISTANT.md), [M13_1_STABILIZATION.md](M13_1_STABILIZATION.md) |
| PR #41, #43, #44 | Голосовая диктовка; «Актуальность» (оценка аналитика); единый редактор | [SPEECH_TO_TEXT.md](SPEECH_TO_TEXT.md), [DOCUMENT_ACTUALITY.md](DOCUMENT_ACTUALITY.md), [UNIFIED_DOCUMENT_EDITOR.md](UNIFIED_DOCUMENT_EDITOR.md) |
| PR #51 | Семантический импорт: AI-режим массового импорта с фоновым анализом, смысловыми профилями, сверкой пакета и предварительным графом | [KNOWLEDGE_ONBOARDING.md §10](KNOWLEDGE_ONBOARDING.md#10-семантический-импорт-ai-knowledge-onboarding-20) |
| PR #54 | Пакетное согласование: массовое назначение важности T1–T4 человеком, «Готовая документация», согласование пакета одним действием и **один** GitLab MR на пакет, одна синхронизация после merge | [GITLAB_KNOWLEDGE_WORKFLOW.md §4b](GITLAB_KNOWLEDGE_WORKFLOW.md), [KNOWLEDGE_ONBOARDING.md §11](KNOWLEDGE_ONBOARDING.md) |
| M14 (Core), PR #50 | Ассистент использует граф сущностей и граф документов: связи, пути и потоки данных из снимка читателя, доказательства с цитатами и пометками «вывод» / «неизвестно». Экспериментальный выпуск, флаг `M14_GRAPH_EVIDENCE_ENABLED`; Semantic Memory (смысловые профили) выключена | [M14_GRAPH_EVIDENCE.md](M14_GRAPH_EVIDENCE.md), [ADR_M14_GRAPH_EVIDENCE.md](ADR_M14_GRAPH_EVIDENCE.md) |

Настройки демонстрационного стенда, которые отличаются от значений по умолчанию: модель — Claude Code CLI
(эксперимент, только синтетика); M13 включён; диктовка `web_speech` с облачным распознаванием браузера (решение
владельца); база знаний читается из синтетического проекта GitLab; семантический импорт анализирует до 50 файлов
пакета (`ONBOARDING_AI_ITEMS`, по умолчанию 20), по одному вызову модели одновременно; Core M14 включён
(`M14_GRAPH_EVIDENCE_ENABLED=true`). Смысловые профили M14 (Semantic Memory), таблицы `skh-table` и синхронизация с
трекером выключены.

**Ограничения и технический долг** выпуска — [M13_1_STABILIZATION.md](M13_1_STABILIZATION.md#ограничения-приняты-не-скрыты)
и [RELEASE_READINESS.md §5](../reports/m13.1/release/RELEASE_READINESS.md#5-ограничения-технический-долг-временные-тесты);
долг вне M13.1 — PRE-07: сообщения сервера называют «Плановую проверку» прежним именем «Актуальность документов»
([DOCUMENT_FRESHNESS.md](DOCUMENT_FRESHNESS.md), [M12_DOCUMENT_GOVERNANCE.md §6](M12_DOCUMENT_GOVERNANCE.md#6-риски-и-ограничения));
до промышленного использования — [PRODUCTION_BLOCKERS.md](PRODUCTION_BLOCKERS.md).

**M14** (Graph Intelligence, Evidence-grounded Assistant & Semantic Memory): требования редакции 2.0 —
[M14_REQUIREMENTS.md](M14_REQUIREMENTS.md) (полный пакет в [m14/](m14/00_START_HERE.md)). Core M14 влит в `main`
2026-12-11 как **экспериментальный выпуск** (поручение владельца «Unified Main»): [M14_GRAPH_EVIDENCE.md](M14_GRAPH_EVIDENCE.md),
решение [ADR_M14_GRAPH_EVIDENCE.md](ADR_M14_GRAPH_EVIDENCE.md), отчёт [reports/m14/M14_REPORT.md](../reports/m14/M14_REPORT.md),
baseline M14.0 — [reports/m14/M14_BASELINE.md](../reports/m14/M14_BASELINE.md). Независимый аудит `b16b88b`
(2026-12-09) — BLOCKED; стабилизация M14.1 — [reports/m14.1/M14_1_STABILIZATION_REPORT.md](../reports/m14.1/M14_1_STABILIZATION_REPORT.md);
приёмка к экспериментальному выпуску, состояние критических дефектов аудита и принятые ограничения —
[reports/m14.1/M14_FINAL_ACCEPTANCE.md](../reports/m14.1/M14_FINAL_ACCEPTANCE.md). Повторного независимого аудита не
было; исторические целевые метрики качества не достигнуты, live — только ограниченные диагностические серии.
Эксперимент Semantic Memory ([M14_SEMANTIC_PROFILES.md](M14_SEMANTIC_PROFILES.md), INCONCLUSIVE) выключен; M14.2 и M15
не начаты. Решения владельца по тегам —
[M14_REQUIREMENTS.md §3.1](M14_REQUIREMENTS.md#31-теги-и-алиасы-2026-12-09-по-итогам-tag_studymd), исследование —
[reports/docs-governance/TAG_STUDY.md](../reports/docs-governance/TAG_STUDY.md).

Прежняя сводка выпуска M8–M10 (30.11) — [DEMO_RELEASE_STATUS.md](DEMO_RELEASE_STATUS.md), историческая.

## С чего начать

| Документ | О чём |
|---|---|
| [PRODUCT.md](PRODUCT.md) | Исходные требования MVP (историческое): для кого и какие задачи решает продукт |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Архитектура, адаптеры, технологические решения |
| [DECISIONS.md](DECISIONS.md) | Журнал архитектурных решений ADR-001…053; ADR этапов M11–M13 — отдельными файлами ниже |
| [API_CONTRACTS.md](API_CONTRACTS.md) | HTTP API; действующая версия контракта — v0.23, разделы накопительные |
| [SECURITY.md](SECURITY.md) | Требования безопасности и допущения |
| [PRODUCTION_BLOCKERS.md](PRODUCTION_BLOCKERS.md) | Что мешает промышленному использованию прототипа |

## Пользователю

| Документ | О чём |
|---|---|
| [USER_GUIDE.md](USER_GUIDE.md) | **Начните здесь:** единое руководство со скриншотами текущего выпуска |
| [WORK_USER_GUIDE.md](WORK_USER_GUIDE.md) | «Работа»: проекты, задачи, Гант, навыки «Работы» в чате, «Создать задачу» |
| [DOCUMENT_CREATION_WORKFLOW.md](DOCUMENT_CREATION_WORKFLOW.md) | Новый документ: черновик → ревью → база знаний → публикация |
| [UNIFIED_DOCUMENT_EDITOR.md](UNIFIED_DOCUMENT_EDITOR.md) | «Редактировать»: существующий документ в той же форме, что и новый; меняются только изменённые поля, связи и служебный YAML сохраняются |
| [KNOWLEDGE_ONBOARDING.md](KNOWLEDGE_ONBOARDING.md) | Массовый импорт: ZIP, папка или файлы → проверка → черновики (руководство, безопасность, лимиты, M9/M10); §10 — семантический импорт (AI-профили, сверка пакета, предварительный граф, массовое принятие) |
| [ENTITY_GRAPH.md](ENTITY_GRAPH.md) | «Предметные сущности»: системы, интеграции, датасеты и связи с доказательствами (M9) |
| [RELATIONSHIP_DISCOVERY.md](RELATIONSHIP_DISCOVERY.md) | «Связи на проверке»: поиск связей, ревью, отправка через черновики, оценка (M10) |
| [TEMPLATE_HUB.md](TEMPLATE_HUB.md) | Каталог шаблонов документов |
| [DEMO_RELEASE_STATUS.md](DEMO_RELEASE_STATUS.md) | Историческое: сводка выпуска M8–M10 на 30.11.2026 |

## Как устроено

**Знания и поиск**

| Документ | О чём |
|---|---|
| [DOCUMENT_SCHEMA.md](DOCUMENT_SCHEMA.md) | Схема документа: поля, типы, статусы, важность T1–T4, жизненный цикл |
| [M12_DOCUMENT_GOVERNANCE.md](M12_DOCUMENT_GOVERNANCE.md) | ADR-M12: плановая проверка, влияние изменений, проверка качества, таблицы, история решений — решения, флаги, порядок merge |
| [METADATA_AND_LINKS.md](METADATA_AND_LINKS.md) | Метаданные без YAML, WikiLinks, обратные ссылки |
| [DOCUMENT_ACTUALITY.md](DOCUMENT_ACTUALITY.md) | «Актуальность»: оценка аналитика (Не оценён / Актуален / Требует уточнения / Неактуален) с комментарием и историей — без MR и новой ревизии; фильтр каталога, контекст ассистента |
| [DOCUMENT_FRESHNESS.md](DOCUMENT_FRESHNESS.md) | M12-G1 «Плановая проверка»: сроки проверки по уровню важности, «Требует проверки», подтверждение проверки через MR |
| [DOCUMENT_QUALITY_REVIEW.md](DOCUMENT_QUALITY_REVIEW.md) | M12-G3 «Проверка качества»: замечания правил и (на синтетике) модели с проверенными цитатами; решение по каждому — за человеком |
| [DOCUMENT_IMPACT.md](DOCUMENT_IMPACT.md) | M12-G2 «Влияние изменений»: какие видимые документы, сущности и задачи может затронуть правка — с доказательствами, только чтение |
| [DECISION_HISTORY.md](DECISION_HISTORY.md) | M12-G5 «История решений»: MR текущей ревизии только при точном совпадении, ADR и явные замены `supersedes`, «неизвестно» вместо догадок |
| [DOCUMENT_TABLES.md](DOCUMENT_TABLES.md) | Таблицы в документах: редактор таблиц, выравнивание столбцов, таблицы с объединёнными ячейками (`skh-table`) |
| [ADR_M12_STRUCTURED_TABLES.md](ADR_M12_STRUCTURED_TABLES.md) | ADR M12-G4: формат `skh-table/1`, проверка, каноническая форма, объединение и разъединение, флаг `STRUCTURED_TABLES_ENABLED` |
| [DOCUMENT_TEMPLATES.md](DOCUMENT_TEMPLATES.md) | Формат файла шаблона и генерируемый frontmatter |
| [SEARCH_SYNC_TEMPLATES.md](SEARCH_SYNC_TEMPLATES.md) | Поиск, синхронизация индекса, версии шаблонов |
| [KNOWLEDGE_GRAPH.md](KNOWLEDGE_GRAPH.md) | Граф документов: типизированные связи и их источники (не путать с графом сущностей M9) |
| [M14_REQUIREMENTS.md](M14_REQUIREMENTS.md) | Требования M14 (редакция 2.0; реализация — M14_GRAPH_EVIDENCE.md): осмысленное использование графа агентом, ответы с проверяемыми доказательствами, эксперимент Semantic Memory; полный пакет — [m14/](m14/00_START_HERE.md) |
| [MOCK_KNOWLEDGE_BASE.md](MOCK_KNOWLEDGE_BASE.md) | Синтетическая база знаний для демо и тестов |

**Ассистент**

| Документ | О чём |
|---|---|
| [ADR_M13_ORCHESTRATION.md](ADR_M13_ORCHESTRATION.md) | ADR-M13-01: один оркестратор поверх ToolLoop и SystemToolExecutor, бюджеты «строже из двух», типы доказательств, отклонённые SDK |
| [M14_GRAPH_EVIDENCE.md](M14_GRAPH_EVIDENCE.md) | M14: операции `graph_inspect` по графам документов и сущностей, специалист связей, повторная проверка перед ответом, рамка вопроса, контракт утверждение–доказательство, T20, PRE-05/PRE-08…12/AUD-03, флаг `M14_GRAPH_EVIDENCE_ENABLED`, оценка `make m14-eval` |
| [M14_1_EVALUATION.md](M14_1_EVALUATION.md) | M14.1: методика оценки v2.1 (`skh-m14-eval/2.1`) — исправления EV-01…EV-19, классы цитат и классы ответа, утверждения на уровне ответа и сервера, строгое совпадение, отказ, ошибки в знаменателях, агрегация с интервалами, время по стадиям, фиксация MANIFEST, независимый holdout, live-оценка с бюджетом вызовов; `make m14-eval`, `make m14-eval-freeze` |
| [M14_SEMANTIC_PROFILES.md](M14_SEMANTIC_PROFILES.md) | Эксперимент M14.E1: семантические паспорта систем проекции и объявленных людьми областей — производное знание, не цитаты; флаг `M14_SEMANTIC_PROFILES_ENABLED`; вердикт INCONCLUSIVE |
| [ADR_M14_GRAPH_EVIDENCE.md](ADR_M14_GRAPH_EVIDENCE.md) | ADR-M14-01 (принят 2026-12-09): графовые операции M14 внутри `graph_inspect` над двумя существующими проекциями, один снимок на workflow, допуск рёбер по статусу, аддитивный контракт claim/evidence; отклонены графовая СУБД, GraphRAG, эмбеддинги |
| [M13_AI_ASSISTANT.md](M13_AI_ASSISTANT.md) | M13 «Ассистент 2.0»: навыки, контракты, флаг `M13_ORCHESTRATION_ENABLED`, оценка `make assistant-eval` |
| [M13_1_STABILIZATION.md](M13_1_STABILIZATION.md) | M13.1: исправления M13, решения владельца, принятые ограничения и технический долг (TD-AUD-02R, PRE-05, AUD-03); выпущен 2026-12-09 |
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
| [M11_TRACKER_SYNC_ARCHITECTURE.md](M11_TRACKER_SYNC_ARCHITECTURE.md) | ADR M11-A: синхронизация задач с внешним трекером — архитектура, реализация, проверки T01–T24 (только тестовые трекеры) |
| [M11_SBERTRACK_DISCOVERY.md](M11_SBERTRACK_DISCOVERY.md) | M11-B (не начат): что выяснить о конкретной установке SberTrack и куда это ляжет в коде |

## Интеграция в контур банка

| Документ | О чём |
|---|---|
| [M4_M5_INTEGRATION_READINESS.md](M4_M5_INTEGRATION_READINESS.md) | Что нужно от инфраструктуры, ИБ и администраторов систем |
| [INTEGRATIONS.md](INTEGRATIONS.md) | Историческое: исходные принципы интеграций GitHub / GitLab / Confluence / AI |
| [GITLAB_KNOWLEDGE_WORKFLOW.md](GITLAB_KNOWLEDGE_WORKFLOW.md) | GitLab как хранилище базы знаний: MR, ревью, синхронизация |
| [CONFLUENCE_PUBLISHING_ARCHITECTURE.md](CONFLUENCE_PUBLISHING_ARCHITECTURE.md) | Публикация документов в Confluence |
| [CONFLUENCE_MAPPING.md](CONFLUENCE_MAPPING.md) | Привязка документ → страница, версии |
| [CONFLUENCE_SYNC_RUNBOOK.md](CONFLUENCE_SYNC_RUNBOOK.md) | Регламент публикации для оператора |
| [STAGING_TEST_RUNBOOK.md](STAGING_TEST_RUNBOOK.md) | Проверка на тестовых GitLab и Confluence |
| [SSO_RBAC_REQUIREMENTS.md](SSO_RBAC_REQUIREMENTS.md) | Требования к единому входу и ролям |
| [GIGACODE_MIGRATION.md](GIGACODE_MIGRATION.md) | План: GigaCode как агентная среда разработки |
| [M13_GIGACODE_READINESS.md](M13_GIGACODE_READINESS.md) | M13: готовность к GigaCode — уровни инструкций, что проверить на установке банка (без предположений об API) |
| [OPERATOR_RUNBOOKS.md](OPERATOR_RUNBOOKS.md) | Регламенты оператора: документы, шаблоны, оценка и откат поколения индекса, ссылки |

## Разработка

| Документ | О чём |
|---|---|
| [DEVELOPMENT.md](DEVELOPMENT.md) | Запуск, демо-сценарий, тестовые двойники, тесты, конфигурация, структура репозитория |
| [DOCUMENTATION_GOVERNANCE.md](DOCUMENTATION_GOVERNANCE.md) | Проектная документация: где что лежит, заголовок документа, Definition of Done, `make docs-check` / `make docs-impact` |
| [CLAUDE_CODE_CLI_INTEGRATION.md](CLAUDE_CODE_CLI_INTEGRATION.md) | Личный тестовый стенд с Claude Code CLI (только синтетика) |
| [UI_REDESIGN.md](UI_REDESIGN.md) | Задание и решения по интерфейсу v2 (исторический документ) |
| [ui-v2/specs/](ui-v2/specs/) | Исторические спецификации интерфейса v2: визуальная система, ассистент, экраны, граф |
| [ui-v2/documents/specs/](ui-v2/documents/specs/), [ui-v2/planner/specs/](ui-v2/planner/specs/) | Исторические спецификации «Документов» v2 и планировщика v2 |
| [superpowers/](superpowers/) | Исторические дизайн и планы реализации («Создать задачу», M8, M9–M10) |
| [../.claude/skills/](../.claude/skills/) | Навыки агента-разработчика: проектная документация, документы базы, синхронизация, шаблоны, оценка поиска, граф |

## Официальные API

- GitLab: [repository files](https://docs.gitlab.com/api/repository_files/),
  [commits](https://docs.gitlab.com/api/commits/), [merge requests](https://docs.gitlab.com/api/merge_requests/).
- Confluence Data Center: [REST API и CQL](https://developer.atlassian.com/server/confluence/rest/),
  [версионное обновление страниц](https://developer.atlassian.com/server/confluence/rest/v1000/api-group-content-resource/).
- Claude Code: [инструкции проекта](https://code.claude.com/docs/en/memory), [настройки](https://code.claude.com/docs/en/settings).

Интеграция зависит от версий систем, установленных в банке. Учётных данных и внутренних адресов в репозитории нет.
