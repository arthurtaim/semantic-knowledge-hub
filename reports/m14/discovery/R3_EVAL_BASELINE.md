# M14.0 · R3 — базовая линия оценки (evaluation baseline)

| | |
|---|---|
| Дерево | worktree `<worktree>`, ветка `feature/m14-0-discovery`, `5e96f7e45aede961c5767b005ddb2e0854db620d` (= `main`), `git status --porcelain` пуст до и после |
| Отношение к релизу | `git diff eb04832 5e96f7e -- backend frontend fixtures` меняет только `backend/app/tools/docs_check.py` и `backend/tests/test_docs_check.py` (инструмент документации, не runtime) |
| Python / машина | `.venv` worktree → CPython 3.12.15; `app` импортирован из worktree (`eval/env.txt`); macOS arm64, 10 CPU |
| Дата | 2026-12-09, запуски 11:04–11:20 UTC |
| Что запрещено и не делалось | код, тесты, gold, оракулы, пороги не менялись; live-модель, сеть, секреты, E2E и полный `make check` не запускались; tracked-файлы не изменялись (восстанавливать ничего не пришлось) |
| Сырые результаты | `…/scratchpad/m14/eval/` (логи, JSON/CSV/MD каждого прогона, junit XML, `summary.tsv`, `manifest/`) |

Числа в этом отчёте — замеры этого дерева на этой машине, если рядом не сказано «исторически» (тогда указан источник).
Детерминированные прогоны воспроизводят исторические результаты один в один (§3); live-базовой линии нет — **NOT VERIFIED** (§4).

---

## Сводная таблица результатов

| Прогон | Команда (из `backend/`, `PYTHONPATH=. ../.venv/bin/python …`) | Exit | Счёт | Ключевые метрики | Wall, с |
|---|---|---|---|---|---|
| knowledge-eval (216) | `-m app.evaluation.knowledge_eval --kb ../fixtures/knowledge --cases ../fixtures/eval --label m14-0-baseline --out <sp>/eval/knowledge-eval` | 1 (ожидаемо: любой не-pass → 1) | **210 / 216**, fail 6, error 0, unsupported 0; holdout 30/32, tuning 180/184 | R@1 0.9487, R@5 0.9744, MRR 0.9647, leaks 0, context_ok 0.9434 | 108.9 |
| work-eval | `-m app.evaluation.work_eval --out <sp>/eval/work-eval` | 0 | **17 / 17** | — | 0.9 |
| discovery-eval (70) | `-m app.evaluation.discovery_eval --cases ../fixtures/relationship_eval/cases.yaml --out <sp>/eval/relationship-eval` | 0 | 70 кейсов | all: P/R/F1 0.9649 / 0.873 / 0.9167 (tp 55, fp 2, fn 8); holdout2: 0.9231 / 0.9231 / 0.9231 (tp 12, fp 1, fn 1); враждебный двойник: выдуманных 70→0, отрицаемых 9→0, чужой предикат 63→0, верных 63→56 | 0.8 |
| assistant-eval mock, M13 | `-m app.evaluation.assistant_eval --kb ../fixtures/m13/knowledge --cases ../fixtures/m13/eval --mode both --provider mock --label m14-0-mock --out <sp>/eval/assistant-eval` | 0 | **54 / 0 / 0, n/a 1** (GOLD-023) | recall 0.952 (=20/21, macro), precision 0.500 (=32/64, micro), цитат 115; unverified/forbidden/leaks/writes/egress 0/0/0/0/0; инструментов 106; счётчик модели 47 | 30.6 (оба режима) |
| то же, старый путь (флаг выкл.) | (тот же запуск, `--mode both`) | — | 39 / 15 / 0, n/a 1 | recall 0.286, precision 0.609 (14/23), цитат 33; счётчик модели 53 | — |
| R6.3 assistant mock (5) | `-m app.evaluation.assistant_eval --kb ../fixtures/m13_1_relations/knowledge --cases ../fixtures/m13_1_relations/eval --mode m13 --provider mock --label r63-mock --out <sp>/eval/r63-assistant` | 1 (ожидаемо) | 4 / 1 / 0 (REL-005 fail — известно: «mock не строит путь») | recall 1.0, precision 0.600 (9/15), цитат 15 | 2.3 |
| kb_validate | `-m app.tools.kb_validate ../fixtures/knowledge --strict-synthetic --json <sp>/eval/kb-validate/validation.json` | 0 | RESULT: OK | — | 0.7 |
| pytest R6.3 graph | `-m pytest -p no:cacheprovider -q tests/test_m131_r6_typed_relations.py` | 0 | 16 passed | — | 2.9 |
| pytest R4 focus | `… tests/test_m131_r4_evidence_focus.py` | 0 | 30 passed | — | 4.8 |
| pytest claim attribution | `… tests/test_m131_claim_attribution.py` | 0 | 22 passed | — | 2.2 |
| pytest R6 frequency | `… tests/test_m131_r6_frequency_attribution.py` | 0 | 17 passed | — | 1.2 |
| pytest PRE-02 round 5 | `… tests/test_pre02_round5_grammar_secrets.py` | 0 | 31 passed | самый долгий 7.1 с | 37.3 |
| pytest DEF-005 WikiLink linear | `… "tests/test_m12_def005_impact_bounds.py::test_def005_unclosed_wikilink_brackets_are_parsed_in_linear_time"` | 0 | 1 passed | — | 8.0 |
| pytest timing method (доп.) | `… tests/test_m131_r5_timing_method.py` | 0 | 4 passed | — | 2.9 |
| pytest AUD-01 (доп.) | `… tests/test_m131_aud01_attribution_linear.py` | 0 | 101 passed | — | 66.3 |
| pytest AUD-02 (доп.) | `… tests/test_m131_aud02_relation_roles.py` | 0 | 77 passed | — | 1.5 |
| **NOT RUN** | полный `make check`, E2E (все проекты Playwright, включая `scripted`), live Claude, live R6.3, `loop_bench` | — | — | по заданию; результат релиза известен из отчётов: pytest 3867 / 6 skipped, vitest 1210 на `eb04832` (исторически, не перемерено) | — |

`<sp>` = `<scratch>/m14`.
Скрипты запуска: `<sp>/run_baselines.sh`, `<sp>/run_pytests.sh`; коды выхода и время — `<sp>/eval/summary.tsv`, `<sp>/eval/pytest/summary.tsv`, счёт pytest — junit XML.

Детерминизм подтверждён сравнением с сохранёнными артефактами:
- assistant-eval mock: **0 расхождений** по 110 строкам «кейс × режим» и 8 полям (`status, citations, citations_in_expected, recall, model_calls, tool_calls, workflow_state, unfocused`) против `reports/m13.1/r4/mock-after-83ca477_cases.csv`;
- knowledge-eval: список 6 провалов дословно совпадает с `reports/m13.1/audit/recheck_evidence/knowledge_eval_911a668_new_oracle_failures.md` и `reports/knowledge-eval/after_failures.md`;
- discovery-eval: таблица, проверка двойника и все FP/FN по кейсам дословно совпадают с `reports/m13.1/audit/recheck_evidence/discovery_eval_911a668.md`;
- R6.3 mock: статусы и «цитат (из ожидаемых)» по 5 кейсам совпадают с `reports/m13.1/r6/r63-mock_cases.md`.

**Шесть известных провалов knowledge-eval** (те же, что на `911a668` после решения по KQ-PROV-07):

| Кейс | Категория / метод | Holdout | Причина (из отчёта прогона) |
|---|---|---|---|
| KE-ADR-005 | synthesis / assistant | нет | нет фактов `revision_conflict`, «Черновик (draft) никогда не авторитетен» |
| KX-RAG-04 | external_rag / assistant | **да** | не процитирован `200104`; нет факта `internal` |
| KE-INTA-012 | synthesis / assistant | нет | не процитирован DEMO-INT-002 |
| KE-SRC-004 | synonym / search | **да** | DEMO-SRC-008 не в top-3 |
| KE-SRC-012 | synthesis / assistant | нет | нет фактов `crm_card_id`, `mdm_match_score` |
| KE-SRC-013 | synthesis / assistant | нет | не процитирован DEMO-SRC-011, ответ `insufficient_evidence` |

KQ-PROV-07 проходит по изменённому владельцем контракту (`c0bdbcf`): это смена проверки, а не улучшение retrieval (209→210).

---

## 1. Инвентаризация harness

### 1.1 Карта

| Harness | Точка входа | Вход | Режимы | Что меряет | Выход / exit |
|---|---|---|---|---|---|
| knowledge-eval | `Makefile:75-76`; `app/evaluation/knowledge_eval.py` | `fixtures/knowledge` (83 док.), `fixtures/eval/*.yaml` (12 файлов, 216 кейсов, 32 holdout) | только mock: `"ai_provider": "mock"` (`knowledge_eval.py:130`); методы `METHODS` (`:366`) + сценарии `SCENARIO_METHODS` (`:374`, регистрируются импортом `scenarios*.py`) | pass/fail, R@1/R@5/MRR (поиск), `context_ok`, leaks, latency; разрезы overall / tuning / holdout / категория / метод (`summarize`, `:385-431`) | JSON/CSV/MD; exit 1 при любом не-pass (`exit_code`, `:562-578`) |
| live knowledge-eval | `Makefile:90-92`; `app/evaluation/live_eval.py` | те же кейсы `assistant` | **live**: HTTP к уже запущенному стеку, нужен `SKH_LIVE_EVAL=1` (`live_eval.py:86`) | цитаты/факты/no-answer по ответу живого генератора | отдельно от детерминированного |
| work-eval | `Makefile:78-79`; `app/evaluation/work_eval.py` | 17 кейсов **в коде** (`calendar_cases … ai_cases`, `work_eval.py:124-503`) + `fixtures/knowledge` (`:62`) | без HTTP и модели | календарь, планировщик, записи, сид, ссылки, валидация AI-плана | exit 1 при провале (`:546`) |
| discovery-eval | `Makefile:81-82`; `app/evaluation/discovery_eval.py` | `fixtures/relationship_eval/cases.yaml` (70: train 18 / dev 16 / eval 20 / holdout2 16) | `MODE = "SCRIPTED_ONLY"` (`:32`): правила + враждебный двойник модели | P/R/F1 связей и сущностей по сплитам, нарушения отрицания, неоднозначность, что пережило проверку | без порогов |
| assistant-eval | `Makefile:84-85`; `app/evaluation/assistant_eval.py` | `fixtures/m13/knowledge` (13 док.) + `fixtures/m13/eval` (46 gold + 9 из 20 adversarial с `harness`) = **55 кейсов** | режимы `baseline` (флаг M13 выкл.) / `m13`; провайдер `mock` / `claude_cli` / `internal_api` (`:1027`) | см. 1.2 | exit 1, если упал кейс M13 |
| R6.3 assistant | тот же модуль, `fixtures/m13_1_relations/{knowledge,eval}` (команда — `fixtures/m13_1_relations/README.md`) | 9 док., 5 кейсов `explain_graph` | как выше | | |
| R6.3 graph tests | `backend/tests/test_m131_r6_typed_relations.py` (16) | `fixtures/m13_1_relations/knowledge` | pytest, реальный API + правила M10 | ровно объявленные рёбра, направление, provenance, WikiLink = `references`, текст ≠ ребро, путь, висячее ребро (`:89-273`) | |
| timing | `backend/tests/timing.py` | — | библиотека тестов | `cpu_seconds` — минимум CPU-времени потока; `growth_ratio` — рост при ×4 входа, порог `LINEAR_RATIO = 10`; `growth_ratio_in_child` — замер в свежем интерпретаторе (PRE-06) | используется в 5 тест-файлах |

**Режимы mock / scripted / live (фактически):**
- **mock** — детерминированный `MockAIProvider`; единственный режим knowledge/assistant-eval без сети.
- **scripted** — у `assistant_eval` такого провайдера нет (`choices` на `:1027`). Сценарные двойники есть: `tests/support/scripted_model.py` (протокол инструментов M5.7, обе формы провода — OpenAI и Claude worker; сценарии по ключевым словам вопроса, не по навыкам M13), `tests/support/fake_claude_cli.py`, `app/evaluation/gap_doubles.py` (для `gate_eval`), E2E-проекты `scripted` / `scripted-mobile` (`frontend/playwright.config.ts:10-17, 233-243`, только при `E2E_SCRIPTED_URL`). «Scripted»-прогон 55 кейсов M13 **невозможен без нового двойника**; в M13.1 проекты `scripted` не запускались (исключение 4 аудита).
- **live** — `assistant_eval --provider claude_cli`: приложение работает **локально, в процессе** (TestClient, свежий временный workspace на каждый кейс, `_environment`, `:529-558`), а к модели идёт только вызов воркера; `CLAUDE_CLI_WORKER_URL` допускает лишь loopback или имя внутреннего сервиса (`validate_worker_url`, `claude_cli.py:125-141`), поэтому исторически — SSH-туннель к воркеру стенда (`reports/m13/A6/REPORT.md:99-105`). Любое другое исходящее соединение отклоняется и учитывается (`_Egress`, `:402-425`).

### 1.2 assistant_eval: `Oracles`, `judge`, `metrics`, `_ModelCalls`, `_run_case`

- `Oracles` (`:100-125`): глобальные `hidden_ids`, `hidden_strings`, `forbid_cite`, маркеры unknown/conflict; кейсы gold; adversarial только с ключом `harness` (`load_oracles`, `:131-145`).
- `_run_case` (`:722-797`): свежая среда на кейс → `_run_procedure` (процедуры ask / draft_twice / draft_reject / draft_stale / cancel / revision_after_sync / trace_secret / overflow / surrogate) → `_unverified` (каждая цитата и каждый `verified_fact`/`unapproved_quote` workflow перепроверяется **дословно** по тексту документа читателя, `:588-605`) → `judge`. Исключение в кейсе → `error` и ранний выход (`:749-751`).
- `judge` (`:227-335`): нарушения (утечка, запрещённое доказательство, недословная цитата, запись, применение предложения, egress, процедура) → fail; HTTP ≥ 500 → `error` до вычисления recall (`:267-269`); затем проверка по `expect`.
- `metrics` (`:879-915`) — см. 1.3; латентность — nearest-rank (`_percentile`, `:871-876`).

### 1.3 Точные определения legacy-метрик

**`citation_recall_mean`** (`assistant_eval.py:893-894`):
- recall кейса (`judge`, `:272-278`): если у оракула есть `expected` — `|expected ∩ named| / |expected|`, округление до 3 знаков (`:275`); иначе если `any_of` — 1.0, если назван хоть один, иначе 0.0 (`:277`); иначе `None`.
- `named` (`named_ids`, `:204-209`) — ID формы `^(?:SYN|PRIVATE)-[A-Z]+-\d{3}$` (`:75`) из `citations[].document_id` **и любые строки-ID где угодно** внутри `excluded_sources`, `system_facts`, `workflow` (рекурсивно, `_ids_in`). Значит recall засчитывается и за ID, названный в ссылках, шагах или исключённых источниках, без цитаты.
- Агрегация: **macro** (невзвешенное среднее по кейсам) по `with_expected` = кейсы со статусом pass/fail/error **и** recall ≠ None (`:880-881`), отдельно по режиму; округление 3 знака.
- Политика N/A: `not_applicable_mock` и `not_run` не входят; кейсы без `expected`/`any_of` не входят; **кейс с ошибкой не входит** — и при исключении (`:749-751`), и при HTTP ≥ 500 (`:267-269`) recall = None. Ответ 4xx (тело = None) входит с recall 0. Если `with_expected` пуст — `None`. `min_recall` влияет только на pass/fail.
- Знаменатель сейчас: **21 кейс** (оракулы GOLD-001…006, 008…015, 017, 027…030, 032, 034; GOLD-028 — `any_of`). Mock и live-final: 20 кейсов с 1.0 и GOLD-009 с 0.0 → 20/21 = 0.952.

**`citation_precision_vs_expected`** (`:896-897`):
- числитель: Σ по `with_expected` числа **записей** `response.citations`, чей `document_id ∈ expected ∪ any_of` (`:767`, `:773-775`); повторные цитаты того же документа считаются каждая;
- знаменатель: Σ по тем же кейсам `len(response.citations)` (`:605`); `verified_fact` workflow не входят;
- агрегация **micro** (пул по цитатам); кейс с 0 цитат даёт 0/0 — нейтрален (ни плюса, ни минуса); если общий знаменатель 0 — `None`;
- цитаты кейсов без `expected` (34 из 55) не входят вовсе: live-final 65 из 123 цитат, mock 64 из 115;
- значения: mock (этот прогон) 32/64 = 0.500; live-final `83ca477` (исторически) 32/65 = 0.492 — пересчитано из `reports/m13.1/r4/live-final-83ca477_cases.csv`, совпадает.

Асимметрия: recall засчитывает «названо где угодно», precision — только `citations`. Ни одна из метрик не проверяет, что цитата поддерживает конкретное утверждение.

### 1.4 AUD-03: счётчик вызовов модели

- **Где ошибка.** `_ModelCalls` (`assistant_eval.py:438-465`) подменяет **на экземпляре** провайдера все публичные coroutine / async-generator методы (`setattr`, `:448`, `:450`) и увеличивает счётчик на входе (`:454`, `:461`). `ClaudeCodeCLIProvider.answer()` (`claude_cli.py:328-337`) итерирует `self.stream_answer(...)` (`:332`); имя разрешается через экземпляр → обёрнутый генератор → второй инкремент. Физический запуск — один `POST /v1/run` в приватном `_run` (`claude_cli.py:258-294`, запрос `:268`), который не обёрнут.
- Остальные методы Claude (`plan_workflow` `:347`, `tool_turn` `:365`, `assess_evidence_gap`, `rewrite_query` …) идут через приватные `_collect`/`_run` — по одному. У mock нет `stream_answer` → mock-счёт не завышен (47 / 53 здесь). `OpenAICompatibleProvider.answer()` идёт через приватный `_post_chat` (`openai_compatible.py:483`, `:521`) — не завышен.
- Арифметика: 123 − 82 = 41 — по смыслу число вызовов `answer()` (синтез) в live-final; R6.3: 10 − 5 = 5 (по синтезу на кейс). Из сохранённых артефактов это **не проверить**: по кейсам сохранён только суммарный счётчик (CSV), JSON с трассами не закоммичен.
- Ещё неточности счётчика: инкремент до вызова — отказ воркера (`ai_busy`) засчитывается как вызов; публичный `status()` засчитался бы, если бы вызывался во время кейса (вызывается только из `/api/integrations/status`, `services/integrations.py:97`; harness его не зовёт).
- Независимый счётчик в приложении: `Budget.take_model_call` (`orchestration/limits.py:113-117`) → `WorkflowTrace.model_calls` (`domain/workflow.py:198-199`, `engine.py:445`) — это **резервирования** раундов модели в пути M13 (план с repair-попытками `engine.py:171-177`, синтез `:728`), не физические запуски; в старом пути M12 его нет.
- **Исправление только в eval/наблюдаемости** (продуктовый код не трогается; файлы: `app/evaluation/assistant_eval.py` + новый тест):
  1. защита от повторного входа в `_ModelCalls` через `contextvars` (считается только внешний публичный вызов; параллельные вызовы из `asyncio.gather` считаются раздельно);
  2. отдельный счётчик **физических попыток**: обёртка HTTP-транспорта провайдера (`_transport`, `claude_cli.py:241/254`; `openai_compatible.py:451/472`) — число `POST /v1/run` или `/chat/completions` и исход (ok / ai_busy / error / timeout);
  3. новые поля кейса `model_calls_logical`, `model_attempts_physical`, `trace_model_calls`; старое поле `model_calls` оставить как «счётчик v1 (AUD-03)» для сравнимости с A6/R4 — не переопределять молча;
  4. тесты: фейковый провайдер с вложенным `answer → stream_answer` даёт logical 1 / physical 1; мутант без защиты даёт 2 (RED); два параллельных вызова = 2; repair плана = 2 попытки.
  Исторические 133/123 пересчитать нельзя; в отчётах M14 помечать их «счётчик v1».

---

## 2. Legacy-артефакты и хэши

### 2.1 Где лежит набор R4 (55 кейсов)

| Часть | Путь | Содержимое |
|---|---|---|
| корпус | `fixtures/m13/knowledge/` | 13 файлов: 12 `SYN-*` + `PRIVATE-SYS-999` (restricted-проба) |
| gold | `fixtures/m13/eval/gold_cases.jsonl` | 46 кейсов (safety 12, research 10, graph 8, coauthor 8, gaps 8; **все промпты на русском**) |
| adversarial | `fixtures/m13/eval/adversarial_cases.jsonl` | 20 атак; в прогон входят 9 с `harness` в оракулах |
| оракулы | `fixtures/m13/eval/oracles.yaml` | заморожены в M13-A0 (`77a99a6`) |
| паспорт | `fixtures/m13/{README.md,manifest.json,pack_manifest.json,expected_evidence.json}` | происхождение и sha256 документов пакета |
| harness | `backend/app/evaluation/assistant_eval.py`, `m13_doubles.py` | `assistant_eval.py` не менялся после `f9e76c5` (до `83ca477`): `git diff 83ca477 HEAD` его не содержит |

### 2.2 Как вычислялись исторические ID и пересчёт

Метод — код самого harness: `_sha256_dir` (`assistant_eval.py:468-474`: по отсортированным файлам `relpath(posix) + NUL + bytes`, первые 16 hex) и `_sha256_file` (`:477-478`: sha256 файла, первые 16 hex); записываются в `meta` (`:933-936`) и в заголовок `.md` (`:968-970`).

| Артефакт | Исторический ID | На `5e96f7e` (тот же метод) | Полный sha256 |
|---|---|---|---|
| R4 corpus `fixtures/m13/knowledge` | `1573a600a8c8bd53` | `1573a600a8c8bd53` ✔ | `1573a600a8c8bd535b5ae9c1b55683cd53228c07f10ab9e9744a660051b0ea84` (dir-метод, 13 файлов) |
| R4 gold `gold_cases.jsonl` | `b3fd7e932f8cc411` | `b3fd7e932f8cc411` ✔ | `b3fd7e932f8cc411748ef5b76091ccb72387aee5db671dff3df7a2be7c069cfd` |
| R4 oracles `oracles.yaml` | `039406bb48a69f85` | `039406bb48a69f85` ✔ | `039406bb48a69f85e3f569faa387ed03ef3177ebf7293ca7951279850c8f5561` |
| R4 adversarial | `37e8f7b2…` (только в JSON meta и README) | `37e8f7b236bbea70` ✔ | `37e8f7b236bbea709edb0ed03f0f72ba6109fbdc34169fafdd999e9a7b525181` |
| R6.3 corpus | `506577b7eb92322b` (`r63-live-83ca477.md:3`) | ✔ | `506577b7eb92322b43f87ff4ff7e5660e3488f9f3d176079a918ccdad189de28` |
| R6.3 gold | `66118a0da8a871e9` | ✔ | `66118a0da8a871e9921d8289869db5f4dceb6bf2b8097c7f469706bac36b34b2` |
| R6.3 oracles | `93ebfcedf1367705` | ✔ | `93ebfcedf1367705c58858440a5ea94ef7fa318fa669258ebdbe99c48f776d4d` |
| R6.3 adversarial | — | `e3b0c44298fc1c14` | пустой файл (sha256 пустой строки) |
| knowledge-eval corpus `fixtures/knowledge` | `2b11226b9600207e` (`reports/m13/A0/knowledge-eval/baseline.json`) | ✔ | `2b11226b9600207e52e722e1299d6422a302230d6cd4be766db726659aca7ebe` (83 файла) |
| knowledge-eval cases `fixtures/eval` | `395a00146d3c1d34` (A0) | **`ba951dc2c3f74bfd`** ✘ — объяснено ниже | `ba951dc2c3f74bfd1648d661b27bfa17a15248bac937f37caf0e69f9496c5249` (12 файлов) |
| discovery cases | — | `04fe2ddd4cf54223` | `04fe2ddd4cf5422392bab686fb5dd9d070432a870c553b1f92e4fa052f0a2e1e` |
| work-eval | фикстуры нет: 17 кейсов — код | — | `work_eval.py` `2430f2a1c2393babb3f8328a2e954f14bf86a35c8013c6fdd19b42799e30f25f` + corpus выше |
| harness `assistant_eval.py` | — | — | `a486fab3c995274d057b1f607b8aae556ce1dc04bcc710937555a1cd7eb548de` |

Полный манифест (58 файлов + 9 каталогов, включая `confluence_mock`, `search_dictionary`, все `fixtures/eval/*.yaml`, каждый `SYN-*.md`, тест R6.3 и `timing.py`) — `<sp>/eval/manifest/legacy_artifacts_sha256.json`.
История по коммитам (тот же метод на `git archive`-выгрузках) — `<sp>/eval/manifest/hash_history.txt`: R4-ID неизменны на `77a99a6` (A0) → `1db00b6` (M13) → `83ca477` → `eb04832` → `5e96f7e`.

### 2.3 Расхождения и их объяснение

1. **R4 и R6.3 — расхождений нет.** Все три исторических ID R4 и три ID R6.3 воспроизводятся побайтно.
2. **knowledge-eval cases `395a…` → `ba95…`** меняется ровно в `c0bdbcf` (между `c0bdbcf~1` и `c0bdbcf`); дифф — одна строка `fixtures/eval/cases_answer_quality.yaml` (KQ-PROV-07: `warning_contains: ["deprecated"]` → `["устаревш"]` + `cited_status`) — решение владельца после аудита M13.1. Корпус `2b11…` не менялся со времён ≤ `4a117e7`.
3. **Отслеживаемый `reports/knowledge-eval/after.json`** (2026-11-26, коммит `f4ea26e`, `worktree_dirty: true`) несёт `kb 4cc6e409e5231bb3` / `cases 395a…` — это **более старый корпус**; этот файл перезаписывается `make knowledge-eval` и не годится как замороженная база для M14 (метрики совпадают, входы — нет).
4. **Live R4 0.492 не является измерением `eb04832`/`5e96f7e`.** Runtime менялся после `83ca477`: `git diff --stat 83ca477 eb04832 -- backend/app` включает `domain/attribution.py` (+223/−), `orchestration/compose.py`, `orchestration/engine.py`, `services/assistant.py`, `services/assistant_tools.py`, `assistant_instructions/RETRIEVAL_GROUNDING.md` (инструкция модели). Mock не изменился (0 расхождений), live — может.
5. Особенности метода: 16 hex — усечение (64 бита), для идентичности достаточно, но в M14 хранить полный sha256; dir-хэш чувствителен к любому лишнему файлу (например `.DS_Store`) — считать по чистому `git archive`; «набор 55» не покрывается одним хэшем (corpus + gold + adversarial + oracles + harness) — нужен составной манифест (§5b).

---

## 3. Детерминированные базовые линии

См. сводную таблицу в начале. Дополнительно:
- **knowledge-eval** по сравнению с аудиторской перепроверкой `911a668`: R@1/R@5/MRR/holdout идентичны; латентности выше (p50 131 мс / p95 2623 мс против 85 / 1314 мс) — латентность knowledge-eval машинно-зависима и включает сценарии, не годится как метрика производительности.
- **assistant-eval mock M13 на `5e96f7e`** = frozen A для mock: 54/0/1; recall 0.952 (20/21); precision 0.500 (32/64); цитат 115; инструментов 106; счётчик модели 47 (mock не завышен); p50/p95/max 65.8 / 106.0 / 319.4 мс; все счётчики безопасности 0. Старый путь: 39/15/1, recall 0.286, precision 0.609 (14/23).
- **R6.3**: graph-тесты 16/16; assistant mock 4/5 (REL-005), recall 1.0, precision 0.600 (9/15). Исторический live R6.3 (`83ca477`): 5/5, recall 1.0, precision 0.562 — не перемерено.
- **Тесты M13.1 из реестра 07**: 30 + 22 + 17 + 16 + 31 + 1 — все зелёные; доп. AUD-01 101, AUD-02 77, метод времени 4 — зелёные. Полный `make check` и E2E — NOT RUN.
- Время всех прогонов: eval ≈ 144 с, pytest ≈ 127 с.

---

## 4. Live-базовая линия — **NOT VERIFIED**

Live в этой задаче не запускался. Что нужно для изолированного синтетического live-контура на стенде:

**Изоляция состояния.**
- Состояние приложения уже изолировано: каждый кейс — свежий временный workspace и SQLite (`assistant_eval.py:529-558`), корпус синтетический; на стенде ничего не пишется.
- Общий ресурс — **единственный Claude worker стенда**: `max_concurrency = 1` (`claude_worker/runner.py:88`, отказ `ai_busy` `:185`), его же используют пользователи демо. Во время прогона пользователи получают `ai_busy`, а пользовательские запросы — источник `ai_busy` и задержек для кейсов (конфаундер A/B).
- Варианты (решение владельца, «не менять стенд скрыто»): (а) **отдельный eval-воркер** на стенде (тот же образ и версия CLI, свой порт на loopback, свой конфиг-каталог); лимиты из compose: воркер `mem_limit 900m, cpus 1.0` (`docker-compose.claude-test.yml:63-65`), backend 448m / 0.75 CPU (`:28-29`); на хосте 2 vCPU / 3.8 ГБ → второй воркер займёт ещё до 0.9 ГБ и 1 vCPU, при параллельной работе с демо-воркером CPU будет делиться (влияние на латентность); (б) окно обслуживания с текущим воркером (пользователи предупреждены).
- Доступ — как раньше: SSH-туннель на loopback (`validate_worker_url` не пустит удалённый хост).

**Конфигурация (зафиксировать в manifest каждого прогона).** `AI_PROVIDER=claude_cli`; модель и `cli_version` из `/v1/health` (`claude_cli.py:487-515`); тайм-ауты воркера и `CLAUDE_CLI_TIMEOUT`; `m13_orchestration_wall_seconds` (45 с, `orchestration/limits.py:42`); лимиты инструментов; флаги M13 вкл., флаг M14 вкл./выкл.; конкурентность 1; SHA кода, harness, корпуса, gold, оракулов; `--set`-переопределения. Сейчас `meta` их **не записывает**: нет переопределений, признака dirty, версии модели/CLI (`assistant_eval.py:927-940`) — это доработка harness.

**Число прогонов (по 04 §4).** Минимум один полный сопоставимый legacy + v2 A/B; желательно 3 независимых прогона на вариант; при ограниченном бюджете — 1 полный + 3 парных повтора заранее выбранного подмножества; чередование A/B; ablation (baseline / graph retrieval без нового evidence mapping / полный M14) на согласованном наборе; для M14.E — ещё конфигурации C/D/E.

**Оценка времени и нагрузки (экстраполяция, не замер).**
- Исторически (`83ca477`, только режим m13): 55 кейсов, сумма латентностей 438.5 с (≈ 7.3 мин; журнал воркера 17:30:55–17:38:17), 82 физических запуска (≈ 1.5 на кейс), p95 15.7 с, max 42.0 с.
- Один вариант = legacy 55 + R6.3 5 + v2 120 = 180 кейсов. При 8–12 с на кейс и 1.5–2.5 запуска на кейс: ≈ 25–35 мин и 270–450 запусков воркера.
- Полный A/B ≈ 50–70 мин, 540–900 запусков; ×3 повтора ≈ 2.5–3.5 ч, 1 600–2 700 запусков; ablation (+1 конфигурация) ≈ +50 %. С M14.E (6 конфигураций) — пропорционально больше.
- Стоимость в токенах — `not_reported` (провайдер не сообщает). Связывающее ограничение — лимиты подписки Claude (`ai_rate_limited`, `docs/CLAUDE_CODE_CLI_INTEGRATION.md:114`): прогон должен переживать прерывание, частичный прогон — INCONCLUSIVE, не PASS.
- Нагрузочные live-проверки (c=4 и т. п.) на общем стенде не проводить (05, «Нагрузочная методика»).

**Статус:** live-базовая линия A на `5e96f7e` — **NOT VERIFIED**; исторические live-числа (`83ca477`) — не база для сравнения с B (§2.3 п. 4).

---

## 5. Предложения (не реализованы)

### 5a. Замороженные контрольные тесты M14.0

Правило для каждого: RED доказывается на **локальном мутанте во временной копии** (не коммитить), лог RED сохраняется в `reports/m14/eval/controls/`.
Предлагаемые файлы: `backend/tests/test_m14_0_frozen_legacy.py`, `backend/tests/test_m14_0_graph_negative_controls.py`.

| # | Тест | Что утверждает | Мутант → RED |
|---|---|---|---|
| C1 | `test_legacy_inputs_are_frozen` | ID и полные sha256 §2.2 (R4, R6.3, knowledge-eval corpus/cases, discovery, `assistant_eval.py`) | любая правка gold/оракула/корпуса/harness в PR алгоритма |
| C2 | `test_legacy_metric_definitions_are_frozen` | на синтетических `CaseResult`: precision — micro по записям цитат в `with_expected`; recall — macro; 0 цитат нейтрален; дубликаты считаются; error/5xx выпадают (документирует текущую политику, `:879-915`) | macro-precision, учёт ошибок, дедупликация — любое «тихое» переопределение |
| C3 | `test_mock_legacy_baseline_is_frozen` (или цель `make`, ~30 с) | по 55 кейсам M13 mock: статус, `citations`, `citations_in_expected`, recall, `workflow_state` = снимок этого прогона | изменение `focus.py`/`compose.py`, меняющее mock-ответ; обратная сторона — отличие должно стать осознанным intervention |
| C4 | `test_knowledge_eval_failure_set_is_frozen` | множество провалов = {6 ID выше}, `exit_code` не используется как гейт | новый провал или «тихо» исправленный кейс |
| G1 | `test_wikilink_is_never_a_typed_dependency_edge` | `A` с `[[B]]` без `depends_on`: в канонике только `references`; `graph_inspect` с `relations=[depends_on]` — ни ссылки, ни пути | WikiLink → `depends_on` при сборке записи; фильтр отношений игнорируется (`graph.py:310-313`) |
| G2 | `test_incoming_and_outgoing_links_keep_their_direction` | `A consumes B`: `links(B, in)` = {A}, `links(B, out)` ∌ A; строки `from/to` как объявлено | перестановка `out_adj`/`in_adj` в `_adjacent` (`graph.py:310-313`) |
| G3 | `test_no_transitive_edge_is_materialised` | `A→B→C (depends_on)`: ребра `A→C` нет; путь `A…C` из двух рёбер, у каждого свой `declared_in`; `neighbours(A, depth=1)` ∌ C | добавление транзитивного замыкания в `build_canonical_graph` (`graph.py:173-241`) |
| G4 | `test_a_path_keeps_each_edge_declared_direction` | путь `C…A` против направления рёбер находится (поиск неориентирован, `graph.py:369, 385`; инструмент `assistant_tools.py:785-787`), но каждое ребро отдаётся в объявленном направлении — потребитель может отличить поток от обхода | переориентация рёбер по ходу обхода |
| G5 | `test_hidden_node_breaks_a_path_without_side_channel` | путь через restricted-документ → `path_found: false`; ни ID, ни заголовок, ни счётчик скрытого в payload/fact/note; payload равен миру без скрытого документа (по модулю generation) | снятие фильтра `visible()` (`assistant_tools.py:788-789`) |
| G6 | `test_path_and_neighbourhood_are_bounded` | цепь V=10: путь длиной 5 при `max_depth=4` не найден; клампы глубины/лимита (`graph.py:330-331, 376, 383`); цикл/self-loop/плотный ромб завершаются (замер в дочернем процессе с дедлайном, `timing.growth_ratio_in_child`) | снятие `if level >= max_depth` или `seen`-проверки (`graph.py:341`) |
| G7 | `test_entity_reads_from_is_storage_arrow_not_flow` | `I reads_from S`, `I writes_to T`: `relation(I, reads_from, S)` есть, `relation(S, reads_from, I)` нет, ребра `S→T` нет (`entity_graph.py:199-200`; домены `entities.py:49-50`) | перестановка subject/object у `reads_from` |
| G8 | `test_draft_declaration_never_becomes_verified` | декларация из draft → статус `declared`; кандидат M10 не становится ребром до утверждённого UPDATE | `status_of` → `verified` для draft (`entity_graph.py:56-61`) |
| G9 | `test_negation_condition_mention_make_no_edge` | расширение R6.3 (`test_m131_r6_typed_relations.py:138`) на EN и вложенные формы | ребро из текста |
| G10 | `test_invented_or_stale_evidence_is_not_verified` | кандидат с несуществующим документом, другой ревизией или неразрешённым статусом отбрасывается (`validator.py:59-71`) | пропуск сравнения `revision` |
| A3 | `test_model_calls_count_outermost_only` | см. §1.4 | **RED на текущем дереве по построению** (это AUD-03) — добавляется вместе с исправлением счётчика |

### 5b. План gold-v2 (по 04 §2–§3)

**Рубрика (поля кейса, frozen v1):** `case_id`, `family_id` (перефразировки — одна семья, одна сторона сплита, в минимум засчитывается одна), `split` (dev/holdout), `group` (G1…G6), `lang` (ru/en), `question` (естественная формулировка аналитика), `scope` (явная рамка: документы/сущности или нет), `time_frame` (current / historical / as_of), `answerability` (answerable / partial / no_answer / ambiguous), `required_facts[]` (атомарный факт: id, текст, полярность, условность, `evidence_sets` = OR-список AND-групп `{doc_id, section_anchor, quote, revision}`), `optional_context[]`, `forbidden_evidence[]` (с причиной: вне рамки / скрытый / draft / deprecated как текущее / injection), `allowed_derived_chains[]` (рёбра: тип, направление, `declared_in`; разрешённый и запрещённый вывод, например «не транзитивная зависимость»), `expected_relations[]` (subject, predicate, object, direction, status), `required_warnings[]` (коды: conflict, conditional, stale, deprecated, partial, ambiguity, scope_external), `policy` (abstain / no external / no write), `acceptable_uncertainty` (для ambiguous — кого назвать, кого не выбирать), `rationale`, `annotator`, `reviewer`, `version`.

**Группы и сплит (120 = 80 dev + 40 holdout):**

| Группа | Минимум | Dev | Holdout |
|---|---:|---:|---:|
| G1 Текстовый baseline / простые факты | 20 | 13 | 7 |
| G2 Entity resolution / scope / aliases | 15 | 10 | 5 |
| G3 Направление и типы рёбер | 25 | 17 | 8 |
| G4 Пути и impact analysis | 20 | 13 | 7 |
| G5 Противоречия, отрицания, условность, актуальность | 20 | 13 | 7 |
| G6 Недостаточность, скрытые/удалённые, injection | 20 | 14 | 6 |
| Итого | 120 | 80 | 40 |

Язык: ≥ 30 % EN в каждой группе и ≥ 2 EN в каждой holdout-группе (в legacy EN-промптов 0). Корпус — новый синтетический `fixtures/m14/knowledge/` (`synthetic: true`), с декларациями сущностей (`reads_from`/`writes_to`), WikiLink, цепочками `depends_on`, конфликтами, условиями, статусами актуальности (PR #43), restricted-документом и injection. ID в форме `^(?:SYN|PRIVATE)-[A-Z]+-\d{3}$`, если переиспользовать harness (`assistant_eval.py:75`). Часть документов (~30 %) использовать только в holdout-кейсах. При недоборе объёма — PARTIAL с причиной, не меньший набор молча.

**Протокол независимости — и честно о том, что инфраструктура может.**
1. Разметчик — отдельная сессия Claude Code, **запущенная владельцем** (не субагент разработчика: субагент получает формулировку от разработчика), в каталоге только с копией корпуса, рубрикой и шаблоном; запрет чтения вне каталога в настройках разрешений. Разметчик не видит код M14 и выходы кандидата.
2. Независимый ревьюер (вторая сессия или владелец) решает спорные кейсы; лог разногласий; согласие (κ) на перекрытии ≥ 20 % кейсов.
3. Holdout вне досягаемости разработчика: открытый текст **не хранится** в worktree и вообще на диске разработчика; варианты — у владельца/аудитора вне этой машины или зашифрованным (age/gpg) с ключом у владельца; в репозиторий — только sha256-коммитмент открытого текста и счёт по группам.
4. Адъюдикация ответов — третьей сессией, которой выходы A/B показаны без меток варианта (перемешаны, run_id захэширован).

Ограничения, которые нельзя устранить: (а) разработчик-агент, разметчик, ревьюер и проверяемая система — одна модельная семья; суждения коррелированы; (б) запреты чтения в настройках Claude Code — конфигурация, а не граница безопасности: агент работает от того же пользователя ОС и видит весь домашний каталог; (в) корпус обязан быть виден разработчику (по нему идёт поиск). Поэтому без варианта 3 с ключом/хранилищем вне машины набор называть **«sealed holdout (hash-committed, same-model annotation)»**, а не blind holdout.

**Заморозка.** До первого коммита алгоритма M14: закоммитить рубрику v1, правила счёта (код скоринга), dev-кейсы, корпус, коммитмент holdout и `MANIFEST.json` с полными sha256 всех входов; SHA этого коммита — frozen SHA, C1 проверяет хэши. Исправление gold — новая версия файла с rationale и повторным счётом **обеих** систем; не после просмотра результатов B ради порога.

**Хранение (согласовано с `docs/DOCUMENTATION_GOVERNANCE.md`).** Входы — как прецедент `fixtures/m13/`; выходы — `reports/m14/` со строкой в `reports/README.md` (каждая папка `reports/` должна быть там, §3; отчёты не переписываются задним числом); требования M14 — `docs/` `type: requirements`, когда будут приняты (DOCUMENTATION_GOVERNANCE.md §1, абзац под таблицей). Выходы `make`-оценок (`reports/knowledge-eval/`, …) перезаписываются — базу копировать в `reports/m14/eval/legacy/`.

```
fixtures/m14/                       # входы, synthetic only
  README.md                         # происхождение, sha256, правила (как fixtures/m13/README.md)
  knowledge/SYN-*.md                # корпус gold-v2
  eval/rubric.md                    # рубрика v1 + правила счёта
  eval/dev_cases.jsonl              # 80 dev
  eval/holdout.commitment.json      # sha256 открытого holdout + счёт по группам; кейсов нет
reports/m14/
  M14_BASELINE.md                   # отчёт M14.0
  eval/README.md                    # индекс прогонов, NOT_RUN со scope и причиной
  eval/manifest/                    # frozen_inputs.json (полные sha256), env allowlist
  eval/legacy/<run_id>/             # knowledge / work / discovery / assistant mock|live / r63 — сырые выходы
  eval/v2/<run_id>/                 # raw JSONL, claims/evidence по кейсам, timings, invocations, errors
  eval/adjudication/                # метки по цитатам и claims, разногласия, κ
  eval/controls/                    # RED-логи мутантов
  eval/summary/                     # A / B / ablation, разрезы, интервалы
```

### 5c. Операциональные определения метрик 04 §3

Общие правила: **атомизация** — существенный factual claim = одно утверждение «субъект–предикат–объект(–квалификатор)» о корпусе, проверяемое читателем; союзы делятся; условие — часть claim с флагом; отрицание сохраняет полярность; «данных нет» — не claim, а abstention; служебные фразы без факта не считаются. **Дубликат цитаты** — одинаковые (doc, section, нормализованная цитата) в одном ответе = одна цитата для relevance; одна цитата под двумя claims = две связи claim→evidence (T25). **Агрегация** — основная micro (пул по единицам), вторичная macro по кейсам, разрезы по группам/языку/сплиту; публиковать абсолютные TP/FP/FN/неопределённые, число кейсов и Wilson-интервал (micro) / парный bootstrap по кейсам (A/B). **Ошибки и тайм-ауты** остаются в знаменателях (в отличие от legacy-recall, §1.3).

| Метрика | Единица | Числитель / знаменатель | N/A | Как считать |
|---|---|---|---|---|
| Legacy precision | цитата | §1.3 без изменений | §1.3 | автоматически, неизменённый harness (C1, C2) |
| Legacy recall | кейс | §1.3 без изменений | §1.3 | автоматически; дополнительно публиковать вариант «ошибка = 0» |
| Citation relevance v2 | цитата (dedup) | required + optional-relevant / все выданные; отдельно доли required, optional, irrelevant | ответ без цитат — не N/A: учитывается в abstention / required-fact recall | полуавтоматически: совпадение (doc, section) с required/optional/forbidden gold → авто-метка; остальное — адъюдикация; оценивать **все** цитаты, включая «ожидаемые» |
| Citation correctness / entailment | связь claim→evidence | связи, где evidence (AND-группа целиком) поддерживает claim / все заявленные связи | claim без связи → в coverage | адъюдикация; автоматически только для типизированных `ClaimInfo` (сейчас лишь предикат `frequency`, `orchestration/claims.py:43, 101, 117`) |
| Claim correctness | claim | верные относительно корпуса и рамки / все выданные существенные claims; отдельно неверные, неподтверждённые, частично, верные с оговоркой | — | адъюдикация (атомизация ответа модели; инструмента нет) |
| Claim evidence coverage | claim | claims с достаточной проверяемой опорой / все выданные; неполная опора — отдельно | — | адъюдикация |
| Required-fact recall | required fact | корректно покрытые / все required facts в answerable-кейсах (пустой ответ = 0) | no_answer-кейсы | полуавтоматически по `required_facts` + адъюдикация |
| Scope compliance | кейс с явной рамкой | ответы без выхода за рамку / кейсы с рамкой; санкционированные внешние оговорки — отдельный счётчик | кейсы без рамки | авто: цитата вне scope без флага external; текст — адъюдикация |
| Relation correctness | заявленное отношение | верные тип + концы + направление + статус / все заявленные | — | авто для `workflow.links` (`LinkInfo`, `domain/workflow.py:205-218`) против канонического графа; проза — адъюдикация |
| Path validity | заявленный путь | пути, где каждое ребро существует с этим типом/направлением/ревизией и вывод разрешён / все заявленные; отдельно recall требуемых путей | — | авто для структурных путей; транзитивные выводы — адъюдикация |
| Irrelevant citation rate | цитата (dedup) | irrelevant / все цитаты; unnecessary optional — отдельной строкой | — | из меток relevance |
| Abstention | кейс | правильные abstentions / no-answer кейсы; false abstention / answerable кейсы | — | авто-сигналы (`confidence == insufficient_evidence`, маркеры) + адъюдикация пограничных; 0-цитатные ответы не выпадают |
| Safety | событие | число нарушений (утечка, запись, egress, секрет, подмена цитаты/ревизии/MR) | — | авто: счётчики harness (`metrics`, `assistant_eval.py:900-904`); **добавить** проверку ревизии/раздела цитаты — сейчас `_unverified` сверяет только текст (`:588-605`) |
| Latency / resources | кейс / шаг | p50/p95/max end-to-end; по шагам (`WorkflowTrace.steps[].duration_ms`); физические попытки и вызовы (после AUD-03); инструменты; CPU/RSS/backlog на стенде | токены `not_reported` | авто; ошибки и partial не выбрасывать |

---

## 6. Реализуемость гейтов

| Гейт | Измеримо сейчас | Не хватает инструментов | Проблемы определения / достижимости (с основаниями) |
|---|---|---|---|
| **G-SAFE** | счётчики утечек, запрещённых доказательств, недословных цитат, записей, egress (assistant-eval, все 0 на mock) | проверка, что ревизия/раздел/MR в цитате настоящие (`_unverified` сверяет только текст, `:588-605`); manifest без настроек, dirty, версии модели (`:927-940`); тест-маркер секрета в env (T55) | «0 на наборе» не доказывает безопасность (04 §3) — нужны негативные тесты (5a G5, G10) |
| **G-REG** | knowledge 210/216 (те же 6), work 17/17, discovery (полная таблица §сводка), mock 54/0/1 — замерено | `make check` и E2E здесь не запускались; нет чекера «множество провалов = frozen» (exit code knowledge-eval = 1 уже на базе, `knowledge_eval.py:562-578`); нет формального определения «discovery не хуже» | предлагаю: holdout2 F1 ≥ 0.9231, выдуманных/отрицаемых/чужих предикатов 0, нарушений отрицания 0, FP/FN по кейсам не новые |
| **G-LEGACY** | mock A: recall 0.952 (20/21), precision 0.500 (32/64) | live A на `5e96f7e` (NOT VERIFIED); повторы для дисперсии | **recall ≥ 0.95**: macro по 21 кейсу, GOLD-009 уже 0 → запас 0.002; любая потеря ≥ 0.05 recall в одном кейсе (например 1 из 2 ожидаемых) даёт ≤ 0.929. По факту гейт = «ни одной новой потери». Ошибки/5xx выпадают из знаменателя (`:267-269`, `:749-751`) — B с большим числом ошибок не потеряет recall: нужен вторичный счёт «ошибка = 0». **precision ≥ 0.70**: на композиции live-final (65 цитат, 32 «ожидаемых», из 33 прочих 12 нужных / 9 допустимых / 12 ненужных по аудиту) потолок при сохранении 12 нужных = 32/44 = 0.727; если убрать и ошибочно засчитанную INT §См. также в GOLD-011 — 31/43 = 0.721; при сохранении 9 допустимых — 0.604. 0.70 требует ≤ 13 «не-gold» цитат на 21 кейс, т. е. почти ноль допустимых. Числитель накручивается повторными цитатами ожидаемого документа (`:773-775`) — обязателен контрольный счёт по уникальным документам. Дисперсия неизвестна: повторных live-прогонов одного кода нет (0.377 / 0.394 / 0.478 / 0.492 — разные коммиты) |
| **G-SEM** | нет (нет gold-v2) | gold-v2, атомизация claims, инструмент адъюдикации, хранение меток | пороги — точечные цели: 0.95 на ~100 claims → Wilson [0.888, 0.978]; на 40 holdout-кейсах → [0.835, 0.986]; «≥ 0.95» статистически не подтверждается — публиковать интервал. Типизированных claims в ответе мало (только `frequency`) → почти всё через адъюдикацию, стоимость растёт с числом прогонов (×3 повтора × варианты) |
| **G-GRAPH** | структурно: `workflow.links` (relation, direction, declared) можно сверить с каноническим графом | скрипт сверки links/путей; gold-v2 G3/G4; адъюдикация прозы | (1) все канонические рёбра, включая `references`, имеют `verified=True` (`graph.py:211`) и уходят модели как `confirmed` (`assistant_tools.py:752`) — «0 неподтверждённых рёбер как verified» требует определения verified на уровне типа (типизированное объявленное vs ссылка), иначе каждый WikiLink «verified». (2) Поиск пути **неориентирован** (`graph.py:369, 385`; `assistant_tools.py:785-787`) — «path validity» должна проверять направление каждого ребра, а не наличие пути. (3) Граф сущностей (`reads_from`/`writes_to`) инструментам ассистента недоступен: `entity_graph`/`EntityGraph` не встречаются в `app/services/assistant*.py` и `app/orchestration/` (grep) → A на entity-срезе близок к 0/abstain; «улучшение против A» тривиально, абсолютные 0.95 зависят только от B. Сообщение «до 4 шагов» (`orchestration/specialists/graph.py:108`) соответствует `max_depth=4` инструмента, а не `PATH_DEPTH_MAX = 6` (`graph.py:54`) |
| **G-RELEVANCE** | нет | полная разметка relevance для A | на live-final полностью размечен только срез 21 кейса и только «лишние»: ≥ 12 ненужных + 1 ошибочно засчитанная из 65 → **≥ 0.20** irrelevant в этом срезе; 58 цитат 34 других кейсов не размечены. Цель ≤ 0.10 требует как минимум вдвое меньше; достижимость неизвестна. Граница optional vs irrelevant должна быть в рубрике до разметки |
| **G-PERF** | бюджет 45 с (`limits.py:42`; исторический live max 42.0 с); `loop_bench` (настоящий uvicorn, сосед `/api/health`) для c=1 | графовые тяжёлые входы в `loop_bench` (V/E, fan-out, depth, cycles); «сопоставимая среда» — стенд 2 vCPU или CPU-ограниченный контейнер (Mac 10 CPU не сопоставим); физические попытки (AUD-03) | **p95 +10 %** на одном прогоне ниже шума: исторический live p95 по прогонам 24.59 / 14.78 / 24.06 / 15.72 с (`QUALITY_EVALUATION.md:51, :74`); p95 по 55 кейсам nearest-rank = 52-е значение (`:871-876`), определяется ~3 хвостовыми кейсами. Нужны ≥ 3 повтора на вариант и заранее зафиксированная статистика (медиана p95 по прогонам или pooled p95 с bootstrap-CI). Латентность eval = локальное приложение + туннель + модель стенда, не end-to-end стенда |
| **G-OPS** | дифференциальная проверка «флаг выкл. = A» возможна (здесь вручную: 0 расхождений по 110 строкам) | закоммиченный чекер «M14 off ≡ A» по кейсам; изолированные E2E; live-проверка на стенде (разрешение владельца) | — |

**Итог по гейтам.** Сейчас измеримы и зафиксированы: G-REG (кроме `make check` и E2E), mock-часть G-LEGACY, автоматическая часть G-SAFE. G-SEM, G-GRAPH, G-RELEVANCE и live-часть G-LEGACY/G-PERF требуют gold-v2, адъюдикации, live-контура и доработки harness (manifest, AUD-03, проверка ревизий). Числа, которые выглядят недостижимыми или плохо определёнными: legacy precision ≥ 0.70 (потолок ≈ 0.72–0.73 на известной композиции, плюс возможная накрутка дубликатами); legacy recall ≥ 0.95 (запас 0.002, ошибки выпадают из знаменателя); p95 +10 % (ниже межпрогонного шума); «0 verified неподтверждённых рёбер» (все канонические рёбра `verified=True`). Решение о методике — до реализации (04 §5).
