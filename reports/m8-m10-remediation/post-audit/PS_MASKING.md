# PS — DEF-06 после повторного аудита: обходы маскирования секретов

Ветка `post/s-masking`, база 39ab812 (код 4e5336c). Источник: повторный аудит 4e5336c, `01_EVIDENCE_MATRIX.csv`
строка DEF-06 (PARTIAL) и `04_RESIDUAL_RISKS_AND_NEXT_GATES.md` R-1. Только синтетические значения, без сети, без живой
модели, без GitLab и Hetzner.

## Что было и что сделано

| # | Обход (значение уходило в промпт) | Корневая причина | Исправление |
|---|---|---|---|
| 1 | PGP-ключ (`… PGP PRIVATE KEY BLOCK …`) | шаблон `safety.py:15` требовал строку, оканчивающуюся на `PRIVATE KEY` и пять дефисов | один шаблон брони для любой метки: RSA, EC, DSA, OPENSSH, ENCRYPTED, PGP, `… BLOCK`, SSH2 |
| 2 | `ENCRYPTED PRIVATE KEY` (PKCS#8) | метки ENCRYPTED не было в списке | тот же шаблон |
| 3 | ключи `sk-…`, `sk-proj-…`, `sk-ant-…` | такого вида не было | вид `api_key`: `sk-` и 20+ символов с цифрой; плюс `sk_live_` / `rk_test_` |
| 4 | заголовок `Authorization: Bearer …` | такого вида не было | вид `authorization_header` (эвристика): значение после Bearer/Basic/Token/Digest и отдельный `Bearer <20+ символов с цифрой>`; заменяется только значение |
| 5 | имя вложения чата | `skills.py` клал `attachment.name` в метаданные фрагмента без маски | `mask_label(name)` в метаданных фрагмента, в вопросе навыка «Сравнить с файлом» и в строке заголовка файла для поиска |
| 6 | тело закрытого ключа после строки BEGIN | маскировалась только строка BEGIN, а вложение — построчно | блок маскируется целиком: BEGIN…END, а без END — до конца текста; END без BEGIN (фрагмент начался внутри ключа) маскирует base64-материал перед ним |
| 7 | многострочный пароль во вложении | маскирование вложения шло по строкам (`skills.py`, бывш. ~366) | `masked_attachment`: весь файл маскируется ОДНИМ текстом до выбора фрагментов; число строк сохраняется, строки-продолжения маскированного блока выбрасываются, локаторы остаются точными |
| 8 | токен в заголовке страницы / разделе Confluence | `title=fragment.title`, `section=fragment.heading`, `page.title` шли в промпт без маски | `mask_label` для заголовка и раздела во внешнем пути и в пути `corporate` |

Обнаружение для M8: новые виды (1–4, 6 вкл. END без BEGIN) входят в `find_secrets`, поэтому файл пакета с ними
получает `secret_detected`, помечается «не отправляется модели» и не импортируется — как прежние виды. Правка
`services/onboarding/analysis.py` не понадобилась: он вызывает `find_secrets`. Документ команды с таким секретом не
проходит валидацию (`secret_detected`) и не попадает в снимок.

Свойство, на которое опирается вложение: `mask_sensitive` никогда не меняет число строк (заполнитель сохраняет переводы
строк маскированного участка). Проверено тестом по каждому виду.

## Изменённые файлы

- `backend/app/domain/safety.py` — шаблоны, маскирование блока ключа целиком, хвост ключа без BEGIN (линейный проход),
  виды `api_key` и `authorization_header`, сохранение числа строк.
- `backend/app/services/assistant.py` — `mask_label`; маскирование заголовка и раздела страниц Confluence.
- `backend/app/services/skills.py` — `masked_attachment` (весь файл одним текстом), маска имени вложения.
- `backend/tests/test_post_audit_masking.py` — новые тесты (106).
- `docs/SECURITY.md` — абзац о маскировании пути ассистента вместо устаревшего «known gap».

Не менялись: `assistant_tools.py` (`_prepare` вызывает тот же `mask_sensitive`), `adapters/ai/untrusted.py` (маскирует
`text[:limit+256]` целиком — блок ключа покрывается), `onboarding/analysis.py`. API-контракты и адаптер GitLab не
затронуты.

## Тесты (`backend/tests/test_post_audit_masking.py`)

Каждый тест уровня приложения подменяет `app.container.build_ai` настоящим `OpenAICompatibleAIProvider` с
`httpx.MockTransport`, записывает тела HTTP-запросов и проверяет, что значения секрета в них НЕТ, а контрольная фраза
есть (путь действительно пройден).

- Шаблоны: `test_mask_sensitive_hides_every_new_kind_and_keeps_the_line_count[*]` (10),
  `test_several_key_tails_mask_only_their_own_material`, `test_find_secrets_detects_every_new_kind[*]` (10),
  `test_ordinary_text_is_not_mistaken_for_a_secret[*]` (8 ложных срабатываний: `task-plan-…`, `risk-…`, «Bearer-токен»,
  `Bearer <PAT>`, `Bearer ${…}` и др.), `test_passage_preparation_masks_every_new_kind[assistant|tools-*]` (20).
- M8: `test_m8_a_staged_file_with_a_new_kind_is_blocked_and_never_sent[*]` (10),
  `test_m8_the_protocol_masks_a_new_kind_as_the_last_line_before_the_provider[*]` (10).
- Вложения: `test_attachment_text_with_a_new_kind_never_reaches_the_prompt[*-matched|whole_file]` (20),
  `test_attachment_name_with_a_secret_never_reaches_the_prompt[*]` (2),
  `test_compare_with_file_never_sends_a_secret_from_the_name_or_the_header`,
  `test_attachment_citations_keep_their_locators_after_whole_file_masking` (цитата после маскированного ключа — «строка 7»).
- Документы команды: `test_team_document_with_a_new_kind_never_loads_and_never_reaches_the_prompt[*]` (7).
- Confluence: `test_confluence_title_and_body_with_new_kinds_never_reach_the_prompt[external|corporate]`,
  `test_confluence_section_heading_with_a_token_never_reaches_the_prompt[external|corporate]`,
  `test_confluence_pem_in_one_paragraph_is_masked_whole`, `test_confluence_key_split_across_fragments_is_masked_in_both`.

## Команды и результаты (из `backend/`)

| Команда | Результат |
|---|---|
| `../.venv/bin/python -m pytest tests/test_post_audit_masking.py -o addopts= -q` на коде 39ab812 (до исправления) | `84 failed, 21 passed` |
| то же после исправления | `106 passed` |
| `pytest` по затронутым и смежным файлам: `test_post_audit_masking`, `test_assistant_passage_masking`, `test_onboarding_secret_filename`, `test_prompt_input_safety`, `test_repo_hygiene`, `test_attachments`, `test_assistant_skills`, `test_external_rag`, `test_assistant`, `test_assistant_tool_loop`, `test_blank_document`, `test_claude_cli_worker`, `test_drafts`, `test_onboarding_remediation`, `test_repository`, `test_schema_markdown`, `test_onboarding`, `test_onboarding_protocol` | `624 passed` |
| копия независимого стенда повторного аудита `work/indep_m8/test_indep_def06_secrets.py` (скопирована в scratchpad, оригинал не тронут) на этом коде | `15 passed` (в повторном аудите DEF-06-часть падала в 12 из 15) |
| `../.venv/bin/ruff check app tests` | `All checks passed!` |
| `../.venv/bin/ruff format --check app tests` | `326 files already formatted` |
| `../.venv/bin/mypy app` | `Success: no issues found in 177 source files` |
| `../.venv/bin/python -m app.tools.kb_validate ../fixtures/knowledge --strict-synthetic --json <scratchpad>` | `RESULT: OK` |

`make check`, Playwright и полный набор не запускались (по заданию — их запускает мастер после интеграции).

## Синтетические фикстуры и knowledge-eval

```
grep -rnE -- '-{4,5} ?(BEGIN|END) ([A-Z0-9]+ )*PRIVATE KEY|\bsk-[0-9A-Za-z_-]{20,}|\b[sr]k_(live|test)_|[Aa]uthorization\s*[:=]|[Bb]earer\s' \
  fixtures/knowledge fixtures/confluence_mock fixtures/knowledge_updates fixtures/eval
```

Совпадений нет (код выхода grep 1). Дополнительно: прогон скомпилированных новых шаблонов и `mask_sensitive` по всем
122 файлам `fixtures/` (`.md/.yaml/.yml/.json/.txt`) — ни одного совпадения и ни одного изменённого файла. Поэтому
`make knowledge-eval` до/после не требовался и не запускался.

## Производительность

Маскирование всего текста вложения (до 300 000 символов) линейно: 300 KB base64 — ≈31 мс; 300 KB текста с BEGIN без
END — ≈4 мс; 300 KB из ≈8 400 хвостов ключа без BEGIN — ≈64 мс (первая версия была O(n·k), исправлено отдельным коммитом).

## Остаточные риски (не закрыто здесь)

1. Сырой срез 1500 символов внешнего фрагмента в `services/external.py` (`frag.text[: min(1500, budget)]`) делается ДО
   маскирования: токен на границе может оставить префикс короче минимальной длины шаблона (например, 19 символов после
   `glpat-`). Блок ключа на границе покрыт (BEGIN без END → до конца). Файл не из моего списка; предлагаемая правка —
   маскировать текст страницы до среза или резать по пробелу.
2. Срединная часть очень длинного ключа, разрезанного на ТРИ фрагмента Confluence (ни BEGIN, ни END во фрагменте), не
   распознаётся; такой фрагмент попадает в промпт, только если в нём есть слова запроса (у чистого base64 их нет).
3. Хвост ключа без BEGIN маскирует подряд идущие base64-подобные «слова» перед END; одно латинское слово из 4+ букв
   прямо перед телом ключа может попасть под маску (лишняя маска, не утечка).
4. Секрет, который пользователь сам вписал в вопрос чата, не маскируется (не входило в DEF-06).
5. Эвристики не исчерпывающие: прочие форматы токенов (например, произвольный `token: …`) по-прежнему не распознаются.
