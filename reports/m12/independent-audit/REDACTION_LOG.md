# Журнал редакции архивной копии аудита M12

Источник — коммит `b4e88e5`, папка `m12-independent-audit-af0da2f/`, проверявшийся код `af0da2f`.
Редакция сделана 2026-12-09 скриптом по фиксированным правилам. Ни один вывод, вердикт, результат проверки, число или
уровень дефекта не изменён: правка касается только перечисленных ниже меток и дампа строк базы. Полная неотредактированная
копия, включая исключённые файлы, остаётся в исходном коммите `b4e88e5` ветки `audit/m12-independent-audit`.

## 1. Правила замены (только текстовые файлы)

| Класс | Что заменено | Метка | Причина |
|---|---|---|---|
| Временный каталог | `/private/var/folders/<x>/<y>/T`, `/var/folders/<x>/<y>/T`, `/private/tmp` | `<tmp>` | путь раскрывает служебные каталоги и имя пользователя машины аудитора |
| Домашний каталог | `/Users/<имя>` | `<home>` | путь раскрывает имя локального пользователя |
| Имя пользователя | оставшиеся вхождения имени локального пользователя (например, `pytest-of-<user>`) | `<user>` | то же |
| Дамп строк БД | значение `rows_app_state` в `evidence/migration/0*.json` | объект с пометкой `<redacted>` и числом строк по таблицам `row_counts` | это полный дамп строк одноразовой синтетической базы `app_state.sqlite3`, а дампы баз в репозиторий не кладутся |

Применялись в указанном порядке. Всё, что дальше пути после метки (`<home>/GitHub/…`, `<tmp>/pytest-of-<user>/…`),
сохранено. Метки одинаковы во всех файлах, поэтому одинаковые пути в разных журналах по-прежнему совпадают.
Схемы таблиц (`schema_app_state`, `schema_work`) и результаты шагов миграции в JSON сохранены без изменений.

## 2. Файлы с заменами

| Файл | Домашний каталог → `<home>` | Временный каталог → `<tmp>` | Имя пользователя → `<user>` | Дамп строк БД |
|---|---|---|---|---|
| `AGENT_BRIEF_COMMON.md` | 9 |  |  |  |
| `evidence/e2e_g412b_annotations.json` | 10 |  |  |  |
| `evidence/make_check_phase-g0.log` | 1 |  |  |  |
| `evidence/make_check_phase-g1.log` | 1 |  |  |  |
| `evidence/make_check_phase-g2.log` | 1 |  |  |  |
| `evidence/make_check_phase-g3.log` | 1 |  |  |  |
| `evidence/make_check_phase-g5.log` | 1 |  |  |  |
| `evidence/make_check_tip.log` | 1 |  |  |  |
| `evidence/migration/01_seed_old.json` | 1 |  |  | строки заменены счётчиками: audit_events 1, proposals 1, rd_meta 1, sqlite_sequence 1, template_versions 18 |
| `evidence/migration/02_upgrade.json` | 1 |  |  | строки заменены счётчиками: audit_events 1, proposals 1, quality_finding_decisions 1, quality_reviews 1, rd_meta 1, sqlite_sequence 1, template_versions 18 |
| `evidence/migration/03_restart.json` | 1 |  |  | строки заменены счётчиками: audit_events 1, proposals 1, quality_finding_decisions 1, quality_reviews 1, rd_meta 1, sqlite_sequence 1, template_versions 18 |
| `evidence/migration/04_rollback.json` | 1 |  |  | строки заменены счётчиками: audit_events 1, proposals 1, quality_finding_decisions 1, quality_reviews 1, rd_meta 1, sqlite_sequence 1, template_versions 18 |
| `evidence/migration/05_reupgrade.json` | 1 |  |  | строки заменены счётчиками: audit_events 1, proposals 1, quality_finding_decisions 1, quality_reviews 1, rd_meta 1, sqlite_sequence 1, template_versions 18 |
| `evidence/migration/06_flag_off.json` | 1 |  |  | строки заменены счётчиками: audit_events 1, proposals 1, rd_meta 1, sqlite_sequence 1, template_versions 18 |
| `evidence/migration/07_flag_off_with_g3_data.json` | 1 |  |  | строки заменены счётчиками: audit_events 1, proposals 1, quality_finding_decisions 1, quality_reviews 1, rd_meta 1, sqlite_sequence 1, template_versions 18 |
| `evidence/noninterference_after.txt` | 12 |  |  |  |
| `evidence/noninterference_before.txt` | 12 |  |  |  |
| `evidence/suite_cross.log` | 137 | 2 | 2 |  |
| `evidence/suite_g1.log` | 307 | 11 | 11 |  |
| `evidence/suite_g2.log` | 10207 | 12 | 12 |  |
| `evidence/suite_g3.log` | 1 | 12 | 12 |  |
| `evidence/suite_g4.log` | 1597 | 20 | 20 |  |
| `evidence/suite_g5.log` | 1 | 1 | 1 |  |
| `tests/browser_auditG412.spec.ts` | 1 |  |  |  |
| `tests/g4/node/entry.ts` | 2 |  |  |  |
| `tests/g4/node/purify.cjs` | 1 |  |  |  |
| `tests/g4/test_g4_xss_confluence.py` | 1 |  |  |  |
| **Итого** | **12311** | **58** | **58** | **7 файлов** |

## 3. Что проверено и оставлено без замены

- **IP-адреса.** Встречается только `127.0.0.1`: локальные стенды аудита и дублёры GitLab. Это не сведения о
  какой-либо инфраструктуре.
- **Упоминания Hetzner** (`00`, `01`) — утверждения, что стенд **не** использовался. Адресов и имён хостов в них нет.
- **Пути вида `~/skh-m12-independent-audit/…`** — без имени пользователя, оставлены.
- **Название репозитория `arthurtaim/semantic-knowledge-hub`** — это имя репозитория на GitHub, оставлено.
- **Секреты и токены.** Проверка на `glpat-`, `ghp_`, `github_pat`, `sk-ant`, `Bearer`, `PRIVATE-TOKEN`,
  `Authorization:`, `password=`, `secret=`, `BEGIN … PRIVATE KEY`: совпадений нет. Слово `token` встречается
  только в трассировках парсера YAML и в синтетических текстах (`page_token`).
- **Адреса e-mail** — не найдены.
- **Скриншоты** (`evidence/browser/*.png`, 16 файлов). Все 16 проверены на текстовые фрагменты PNG (`tEXt`/`iTXt`) и на
  строки путей и хостов — ничего не найдено. Пять осмотрены визуально: это снимки страниц приложения без адресной
  строки браузера, только синтетические документы. Все 16 перенесены без изменений.

## 4. Исключённые файлы

| Файл | Причина |
|---|---|
| `evidence/migration/app_state.OLD.sqlite3` | файл базы SQLite одноразового синтетического состояния — дамп базы, в репозитории не допускается |
| `evidence/migration/app_state.after_reupgrade.sqlite3` | файл базы SQLite одноразового синтетического состояния — дамп базы, в репозитории не допускается |
| `evidence/migration/state/app_state.sqlite3` | файл базы SQLite одноразового синтетического состояния — дамп базы, в репозитории не допускается |
| `evidence/migration/state/discovery.key` | файл HMAC-ключа одноразового каталога состояния — ключевой материал, в репозитории не допускается |
| `evidence/migration/state/publications.sqlite3` | файл базы SQLite одноразового синтетического состояния — дамп базы, в репозитории не допускается |
| `evidence/migration/state/search.sqlite3` | файл базы SQLite одноразового синтетического состояния — дамп базы, в репозитории не допускается |
| `evidence/migration/state/work.sqlite3` | файл базы SQLite одноразового синтетического состояния — дамп базы, в репозитории не допускается |
| `evidence/migration/state_off/app_state.sqlite3` | файл базы SQLite одноразового синтетического состояния — дамп базы, в репозитории не допускается |
| `evidence/migration/state_off/discovery.key` | файл HMAC-ключа одноразового каталога состояния — ключевой материал, в репозитории не допускается |
| `evidence/migration/state_off/publications.sqlite3` | файл базы SQLite одноразового синтетического состояния — дамп базы, в репозитории не допускается |
| `evidence/migration/state_off/search.sqlite3` | файл базы SQLite одноразового синтетического состояния — дамп базы, в репозитории не допускается |
| `evidence/migration/state_off/work.sqlite3` | файл базы SQLite одноразового синтетического состояния — дамп базы, в репозитории не допускается |
| `evidence/migration/work.OLD.sqlite3` | файл базы SQLite одноразового синтетического состояния — дамп базы, в репозитории не допускается |
| `tests/cross/__pycache__/conftest.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/cross/__pycache__/test_lead_g4_surrogate.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g1/__pycache__/conftest.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g1/__pycache__/test_g1_confirm.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g1/__pycache__/test_g1_confirm.cpython-312.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g1/__pycache__/test_g1_extra.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g1/__pycache__/test_g1_gitlab.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g1/__pycache__/test_g1_invalid_date.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g1/__pycache__/test_g1_legacy_dump.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g1/__pycache__/test_g1_origin_probe.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g1/__pycache__/test_g1_rule.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g1/__pycache__/test_g1_visibility_flag.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g1/__pycache__/test_zz_smoke.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g2/__pycache__/conftest.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g2/__pycache__/g2_fx.cpython-312.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g2/__pycache__/test_g2_bounds.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g2/__pycache__/test_g2_context.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g2/__pycache__/test_g2_core.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g2/__pycache__/test_g2_explore.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g2/__pycache__/test_g2_hidden.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g3/__pycache__/conftest.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g3/__pycache__/g3_fx.cpython-312.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g3/__pycache__/test_g3_bounds.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g3/__pycache__/test_g3_model.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g3/__pycache__/test_g3_rules.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g3/__pycache__/test_g3_store.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g4/__pycache__/conftest.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g4/__pycache__/test_g4_api.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g4/__pycache__/test_g4_differential.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g4/__pycache__/test_g4_drafts_import.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g4/__pycache__/test_g4_repro.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g4/__pycache__/test_g4_xss_confluence.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g5/__pycache__/conftest.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g5/__pycache__/g5_helpers.cpython-312.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g5/__pycache__/test_g5_cross_concurrency.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g5/__pycache__/test_g5_gitlab_attribution.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g5/__pycache__/test_g5_local_semantics.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g5/__pycache__/test_g5_rootcause.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/g5/__pycache__/test_zz_debug.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/harness/__pycache__/audit_fx.cpython-312.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/harness/__pycache__/conftest.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |
| `tests/harness/__pycache__/test_smoke.cpython-312-pytest-9.2.0.pyc` | кэш байт-кода Python (`.pyc`): артефакт сборки, создаётся заново при запуске; содержит абсолютные локальные пути |

Итого исключено 55 файлов: 42 файла `.pyc`, 11 баз SQLite и 2 файла `discovery.key`. Кэш `.pyc` для запуска тестов не
нужен: Python создаёт его заново.

## 5. Назначение двух `discovery.key`

**Что это за файл.** Ключ HMAC памяти discovery (`DiscoveryStore`). Он создаётся методом `DiscoveryStore._load_key` в
`backend/app/services/discovery.py`. Путь задаёт `backend/app/container.py`: `DISCOVERY_HMAC_KEY_FILE`, если он
указан, иначе `discovery.key` рядом с `app_state.sqlite3`, то есть в каталоге состояния. Если файла нет или он короче
32 байт, при первом запуске с включённой discovery создаётся новый случайный ключ: `secrets.token_hex(32)`, 64
шестнадцатеричных символа, права `0600`.

**Что он защищает.** Только отпечатки вопросов в памяти discovery: `HMAC-SHA256(ключ, область доступа + нормализованный
вопрос)`. Благодаря этому вопрос не хранится текстом (см. `docs/EXTERNAL_RAG.md`, раздел «Discovery memory»).

Ключ ничего не шифрует. Это не пароль и не токен, он не даёт доступа ни к API приложения, ни к GitLab, ни к Confluence,
ни к стенду. Владелец ключа может только проверять догадки о тексте вопросов по отпечаткам из того же каталога
состояния.

**Область действия.** У каждого каталога состояния свой случайный ключ. Ключ одного каталога не подходит к отпечаткам
другого.

**Откуда эти два файла.** `evidence/migration/state/discovery.key` и `evidence/migration/state_off/discovery.key` взяты
из одноразовых каталогов состояния, которые создал тест миграции аудитора (`tests/migration/mig_step.py`, синтетический
документ `AUD-MIG-1`, см. `06_DATA_AND_ROLLBACK.md`).

- Оба ключа имеют формат, который создаёт приложение (64 шестнадцатеричных символа), и различаются между собой.
- В JSON шагов миграции таблицы памяти discovery (`retrieval_traces`, `discovery_links`) пусты, то есть отпечатков, к
  которым относились бы эти ключи, в этих состояниях нет.

**Сверка с действующими ключами.** Сравнивались только SHA-256 файлов. Записан лишь результат «совпадает / не совпадает»,
ни содержимое ключей, ни их хеши нигде не выводились.

| С чем сравнивали | `state/discovery.key` | `state_off/discovery.key` |
|---|---|---|
| ключ демонстрационного стенда (единственный `discovery.key` на сервере, том данных приложения) | не совпадает | не совпадает |
| три локальных состояния E2E в рабочей копии разработчика | не совпадает | не совпадает |

**Вывод.** Оба файла — синтетические ключи одноразовых каталогов состояния аудита. Для доступа к действующим данным они
непригодны: это не учётные данные, и они не совпадают с ключом стенда. Менять ключ стенда не нужно. Сами файлы
остаются только в исходном коммите `b4e88e5`; судьбу этой ветки решает владелец.
