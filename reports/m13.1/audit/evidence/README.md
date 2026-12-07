# Доказательства независимого аудита M13.1

Синтетические данные. Ни IP, ни хостов, ни паролей. Пути локальных деревьев заменены метками:
`main@1db00b6` — база (выпущенный M13), `m13.1@343a881(code 83ca477)` — проверяемое дерево.

| файл | что это | раздел отчёта |
|---|---|---|
| `make_check_343a881.tail.txt` | хвост `make check` (EXIT 0) | §5 |
| `e2e_desktop_83ca477.summary.txt` | строки тестов Playwright `desktop` без логов сервера: 81 passed, 6 skipped, EXIT 0 | §5.1 |
| `knowledge_eval_*_{failures.md,metrics.csv}` | knowledge eval на обоих деревьях (209/216 и 210/216) | §2.2, §5 |
| `assistant_eval_mock_*.md` | `assistant_eval --mode both`, mock, на обоих деревьях | §5 |
| `work_eval_83ca477.json` | work eval 17/17 | §5 |
| `pre03_c1_results.jsonl` | PRE-03: один тяжёлый запрос × 3 (импорт и check) и первый прогон c=4 | §3 |
| `pre03_c4_results.jsonl` | PRE-03: c=4 × 3, check | §3 |
| `aud01_onboarding_results.jsonl` | AUD-01: загрузка массового импорта и задержка соседа `/api/health` | §7.1 |
| `probes/` | пробы аудитора: `probe.py` (PRE-03), `probe_onboard.py` (AUD-01), `claims_cmp.py`/`m12_cmp.py` (AUD-02), `double_count.py` (AUD-03), `kqprov07.py`, временные тесты отзыва доступа (AUD-04) | §3–§7 |
| `reviewer_probes/` | пробы двух ревьюеров (R1/R2 и R3/R5/R6): гонки ключа, `perf_*` развёртки атрибуции | §4, §7 |

Пробы не являются продуктовым кодом и в `make check` не входят. Временные тесты (`test_zz_*`, `test_r12_*`)
запускались, будучи скопированными в `backend/tests/` проверяемого дерева, и затем удалялись.
