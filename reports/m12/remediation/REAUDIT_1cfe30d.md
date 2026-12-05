<!-- Копия отчёта независимого повторного аудитора (агент, не участвовавший в исправлениях), файл `~/skh-m12-reaudit/REAUDIT_1cfe30d.md` от 2026-12-05. Изменение одно: абсолютный путь домашней папки заменён на `~`. Остальной текст — без изменений. -->

# Независимый повторный аудит M12 — вершина стопки `1cfe30d`

Дата: 2026-12-05 (macOS, Python 3.12, офлайн, только синтетические данные).
Роль: независимый проверяющий, только чтение. Исправлений не вносил. Коммитов, push, merge и комментариев к PR не делал. Сервер и SSH не трогал, настоящие GitLab и Confluence не вызывал.

## 1. Что проверялось (точные SHA)

| Объект | Ветка | SHA |
|---|---|---|
| Вершина стопки (PR #25, G4 + отчёт разработчика) | `feature/m12-g4-structured-tables` | `1cfe30da97f1fb2a3547060f39074de61db04b81` |
| Код вершины без отчёта | — | `0d01906` (`git diff 0d01906 1cfe30d` = только `reports/m12/remediation/REPORT.md`) |
| PRE-01, собственный PR #26 | `fix/pre-m12-yaml-isolation` | `6f98106c94d26d99059defe6f2a0877131507635` (основан на `main`) |
| #20 G0 / #21 G1 / #22 G2 / #23 G3 / #24 G5 | `feature/m12-g0…g5` | `c926911` / `818f2ea` / `30dbc91` / `4387ff0` / `1404499` |
| Вершина исходного аудита («old») | — | `af0da2fc4c5e734e2889699923d406526769b0df` |
| `main` (база сравнения) | `main` | `ad390bec18077aa6f9c67064ba7a66895ec0c061` |
| Исходный аудит | `audit/m12-independent-audit` | `b4e88e5` |

Головы веток на `origin` совпадают с таблицей. Все головы стопки являются предками `1cfe30d`. `6f98106` основан на `ad390be`.

## 2. Независимость

- Я отдельный агент, запущенный только для повторного аудита. В исправлениях M12 не участвовал.
- Отчёт разработчика (`reports/m12/remediation/REPORT.md` в `1cfe30d`) прочитал только после всех своих проверок.
- Тесты исходного аудита запускал из `git archive b4e88e5`: `~/skh-m12-reaudit/audit_from_git/m12-independent-audit-af0da2f`. Эта копия побайтно совпадает с `~/skh-m12-remediation/audit/m12-independent-audit-af0da2f` (`diff -rq` без `__pycache__`: различий нет). Оригинал не изменялся.
- Работал только в своих отсоединённых worktree (`~/skh-m12-reaudit/{tip,old,main,pre01}`) и в своей рабочей папке.
- Что я не могу гарантировать:
  - Я та же модель (Claude), что и агент-разработчик, поэтому слепые зоны у нас могут совпадать. Чтобы снизить этот риск, писал собственные враждебные контроли и не опирался на тесты разработчика.
  - Атрибуция MR проверена только на GitLab-дублёре (`tests/support/gitlab_mock.py`). Поведение настоящего GitLab не проверено.
  - Живая модель не вызывалась: использовались только скриптовые дублёры и шпионы.
  - Сессия один раз продолжалась после сжатия контекста. Все утверждения ниже опираются на журналы на диске, их пути указаны.

## 3. Метод

1. Проверил SHA и стопку (раздел 1).
2. Прогнал исходные наборы аудитора g1, g2, g3, g5 и cross на `old` и на вершине, по одному разу. g4 запускал из копии с TS-бандлом, пересобранным под каждое дерево:
   - для вершины: `~/skh-m12-reaudit/scratch/tests`;
   - для old: `~/skh-m12-reaudit/scratch/tests_old`.
3. Написал собственные враждебные контроли по каждому пункту: `~/skh-m12-reaudit/controls/`, запуск через `run.sh <дерево> <тест>`. Каждый контроль прогонялся на вершине и на `old`, для PRE-01 также на `main` и `6f98106`.
4. Регрессия:
   - `make check`;
   - оценки вершины против `main`;
   - `make core-only-check`;
   - последовательность миграции G3;
   - M12 Playwright: один прогон, G4-12 OFF на офлайн-стеке;
   - спецификация G4-12 аудитора с флагом OFF на вершине и на `old`;
   - тесты связей задача↔документ.
5. После этого прочитал отчёт разработчика и сравнил (раздел 8).

## 4. Вердикты по пунктам

### PRE-01 (P1 в `main`) — **PARTIAL**

**Исходные репродукторы аудитора, old → new.** Журнал: `~/skh-m12-reaudit/logs/pre01_auditor_old_new.log`.
- `g1/test_g1_invalid_date.py` (2) и `g1/test_g1_rule.py -k impossible_calendar` (2):
  - на `main` 4 failed;
  - на `6f98106` и на вершине 4 passed.
- `g2/test_g2_context.py`, глубокий YAML:
  - на `main` 2 failed, маршрут черновика отвечает 500;
  - на `6f98106` и на вершине `test_preexisting_one_deep_yaml_file_does_not_break_other_documents` passed;
  - `test_preexisting_deep_yaml_through_the_draft_route_is_422` failed, потому что маршрут отвечает 201, а не 422. Это действующий контракт черновиков, а не 500. Мой контроль `test_ctl_pre01_draft_contract.py` показывает, что обычная синтаксическая ошибка YAML и на `main` сохраняется с ответом 201, ошибкой `frontmatter_invalid_yaml` и `can_mark_ready=false`. Принимаю как совместимое с контрактом.

**Собственные контроли.** Файл `~/skh-m12-reaudit/controls/test_ctl_pre01.py`, 46 случаев. Враждебный frontmatter проверялся в четырёх ситуациях:
- локальный файл при старте;
- файл, добавленный после старта (каталог, поиск, issues, соседний документ);
- GitLab-дублёр;
- маршрут черновика и проверка.

Результаты (журналы `~/skh-m12-reaudit/logs/ctl_pre01_{main,pre01,tip}.log`):

| Дерево | failed | passed |
|---|---|---|
| `main` | 37 | 9 |
| `6f98106` | 14 | 32 |
| вершина | 14 | 32 |

- Исправлено. Невозможные даты в пяти формах (`reviewed_at`, `updated_at`, timestamp, вложенные, в списке) и глубина (flow 3000, block 200, mapping 500) больше не дают 500 и не роняют старт. Ошибка изолирована в load issue документа, соседние документы работают.
- Не исправлено, все 14 падений на `6f98106` и на вершине. Явные теги YAML `ra_tag: !!bool maybe`, `!!timestamp foo`, `!!int ''`, `!!float ''` выбрасывают `KeyError`, `AttributeError` и `IndexError` (`~/skh-m12-reaudit/logs/pre01_explicit_tags_exception_types_tip.log`). Эти исключения проходят мимо `load_frontmatter`, и в результате:
  - при старте приложение не стартует (`START FAILED`);
  - для файла, добавленного после старта, 500 на `/api/documents`, поиске, `/api/knowledge/issues` и соседнем документе;
  - на GitLab-дублёре падает синхронизация;
  - `POST /api/drafts` отвечает 500.
- Не исправлено: заголовок YAML `title: "\ud800"`. Он разбирается успешно, но затем `UnicodeEncodeError` в `backend/app/adapters/search/sqlite_fts.py:162` роняет старт. Журнал `~/skh-m12-reaudit/logs/ctl_def002_tip.log`, тест `test_yaml_title_surrogate_preexisting`.
- Код:
  - `backend/app/domain/schema.py:141-160` ловит `yaml.YAMLError`, `(ValueError, OverflowError)` и `RecursionError`;
  - докстринг на `schema.py:142` утверждает «Every content problem is a FrontmatterError, never another exception» — для тегов это неверно.

Почему PARTIAL:
- Собственный Draft PR есть. Оба названных в гейте вида (дата и глубина) закрыты.
- Класс дефекта «ошибка содержимого frontmatter → 500 или отказ старта» закрыт не полностью. Остаток существовал до M12, он в `main`; см. NEW-2.

### DEF-M12-001 (P1, атрибуция MR) — **PARTIAL**

**Исходные репродукторы.**
- `g5/test_g5_gitlab_attribution.py` (5 тестов a02 и a03) и `g5/test_g5_rootcause.py`: на `old` failed, на вершине passed.
- Итог набора g5: 8 failed / 28 passed → 36 passed (`~/skh-m12-reaudit/logs/suite_{old,tip}_g5.log`).

**Собственные контроли: новые синхронизации.** Файл `~/skh-m12-reaudit/controls/test_ctl_def001.py`, 19 случаев. Четыре режима слияния дублёра: merge, merge+squash, ff, ff+squash. Сценарии:
- позитивная атрибуция;
- ревьюер изменил MR, затем прямой push исходного текста T;
- ревьюер изменил MR без push;
- прямой push T при открытом MR, затем MR слит;
- три MR с одинаковым текстом;
- переименование между merge и refresh;
- ошибка GitLab на списке MR коммита: закрытый отказ и повтор на следующей проверке;
- сбой только этого запроса;
- постраничный неполный список как недостаточное доказательство;
- поздний прямой restore после атрибуции.

Результат: `old` 9 failed / 10 passed, вершина 19 passed (`~/skh-m12-reaudit/logs/ctl_def001_{old,tip}.log`). Для новых записей формулировка гейта «только доказанное соответствие MR↔revision» выполнена.

**Собственный контроль: записи, созданные кодом `main`.** Файл `~/skh-m12-reaudit/controls/test_ctl_def001_legacy.py`, тот самый остаток, который открыт.
1. Фаза A на `main` `ad390be`:
   - предложение и MR, ревьюер изменил текст, MR слит;
   - прямой коммит возвращает текст предложения, refresh;
   - `main` записывает `merged_revision=6a975a3…`, а это ревизия прямого коммита, а не MR.

   Журнал `~/skh-m12-reaudit/logs/ctl_def001_legacy_phaseA_main.log`.
2. Фаза B на вершине: та же база `app_state.sqlite3` и то же состояние дублёра.
   - «История решений» показывает `verified_merge_request`, MR !1 и пометку «GitLab подтверждает, что эта ревизия получена через этот MR…».
   - Журналы `~/skh-m12-reaudit/logs/ctl_def001_legacy_phaseB_tip_rerun.log` и первый прогон `~/skh-m12-reaudit/logs/ctl_def001_legacy_tip.log`.
3. Причина:
   - `backend/app/services/proposals.py:1688` (и `:946`): пересверка выполняется только при пустом `merged_revision`;
   - `proposals.py:808`: `merged_approvals` доверяет любому записанному `merged_revision`;
   - `docs/DECISION_HISTORY.md:199`: «Миграций нет», пересверки старых строк нет.

   Состояние дублёра и базы: `~/skh-m12-reaudit/scratch/legacy_def001_rerun/`.

Почему PARTIAL: новые синхронизации доказуемы, но строки, которые записал корневой код `main` (сравнение по тексту), M12 показывает как подтверждённые GitLab. Это тот же вред, что и в DEF-M12-001. См. NEW-1.

### DEF-M12-002 (P2, суррогаты в эхе skh-table) — **PASS**

**Исходные репродукторы.**
- cross `test_lead_g4_surrogate.py`: `old` 2 failed → вершина 4 passed.
- g4 `test_lone_surrogate_in_block_does_not_break_global_issue_list[*]` (10) и `test_long_unknown_key_message_is_bounded` (2): на `old` failed, на вершине passed.
- `test_repro_surrogate_echo_*` на вершине падают, то есть старое поведение больше не воспроизводится (`~/skh-m12-reaudit/logs/suite_{old,tip}_g4.log`, `suite_{old,tip}_cross.log`).

**Собственные контроли.** Файл `~/skh-m12-reaudit/controls/test_ctl_def002.py`. Варианты блока:
- одиночный суррогат в text, id, align, ключе ячейки, ключе верхнего уровня, повторённом ключе;
- низкий суррогат;
- ключ из 60 000 символов;
- 9 000 суррогатов в ключе;
- `merged_from` с суррогатом.

Каждый вариант проверялся при флаге OFF и ON: документ в корне (глобальный список issues, страница документа), черновик и проверка, пакет M8 (валидные элементы сохраняются).

Результат: `old` 30 failed / 19 passed; вершина 48 passed / 1 failed (`~/skh-m12-reaudit/logs/ctl_def002_{old,tip}.log`). Единственное падение относится к суррогату в YAML-заголовке, а не в блоке skh-table. Это класс PRE-01, см. NEW-2.

Сообщения Python и TS сравнены на 11 враждебных векторах: расхождений 0 (`~/skh-m12-reaudit/logs/ctl_def002_ts_py_messages_tip.log`, генератор `~/skh-m12-reaudit/scratch/msgdiff/`).

### DEF-M12-003 (P2, отрицание и условие через перенос строки) — **PASS**

**Исходные репродукторы.** g3: `old` 12 failed / 51 passed → вершина 63 passed. В том числе `test_a_g3_06_rule_negation_on_previous_line_*`, `test_a_g3_07_rule_conditional_on_previous_line`, `test_a_g3_06_model_negation_in_wrapped_list_item_vetoes` (`~/skh-m12-reaudit/logs/suite_{old,tip}_g3.log`).

**Собственные контроли.** Файл `~/skh-m12-reaudit/controls/test_ctl_def003_004.py`, путь правила и путь цитат модели. Случаи:
- отрицание на трёх строках;
- ленивое продолжение пункта списка;
- нумерованный и вложенный пункт;
- английский перенос;
- «never» с переносом;
- условия «Если … то», «В случае», «При условии» на трёх строках;
- «If», «Unless».

Все проходят. Позитивный контроль (настоящее противоречие) по-прежнему находится. Журнал `~/skh-m12-reaudit/logs/ctl_def003_004_tip.log`.

### DEF-M12-004 (P2, сокращения режут предложение) — **PARTIAL** (остаток оценён как P3)

**Исходные репродукторы.** `test_a_g3_06_*_before_abbreviation`, `*_before_sm_abbreviation`, `test_a_g3_07_*_before_abbreviation`: на `old` failed, на вершине passed.

**Собственные контроли.** Для сокращений из списка все случаи проходят по обоим путям: «т. е.» с пробелом, «напр.», «и т. д.», «рис.», «табл.», «Прил.», «см.» с переносом, «e.g.», «i.e.», «etc.», «Fig.».

8 падений на вершине: 4 фразы × 2 пути (правило и модель). Сокращения, которых нет в списке, по-прежнему режут предложение. Остаток после точки становится утверждением без отрицания, и это даёт ложное проверенное противоречие:
- «Неверно, что витрина (англ. Data Mart) RA-SET обновляется еженедельно.»;
- «Неверно, что за ок. Три часа …»;
- «Неверно, что для отд. Казначейства …»;
- «It is not true that, per No. 5, RA-SET …».

Код: `backend/app/domain/sentences.py:57-63`, списки `_NEVER_END` и `_MAY_END` фиксированы. Документация `docs/DOCUMENT_QUALITY_REVIEW.md:298-300` утверждает: «если граница сомнительна, предложение скорее длиннее, чем короче». Фактически для любого сокращения не из списка верно обратное.

Почему PARTIAL: формулировка гейта («русские/английские отрицания … не дают false verified contradiction») выполнена для исходных репродукторов и перечисленных сокращений, но не для класса в целом. Остаток оценён как P3 (NEW-3): нужен редкий оборот, плюс неточная документация.

### DEF-M12-005 (P2, предпросмотр влияния блокирует event loop) — **PASS**

**Исходные репродукторы** (`g2/test_g2_bounds.py -k a08`, с `-s`). Журнал `~/skh-m12-reaudit/logs/def005_auditor_a08_s.log`.
- `old`: `LOOP_BLOCK big_linkers` с промежутком event loop 2,64 с, `wikilinks_6000` 1,80 с; 2 failed.
- Вершина: промежутки 0,04 с и 0,06 с; 7 passed.
- Время больших тел, `old` → вершина: `BIG_LINKERS` 2,74 → 0,22 с, `WIKILINKS_5000` 1,25 → 0,06 с.

**Собственные контроли.** Настоящий uvicorn, 300 синтетических документов (33 МБ), зонд соседнего запроса каждые 20 мс (`~/skh-m12-reaudit/scratch/def005/`). Журналы `~/skh-m12-reaudit/logs/ctl_def005_{tip,old}_uvicorn.log`.

| Сценарий | Задержка соседнего запроса на вершине |
|---|---|
| Базовая, без предпросмотра | 1 мс |
| Один предпросмотр | p50 144 мс, max 159 мс |
| Четыре параллельных предпросмотра | p50 306 мс, max 561 мс |
| Тело со ссылками 90 КБ | max 143 мс |
| Тело со ссылками 420 КБ | max 181 мс |

На `old` тело 90 КБ блокировало соседа на 1 695 мс.

Лимиты применяются до тяжёлой работы: слишком большое тело отклоняется за 0,044 с и 0,003 с, ответ `impact_invalid_content`. Остаточная задержка связана с GIL при двух рабочих потоках `skh-impact`. Она ограничена и не является блокировкой.

### DEF-M12-006 (P2, перепривязка сущности) — **PASS**

**Исходный репродуктор.** `test_a05_same_name_other_key_a_silently_retargeted_declaration_is_listed`: на `old` failed, на вершине passed.

**Собственные контроли.** Файл `~/skh-m12-reaudit/controls/test_ctl_def006.py`:
- перепривязка для документов в статусах draft и approved: пункт `may_require_review` с evidence `entity_reference`, полем `entity_relations[0]` и ревизией источника;
- переименование имени сущности;
- добавление омонима;
- скрытый омоним и скрытый объявляющий документ: ничего не утекает;
- без изменений: фантомов нет.

Результат: `old` 3 failed / 4 passed, вершина 7 passed (`~/skh-m12-reaudit/logs/ctl_def006_{old,tip}.log`).

### DEF-M12-007 (P2, смешанные снимки) — **PASS**

**Исходный репродуктор.** `g5/test_g5_cross_concurrency.py::test_a09_mixed_snapshots_never_confirm_a_replacement_that_no_snapshot_holds`: на `old` failed, на вершине passed.

**Собственные контроли.** Файл `~/skh-m12-reaudit/controls/test_ctl_def007.py`. Снимки меняются между чтениями в обоих порядках (s1→s2, s2→s1), считается число чтений снимка на запрос. На вершине 1 чтение на запрос, подтверждение `supersedes` из смешанных снимков не возникает. На `old` 2 failed. Журналы `~/skh-m12-reaudit/logs/ctl_def007_{old,tip}.log`.

Замечание без влияния на вердикт: `generation_label` отдаёт глобальную generation поиска, а не generation снимка читателя.

### Безопасность — **PASS**

Файл `~/skh-m12-reaudit/controls/test_ctl_security.py`, 5 passed (`~/skh-m12-reaudit/logs/ctl_security_tip.log`).
- Скрытый документ отвечает 404 на всех маршрутах M12: freshness, confirm, impact, quality GET и POST, decisions, importance. Ответ тот же, что для отсутствующего документа, ничего не утекает.
- Предпросмотры, проверки и истории ничего не пишут.
- Чтения M12 на GitLab-дублёре не делают ни одного записывающего вызова.
- Шпион модели не получает текст и ячейки документа с `synthetic: false`, ни при флаге OFF, ни при ON.

## 5. Таблица гейта

| Пункт гейта | Итог | Доказательство |
|---|---|---|
| PRE-01: собственный Draft PR, оба вида без 500 и отказа старта | PARTIAL: PR есть, оба вида закрыты; класс открыт (явные теги YAML, суррогат в заголовке) | `~/skh-m12-reaudit/logs/pre01_auditor_old_new.log`, `ctl_pre01_{main,pre01,tip}.log` |
| DEF-001 | PARTIAL: новые записи PASS, строки, записанные кодом `main`, FAIL | `ctl_def001_{old,tip}.log`, `ctl_def001_legacy_phaseA_main.log`, `ctl_def001_legacy_phaseB_tip_rerun.log` |
| DEF-002 | PASS | `ctl_def002_{old,tip}.log`, `ctl_def002_ts_py_messages_tip.log`, `suite_{old,tip}_{g4,cross}.log` |
| DEF-003 | PASS | `suite_{old,tip}_g3.log`, `ctl_def003_004_tip.log` |
| DEF-004 | PARTIAL, остаток P3 | `ctl_def003_004_tip.log` |
| DEF-005 | PASS | `def005_auditor_a08_s.log`, `ctl_def005_{tip,old}_uvicorn.log` |
| DEF-006 | PASS | `ctl_def006_{old,tip}.log` |
| DEF-007 | PASS | `ctl_def007_{old,tip}.log` |
| `make check` на вершине | PASS: exit 0; ruff OK; mypy strict без ошибок в 227 файлах; tsc и eslint OK; pytest 3100 passed / 6 skipped; vitest 1088/1088 | `make_check_tip.log` |
| `make knowledge-eval`, вершина против `main` | NOT_PASS (baseline): 210/216 на обеих ветках, вывод идентичен (KE-ADR-005, KX-RAG-04, KE-INTA-012, KE-SRC-004, KE-SRC-012, KE-SRC-013), R@1 0,9487, MRR 0,9647, утечек 0; цель завершается с exit 2 на обеих. Регрессии нет | `knowledge-eval_{tip,main}.log`, `evals_summary.txt` |
| `make work-eval` | PASS: 17/17, совпадает с `main` | `work-eval_{tip,main}.log` |
| `make discovery-eval` | PASS: совпадает с `main` (выдуманные связи 0/70, отрицаемые 0/9) | `discovery-eval_{tip,main}.log` |
| `make core-only-check` | PASS: exit 0, 2935 passed / 6 skipped | `core_only_check_tip.log` |
| Миграция G3: seed `main` → upgrade вершина → рестарт → откат `main` → повторный upgrade → флаг OFF | PASS: health 200 на всех шагах, черновик сохраняется, запуск проверки переживает откат, при OFF ответ 503 `feature_disabled` | `migration_steps.log`, `~/skh-m12-reaudit/scratch/mig/` |
| Playwright M12, флаг ON (`@gitlab`, `STRUCTURED_TABLES_ENABLED=true` из `frontend/e2e/gitlab-stack.sh:31`) | PASS: 7/7 (decisions, freshness, impact, quality, три structuredTables), один прогон | `playwright_m12_gitlab_mock_tip.log` |
| Playwright G4-12, флаг OFF, офлайн-стек вершины | PASS: 1/1 | `playwright_g4_12_flag_off_desktop_tip.log`, `offline_backend_tip.log` |
| Спецификация G4-12 аудитора, флаг OFF | 12a и 12c PASS; 12b FAIL одинаково на `old` и на вершине (тест ожидает в редакторе весь файл с frontmatter, а редактор с PR #18 показывает только тело). Не регрессия, а несоответствие контракта теста | `playwright_auditor_G412_flag_off_{tip,old}.log`, `~/skh-m12-reaudit/evidence_browser{,_old}/` |
| Регрессия связей задача↔документ | PASS: `test_work_links.py` и `test_impact.py` вершины 43 passed; `test_work_links.py` из `main` на коде вершины 11 passed | `regression_work_links_tip.log`, `regression_main_work_links_on_tip.log` |
| Безопасность: ACL, отсутствие записей, модель не видит реальных документов | PASS | `ctl_security_tip.log` |
| Отчёт новой независимой сессией | выполнено (этот документ) | — |

Все журналы лежат в `~/skh-m12-reaudit/logs/`. Повторных прогонов упавших Playwright-тестов не было: каждый тест запускался один раз. Полный набор E2E не запускался.

Наборы аудитора, `old` → вершина:

| Набор | `old` | Вершина | Падения на вершине |
|---|---|---|---|
| g1 | 13 failed / 107 passed | 1 failed / 119 passed | `test_two_confirmations_become_two_mrs`. Тест закрепляет старое поведение; второе подтверждение теперь получает 409 (исправление DEF-011). Его противоположность `test_double_confirm_and_confirm_next_to_an_open_proposal` теперь проходит |
| g2 | 10 failed / 28 passed | 1 failed / 37 passed | `…draft_route_is_422`: контракт черновика, см. PRE-01 |
| g3 | 12 failed / 51 passed | 63 passed | — |
| g5 | 8 failed / 28 passed | 36 passed | — |
| g4 | 24 failed / 53 passed | 17 failed / 60 passed | 13 `test_repro_*` (старое поведение больше не воспроизводится); 3 differential (DEF-022, P3, на `old` то же); 1 XSS в Confluence (DEF-023, P3, на `old` то же) |
| cross | 2 failed / 2 passed | 4 passed | — |

## 6. Новые дефекты

### NEW-1 — P1, M12 (остаток DEF-M12-001): строки `merged_revision`, записанные кодом `main`, показываются как подтверждённые GitLab

- **Условие.** Базу `app_state` использовал `main` (а значит и стенд), и в ней есть слитое предложение, у которого `merged_revision` записан сравнением текста, а не доказательством от GitLab.
- **Шаги:**
  1. `RA_PHASE=A RA_LEGACY_DIR=<dir> ~/skh-m12-reaudit/controls/run.sh <worktree main> test_ctl_def001_legacy.py -s`.
  2. `RA_PHASE=B RA_LEGACY_DIR=<dir> … run.sh <worktree вершины> test_ctl_def001_legacy.py -s`.
  3. `GET /api/documents/RA-G5-LEG/decisions` → `current_revision.state = verified_merge_request`, MR !1, пометка «GitLab подтверждает…», хотя ревизия получена прямым коммитом.
- **Код:**
  - `backend/app/services/proposals.py:1688` и `:946`: пересверка только при пустом `merged_revision`;
  - `proposals.py:808` (`merged_approvals`): доверяет записанному `merged_revision`;
  - `backend/app/services/decision_history.py:35`: текст `VERIFIED`;
  - `docs/DECISION_HISTORY.md:199`: «Миграций нет». Это неточно, потому что `proposals.py:301` и `:356` добавляют колонку `unproven_revision` через `ALTER TABLE ADD COLUMN`.
- **Серьёзность.** P1, по аналогии с исходной оценкой DEF-M12-001: тот же ложный вывод «GitLab подтверждает». Не ниже P2 даже с поправкой на редкость условия.

### NEW-2 — P1, дефект `main` до M12 (класс PRE-01): явные теги YAML и суррогат в заголовке роняют старт и дают 500

- **Шаги:**
  1. Положить в корень знаний синтетический документ с `ra_tag: !!bool maybe`, или `!!timestamp foo`, или `!!int ''`, или `!!float ''`.
  2. Запустить приложение: старт падает. Если файл добавлен после старта, `/api/documents`, поиск и `/api/knowledge/issues` отвечают 500, `POST /api/drafts` с таким frontmatter тоже 500.
  3. Отдельно: `title: "\ud800"` → `UnicodeEncodeError`, старт падает.
- **Контроль.** `~/skh-m12-reaudit/controls/test_ctl_pre01.py`: те же 14 падений на `6f98106` и на вершине; на `main` они тоже есть.
- **Код:**
  - `backend/app/domain/schema.py:141-160`: не ловятся `KeyError`, `AttributeError`, `IndexError` из конструкторов тегов;
  - `backend/app/adapters/search/sqlite_fts.py:162`: вставка суррогата.
- **Серьёзность.** P1 по тому же определению, что и PRE-01. Создан не M12, но это незакрытая часть класса, который PR #26 заявляет исправленным.

### NEW-3 — P3, M12 (остаток DEF-M12-004): сокращения не из списка режут предложение; документация утверждает обратное

- **Шаги.** В `test_ctl_def003_004.py` случаи `ru_angl`, `ru_ok`, `ru_otd` и `en_approx_no` дают ложное проверенное противоречие, и по правилу, и через вето цитат модели.
- **Код:**
  - `backend/app/domain/sentences.py:57-63`: в списке нет «англ.», «ок.», «отд.», «No.»;
  - `docs/DOCUMENT_QUALITY_REVIEW.md:298-300`: утверждение «скорее длиннее», которому код не соответствует.

### Подтверждение находки разработчика (§6a его отчёта), P3, `main`

`_HEADING_RE` в `backend/app/services/entity_graph.py:49` один и тот же на `main` и на вершине. Строка `# a` + N пробелов + `b` разбирается за кубическое время: N = 500 → 0,09 с, 1000 → 0,76 с, 1500 → 2,51 с. Журнал `~/skh-m12-reaudit/logs/p3_entity_graph_heading_regex_main.log`.

### P3 из исходного аудита

- Остаются открытыми: DEF-M12-013, 022 (3 differential-теста), 023 (XSS в Confluence) и новый NEW-3.
- Закрыты по наборам аудитора: 008–012, 014–021, 024–026.
- По P3 отдельных контролей не писал.

## 7. Что не проверено

- **LIVE_NOT_VERIFIED.** Настоящий GitLab (merge commit, squash, fast-forward, `GET /repository/commits/:sha/merge_requests`) и Confluence не проверялись.
- Живая модель не вызывалась.
- Стенд не трогался. Есть ли на нём строки, подпадающие под NEW-1, неизвестно: доступа к серверу у меня нет.
- Полный набор E2E не запускался.

## 8. Расхождения с отчётом разработчика (`reports/m12/remediation/REPORT.md` в `1cfe30d`)

1. **PRE-01.** Отчёт называет класс закрытым. Он не упоминает:
   - явные теги YAML;
   - суррогат в заголовке YAML;
   - то, что докстринг `schema.py:142` гарантирует больше, чем делает код.
2. **DEF-M12-001.** Отчёт заявляет «только с доказательством GitLab», но не рассматривает строки `merged_revision`, уже записанные кодом `main`. Документация говорит «Миграций нет», хотя колонка добавляется.
3. **DEF-M12-004.** Отчёт и документация называют сегментатор консервативным. Сокращения не из списка по-прежнему дают ложное проверенное противоречие.
4. **DEF-M12-005.** Отчёт говорит, что предпросмотр не блокирует соседний запрос. Это подтверждаю, но задержка не нулевая: при одном предпросмотре до 159–181 мс, при четырёх параллельных до 561 мс (GIL). В отчёте это не измерено.
5. **g2 на `old`.** У разработчика 12 failed / 26 passed, у меня 10 failed / 28 passed. Вероятно, это тесты, зависящие от нагрузки. На вывод не влияет.
6. **Спецификация G4-12 аудитора** (`browser_auditG412.spec.ts`). Разработчик её не запускал. У меня 12b падает одинаково на `old` и на вершине из-за контракта редактора; 12a и 12c проходят.
7. **core-only-check.** Разработчик пишет, что код возврата не попал в журнал. У меня записан `exit 0`.
8. **Совпадает с моими данными:**
   - `make check`: 3100/6 skipped, vitest 1088, mypy 227 файлов;
   - core-only: 2935/6;
   - knowledge-eval 210/216, совпадает с `main`; work-eval 17/17; discovery-eval совпадает с `main`;
   - Playwright 7 + 1;
   - итоги наборов аудитора на вершине;
   - объяснение двух оставшихся падений g1 и g2;
   - шаги миграции;
   - находка §6a.

## 9. Уборка

- Свои worktree `~/skh-m12-reaudit/{tip,old,main,pre01}` удалены через `git worktree remove`.
- Журналы, контроли, рабочие данные и снимки браузера сохранены в `~/skh-m12-reaudit/`.
- Запущенных мной процессов и занятых портов не осталось.
- Файл `discovery.key` не копировался и не выводился. Ключи, которые приложение само создало в моих временных папках состояния (`scratch/{offline,def005,mig}/…`), удалены.

## 10. Формальный итог

Открыт M12 P1 (NEW-1, остаток DEF-M12-001). DEF-M12-004 закрыт частично, остаток P3. PRE-01 вынесен в собственный PR #26, но его класс закрыт не полностью (NEW-2, P1 в `main`). Нужен возврат в remediation.

M12_REAUDIT_FAIL
