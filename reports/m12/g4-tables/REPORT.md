# M12-G4 «Таблицы с объединением ячеек» — отчёт этапа

Ветка `feature/m12-g4-structured-tables`. Разрабатывалась от `feature/m12-g0-baseline` (`f5b2807`, от `main`
`ad390be`); база PR — `feature/m12-g5-decision-history`, вершина стопки M12 (см. «Интеграция в стопку M12»). Решение и
контракт формата — `docs/ADR_M12_STRUCTURED_TABLES.md`, для людей — `docs/DOCUMENT_TABLES.md`.

## Что сделано

- **Формат `skh-table/1`** — версионированный блок в Markdown: забор ` ```skh-table `, внутри JSON (одна ячейка на
  строку, чтобы изменения были видны в MR). Глобальный `html: True` не включается. Таблицы GFM не меняются, пока
  человек явно не преобразует таблицу.
- **Две реализации, один результат.** Строгий валидатор, каноническая форма, объединение и разъединение — на сервере
  (`app/domain/structured_table.py`) и во frontend (`src/lib/structuredTable.ts`). Общие векторы
  `fixtures/m12_governance/tables/vectors.json` проверяют, что ответы совпадают: код ошибки, сообщение на русском,
  каноническая форма.
- **Через весь SKH:**
  - рендер в приложении и для Confluence с проверенными `rowspan`/`colspan`;
  - текст ячеек в поиске (ключи JSON в индекс не попадают);
  - неверный блок — ошибка проверки черновика: «Готово к ревью» отвечает `422`, публикация блокируется;
  - импорт M8 сохраняет блок байт в байт;
  - путь через GitLab: черновик → MR → merge → sync → повторное открытие.
- **Редактор:**
  - выделение соседних ячеек, «Объединить» / «Разъединить» с причиной, если действие недоступно;
  - «Отменить» / «Повторить»;
  - преобразование таблицы GFM только после показа «было / станет».
- **Флаг `STRUCTURED_TABLES_ENABLED`, по умолчанию `false`.** Флаг управляет отображением и интерфейсом. Проверка
  блока работает всегда (ADR §10).

## Проверки

Все цифры — фактический вывод команд, 4 декабря 2026.

| Проверка | Где | Результат |
|---|---|---|
| `make check` (ruff, mypy strict, tsc, eslint, pytest, vitest) | `fdec8a7` | exit 0: ruff без замечаний, mypy Success (214 файлов), **pytest 2672 passed, 6 skipped**, **vitest 1033 passed (88 файлов)** |
| Целевые backend-тесты (`test_structured_table*.py`, `test_markdown_tables.py`, `test_excerpt_tables.py`) | `fdec8a7` | **134 passed** |
| Целевые frontend-тесты (`structuredTable`, `structuredTableEditor`, `tableEditor`) | `fdec8a7` | **109 passed (3 файла)** |
| E2E `e2e/structuredTables.spec.ts`, проект `gitlab-mock` | `fdec8a7` | **3 passed (9.9 s)**; скриншоты пересняты (`d104a50`) |
| E2E «флаг выключен» (тот же spec, проект `desktop`) | — | **NOT_RUN**: нужен ручной демо-стек на `:5173`, без разрешения владельца не поднимался. Поведение с выключенным флагом закреплено pytest и vitest |
| `make knowledge-eval` (216 случаев, детерминированно; вывод в scratchpad) | `d104a50` | 210/216, R@1 0.9487, R@5 0.9744, MRR 0.9647, утечек 0 — **совпадает с `main`**: те же шесть известных провалов (KE-ADR-005, KE-INTA-012, KE-SRC-004, KE-SRC-012, KE-SRC-013, KX-RAG-04) |

Шесть пропусков pytest — те же, что на `main`. Прохождение на дублёрах GitLab и Confluence — не доказательство
поведения настоящих систем.

## Независимая проверка

Отдельный агент проверил `f5b2807..7838e74`. Вердикт — **TABLES_PASS_WITH_NOTES**, ADR_ONLY не рекомендован:

- формат, валидатор, рендер, конвертер Confluence, текст для поиска и объединение/разъединение выдержали фаззинг и
  свойства;
- 3000 изменённых документов — 0 расхождений между Python и TS;
- 400 таблиц с объединениями и разъединениями — все результаты валидны;
- 19 XSS-нагрузок — ничего исполняемого.

Найдено три важных дефекта. Все исправлены, каждое исправление закреплено тестом, который сначала падал:

| № | Что было | Исправление | Тест (RED → GREEN) |
|---|---|---|---|
| F1 | глубоко вложенный JSON в блоке (40 КБ `[[[[…]]]]`) вызывал `RecursionError` при сборке записи. Падал **весь снимок** базы знаний, даже с выключенным флагом: документы, поиск и `/api/authoring/check` отвечали 500 | оба валидатора до разбора проверяют вложенность скобок вне строк (не глубже 8, нужно 5) с кодом `json`; сервер дополнительно превращает `RecursionError` в ту же ошибку (`ae7490c`) | `test_a_deeply_nested_block_is_refused_not_a_crash`, `test_a_deeply_nested_block_never_breaks_the_knowledge_base` (флаг выключен, через API), общий вектор `nested_too_deep` и предел `max_nesting` в обеих реализациях |
| F2 | редактор мог записать блок, который отвергнет проверка: преобразование таблицы 110 × 10, «Строка в конец» после ~106 строк, текст ячейки длиннее 1000 символов, объединение рядом с пределом 64 КБ | каждая операция модели (`appendRow`, `appendColumn`, `mergeCells`, преобразование GFM) проверяет результат и отказывает с причиной (`too_large`); «Вставить / Обновить таблицу», «Строка в конец», «Столбец в конец» недоступны и объясняют почему; серверное объединение отказывает с тем же кодом (`ae7490c`, `89000df`) | `structuredTable.test.ts`: «refuses a table whose block would be larger than 64 KB…», ««Строка в конец» / «Столбец в конец» stop before…», ««Объединить» refuses a merge whose kept originals…», «names the problem of a table the dialog holds…»; `structuredTableEditor.test.tsx`: «a table the server would refuse is not written…»; `test_a_merge_that_would_push_the_block_past_64_kb_is_refused_like_the_editor` |
| F3 | при преобразовании таблицы GFM WikiLink в ячейке молча становился текстом: документ терял ребро `references` и обратную ссылку | преобразование отказывает и объясняет: ссылку нужно оставить в таблице Markdown или перенести в текст (`ae7490c`) | «refuses a table with a WikiLink in a cell…» |

Отложенные замечания (не блокируют, записаны в ADR §10–11):

- F4: проверка блока и текстовая проекция работают и при выключенном флаге. Это осознанное «проверка работает
  всегда», ADR §10 описывает различия. Старые `.md` без блоков `skh-table` не меняются ни в чём (109 фикстур — побайтно).
- F5: преобразование таблицы внутри пункта списка пишет блок без отступа пункта (список делится; текст не теряется).
- F6: блок внутри цитаты или с отступом от 4 пробелов диалогом не открывается; курсор там открывает диалог новой
  таблицы GFM (поведение PR #18 для любого кода в заборе).
- F7: подсказка «Исходные тексты сохранятся и вернутся» показывается и для уже объединённой ячейки с изменённым
  текстом. О потере изменённого текста редактор предупреждает в момент разъединения.
- Мелочи:
  - `strip()` и `trim()` по-разному обрабатывают U+0085/U+FEFF при объединении;
  - выдержки цитат не повторяют метку объединённой строки;
  - полностью перекрытая строка даёт пустой `<tr></tr>`;
  - длинные имена неизвестных ключей в сообщении;
  - `skh\-table` с экранированием;
  - сохранённый предпросмотр M8 помнит прежнее значение флага.

## Скриншоты

Каталог `screenshots/`, E2E на дублёрах GitLab и Confluence с синтетическими документами:

| Файл | Что показывает |
|---|---|
| `01-convert-dialog.png` | преобразование таблицы GFM: «было / станет» |
| `02-editor-merged.png` | редактор: объединённые ячейки, подсказки |
| `03-document-table.png` | документ после merge и синхронизации: таблица с объединением |
| `04-invalid-block.png` | неверный блок: понятное сообщение, вместо таблицы — код |
| `05-confluence-preview.png` | публикация в Confluence (дублёр): те же `rowspan`/`colspan` |
| `06-mobile-document-table.png` | телефон: таблица в документе |

## Миграции и откат

- Миграций и хранимых данных нет: блок — часть текста документа в GitLab.
- По умолчанию флаг выключен: интерфейс не предлагает объединение, блок показывается как код (как до M12-G4).
- Откат после включения — `STRUCTURED_TABLES_ENABLED=false`. Документы с блоками остаются валидным Markdown; GitLab
  показывает их как код.
- Откат кода — revert merge-коммита. Блоки в документах остаются кодом в заборе ` ```skh-table `: данные не теряются.

## Интеграция в стопку M12

G4 — последняя фаза стопки, поэтому в ветку обычными merge-коммитами влиты G0 (`8a04a19`) и G5 со всеми
предыдущими фазами (`c72a45b`, `cd73203`). Все SHA выше остаются в истории.

- Конфликты — добавления в одних и тех же местах. Флаги сессии (`system.py`, тест сессии, `types.ts`),
  конструктор `KnowledgeService` с обоими параметрами (`freshness_policy` и `structured_tables`), `API_CONTRACTS.md`
  (v0.16–v0.19 перед v0.20), `README.md` (без повтора строки `DOCUMENT_TABLES.md`). В матрице строки G4 взяты из G4,
  остальные из G1–G5. В таблице флагов строка G4 взята из G4. Ни одна добавленная строка обеих сторон не потеряна
  (скрипт сравнения вне репозитория).
- Вершина `cd73203` — вся программа M12 целиком.

| Проверка | Где | Результат |
|---|---|---|
| `make check` всей стопки | `cd73203` | exit 0: ruff «All checks passed!», mypy «Success: no issues found in 225 source files», **pytest 2859 passed, 6 skipped** (2736 + 123 G4), **vitest 1080 passed (92 файла)** (976 + 104 G4) |
| E2E пяти сценариев M12 (`freshness`, `impact`, `quality`, `decisions`, `structuredTables`), проект `gitlab-mock` | `cd73203` | **7 passed (21.0 s)** |

## Матрица приёмки (G4)

Ветка G4 ответвлена от первого коммита G0, где общей матрицы ещё не было. G0 влита в ветку обычным merge-коммитом,
строки ниже записаны и в `reports/m12/ACCEPTANCE_MATRIX.csv`.

| ID | Что | Статус | Доказательства |
|---|---|---|---|
| M12-G4-01 | таблицы GFM без преобразования — байт в байт | PASS | `test_a_draft_keeps_gfm_and_structured_tables_byte_for_byte`, `test_gfm_tables_render_the_same_with_the_flag_on`; независимая проверка: 109 фикстур старый/новый код, флаг вкл/выкл — побайтно; vitest «Отмена» keeps the GFM table byte for byte |
| M12-G4-02 | версия схемы только в блоке с забором | PASS | `test_a_structured_fence_only_counts_with_the_exact_info_word`; общие векторы (`wrong_schema` и др.) |
| M12-G4-03 | перекрытие ячеек → 422, без рендера и перезаписи | PASS | `test_an_invalid_block_is_a_draft_error_and_mark_ready_answers_422[overlap]` (текст хранится как набран), `test_an_invalid_block_is_an_explicit_notice_and_the_code`; E2E «an invalid block…» (`04-invalid-block.png`) |
| M12-G4-04 | span 0 или > 20 → 422 и понятное сообщение | PASS | `…[span_0]`, `…[span_21]`, `test_span_zero_and_over_twenty_are_notices`, `test_a_new_document_check_reports_the_table_error` |
| M12-G4-05 | объединение/разъединение возвращает тексты и координаты | PASS | операционные векторы (Python и TS), vitest «unmerge restores the original cells; save → reopen → unmerge…»; E2E (gitlab-mock); свойство в независимой проверке (400 таблиц) |
| M12-G4-06 | undo/redo не теряет историю | PASS | vitest «undo / redo keep the dialog's history…»; E2E шаг unmerge/undo |
| M12-G4-07 | повторное открытие из GitLab | PASS | `test_gitlab_round_trip_keeps_the_block_and_reopens_as_a_table`; E2E «GFM → convert → merge → … → MR → merge → sync → table…» — дублёр GitLab |
| M12-G4-08 | в поиске только тексты ячеек | PASS | `test_section_text_is_the_cell_texts_in_reading_order`, `test_section_text_leaves_out_merged_from_originals`, `test_search_finds_cell_text_and_never_the_json_keys` |
| M12-G4-09 | XSS в предпросмотре | PASS | `test_cell_text_cannot_inject_html_event_handlers_or_script_urls`, `test_attribute_values_cannot_come_from_cell_text`, `structuredTableHtml.test.tsx`; 19 нагрузок в независимой проверке |
| M12-G4-10 | конвертер Confluence: те же span или явная ошибка | PASS | `test_flag_on_publishes_the_same_spans_as_the_app`, `test_an_invalid_block_blocks_publication_with_an_explicit_error`, `test_cell_text_is_escaped_and_unsafe_links_are_not_links`; E2E публикации (`05-confluence-preview.png`). Выравнивание столбцов в Confluence не публикуется (как для GFM) |
| M12-G4-11 | импорт M8 без потери блока | PASS | `test_bulk_import_keeps_the_structured_block_intact`, `test_bulk_import_names_an_invalid_block_in_the_item_diagnostics` |
| M12-G4-12 | флаг: объединение в UI только при включённом флаге | PARTIAL | pytest `test_the_flag_is_off_by_default_and_named_in_the_session`, `test_flag_off_changes_nothing_in_preview_and_the_draft`, `test_flag_off_keeps_the_block_an_ordinary_code_block`, `test_flag_off_publishes_the_block_as_the_code_macro_it_always_was`; vitest «flag off (M12-G4-12): nothing changes». E2E с выключенным флагом — NOT_RUN (нужен демо-стек). Флаг управляет отображением и UI, проверка блока работает всегда (ADR §10) |

## Готовность

**TABLES_PASS_WITH_NOTES** на дублёрах GitLab и Confluence; флаг по умолчанию выключен. Важные находки проверки
исправлены. G4-01…G4-11 — PASS, G4-12 — PARTIAL (E2E с выключенным флагом не запускался). Не проверено: настоящие
GitLab и Confluence, стенд (деплоя не было). Включать флаг на стенде — решение владельца после merge.
