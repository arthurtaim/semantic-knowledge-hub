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

Пути в отчётах обезличены: `<worktree>` — рабочая копия ветки M14, `<scratch>` — временный каталог исследования,
`<main-checkout>` — основная рабочая копия, `<home>` — домашний каталог, `<host>` — имя машины.

Не запускалось на M14.0: live-оценка (NOT VERIFIED), полный `make check`, E2E, `loop_bench`. Будущие прогоны M14 —
`eval/v2/<run_id>/`, разметка — `eval/adjudication/` (структура — R3 §5b).
