# Доказательства независимого аудита M14 (`b16b88b`)

Материалы к [`../M14_INDEPENDENT_AUDIT.md`](../M14_INDEPENDENT_AUDIT.md) и [`../M14_AUDIT_DEFECTS.md`](../M14_AUDIT_DEFECTS.md).
Это снимок: файлы не переписываются. Данные только синтетические, провайдер — mock или scripted-подмены из тестов
разработчика.

## Обозначения в путях

Локальные пути в скриптах и выводах заменены метками:

| Метка | Что это |
|---|---|
| `<audit-tree>` | Worktree на `b16b88b` (detached), окружение `make setup` (`.venv`, `node_modules`) |
| `<base-tree>` | Worktree на `d190988` (detached); Python берётся из `<audit-tree>/.venv` |
| `<audit-evidence>` | Рабочая папка аудита; при воспроизведении — эта папка `evidence/`. Корпуса, состояние и временные файлы пробы создают в ней, а в репозиторий они не входили |
| `<home>`, `<user>`, `<tmp>`, `<python>` | Домашний каталог, имя пользователя, системный tmp и путь к интерпретатору |

Сжаты gzip: `eval/raw/*.jsonl.gz` и `graph/p14_*.json.gz`. Не сохранялись: сгенерированные корпуса (они воспроизводятся
генераторами), состояние стека, `__pycache__`, `.pstats` — текстовые профили лежат рядом.

## Как воспроизвести

Все команды выполняются из `backend` нужного дерева и ничего не пишут в отслеживаемые файлы:

```sh
cd <audit-tree>/backend
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. ../.venv/bin/python <evidence>/<направление>/<проба>.py [аргументы]
```

Для базы — то же из `<base-tree>/backend`, с интерпретатором `<audit-tree>/.venv/bin/python`.

| Направление | Запуск |
|---|---|
| Оценка | `eval/probes/run_all.sh` прогоняет все негативные примеры (общий мини-корпус `eval/probes/mini.py`) |
| Безопасность | `security/run.sh audit\|base <проба> [аргументы pytest]` (pytest в отдельной `--rootdir`) |
| Граф | `cd <tree>/backend && PYTHONPATH=. python graph/pNN_*.py`; для базы — ключ `--off` там, где он есть; общий модуль `graph/probe_lib.py` |
| Evidence reasoning | `evidence/probes/pN_*.py`; p3, p4 и p6 принимают каталог прогона p3 (`evidence/run_p3`, `core/rerun_p3`); p8 — из `<base-tree>` |
| Производительность | `perf/probes/make_corpora.py <вид> <N>` → `perf/probes/uv_harness.py --tree audit\|base --port <свободный 18100–18199> --corpus … --flags '{…}' --question … --skill … --levels 1,2,4`; окружение — allowlist (`perf/probes/common.py`) |
| Тесты | мутанты: `tests/mutants/run_mutants*.py` (только в одноразовой копии дерева); пробы пробелов: `tests/probes/`; E2E-стек: `tests/e2e-stack.sh` + `tests/pw/*.cjs` (порты 18200/18201) |

## Карта: дефект → доказательство

| Дефект | Проба | Вывод |
|---|---|---|
| SEC-01 | `security/probes/test_sec01_toolloop_fact_history.py`, `test_sec01b_entity_fact_history.py` | `security/out/sec01_audit.txt`, `sec01_base.txt`, `sec01b_audit.txt`; повтор ведущего — `core/rerun_sec01_{audit,base}.txt` |
| SEC-02 | `security/probes/test_sec07_ai_proposal_on_withheld_draft.py` | `security/out/sec07_audit.txt`, `sec07b_audit.txt`; `core/rerun_sec07_{audit,base}.txt` |
| SEC-03 | `security/probes/test_sec02_t33_two_worlds.py` | `security/out/sec02_audit.txt` |
| GR-05 (= SEC-04) | `security/probes/test_sec04_docgraph_status_ends.py`; `graph/p05_doc_status_admission.py`, `p06_fixture_nc08_and_flow_mix.py` | `security/out/sec04_audit.txt`; `graph/out_p05*.txt`, `out_p06.txt`; `core/rerun_p06_fixture_nc08_and_flow_mix.out` |
| SEC-05 | `security/probes/test_sec08_graph_payload_unmasked.py` | `security/out/sec08_audit.txt` |
| SEC-06 | `security/probes/test_sec09_draft_alias_resolve.py` | `security/out/sec09_audit.txt` |
| Кэши (PASS) | `security/probes/test_sec05_cache_isolation.py`, `test_sec05b_profile_where.py` | `security/out/sec05_audit.txt`, `sec05b_audit.txt` |
| GR-01 | `graph/p02_specialist_chain.py` | `graph/out_p02.txt`; `core/rerun_p02_specialist_chain.out` |
| GR-02 | `graph/p03_mixed_paths.py` | `graph/out_p03.txt` |
| GR-03 | `graph/p04_recheck_partial_path.py` | `graph/out_p04.txt`, `out_p04_hide.txt` |
| GR-04 | `graph/p06_fixture_nc08_and_flow_mix.py`, `p11_doc_semantics.py` | `graph/out_p06.txt`, `out_p11.txt`; `core/rerun_p06_*.out` |
| GR-06 | `graph/p07_doc_path_drafts_included.py` | `graph/out_p07.txt`, `out_p07_base.txt`, `out_p07_off.txt` |
| GR-07 | `graph/p10_resolution.py` | `graph/out_p10.txt` |
| GR-08 | `graph/p11_doc_semantics.py` | `graph/out_p11.txt` |
| GR-09 | `graph/p15_stale_projection.py` | `graph/out_p15.txt` |
| GR-10 | `graph/p16_path_count_truncation.py` | `graph/out_p16.txt` |
| GR-11 | `graph/p17_misc_admission.py` | `graph/out_p17.txt` |
| GR-13 | `graph/p20_predicate_mixing.py` | `graph/out_p20.txt` |
| GR-14 | `graph/p21_text_fallback.py` | `graph/out_p21.txt` |
| GR-15 | `graph/p22_flow_cut.py` | `graph/out_p22.txt` |
| PF-01 (вкл. GR-12) | `perf/probes/make_corpora.py`, `uv_harness.py`, `graph_ops_probe.py`, `inproc_profile.py`; `graph/p08_work_bounds.py`, `p19_tool_event_loop.py` | `perf/results/uv_S4_hubmulti.jsonl`, `graph_ops_hub_multi.jsonl`, `graph_ops_hub_draft.jsonl`, `inproc_audit_hm16000.prof0.txt`; `graph/out_p08.txt`, `out_p19.txt`; `core/pf_rerun_warm32.jsonl` |
| PF-02 | `perf/probes/egraph_singleflight.py`, `uv_harness.py` (холодный) | `perf/results/uv_S5_cold.jsonl`, `egraph_singleflight_hm8k_c4.json`, `egraph_singleflight_hm16k_c4.json`; `core/pf_rerun.jsonl`, `pf_rerun.log` |
| PF-03 | `perf/probes/uv_harness.py`, `inproc_profile.py`, `verify_probe.py` | `perf/results/uv_S2_six.jsonl`, `uv_S3_graphlarge.jsonl`, `size_recheck_longline512.jsonl`, `inproc_audit_large.prof1.txt` |
| PF-04 | `perf/probes/uv_harness.py` (бюджет 1 с) | `perf/results/uv_S6_deadline.jsonl` |
| PF-05 | `perf/probes/cancel_probe.py` | `perf/results/cancel.jsonl` |
| PF-06 | `perf/probes/graph_ops_probe.py` (alias) | `perf/results/graph_ops_alias.jsonl` |
| PF-07 | `perf/probes/size_corpora.py`, `size_sweep.sh` | `perf/results/size_recheck_longline512.jsonl`, `size_sweep.jsonl`, `size_sweep_summary.txt` |
| PF-08 | — | `perf/results/profiles_probe.jsonl` |
| PF-10 | `perf/probes/hol_probe.py` | `perf/results/hol_probe.jsonl` |
| Single-flight графа документов, ряды 8–512 КБ (PASS) | `perf/probes/docgraph_singleflight.py`, `size_sweep.sh` | `perf/results/docgraph_singleflight.json`, `size_sweep_summary.txt` |
| ER-01 | `evidence/probes/p3_e2e.py`, `p2_map_frame.py`, `p8_base_r1.py` | `evidence/p3_summary.out`, `evidence/run_p3/p3_e2e.json`, `evidence/p2_map_frame.out`, `p8_base_r1.out`; `core/rerun_p3/p3_e2e.json`, `core/rerun_p3.out` |
| ER-02, ER-03, ER-04, SM-02, SM-04 | `evidence/probes/p3_e2e.py` | `evidence/p3_e2e.out` (R2–R7) |
| ER-05 | `evidence/probes/p5_t20_context.py` | `evidence/p5_t20_context.out` |
| ER-06, ER-10 | `evidence/probes/p1_claims.py` | `evidence/p1_claims.out` |
| ER-08 | `evidence/probes/p4_missing.py` | `evidence/p4_missing.out` |
| ER-11 | `evidence/probes/p7_scope_label.py` | `evidence/p7_scope_label.out` |
| ER-12, ER-13 | `evidence/probes/p2_map_frame.py` | `evidence/p2_map_frame.out` |
| SM-01 | `evidence/probes/p6_profile_actuality.py` | `evidence/p6_profile_actuality.out`; `core/rerun_p6.out` |
| EV-01…EV-17 | `eval/probes/pNN_*.py` (p01→EV-02, p02→EV-01, p03→EV-03, p04→EV-04, p05→EV-05, p06→EV-06, p07→EV-07, p08→EV-09, p09→EV-10, p10→EV-11, p13→EV-08/EV-15, p14→EV-14, p15→EV-16, p16→EV-17) | `eval/probes/pNN.out`, `run_all.out`; `core/eval_run_all_rerun.out` |
| Числа на реальных ответах | `eval/quant*.py`, `sample_unlisted.py`, `rescore_raw.py` | `eval/quant*.out` (abstention, aggregation, partial quotes, relations, link mix, hidden mentions), `sample_unlisted.out` |
| EV-12, воспроизводимость | `eval/p11_sha.py`, `diff_runs.py`, `diff_base_A.py` | `eval/p11_sha.out`, `diff_runs.out`, `diff_base_A.out`; повторный прогон — `eval/run/`, оценка base — `eval/base/` |
| EV-15 (= TS-03) | `eval/probes/p13_relation_correctness_scope.py`; `tests/probes/probe_scorer_hidden_doc_link.py` | `eval/probes/p13.out`; `tests/logs/probe_scorer_hidden_doc_link.log` |
| TS-01 | `tests/probes/test_probe_t33_docfacts.py`; мутант `tests/mutants/T33e-facts-lost-document-ignored.diff` | `tests/logs/probe_t33_docfacts.log`; `tests/mutants/T33e-*.log` |
| TS-02 | мутанты `tests/mutants/SC*.diff` | `tests/mutants/SC*.log`; `eval/pytest_scorer.out` |
| TS-04…TS-17 | мутанты `tests/mutants/*.diff`; `tests/probes/` | `tests/mutants/table.txt`, `run.log`, `run2.log`, `results*.json`; `tests/logs/probe_*.log` |
| TS-10, TS-13 (E2E) | `tests/e2e-stack.sh`, `tests/pw/m14_ui.cjs`, `pre05_ui.cjs` | `tests/e2e-out/` (ответы API, `shots/*.png`, `shots/ui_results.json`, `pre05_ui_results.json`), `tests/logs/e2e-*.log` |
| Карта T/E | — | `tests/MATRIX.md` |

## Проверки ведущего аудитора (`core/`)

| Файл | Что |
|---|---|
| `VERIFIED.md` | Журнал собственных воспроизведений |
| `make_check_b16b88b.log` | `make check` на объекте: EXIT 0; pytest 4082 passed / 6 skipped / 17 xfailed; vitest 1221 passed |
| `legacy/` | knowledge-eval на объекте и на base (210/216, те же 6 кейсов, одинаковые метрики), work-eval 17/17, discovery-eval |
| `ae-base-off/`, `ae-head-off/`, `ae-head-on/` | M13 assistant eval (mock): base, объект без M14 (110/110 строк = base), объект с M14 |
| `rerun_*`, `pf_rerun*` | Повторы ER-01/ER-02 (`rerun_p3`), SM-01 (`rerun_p6.out`), GR-01, GR-04, GR-05, SEC-01, SEC-02, PF-01, PF-02 |
| `eval_run_all_rerun.out` | Повтор всех негативных примеров scorer |
