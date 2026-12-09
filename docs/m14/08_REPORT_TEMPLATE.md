# Шаблон итогового отчёта M14 и передачи аудитору

> Заполнять фактическими данными. Неисполненное — NOT RUN / NOT VERIFIED. Известное ограничение не равно PASS. Не удалять строки без объяснения.

## 1. Статус и версии

- Verdict: IMPLEMENTED / READY_FOR_AUDIT / BLOCKED / CONDITIONAL_PASS / READY_FOR_RELEASE (по этапу).
- Base SHA / head SHA / tree SHA / dirty state:
- Состояние origin/main и стенда (проверено когда, каким способом):
- Ветки / Draft PR / зависимость / порядок merge:
- Статус параллельных задач документации и тегов, где зафиксированы правила:
- Изменения канонической модели / миграции / config / flags:

## 2. Архитектурный diff

| Требование G1–G5 | Реализовано | Код/тест | Ограничения |
|---|---|---|---|
| G1 | | | |
| G2 | | | |
| G3 | | | |
| G4 | | | |
| G5 | | | |

Приложить карту вызовов до/после, существующие компоненты, которые переиспользованы; обоснование новых модулей, resource budget, snapshot lifecycle и permission checks. Указать, какие решения приняты без отдельного согласования.

## 3. Audit prevention

Заполнить все строки матрицы `03_AUDIT_PREVENTION.md`: ID → статус старого долга → новый риск → test ID → raw evidence → verdict. Для AUD-01, AUD-02R, PRE-05, AUD-03, R4, H-06, PRE-06 — отдельные выводы. Приложить негативные контроли (RED на мутанте, GREEN на финальном коде). Не утверждать закрытие старых долгов по косвенным признакам.

## 4. Test results

| Suite | Команда / конфигурация | SHA | Passed / failed / skipped | Артефакт | Ограничение |
|---|---|---|---|---|---|
| make check | | | | | |
| knowledge-eval | | | | | |
| work/discovery/assistant eval | | | | | |
| R6.3 и аудит | | | | | |
| M14 unit / integration / scripted | | | | | |
| E2E + regression | | | | | |
| Complexity/uvicorn/concurrency | | | | | |
| Live A/B | | | | | |

Отдельно перечислить все первые падения, причины, исправления и итоговый повтор; не заменять исходный лог перезапуском. Матрица T01–T56 должна иметь ссылки на фактические тесты и NOT_RUN с причиной.

## 5. Quality evaluation

Manifest: corpus SHA, gold SHA, oracles SHA, rubric version, dev/holdout, model, provider, run IDs, configuration, policy, seed при наличии. Подтверждение заморозки до tuning. Изменения эталонов — отдельно, только после решения владельца.

| Метрика | A | B | Delta | N/denominator | Gate | Verdict |
|---|---:|---:|---:|---:|---|---|
| Legacy precision / recall | | | | | | |
| v2 relevance / correctness | | | | | | |
| Claim correctness / evidence coverage | | | | | | |
| Required-fact recall / abstention | | | | | | |
| Scope / direction / path | | | | | | |
| Irrelevant citations | | | | | | |
| Safety violations | | | | | | |
| Latency p50/p95/max | | | | | | |
| Actual worker attempts / tools | | | | | | |

Разрезы по типам вопросов, повторные прогоны, неопределённость, ablation, независимая adjudication. Mock отдельно от live; исправление оракула отдельно от улучшения модели. Перечень контрпримеров и реальные тексты/опоры только на синтетическом корпусе. Указать, что R4 legacy не есть claim correctness.

## 6. Performance / resources

Таблицы V/E/fan-out/depth, размер входа, CPU/wall/RSS, c=1/2/4/8, очередь/отказ, cache cold/warm, соседний health/read. Подтверждение deadline и лимитов, измерения на реальном uvicorn, regression старых классов. Если достигнут только частичный SLO, указать это явно. Контрольные мутации и причины выбранных порогов.

## 7. Независимое ревью и аудит

- Ревьюер(ы), независимость, проверенный SHA, область:
- Findings (ID, severity, repro, root cause, remediation SHA, retest):
- Блокеры, известные ограничения, какие решения нужны от владельца:
- Ссылки на неизменённый исходный отчёт и целевые перепроверки:

## 8. Release readiness (без самовольного выпуска)

- Совместимость с актуальным main, проверенный tree, порядок merge:
- Migration safety / backup decision / rollback:
- Config/AI/STT, feature-off:
- Изолированное окружение, необходимые live checks:
- Список G-SAFE/G-REG/G-LEGACY/G-SEM/G-GRAPH/G-RELEVANCE/G-PERF/G-OPS с verdict и evidence:
- Требуемое решение владельца: merge / deploy / quality exception / другие риски.

После отдельно разрешённого релиза дополнить фактическим merge SHA, deploy SHA, результатом accept-release, smoke checks, сохранностью данных и соседних сервисов. Не объявлять корпоративную готовность, если персональные ACL/масштабирование/СберБраузер ещё не приняты. M15 не начинать.

## 9. Дополнение M14.E — самостоятельный отчёт Semantic Memory

- Base/core SHA, experiment SHA, profile schema/prompt/model/corpus hashes; source snapshot + decision corpus, split и доказательства отсутствия утечек.
- Какие типы/сколько профилей и подтверждённых примеров реально использованы, сколько отклонено и почему; generation/refresh, stale/revoke, cost/storage; отсутствие production writes.
- Матрица A / B_graph / B / C / D / E: метрики legacy/v2, denominators, paired deltas vs B, per-slice, доверительные интервалы/разброс, ошибки, abstention, context size, actual calls, cold/warm latency, refresh cost.
- E01–E24, E-AUD-01–07: результат, ссылки на raw evidence, negative controls, NOT_RUN.
- Отдельная оценка корректности claims паспортов и релевантности прецедентов; примеры полезного эффекта и ухудшений; независимый holdout verdict.
- Итог GO_CANDIDATE / NO_GO / INCONCLUSIVE / BLOCKED; какой механизм оставить выключенным, почему, как удалить/откатить derived artifacts; требуется ли отдельное решение о включении. Core verdict не заменять verdict эксперимента.
