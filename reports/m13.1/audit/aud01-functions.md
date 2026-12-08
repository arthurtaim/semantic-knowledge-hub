# AUD-01 — замеры функций атрибуции по размерам входа

Приложение к `AUD01_AUD02_REMEDIATION.md` §1.4. Только синтетический текст, без сети.

**Инструмент.** `backend/app/evaluation/attribution_bench.py functions` (в `911a668`). Родитель запускает отдельный
дочерний процесс на каждую пару «потребитель × форма» с `PYTHONPATH` выбранного дерева; в дочернем процессе текст
строится функцией `body(shape, size)` бенча, время — `time.thread_time()` вызывающего потока (CPU, не стена). Каждая
точка — медиана 3 повторов. Таймаут — 60 с на одно измерение: если оно не уложилось, дочерний процесс
останавливается, и большие размеры этой пары не меряются (`> 60 s`). Для `343a881` и `c0bdbcf` формы 11–15
мерялись до 160 КБ, чтобы старый код не шёл часами.

**Потребители.** `claims_of` — M13 (`app/orchestration/claims.py`); `m12_claims` — M12 `frequency_mismatch`
(`quality_review._claims` на записи документа); `m10_rules` — M10 `extract_rules`; `governed`, `clauses`, `roles` —
функции `app/domain/attribution.py` (в `1db00b6` модуля нет — строки `skip`).

**Формы входа** (`SHAPES`): `ws_between_ids` — воспроизведение аудитора («… вместо A⟨N пробелов⟩B.»);
`ws_after_relation_word`; `mixed_whitespace` (пробелы, табуляция, переносы); `many_ids`; `many_relation_words`;
`relation_chain` («A и B и C …»); `short_relations`; `no_ids`; `wikilinks` (WikiLink и обычные ID); `ru_en_operators`;
пять форм части 2 — слова связи внутри одного длинного токена: `relation_words_in_one_token`,
`source_words_in_one_token`, `bracketed_relation_words`, `source_words_before_a_chain`, `source_words_before_spaces`.

**Как читать.** «max ×2 growth» — наибольшее отношение медиан соседних размеров (вход ×2): ≈2 — линейно, ≈4 —
квадратично; точки меньше 5 мс в отношение не входят. Вывод о сложности делается по росту, а не по абсолютным
секундам.

**Машина.** Apple M5 (4 производительных + 6 энергоэффективных ядер), Python 3.12.15. Замеры шли параллельно друг с
другом и с чужими процессами (pytest другого проекта, до 3 ядер): абсолютное CPU-время одной и той же точки в разных
прогонах различается до ~2 раз (тип ядра, нагрузка). Поэтому вывод о сложности делается по росту при удвоении, а
постоянный множитель сравнивался отдельно — перемежающимся A/B в одно время: в каждом раунде один и тот же дочерний
процесс бенча (`attribution_bench.py child <потребитель> <форма> 320 1`) запускается по очереди на трёх деревьях;
медиана 5 раундов:

| потребитель / форма (320 КБ, медиана 5 раундов, CPU с) | 1db00b6 | c0bdbcf | 911a668 |
|---|---|---|---|
| m10_rules / short_relations | 0.459 | 0.471 | 0.485 |
| m10_rules / ws_between_ids | 1.113 | 0.713 | 0.709 |
| m10_rules / mixed_whitespace | 0.705 | 0.719 | 0.682 |
| claims_of / ws_after_relation_word | 0.477 | 0.514 | 0.535 |
| m12_claims / many_ids | 0.366 | 0.473 | 0.472 |
| claims_of / many_relation_words | 0.106 | 0.269 | 0.217 |

`911a668` и `c0bdbcf` совпадают в пределах шума — часть 2 постоянный множитель не увеличила. Против `1db00b6` дороже
`claims_of` на тексте с тысячами слов связи (0,11 → 0,22 с) и M12 на тысячах ID (0,37 → 0,47 с): это стоимость
атрибуции M13.1 (CLAIM-ATTRIBUTION), линейная.

**Данные.** `1db00b6` и `c0bdbcf` (формы 1–10) — первый прогон бенча (журналы `green-functions-*.log`); `343a881`
(формы 1–10) — тот же первый прогон (`red-functions-343a881.log`); формы 11–15 и весь `911a668` — финальная версия бенча
(`functions-*.log`, `red2-functions-c0bdbcf.log`). Определения форм 1–10 в обеих версиях одинаковы.

## Сводка: худший из потребителей M13 / M12 / M10

| форма | 1db00b6 | 343a881 | c0bdbcf | 911a668 |
|---|---|---|---|---|
| ws_between_ids | 0.88 с @ 320 КБ (M10, ×2.2) | 20.62 с @ 40 КБ; > 60 с @ 80 КБ (M10, ×4.5) | 0.45 с @ 320 КБ (M10, ×2.0) | 0.79 с @ 320 КБ (M10, ×2.0) |
| ws_after_relation_word | 0.31 с @ 320 КБ (M13, ×2.7) | 49.80 с @ 160 КБ; > 60 с @ 320 КБ (M13, ×3.9) | 0.35 с @ 320 КБ (M13, ×2.1) | 0.56 с @ 320 КБ (M13, ×2.0) |
| mixed_whitespace | 0.55 с @ 320 КБ (M10, ×2.1) | 34.29 с @ 40 КБ; > 60 с @ 80 КБ (M13, ×4.4) | 0.49 с @ 320 КБ (M10, ×2.2) | 0.81 с @ 320 КБ (M10, ×2.1) |
| many_ids | 0.30 с @ 320 КБ (M10, ×2.2) | 18.50 с @ 320 КБ (M13, ×4.2) | 0.36 с @ 320 КБ (M12, ×2.2) | 0.47 с @ 320 КБ (M12, ×2.1) |
| many_relation_words | 0.11 с @ 320 КБ (M12, ×2.0) | 23.01 с @ 320 КБ (M13, ×5.3) | 0.17 с @ 320 КБ (M13, ×2.2) | 0.25 с @ 320 КБ (M13, ×2.0) |
| relation_chain | 0.20 с @ 320 КБ (M12, ×2.0) | 3.68 с @ 320 КБ (M12, ×4.2) | 0.23 с @ 320 КБ (M12, ×2.2) | 0.37 с @ 320 КБ (M12, ×2.1) |
| short_relations | 0.26 с @ 320 КБ (M10, ×2.1) | 0.35 с @ 320 КБ (M10, ×2.2) | 0.28 с @ 320 КБ (M10, ×2.0) | 0.59 с @ 320 КБ (M10, ×2.1) |
| no_ids | 0.10 с @ 320 КБ (M13, ×2.1) | 0.03 с @ 320 КБ (M12, ×2.0) | 0.03 с @ 320 КБ (M12, ×1.9) | 0.06 с @ 320 КБ (M12, ×2.1) |
| wikilinks | 0.44 с @ 320 КБ (M10, ×2.1) | 33.46 с @ 160 КБ; > 60 с @ 320 КБ (M13, ×4.7) | 0.45 с @ 320 КБ (M10, ×2.2) | 0.81 с @ 320 КБ (M10, ×2.1) |
| ru_en_operators | 0.29 с @ 320 КБ (M10, ×2.0) | 0.29 с @ 320 КБ (M12, ×2.3) | 0.28 с @ 320 КБ (M10, ×2.1) | 0.55 с @ 320 КБ (M10, ×2.0) |
| relation_words_in_one_token | 0.17 с @ 320 КБ (M12, ×2.0) | 6.30 с @ 160 КБ (M12, ×4.1) | 28.45 с @ 160 КБ (M13, ×4.9) | 0.26 с @ 320 КБ (M13, ×2.1) |
| source_words_in_one_token | 0.16 с @ 320 КБ (M12, ×2.0) | 4.86 с @ 160 КБ (M13, ×4.1) | 29.54 с @ 160 КБ (M12, ×4.7) | 0.26 с @ 320 КБ (M13, ×2.0) |
| bracketed_relation_words | 0.23 с @ 320 КБ (M12, ×2.0) | 6.05 с @ 160 КБ (M12, ×3.8) | 21.32 с @ 160 КБ (M12, ×4.8) | 0.33 с @ 320 КБ (M13, ×2.1) |
| source_words_before_a_chain | 0.21 с @ 320 КБ (M10, ×2.1) | 7.63 с @ 160 КБ (M12, ×4.0) | 15.39 с @ 160 КБ (M12, ×4.6) | 0.30 с @ 320 КБ (M12, ×2.1) |
| source_words_before_spaces | 0.33 с @ 320 КБ (M13, ×2.1) | 15.71 с @ 160 КБ (M13, ×4.0) | 7.37 с @ 160 КБ (M13, ×4.4) | 0.43 с @ 320 КБ (M13, ×2.1) |

## `1db00b6` — выпущенный M13 (`main`), до M13.1

| tree | consumer / route | shape | 10 KB | 20 KB | 40 KB | 80 KB | 160 KB | 320 KB | max ×2 growth |
|---|---|---|---|---|---|---|---|---|---|
| 1db00b6 | claims_of | bracketed_relation_words | 0.006 | 0.010 | 0.020 | 0.040 | 0.081 | 0.157 | 2.0 |
| 1db00b6 | claims_of | many_ids | 0.004 | 0.007 | 0.014 | 0.029 | 0.057 | 0.116 | 2.0 |
| 1db00b6 | claims_of | many_relation_words | 0.002 | 0.004 | 0.008 | 0.017 | 0.033 | 0.070 | 2.1 |
| 1db00b6 | claims_of | mixed_whitespace | 0.010 | 0.021 | 0.039 | 0.076 | 0.148 | 0.289 | 2.0 |
| 1db00b6 | claims_of | no_ids | 0.003 | 0.006 | 0.012 | 0.024 | 0.050 | 0.097 | 2.1 |
| 1db00b6 | claims_of | relation_chain | 0.003 | 0.006 | 0.013 | 0.027 | 0.059 | 0.117 | 2.2 |
| 1db00b6 | claims_of | relation_words_in_one_token | 0.004 | 0.008 | 0.015 | 0.032 | 0.062 | 0.124 | 2.1 |
| 1db00b6 | claims_of | ru_en_operators | 0.005 | 0.009 | 0.018 | 0.034 | 0.068 | 0.143 | 2.1 |
| 1db00b6 | claims_of | short_relations | 0.003 | 0.007 | 0.013 | 0.027 | 0.052 | 0.102 | 2.1 |
| 1db00b6 | claims_of | source_words_before_a_chain | 0.004 | 0.009 | 0.017 | 0.036 | 0.071 | 0.141 | 2.1 |
| 1db00b6 | claims_of | source_words_before_spaces | 0.010 | 0.021 | 0.042 | 0.082 | 0.165 | 0.329 | 2.1 |
| 1db00b6 | claims_of | source_words_in_one_token | 0.004 | 0.007 | 0.015 | 0.030 | 0.058 | 0.113 | 2.1 |
| 1db00b6 | claims_of | wikilinks | 0.011 | 0.023 | 0.044 | 0.087 | 0.179 | 0.375 | 2.1 |
| 1db00b6 | claims_of | ws_after_relation_word | 0.009 | 0.018 | 0.035 | 0.096 | 0.176 | 0.313 | 2.7 |
| 1db00b6 | claims_of | ws_between_ids | 0.010 | 0.021 | 0.041 | 0.076 | 0.153 | 0.293 | 2.1 |
| 1db00b6 | m10_rules | bracketed_relation_words | 0.001 | 0.001 | 0.002 | 0.005 | 0.009 | 0.019 | 2.1 |
| 1db00b6 | m10_rules | many_ids | 0.010 | 0.018 | 0.035 | 0.068 | 0.136 | 0.299 | 2.2 |
| 1db00b6 | m10_rules | many_relation_words | 0.000 | 0.001 | 0.002 | 0.003 | 0.006 | 0.011 | 2.0 |
| 1db00b6 | m10_rules | mixed_whitespace | 0.017 | 0.035 | 0.069 | 0.137 | 0.285 | 0.555 | 2.1 |
| 1db00b6 | m10_rules | no_ids | 0.000 | 0.001 | 0.001 | 0.003 | 0.005 | 0.010 | 2.0 |
| 1db00b6 | m10_rules | relation_chain | 0.007 | 0.014 | 0.025 | 0.049 | 0.099 | 0.173 | 2.0 |
| 1db00b6 | m10_rules | relation_words_in_one_token | 0.001 | 0.001 | 0.002 | 0.004 | 0.008 | 0.014 | 1.9 |
| 1db00b6 | m10_rules | ru_en_operators | 0.010 | 0.020 | 0.039 | 0.076 | 0.144 | 0.286 | 2.0 |
| 1db00b6 | m10_rules | short_relations | 0.008 | 0.016 | 0.032 | 0.062 | 0.123 | 0.256 | 2.1 |
| 1db00b6 | m10_rules | source_words_before_a_chain | 0.008 | 0.015 | 0.028 | 0.054 | 0.104 | 0.213 | 2.1 |
| 1db00b6 | m10_rules | source_words_before_spaces | 0.001 | 0.002 | 0.004 | 0.007 | 0.015 | 0.029 | 2.0 |
| 1db00b6 | m10_rules | source_words_in_one_token | 0.001 | 0.001 | 0.002 | 0.004 | 0.007 | 0.013 | 1.9 |
| 1db00b6 | m10_rules | wikilinks | 0.014 | 0.028 | 0.058 | 0.110 | 0.219 | 0.442 | 2.1 |
| 1db00b6 | m10_rules | ws_after_relation_word | 0.001 | 0.002 | 0.004 | 0.008 | 0.017 | 0.035 | 2.1 |
| 1db00b6 | m10_rules | ws_between_ids | 0.027 | 0.055 | 0.119 | 0.224 | 0.442 | 0.875 | 2.2 |
| 1db00b6 | m12_claims | bracketed_relation_words | 0.008 | 0.015 | 0.029 | 0.057 | 0.112 | 0.225 | 2.0 |
| 1db00b6 | m12_claims | many_ids | 0.010 | 0.020 | 0.037 | 0.071 | 0.132 | 0.259 | 2.0 |
| 1db00b6 | m12_claims | many_relation_words | 0.004 | 0.007 | 0.014 | 0.029 | 0.059 | 0.112 | 2.0 |
| 1db00b6 | m12_claims | mixed_whitespace | 0.003 | 0.005 | 0.009 | 0.019 | 0.037 | 0.072 | 2.0 |
| 1db00b6 | m12_claims | no_ids | 0.002 | 0.004 | 0.007 | 0.014 | 0.029 | 0.057 | 2.0 |
| 1db00b6 | m12_claims | relation_chain | 0.006 | 0.012 | 0.025 | 0.048 | 0.097 | 0.195 | 2.0 |
| 1db00b6 | m12_claims | relation_words_in_one_token | 0.006 | 0.011 | 0.021 | 0.042 | 0.082 | 0.166 | 2.0 |
| 1db00b6 | m12_claims | ru_en_operators | 0.008 | 0.016 | 0.038 | 0.062 | 0.123 | 0.226 | 2.3 |
| 1db00b6 | m12_claims | short_relations | 0.006 | 0.011 | 0.022 | 0.045 | 0.091 | 0.178 | 2.0 |
| 1db00b6 | m12_claims | source_words_before_a_chain | 0.007 | 0.014 | 0.026 | 0.052 | 0.103 | 0.203 | 2.0 |
| 1db00b6 | m12_claims | source_words_before_spaces | 0.004 | 0.007 | 0.013 | 0.025 | 0.050 | 0.096 | 2.0 |
| 1db00b6 | m12_claims | source_words_in_one_token | 0.005 | 0.010 | 0.019 | 0.038 | 0.078 | 0.157 | 2.0 |
| 1db00b6 | m12_claims | wikilinks | 0.002 | 0.003 | 0.006 | 0.012 | 0.022 | 0.042 | 2.0 |
| 1db00b6 | m12_claims | ws_after_relation_word | 0.002 | 0.003 | 0.005 | 0.010 | 0.020 | 0.040 | 2.0 |
| 1db00b6 | m12_claims | ws_between_ids | 0.002 | 0.003 | 0.005 | 0.010 | 0.021 | 0.041 | 2.1 |

## `343a881` — аудированный код M13.1 (RED)

| tree | consumer / route | shape | 10 KB | 20 KB | 40 KB | 80 KB | 160 KB | 320 KB | max ×2 growth |
|---|---|---|---|---|---|---|---|---|---|
| 343a881 | claims_of | bracketed_relation_words | 0.030 | 0.107 | 0.394 | 1.461 | 6.015 | — | 4.1 |
| 343a881 | claims_of | many_ids | 0.031 | 0.105 | 0.387 | 1.635 | 5.422 | 18.498 | 4.2 |
| 343a881 | claims_of | many_relation_words | 0.025 | 0.089 | 0.342 | 1.331 | 7.099 | 23.009 | 5.3 |
| 343a881 | claims_of | mixed_whitespace | 2.397 | 10.667 | 34.290 | > 60.0 s | — | — | 4.4 |
| 343a881 | claims_of | no_ids | 0.000 | 0.000 | 0.001 | 0.001 | 0.002 | 0.004 | — |
| 343a881 | claims_of | relation_chain | 0.009 | 0.027 | 0.087 | 0.310 | 1.145 | 3.504 | 3.7 |
| 343a881 | claims_of | relation_words_in_one_token | 0.031 | 0.111 | 0.415 | 1.608 | 6.150 | — | 3.9 |
| 343a881 | claims_of | ru_en_operators | 0.003 | 0.007 | 0.015 | 0.031 | 0.072 | 0.197 | 2.7 |
| 343a881 | claims_of | short_relations | 0.003 | 0.006 | 0.014 | 0.027 | 0.058 | 0.142 | 2.4 |
| 343a881 | claims_of | source_words_before_a_chain | 0.034 | 0.124 | 0.473 | 1.882 | 6.953 | — | 4.0 |
| 343a881 | claims_of | source_words_before_spaces | 0.072 | 0.282 | 1.088 | 3.921 | 15.712 | — | 4.0 |
| 343a881 | claims_of | source_words_in_one_token | 0.025 | 0.087 | 0.312 | 1.200 | 4.864 | — | 4.1 |
| 343a881 | claims_of | wikilinks | 0.188 | 0.803 | 2.416 | 11.256 | 33.457 | > 60.0 s | 4.7 |
| 343a881 | claims_of | ws_after_relation_word | 0.242 | 0.936 | 3.595 | 12.702 | 49.798 | > 60.0 s | 3.9 |
| 343a881 | claims_of | ws_between_ids | 1.591 | 6.461 | 26.018 | > 60.0 s | — | — | 4.1 |
| 343a881 | clauses | many_ids | 0.000 | 0.001 | 0.001 | 0.002 | 0.004 | 0.007 | — |
| 343a881 | clauses | many_relation_words | 0.000 | 0.000 | 0.001 | 0.001 | 0.003 | 0.005 | — |
| 343a881 | clauses | mixed_whitespace | 0.207 | 0.705 | 2.657 | 10.922 | 54.683 | > 60.0 s | 5.0 |
| 343a881 | clauses | no_ids | 0.000 | 0.000 | 0.001 | 0.001 | 0.003 | 0.005 | — |
| 343a881 | clauses | relation_chain | 0.000 | 0.000 | 0.001 | 0.002 | 0.003 | 0.006 | — |
| 343a881 | clauses | ru_en_operators | 0.000 | 0.001 | 0.001 | 0.003 | 0.005 | 0.009 | — |
| 343a881 | clauses | short_relations | 0.000 | 0.000 | 0.001 | 0.002 | 0.004 | 0.007 | — |
| 343a881 | clauses | wikilinks | 0.210 | 0.812 | 3.249 | 12.962 | 56.309 | > 60.0 s | 4.3 |
| 343a881 | clauses | ws_after_relation_word | 0.226 | 0.884 | 3.819 | 12.658 | 51.662 | > 60.0 s | 4.3 |
| 343a881 | clauses | ws_between_ids | 0.168 | 0.638 | 2.522 | 10.121 | > 60.0 s | — | 4.3 |
| 343a881 | governed | many_ids | 0.001 | 0.001 | 0.002 | 0.004 | 0.007 | 0.015 | 2.0 |
| 343a881 | governed | many_relation_words | 0.027 | 0.109 | 0.510 | 1.808 | 6.438 | 25.078 | 4.7 |
| 343a881 | governed | mixed_whitespace | 1.616 | 8.639 | 35.717 | > 60.0 s | — | — | 5.3 |
| 343a881 | governed | no_ids | 0.000 | 0.000 | 0.000 | 0.001 | 0.002 | 0.003 | — |
| 343a881 | governed | relation_chain | 0.008 | 0.028 | 0.107 | 0.393 | 1.481 | 6.091 | 4.1 |
| 343a881 | governed | ru_en_operators | 0.001 | 0.002 | 0.004 | 0.008 | 0.017 | 0.033 | 2.1 |
| 343a881 | governed | short_relations | 0.001 | 0.001 | 0.002 | 0.004 | 0.009 | 0.018 | 2.0 |
| 343a881 | governed | wikilinks | 0.005 | 0.009 | 0.016 | 0.034 | 0.065 | 0.140 | 2.1 |
| 343a881 | governed | ws_after_relation_word | 0.005 | 0.009 | 0.017 | 0.033 | 0.065 | 0.134 | 2.1 |
| 343a881 | governed | ws_between_ids | 1.292 | 5.993 | 29.182 | > 60.0 s | — | — | 4.9 |
| 343a881 | m10_rules | bracketed_relation_words | 0.001 | 0.001 | 0.003 | 0.005 | 0.010 | — | — |
| 343a881 | m10_rules | many_ids | 0.011 | 0.021 | 0.036 | 0.076 | 0.148 | 0.276 | 2.1 |
| 343a881 | m10_rules | many_relation_words | 0.000 | 0.001 | 0.001 | 0.002 | 0.005 | 0.010 | 2.0 |
| 343a881 | m10_rules | mixed_whitespace | 0.016 | 0.031 | 0.069 | 0.132 | 0.277 | 0.526 | 2.2 |
| 343a881 | m10_rules | no_ids | 0.000 | 0.001 | 0.001 | 0.003 | 0.006 | 0.011 | 2.0 |
| 343a881 | m10_rules | relation_chain | 0.008 | 0.015 | 0.025 | 0.049 | 0.090 | 0.216 | 2.4 |
| 343a881 | m10_rules | relation_words_in_one_token | 0.001 | 0.001 | 0.002 | 0.005 | 0.008 | — | — |
| 343a881 | m10_rules | ru_en_operators | 0.009 | 0.016 | 0.035 | 0.072 | 0.139 | 0.280 | 2.1 |
| 343a881 | m10_rules | short_relations | 0.009 | 0.019 | 0.040 | 0.089 | 0.181 | 0.352 | 2.2 |
| 343a881 | m10_rules | source_words_before_a_chain | 0.009 | 0.017 | 0.032 | 0.060 | 0.117 | — | 2.0 |
| 343a881 | m10_rules | source_words_before_spaces | 0.001 | 0.002 | 0.004 | 0.009 | 0.017 | — | 1.9 |
| 343a881 | m10_rules | source_words_in_one_token | 0.001 | 0.001 | 0.002 | 0.005 | 0.010 | — | — |
| 343a881 | m10_rules | wikilinks | 0.016 | 0.031 | 0.062 | 0.119 | 0.240 | 0.557 | 2.3 |
| 343a881 | m10_rules | ws_after_relation_word | 0.001 | 0.002 | 0.004 | 0.007 | 0.015 | 0.030 | 2.1 |
| 343a881 | m10_rules | ws_between_ids | 1.023 | 4.597 | 20.617 | > 60.0 s | — | — | 4.5 |
| 343a881 | m12_claims | bracketed_relation_words | 0.032 | 0.110 | 0.411 | 1.572 | 6.049 | — | 3.8 |
| 343a881 | m12_claims | many_ids | 0.023 | 0.067 | 0.204 | 0.737 | 2.781 | 11.160 | 4.0 |
| 343a881 | m12_claims | many_relation_words | 0.034 | 0.133 | 0.374 | 1.662 | 5.546 | 22.421 | 4.4 |
| 343a881 | m12_claims | mixed_whitespace | 0.002 | 0.003 | 0.006 | 0.013 | 0.025 | 0.049 | 2.0 |
| 343a881 | m12_claims | no_ids | 0.001 | 0.002 | 0.004 | 0.007 | 0.014 | 0.028 | 2.0 |
| 343a881 | m12_claims | relation_chain | 0.011 | 0.030 | 0.106 | 0.328 | 1.385 | 3.685 | 4.2 |
| 343a881 | m12_claims | relation_words_in_one_token | 0.032 | 0.112 | 0.410 | 1.556 | 6.305 | — | 4.1 |
| 343a881 | m12_claims | ru_en_operators | 0.008 | 0.015 | 0.034 | 0.060 | 0.123 | 0.286 | 2.3 |
| 343a881 | m12_claims | short_relations | 0.005 | 0.010 | 0.020 | 0.039 | 0.078 | 0.156 | 2.0 |
| 343a881 | m12_claims | source_words_before_a_chain | 0.040 | 0.130 | 0.492 | 1.931 | 7.634 | — | 4.0 |
| 343a881 | m12_claims | source_words_before_spaces | 0.010 | 0.029 | 0.093 | 0.330 | 1.264 | — | 3.8 |
| 343a881 | m12_claims | source_words_in_one_token | 0.026 | 0.085 | 0.317 | 1.223 | 4.735 | — | 3.9 |
| 343a881 | m12_claims | wikilinks | 0.001 | 0.002 | 0.005 | 0.009 | 0.016 | 0.042 | 2.6 |
| 343a881 | m12_claims | ws_after_relation_word | 0.001 | 0.003 | 0.004 | 0.008 | 0.016 | 0.032 | 2.0 |
| 343a881 | m12_claims | ws_between_ids | 0.001 | 0.002 | 0.004 | 0.007 | 0.014 | 0.027 | 2.0 |
| 343a881 | roles | many_ids | 0.022 | 0.091 | 0.338 | 1.259 | 5.610 | 19.079 | 4.5 |
| 343a881 | roles | many_relation_words | 0.027 | 0.107 | 0.498 | 1.885 | 6.903 | 26.310 | 4.6 |
| 343a881 | roles | mixed_whitespace | 2.070 | 8.914 | 33.299 | > 60.0 s | — | — | 4.3 |
| 343a881 | roles | no_ids | 0.000 | 0.000 | 0.000 | 0.001 | 0.002 | 0.003 | — |
| 343a881 | roles | relation_chain | 0.006 | 0.024 | 0.087 | 0.343 | 1.346 | 5.316 | 4.0 |
| 343a881 | roles | ru_en_operators | 0.001 | 0.003 | 0.006 | 0.016 | 0.050 | 0.168 | 3.3 |
| 343a881 | roles | short_relations | 0.001 | 0.004 | 0.011 | 0.043 | 0.161 | 0.617 | 3.8 |
| 343a881 | roles | wikilinks | 0.004 | 0.008 | 0.015 | 0.031 | 0.060 | 0.119 | 2.0 |
| 343a881 | roles | ws_after_relation_word | 0.005 | 0.010 | 0.020 | 0.046 | 0.077 | 0.139 | 2.3 |
| 343a881 | roles | ws_between_ids | 1.939 | 8.079 | 30.293 | > 60.0 s | — | — | 4.2 |

## `c0bdbcf` — после части 1 исправления (RED для части 2)

| tree | consumer / route | shape | 10 KB | 20 KB | 40 KB | 80 KB | 160 KB | 320 KB | max ×2 growth |
|---|---|---|---|---|---|---|---|---|---|
| c0bdbcf | claims_of | bracketed_relation_words | 0.060 | 0.227 | 0.872 | 4.460 | 19.838 | — | 5.1 |
| c0bdbcf | claims_of | many_ids | 0.009 | 0.017 | 0.030 | 0.060 | 0.128 | 0.244 | 2.1 |
| c0bdbcf | claims_of | many_relation_words | 0.007 | 0.017 | 0.028 | 0.060 | 0.102 | 0.166 | 2.2 |
| c0bdbcf | claims_of | mixed_whitespace | 0.014 | 0.028 | 0.062 | 0.122 | 0.220 | 0.466 | 2.2 |
| c0bdbcf | claims_of | no_ids | 0.000 | 0.000 | 0.001 | 0.001 | 0.002 | 0.004 | — |
| c0bdbcf | claims_of | relation_chain | 0.005 | 0.009 | 0.019 | 0.038 | 0.078 | 0.161 | 2.1 |
| c0bdbcf | claims_of | relation_words_in_one_token | 0.101 | 0.380 | 1.247 | 5.814 | 28.448 | — | 4.9 |
| c0bdbcf | claims_of | ru_en_operators | 0.005 | 0.011 | 0.021 | 0.042 | 0.083 | 0.170 | 2.1 |
| c0bdbcf | claims_of | short_relations | 0.004 | 0.009 | 0.018 | 0.035 | 0.067 | 0.160 | 2.4 |
| c0bdbcf | claims_of | source_words_before_a_chain | 0.056 | 0.205 | 0.807 | 3.311 | 11.891 | — | 4.1 |
| c0bdbcf | claims_of | source_words_before_spaces | 0.034 | 0.110 | 0.426 | 1.684 | 7.368 | — | 4.4 |
| c0bdbcf | claims_of | source_words_in_one_token | 0.073 | 0.275 | 1.193 | 5.073 | 27.701 | — | 5.5 |
| c0bdbcf | claims_of | wikilinks | 0.015 | 0.027 | 0.055 | 0.111 | 0.194 | 0.405 | 2.1 |
| c0bdbcf | claims_of | ws_after_relation_word | 0.011 | 0.022 | 0.043 | 0.085 | 0.167 | 0.348 | 2.1 |
| c0bdbcf | claims_of | ws_between_ids | 0.010 | 0.021 | 0.042 | 0.089 | 0.179 | 0.365 | 2.1 |
| c0bdbcf | clauses | bracketed_relation_words | 0.000 | 0.001 | 0.002 | 0.003 | 0.006 | — | — |
| c0bdbcf | clauses | many_ids | 0.000 | 0.001 | 0.001 | 0.002 | 0.005 | 0.010 | — |
| c0bdbcf | clauses | many_relation_words | 0.000 | 0.000 | 0.001 | 0.001 | 0.003 | 0.006 | — |
| c0bdbcf | clauses | mixed_whitespace | 0.000 | 0.001 | 0.001 | 0.002 | 0.004 | 0.009 | — |
| c0bdbcf | clauses | no_ids | 0.000 | 0.000 | 0.001 | 0.002 | 0.003 | 0.006 | — |
| c0bdbcf | clauses | relation_chain | 0.000 | 0.001 | 0.001 | 0.002 | 0.004 | 0.008 | — |
| c0bdbcf | clauses | relation_words_in_one_token | 0.000 | 0.001 | 0.001 | 0.002 | 0.004 | — | — |
| c0bdbcf | clauses | ru_en_operators | 0.000 | 0.001 | 0.001 | 0.002 | 0.005 | 0.011 | — |
| c0bdbcf | clauses | short_relations | 0.000 | 0.001 | 0.001 | 0.002 | 0.004 | 0.007 | — |
| c0bdbcf | clauses | source_words_before_a_chain | 0.000 | 0.001 | 0.002 | 0.004 | 0.008 | — | — |
| c0bdbcf | clauses | source_words_before_spaces | 0.000 | 0.001 | 0.001 | 0.003 | 0.006 | — | — |
| c0bdbcf | clauses | source_words_in_one_token | 0.000 | 0.001 | 0.001 | 0.003 | 0.005 | — | — |
| c0bdbcf | clauses | wikilinks | 0.000 | 0.001 | 0.001 | 0.002 | 0.004 | 0.009 | — |
| c0bdbcf | clauses | ws_after_relation_word | 0.000 | 0.001 | 0.001 | 0.002 | 0.004 | 0.009 | — |
| c0bdbcf | clauses | ws_between_ids | 0.000 | 0.001 | 0.001 | 0.002 | 0.004 | 0.009 | — |
| c0bdbcf | governed | bracketed_relation_words | 0.069 | 0.243 | 0.966 | 4.324 | 18.789 | — | 4.5 |
| c0bdbcf | governed | many_ids | 0.000 | 0.001 | 0.002 | 0.003 | 0.007 | 0.014 | 2.0 |
| c0bdbcf | governed | many_relation_words | 0.001 | 0.002 | 0.003 | 0.006 | 0.013 | 0.026 | 2.0 |
| c0bdbcf | governed | mixed_whitespace | 0.000 | 0.001 | 0.002 | 0.003 | 0.006 | 0.012 | 2.0 |
| c0bdbcf | governed | no_ids | 0.000 | 0.000 | 0.000 | 0.001 | 0.001 | 0.003 | — |
| c0bdbcf | governed | relation_chain | 0.001 | 0.002 | 0.004 | 0.007 | 0.015 | 0.033 | 2.2 |
| c0bdbcf | governed | relation_words_in_one_token | 0.076 | 0.297 | 1.262 | 5.857 | 28.502 | — | 4.9 |
| c0bdbcf | governed | ru_en_operators | 0.001 | 0.002 | 0.003 | 0.006 | 0.012 | 0.024 | 2.1 |
| c0bdbcf | governed | short_relations | 0.001 | 0.002 | 0.003 | 0.005 | 0.011 | 0.022 | 2.0 |
| c0bdbcf | governed | source_words_before_a_chain | 0.046 | 0.185 | 0.736 | 3.182 | 17.017 | — | 5.3 |
| c0bdbcf | governed | source_words_before_spaces | 0.027 | 0.127 | 0.550 | 1.916 | 8.808 | — | 4.6 |
| c0bdbcf | governed | source_words_in_one_token | 0.097 | 0.392 | 1.392 | 5.898 | 24.835 | — | 4.2 |
| c0bdbcf | governed | wikilinks | 0.000 | 0.001 | 0.001 | 0.003 | 0.006 | 0.011 | 2.0 |
| c0bdbcf | governed | ws_after_relation_word | 0.000 | 0.001 | 0.002 | 0.003 | 0.006 | 0.012 | 2.0 |
| c0bdbcf | governed | ws_between_ids | 0.000 | 0.001 | 0.002 | 0.003 | 0.006 | 0.013 | 2.1 |
| c0bdbcf | m10_rules | bracketed_relation_words | 0.001 | 0.001 | 0.002 | 0.004 | 0.008 | — | — |
| c0bdbcf | m10_rules | many_ids | 0.009 | 0.016 | 0.030 | 0.057 | 0.112 | 0.230 | 2.1 |
| c0bdbcf | m10_rules | many_relation_words | 0.000 | 0.001 | 0.001 | 0.002 | 0.004 | 0.009 | — |
| c0bdbcf | m10_rules | mixed_whitespace | 0.014 | 0.029 | 0.057 | 0.111 | 0.225 | 0.493 | 2.2 |
| c0bdbcf | m10_rules | no_ids | 0.000 | 0.001 | 0.001 | 0.003 | 0.006 | 0.013 | 2.1 |
| c0bdbcf | m10_rules | relation_chain | 0.006 | 0.011 | 0.021 | 0.041 | 0.081 | 0.169 | 2.1 |
| c0bdbcf | m10_rules | relation_words_in_one_token | 0.001 | 0.001 | 0.002 | 0.003 | 0.007 | — | — |
| c0bdbcf | m10_rules | ru_en_operators | 0.010 | 0.019 | 0.036 | 0.072 | 0.150 | 0.285 | 2.1 |
| c0bdbcf | m10_rules | short_relations | 0.010 | 0.020 | 0.036 | 0.070 | 0.139 | 0.280 | 2.0 |
| c0bdbcf | m10_rules | source_words_before_a_chain | 0.009 | 0.015 | 0.029 | 0.055 | 0.101 | — | 1.9 |
| c0bdbcf | m10_rules | source_words_before_spaces | 0.001 | 0.002 | 0.004 | 0.007 | 0.014 | — | 2.0 |
| c0bdbcf | m10_rules | source_words_in_one_token | 0.000 | 0.001 | 0.002 | 0.003 | 0.007 | — | — |
| c0bdbcf | m10_rules | wikilinks | 0.015 | 0.030 | 0.058 | 0.126 | 0.234 | 0.451 | 2.2 |
| c0bdbcf | m10_rules | ws_after_relation_word | 0.001 | 0.002 | 0.003 | 0.006 | 0.013 | 0.026 | 2.0 |
| c0bdbcf | m10_rules | ws_between_ids | 0.015 | 0.028 | 0.057 | 0.112 | 0.223 | 0.453 | 2.0 |
| c0bdbcf | m12_claims | bracketed_relation_words | 0.071 | 0.258 | 1.059 | 4.463 | 21.323 | — | 4.8 |
| c0bdbcf | m12_claims | many_ids | 0.011 | 0.021 | 0.040 | 0.081 | 0.163 | 0.361 | 2.2 |
| c0bdbcf | m12_claims | many_relation_words | 0.005 | 0.010 | 0.022 | 0.043 | 0.085 | 0.163 | 2.2 |
| c0bdbcf | m12_claims | mixed_whitespace | 0.003 | 0.005 | 0.010 | 0.019 | 0.034 | 0.067 | 2.0 |
| c0bdbcf | m12_claims | no_ids | 0.001 | 0.002 | 0.004 | 0.009 | 0.017 | 0.033 | 1.9 |
| c0bdbcf | m12_claims | relation_chain | 0.007 | 0.013 | 0.027 | 0.054 | 0.105 | 0.227 | 2.2 |
| c0bdbcf | m12_claims | relation_words_in_one_token | 0.078 | 0.290 | 1.314 | 5.127 | 26.424 | — | 5.2 |
| c0bdbcf | m12_claims | ru_en_operators | 0.008 | 0.015 | 0.029 | 0.058 | 0.115 | 0.232 | 2.0 |
| c0bdbcf | m12_claims | short_relations | 0.007 | 0.014 | 0.027 | 0.053 | 0.103 | 0.200 | 2.0 |
| c0bdbcf | m12_claims | source_words_before_a_chain | 0.062 | 0.229 | 0.877 | 3.380 | 15.390 | — | 4.6 |
| c0bdbcf | m12_claims | source_words_before_spaces | 0.029 | 0.099 | 0.381 | 1.464 | 6.311 | — | 4.3 |
| c0bdbcf | m12_claims | source_words_in_one_token | 0.091 | 0.355 | 1.458 | 6.311 | 29.541 | — | 4.7 |
| c0bdbcf | m12_claims | wikilinks | 0.001 | 0.002 | 0.004 | 0.008 | 0.017 | 0.033 | 2.0 |
| c0bdbcf | m12_claims | ws_after_relation_word | 0.002 | 0.003 | 0.007 | 0.012 | 0.023 | 0.045 | 1.9 |
| c0bdbcf | m12_claims | ws_between_ids | 0.002 | 0.003 | 0.005 | 0.010 | 0.019 | 0.038 | 2.0 |
| c0bdbcf | roles | bracketed_relation_words | 0.048 | 0.181 | 0.779 | 3.784 | 16.409 | — | 4.9 |
| c0bdbcf | roles | many_ids | 0.001 | 0.001 | 0.002 | 0.004 | 0.009 | 0.017 | 1.9 |
| c0bdbcf | roles | many_relation_words | 0.001 | 0.002 | 0.003 | 0.006 | 0.013 | 0.025 | 2.0 |
| c0bdbcf | roles | mixed_whitespace | 0.000 | 0.001 | 0.002 | 0.003 | 0.006 | 0.012 | 2.0 |
| c0bdbcf | roles | no_ids | 0.000 | 0.000 | 0.000 | 0.001 | 0.001 | 0.003 | — |
| c0bdbcf | roles | relation_chain | 0.001 | 0.002 | 0.003 | 0.006 | 0.012 | 0.025 | 2.0 |
| c0bdbcf | roles | relation_words_in_one_token | 0.084 | 0.309 | 1.173 | 5.289 | 26.072 | — | 4.9 |
| c0bdbcf | roles | ru_en_operators | 0.001 | 0.002 | 0.004 | 0.007 | 0.014 | 0.028 | 2.0 |
| c0bdbcf | roles | short_relations | 0.001 | 0.001 | 0.002 | 0.004 | 0.009 | 0.018 | 2.1 |
| c0bdbcf | roles | source_words_before_a_chain | 0.036 | 0.142 | 0.591 | 2.341 | 10.612 | — | 4.5 |
| c0bdbcf | roles | source_words_before_spaces | 0.023 | 0.089 | 0.382 | 1.444 | 5.061 | — | 4.3 |
| c0bdbcf | roles | source_words_in_one_token | 0.082 | 0.357 | 1.380 | 6.243 | 25.235 | — | 4.5 |
| c0bdbcf | roles | wikilinks | 0.000 | 0.001 | 0.001 | 0.003 | 0.006 | 0.011 | 2.0 |
| c0bdbcf | roles | ws_after_relation_word | 0.000 | 0.001 | 0.002 | 0.003 | 0.006 | 0.012 | 2.0 |
| c0bdbcf | roles | ws_between_ids | 0.000 | 0.001 | 0.002 | 0.003 | 0.006 | 0.013 | 2.0 |

## `911a668` — исправление (GREEN)

| tree | consumer / route | shape | 10 KB | 20 KB | 40 KB | 80 KB | 160 KB | 320 KB | max ×2 growth |
|---|---|---|---|---|---|---|---|---|---|
| 911a668 | claims_of | bracketed_relation_words | 0.010 | 0.021 | 0.040 | 0.080 | 0.159 | 0.334 | 2.1 |
| 911a668 | claims_of | many_ids | 0.008 | 0.016 | 0.033 | 0.065 | 0.127 | 0.258 | 2.0 |
| 911a668 | claims_of | many_relation_words | 0.008 | 0.015 | 0.031 | 0.061 | 0.122 | 0.246 | 2.0 |
| 911a668 | claims_of | mixed_whitespace | 0.018 | 0.037 | 0.069 | 0.138 | 0.271 | 0.539 | 2.1 |
| 911a668 | claims_of | no_ids | 0.000 | 0.000 | 0.001 | 0.001 | 0.002 | 0.005 | — |
| 911a668 | claims_of | relation_chain | 0.008 | 0.016 | 0.032 | 0.064 | 0.128 | 0.252 | 2.0 |
| 911a668 | claims_of | relation_words_in_one_token | 0.008 | 0.015 | 0.031 | 0.061 | 0.122 | 0.262 | 2.1 |
| 911a668 | claims_of | ru_en_operators | 0.010 | 0.019 | 0.036 | 0.075 | 0.148 | 0.296 | 2.1 |
| 911a668 | claims_of | short_relations | 0.007 | 0.014 | 0.028 | 0.054 | 0.110 | 0.219 | 2.0 |
| 911a668 | claims_of | source_words_before_a_chain | 0.008 | 0.017 | 0.035 | 0.068 | 0.130 | 0.268 | 2.1 |
| 911a668 | claims_of | source_words_before_spaces | 0.013 | 0.025 | 0.053 | 0.104 | 0.207 | 0.426 | 2.1 |
| 911a668 | claims_of | source_words_in_one_token | 0.008 | 0.016 | 0.032 | 0.064 | 0.127 | 0.258 | 2.0 |
| 911a668 | claims_of | wikilinks | 0.017 | 0.034 | 0.070 | 0.137 | 0.277 | 0.543 | 2.1 |
| 911a668 | claims_of | ws_after_relation_word | 0.018 | 0.035 | 0.070 | 0.139 | 0.276 | 0.564 | 2.0 |
| 911a668 | claims_of | ws_between_ids | 0.018 | 0.036 | 0.074 | 0.145 | 0.278 | 0.533 | 2.0 |
| 911a668 | clauses | bracketed_relation_words | 0.000 | 0.001 | 0.002 | 0.004 | 0.006 | 0.013 | 2.3 |
| 911a668 | clauses | many_ids | 0.001 | 0.001 | 0.003 | 0.005 | 0.010 | 0.018 | 2.0 |
| 911a668 | clauses | many_relation_words | 0.000 | 0.001 | 0.001 | 0.003 | 0.005 | 0.010 | 1.9 |
| 911a668 | clauses | mixed_whitespace | 0.001 | 0.001 | 0.002 | 0.005 | 0.009 | 0.019 | 2.1 |
| 911a668 | clauses | no_ids | 0.001 | 0.001 | 0.002 | 0.004 | 0.005 | 0.011 | 2.2 |
| 911a668 | clauses | relation_chain | 0.000 | 0.001 | 0.002 | 0.003 | 0.007 | 0.016 | 2.3 |
| 911a668 | clauses | relation_words_in_one_token | 0.000 | 0.001 | 0.001 | 0.002 | 0.006 | 0.012 | 2.1 |
| 911a668 | clauses | ru_en_operators | 0.001 | 0.001 | 0.002 | 0.005 | 0.009 | 0.019 | 2.1 |
| 911a668 | clauses | short_relations | 0.000 | 0.001 | 0.002 | 0.005 | 0.008 | 0.016 | 2.0 |
| 911a668 | clauses | source_words_before_a_chain | 0.001 | 0.001 | 0.001 | 0.003 | 0.006 | 0.013 | 2.2 |
| 911a668 | clauses | source_words_before_spaces | 0.001 | 0.001 | 0.002 | 0.004 | 0.008 | 0.015 | 1.9 |
| 911a668 | clauses | source_words_in_one_token | 0.000 | 0.001 | 0.002 | 0.003 | 0.005 | 0.009 | 1.7 |
| 911a668 | clauses | wikilinks | 0.001 | 0.001 | 0.002 | 0.005 | 0.010 | 0.018 | 1.9 |
| 911a668 | clauses | ws_after_relation_word | 0.001 | 0.001 | 0.002 | 0.004 | 0.009 | 0.017 | 1.8 |
| 911a668 | clauses | ws_between_ids | 0.001 | 0.001 | 0.002 | 0.004 | 0.008 | 0.019 | 2.3 |
| 911a668 | governed | bracketed_relation_words | 0.001 | 0.002 | 0.005 | 0.010 | 0.021 | 0.038 | 2.1 |
| 911a668 | governed | many_ids | 0.001 | 0.002 | 0.004 | 0.008 | 0.015 | 0.030 | 2.0 |
| 911a668 | governed | many_relation_words | 0.001 | 0.002 | 0.004 | 0.007 | 0.015 | 0.031 | 2.0 |
| 911a668 | governed | mixed_whitespace | 0.001 | 0.002 | 0.003 | 0.006 | 0.012 | 0.025 | 2.0 |
| 911a668 | governed | no_ids | 0.000 | 0.000 | 0.001 | 0.001 | 0.003 | 0.005 | — |
| 911a668 | governed | relation_chain | 0.001 | 0.003 | 0.005 | 0.010 | 0.019 | 0.040 | 2.1 |
| 911a668 | governed | relation_words_in_one_token | 0.001 | 0.002 | 0.003 | 0.007 | 0.014 | 0.030 | 2.1 |
| 911a668 | governed | ru_en_operators | 0.004 | 0.008 | 0.015 | 0.028 | 0.054 | 0.104 | 1.9 |
| 911a668 | governed | short_relations | 0.001 | 0.004 | 0.007 | 0.013 | 0.026 | 0.050 | 2.0 |
| 911a668 | governed | source_words_before_a_chain | 0.002 | 0.003 | 0.007 | 0.013 | 0.026 | 0.050 | 2.0 |
| 911a668 | governed | source_words_before_spaces | 0.001 | 0.003 | 0.005 | 0.009 | 0.018 | 0.036 | 2.0 |
| 911a668 | governed | source_words_in_one_token | 0.002 | 0.004 | 0.007 | 0.015 | 0.029 | 0.058 | 2.0 |
| 911a668 | governed | wikilinks | 0.001 | 0.002 | 0.003 | 0.006 | 0.012 | 0.023 | 2.0 |
| 911a668 | governed | ws_after_relation_word | 0.001 | 0.003 | 0.005 | 0.011 | 0.021 | 0.045 | 2.2 |
| 911a668 | governed | ws_between_ids | 0.001 | 0.002 | 0.003 | 0.006 | 0.012 | 0.025 | 2.0 |
| 911a668 | m10_rules | bracketed_relation_words | 0.001 | 0.001 | 0.003 | 0.006 | 0.011 | 0.021 | 2.0 |
| 911a668 | m10_rules | many_ids | 0.018 | 0.033 | 0.063 | 0.121 | 0.224 | 0.457 | 2.0 |
| 911a668 | m10_rules | many_relation_words | 0.001 | 0.001 | 0.002 | 0.004 | 0.008 | 0.017 | 2.1 |
| 911a668 | m10_rules | mixed_whitespace | 0.024 | 0.048 | 0.093 | 0.199 | 0.401 | 0.810 | 2.1 |
| 911a668 | m10_rules | no_ids | 0.001 | 0.001 | 0.002 | 0.005 | 0.010 | 0.020 | 2.0 |
| 911a668 | m10_rules | relation_chain | 0.011 | 0.022 | 0.044 | 0.079 | 0.155 | 0.317 | 2.0 |
| 911a668 | m10_rules | relation_words_in_one_token | 0.001 | 0.001 | 0.002 | 0.005 | 0.009 | 0.017 | 1.8 |
| 911a668 | m10_rules | ru_en_operators | 0.019 | 0.036 | 0.069 | 0.140 | 0.275 | 0.547 | 2.0 |
| 911a668 | m10_rules | short_relations | 0.018 | 0.036 | 0.074 | 0.151 | 0.281 | 0.589 | 2.1 |
| 911a668 | m10_rules | source_words_before_a_chain | 0.010 | 0.018 | 0.033 | 0.060 | 0.121 | 0.238 | 2.0 |
| 911a668 | m10_rules | source_words_before_spaces | 0.001 | 0.002 | 0.004 | 0.008 | 0.016 | 0.031 | 2.0 |
| 911a668 | m10_rules | source_words_in_one_token | 0.001 | 0.001 | 0.002 | 0.004 | 0.008 | 0.016 | 2.0 |
| 911a668 | m10_rules | wikilinks | 0.026 | 0.052 | 0.101 | 0.208 | 0.408 | 0.813 | 2.1 |
| 911a668 | m10_rules | ws_after_relation_word | 0.002 | 0.003 | 0.006 | 0.012 | 0.023 | 0.045 | 2.0 |
| 911a668 | m10_rules | ws_between_ids | 0.029 | 0.052 | 0.100 | 0.204 | 0.396 | 0.786 | 2.0 |
| 911a668 | m12_claims | bracketed_relation_words | 0.011 | 0.020 | 0.042 | 0.081 | 0.159 | 0.314 | 2.1 |
| 911a668 | m12_claims | many_ids | 0.016 | 0.031 | 0.064 | 0.119 | 0.242 | 0.474 | 2.1 |
| 911a668 | m12_claims | many_relation_words | 0.008 | 0.015 | 0.030 | 0.058 | 0.112 | 0.236 | 2.1 |
| 911a668 | m12_claims | mixed_whitespace | 0.004 | 0.007 | 0.013 | 0.025 | 0.052 | 0.105 | 2.0 |
| 911a668 | m12_claims | no_ids | 0.002 | 0.004 | 0.008 | 0.014 | 0.028 | 0.058 | 2.1 |
| 911a668 | m12_claims | relation_chain | 0.012 | 0.022 | 0.043 | 0.088 | 0.179 | 0.374 | 2.1 |
| 911a668 | m12_claims | relation_words_in_one_token | 0.008 | 0.014 | 0.028 | 0.057 | 0.112 | 0.224 | 2.0 |
| 911a668 | m12_claims | ru_en_operators | 0.015 | 0.030 | 0.057 | 0.115 | 0.230 | 0.466 | 2.0 |
| 911a668 | m12_claims | short_relations | 0.013 | 0.024 | 0.048 | 0.096 | 0.182 | 0.363 | 2.0 |
| 911a668 | m12_claims | source_words_before_a_chain | 0.010 | 0.020 | 0.038 | 0.074 | 0.152 | 0.298 | 2.1 |
| 911a668 | m12_claims | source_words_before_spaces | 0.005 | 0.010 | 0.019 | 0.038 | 0.076 | 0.147 | 2.0 |
| 911a668 | m12_claims | source_words_in_one_token | 0.008 | 0.016 | 0.030 | 0.060 | 0.121 | 0.239 | 2.0 |
| 911a668 | m12_claims | wikilinks | 0.003 | 0.004 | 0.008 | 0.016 | 0.030 | 0.060 | 2.0 |
| 911a668 | m12_claims | ws_after_relation_word | 0.002 | 0.005 | 0.008 | 0.015 | 0.029 | 0.058 | 2.0 |
| 911a668 | m12_claims | ws_between_ids | 0.003 | 0.004 | 0.008 | 0.016 | 0.030 | 0.058 | 1.9 |
| 911a668 | roles | bracketed_relation_words | 0.001 | 0.003 | 0.005 | 0.010 | 0.021 | 0.042 | 2.0 |
| 911a668 | roles | many_ids | 0.001 | 0.002 | 0.004 | 0.008 | 0.017 | 0.035 | 2.1 |
| 911a668 | roles | many_relation_words | 0.001 | 0.002 | 0.003 | 0.006 | 0.013 | 0.026 | 2.3 |
| 911a668 | roles | mixed_whitespace | 0.001 | 0.002 | 0.003 | 0.006 | 0.012 | 0.024 | 2.0 |
| 911a668 | roles | no_ids | 0.000 | 0.000 | 0.001 | 0.001 | 0.002 | 0.005 | — |
| 911a668 | roles | relation_chain | 0.001 | 0.002 | 0.004 | 0.009 | 0.019 | 0.039 | 2.1 |
| 911a668 | roles | relation_words_in_one_token | 0.001 | 0.001 | 0.003 | 0.006 | 0.012 | 0.028 | 2.3 |
| 911a668 | roles | ru_en_operators | 0.003 | 0.006 | 0.013 | 0.023 | 0.051 | 0.098 | 2.3 |
| 911a668 | roles | short_relations | 0.002 | 0.004 | 0.007 | 0.013 | 0.023 | 0.049 | 2.1 |
| 911a668 | roles | source_words_before_a_chain | 0.002 | 0.004 | 0.007 | 0.013 | 0.026 | 0.056 | 2.1 |
| 911a668 | roles | source_words_before_spaces | 0.001 | 0.003 | 0.005 | 0.009 | 0.018 | 0.036 | 2.1 |
| 911a668 | roles | source_words_in_one_token | 0.001 | 0.003 | 0.006 | 0.013 | 0.026 | 0.065 | 2.5 |
| 911a668 | roles | wikilinks | 0.001 | 0.002 | 0.003 | 0.006 | 0.011 | 0.020 | 1.9 |
| 911a668 | roles | ws_after_relation_word | 0.001 | 0.003 | 0.005 | 0.009 | 0.019 | 0.038 | 2.1 |
| 911a668 | roles | ws_between_ids | 0.001 | 0.001 | 0.003 | 0.006 | 0.011 | 0.022 | 2.0 |
