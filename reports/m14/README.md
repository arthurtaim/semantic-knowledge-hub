# reports/m14 — материалы M14

Срезы на свои даты; не переписываются ([правила](../../docs/DOCUMENTATION_GOVERNANCE.md#3-отчёты-аудиты-и-решения-владельца)).
Требования — [docs/M14_REQUIREMENTS.md](../../docs/M14_REQUIREMENTS.md), архитектурное решение —
[docs/ADR_M14_GRAPH_EVIDENCE.md](../../docs/ADR_M14_GRAPH_EVIDENCE.md).

| Путь | Что это |
|---|---|
| [M14_BASELINE.md](M14_BASELINE.md) | Отчёт M14.0 «Discovery & Baseline» (2026-12-09): архитектура как есть, применимость контрактов, уроки аудитов, baseline, методика, решения владельца |
| [M14_PLAN.md](M14_PLAN.md) | Предлагаемая структура PR, стадии, зависимости, риски |
| [discovery/](discovery/) | Исследования R1–R5 (код `5e96f7e`); `probes/`, `scripts/`, `data/`, `measure_graphs.py` — read-only пробы и их выход |
| [eval/controls/](eval/controls/) | Контрольные тесты M14.0 (`backend/tests/test_m14_0_baseline_controls.py`): проверка мутантами, плагин и журнал |
| [eval/legacy/m14-0-5e96f7e/](eval/legacy/m14-0-5e96f7e/) | Сырые результаты детерминированного baseline: `knowledge-eval`, `work-eval`, `discovery-eval`, `assistant-eval` mock (M13 и старый путь), R6.3 mock, `kb_validate`, целевые pytest (junit), манифест sha256 входов, `run_baselines.sh`, `run_pytests.sh`, окружение |
| [M14_REPORT.md](M14_REPORT.md) | Итоговый отчёт реализации M14 (2026-12-09, код `fa81a8d`): статусы, audit prevention, тесты, качество A / B_graph / B / C, производительность, ревью, готовность, вердикт M14.E |
| [eval/dev.json](eval/dev.json), [eval/dev.md](eval/dev.md), [eval/dev_cases.csv](eval/dev_cases.csv) | `make m14-eval`: gold-v2 dev (80 кейсов), конфигурации A / B_graph / B / C, mock; манифест (commit, dirty, хэши корпуса и кейсов) — `meta` в JSON |
| [eval/holdout.json](eval/holdout.json), [eval/holdout.md](eval/holdout.md), [eval/holdout_cases.csv](eval/holdout_cases.csv) | То же на holdout (40 кейсов), отдельно от dev |
| [eval/bench.jsonl](eval/bench.jsonl) | `make m14-bench`: хаб / цикл / документ ~500 КБ, M13 и M14, c = 1 / 2 / 4 / 8, по 3 повтора, задержка соседнего запроса, CPU и RSS сервера |
| [eval/legacy/m14-final-fa81a8d/](eval/legacy/m14-final-fa81a8d/) | Legacy-оценки на финальном коде M14: `knowledge-eval`, `work-eval`, `discovery-eval`, `assistant-eval` mock (флаг M14 выкл. и вкл.), R6.3 mock, `kb_validate`, `run_legacy.sh`, окружение |

Пути в отчётах обезличены: `<worktree>` — рабочая копия ветки M14, `<scratch>` — временный каталог исследования,
`<main-checkout>` — основная рабочая копия, `<home>` — домашний каталог, `<host>` — имя машины.

Не запускалось на M14.0: live-оценка (NOT VERIFIED), полный `make check`, E2E, `loop_bench`. Будущие прогоны M14 —
`eval/v2/<run_id>/`, разметка — `eval/adjudication/` (структура — R3 §5b).

Реализация M14 (после M14.0): прогоны лежат прямо в `eval/` (`make m14-eval`, `make m14-bench`), а не в `eval/v2/<run_id>/`, как предполагал R3 §5b. Gold-v2 — в `fixtures/eval/m14_gold_v2/` (`RUBRIC.md`, `ANNOTATION_LOG.md`): разметка сделана в отдельном контексте, она не слепая и не независимая человеческая. Live-оценка, конфигурации D/E и независимый аудит не выполнялись.
