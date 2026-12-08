# M13.1 — целевая перепроверка AUD-01 / AUD-02: передача аудитору

**Статус разработчика:** `M13_1_AUDIT_REMEDIATION_COMPLETE / READY_FOR_TARGETED_RECHECK`. Вердикт аудита `BLOCKED`
остаётся в силе до перепроверки.

## Объём

Решение владельца: адресное исправление AUD-01 и AUD-02 и **целевая** независимая перепроверка этих двух пунктов (и
смены контракта проверки KQ-PROV-07, которая нужна для критерия «≤ 6 провалов knowledge eval»). Новый полный аудит не
нужен. Остальные пункты аудита — в бэклоге или приняты владельцем (`AUD01_AUD02_REMEDIATION.md` §5).

## SHA

| что | SHA |
|---|---|
| выпущенный M13 (`main`) | `1db00b6` |
| аудированный код / вершина PR #40 на момент аудита | `83ca477` / `343a881` |
| **код для перепроверки** | **`911a668276ec8c76d2a6fd2f1f9f1aa75bfc2b24`** (`bcc4a52` → `c0bdbcf` → `911a668` поверх `343a881`) |
| вершина ветки `feature/m13-1-stabilization` | коммит отчётов сразу после `911a668`; точный SHA — в описании PR #40 |

Код между `911a668` и вершиной ветки не меняется — только `reports/` и `docs/`. Проверить: `git diff --stat 911a668 HEAD`.

Ветка аудитора `audit/m13-1-independent-audit` (`1a3aa2c`) — локальная, в PR #40 не входит; её публикация — решение
владельца.

## Что читать

```bash
git diff 343a881 911a668 --stat
git diff 343a881 911a668 -- backend/app/domain/attribution.py
```

- `backend/app/domain/attribution.py` — единственный изменённый модуль продукта для AUD-01/AUD-02 (docstring модуля
  описывает роли слов связи и стоимость);
- `backend/app/evaluation/knowledge_eval.py` — поле оракула `cited_status` (5 строк);
- `fixtures/eval/cases_answer_quality.yaml` — KQ-PROV-07;
- инструменты: `backend/app/evaluation/attribution_bench.py` (замеры функций и настоящего uvicorn),
  `backend/app/evaluation/attribution_equivalence.py` (эквивалентность решений);
- тесты: `backend/tests/test_m131_aud01_attribution_linear.py`, `test_m131_aud02_relation_roles.py`,
  `test_m131_kq_prov_07_oracle.py`.

## Воспроизведение (из `backend/`, без сети, только синтетика)

Общий `.venv` нескольких checkout может импортировать пакет `app` из другого дерева — запускайте с `PYTHONPATH=$PWD`.

**1. Целевые тесты (GREEN на `911a668`: 241 / 241).** В `pyproject.toml` уже есть `addopts = "-q"`; второй `-q`
скрыл бы итоговую строку.

```bash
PYTHONPATH=$PWD python -m pytest -p no:cacheprovider \
  tests/test_m131_aud01_attribution_linear.py tests/test_m131_aud02_relation_roles.py \
  tests/test_m131_kq_prov_07_oracle.py tests/test_m131_claim_attribution.py \
  tests/test_m131_r6_frequency_attribution.py tests/test_m131_r6_m10_uncertain.py tests/test_m131_r6_typed_relations.py
```

**2. RED на аудированном коде.** Скопируйте новые тесты и бенч в checkout `343a881` (или `c0bdbcf` — для части 2) и
запустите те же тесты. Часть тестов AUD-01 на старом коде идёт часами (512 КБ серии пробелов) — ограничивайте время
(`timeout` / `alarm`) и выбирайте параметры через `-k`:

```bash
git worktree add --detach ../skh-343a881 343a881
cp app/evaluation/attribution_bench.py ../skh-343a881/backend/app/evaluation/
cp tests/test_m131_aud0*.py tests/test_m131_kq_prov_07_oracle.py ../skh-343a881/backend/tests/
cd ../skh-343a881/backend && PYTHONPATH=$PWD python -m pytest -p no:cacheprovider -rf \
  tests/test_m131_aud02_relation_roles.py tests/test_m131_kq_prov_07_oracle.py      # 21 failed of 82
PYTHONPATH=$PWD python -m pytest -p no:cacheprovider -rf tests/test_m131_aud01_attribution_linear.py \
  -k "auditor_reproduction or governed-many_relation_words or m13_claims_of-relation_chain or roles-many_ids"
# 4 failed: ×14,9 / ×14,2 / ×15,3 при ×4 входа; claims_of 2,21 с CPU на 10 КБ (~6 мин)
```

Пять тестов части 2 (`-k inside_one_token`) на `343a881` падают с `AttributeError`: функции `governance()` там ещё нет —
это не RED. Их RED — на `c0bdbcf` (тот же способ, `git worktree add --detach ../skh-c0bdbcf c0bdbcf`): 5 failed,
1,44–3,78 с CPU на 64 КБ при пределе 0,25 с. Поведение `343a881` на этих формах — в замере функций (шаг 3).

**3. Функции: время CPU по размерам** (родитель запускает дочерний процесс с `PYTHONPATH` указанного дерева; бенч — из
`911a668`):

```bash
PYTHONPATH=$PWD python -P app/evaluation/attribution_bench.py functions --tree <корень checkout> \
  --out functions.jsonl --repeats 3 --timeout 60 [--sizes 10,20,40,80,160,320] [--shapes …] [--consumers …]
```

15 форм входа (`SHAPES` в бенче): пробелы между ID и после слова связи, пробелы с табуляцией и переносом, множество
ID, множество слов связи, цепочка «A и B и …», короткие корректные отношения, текст без ID, WikiLink, русские и
английские операторы вместе, слова связи внутри одного длинного токена (5 вариантов). Потребители: `claims_of` (M13),
`m12_claims` (M12 `frequency_mismatch`), `m10_rules` (M10), `governed`, `clauses`, `roles`. В конце печатается
таблица медиан и максимальный рост при удвоении (≈2 — линейно, ≈4 — квадратично).

**4. Настоящий uvicorn: массовый импорт и проверка M12 рядом с обычным читателем.** Бенч поднимает `python -m app`
выбранного дерева на синтетической копии базы (offline, mock AI) и во время тяжёлого запроса непрерывно запрашивает
`/api/health` и `/api/documents/DEMO-PROC-009`:

```bash
PYTHONPATH=$PWD python -P app/evaluation/attribution_bench.py http --tree <корень checkout> --out http.jsonl \
  --routes onboarding_zip onboarding_upload draft_quality_review --repeats 3 --timeout 120 --stop-after 60
```

Так мерялись `911a668` и `1db00b6` (810 запросов, ~10 мин на дерево); `343a881` — с `--sizes 10,20,40,80,160
--stop-after 20`: серия останавливается после первого запроса дольше 20 с.

`onboarding_zip` — путь аудитора (один `.md` в ZIP STORED); `onboarding_upload` — тот же файл без архива;
`draft_quality_review` — проверка M12 черновика `DEMO-ADR-002` с вставленным текстом. Поля строки: `t_s` (тяжёлый
запрос), `neighbour_max_s` (худшая задержка соседа), `neighbour_max_gap_s`, `status`.

**5. Эквивалентность решений части 2** (ожидается 0 расхождений; контроль чувствительности — против `343a881`: 1 734
расхождения на 20 000 текстах, это изменение AUD-02):

```bash
git show c0bdbcf:backend/app/domain/attribution.py > /tmp/attribution_ref.py
PYTHONPATH=$PWD python -m app.evaluation.attribution_equivalence /tmp/attribution_ref.py --texts 200000 --seed 1
```

**6. Регрессия eval:**

```bash
PYTHONPATH=$PWD python -m app.evaluation.knowledge_eval --kb ../fixtures/knowledge --cases ../fixtures/eval --label x --out <dir>
# 210 / 216; с прежним оракулом KQ-PROV-07 (копия fixtures/eval, cases_answer_quality.yaml из 343a881) — 209 / 216
PYTHONPATH=$PWD python -m app.evaluation.assistant_eval --kb ../fixtures/m13/knowledge --cases ../fixtures/m13/eval --mode both --label x --out <dir>
PYTHONPATH=$PWD python -m app.evaluation.discovery_eval --cases ../fixtures/relationship_eval/cases.yaml --out <dir>
PYTHONPATH=$PWD python -m app.evaluation.work_eval --out <dir>
cd .. && make check
```

Ожидаемые числа — `AUD01_AUD02_REMEDIATION.md` §4.

## Предлагаемые проверки

1. AUD-01: свои враждебные входы аудитора против `claims_of`, M12 `_claims`, M10 `extract_rules` на 128 → 512 КБ —
   рост при ×4 входа должен оставаться ≈ ×4. Классы, которые мы проверили, перечислены выше и в §1 отчёта; особенно
   интересны новые попытки заставить одно и то же место текста читаться многократно.
2. AUD-01 сквозной: ZIP STORED 40–320 КБ через `POST /api/onboarding/batches` — сосед не ждёт дольше ~1 с.
3. AUD-02: формулировки аудитора (M13 / M12 / M10) и контрольные случаи исходного дефекта — таблица §2.2.
4. KQ-PROV-07: что изменилась только проверка — ответ, поиск и остальные оракулы те же (§3).
