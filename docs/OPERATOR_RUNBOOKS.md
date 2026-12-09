---
type: runbook
status: current
milestones: [M5.6.2, M11, M14]
components: [knowledge, deploy, tracker-sync]
tags: [operator, index-rollback]
---

# Operator runbooks

Short procedures for the people who run an SKH instance. Commands assume the repository root and a
stack at `$SKH` (e.g. `http://127.0.0.1:8000` locally, the UI port on a compose stack). On the demo
stacks the API needs no login; on a corporate stack use your session.

## 1. Add a document and check that the index found it

1. Put the Markdown file into the knowledge root (corporate: merge an MR into the GitLab knowledge
   repository; demo: `fixtures/knowledge/…` then `make mock-kb-sync`).
2. Sync: `curl -s -X POST "$SKH/api/index/sync" | jq '.last_sync'` — the id must be in `added`, not in
   `rejected` (if rejected, `code` says why: `duplicate_id`, `outside_root`, a schema error such as a
   missing required field, …).
3. Find it: `curl -s "$SKH/api/search?q=<a word from its title>" | jq '.items[].id'` and open
   `/documents/<id>` in the UI.
4. Graph: `curl -s "$SKH/api/graph/nodes/doc:<id>/neighbors" | jq '.edges[] | {type, source, target, origin}'`.

## 2. Update a document with a version and links

1. Edit the content, bump `version` (MINOR: clarification, MAJOR: changed rule), keep `id`.
2. Changed relations go into `relations:` / `related_ids`; a replacement is `status: deprecated` on the
   old document plus `supersedes:` on the new one.
3. Sync (as above): the id is in `updated` (or `renamed` if only the path changed).
4. Negative check: search the old value — the document must not come back for it; ask the assistant —
   the citation shows the new revision.

## 3. Add a template and check the UI

1. New file `backend/app/document_templates/<id>.md` (frontmatter `template_id`, `title`, `doc_type`,
   `id_prefix`, `version: 1`; body = the `##` sections).
   For a new version of an existing template, first copy the current file to `history/<id>.v<N>.md`.
2. Restart the backend or sync; `curl -s "$SKH/api/authoring/templates" | jq '.[] | {id, version}'`.
3. UI: «Создать документ» lists the template; an old draft created from the previous version shows a
   notice and keeps its version.

## 4. Which instructions produced an answer

Every answer carries `instructions_version`, `index_generation` and `retrieval_trace_id`.

```bash
curl -s "$SKH/api/assistant/instructions" | jq           # current files, versions, fallback flag
curl -s "$SKH/api/index/status" | jq '{generation, search_dictionary, template_registry}'
```

A version starting with `fallback-` means a runtime instruction file was missing or invalid and the
built-in safe policy was used — fix the file (see `docs/ASSISTANT_INSTRUCTIONS.md`) and restart.
`GET /api/graph/query/<retrieval_trace_id>` shows the sources that answer used.

## 5. Run the evaluation and roll back a bad index generation

```bash
make mock-kb-validate     # structure of the synthetic base
make knowledge-eval       # 216 deterministic cases → reports/knowledge-eval/after.json, after_failures.md
```

`make knowledge-eval` exits non-zero when any case does not pass (fail, error or unsupported). The reports are
written first in either case. The current known failures and their causes are listed in
`reports/knowledge-eval/failures.md`.

The index is derived data — a "bad generation" is fixed by fixing its input, never by editing SQLite:

- **A bad document change** (wrong values, broken links): revert it in the source (GitLab revert MR;
  demo: `git checkout` the file or `make mock-kb-sync`), then `POST /api/index/sync`. The new generation
  has the previous checksum again.
- **A failed sync** (invalid file, error while applying): nothing to do — the transaction is rolled
  back and the previous generation keeps serving; the bad file is listed in `rejected` and in
  `GET /api/knowledge/issues`.
- **A suspected corrupt index**: `POST /api/index/sync?rebuild=true` rebuilds it from the snapshot;
  the checksum must equal the one before.
- **External evidence gone stale**: `DELETE /api/discovery` purges discovery memory and the page cache.

## 6. Import a Markdown file without metadata (M5.6.3)

1. UI «Импорт» (or `POST /api/documents/import/preview {"content": "…"}`): check the generated ID, the
   suggested template and its reasons, fill the owner; suggested tags/related are kept only if you keep them.
2. «Создать черновик» → a draft (origin `import`) → usual review and merge. Files already lying in the
   knowledge root without YAML are listed by `GET /api/documents/import/staging`; they are not searchable or
   cited until a reviewed document replaces them.

## 7. Repair broken links

`GET /api/links/diagnostics` lists unresolved WikiLinks: `missing` (target deleted or not visible),
`title_link` / `ambiguous_title` (written by title, with candidates). Fix through a change proposal: replace
with `[[ID|название]]` chosen from the candidates; never point a link at a lookalike document.

## 8. External task-tracker sync (M11-A, FAKE_ONLY)

Only the synthetic trackers exist («Тестовый трекер A/B»). No real tracker is connected; the questions for a real
one are in `docs/M11_SBERTRACK_DISCOVERY.md`. Architecture: `docs/M11_TRACKER_SYNC_ARCHITECTURE.md`.

**Enable locally (synthetic only).** `TRACKER_SYNC=fake` (optionally `TRACKER_SYNC_INTERVAL_SECONDS=0` for manual
ticks). The application refuses to start with `TRACKER_SYNC=fake` and `WORK_PUBLIC_EXPOSURE=true`: never enable it on
the public demo stand. With `TRACKER_SYNC=disabled` (default) every stand runs exactly as before.

**Connect a project** (project page → «Внешний трекер», operator only): choose test tracker A or B → space, unit type,
direction → «Использовать синтетический профиль» → read the report (errors block approval; lossiness and warnings are
facts to accept) → approve → «Предпросмотр первой синхронизации» → tick ONLY the rows to export or import (nothing is
pre-selected; demo tasks are flagged; a same-title row is a hint, link records only by explicit id pairs) → confirm.
Nothing is copied before the confirmation.

**Daily work.** «Синхронизировать сейчас» runs one tick. Everything that needs a person is in «Конфликты»:
- *Изменено с обеих сторон* — «Оставить значение SKH» / «Взять значение трекера» / «Оставить как есть». Both values stay
  until you decide; nothing is resolved by time.
- *Неизвестен результат создания* — find the task in the tracker and «Связать с задачей трекера…» (by its id), or
  «Подтвердить: не создано» only when you are sure it does not exist (a new create follows). While such a create is
  open, unknown tracker tasks are not imported (they could be the same task).
- *Схема трекера изменилась* — the binding is paused; prepare a new profile for the new schema, approve it, the queue
  resumes. Nothing is applied with the old mapping.
- *Нужно сопоставление / Потеря при преобразовании / Не проходит проверку / Переход запрещён процессом трекера* —
  fix the cause (profile, task text, the step in the tracker), then «Повторить».
- *Задача пропала в трекере / Перенесена / Задача SKH в архиве* — nothing is deleted or archived automatically;
  «Отвязать» or «Оставить как есть».

**Groups.** An AI plan, a Gantt apply, an M7 change-set and the first export are checked AS A WHOLE before anything is
sent: if one task fails (too long a title, a status the tracker's process cannot reach, an open conflict…), nothing of
the group goes out and the binding card says «задержана проверкой группы». Fix that task (or «Повторить» its conflict)
and the whole group is checked again. A network failure while a passed group is being sent can leave it partial —
the card shows «отправлено N из M» and the rest follows on the next ticks; there is no transaction across tasks.

**Since M11-A4 Tracker Sync is an optional module** (`docs/OPTIONAL_MODULES.md`): the package `skh-tracker-sync`
may be absent (core only), installed but disabled, or enabled. Its tables are created only when it is ENABLED (or the
historical v5 of M11-A is adopted without DDL); uninstalling or disabling it never drops them.

**Rollback.** (1) Functional: `TRACKER_SYNC=disabled` and restart — no observer, no worker, the tables stay unused.
(2) To a version WITHOUT M11 (`1780a5c`): stop the backend, `python -m app.tools.work_db downgrade-tracker --yes`
(backs up first, says what it drops, drops ONLY the Tracker Sync tables and their schema records, returns the file to
core v4); not needed for a file that never had the module enabled. (3) To the M11-A version (`4996ef6`…`fc0a710`): a
file that already records v5 opens as it is; a file whose tables the module created needs
`python -m app.tools.work_db mark-legacy-v5 --yes` first (records the historical v5, no DDL). (4) The synthetic
trackers' own state is in `TRACKER_FAKE_STATE_DIR` (one JSON file per connection) and can simply be deleted.
Verified on disposable copies with the real previous revisions: `reports/m11-optional-extension/rollback_check.py`.
If the M11-A tool dropped the tables of a file the newer version had already used, the module's own history stays
behind: the enabled module then refuses to start (the core still works with `TRACKER_SYNC=disabled`); stop the backend
and run `python -m app.tools.work_db forget-module tracker_sync --yes` (refuses while any of its tables exists).

**Note for a stand rollback.** A stand that ran M11-A (v5 recorded) or had the module enabled needs step (2) before a
rollback to a pre-M11 version that keeps the data volume (`deploy/claude-test/rollback.sh`), or the previous version
refuses the newer schema at start. Never run these tools on the live demo without the owner's decision.


## 9. M14 graph answers and evidence: enable, check, roll back

Off by default; not on the demo stand yet — enabling it there is a separate owner decision. Behaviour:
`docs/M14_GRAPH_EVIDENCE.md`; the Semantic Profiles experiment: `docs/M14_SEMANTIC_PROFILES.md`.

**Enable.** In the stand's environment file set `M13_ORCHESTRATION_ENABLED=true` and `M14_GRAPH_EVIDENCE_ENABLED=true`
(compose passes both), then recreate the backend only (`deploy/claude-test/stack.sh up -d backend` on the personal
stand). No migration, no new table, no new service; the AI worker concurrency stays 1. Leave
`M14_SEMANTIC_PROFILES_ENABLED=false` unless the owner asks to demonstrate the experiment.

**Check** (synthetic base, a reader who sees approved documents only):
1. «Объяснить связи» → «Кто отправляет данные в Data Catalog?» — the «Связи» section shows edges «читает из» /
   «записывает в» with «подтверждена: объявлена в утверждённом документе» and the declaring document; «Потоки данных»
   lists ARIS → integration → Data Catalog and CATIA → integration → Data Catalog.
2. A made-up code («Перечисли все связи сущности SYS-NOPE в графе сущностей») — the answer names SYS-NOPE as not
   found, shows no links and cites no look-alike document.
3. `GET /api/health` answers in under 2 s while a workflow runs.
4. With the flag back off the same question gives the M13.1 answer (document links only).

**Roll back.** `M14_GRAPH_EVIDENCE_ENABLED=false` and recreate the backend: the assistant is M13.1 again. The defect
fixes that are not behind the flag (PRE-05 withheld results, PRE-08…PRE-12, AUD-03) stay — they store no new data, so
rolling the code back to the previous `main` SHA needs no data step either.
