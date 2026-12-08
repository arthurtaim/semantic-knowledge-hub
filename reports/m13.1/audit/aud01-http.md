# AUD-01 — сквозной замер на настоящем uvicorn

Приложение к `AUD01_AUD02_REMEDIATION.md` §1.6. Только синтетический текст, без сети.

**Инструмент.** `backend/app/evaluation/attribution_bench.py http` (в `911a668`) поверх `app/evaluation/loop_bench.py`:
- сервер — `python -m app` выбранного дерева (uvicorn, один процесс) на временной копии синтетической базы:
  `AUTH_MODE=local_demo`, `AI_PROVIDER=mock`, все хранилища во временном каталоге, `PYTHONPATH` — только это дерево;
- тяжёлый запрос (`t_s` — его время на стене):
  - `onboarding_zip` — путь аудитора: один `.md` в ZIP без сжатия, `POST /api/onboarding/batches`, `source_kind=zip`
    (сжатая серия пробелов отсекается защитой архива раньше разбора);
  - `onboarding_upload` — тот же `.md` без архива, `source_kind=files`;
  - `draft_quality_review` — черновик `DEMO-ADR-002` с вставленным текстом, затем `POST /api/drafts/{id}/quality-review`
    (`mode=rules`, M12 `frequency_mismatch`);
- сосед — всё время тяжёлого запроса по кругу `GET /api/health` и `GET /api/documents/DEMO-PROC-009` (пауза 20 мс):
  `neighbour_max_s` — самая долгая пара запросов соседа, `neighbour_max_gap_s` — самый большой промежуток между
  ответами, `neighbour_errors` — ответы не 200 и сетевые ошибки.

**Параметры.** Формы входа — все 15 `SHAPES` бенча (§1.4); размеры 10 / 20 / 40 / 80 / 160 / 320 КБ; 3 повтора;
таймаут запроса 120 с. Серия «маршрут × форма» прекращается после запроса дольше `--stop-after` (60 с для `911a668` и
`1db00b6`, 20 с и размеры до 160 КБ для `343a881`): старый код иначе шёл бы часами. Порядок — по одному дереву, без
других замеров на машине (чужой процесс pytest другого проекта работал параллельно).

**Машина.** Apple M5 (4 + 6 ядер), Python 3.12.15. Вывод — по росту при удвоении и по задержке соседа; абсолютные
секунды зависят от машины.

Команда:

```bash
PYTHONPATH=$PWD python -P app/evaluation/attribution_bench.py http --tree <корень checkout> --out http.jsonl \
  --port 18761 --routes onboarding_zip onboarding_upload draft_quality_review --repeats 3 --timeout 120 --stop-after 60
```

## Воспроизведение аудитора (`ws_between_ids`): медиана времени запроса / худшая задержка соседа, с

| маршрут | дерево | 10 КБ | 20 КБ | 40 КБ | 80 КБ | 160 КБ | 320 КБ |
|---|---|---|---|---|---|---|---|
| onboarding_upload | 911a668 | 0.10 / 0.08 | 0.11 / 0.09 | 0.14 / 0.12 | 0.22 / 0.18 | 0.35 / 0.30 | 0.65 / 0.60 |
| onboarding_upload | 1db00b6 | 0.14 / 0.10 | 0.14 / 0.10 | 0.20 / 0.18 | 0.28 / 0.25 | 0.53 / 0.49 | 1.68 / 1.56 |
| onboarding_upload | 343a881 | 1.93 / 1.90 | 5.73 / 5.72 | 18.51 / 18.48 | 77.24 / 77.22 | — | — |
| onboarding_zip | 911a668 | 0.09 / 0.08 | 0.13 / 0.12 | 0.14 / 0.13 | 0.21 / 0.20 | 0.36 / 0.32 | 0.65 / 0.54 |
| onboarding_zip | 1db00b6 | 0.23 / 0.14 | 0.16 / 0.14 | 0.28 / 0.27 | 0.53 / 0.42 | 0.68 / 0.66 | 1.34 / 1.21 |
| onboarding_zip | 343a881 | 1.25 / 1.23 | 4.45 / 4.43 | 18.64 / 18.62 | 108.10 / 108.07 | — | — |
| draft_quality_review | 911a668 | 0.07 / 0.07 | 0.07 / 0.06 | 0.07 / 0.06 | 0.08 / 0.07 | 0.10 / 0.10 | 0.14 / 0.14 |
| draft_quality_review | 1db00b6 | 0.14 / 0.11 | 0.11 / 0.08 | 0.10 / 0.08 | 0.17 / 0.14 | 0.24 / 0.21 | 0.21 / 0.18 |
| draft_quality_review | 343a881 | 0.10 / 0.08 | 0.14 / 0.12 | 0.12 / 0.12 | 0.14 / 0.11 | 0.16 / 0.15 | — |

## Итог по всем формам и маршрутам

| дерево | запросов | статусы не 201/200 | проб соседа | ошибок соседа | худшая задержка соседа | самый долгий запрос |
|---|---|---|---|---|---|---|
| 911a668 | 810 | 0 | 10741 | 0 | 0.61 с (onboarding_zip, mixed_whitespace, 320 КБ) | 0.75 с (onboarding_zip, mixed_whitespace, 320 КБ) |
| 1db00b6 | 810 | 0 | 11019 | 0 | 1.62 с (onboarding_upload, ws_between_ids, 320 КБ) | 1.79 с (onboarding_upload, ws_between_ids, 320 КБ) |
| 343a881 | 665 | 0 | 9475 | 0 | 108.07 с (onboarding_zip, ws_between_ids, 80 КБ) | 108.10 с (onboarding_zip, ws_between_ids, 80 КБ) |

## `911a668` — исправление

Время тяжёлого запроса `t_s`, медиана, с:

| tree | consumer / route | shape | 10 KB | 20 KB | 40 KB | 80 KB | 160 KB | 320 KB | max ×2 growth |
|---|---|---|---|---|---|---|---|---|---|
| 911a668 | draft_quality_review | bracketed_relation_words | 0.068 | 0.074 | 0.085 | 0.105 | 0.160 | 0.244 | 1.5 |
| 911a668 | draft_quality_review | many_ids | 0.093 | 0.111 | 0.123 | 0.184 | 0.281 | 0.507 | 1.8 |
| 911a668 | draft_quality_review | many_relation_words | 0.076 | 0.082 | 0.106 | 0.108 | 0.143 | 0.223 | 1.6 |
| 911a668 | draft_quality_review | mixed_whitespace | 0.070 | 0.075 | 0.087 | 0.113 | 0.129 | 0.203 | 1.6 |
| 911a668 | draft_quality_review | no_ids | 0.068 | 0.077 | 0.083 | 0.088 | 0.099 | 0.126 | 1.3 |
| 911a668 | draft_quality_review | relation_chain | 0.077 | 0.082 | 0.100 | 0.133 | 0.208 | 0.370 | 1.8 |
| 911a668 | draft_quality_review | relation_words_in_one_token | 0.080 | 0.079 | 0.092 | 0.108 | 0.137 | 0.217 | 1.6 |
| 911a668 | draft_quality_review | ru_en_operators | 0.084 | 0.092 | 0.110 | 0.145 | 0.197 | 0.349 | 1.8 |
| 911a668 | draft_quality_review | short_relations | 0.086 | 0.087 | 0.103 | 0.127 | 0.182 | 0.287 | 1.6 |
| 911a668 | draft_quality_review | source_words_before_a_chain | 0.089 | 0.089 | 0.109 | 0.115 | 0.166 | 0.255 | 1.5 |
| 911a668 | draft_quality_review | source_words_before_spaces | 0.091 | 0.085 | 0.093 | 0.115 | 0.181 | 0.235 | 1.6 |
| 911a668 | draft_quality_review | source_words_in_one_token | 0.089 | 0.083 | 0.090 | 0.109 | 0.137 | 0.210 | 1.5 |
| 911a668 | draft_quality_review | wikilinks | 0.077 | 0.079 | 0.083 | 0.087 | 0.108 | 0.132 | 1.2 |
| 911a668 | draft_quality_review | ws_after_relation_word | 0.071 | 0.072 | 0.077 | 0.085 | 0.113 | 0.146 | 1.3 |
| 911a668 | draft_quality_review | ws_between_ids | 0.075 | 0.071 | 0.074 | 0.083 | 0.104 | 0.138 | 1.3 |
| 911a668 | onboarding_upload | bracketed_relation_words | 0.134 | 0.142 | 0.154 | 0.171 | 0.231 | 0.315 | 1.4 |
| 911a668 | onboarding_upload | many_ids | 0.098 | 0.117 | 0.148 | 0.210 | 0.346 | 0.593 | 1.7 |
| 911a668 | onboarding_upload | many_relation_words | 0.095 | 0.106 | 0.114 | 0.134 | 0.187 | 0.324 | 1.7 |
| 911a668 | onboarding_upload | mixed_whitespace | 0.100 | 0.115 | 0.149 | 0.227 | 0.390 | 0.714 | 1.8 |
| 911a668 | onboarding_upload | no_ids | 0.100 | 0.108 | 0.121 | 0.132 | 0.169 | 0.239 | 1.4 |
| 911a668 | onboarding_upload | relation_chain | 0.109 | 0.117 | 0.142 | 0.184 | 0.287 | 0.497 | 1.7 |
| 911a668 | onboarding_upload | relation_words_in_one_token | 0.124 | 0.131 | 0.144 | 0.163 | 0.204 | 0.291 | 1.4 |
| 911a668 | onboarding_upload | ru_en_operators | 0.131 | 0.138 | 0.163 | 0.220 | 0.314 | 0.511 | 1.6 |
| 911a668 | onboarding_upload | short_relations | 0.120 | 0.150 | 0.197 | 0.242 | 0.321 | 0.526 | 1.6 |
| 911a668 | onboarding_upload | source_words_before_a_chain | 0.211 | 0.151 | 0.157 | 0.222 | 0.298 | 0.492 | 1.7 |
| 911a668 | onboarding_upload | source_words_before_spaces | 0.168 | 0.160 | 0.166 | 0.184 | 0.220 | 0.318 | 1.4 |
| 911a668 | onboarding_upload | source_words_in_one_token | 0.133 | 0.128 | 0.137 | 0.149 | 0.186 | 0.266 | 1.4 |
| 911a668 | onboarding_upload | wikilinks | 0.134 | 0.148 | 0.171 | 0.235 | 0.346 | 0.571 | 1.7 |
| 911a668 | onboarding_upload | ws_after_relation_word | 0.083 | 0.087 | 0.098 | 0.117 | 0.154 | 0.224 | 1.5 |
| 911a668 | onboarding_upload | ws_between_ids | 0.099 | 0.110 | 0.144 | 0.220 | 0.352 | 0.651 | 1.8 |
| 911a668 | onboarding_zip | bracketed_relation_words | 0.117 | 0.126 | 0.141 | 0.160 | 0.208 | 0.318 | 1.5 |
| 911a668 | onboarding_zip | many_ids | 0.109 | 0.124 | 0.155 | 0.205 | 0.342 | 0.602 | 1.8 |
| 911a668 | onboarding_zip | many_relation_words | 0.095 | 0.096 | 0.111 | 0.126 | 0.176 | 0.233 | 1.4 |
| 911a668 | onboarding_zip | mixed_whitespace | 0.094 | 0.116 | 0.156 | 0.212 | 0.414 | 0.731 | 2.0 |
| 911a668 | onboarding_zip | no_ids | 0.103 | 0.111 | 0.118 | 0.139 | 0.199 | 0.265 | 1.4 |
| 911a668 | onboarding_zip | relation_chain | 0.107 | 0.110 | 0.142 | 0.177 | 0.256 | 0.616 | 2.4 |
| 911a668 | onboarding_zip | relation_words_in_one_token | 0.132 | 0.137 | 0.145 | 0.178 | 0.207 | 0.296 | 1.4 |
| 911a668 | onboarding_zip | ru_en_operators | 0.129 | 0.146 | 0.177 | 0.210 | 0.314 | 0.520 | 1.7 |
| 911a668 | onboarding_zip | short_relations | 0.123 | 0.136 | 0.165 | 0.215 | 0.317 | 0.544 | 1.7 |
| 911a668 | onboarding_zip | source_words_before_a_chain | 0.187 | 0.239 | 0.209 | 0.273 | 0.370 | 0.613 | 1.7 |
| 911a668 | onboarding_zip | source_words_before_spaces | 0.173 | 0.171 | 0.186 | 0.185 | 0.244 | 0.329 | 1.3 |
| 911a668 | onboarding_zip | source_words_in_one_token | 0.121 | 0.136 | 0.162 | 0.166 | 0.196 | 0.286 | 1.5 |
| 911a668 | onboarding_zip | wikilinks | 0.126 | 0.155 | 0.169 | 0.234 | 0.340 | 0.571 | 1.7 |
| 911a668 | onboarding_zip | ws_after_relation_word | 0.085 | 0.090 | 0.100 | 0.116 | 0.150 | 0.230 | 1.5 |
| 911a668 | onboarding_zip | ws_between_ids | 0.093 | 0.133 | 0.144 | 0.209 | 0.360 | 0.649 | 1.8 |

Худшая задержка соседа `neighbour_max_s`, медиана по повторам, с:

| tree | consumer / route | shape | 10 KB | 20 KB | 40 KB | 80 KB | 160 KB | 320 KB | max ×2 growth |
|---|---|---|---|---|---|---|---|---|---|
| 911a668 | draft_quality_review | bracketed_relation_words | 0.062 | 0.061 | 0.063 | 0.091 | 0.143 | 0.240 | 1.7 |
| 911a668 | draft_quality_review | many_ids | 0.073 | 0.089 | 0.112 | 0.178 | 0.275 | 0.364 | 1.6 |
| 911a668 | draft_quality_review | many_relation_words | 0.051 | 0.069 | 0.080 | 0.085 | 0.125 | 0.209 | 1.7 |
| 911a668 | draft_quality_review | mixed_whitespace | 0.063 | 0.067 | 0.064 | 0.095 | 0.116 | 0.184 | 1.6 |
| 911a668 | draft_quality_review | no_ids | 0.045 | 0.059 | 0.061 | 0.072 | 0.080 | 0.118 | 1.5 |
| 911a668 | draft_quality_review | relation_chain | 0.073 | 0.071 | 0.094 | 0.112 | 0.193 | 0.339 | 1.8 |
| 911a668 | draft_quality_review | relation_words_in_one_token | 0.057 | 0.085 | 0.085 | 0.098 | 0.125 | 0.192 | 1.5 |
| 911a668 | draft_quality_review | ru_en_operators | 0.064 | 0.065 | 0.077 | 0.125 | 0.173 | 0.294 | 1.7 |
| 911a668 | draft_quality_review | short_relations | 0.059 | 0.081 | 0.075 | 0.103 | 0.160 | 0.229 | 1.6 |
| 911a668 | draft_quality_review | source_words_before_a_chain | 0.067 | 0.070 | 0.089 | 0.101 | 0.136 | 0.228 | 1.7 |
| 911a668 | draft_quality_review | source_words_before_spaces | 0.076 | 0.067 | 0.081 | 0.098 | 0.120 | 0.207 | 1.7 |
| 911a668 | draft_quality_review | source_words_in_one_token | 0.067 | 0.057 | 0.067 | 0.093 | 0.126 | 0.197 | 1.6 |
| 911a668 | draft_quality_review | wikilinks | 0.056 | 0.072 | 0.077 | 0.070 | 0.099 | 0.109 | 1.4 |
| 911a668 | draft_quality_review | ws_after_relation_word | 0.053 | 0.063 | 0.072 | 0.080 | 0.096 | 0.129 | 1.3 |
| 911a668 | draft_quality_review | ws_between_ids | 0.065 | 0.059 | 0.057 | 0.074 | 0.096 | 0.136 | 1.4 |
| 911a668 | onboarding_upload | bracketed_relation_words | 0.047 | 0.053 | 0.046 | 0.052 | 0.090 | 0.161 | 1.8 |
| 911a668 | onboarding_upload | many_ids | 0.055 | 0.067 | 0.086 | 0.136 | 0.222 | 0.371 | 1.7 |
| 911a668 | onboarding_upload | many_relation_words | 0.054 | 0.050 | 0.059 | 0.062 | 0.072 | 0.153 | 2.1 |
| 911a668 | onboarding_upload | mixed_whitespace | 0.064 | 0.076 | 0.103 | 0.175 | 0.307 | 0.586 | 1.9 |
| 911a668 | onboarding_upload | no_ids | 0.048 | 0.056 | 0.063 | 0.051 | 0.069 | 0.102 | 1.5 |
| 911a668 | onboarding_upload | relation_chain | 0.066 | 0.073 | 0.079 | 0.111 | 0.168 | 0.284 | 1.7 |
| 911a668 | onboarding_upload | relation_words_in_one_token | 0.042 | 0.041 | 0.044 | 0.050 | 0.084 | 0.140 | 1.7 |
| 911a668 | onboarding_upload | ru_en_operators | 0.050 | 0.050 | 0.069 | 0.120 | 0.175 | 0.292 | 1.7 |
| 911a668 | onboarding_upload | short_relations | 0.072 | 0.089 | 0.099 | 0.133 | 0.188 | 0.322 | 1.7 |
| 911a668 | onboarding_upload | source_words_before_a_chain | 0.068 | 0.069 | 0.072 | 0.096 | 0.135 | 0.231 | 1.7 |
| 911a668 | onboarding_upload | source_words_before_spaces | 0.062 | 0.048 | 0.059 | 0.059 | 0.066 | 0.109 | 1.7 |
| 911a668 | onboarding_upload | source_words_in_one_token | 0.034 | 0.047 | 0.039 | 0.050 | 0.066 | 0.114 | 1.7 |
| 911a668 | onboarding_upload | wikilinks | 0.054 | 0.061 | 0.106 | 0.139 | 0.257 | 0.445 | 1.8 |
| 911a668 | onboarding_upload | ws_after_relation_word | 0.054 | 0.052 | 0.056 | 0.064 | 0.088 | 0.128 | 1.5 |
| 911a668 | onboarding_upload | ws_between_ids | 0.083 | 0.086 | 0.124 | 0.183 | 0.302 | 0.596 | 2.0 |
| 911a668 | onboarding_zip | bracketed_relation_words | 0.049 | 0.052 | 0.056 | 0.052 | 0.078 | 0.172 | 2.2 |
| 911a668 | onboarding_zip | many_ids | 0.058 | 0.075 | 0.088 | 0.125 | 0.213 | 0.368 | 1.7 |
| 911a668 | onboarding_zip | many_relation_words | 0.059 | 0.045 | 0.054 | 0.053 | 0.069 | 0.122 | 1.8 |
| 911a668 | onboarding_zip | mixed_whitespace | 0.057 | 0.078 | 0.106 | 0.155 | 0.333 | 0.601 | 2.1 |
| 911a668 | onboarding_zip | no_ids | 0.048 | 0.054 | 0.054 | 0.064 | 0.064 | 0.100 | 1.6 |
| 911a668 | onboarding_zip | relation_chain | 0.051 | 0.064 | 0.065 | 0.087 | 0.136 | 0.320 | 2.4 |
| 911a668 | onboarding_zip | relation_words_in_one_token | 0.038 | 0.046 | 0.037 | 0.053 | 0.079 | 0.151 | 1.9 |
| 911a668 | onboarding_zip | ru_en_operators | 0.050 | 0.047 | 0.073 | 0.096 | 0.161 | 0.288 | 1.8 |
| 911a668 | onboarding_zip | short_relations | 0.057 | 0.068 | 0.088 | 0.119 | 0.184 | 0.337 | 1.8 |
| 911a668 | onboarding_zip | source_words_before_a_chain | 0.064 | 0.131 | 0.083 | 0.107 | 0.184 | 0.258 | 2.0 |
| 911a668 | onboarding_zip | source_words_before_spaces | 0.063 | 0.045 | 0.067 | 0.063 | 0.081 | 0.117 | 1.5 |
| 911a668 | onboarding_zip | source_words_in_one_token | 0.040 | 0.045 | 0.056 | 0.055 | 0.068 | 0.117 | 1.7 |
| 911a668 | onboarding_zip | wikilinks | 0.057 | 0.077 | 0.108 | 0.136 | 0.258 | 0.457 | 1.9 |
| 911a668 | onboarding_zip | ws_after_relation_word | 0.044 | 0.048 | 0.057 | 0.064 | 0.085 | 0.139 | 1.6 |
| 911a668 | onboarding_zip | ws_between_ids | 0.076 | 0.120 | 0.132 | 0.198 | 0.322 | 0.538 | 1.7 |

## `1db00b6` — выпущенный M13 (`main`)

Время тяжёлого запроса `t_s`, медиана, с:

| tree | consumer / route | shape | 10 KB | 20 KB | 40 KB | 80 KB | 160 KB | 320 KB | max ×2 growth |
|---|---|---|---|---|---|---|---|---|---|
| 1db00b6 | draft_quality_review | bracketed_relation_words | 0.098 | 0.129 | 0.149 | 0.129 | 0.173 | 0.240 | 1.4 |
| 1db00b6 | draft_quality_review | many_ids | 0.123 | 0.135 | 0.137 | 0.319 | 0.331 | 0.713 | 2.3 |
| 1db00b6 | draft_quality_review | many_relation_words | 0.084 | 0.083 | 0.085 | 0.256 | 0.224 | 0.227 | 3.0 |
| 1db00b6 | draft_quality_review | mixed_whitespace | 0.083 | 0.083 | 0.090 | 0.106 | 0.132 | 0.357 | 2.7 |
| 1db00b6 | draft_quality_review | no_ids | 0.079 | 0.081 | 0.075 | 0.089 | 0.138 | 0.155 | 1.6 |
| 1db00b6 | draft_quality_review | relation_chain | 0.104 | 0.091 | 0.126 | 0.200 | 0.275 | 0.505 | 1.8 |
| 1db00b6 | draft_quality_review | relation_words_in_one_token | 0.081 | 0.075 | 0.093 | 0.098 | 0.130 | 0.177 | 1.4 |
| 1db00b6 | draft_quality_review | ru_en_operators | 0.087 | 0.089 | 0.132 | 0.166 | 0.297 | 0.354 | 1.8 |
| 1db00b6 | draft_quality_review | short_relations | 0.173 | 0.086 | 0.094 | 0.130 | 0.196 | 0.477 | 2.4 |
| 1db00b6 | draft_quality_review | source_words_before_a_chain | 0.085 | 0.157 | 0.228 | 0.245 | 0.202 | 0.412 | 2.0 |
| 1db00b6 | draft_quality_review | source_words_before_spaces | 0.111 | 0.125 | 0.111 | 0.098 | 0.130 | 0.199 | 1.5 |
| 1db00b6 | draft_quality_review | source_words_in_one_token | 0.088 | 0.083 | 0.091 | 0.162 | 0.236 | 0.165 | 1.8 |
| 1db00b6 | draft_quality_review | wikilinks | 0.089 | 0.094 | 0.087 | 0.097 | 0.145 | 0.145 | 1.5 |
| 1db00b6 | draft_quality_review | ws_after_relation_word | 0.080 | 0.085 | 0.083 | 0.094 | 0.108 | 0.130 | 1.2 |
| 1db00b6 | draft_quality_review | ws_between_ids | 0.136 | 0.107 | 0.098 | 0.165 | 0.243 | 0.210 | 1.7 |
| 1db00b6 | onboarding_upload | bracketed_relation_words | 0.136 | 0.150 | 0.213 | 0.204 | 0.258 | 0.791 | 3.1 |
| 1db00b6 | onboarding_upload | many_ids | 0.137 | 0.133 | 0.248 | 0.460 | 0.947 | 0.838 | 2.1 |
| 1db00b6 | onboarding_upload | many_relation_words | 0.112 | 0.146 | 0.199 | 0.174 | 0.225 | 0.310 | 1.4 |
| 1db00b6 | onboarding_upload | mixed_whitespace | 0.109 | 0.125 | 0.163 | 0.259 | 0.440 | 0.799 | 1.8 |
| 1db00b6 | onboarding_upload | no_ids | 0.134 | 0.139 | 0.135 | 0.160 | 0.188 | 0.269 | 1.4 |
| 1db00b6 | onboarding_upload | relation_chain | 0.158 | 0.127 | 0.175 | 0.351 | 0.433 | 0.714 | 2.0 |
| 1db00b6 | onboarding_upload | relation_words_in_one_token | 0.131 | 0.148 | 0.191 | 0.237 | 0.223 | 0.368 | 1.7 |
| 1db00b6 | onboarding_upload | ru_en_operators | 0.157 | 0.201 | 0.324 | 0.315 | 0.433 | 0.641 | 1.6 |
| 1db00b6 | onboarding_upload | short_relations | 0.145 | 0.174 | 0.189 | 0.248 | 0.384 | 1.042 | 2.7 |
| 1db00b6 | onboarding_upload | source_words_before_a_chain | 0.173 | 0.293 | 0.285 | 0.283 | 0.679 | 0.600 | 2.4 |
| 1db00b6 | onboarding_upload | source_words_before_spaces | 0.374 | 0.312 | 0.228 | 0.258 | 0.416 | 0.540 | 1.6 |
| 1db00b6 | onboarding_upload | source_words_in_one_token | 0.129 | 0.129 | 0.146 | 0.189 | 0.222 | 0.268 | 1.3 |
| 1db00b6 | onboarding_upload | wikilinks | 0.181 | 0.185 | 0.218 | 0.281 | 0.438 | 0.802 | 1.8 |
| 1db00b6 | onboarding_upload | ws_after_relation_word | 0.097 | 0.095 | 0.100 | 0.125 | 0.225 | 0.265 | 1.8 |
| 1db00b6 | onboarding_upload | ws_between_ids | 0.145 | 0.139 | 0.200 | 0.280 | 0.533 | 1.677 | 3.1 |
| 1db00b6 | onboarding_zip | bracketed_relation_words | 0.183 | 0.162 | 0.179 | 0.387 | 0.355 | 0.558 | 2.2 |
| 1db00b6 | onboarding_zip | many_ids | 0.131 | 0.167 | 0.185 | 0.422 | 0.550 | 0.656 | 2.3 |
| 1db00b6 | onboarding_zip | many_relation_words | 0.100 | 0.115 | 0.117 | 0.148 | 0.182 | 0.288 | 1.6 |
| 1db00b6 | onboarding_zip | mixed_whitespace | 0.112 | 0.122 | 0.161 | 0.283 | 0.603 | 0.894 | 2.1 |
| 1db00b6 | onboarding_zip | no_ids | 0.117 | 0.130 | 0.269 | 0.146 | 0.191 | 0.239 | 2.1 |
| 1db00b6 | onboarding_zip | relation_chain | 0.149 | 0.129 | 0.170 | 0.295 | 0.285 | 0.478 | 1.7 |
| 1db00b6 | onboarding_zip | relation_words_in_one_token | 0.264 | 0.213 | 0.210 | 0.209 | 0.225 | 0.458 | 2.0 |
| 1db00b6 | onboarding_zip | ru_en_operators | 0.165 | 0.204 | 0.214 | 0.264 | 0.433 | 0.723 | 1.7 |
| 1db00b6 | onboarding_zip | short_relations | 0.171 | 0.180 | 0.377 | 0.263 | 0.434 | 0.867 | 2.1 |
| 1db00b6 | onboarding_zip | source_words_before_a_chain | 0.244 | 0.245 | 0.242 | 0.269 | 0.546 | 0.527 | 2.0 |
| 1db00b6 | onboarding_zip | source_words_before_spaces | 0.256 | 0.367 | 0.297 | 0.315 | 0.364 | 0.539 | 1.5 |
| 1db00b6 | onboarding_zip | source_words_in_one_token | 0.126 | 0.144 | 0.148 | 0.173 | 0.239 | 0.400 | 1.7 |
| 1db00b6 | onboarding_zip | wikilinks | 0.170 | 0.145 | 0.199 | 0.518 | 0.564 | 0.903 | 2.6 |
| 1db00b6 | onboarding_zip | ws_after_relation_word | 0.093 | 0.099 | 0.104 | 0.138 | 0.170 | 0.230 | 1.4 |
| 1db00b6 | onboarding_zip | ws_between_ids | 0.235 | 0.160 | 0.277 | 0.529 | 0.684 | 1.344 | 2.0 |

Худшая задержка соседа `neighbour_max_s`, медиана по повторам, с:

| tree | consumer / route | shape | 10 KB | 20 KB | 40 KB | 80 KB | 160 KB | 320 KB | max ×2 growth |
|---|---|---|---|---|---|---|---|---|---|
| 1db00b6 | draft_quality_review | bracketed_relation_words | 0.074 | 0.105 | 0.130 | 0.122 | 0.145 | 0.221 | 1.5 |
| 1db00b6 | draft_quality_review | many_ids | 0.098 | 0.129 | 0.126 | 0.211 | 0.282 | 0.459 | 1.7 |
| 1db00b6 | draft_quality_review | many_relation_words | 0.067 | 0.060 | 0.080 | 0.235 | 0.131 | 0.156 | 2.9 |
| 1db00b6 | draft_quality_review | mixed_whitespace | 0.058 | 0.071 | 0.077 | 0.097 | 0.123 | 0.283 | 2.3 |
| 1db00b6 | draft_quality_review | no_ids | 0.058 | 0.059 | 0.065 | 0.082 | 0.119 | 0.139 | 1.5 |
| 1db00b6 | draft_quality_review | relation_chain | 0.096 | 0.067 | 0.114 | 0.191 | 0.231 | 0.427 | 1.8 |
| 1db00b6 | draft_quality_review | relation_words_in_one_token | 0.071 | 0.064 | 0.075 | 0.076 | 0.118 | 0.159 | 1.6 |
| 1db00b6 | draft_quality_review | ru_en_operators | 0.083 | 0.072 | 0.123 | 0.145 | 0.267 | 0.332 | 1.8 |
| 1db00b6 | draft_quality_review | short_relations | 0.146 | 0.072 | 0.082 | 0.109 | 0.179 | 0.296 | 1.7 |
| 1db00b6 | draft_quality_review | source_words_before_a_chain | 0.065 | 0.143 | 0.187 | 0.211 | 0.183 | 0.307 | 2.2 |
| 1db00b6 | draft_quality_review | source_words_before_spaces | 0.106 | 0.100 | 0.093 | 0.089 | 0.114 | 0.184 | 1.6 |
| 1db00b6 | draft_quality_review | source_words_in_one_token | 0.082 | 0.057 | 0.080 | 0.114 | 0.145 | 0.142 | 1.4 |
| 1db00b6 | draft_quality_review | wikilinks | 0.068 | 0.082 | 0.061 | 0.083 | 0.104 | 0.126 | 1.4 |
| 1db00b6 | draft_quality_review | ws_after_relation_word | 0.070 | 0.080 | 0.063 | 0.077 | 0.091 | 0.113 | 1.2 |
| 1db00b6 | draft_quality_review | ws_between_ids | 0.112 | 0.081 | 0.076 | 0.140 | 0.215 | 0.176 | 1.8 |
| 1db00b6 | onboarding_upload | bracketed_relation_words | 0.056 | 0.058 | 0.085 | 0.065 | 0.106 | 0.218 | 2.1 |
| 1db00b6 | onboarding_upload | many_ids | 0.087 | 0.078 | 0.153 | 0.269 | 0.398 | 0.450 | 2.0 |
| 1db00b6 | onboarding_upload | many_relation_words | 0.079 | 0.093 | 0.114 | 0.090 | 0.101 | 0.181 | 1.8 |
| 1db00b6 | onboarding_upload | mixed_whitespace | 0.071 | 0.085 | 0.100 | 0.192 | 0.320 | 0.627 | 2.0 |
| 1db00b6 | onboarding_upload | no_ids | 0.058 | 0.060 | 0.054 | 0.063 | 0.062 | 0.114 | 1.8 |
| 1db00b6 | onboarding_upload | relation_chain | 0.082 | 0.074 | 0.108 | 0.197 | 0.217 | 0.380 | 1.8 |
| 1db00b6 | onboarding_upload | relation_words_in_one_token | 0.054 | 0.048 | 0.075 | 0.083 | 0.081 | 0.181 | 2.2 |
| 1db00b6 | onboarding_upload | ru_en_operators | 0.072 | 0.110 | 0.153 | 0.177 | 0.239 | 0.353 | 1.5 |
| 1db00b6 | onboarding_upload | short_relations | 0.089 | 0.082 | 0.078 | 0.126 | 0.195 | 0.372 | 1.9 |
| 1db00b6 | onboarding_upload | source_words_before_a_chain | 0.087 | 0.127 | 0.101 | 0.123 | 0.307 | 0.244 | 2.5 |
| 1db00b6 | onboarding_upload | source_words_before_spaces | 0.125 | 0.112 | 0.077 | 0.106 | 0.146 | 0.209 | 1.4 |
| 1db00b6 | onboarding_upload | source_words_in_one_token | 0.054 | 0.053 | 0.056 | 0.055 | 0.073 | 0.127 | 1.7 |
| 1db00b6 | onboarding_upload | wikilinks | 0.103 | 0.114 | 0.134 | 0.191 | 0.329 | 0.672 | 2.0 |
| 1db00b6 | onboarding_upload | ws_after_relation_word | 0.069 | 0.067 | 0.048 | 0.082 | 0.143 | 0.151 | 1.7 |
| 1db00b6 | onboarding_upload | ws_between_ids | 0.096 | 0.097 | 0.183 | 0.250 | 0.489 | 1.556 | 3.2 |
| 1db00b6 | onboarding_zip | bracketed_relation_words | 0.089 | 0.059 | 0.079 | 0.138 | 0.130 | 0.232 | 1.8 |
| 1db00b6 | onboarding_zip | many_ids | 0.082 | 0.100 | 0.095 | 0.270 | 0.308 | 0.351 | 2.8 |
| 1db00b6 | onboarding_zip | many_relation_words | 0.043 | 0.064 | 0.060 | 0.070 | 0.068 | 0.152 | 2.2 |
| 1db00b6 | onboarding_zip | mixed_whitespace | 0.077 | 0.072 | 0.099 | 0.200 | 0.462 | 0.708 | 2.3 |
| 1db00b6 | onboarding_zip | no_ids | 0.059 | 0.066 | 0.132 | 0.047 | 0.073 | 0.107 | 2.0 |
| 1db00b6 | onboarding_zip | relation_chain | 0.081 | 0.076 | 0.085 | 0.168 | 0.140 | 0.258 | 2.0 |
| 1db00b6 | onboarding_zip | relation_words_in_one_token | 0.109 | 0.068 | 0.083 | 0.081 | 0.083 | 0.205 | 2.5 |
| 1db00b6 | onboarding_zip | ru_en_operators | 0.075 | 0.087 | 0.095 | 0.123 | 0.216 | 0.383 | 1.8 |
| 1db00b6 | onboarding_zip | short_relations | 0.083 | 0.089 | 0.180 | 0.145 | 0.234 | 0.322 | 2.0 |
| 1db00b6 | onboarding_zip | source_words_before_a_chain | 0.097 | 0.118 | 0.095 | 0.118 | 0.247 | 0.239 | 2.1 |
| 1db00b6 | onboarding_zip | source_words_before_spaces | 0.094 | 0.139 | 0.077 | 0.117 | 0.115 | 0.187 | 1.6 |
| 1db00b6 | onboarding_zip | source_words_in_one_token | 0.048 | 0.065 | 0.049 | 0.055 | 0.087 | 0.180 | 2.1 |
| 1db00b6 | onboarding_zip | wikilinks | 0.096 | 0.082 | 0.124 | 0.396 | 0.441 | 0.769 | 3.2 |
| 1db00b6 | onboarding_zip | ws_after_relation_word | 0.068 | 0.049 | 0.065 | 0.071 | 0.101 | 0.126 | 1.4 |
| 1db00b6 | onboarding_zip | ws_between_ids | 0.136 | 0.142 | 0.267 | 0.418 | 0.658 | 1.206 | 1.9 |

## `343a881` — аудированный код (10–160 КБ, серия останавливается после запроса дольше 20 с)

Время тяжёлого запроса `t_s`, медиана, с:

| tree | consumer / route | shape | 10 KB | 20 KB | 40 KB | 80 KB | 160 KB | max ×2 growth |
|---|---|---|---|---|---|---|---|---|
| 343a881 | draft_quality_review | bracketed_relation_words | 0.179 | 0.254 | 0.772 | 2.199 | 6.958 | 3.2 |
| 343a881 | draft_quality_review | many_ids | 0.212 | 0.176 | 0.454 | 1.012 | 3.969 | 3.9 |
| 343a881 | draft_quality_review | many_relation_words | 0.091 | 0.145 | 0.355 | 1.438 | 5.073 | 4.1 |
| 343a881 | draft_quality_review | mixed_whitespace | 0.187 | 0.145 | 0.190 | 0.164 | 0.235 | 1.4 |
| 343a881 | draft_quality_review | no_ids | 0.071 | 0.077 | 0.080 | 0.127 | 0.125 | 1.6 |
| 343a881 | draft_quality_review | relation_chain | 0.082 | 0.092 | 0.158 | 0.357 | 1.284 | 3.6 |
| 343a881 | draft_quality_review | relation_words_in_one_token | 0.182 | 0.254 | 0.720 | 2.873 | 6.986 | 4.0 |
| 343a881 | draft_quality_review | ru_en_operators | 0.086 | 0.163 | 0.181 | 0.211 | 0.440 | 2.1 |
| 343a881 | draft_quality_review | short_relations | 0.086 | 0.083 | 0.093 | 0.127 | 0.175 | 1.4 |
| 343a881 | draft_quality_review | source_words_before_a_chain | 0.160 | 0.258 | 0.531 | 1.752 | 7.229 | 4.1 |
| 343a881 | draft_quality_review | source_words_before_spaces | 0.138 | 0.155 | 0.236 | 0.308 | 0.904 | 2.9 |
| 343a881 | draft_quality_review | source_words_in_one_token | 0.178 | 0.237 | 0.531 | 1.468 | 5.369 | 3.7 |
| 343a881 | draft_quality_review | wikilinks | 0.072 | 0.085 | 0.084 | 0.098 | 0.125 | 1.3 |
| 343a881 | draft_quality_review | ws_after_relation_word | 0.108 | 0.107 | 0.118 | 0.138 | 0.185 | 1.3 |
| 343a881 | draft_quality_review | ws_between_ids | 0.095 | 0.138 | 0.123 | 0.138 | 0.158 | 1.5 |
| 343a881 | onboarding_upload | bracketed_relation_words | 0.254 | 0.242 | 0.247 | 0.315 | 0.465 | 1.5 |
| 343a881 | onboarding_upload | many_ids | 0.182 | 0.199 | 0.291 | 0.277 | 1.026 | 3.7 |
| 343a881 | onboarding_upload | many_relation_words | 0.086 | 0.094 | 0.119 | 0.126 | 0.164 | 1.3 |
| 343a881 | onboarding_upload | mixed_whitespace | 0.192 | 0.233 | 0.326 | 0.430 | 0.694 | 1.6 |
| 343a881 | onboarding_upload | no_ids | 0.097 | 0.105 | 0.133 | 0.133 | 0.177 | 1.3 |
| 343a881 | onboarding_upload | relation_chain | 0.101 | 0.115 | 0.126 | 0.203 | 0.290 | 1.6 |
| 343a881 | onboarding_upload | relation_words_in_one_token | 0.262 | 0.234 | 0.229 | 0.314 | 0.517 | 1.6 |
| 343a881 | onboarding_upload | ru_en_operators | 0.185 | 0.134 | 0.199 | 0.256 | 0.453 | 1.8 |
| 343a881 | onboarding_upload | short_relations | 0.121 | 0.124 | 0.159 | 0.201 | 0.317 | 1.6 |
| 343a881 | onboarding_upload | source_words_before_a_chain | 0.186 | 0.197 | 0.241 | 0.279 | 0.401 | 1.4 |
| 343a881 | onboarding_upload | source_words_before_spaces | 0.213 | 0.215 | 0.261 | 0.278 | 0.409 | 1.5 |
| 343a881 | onboarding_upload | source_words_in_one_token | 0.184 | 0.200 | 0.231 | 0.325 | 0.403 | 1.4 |
| 343a881 | onboarding_upload | wikilinks | 0.138 | 0.161 | 0.189 | 0.255 | 0.564 | 2.2 |
| 343a881 | onboarding_upload | ws_after_relation_word | 0.132 | 0.177 | 0.201 | 0.217 | 0.330 | 1.5 |
| 343a881 | onboarding_upload | ws_between_ids | 1.931 | 5.732 | 18.514 | 77.241 | — | 4.2 |
| 343a881 | onboarding_zip | bracketed_relation_words | 0.229 | 0.269 | 0.299 | 0.349 | 0.435 | 1.2 |
| 343a881 | onboarding_zip | many_ids | 0.135 | 0.109 | 0.138 | 0.224 | 0.613 | 2.7 |
| 343a881 | onboarding_zip | many_relation_words | 0.092 | 0.092 | 0.104 | 0.118 | 0.161 | 1.4 |
| 343a881 | onboarding_zip | mixed_whitespace | 0.193 | 0.220 | 0.288 | 0.435 | 0.627 | 1.5 |
| 343a881 | onboarding_zip | no_ids | 0.234 | 0.197 | 0.168 | 0.280 | 0.256 | 1.7 |
| 343a881 | onboarding_zip | relation_chain | 0.102 | 0.108 | 0.193 | 0.237 | 0.521 | 2.2 |
| 343a881 | onboarding_zip | relation_words_in_one_token | 0.210 | 0.219 | 0.227 | 0.303 | 0.483 | 1.6 |
| 343a881 | onboarding_zip | ru_en_operators | 0.113 | 0.134 | 0.183 | 0.284 | 0.445 | 1.6 |
| 343a881 | onboarding_zip | short_relations | 0.117 | 0.129 | 0.171 | 0.232 | 0.445 | 1.9 |
| 343a881 | onboarding_zip | source_words_before_a_chain | 0.182 | 0.201 | 0.228 | 0.308 | 0.402 | 1.4 |
| 343a881 | onboarding_zip | source_words_before_spaces | 0.297 | 0.256 | 0.223 | 0.271 | 0.336 | 1.2 |
| 343a881 | onboarding_zip | source_words_in_one_token | 0.252 | 0.250 | 0.282 | 0.252 | 0.331 | 1.3 |
| 343a881 | onboarding_zip | wikilinks | 0.116 | 0.150 | 0.182 | 0.276 | 0.395 | 1.5 |
| 343a881 | onboarding_zip | ws_after_relation_word | 0.149 | 0.165 | 0.230 | 0.208 | 0.209 | 1.4 |
| 343a881 | onboarding_zip | ws_between_ids | 1.245 | 4.451 | 18.635 | 108.102 | — | 5.8 |

Худшая задержка соседа `neighbour_max_s`, медиана по повторам, с:

| tree | consumer / route | shape | 10 KB | 20 KB | 40 KB | 80 KB | 160 KB | max ×2 growth |
|---|---|---|---|---|---|---|---|---|
| 343a881 | draft_quality_review | bracketed_relation_words | 0.151 | 0.196 | 0.151 | 0.277 | 0.422 | 1.8 |
| 343a881 | draft_quality_review | many_ids | 0.183 | 0.165 | 0.260 | 0.312 | 2.365 | 7.6 |
| 343a881 | draft_quality_review | many_relation_words | 0.076 | 0.132 | 0.279 | 0.329 | 2.808 | 8.5 |
| 343a881 | draft_quality_review | mixed_whitespace | 0.147 | 0.132 | 0.165 | 0.115 | 0.204 | 1.8 |
| 343a881 | draft_quality_review | no_ids | 0.055 | 0.065 | 0.066 | 0.112 | 0.110 | 1.7 |
| 343a881 | draft_quality_review | relation_chain | 0.073 | 0.079 | 0.131 | 0.290 | 0.313 | 2.2 |
| 343a881 | draft_quality_review | relation_words_in_one_token | 0.167 | 0.243 | 0.168 | 0.192 | 1.661 | 8.7 |
| 343a881 | draft_quality_review | ru_en_operators | 0.074 | 0.143 | 0.173 | 0.192 | 0.239 | 1.9 |
| 343a881 | draft_quality_review | short_relations | 0.070 | 0.078 | 0.073 | 0.123 | 0.161 | 1.7 |
| 343a881 | draft_quality_review | source_words_before_a_chain | 0.126 | 0.226 | 0.276 | 0.287 | 2.078 | 7.2 |
| 343a881 | draft_quality_review | source_words_before_spaces | 0.122 | 0.142 | 0.198 | 0.255 | 0.325 | 1.4 |
| 343a881 | draft_quality_review | source_words_in_one_token | 0.147 | 0.205 | 0.278 | 0.304 | 1.422 | 4.7 |
| 343a881 | draft_quality_review | wikilinks | 0.066 | 0.079 | 0.074 | 0.093 | 0.100 | 1.3 |
| 343a881 | draft_quality_review | ws_after_relation_word | 0.086 | 0.086 | 0.095 | 0.086 | 0.160 | 1.9 |
| 343a881 | draft_quality_review | ws_between_ids | 0.081 | 0.125 | 0.116 | 0.108 | 0.150 | 1.5 |
| 343a881 | onboarding_upload | bracketed_relation_words | 0.131 | 0.134 | 0.127 | 0.141 | 0.162 | 1.1 |
| 343a881 | onboarding_upload | many_ids | 0.119 | 0.135 | 0.187 | 0.185 | 0.404 | 2.2 |
| 343a881 | onboarding_upload | many_relation_words | 0.046 | 0.044 | 0.059 | 0.050 | 0.060 | 1.3 |
| 343a881 | onboarding_upload | mixed_whitespace | 0.146 | 0.173 | 0.238 | 0.350 | 0.563 | 1.6 |
| 343a881 | onboarding_upload | no_ids | 0.048 | 0.058 | 0.056 | 0.057 | 0.079 | 1.4 |
| 343a881 | onboarding_upload | relation_chain | 0.054 | 0.055 | 0.069 | 0.119 | 0.157 | 1.7 |
| 343a881 | onboarding_upload | relation_words_in_one_token | 0.109 | 0.115 | 0.116 | 0.131 | 0.130 | 1.1 |
| 343a881 | onboarding_upload | ru_en_operators | 0.097 | 0.087 | 0.107 | 0.165 | 0.268 | 1.6 |
| 343a881 | onboarding_upload | short_relations | 0.061 | 0.065 | 0.091 | 0.115 | 0.193 | 1.7 |
| 343a881 | onboarding_upload | source_words_before_a_chain | 0.104 | 0.112 | 0.136 | 0.145 | 0.197 | 1.4 |
| 343a881 | onboarding_upload | source_words_before_spaces | 0.111 | 0.119 | 0.130 | 0.149 | 0.161 | 1.1 |
| 343a881 | onboarding_upload | source_words_in_one_token | 0.099 | 0.112 | 0.122 | 0.140 | 0.156 | 1.1 |
| 343a881 | onboarding_upload | wikilinks | 0.079 | 0.109 | 0.149 | 0.202 | 0.446 | 2.2 |
| 343a881 | onboarding_upload | ws_after_relation_word | 0.107 | 0.131 | 0.138 | 0.132 | 0.209 | 1.6 |
| 343a881 | onboarding_upload | ws_between_ids | 1.897 | 5.717 | 18.479 | 77.223 | — | 4.2 |
| 343a881 | onboarding_zip | bracketed_relation_words | 0.128 | 0.077 | 0.091 | 0.107 | 0.172 | 1.6 |
| 343a881 | onboarding_zip | many_ids | 0.082 | 0.057 | 0.078 | 0.130 | 0.399 | 3.1 |
| 343a881 | onboarding_zip | many_relation_words | 0.046 | 0.046 | 0.045 | 0.048 | 0.065 | 1.4 |
| 343a881 | onboarding_zip | mixed_whitespace | 0.139 | 0.157 | 0.225 | 0.321 | 0.461 | 1.4 |
| 343a881 | onboarding_zip | no_ids | 0.133 | 0.120 | 0.082 | 0.134 | 0.117 | 1.6 |
| 343a881 | onboarding_zip | relation_chain | 0.057 | 0.057 | 0.106 | 0.129 | 0.357 | 2.8 |
| 343a881 | onboarding_zip | relation_words_in_one_token | 0.119 | 0.104 | 0.114 | 0.129 | 0.161 | 1.2 |
| 343a881 | onboarding_zip | ru_en_operators | 0.072 | 0.081 | 0.118 | 0.162 | 0.237 | 1.5 |
| 343a881 | onboarding_zip | short_relations | 0.063 | 0.073 | 0.086 | 0.141 | 0.292 | 2.1 |
| 343a881 | onboarding_zip | source_words_before_a_chain | 0.104 | 0.107 | 0.122 | 0.183 | 0.209 | 1.5 |
| 343a881 | onboarding_zip | source_words_before_spaces | 0.138 | 0.122 | 0.118 | 0.139 | 0.144 | 1.2 |
| 343a881 | onboarding_zip | source_words_in_one_token | 0.131 | 0.136 | 0.140 | 0.114 | 0.133 | 1.2 |
| 343a881 | onboarding_zip | wikilinks | 0.077 | 0.104 | 0.122 | 0.213 | 0.326 | 1.7 |
| 343a881 | onboarding_zip | ws_after_relation_word | 0.137 | 0.128 | 0.166 | 0.138 | 0.157 | 1.3 |
| 343a881 | onboarding_zip | ws_between_ids | 1.227 | 4.432 | 18.616 | 108.073 | — | 5.8 |
