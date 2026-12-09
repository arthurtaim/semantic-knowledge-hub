# Независимый интеграционный аудит M12 — архивная копия

**Статус:** архив. Это снимок результатов аудита на 4 декабря 2026 года, а не текущая документация. Выводы, вердикты,
числа и классификация дефектов оставлены такими, какими их записал аудитор. Как дефекты исправлялись и перепроверялись,
описано в [`../remediation/`](../remediation/) (итог — [`M12_FINAL_HANDOFF.md`](../remediation/M12_FINAL_HANDOFF.md)),
а действующее описание M12 — в [`docs/M12_DOCUMENT_GOVERNANCE.md`](../../../docs/M12_DOCUMENT_GOVERNANCE.md).

## Происхождение

| | |
|---|---|
| Проверявшийся код | `af0da2fc4c5e734e2889699923d406526769b0df` — вершина стопки PR #20–#25 (G0 → G1 → G2 → G3 → G5 → G4), база `main` `ad390be` |
| Дата аудита | 2026-12-04 |
| Аудитор | независимая сессия ИИ-агента разработки, в реализации M12 не участвовала (так записано в `00`, `01`, `07`) |
| Исходная копия | ветка `audit/m12-independent-audit`, коммит `b4e88e5`, папка `m12-independent-audit-af0da2f/`; коммит сделан 2026-12-05 владельцем репозитория вместе с Claude Opus 5.5 (строка `Co-Authored-By` коммита) |
| Итоговое решение аудитора | `NO_MERGE` для всей стопки #20–#25 в тогдашнем виде — [`07_RELEASE_VERDICT_RU.md`](07_RELEASE_VERDICT_RU.md) |

Исходная ветка не изменена и не удалена: в ней лежит полная, неотредактированная копия, включая исключённые файлы.

## Что в архиве

| Файл или папка | Содержание |
|---|---|
| [`00_EXECUTIVE_RU.md`](00_EXECUTIVE_RU.md) | краткое заключение |
| [`01_SCOPE_AND_SHA.md`](01_SCOPE_AND_SHA.md) | объект аудита, SHA, среда |
| [`02_AUDIT_MATRIX.csv`](02_AUDIT_MATRIX.csv) | матрица требований и проверок |
| [`03_DEFECTS.md`](03_DEFECTS.md), [`defects.csv`](defects.csv) | дефекты DEF-M12-001…, их уровни и воспроизведения; PRE-01 |
| [`04_INTEGRATION_E2E.md`](04_INTEGRATION_E2E.md) | интеграция и E2E |
| [`05_SECURITY_AND_PROVENANCE.md`](05_SECURITY_AND_PROVENANCE.md) | безопасность и происхождение данных |
| [`06_DATA_AND_ROLLBACK.md`](06_DATA_AND_ROLLBACK.md) | миграция и откат |
| [`07_RELEASE_VERDICT_RU.md`](07_RELEASE_VERDICT_RU.md) | вердикт аудитора |
| [`AGENT_BRIEF_COMMON.md`](AGENT_BRIEF_COMMON.md) | общее поручение агентам аудита |
| [`evidence/`](evidence/) | журналы `make check`, E2E и наборов тестов, скриншоты браузера, результаты шагов миграции |
| [`tests/`](tests/) | тесты-воспроизведения по фазам (`g0`…`g5`, `cross`, `harness`, `migration`) и `run.sh` |
| [`SOURCE_MANIFEST.md`](SOURCE_MANIFEST.md) | каждый файл источника: git blob, размер, статус |
| [`REDACTION_LOG.md`](REDACTION_LOG.md) | что заменено, что исключено и почему; назначение `discovery.key` |

## Отличия от исходной копии

- Локальные абсолютные пути заменены метками `<home>`, `<tmp>`, `<user>`.
- В семи JSON шагов миграции дамп строк базы заменён числом строк по таблицам.
- Не перенесены базы SQLite, два файла `discovery.key` и кэш байт-кода `.pyc`.

Подробности — в [REDACTION_LOG.md](REDACTION_LOG.md). Отчёт `06` ссылается на снимки
`evidence/migration/*.sqlite3` и их SHA-256. Самих снимков в архиве нет; их можно получить из исходного коммита:

```bash
git show b4e88e5:m12-independent-audit-af0da2f/evidence/migration/app_state.OLD.sqlite3 > app_state.OLD.sqlite3
```

## Как запустить тесты-воспроизведения

Тесты написаны для кода `af0da2f`. На текущем `main` дефекты исправлялись (см. [`../remediation/`](../remediation/)),
поэтому результаты там другие.

1. Подготовьте отдельную рабочую копию `af0da2f` с установленным окружением, как в
   [`docs/DEVELOPMENT.md`](../../../docs/DEVELOPMENT.md): `.venv` с зависимостями backend, а для проверок G4 ещё
   `frontend/node_modules`.
2. Запустите набор фазы. `run.sh` написан для `zsh`:

   ```bash
   reports/m12/independent-audit/tests/run.sh <рабочая копия af0da2f> reports/m12/independent-audit/tests/g1 -x
   ```

3. Четыре файла ссылаются на папки аудитора через метку `<home>`. Перед запуском замените в них
   `<home>/skh-m12-independent-audit/tip` путём к своей рабочей копии `af0da2f`:
   - `tests/g4/node/entry.ts`, `tests/g4/node/purify.cjs` и `tests/g4/test_g4_xss_confluence.py` читают исходники
     frontend этой копии;
   - `tests/browser_auditG412.spec.ts` сохраняет скриншоты в `<home>/skh-m12-independent-audit/2026-12-04-af0da2f/evidence/browser`.

На `af0da2f` тесты, которые падают, и есть воспроизведения дефектов. Ожидаемые результаты записаны в
`evidence/suite_*.log` и в таблице доказательств `07_RELEASE_VERDICT_RU.md`.
