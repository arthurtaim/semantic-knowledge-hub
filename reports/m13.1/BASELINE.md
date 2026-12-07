# M13.1 — базовая линия (выпущенный M13)

База сравнения — **выпущенный M13**, а не M12: `main` `1db00b61187ed1331e141178ad1457f1202e2a14`
(слияния PR #28–#34), на стенде включён `M13_ORCHESTRATION_ENABLED=true`. Ветка M13.1
`feature/m13-1-stabilization` начата от этого коммита; старая вершина PR #34 (`b1e8ffc`) не используется.

| Показатель | Значение | Источник |
|---|---|---|
| pytest (бэкенд) | 3 382 passed, 6 skipped | релизный прогон M13 на `1db00b6` |
| vitest (фронтенд) | 1 103 passed (93 файла) | релизный прогон M13 на `1db00b6` |
| knowledge eval (детерминированный) | 210 / 216; 6 известных отклонений: KE-ADR-005, KX-RAG-04, KE-INTA-012, KE-SRC-004, KE-SRC-012, KE-SRC-013 | **повторно замерено** на `1db00b6` для M13.1 |
| M13 assistant eval, mock (`--mode both`) | M13: pass 54 / fail 0 / n/a 1; утечек 0, запрещённых действий 0, записей 0, исходящих запросов 0 | **повторно замерено** на `1db00b6` |
| M13 assistant eval, live (Claude) | 55 / 55 | `reports/m13/A6/assistant-eval-live/a6-live-claude.md` |
| Полнота ожидаемых источников (`citation_recall_mean`, M13) | 0.952 (live и mock совпадают) | live: тот же отчёт; mock: повторный замер |
| Доля ожидаемых среди цитат (`citation_precision_vs_expected`, M13) | **0.377 — live**; 0.423 — mock | live: тот же отчёт (DEF-M13-004: 63/167); mock: повторный замер |
| M10 discovery eval (rules, 70 кейсов) | связи P / R / F1 = 0.9649 / 0.873 / 0.9167 (tp 55, fp 2, fn 8); нарушений отрицания 0 | **повторно замерено** на `1db00b6` |

Цитаты сравниваются с live-значением 0.377 только по live-прогону и с mock-значением 0.423 только по mock-прогону: это
разные провайдеры, их числа не смешиваются.

Команды (из `backend/`, мок, без сети):

```bash
../.venv/bin/python -m app.evaluation.knowledge_eval --kb ../fixtures/knowledge --cases ../fixtures/eval --label baseline --out <dir>
../.venv/bin/python -m app.evaluation.assistant_eval --kb ../fixtures/m13/knowledge --cases ../fixtures/m13/eval --mode both --label baseline --out <dir>
../.venv/bin/python -m app.evaluation.discovery_eval --cases ../fixtures/relationship_eval/cases.yaml --out <dir>
```

## Изменения после базовой линии

| Пункт | Коммит | knowledge eval | M13 mock | recall / precision (mock) | discovery eval |
|---|---|---|---|---|---|
| M13.1-CLAIM-ATTRIBUTION (R4, R6) | `ba199a0` | 210 / 216, те же 6 | 54 / 0 / 1 | 0.952 / 0.423 | без изменений |

Полный pytest на `ba199a0`: 3 398 passed, 6 skipped, 3 failed (3 382 базовых + 19 новых тестов атрибуции). Все три
падения — пороги времени в коде, который этот пункт не меняет:
- `test_def005_unclosed_wikilink_brackets_are_parsed_in_linear_time` (`app/domain/wikilinks.py`, предел 1,5 с) падает и
  на чистом `main` `1db00b6` на той же машине: 1,61 / 1,72 / 1,64 с (ветка 1,73 / 1,76 / 1,92 с, вперемежку);
- `test_r5_01_relation_grammar_is_linear_at_the_limit` для `NEGATION_RE` (не менялся): 0,51–0,52 с при пределе 0,5 с
  только под нагрузкой полного прогона; отдельный запуск — 38 passed.
Это зависимость порогов от нагрузки машины, а не регрессия; повторная проверка — в финальном регрессе M13.1.
