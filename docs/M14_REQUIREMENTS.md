---
id: SKH-M14-REQ
type: requirements
status: proposed
milestones: [M14]
components: [graph, assistant, search, evaluation, security, ui, agents]
tags: [graph-intelligence, evidence, semantic-memory]
related: [ENTITY_GRAPH.md, RELATIONSHIP_DISCOVERY.md, KNOWLEDGE_GRAPH.md, M13_AI_ASSISTANT.md, M13_1_STABILIZATION.md, DOCUMENTATION_GOVERNANCE.md]
---

# M14 — Graph Intelligence, Evidence-grounded Assistant & Semantic Memory: требования

> **Состояние.** Требования включены в репозиторий 2026-12-09. Реализации нет; идёт этап **M14.0 — Discovery &
> Baseline** (исследование и исходные измерения, без изменения production-кода). Merge и deploy программных
> изменений M14 — только по отдельному разрешению владельца.

Этот документ — вход в требования: откуда они, как их читать, решения владельца и сверка с репозиторием. Сами
требования — полный текст пакета владельца в [m14/](m14/00_START_HERE.md). Этот документ их **не заменяет и не
сокращает**: при любом расхождении действует текст пакета.

## 1. Источник и неизменность

Пакет владельца «M14 — Graph Intelligence & Evidence-grounded Assistant», **редакция 2.0 от 09.12.2026**, архив
`M14_Graph_Intelligence_Task_v2.zip` (66 285 байт, SHA-256
`c54a0a502601b58f8ac6bcdcbce8d094583384342efdb96d11ed1f8b95c8f0e9`). Десять документов скопированы в
`docs/m14/` побайтно, без правок и без заголовка метаданных.

| Документ | Назначение (по `00_START_HERE.md`) | Строк | SHA-256 |
|---|---|---:|---|
| [00_START_HERE.md](m14/00_START_HERE.md) | Как пользоваться пакетом, приоритет требований, изменения редакции 2.0 | 35 | `a4901c36abed42b6…` |
| [01_MASTER_TASK.md](m14/01_MASTER_TASK.md) | Главное задание: цели, M14.0, G1–G5, что не входит, инварианты, G6 (M14.E) | 92 | `8c236e007b470ff9…` |
| [02_ARCHITECTURE_CONTRACTS.md](m14/02_ARCHITECTURE_CONTRACTS.md) | Контракты графового поиска и доказательности, снимок, ресурсы, хранение | 97 | `ec66a3ef89c91ac4…` |
| [03_AUDIT_PREVENTION.md](m14/03_AUDIT_PREVENTION.md) | Причины дефектов M13.1 и обязательные контрмеры | 62 | `cce757a505856e4b…` |
| [04_EVALUATION_AND_GATES.md](m14/04_EVALUATION_AND_GATES.md) | Метрики, legacy и gold-v2, A/B, release gates | 88 | `18d68b0ce498ffd7…` |
| [05_TEST_MATRIX.md](m14/05_TEST_MATRIX.md) | Сценарии T01–T56, нагрузка, регрессия, E01–E24 | 101 | `38d5a194fa0b55d9…` |
| [06_IMPLEMENTATION_AND_RELEASE.md](m14/06_IMPLEMENTATION_AND_RELEASE.md) | Этапы M14.0–M14.6, PR, аудит, merge и deploy, ветка M14.E | 72 | `892d256f58bff5ce…` |
| [07_SOURCE_REGISTER.md](m14/07_SOURCE_REGISTER.md) | Проверенные источники, исторические цифры, неопределённости | 55 | `f4d13c69a66f40aa…` |
| [08_REPORT_TEMPLATE.md](m14/08_REPORT_TEMPLATE.md) | Формат отчёта разработчика и передачи аудитору | 92 | `a881665dbd2e5c0e…` |
| [09_SEMANTIC_MEMORY_EXPERIMENT.md](m14/09_SEMANTIC_MEMORY_EXPERIMENT.md) | M14.E: семантические паспорта, экспертные прецеденты, эксперимент | 155 | `39547fb98e1f29c7…` |

Правила:

- Тексты в `docs/m14/` не редактируются. Изменение требований — новая редакция от владельца (новые файлы и
  обновление этого документа), а не правка старой.
- Внутри пакета документы названы номерами (`01`, `03`, `09` …) — это файлы `docs/m14/`.
- Расхождения пакета с фактическим кодом фиксируются в отчётах M14 (`reports/m14/`), а не исправлением пакета.
- Идентификаторы требований сохраняются во всех материалах M14: G1–G6, G-SAFE / G-REG / G-LEGACY / G-SEM /
  G-GRAPH / G-RELEVANCE / G-PERF / G-OPS, G-MEM, строки матрицы `03`, T01–T56, E01–E24, E-AUD-01…07.

## 2. Как читать

Сначала [00](m14/00_START_HERE.md) и [01](m14/01_MASTER_TASK.md) целиком, затем нормативные приложения
[02](m14/02_ARCHITECTURE_CONTRACTS.md)–[05](m14/05_TEST_MATRIX.md) для своей части, порядок работ и выпуска —
[06](m14/06_IMPLEMENTATION_AND_RELEASE.md), источники — [07](m14/07_SOURCE_REGISTER.md), формат отчёта —
[08](m14/08_REPORT_TEMPLATE.md). Эксперимент Semantic Memory — [09](m14/09_SEMANTIC_MEMORY_EXPERIMENT.md); он
дополняет 01–06 и не отменяет их ограничений. Чтение одного файла недостаточно (`00`).

Где опора в текущей системе: граф сущностей M9 — [ENTITY_GRAPH.md](ENTITY_GRAPH.md), граф документов —
[KNOWLEDGE_GRAPH.md](KNOWLEDGE_GRAPH.md), гипотезы связей M10 — [RELATIONSHIP_DISCOVERY.md](RELATIONSHIP_DISCOVERY.md),
оркестрация M13 — [M13_AI_ASSISTANT.md](M13_AI_ASSISTANT.md) и [ADR_M13_ORCHESTRATION.md](ADR_M13_ORCHESTRATION.md),
стабилизация и долги M13.1 — [M13_1_STABILIZATION.md](M13_1_STABILIZATION.md), «Актуальность» —
[DOCUMENT_ACTUALITY.md](DOCUMENT_ACTUALITY.md).

## 3. Решения владельца

### 3.1. Теги и алиасы (2026-12-09, по итогам [TAG_STUDY.md](../reports/docs-governance/TAG_STUDY.md))

- Алиасы исследуются только в рамках экспериментального Semantic Memory (M14.E).
- Существующий корпус документов не переписывается.
- Теги не являются доказательством принадлежности к предметной области.
- Теги не являются доказательством отношений графа.
- Предметный словарь принадлежит команде базы знаний.
- Идентичность понятия не зависит от языка.

### 3.2. Порядок работ (2026-12-09)

- M14 ведётся по редакции 2.0. Первым выполняется M14.0 — в отдельной ветке от актуального `main` и в
  изолированном worktree; результат — отчёт для проверки архитектурных решений до основной реализации.
- Новый граф или параллельная RAG-система — только с архитектурным обоснованием (ADR) и решением владельца.
- Semantic Memory (M14.E) не внедряется раньше фиксации baseline core M14.
- Работы по архиву аудита M12 и навыкам GigaCode идут отдельно и не смешиваются с M14.
- Merge и deploy программных изменений M14 — только после отдельного разрешения. M15 не начинается.

## 4. Сверка пакета с репозиторием на момент включения

Пакет готовился по релизу `eb04832` и прямо требует сверки на M14.0 (`00`, `07`). На 2026-12-09:

| Утверждение пакета | Факт | Где |
|---|---|---|
| Последний подтверждённый релиз — M13.1 `eb04832` | Код `main` совпадает с `eb04832`; после него вошла только документация (PR #45 и следующий за ним) | [README.md](README.md#состояние-выпуска) |
| Задача по документации и тегам не подтверждена (`01` §3 п. 1, `07`) | Выполнена: порядок ведения документации — [DOCUMENTATION_GOVERNANCE.md](DOCUMENTATION_GOVERNANCE.md); исследование тегов — [TAG_STUDY.md](../reports/docs-governance/TAG_STUDY.md); решения владельца — §3.1 | PR #45 |
| PR #41–#44 сохранены; на стенде `claude_cli`, `web_speech`, облачное распознавание, M13 включён | Подтверждено: стенд на `eb04832`, флаги те же (проверка только чтением 2026-12-09) | [README.md](README.md#состояние-выпуска) |

Остальные расхождения с кодом — результат M14.0: `reports/m14/`.

## 5. Где появятся результаты M14

- `reports/m14/` — отчёты этапов (в том числе `M14_BASELINE.md`), материалы оценки `reports/m14/eval/` (manifest,
  замороженный legacy, gold-v2, сырые результаты), материалы независимого аудита `reports/m14/audit/`
  (неизменяемые, [DOCUMENTATION_GOVERNANCE.md §3](DOCUMENTATION_GOVERNANCE.md#3-отчёты-аудиты-и-решения-владельца)).
- Архитектурные решения — `docs/ADR_M14_*.md` с id `ADR-M14-…`.
- Этот документ остаётся входной точкой; после реализации появится документ этапа со статусом `current`.
