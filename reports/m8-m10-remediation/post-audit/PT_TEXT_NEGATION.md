# PT — граница предложения и отрицание (DEF-27, O-12, часть DEF-16)

Ветка `post/t-text-negation`, база `39ab812` (код = `4e5336c`), исправление — коммит `4219efc`.
Повторный аудит `4e5336c` (R-5, R-2) признал DEF-27 / O-12 и часть DEF-16 исправленными частично. Синтетические
данные, без сети, модели, GitLab и Hetzner.

## 1. Причины

| Что | Причина |
|---|---|
| Цитата / гипотеза через «.)», «."», «.»», «?)», «!»», «…» | Разделитель `extract._sentences` резал только по `(?<=[.!?;:])\s+`: после знака должен стоять пробел, закрывающая скобка или кавычка мешала; «…» не был концом предложения. Этим разделителем пользуются правила M10, проверка цитаты модели, цитаты объявлений M9 и противоречия графа — дыра была во всех четырёх путях |
| «is not writing», «is not written by», «stopped writing», «перестал писать» → verified | Отрицание проверялось только при глаголе-признаке из `_CUES` (`writes?`, `пишет`…). Нет признака — цитата M9 «не проверялась»; «stopped / перестал / прекратил» вообще не были отрицанием (а «перестал записывать» давало M10 явную гипотезу) |
| Граф не видел «X is not applied to Y», «К Y правило X не применяется», строку таблицы | Противоречия брались только из отрицательных свидетельств правил, а правилам нужен глагол-признак МЕЖДУ именами: `applied to` не признак, в русском пассиве и в строке таблицы сказуемое стоит после обоих имён |

## 2. Исправление (`services/relationship_discovery/extract.py`, `services/entity_graph.py`)

1. **Один разделитель.** `_SENTENCE_END = [.!?;:…]` + закрывающие `) ] } » " ' ” ’ “ * _` + пробел. Им пользуются
   `_sentences` (правила, проверка модели, цитаты M9, противоречия) и разрезы кусков `_cut`. Обратная кавычка
   закрывающей не считается: `` `ACC_.*` `` не обрывает предложение. `domain/text.py` `split_sentences` (поиск) не
   менялся, поэтому `make knowledge-eval` не нужен.
2. **Отрицание.** В `NEGATION_RE` добавлено прекращение: `stop(s|ped)` / `ceas(e|es|ed)` / `quit` / `discontinu…` перед
   герундием или «to + глагол»; «перестал/а/о/и, перестаёт, перестанет», «прекратил…», «прекраща…». «not only / just /
   merely», «не только» — не отрицание.
3. **Общая проверка части предложения** `_Clauses.denies(first, later, predicate, names)` — не по списку форм глагола.
   Отрицание отрицает утверждение «first … later», если:
   - стоит прямо перед одним из двух имён («…, not into Y», «а не в Y»);
   - стоит в части предложения до второго имени и управляет словом той же связи — первым словом-сказуемым после
     отрицания. Слова-сказуемые = глаголы-признаки + основы (`_PREDICATE_STEMS`: `writ*`, `load*`, `пи(ш|са)*`,
     `запис*`, `appl(y|ies|ied|ying)`, `примен*` …) — они только определяют, КАКУЮ связь отрицает отрицание, и никогда не
     создают гипотезу;
   - сказуемое стоит после обоих имён и отрицание идёт сразу за вторым именем (без запятой и другого имени);
   - часть предложения опровергнута после второго имени («…, ошибочно», «The claim that … is false»).
   Не отрицание связи: отрицание при другом сказуемом («X is not reading from Y» для `writes_to`), перед другим
   именем («X, not Z, …»), без сказуемого («не ниже 98 %», «is not null»).
4. **Где применяется.** M10 правила и модель: `_clause_reason` → `negated`, если старая проверка признака ИЛИ
   `denies`. Цитаты M9: `statement_denied(..., quote=…)` с объявленными именами (ключ, имя, псевдонимы); без признака
   тоже. Если предложение называет одно имя — отрицание части предложения цитаты, управляющее объявленной связью.
   Противоречия M9: второй проход той же проверкой по выбранным предложениям.

## 3. Формулировки: до / после

| Путь | Формулировка | До (`39ab812`) | После (`4219efc`) |
|---|---|---|---|
| M10 модель | цитата через «.)», «."», «…» (`test_ra_def27_*`) | принята | `crosses_sentence` |
| M10 модель | то же через «.»», «?)», «!»» | принята | `crosses_sentence` |
| M10 правила | «(X writes reports.) Y …», «"…." Y», «.»», «?)», «!»», «…», «.**», «.”» | гипотеза X→Y | нет гипотезы |
| M9 цитата | «"X writes reports." Y», «(X writes reports.) Y», «X … отчёты… Y» | verified с цитатой из двух предложений | verified без фрагмента + `entity_quote_crosses_sentence` |
| M9 цитата | «.»», «?)» | то же | то же исправлено |
| M9 цитата | «X is not writing into Y» | verified с отрицающей цитатой | связи нет, `entity_quote_negated` |
| M9 цитата | «Y is not written by X» | verified | `entity_quote_negated` |
| M9 цитата | «X stopped writing into Y» | verified | `entity_quote_negated` |
| M9 цитата | «X перестал писать в Y» | verified | `entity_quote_negated` |
| M9 цитата | «Y is not loaded by X», «has stopped loading», «ceased to write», «перестала загружать», «прекратил выгрузку», «X writes reports and is not writing into Y» | verified | `entity_quote_negated` |
| M9 цитата | «into Y» из «X does not write into Y» (аудит: «задокументированный пробел») | verified | `entity_quote_negated` |
| M10 правила / модель | «X перестал записывать в Y», «перестали загружать», «прекратил загружать», «ceased to write», «stopped to load», «writes reports and is not writing into Y» | явная гипотеза | отрицательное свидетельство / `negated` |
| M10 правила | «X writes into C, not into Y» | гипотеза X→Y | X→Y отрицается, X→C остаётся |
| Граф | «RULE is not applied to DS» | нет замечания | `entity_relation_contradicted` |
| Граф | «К DS правило RULE не применяется» | нет | есть |
| Граф | строка таблицы «\| RULE \| DS \| не применяется к нему \|» | нет | есть |
| Граф | «DS is not written by INT», «INT stopped writing into DS», «INT перестал писать в DS», «RULE перестало применяться к DS» | нет | есть |

Позитивные контроли (остаются verified / гипотезой / без замечания): «X writes into Y but does not read from it»,
«writes not only to Y», «записывает не только итоги в Y», «stops at 06:00 and then writes», «X feeds Y, which is not
public», «writes data that is not encrypted into Y», «получатель — Y» после «;», «RULE-NOT-NULL…», «X is not reading
from Y» (другая связь), «…, which is not stored elsewhere», «не путать с Z» в таблице, «не ниже 98 %», «is not null».

## 4. Тесты

TDD: `backend/tests/test_post_audit_sentences_negation.py`. Первая партия (81 тест) до исправления: **56 failed,
25 passed** (прошли только позитивные контроли и уже работавшее «...»); после — 81 passed. После замера корпуса
(п. 5) добавлены 4 случая «не ниже 98 %» / «not null»: 2 упали на промежуточной версии, затем исправлено; плюс
страховочный тест «предложение называет одно имя». Итог: **86 passed**.

Команды (из `backend/`):

```
../.venv/bin/python -m pytest tests/test_post_audit_sentences_negation.py -q            → 86 passed in 0.10s
../.venv/bin/python -m pytest tests/test_post_audit_sentences_negation.py tests/test_entity_graph.py
  tests/test_entity_graph_api.py tests/test_entity_graph_audit_fixes.py tests/test_entity_graph_contradiction.py
  tests/test_entity_schema.py tests/test_relationship_discovery.py tests/test_relationship_discovery_quality.py
  tests/test_relationship_extraction.py tests/test_relationship_lifecycle.py tests/test_relationship_remediation.py
  tests/test_onboarding_relations.py tests/test_discovery_eval.py tests/test_m9_m10_audit_fixes.py
  tests/test_onboarding.py tests/test_onboarding_remediation.py tests/test_onboarding_lifecycle.py
                                                                                        → 375 passed in 28.60s
../.venv/bin/ruff check app tests                                                       → All checks passed!
../.venv/bin/ruff format --check app tests                                              → 326 files already formatted
../.venv/bin/mypy app                                                                   → Success: no issues found in 177 source files
```

`make check` и Playwright по поручению не запускались. Полный `pytest` тоже не запускался (поручено — только
целевые файлы).

Пробы повторного аудита (копии в scratchpad, только чтение): `test_indep_o12.py` + графовая часть `test_indep_def16.py`
(`test_b_*`) — **43 passed, 1 failed**; `test_ra_def27_model_sentence.py` — **4 passed**. Единственный упавший —
`test_documented_gap_quote_without_verb_from_negating_sentence`: он закрепляет СТАРОЕ поведение («цитата без глагола
не проверяется», ожидает связь); теперь связи нет и есть `entity_quote_negated` — намеренно, в строгую сторону.

## 5. Замеры

**`make discovery-eval`** (70 случаев, SCRIPTED_ONLY). До (`39ab812`) и после (`4219efc`) — одинаково, отчёты
`report.md` / `report.json` совпадают, кроме времени работы:

| Выборка | Связи P / R / F1 | Нарушения отрицаний |
|---|---|---|
| train | 1.0 / 1.0 / 1.0 (tp 17, fp 0, fn 0) | 0 |
| dev | 0.9 / 0.6429 / 0.75 (tp 9, fp 1, fn 5) | 0 |
| eval (dev-quality) | 1.0 / 0.8947 / 0.9444 (tp 17, fp 0, fn 2) | 0 |
| holdout2 | 0.9231 / 0.9231 / 0.9231 (tp 12, fp 1, fn 1) | 0 |
| all | 0.9649 / 0.873 / 0.9167 (tp 55, fp 2, fn 8) | 0 |

Двойник модели: придуманных 70 → оставлено 0; отрицаемых 9 → 0; чужой предикат 63 → 0; верных 63 → 56 (до и после).

**Замороженный gold аудита (правила).** До — `logs/final-gold-e71dfd2.log` (код этих файлов тот же, что в базе).
После — `make_replay.sh post-pt-after <worktree>` → `replay/post-pt-after`, затем
`PYTHONPATH=audit_tests:src/backend .venv/bin/python audit_tests/m10/gold_eval.py` (exit 0, sha gold `511fa0df…` тот же):

| Режим / выборка | До: rel P / R / F1 (tp, fp, fn) | После |
|---|---|---|
| rules holdout | 0.92 / 0.92 / 0.92 (23, 2, 2) | 0.92 / 0.92 / 0.92 (23, 2, 2) |
| rules dev | 0.9545 / 0.6 / 0.7368 (21, 1, 14) | 0.9565 / 0.6286 / 0.7586 (22, 1, 13) |
| rules all | 0.9362 / 0.7333 / 0.8224 (44, 3, 16) | 0.9375 / 0.75 / 0.8333 (45, 3, 15) |
| hostile_service all | 0.94 / 0.7833 / 0.8545 (47, 3, 13) | 0.9412 / 0.8 / 0.8649 (48, 3, 12) |
| hostile_isolated all | 0.9388 / 0.7667 / 0.844 (46, 3, 14) | 0.94 / 0.7833 / 0.8545 (47, 3, 13) |

Holdout всех режимов не изменился. **Перевёрнутый случай — один, dev:** `E30` (тег `negation_trap`) «Не только
INT-CRM-LOAD записывает в DATASET-CUSTOMERS: туда же пишет INT-HR-FEED.» — раньше «не» из «не только» считалось
отрицанием: пропуск (FN) и ложный конфликт «оспорено AUD-E30» у трёх других документов (E52B, E59, E72). Теперь —
верная гипотеза (TP), ложные конфликты исчезли. Причина — общее правило «не только / not only — не отрицание»
(выведено из уже существующего теста `writes not only to …`), не подгонка под gold; holdout не открывался. Падений
метрик нет.

**Корпус демо-базы (дополнительно).** Граф сущностей по `fixtures/knowledge` (83 документа) и 8 снимкам
`fixtures/knowledge_updates/*`: связи и замечания до и после совпадают полностью. Промежуточная версия давала одно
ложное замечание (`DEMO-SRC-011`, строка «для Process Overview — не ниже 98 % по `process_id`»): правило «отрицание без
сказуемого отрицает любую связь» убрано, добавлены тесты на «не ниже» и «not null».

## 6. API, GitLab, другие агенты

- API-контракты и схемы не менялись: новые случаи дают уже существующие коды (`crosses_sentence`, `negated`,
  `entity_quote_crosses_sentence`, `entity_quote_negated`, `entity_relation_contradicted`). GitLab не затронут.
- Поведение строже: утверждённый документ, чья цитата объявления теперь читается как отрицание, теряет связь в графе
  (ошибка `entity_quote_negated`) — в демо-корпусе таких нет (замер выше).
- Провенанс в `entity_graph.py` (зона PP) не трогался: изменены только `_quote_problem` (+ `_occurrences`), её вызов и
  `_contradictions` (+ `_labels`).
- Для PK/PP (M8, `onboarding/*`): конфликты пакета берутся из `extract_rules().negatives` и получают новые формы
  автоматически. Обходы DEF-16 в самом M8 (отрицание в утверждённом документе вне пакета, связь из YAML, обрезка причин
  в MR, встречное направление) — не в моих файлах, не исправлялись.

## 7. Что не закрыто

- Отрицание без слова-сказуемого (ячейка «нет» под заголовком «Применяется»; «X is not related to Y») не
  распознаётся — сознательно: иначе «not null» и «не ниже 98 %» ломали бы verified-связи.
- Отрицание перед глаголом по-прежнему отрицает и соседнюю связь («A, not C, writes into B» → отрицание и для A;
  «A не позднее 06:00 загружает в B» → отрицание) — было и на базе, осторожная сторона, не менялось.
- Цитата M9 через противопоставление («A пишет в C, а B …») не проверяется на `out_of_clause` — не отрицание, вне задачи.
- Живая модель и GitLab — NOT_RUN (вне области).
