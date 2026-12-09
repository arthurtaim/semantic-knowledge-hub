# M14 — реестр исходных материалов

Источники проверены по GitHub на закреплённом релизном SHA `eb04832` (исторический релиз, не заявление об актуальном head). Подготовка пакета: чтение существующей документации и выборочных сигнатур исходников; полного line-by-line code audit, нового запуска eval или проверки стенда не было. Перед реализацией требуется M14.0. Ссылки ниже ведут к частному репозиторию и требуют имеющихся прав.

## Документы, проверенные при подготовке

| Источник | Что использовано |
|---|---|
| [docs/ENTITY_GRAPH.md](https://github.com/arthurtaim/semantic-knowledge-hub/blob/eb04832/docs/ENTITY_GRAPH.md) | M9: онтология, стабильные IDs, статусы, provenance, снимок/кэш, graph diagnostics и ограничения |
| [docs/RELATIONSHIP_DISCOVERY.md](https://github.com/arthurtaim/semantic-knowledge-hub/blob/eb04832/docs/RELATIONSHIP_DISCOVERY.md) | M10: кандидаты, человека в review, общая проверка отрицания, scope, quote, ID и правила публикации |
| [docs/M13_1_STABILIZATION.md](https://github.com/arthurtaim/semantic-knowledge-hub/blob/eb04832/docs/M13_1_STABILIZATION.md) | Релизные инварианты, известные долги, конфигурация, AUD-01/02/14 и PRE-06 |
| [reports/m13.1/QUALITY_EVALUATION.md](https://github.com/arthurtaim/semantic-knowledge-hub/blob/eb04832/reports/m13.1/QUALITY_EVALUATION.md) | Legacy R4, методика, промежуточные live-прогоны, неполный gold, исправление выводов после аудита |
| [reports/m13.1/audit/M13_1_INDEPENDENT_AUDIT.md](https://github.com/arthurtaim/semantic-knowledge-hub/blob/eb04832/reports/m13.1/audit/M13_1_INDEPENDENT_AUDIT.md) | §2 оценка цитат; §3 доступность; §4 PRE-05; §7 AUD-01…13; §8 предложения |
| [reports/m13.1/audit/M13_1_TARGETED_RECHECK.md](https://github.com/arthurtaim/semantic-knowledge-hub/blob/eb04832/reports/m13.1/audit/M13_1_TARGETED_RECHECK.md) | Целевая перепроверка, AUD-01 закрыт, AUD-02R, AUD-14 |
| [reports/m13.1/audit/M13_1_RECHECK_OWNER_DECISIONS.md](https://github.com/arthurtaim/semantic-knowledge-hub/blob/eb04832/reports/m13.1/audit/M13_1_RECHECK_OWNER_DECISIONS.md) | Решения по остатку атрибуции, порогам и интеграции |
| [reports/m13.1/FINAL_HANDOFF.md](https://github.com/arthurtaim/semantic-knowledge-hub/blob/eb04832/reports/m13.1/FINAL_HANDOFF.md) | Контракты R1–R6, тесты, прошлые E2E, R6.3, legacy latency |

Из пользовательских отчётов в диалоге: финальная интеграция #35–#40, релиз `eb04832`, PRE-06, test counts, стендовые проверки M13/актуальности/редактора/STT, ограничения MR и локальной диктовки. Наличие задачи по обновлению документации/тегов установлено, завершение пока не подтверждено.

## Исходники и тесты для обязательной инспекции M14.0

На релизной версии проверены наличие и ключевые сигнатуры:

- `backend/app/services/entity_graph.py`: `EntityGraph`, `EvidenceRef`, `build_entity_graph`, `restrict`, `EntityGraphService.graph`;
- `backend/app/orchestration/engine.py`: `WorkflowOrchestrator`, `_plan`, `_run_level`, `_assemble`, `_synthesize`, `timed_snapshot`, `budget_contract`;
- `backend/app/domain/workflow.py`: `EvidenceItem`, `ClaimInfo`, `LinkInfo`, `ScopeStatement`, `WorkflowResult`;
- `backend/app/orchestration/specialists/research.py`: `research`, `best_quotes`, `_expand_by_subject`;
- `backend/app/orchestration/focus.py`: `QuestionFocus`, `question_focus`, `_Selector`, `apply_focus`;
- `backend/app/orchestration/compose.py`: `citation_for`, `compose`, `SourceActuality`;
- `backend/app/services/ai_workflows.py`: `AiProposalStore`, `get`, `find_open`, `list_proposals`, `accept`, `_still_valid`;
- `backend/app/evaluation/assistant_eval.py`: `Oracles`, `judge`, `metrics`, `_ModelCalls`, `_run_case`.

Дополнительно открыть по реальному дереву: graph specialist/explain_graph, tool registry и planning protocol; `backend/app/domain/entities.py`, `schema.py`, `attribution.py`, `linear_scan.py`, `headings.py`, `orchestration/claims.py`, `limits.py`, `services/offload.py`, `quality_review.py`, `services/assistant.py`, актуальность (domain/service/API/UI), history/conversations, `api/entity_graph.py`, snapshot adapters, permission policy, graph cache, provider/worker invocation; `frontend/src/pages/EntityGraphPage.tsx`, `frontend/src/lib/entityGraph.ts`, `frontend/playwright.config.ts`, citation/answer components. Имена могут измениться в актуальном main; найти реальные entrypoints. Не выдумывать отсутствующие API.

Найти `docs/API_CONTRACTS.md`, `docs/DECISION_HISTORY.md`, действующие ADR, roadmap, guidelines проекта (включая `CLAUDE.md`/`AGENTS.md`, если имеются), инструкции новых тегов/классификации. Найти `reports/m13.1/release/RELEASE_READINESS.md` и raw `audit/evidence/`, `recheck_evidence/` и `r4`, `r6` для воспроизведения. Тесты `test_m131_r4_evidence_focus.py`, `test_m131_claim_attribution.py`, `test_m131_r6_frequency_attribution.py`, `test_m131_r6_typed_relations.py`, `test_pre02_round5_grammar_secrets.py`, `test_def005_unclosed_wikilink_brackets_are_parsed_in_linear_time`, `backend/tests/timing.py`. Уточнить реальные команды и пути до запуска.

## Исторические контрольные цифры

| Показатель | Значение и ограничение |
|---|---|
| R4 live precision | 0.377 → 0.492 (32/65, 21 кейс) на `83ca477`; не новый full eval релиза |
| R4 recall | 0.952 → 0.952 |
| R4 live citations | 327 → 123 по 55 кейсам |
| R6.3 live graph | 5/5, recall 1.0, precision 0.562; mock 4/5 |
| Worker count | 82 физических запуска vs 123 harness (AUD-03); не оценка стоимости |
| AUD-01 | 78 серий / 3 потребителя; исправление подтверждено целевой перепроверкой |
| AUD-02R | 15 остаточных однозначных форм, потеря субъекта; принят технический долг |
| PRE-03 | при c=1 ≤2 с соседний запрос; c=4 до 12.4 с |
| Релиз `eb04832` | 3867 pytest passed, 6 skipped, 1210 vitest, knowledge-eval 210/216; отдельные live smoke tests |

Не переносить исторические цифры в новые отчёты как актуальные измерения. Если правила документации изменились, хранить новые материалы в соответствии с ними, сохраняя traceability ID требований.

## Дополнительный источник редакции 2.0

Описание владельца идеи семантических паспортов ПО и динамического подбора экспертных примеров (сообщение в текущем диалоге, 09.12.2026): контрольная выборка 284 витрин, точность среди назначенных 58,8% → 84,7%, покрытие 86,3% → 91,9%, правильные назначения 144 → 221. На всей выборке 144/284 ≈50,7%, 221/284 ≈77,8%. Утверждается неизменность модели, исходных данных и экспертного эталона. Raw данные, методика split, правила покрытия и независимые прогоны не предоставлены. Это мотивация гипотезы, не доказанный baseline SKH и не прогноз R4. В M14.0 дополнительно проверить реальные места хранения экспертных решений M10, GitLab review, decision history, принятых/отклонённых предложений и текущих тегов/классификации; не предполагать, что все эти записи пригодны как прецеденты.
