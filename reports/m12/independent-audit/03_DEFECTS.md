# 03. Реестр дефектов M12 (вершина `af0da2f`)

**Итого по коду M12:** P0 = 0, P1 = 1, P2 = 6, P3 = 19.
**Отдельно:** PRE-01 — P1 по определению владельца, существует в `main` `ad390be`, M12 его не вносит и не исправляет.

Машиночитаемо — `defects.csv`. Каждый тест-репродуктор лежит в `tests/…`.
- Тесты без префикса `test_repro_` проверяют **правильное** поведение и поэтому падают, пока дефект есть.
- Тесты `test_repro_*` фиксируют **текущее** (дефектное) поведение и проходят, пока дефект есть; после исправления их нужно перевернуть.

Все наборы аудитор перезапустил сам на `af0da2f` (логи `evidence/suite_*.log`): G1 13 failed / 107 passed, G2 12/26, G3 12/51, G4 24/53, G5 8/28, лидер-проба 2/2. С отчётами агентов совпало всё, кроме одного тайминг-теста G3 (DEF-M12-018): на свободной машине он прошёл.

**Как запускать:**

```text
tests/run.sh ~/skh-m12-independent-audit/tip tests/<фаза> [-k …]
```

`run.sh` запускает pytest с `PYTHONPATH=<дерево>/backend` и общим conftest аудитора.

---

## P1

### DEF-M12-001 — G5: прямой коммит показывается как «Слита через MR X»

| Атрибут | Значение |
|---|---|
| Фаза / PR | G5, PR #24. Ложное утверждение пользователю появляется в `f90c8e7`. Первопричина — в `main` (коммит `0193ffc`) |
| Класс | provenance / review gate |
| SHA | `af0da2fc4c5e734e2889699923d406526769b0df` (то же на `f90c8e7`) |
| Код | `backend/app/services/proposals.py:1619-1660` (`_sync_after_merge`); `proposals.py:705-735` (`merged_approvals`); `backend/app/services/decision_history.py:248`; `frontend/src/components/DecisionHistory.tsx` |
| Среда | in-process GitLab test double, синтетика `AUD-G5-*` |
| Статус | REPRODUCED 5/5 |

**Ожидалось.** Связь с MR показывается, только если текущая ревизия действительно принадлежит этому MR. Если файл менялся напрямую, состояние — `not_verified`. Это требование `docs/DECISION_HISTORY.md` §1 и §3, `GITLAB_KNOWLEDGE_WORKFLOW.md` и строк матрицы разработчика M12-G5-01/04.

**Получено.** `state = verified_merge_request`, ссылка «Открыть MR» и «Предложил: …» для ревизии, которой нет среди коммитов MR.

**Минимальный сценарий** (`test_a02_reviewer_amended_mr_then_direct_push_of_the_unamended_text_is_not_that_mr`):
1. Документ создаётся. Предложение с текстом T → Draft MR.
2. Ревьюер в ветке MR правит текст на T′ и сливает MR (в `main` теперь T′).
3. До нажатия «Проверить статус» кто-то **напрямую** пушит в `main` исходный текст T, который ревьюер отклонил.
4. «Проверить статус» → `_sync_after_merge` видит, что текст файла равен `proposed_content`, и записывает **прямой коммит** как `merged_revision` этого MR.
5. `GET /api/documents/{id}/decisions` → «Слита через MR X». Обход ревью замаскирован.

**Варианты, все падают:**
- прямой коммит с текстом открытого MR, затем merge;
- правка и откат прямыми коммитами между merge и проверкой;
- переименование между merge и проверкой;
- два одинаковых слитых предложения — для коммита MR A показан MR B.

**Почему P1.** «Ложный подтверждённый факт или MR» — ровно то, ради чего существует G5. Проверка статуса в SKH ручная, поэтому окно между merge в GitLab и «Проверить статус» может длиться часы.

**Предполагаемая причина.** Атрибуция по равенству текста в момент проверки. Принадлежность ревизии MR не проверяется, хотя адаптер это умеет: `GitLabKnowledgeRepository.merged_merge_request(revision)`, уже используется публикацией (`container.py:450`); другой путь — `merge_commit_sha` и коммиты MR.

**Рекомендуемое исправление (не реализовано).** Записывать `merged_revision`, только если ревизия — merge-коммит этого MR или входит в его коммиты. Иначе `knowledge_synced_revision_not_attributed`.

**Regression-тест.** Пять тестов `tests/g5/test_g5_gitlab_attribution.py::test_a02_*/test_a03_*` и `tests/g5/test_g5_rootcause.py`.

---

## P2

### DEF-M12-002 — G4: суррогат в JSON блока роняет глобальный список проблем и страницу документа (оба значения флага)

- **Где.**
  - `backend/app/domain/structured_table.py` эхом вставляет значения из JSON в сообщение: `_shown` в :128-129, используется в :153, :185, :280; сырые ключи в :111, :145, :275.
  - Одиночный суррогат `\ud800` попадает в `ValidationIssue`/`LoadIssue` (`schema.py:686-687`, `records.py:57-61`).
  - Сериализация ломается в трёх местах: pydantic JSON, nh3 в `render_html`, SQLite.
- **Факт.** Код 500 возвращают:
  - `GET /api/knowledge/issues` — глобальный список, страница «Интеграции», для всех пользователей;
  - `GET /api/documents/{id}` для самого документа;
  - `POST /api/drafts`, `POST /api/authoring/check`.
- **M8.** При флаге OFF теряется **вся** партия импорта вместе с валидными файлами.
- **Что не ломается.** Каталог, поиск, граф и остальные документы отвечают 200.
- **Важно.** Валидация работает при любом флаге, поэтому merge #25 приносит этот дефект в конфигурацию по умолчанию.
- **Repro.**
  - `tests/g4/test_g4_api.py::test_lone_surrogate_in_block_does_not_break_global_issue_list` (10 параметров);
  - `tests/g4/test_g4_drafts_import.py::test_draft_with_surrogate_echo_block_is_not_a_500`;
  - `tests/g4/test_g4_drafts_import.py::test_m8_upload_with_surrogate_echo_block_is_not_a_500[False]`;
  - собственная проба аудитора `tests/cross/test_lead_g4_surrogate.py`: на tip 2 из 4 маршрутов дают 500, при флаге по умолчанию.
- **Повторы и происхождение.** 3/3. На `f90c8e7` блока нет, дефект внесён в G4.
- **Исправление.** Экранировать значения при эхе (`ascii`/`errors="backslashreplace"`) и ограничить длину (см. также DEF-M12-021).

### DEF-M12-003 — G3: отрицание или условие на предыдущей строке того же предложения теряется

- **Где.** `quality_review.py:790-809`: `_claims` разбивает на предложения внутри **одной физической строки**. `quality_review.py:496,508-514`: модельный путь считает строку продолжения пункта списка отдельным абзацем.
- **Пример.** `Неверно, что набор\nDATASET-AUD обновляется еженедельно.` даёт `possible_contradiction`, severity `warning`, `hypothesis=false`. То же для «Если …, то\n…».
- **Почему P2, а не P1.** Это «возможное противоречие», которое ждёт решения человека. Подтверждённым фактом оно не становится.
- **Repro.**
  - `tests/g3/test_g3_rules.py::test_a_g3_06_rule_negation_on_previous_line_of_same_sentence`;
  - `tests/g3/test_g3_rules.py::test_a_g3_06_rule_negation_on_previous_line_of_list_item`;
  - `tests/g3/test_g3_rules.py::test_a_g3_07_rule_conditional_on_previous_line`;
  - `tests/g3/test_g3_model.py::test_a_g3_06_model_negation_in_wrapped_list_item_vetoes`.
- **Повторы и происхождение.** 7/7 на tip, 4/4 на `ab2147b`.

### DEF-M12-004 — G3: точка сокращения режет предложение (унаследован класс DEF-27/O-12)

- **Где.** `backend/app/domain/text.py:13` (`split_sentences`) в правилах; `quality_review.py:495` (`_SENTENCE_END = [.!?…](?=\s|$)`) в модельном пути.
- **Пример.** `Никогда не считайте, что витрина (см. DATASET-AUD) обновляется еженедельно.` → warning. Человеку показан обрезанный фрагмент `DATASET-AUD) обновляется еженедельно.` под видом «целого предложения».
- **Что работает.** Двоеточие («Неверно: …») обрабатывается правильно.
- **Repro.** 5 тестов `test_a_g3_06_*abbreviation*` / `test_a_g3_07_*abbreviation*` в `tests/g3/test_g3_rules.py` и `tests/g3/test_g3_model.py`.
- **Повторы и происхождение.** 7/7, внесено в G3. Разделитель предложений старше M12.

### DEF-M12-005 — G2: предпросмотр влияния блокирует event loop

- **Вектор (а).** Скан цитат ссылающихся документов (`impact.py:497-498` → `_quotes` :745-767) идёт синхронно **до** лимита 200 (:518-519).
  - 300 ссылающихся документов по ~108 КБ блокируют все запросы процесса на 5,2–6,4 с.
- **Вектор (б).** Предлагаемый текст с 6000 WikiLinks разбирается дважды на event loop (`impact.py:422` и `:698` → `:312`).
  - Время 3,5–4,2 с; квадратичная выдержка `wikilinks.py:114` старше M12.
  - Ниже лимита 512 Ki оценочно около минуты на разбор — это экстраполяция, **не запускалось**.
- **Кто может вызвать.** Любой пользователь с `read_knowledge`.
- **Repro.** Три теста `tests/g2/test_g2_bounds.py::test_a08_*`. Повторы 3/3, тайминг зависит от нагрузки.
- **Происхождение.** G2.
- **Смягчение для демо.** Один оператор, синтетика.
- **Исправление.** `asyncio.to_thread`, лимит до скана, один разбор.

### DEF-M12-006 — G2: молча перепривязанное объявление сущности не попадает в «может потребовать проверки»

- **Где.** `impact.py:1119-1136`: `_entity_references` реагирует только на новые диагностики.
- **Сценарий.**
  1. Правка удаляет `AUD-DS-G1` («Гамма»).
  2. Документ-черновик объявляет `AUD-DS-G2` с тем же именем «Гамма».
  3. Связь `AUD-ENT-003` «reads_from Гамма» перепривязывается к G2.
- **Факт.** Есть анонимные строки removed/added, но `potentially_affected` пуст.
- **Repro.** `tests/g2/test_g2_core.py::test_a05_same_name_other_key_a_silently_retargeted_declaration_is_listed`. Повторы 3/3.

### DEF-M12-007 — G5: смешение снимков может «подтвердить» замену

- **Где.** `decision_history.py:203-205`: один запрос читает снимок, затем `links.links` и `merged_approvals` перечитывают его. Связанное место — `decision_history.py:233,256`.
- **Сценарий.**
  - Снимок 1: B approved, без `supersedes`.
  - Снимок 2: B стал draft и объявляет `supersedes A`.
- **Факт.** `superseded_by B` с `supersedes_confirmed=true`.
- **Статус.** INTERMITTENT. Детерминированно воспроизводится только с внедрённым чередованием (monkeypatch внутри `LinkService.links`). Временное: следующий запрос уже корректен.
- **Repro.** `tests/g5/test_g5_cross_concurrency.py::test_a09_mixed_snapshots_never_confirm_a_replacement_that_no_snapshot_holds`.
- **Исправление.** Один снимок на запрос.

---

## P3 (кратко, подробности в `defects.csv`)

| ID | Фаза | Суть | Repro |
|---|---|---|---|
| DEF-M12-008 | G1 | Документ с CRLF: подтверждение переписывает все строки в MR, SKH при этом показывает +1/−1. BOM теряется. Нормализация переводов строк — путь предложений из `main` | `tests/g1/test_g1_confirm.py::test_crlf_line_endings_are_preserved`, `::test_bom_is_preserved`; `tests/g1/test_g1_gitlab.py::test_crlf_document_mr_changes_only_one_line` |
| DEF-M12-009 | G1 | Ключ `"reviewed_at"` в кавычках или многострочный заголовок: YAML пересериализуется целиком, комментарии теряются (значения целы) | `tests/g1/test_g1_confirm.py::test_quoted_reviewed_at_key_…`, `::test_flow_quoted_multiline_title_…` |
| DEF-M12-010 | G1 | datetime со смещением считается по локальному дню, а не по UTC | `tests/g1/test_g1_rule.py::test_reviewed_at_datetime_with_offset_uses_the_utc_calendar_day` |
| DEF-M12-011 | G1 | Двойное подтверждение даёт 2 предложения и 2 открытых MR | `tests/g1/test_g1_confirm.py::test_double_confirm_and_confirm_next_to_an_open_proposal` |
| DEF-M12-012 | G1 | Один ответ списка может считаться по двум датам на границе полуночи UTC | `tests/g1/test_g1_extra.py::test_one_list_response_uses_one_evaluation_day` |
| DEF-M12-013 | G1 | Принимается дата в прошлом; причина из 1 видимого символа принимается; тупиковый черновик при недопустимой importance | `tests/g1/test_g1_confirm.py::test_repro_*` |
| DEF-M12-014 | G2 | Состояния задач в ответе из более нового снимка | `tests/g2/test_g2_bounds.py::test_a09_the_changed_document_moving_…` |
| DEF-M12-015 | G2 | Глубокий YAML → 500 вместо 422; выдержка WikiLink без ссылки; ссылка на себя «не найдена»; смена id только регистром не показана | 4 теста `tests/g2/test_g2_core.py::test_extra_*`, `::test_a03_*` |
| DEF-M12-016 | G3 | DDL таблиц G3 при `QUALITY_REVIEW_ENABLED=false` | `tests/migration/mig_step.py` (шаг 6); `tests/g3/test_g3_rules.py::test_flag_off_creates_no_quality_tables` |
| DEF-M12-017 | G3×G4 | G3 не видит текст ячеек `skh-table`; модели уходит сырой JSON | `tests/g3/test_g3_rules.py::test_a_cross_03_rule_placeholder_in_skh_table_cell_is_seen_like_in_gfm_table`, `tests/g3/test_g3_model.py::test_a_cross_03_model_quote_of_real_cell_text_is_verifiable` |
| DEF-M12-018 | G3 | Попарный цикл правила частоты без ограничения: 5–7 с под нагрузкой, ≈5 с на свободной машине (тест на пороге 5 с, результат зависит от нагрузки) | `tests/g3/test_g3_bounds.py::test_a_g3_11_frequency_rule_pairwise_claims_draft_many_subjects` |
| DEF-M12-019 | G5 | Взаимные `supersedes` A↔B — два «подтверждённых» факта без предупреждения | `tests/g5/test_g5_local_semantics.py::test_a07_reciprocal_…` |
| DEF-M12-020 | G4 | Импорт или подтверждение M8 файла с неверным блоком отвечает `invalid_importance` | `tests/g4/test_g4_drafts_import.py::test_import_keep_original_…`, `::test_m8_confirm_…` |
| DEF-M12-021 | G4 | Длинные или дублирующиеся ключи JSON эхом целиком попадают в сообщения (60 КБ) | `tests/g4/test_g4_api.py::test_long_unknown_key_message_is_bounded` |
| DEF-M12-022 | G4 | Python/TS: код ошибки для целого >4300 цифр; границы блока в редакторе против markdown-it | `tests/g4/test_g4_differential.py` (3) |
| DEF-M12-023 | G4 | JSON-экранированный `javascript:` не проходит `unsafe_link` Confluence; публикуется текстом, не XSS | `tests/g4/test_g4_xss_confluence.py::test_confluence_escaped_javascript_link_…` |
| DEF-M12-024 | G2×G4 | Влияние считает ключ JSON («header») удалённым термином | `tests/g4/test_g4_drafts_import.py::test_impact_removed_terms_do_not_include_json_keys` |
| DEF-M12-025 | G4 | Старый документ с обычным code block ` ```skh-table ` нельзя править (422) даже при флаге OFF — задокументировано в ADR §10. WikiLink в ячейке молча становится текстом (STATIC) | `tests/g4/test_g4_repro.py::test_repro_legacy_skh_table_code_block_blocks_edit_flag_off` |
| DEF-M12-026 | G0 | Фикстура называет `skh-table/1` «будущим форматом, не поддерживаемым» | статически |

---

## Существующий дефект `main` (не M12)

### PRE-01 — один документ роняет каталог (P1 по определению владельца)

- **Где.** `backend/app/domain/schema.py:127-131`: `load_frontmatter` ловит только `yaml.YAMLError`.
- **Факт.**
  - Невозможная дата YAML (`reviewed_at: 2026-02-30` / `2026-13-01`) — `ValueError`.
  - Глубоко вложенный YAML (6 КБ, `[`×3000) — `RecursionError`.
  - В обоих случаях 500 на `/api/documents`, `/api/search` и соседних документах. Если файл есть на старте, приложение не запускается.
- **Воспроизведено аудитором на `phase-main` `ad390be`.**
  - `tests/g1/test_g1_invalid_date.py`;
  - `tests/g1/test_g1_rule.py::test_impossible_calendar_date_does_not_break_the_catalog`;
  - `tests/g2/test_g2_context.py::test_preexisting_*`.
- **Отношение к M12.** M12 этого не вносит. G1 отказывает в подтверждении с невозможной датой, поэтому новых таких документов M12 не создаёт. Merge M12 не блокирует, но это отдельный P1 в `main`, его стоит исправить отдельным PR.

---

## Что разработчик заявил, но не подтвердилось

| Заявление (матрица `reports/m12/ACCEPTANCE_MATRIX.csv`) | Факт |
|---|---|
| M12-G5-01 «Only verified exact revision/text + access» — PASS | Опровергнуто DEF-M12-001: текст проверяется, принадлежность ревизии MR — нет |
| M12-G5-04 «Changed after merge → Old MR not attributed to new revision» — PASS | Верно только для изменений **после** «Проверить статус»; до него — DEF-M12-001 |
| `docs/DOCUMENT_FRESHNESS.md` §4.3 «Остальные байты YAML … не трогаются» | Не так для CRLF, BOM, ключа в кавычках и многострочного заголовка (DEF-M12-008/009) |
| ADR §2.4 «Выключенная функция: … данные не пишутся» | Данных нет, но схема G3 создаётся (DEF-M12-016) |
| `docs/DOCUMENT_QUALITY_REVIEW.md`: «отрицание подавляется, условная формулировка — гипотеза» | Только в пределах одной физической строки и без сокращений (DEF-M12-003/004) |
| M12-G4-12 «PARTIAL» (не запускался) | Аудитор выполнил в браузере: **PASS** (см. `04_INTEGRATION_E2E.md`) |
