# R2 — Orchestration, evidence and lifecycle map (M14.0 Discovery & Baseline)

- **Code under study:** worktree `<worktree>`, branch `feature/m14-0-discovery` = `main` `5e96f7e`
  (application code identical to release `eb04832`; #45 is docs/tools only). Read-only; nothing was edited.
- **Package compared:** `M14_Graph_Intelligence_Package/01_MASTER_TASK.md` §3–§4, `02_ARCHITECTURE_CONTRACTS.md` §2, §4–§6,
  `03_AUDIT_PREVENTION.md` §1–§2.
- **Paths:** all code paths are relative to `backend/` unless they start with `frontend/`, `docs/` or `reports/`.
- **Labels:** **FACT** = read in code at the cited line (or reproduced with a local, offline Python probe — marked
  "probe"). **INFERENCE** = a conclusion drawn from facts and not executed end to end.
- **Probe:** run from `backend/` as `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. ../.venv/bin/python`, pure functions only,
  with no network, model or state.

---

## 0. Key findings (one screen)

1. **The assistant has no access to the M9 entity graph.** FACT: no module in `app/orchestration/`,
   `services/assistant_tools.py` or `services/assistant_loop.py` imports `entity_graph`. `explain_graph` and
   `graph_inspect` work only on the **document** graph: `services/graph.py`, which holds `RelationType` edges and
   WikiLinks, and `services/links.py`. The M9 predicates `reads_from`/`writes_to`/`exposes`
   (`domain/entities.py:38-43`) cannot be reached from the chat.
2. **The pinned snapshot is not fully pinned.** FACT: `ToolContext.pinned` is used for document lookup
   (`services/assistant_tools.py:265-267`). However, `graph_inspect` path and neighbours call `GraphService.graph(ctx.user)`
   (`assistant_tools.py:768`), and links call `LinkService.links(ctx.user, …)` (`assistant_tools.py:875`). Both take a
   **fresh** snapshot (`services/graph.py:437`, `services/links.py:163`). The FTS index is global
   (`services/knowledge.py:185-187`). The generation label is read from a process-wide counter, not from the
   snapshot (`knowledge.py:189-191`).
3. **Graph paths are undirected, limited to depth 4 and return one path.** FACT: `shortest_path(..., directed=False)`
   is the default (`services/graph.py:363-372`). The tool hard-codes `max_depth=4` (`assistant_tools.py:785-787`) while
   `PATH_DEPTH_MAX=6` (`graph.py:54`). The tool also ignores `direction` for `path`.
4. **No LLM chooses the graph traversal in M13.** FACT: `explain_graph` has `model_planning=False`
   (`orchestration/skills.py:134`). The graph step picks documents by ID, «@» or title match, then calls `links` for one
   document or `path` for two (`orchestration/specialists/graph.py:41-125`). The LLM picks graph tools only in the
   **old** tool loop (plain questions).
5. **The claim/evidence contract is frequency-only and one-to-one.** FACT: `ClaimInfo` covers one predicate
   (`frequency`, `orchestration/claims.py:43,101`) and has a single `evidence_id`, no id, no polarity/modality enums and
   no support or scope (`domain/workflow.py:107-123`). `EvidenceItem` has no actuality, offsets, hash or relation id
   (`workflow.py:86-104`). `LinkInfo` drops the edge id, revision and `declared_in`, although `GraphEdge` carries them
   (`graph.py:115-130`). M9 `EvidenceRef` already has offsets and a hash (`services/entity_graph.py:73-87`).
6. **There are unused hooks.** FACT: `StepOutput.claims/conflicts/inferences` are mapped in `_assemble`
   (`orchestration/engine.py:534-598`), but no specialist fills them. The `EvidenceKind` values `unknown`/`not_checked`/
   `conflict` and the `WorkflowState` values `model_unavailable`/`cancelled` are declared but never emitted.
7. **PRE-05 is wider than GET/list.** FACT: AI-proposal JSON is also returned without checking current visibility by
   `reject` (`services/ai_workflows.py:1135-1141`) and by the template open/settle paths (`ai_workflows.py:674-691`). The
   coauthor reuse paths re-read it too (`orchestration/specialists/coauthor.py:77,85,93`).
8. **History re-validation has holes for M13 answers.** FACT + INFERENCE: re-display withholds an answer only when a
   *cited / fact / chosen* document is hidden (`services/conversations.py:957-962`, `586-632`). Excluded-source titles and
   IDs and gap document IDs are baked into the `answer` text (`orchestration/compose.py:262,274-276`;
   `services/assistant.py:1292-1294`) and are not part of `evidence_of`. Stored `Citation.actuality` is never refreshed.
9. **Most M13 work runs on the event loop.** FACT: research sentence splitting, claims, verify, focus, compose and the
   markdown-it excerpt parse all run synchronously inside the async workflow. `asyncio.timeout` cannot interrupt them.

---

## 1. Request → answer: call and data map

### 1.1 Diagram

```text
HTTP POST /api/assistant/ask | /ask/stream        api/assistant.py:81-110 | 130-165
  └─ _plan()  (perm: ask_assistant; read_corporate; create_proposal for draft skills)   api/assistant.py:46-73
       └─ SkillService.plan()                                                          services/skills.py:206-307
            started = orchestrator.now()   ← M13.1 R2: 45 s deadline starts HERE        skills.py:215
            skill = SKILL_BY_ID[...]; _offered(): M13 skill exists only if orchestrator wired  skills.py:184-186,221-223
            M13: refuse attachments/selection/work_context (422 skill_input_unsupported) skills.py:233-243
            snapshot = orchestrator.timed_snapshot(user, started)  (504 workflow_timeout)  skills.py:264-265 → engine.py:116-129
            → AskPlan{skill, request, snapshot, documents(@ resolved in snapshot), started}  skills.py:107-139, 292-307
  └─ ConversationService.begin(turn)  (history, pending)                                 api/assistant.py:147
  └─ SkillService.run / run_stream                                                     skills.py:635-700
       ├─ runner "ask"  (plain question / default skill) ── OLD PATH ──────────────────────────────────────────┐
       │    AssistantService.ask / ask_stream                                         services/assistant.py:332-415
       │      _prepare_events: retrieval + rewrite + evidence gate + external + annotate_passages(actuality)
       │                                                                              assistant.py:637-982
       │      tool_mode? (tool loop wired ∧ provider.supports_tools ∧ default skill)  assistant.py:322-330
       │        yes → ToolLoop.run (LLM picks tools; SystemToolExecutor, UNPINNED snapshot per call)
       │              → _finish_tools → _validated_response                           assistant.py:439-571, 1139-1338
       │        no  → provider.answer/stream_answer → _finish → _validated_response → _record
       └─ runner "orchestrate" (explicit M13 skill_id) ── M13 PATH ──────────────────────────────────────────────┐
            WorkflowOrchestrator.run / run_stream                                     orchestration/engine.py:243-273
              Budget(limits, started_at=plan.started)                                 engine.py:257; limits.py:70-129
              _run():
                ToolContext(allowed_statuses, can_propose=False, allowed_tools=skill tools, pinned=snapshot)  engine.py:281-287
                generation = knowledge.generation_label(snapshot)  (global counter!)  engine.py:288; knowledge.py:189-191
                _plan(): model plan (plan_workflow) iff skill.model_planning ∧ provider.supports_workflow_planning
                         else default plan; validate_plan strict; 1 repair on invalid_json        engine.py:152-192; plan.py:69-91
                for level in levels(steps, max_parallel=2):                                       engine.py:329-353; plan.py:98-112
                    _run_level: TaskGroup under asyncio.timeout(budget.remaining())               engine.py:195-240
                       specialist(ctx, step) → StepOutput(candidates, links, gaps, facts, outline, …)
                         research | graph_analysis | knowledge_gaps | coauthor_outline          specialists/__init__.py:186-197
                         reads only via StepContext.call (executor, skill allowlist, shared budget)  specialists/__init__.py:128-159
                                 and StepContext.doc (pinned snapshot, eligible status)            specialists/__init__.py:161-166
                current = knowledge.snapshot(user) under asyncio.timeout(hard_remaining)          engine.py:358-373
                verify(candidates, pinned, current, allowed) → Verified(items, by_key, dropped, stale)  validator.py:42-91
                _assemble → WorkflowResult; _state; _compare(analyse claims/conflicts); _conflict_gaps  engine.py:391-395, 496-706
                question_focus + apply_focus (deterministic, removes only)                         engine.py:396-402; focus.py:96-267
                insufficient_evidence if verified but nothing focused                              engine.py:403-415
                _synthesize: AssistantService.ask(retrieval=False, context=verified sections) — ONE model call  engine.py:719-777
                uncovered() named-term "not found"                                                 engine.py:451-457; claims.py:217-240
                compose(result, snapshot=PINNED, synthesis, facts, excluded, unknowns, actuality=source_actuality)  engine.py:462-475; compose.py:94-338
                _proposal_ref (coauthor)                                                           engine.py:476, 629-641
              events: status, workflow_started, step_*, evidence_checked, workflow_completed, final  engine.py:290-492
  └─ ConversationService.finish(turn, response JSON as sent, evidence_of(...))       api/assistant.py:113-127; conversations.py:776-797
```

### 1.2 Component table

| # | Component | Where (file:line) | Role | Budget / limit | Notes |
|---|---|---|---|---|---|
| 1 | Routes `/ask`, `/ask/stream` | `api/assistant.py:81-110`, `130-165` | permission checks, history begin/finish, NDJSON | — | FACT: a client disconnect closes the chain through `aclosing` (`api/assistant.py:149-159`) |
| 2 | `_plan` (route helper) | `api/assistant.py:46-73` | `read_corporate`, work actions, `create_proposal` for `plan.creates_proposal` | — | FACT: coauthor (`access=draft`) → `create_proposal` (`skills.py:129-134`) |
| 3 | `SkillService.plan` | `services/skills.py:206-307` | input schema, snapshot, «@» documents | deadline starts at `skills.py:215` | FACT: M13 uses `timed_snapshot`; other skills use `knowledge.snapshot` (`skills.py:264-268`) |
| 4 | Flag gating | `container.py:658-683`; `skills.py:180-186`; `api/system.py:57,106` | orchestrator wired only if `m13_orchestration_enabled ∧ ¬instructions.fallback` | — | FACT: flag off → no M13 skills in the catalog → `422 skill_unknown` (`skills.py:221-223`) |
| 5 | Old path | `services/assistant.py:332-415` | plain grounded answer or tool loop | `ToolLoopLimits` (`services/assistant_loop.py:55-64`; `container.py:366-382`) | FACT: the tool-loop executor has no `pinned` → a fresh snapshot per call (`assistant_tools.py:266`; `assistant.py:444-448`) |
| 6 | `WorkflowOrchestrator` | `orchestration/engine.py:87-777` | plan → levels → verify → focus → synth → compose | `WorkflowLimits` (`limits.py:33-67`) | executor without `workflows`/`work` (`container.py:665-667`) → no `drafts_propose`/`work_inspect` |
| 7 | `timed_snapshot` | `engine.py:116-129` | snapshot inside the wall budget | `wall_seconds − elapsed` | 504 `workflow_timeout` |
| 8 | `budget_contract` | `engine.py:131-140` | published ceilings (skill descriptor) | max_steps 4, tools 10, model rounds 4, parallel 2, depth 1, 45 s | informational only (`skills.py:76-92`) |
| 9 | `_plan` | `engine.py:152-192` | model plan or default | each model call takes `budget.take_model_call()`; timeout `min(30 s, remaining/2)` (`engine.py:176`; `limits.py:22`) | refusal codes go to `trace.plan_rejected` |
| 10 | `_run_level` | `engine.py:195-240` | runs one level concurrently | `asyncio.timeout(budget.remaining())` | FACT: CPU-bound code inside a specialist is not interruptible (no await) |
| 11 | `_assemble` | `engine.py:512-627` | candidate keys → verified ids; scope | — | maps `StepOutput.claims/conflicts/links/inferences/outline` |
| 12 | `_synthesize` | `engine.py:719-777` | existing answer pipeline over verified sections | needs `remaining() ≥ 1 s` (`engine.py:75,728`); one model call; `SYNTHESIS_SECTION_CHARS=1200`, total ≤ `context_chars` 24 000 | FACT: passages are built from the **pinned** snapshot (`engine.py:734-758`) |
| 13 | `compose` | `orchestration/compose.py:94-338` | server-written answer, citations, warnings, confidence | — | FACT: actuality is attached per citation (`compose.py:90`) |
| 14 | Provider `claude_cli` | `adapters/ai/claude_cli.py:219-224`, `258-358` | `supports_tools`, `supports_workflow_planning`; `answer()` wraps `stream_answer()` | worker run timeout `self._timeout` (default 120 s, `claude_cli.py:230`), bounded from outside by `asyncio.timeout` | FACT: `answer()` → `stream_answer()` is the AUD-03 double count (`claude_cli.py:328-338`) |
| 15 | Worker | `claude_worker/runner.py:88,106,183-191`; `claude_worker/app.py:26-30,58-59,81-83` | `CLAUDE_WORKER_MAX_CONCURRENCY=1`, non-blocking `try_acquire` | no queue | FACT: busy → `ai_busy` line → `AIProviderError("ai_busy")` (`claude_cli.py:286-289`) → HTTP 429 (`adapters/ai/base.py:474-479`) |
| 16 | `offload.off_loop` | `services/offload.py:27-41` | 2-thread pool `skh-authoring` for author-route parsing | 2 workers | FACT: not used by the orchestration or assistant paths (`grep`: callers are only `template_apply`, `authoring`, `metadata`, `proposals`, `ai_workflows`) |

### 1.3 M13 flag gating and the old path

- FACT: `Settings.m13_orchestration_enabled=False`, `m13_orchestration_wall_seconds=45.0` (`config.py:176-177`). Under the
  built-in fallback policy the orchestrator is not wired, even with the flag on (`container.py:661`).
- FACT: with the flag off, `SkillService._orchestrator is None`, so `_offered()` hides M13 skills and `plan()` returns
  `422 skill_unknown` (`skills.py:184-186,221-223`). `GET /api/session` mirrors only the flag (`api/system.py:106`).
- FACT: plain questions never touch the orchestrator. `runner == "ask"` → `AssistantService.ask/ask_stream`
  (`skills.py:640-642,657-662`).

### 1.4 How the plan is chosen (LLM vs rules)

| Skill | `model_planning` | Default plan | Allowed tasks | Allowed tools | Where |
|---|---|---|---|---|---|
| `research_compare` | **True** | s1 research | research, graph_analysis, knowledge_gaps | knowledge_search, catalog_query, graph_inspect | `orchestration/skills.py:102-121` |
| `explain_graph` | False | s1 graph_analysis | graph_analysis, research | graph_inspect, knowledge_search, catalog_query | `skills.py:122-137` |
| `coauthor_outline` | False | s1 research → s2 coauthor_outline | research, coauthor_outline | templates_inspect, knowledge_search, catalog_query | `skills.py:138-155` |
| `gap_audit` | **True** | s1 research → s2 knowledge_gaps | research, knowledge_gaps, graph_analysis | knowledge_search, catalog_query, graph_inspect, templates_inspect | `skills.py:156-178` |

- FACT: the model plans only if `skill.model_planning and provider.supports_workflow_planning` (`engine.py:158`). `mock`
  has `supports_workflow_planning=False` (`adapters/ai/mock.py:177`). `claude_cli` and `internal_api` have True
  (`claude_cli.py:224`; `openai_compatible.py:426`).
- FACT: a model plan is strict data. `WorkflowPlanDraft` uses `extra="forbid"`, ≤ 8 raw steps, ≤ 4 after checking, and
  steps carry only id/task/goal/depends_on (`domain/workflow.py:45-63`; `plan.py:69-91`). The refusal codes are
  `too_large`, `invalid_json`, `invalid_schema`, `too_many_steps`, `duplicate_step`, `task_not_allowed`,
  `unknown_dependency` and `cycle` (`plan.py:36-91`). The engine adds `budget`, `timeout` and
  `model_unavailable:<code>` (`engine.py:172-190`).
- FACT: the **only** influence of the model on retrieval in M13 is the step `goal`. It is used as a second search query
  when it is not a substring of the question (`specialists/research.py:138-150`). Specialists never call the model,
  except the coauthor draft through `AiWorkflowService.propose` (`coauthor.py:104,202-210`).
- INFERENCE (G1-relevant): in M13, choosing a graph operation is entirely rule-based (IDs, «@», title match, and one vs
  two documents). The package's "graph traversal chosen by the meaning of the question" has no existing LLM hook in
  M13. The nearest hooks are `plan_workflow` (task choice only) and the old tool loop (free choice of `graph_inspect`
  operations).

### 1.5 Specialists (depth 1, shared budget)

| Specialist | File | Reads | Own caps | Budget use | Model? |
|---|---|---|---|---|---|
| `research` | `orchestration/specialists/research.py:136-201` | IDs named in the question; «@»; `knowledge_search` (question, model goal) | `MAX_DOCUMENTS=6`, `QUOTES_PER_DOCUMENT=2`, `MAX_EXPANSION_SUBJECTS=2` (`research.py:52-56`) | 1–2 searches + ≤ 2 expansion searches (`research.py:151-157,226-229`); `add_source` (≤ 12, `limits.py:119-126`) | no |
| `graph_analysis` (explain_graph) | `specialists/graph.py:84-150` | IDs, «@», else 1 search + title match (`graph.py:41-69`); `graph_inspect links(both, limit 12)` or `path` | `MAX_FOCUS=2`, `MAX_LINKS=12`, `SEARCH_LIMIT=6` (`graph.py:27-29`) | 1–2 calls | no |
| `knowledge_gaps` | `specialists/gaps.py` | prior candidates + named/@ documents; M12 `quality_review._sections/_broken` run inline (`gaps.py:31,91,123`) | `MAX_DOCUMENTS=4`, `MAX_GAPS_PER_DOCUMENT=3`, `MAX_DRAFTS=2` (`gaps.py:33-35`) | searches through ctx | no |
| `coauthor_outline` | `specialists/coauthor.py` | prior research; `AiWorkflowService.propose(pin_sources=True, request_key)` | draft timeout = remaining − margin (`coauthor.py:202-210`) | 1 model call (`take_model_call`) | **yes** (draft) |
| `not_available` | `specialists/__init__.py:181-183` | — | — | — | — |

- FACT: delegation depth 1 is structural. Specialists cannot spawn steps, because `StepContext` has no planner. The
  `max_depth` field is published only (`limits.py:18,39`).
- FACT: `Budget.take_call()` enforces the tool cap: `tool_calls ≥ max_tool_calls` or `remaining ≤ 0` → refused, counted
  in `ctx.refused`, and the step becomes `partial` (`limits.py:106-111`; `specialists/__init__.py:135-137`;
  `engine.py:234`).

### 1.6 Tool loop, executor allowlists, skill narrowing

- FACT: `READ_TOOLS` plus optional `work_inspect` and `drafts_propose` (if `can_propose ∧ workflows`) are intersected with
  `ctx.allowed_tools` when it is set (`assistant_tools.py:211-220`). A call outside the set fails `validate_call`
  (`specialists/__init__.py:132-134`; `domain/assistant_tools.py`).
- FACT: M13 narrowing happens in code only. `READ_ONLY_TOOLS = {catalog_query, knowledge_search, graph_inspect,
  templates_inspect}`, and a skill declaring anything else raises `ValueError` at import (`orchestration/skills.py:16,94-98`).
  The M13 executor is built **without** `workflows`/`work` (`container.py:665-667`), and M13 sets `can_propose=False`
  (`engine.py:284`).
- FACT: `GraphInspectArgs`: `operation ∈ {links, neighbours, path}`, `direction ∈ {out,in,both}`, `relations` ≤ 10 of
  `RelationType`, `depth` 1–2 and `limit` 1–50 (`domain/assistant_tools.py:112-125`).
- FACT: old tool loop limits are 4 rounds, 4 calls per round, 10 per answer, 10 s per call, 300 s budget, 4000 / 24 000
  characters and a duplicate-call refusal (`assistant_loop.py:55-64,158,189-292`).

### 1.7 Deadline (45 s monotonic), tool cap 10, limits.py

- FACT: `WorkflowLimits.from_settings` takes `min(12, ai_tools_max_calls_total[default 10, ≤ 24])`,
  `min(4, ai_tools_max_rounds)`, `min(24 000, transcript)` and `wall = min(m13_wall[45, ≤ 300], ai_tools_budget[300])`
  (`limits.py:46-54`; `config.py:165-177`). Defaults give 10 tool calls and 45 s.
- FACT: one deadline. `Budget.started = plan.started` (`limits.py:87-88`; `engine.py:257`; `skills.py:215`).
  `remaining()` stops `finalize_reserve = min(3 s, 10 %)` before the deadline; `hard_remaining()` runs to the deadline
  (`limits.py:25-30,98-104`). Tools use `min(10 s, remaining)` (`specialists/__init__.py:141`). Levels use
  `remaining` (`engine.py:222`). The re-check snapshot uses `hard_remaining` (`engine.py:362`). Synthesis uses
  `remaining` (`engine.py:728,761`).
- FACT: if the re-check snapshot misses the deadline, `verified = Verified(dropped=len(ordered))`, the state is
  `budget_exhausted` and no quote is shown (`engine.py:368-373`).
- INFERENCE: the synchronous work after the re-check — `verify`, `analyse`, `apply_focus`, `uncovered` and `compose`
  with its markdown-it excerpt parse — must fit inside the 3 s reserve, and nothing enforces it. The handoff reports
  overshoots of up to 14 ms (`reports/m13.1/FINAL_HANDOFF.md:223-229`). M14 adds edge verification and claim mapping
  here.

### 1.8 services/offload.py

FACT: a two-worker pool, used for pure functions on author routes; cancellation stops at the await while the thread
finishes; the GIL remains (`services/offload.py:1-41`). It is not used anywhere in the M13 path. Other pools exist:
`quality_review.py:74`, `impact.py:557` and `relationship_discovery/offload.py:20` have their own workers, and
`entity_graph.py:844` uses `asyncio.to_thread`, the default unbounded pool.

---

## 2. Evidence path

### 2.1 services/retrieval.py

- FACT: one pipeline: exact ID → exact title or alias → FTS AND, then OR at half weight → optional expansion over
  **declared, non-`references`** relations (≤ 3 seeds, ≤ 5 added) (`retrieval.py:1-11,40-42,177-323`).
  `passages()` calls `rank_documents(..., expand_graph=False)`, so the assistant search does **not** expand over graph
  edges (`retrieval.py:325-351`).
- FACT: hits come from the global SQLite FTS index (`self._search.search_documents/search_chunks`) and are filtered by
  `snapshot.get` (`retrieval.py:226-246`; `assistant_tools.py:624-630`). The index is synced from whichever snapshot was
  taken last (`knowledge.py:185-187`; `adapters/search/sqlite_fts.py:203-279`).
- FACT: `id_candidates` is a linear rewrite of an O(n²) regex (PRE-02) (`retrieval.py:26-36`).

### 2.2 specialists/research.py

- `research` (`research.py:136-201`). FACT: the order is IDs named in the question → «@» → `knowledge_search` hits
  (question[:300], plus the model goal) → per document `best_quotes(..., QUOTES_PER_DOCUMENT=2)` → `_expand_by_subject`.
  An unknown ID of the form `[A-Z]+-[A-Z]+-\d{3}` gives the text unknown "Документ … не найден…" (`research.py:141-143`).
  Visible-but-ineligible documents become `Excluded` (`research.py:167-185`).
- `best_quotes` (`research.py:113-133`). FACT: the score is stem overlap of sentence and heading with `question_terms`,
  +2 when the question asks for frequency (`FREQUENCY_CUES`, 12 words → 9 stems, probe) and `claims_of(sentence)` is
  non-empty. A named document always keeps its first sentence. Sentences come from `sentences()`, which runs
  `prepare_passage_text` on the whole section (masking, neutralising, redacting) and splits on `[.!?…]` or newlines;
  redacted or table sentences are skipped (`research.py:103-110`).
- `_expand_by_subject` (`research.py:215-265`). FACT: subjects come from `claims_of` over the candidates (≤ 2). For each,
  one more `knowledge_search` runs, then `_claim_sentences` scans **every sentence of every hit document** with
  `claims_of` (`research.py:204-212`).
- `_REQUEST_STEMS` is 26 request words → 19 stems (probe) (`research.py:24-51`). `question_terms` drops
  `FUNCTION_WORDS`, tokens shorter than 3 characters and request stems; an identifier with "-" and a digit is kept
  whole (`research.py:82-94`).

### 2.3 orchestration/focus.py — rule inventory and BL-Q1

**Objects.** FACT: `QuestionFocus(names, topics, predicates, named, links)` (`focus.py:77-83`). `question_focus` derives
it from the question (`focus.py:96-115`). `_Selector` computes per-quote relevance (`focus.py:136-214`). `apply_focus`
only *removes* quotes, conflicts, links, gaps and inferences, and reports `unfocused_evidence` (`focus.py:217-267`).

**Linguistic and lexical rules (count and character).** FACT, with list sizes from the probe:

| # | Rule | Where | Kind |
|---|---|---|---|
| L1 | identifier-like name: `_NAME_RE` + `_is_name` (has `-`/`_`/digit, or an UPPER acronym of ≥ 2 characters), stoplist `{id, ids}`, ≤ 16 names | `focus.py:51-55,86-89,100-101` | regex + lexicon (2) |
| L2 | `topics` = `question_terms` of the question minus names (inherits `FUNCTION_WORDS` + 19 request stems) | `focus.py:102-105`; `research.py:82-94` | stemming + stoplists |
| L3 | typed predicate cue: `PREDICATE_CUES = {"frequency": FREQUENCY_CUES}` (9 stems) — the **only** typed predicate | `focus.py:58,106`; `research.py:58-74` | lexicon |
| L4 | link question: 10 stem prefixes (`связ, ссыл, завис, граф, упомина, link, refer, depend, relat, backlink`) + stem `пут` | `focus.py:59-72,92-93` | lexicon |
| L5 | `reference_only`: a quote that is only IDs plus 7 reference words (`см, и, and, also, see, также, ссылки`) | `focus.py:57,118-122` | regex + lexicon |
| L6 | `_mentions`: a hyphen followed by Cyrillic continues a Russian compound, a hyphen followed by Latin or a digit continues the ID | `focus.py:129-133` | regex |
| L7 | named documents: `DOC_ID_RE` IDs present in the snapshot ∪ «@» | `focus.py:107-108`; `research.py:20` | regex |
| D1 | relevance decision tree: reference-only → predicate branch (typed claim whose subject, candidate or mention ∈ subjects; else cue word + subject mention or named) → names branch (document mentions the name; topic overlap; named → rule 3; mention) → topic overlap → default keep | `focus.py:169-195` | decision rules (~9 branches) |
| D2 | `_subjects`: names that are not named documents, plus claim subjects of named documents for the asked predicate | `focus.py:156-167` | uses `claims_of` (attribution) |
| D3 | `conflict_about`: 4 OR-conditions; a conflict is dropped whole | `focus.py:200-211,222-224` | rule |
| D4 | `link_about`: a link question, or the link's quote is relevant | `focus.py:213-214,225-228` | rule |
| D5 | gap on-topic: 4 OR-conditions; conflict-gaps follow their conflict | `focus.py:243-252` | rule |
| D6 | rule 3: a named or chosen document keeps its best quote | `focus.py:253-257` | rule |

In total: **7 lexical / regex rules** (L1–L7, about 50 hand-listed words or stems across 6 lists, including those
imported from `research.py`) and **6 decision rules** with about 20 branches. One typed predicate. No model and no
thresholds. (The ~50 is approximate: function words are counted separately in `domain/text.py`.)

**BL-Q1.** Source: `reports/m13.1/QUALITY_EVALUATION.md:92-108`; `reports/m13.1/audit/AUD01_AUD02_REMEDIATION.md` §5.
It is the backlog of the **12 "unneeded" citations** from the live R4 run (precision 0.492). The independent auditor
classified them as:

- (a) a conditional quote (SYN-CND-001 §Условие) cited outside a question about conditions or hypotheses;
- (b) a negated "not a rule" sentence (SYN-NOT-001) in a question about rules;
- (c) a document's own **outgoing** links in a question about **incoming** links;
- (d) quotes outside an explicit frame of the question («из SYN-INT-001», «в двух документах»).

INFERENCE (mapped to the code): each class falls outside what `focus.py` can express.

- (a) and (b): conditionality and negation are kept as *marks* (`focus.py:15-16`) but never weighed against the
  question's modality or polarity.
- (c): `LinkInfo.direction` exists (`workflow.py:216`), but `link_about` ignores the direction the question asks for
  (`focus.py:213-214`). `focus.links` is a single boolean.
- (d): there is no "scope frame" in `QuestionFocus`. Named documents widen the result (rule 3); they never restrict it.

The package says to solve BL-Q1 "принципиально" (01 §4 G2) and not with more regex. That requires claim-level
`polarity`/`modality`/`scope_relation` plus a question frame (asked direction, polarity, modality, scope documents)
produced by the existing LLM call — the plan call is the only one available before synthesis — and checked
deterministically.

### 2.4 orchestration/claims.py and domain/attribution.py

- FACT: `claims_of` works as follows (`claims.py:70-113`):
  - no identifier → no claim;
  - the sentence is split into clauses (`attribution.clauses`);
  - a frame of negation or condition before the first identifier applies to every clause;
  - each clause with exactly one frequency value gives one claim;
  - `roles()` separates free names from mentions;
  - in an ellipsis, in relative clauses or with an ambiguous subject the claim gets `subject=None` plus `candidates`.

  Predicates: **only `frequency`** (`claims.py:43,101,110`).
- FACT: `analyse` (`claims.py:126-200`) groups by (subject, predicate). It reports a *real* conflict when there are ≥ 2
  distinct plain approved values, and a *possible* conflict when one side is conditional or not approved. Negated claims
  are never a side. The `inference` text cites both premises.
- **AUD-01 fix (FACT, `attribution.py:23-28`).** The cost is linear: possessive whitespace `\s*+` / `\s++`, the
  `_Reach` stretch is read once per name and checked with `bisect` in O(log n) (`attribution.py:87-125`), chains are
  memoised (`attribution.py:74-84`), and de-duplication uses sets. `_CLAUSE_BREAK_RE` avoids rescanning runs
  (`attribution.py:175-181`).
- **AUD-02R residue (FACT by probe, documented in `docs/M13_1_STABILIZATION.md:126-134`).** An unambiguous sentence with
  one ID loses its subject. The ID becomes a mention and `subject=None`. Probe results:

  | Input | Result |
  |---|---|
  | `«См.: SYN-A обновляется ежечасно.»` | `(None, hourly, mentions=('SYN-A',))` |
  | `«Вместо этого SYN-A …»` | same |
  | `«Без противоречий SYN-A …»` | same |
  | `«SYN-A обновляется ежечасно.»` (control) | `('SYN-A', hourly)` |

  Causes in code: `см\.` followed by ":" counts as a token within `MAX_GOVERN_WORDS=3` (`attribution.py:42,56-59`); the
  stem `противореч\w*` also matches the noun (`attribution.py:39`). The error is conservative: no false claims, true
  claims are lost. One module is shared by M10, M12 and M13 (`attribution.py:3-7`), so any change alters three
  consumers (03 §1 item 2).
- FACT: attribution **does** affect which quotes are selected for frequency questions. See `focus.py:164,175`
  (subjects and the predicate branch) and `research.py:122,208,222` (scoring and expansion). This contradicts the
  remediation report (§7, D9).

### 2.5 Server-side citation and quote verification (two verifiers)

| Verifier | Where | Checks | Used by |
|---|---|---|---|
| `AssistantService._validated_response` | `services/assistant.py:1139-1338` | a citation only from the provider's structured evidence; the quote is ≥ 12 characters (`assistant.py:75`) and verbatim in the **named passage** (`quote_is_verbatim`, `assistant.py:172-176`); unknown cid → rejected; no citations → `insufficient_evidence`, and model text is not shown; status warnings; `actuality_warnings` after the confidence decision (`assistant.py:1305-1310`) | old path; M13 synthesis |
| `orchestration/validator.verify` | `validator.py:42-91` | pinned document exists and its status is allowed; quote ≥ 12 characters; verbatim in one section (prepared or raw text); **current snapshot has the same revision and an allowed status**, else stale; dedupe by (doc, normalised quote) → one evidence id | M13 candidates |

- FACT: `compose` keeps synthesis citations as validated by the old verifier (`compose.py:111-113`) and merges
  same-place quotes (same document and section) (`compose.py:55-58,118-142`).
- FACT: links and system facts are **not** verified against the current snapshot. Only the optional quote that shows a
  link passes `verify` (`engine.py:574-586`).
- FACT: since M13.1 the outline of a coauthor section requires a verified quote (`engine.py:643-661`).

### 2.6 orchestration/compose.py

- `citation_for` (`compose.py:65-91`). FACT: built from the **pinned** snapshot document: revision, status, anchor,
  `app_path`, `source_id`, `fragment_id=anchor`, `excerpt_parts` (markdown-it, see §6) and
  `actuality=actuality(doc)` (live store read).
- `compose` (`compose.py:94-338`). FACT: the answer text is written by the server. It lists verified facts, unapproved
  quotes with their status, typed claims (subject or "subject not determined", mentions), links (declared vs
  `references`; incoming list), server inferences, conflicts, gaps (with the gap's `document_id` in the text,
  `compose.py:262`), unknowns, **excluded sources with title and ID** (`compose.py:274-276`), next actions and scope.
- FACT: warnings combine synthesis warnings, status warnings, `actuality_warnings(citations)` recomputed over this
  answer's citations, the state note and step notes (`compose.py:284-302`).
- FACT: confidence is `insufficient_evidence` when there are no facts, no unapproved quotes, no links and no outline. It
  is `supported` only when the state is `completed`, there are no unapproved quotes, no unknowns, synthesis is
  supported and all outline sections are evidenced. Otherwise it is `partial` (`compose.py:303-315`).
- `SourceActuality` (`domain/actuality.py:106-121`). FACT: it is attached to **citations**, not to `EvidenceItem`.

### 2.7 Contracts in domain/workflow.py (fields)

| Model | Fields (file:line) |
|---|---|
| `EvidenceItem` (`workflow.py:86-104`) | `id` (E1…), `kind: EvidenceKind`, `step_id`, `statement ≤ 600`, `document_id?`, `title?`, `status?`, `importance?`, `revision?`, `section?`, `section_anchor?`, `quote?`, `premises: list[str]` |
| `ClaimInfo` (`workflow.py:107-123`) | `subject?`, `predicate`, `value?`, `negated`, `conditional`, `evidence_id` (one), `document_id`, `candidates[]`, `mentions[]` |
| `ConflictItem` (`workflow.py:126-134`) | `classification: real\|possible\|insufficient_evidence`, `subject`, `predicate`, `evidence_ids[]`, `explanation`, `resolution` |
| `GapItem` (`workflow.py:137-142`) | `category`, `topic`, `explanation`, `document_id?`, `evidence_ids[]` |
| `LinkInfo` (`workflow.py:205-218`) | `source`, `target`, `relation`, `declared`, `via[]`, `direction: in\|out\|path`, `status?` (of the other end), `evidence_id?` |
| `ScopeStatement` (`workflow.py:166-173`) | `checked` (text), `not_checked[]`, `statuses[]`, `generation?` — answer-level only |
| `WorkflowResult` (`workflow.py:221-242`) | `skill_id`, `skill_version`, `state`, `steps[]`, `evidence[]`, `claims[]`, `conflicts[]`, `gaps[]`, `links[]`, `outline?`, `next_actions[]`, `scope?`, `dropped_evidence`, `unfocused_evidence`, `tool_calls`, `trace?` |
| enums | `WorkflowState` (8), `StepState` (5), `EvidenceKind` (6; `QUOTE_KINDS={verified_fact, unapproved_quote}`), `ConflictClass`, `GapCategory` (`workflow.py:18-39`) |

### 2.8 Field-by-field comparison with the package claim/evidence contract (02 §4)

**Claim (package) vs code.**

| Package field | Code today | Status |
|---|---|---|
| `claim_id` (request-local stable) | none: `ClaimInfo` has no id; claims are referenced by list position | **missing** |
| `claim` (text) | `ClaimInfo` has no text; compose renders it (`compose.py:196-220`); inference text is `EvidenceItem.statement` | partial |
| `kind` direct/derived/uncertainty/conflict/hypothesis | spread over three places: `EvidenceKind` (`verified_fact`/`unapproved_quote`/`inference`; `unknown`/`not_checked`/`conflict` never emitted), `ConflictItem.classification`, `ClaimInfo.conditional` (≈ hypothesis) | partial |
| `subject_id` | `ClaimInfo.subject` is a raw identifier string from the quote (`claims.py:99-103`), not a resolved document or `ent:` ID; `None` + `candidates` when ambiguous | partial |
| `predicate` | only `"frequency"` | partial (one predicate) |
| `object_id_or_value` | `value` (canonical frequency); no object ID | partial |
| `polarity` affirmed/negated/unknown | `negated: bool` | partial (no `unknown`) |
| `modality` actual/conditional/planned/unknown | `conditional: bool` | partial (no planned/unknown) |
| `evidence_ids[]` (many-to-many) | single `evidence_id`; lists exist only on `ConflictItem`, `GapItem` and inference `premises` | partial |
| `derivation_edge_ids[]` | none; `LinkInfo` has no ID; `GraphEdge.id` exists (`graph.py:115-117`) but is dropped in `_edge_row` and `_link` (`assistant_tools.py:746-755`; `specialists/graph.py:72-81`) | **missing** |
| `scope_relation` in_scope/external_conflict/historical_context | none; focus *drops* off-scope items instead of labelling them; `ScopeStatement` is answer-level | **missing** |
| `support` supported/partial/unsupported/unknown | none at claim level; only `AskResponse.confidence` (answer-level) | **missing** |

**Evidence (package) vs `EvidenceItem` / `Citation` / `LinkInfo`.**

| Package field | Code today | Status |
|---|---|---|
| evidence ID | `EvidenceItem.id` (E1… sequential per answer, `validator.py:72`) | exists (not content-stable) |
| source document ID | `document_id` | exists |
| revision (from the backend) | `revision` from the pinned document (`validator.py:83`) | exists |
| support kind verbatim / structured_declaration / graph_edge / analyst_annotation | verbatim = `verified_fact`/`unapproved_quote` (status and support kind mixed in one enum); graph edges only as `LinkInfo` + `SystemFact`; structured declarations (frontmatter relations; M9 `EvidenceRef`) are not `EvidenceItem`; analyst annotation only on `Citation.actuality` | partial |
| section | `section`, `section_anchor` | exists |
| offsets / hash | none on `EvidenceItem`; `Citation.content_hash` is filled only for attachments and Confluence (`assistant.py:1203,1242`); M9 `EvidenceRef.start_offset/end_offset/snippet_hash` exist (`entity_graph.py:73-87`) | **missing** in M13 (exists in M9) |
| source status | `status` (+ `importance`) | exists |
| relation ID | none (`LinkInfo.relation` is a type, not an ID) | **missing** |
| actuality + assessed revision | not on `EvidenceItem`; `Citation.actuality: SourceActuality{status, label, comment, assessed_revision, previous_revision}` set at compose (`compose.py:90`; `models.py:419`) | partial (citation-level only) |
| dedupe same place/revision, keep many-to-many | `verify` dedupes by (doc, normalised quote) → one ID; the same text in two documents stays two (`validator.py:52-58`); compose merges by document + section (`compose.py:55-58`) | exists (claim↔evidence is 1:1) |

### 2.9 Least-invasive extension point (INFERENCE, recommendation)

1. **Additive optional fields** on the existing models, with defaults so that old clients and M13-off behave
   identically. The UI skips unknown fields (`docs/API_CONTRACTS.md:555`).
   - `ClaimInfo`: `id`, `kind`, `polarity` (derived from `negated`), `modality` (derived from `conditional`),
     `evidence_ids` (keep `evidence_id`), `derivation_edge_ids`, `scope_relation`, `support`.
   - `EvidenceItem`: `support` (`verbatim` default | `structured_declaration` | `graph_edge` | `analyst_annotation`),
     `relation_id`, `field`, `start_offset/end_offset/quote_hash`, `actuality: SourceActuality | None`.
   - `LinkInfo`: `id` (= `GraphEdge.id`), `declared_in`, `revision`, `origin`, `confirmed`, `path_index`.

   Do **not** change the `EvidenceKind` Literal: `QUOTE_KINDS` drives compose, focus and the UI.
2. **Fill the existing unused hooks** `StepOutput.claims/conflicts/inferences` (`specialists/__init__.py:89-105`). They
   are already mapped to verified IDs in `_assemble` (`engine.py:534-598`). A graph step can emit derived inferences
   (S→I→T from `I reads_from S` + `I writes_to T`) with premise keys, without a new result model.
3. **Add an edge verifier** next to `verify` in `validator.py`. It re-checks each edge's declaring document revision and
   visibility on `current`, mirroring the quote check, so that the `LinkInfo`/graph evidence lifecycle equals the
   quote lifecycle.
4. Map M9 `EvidenceRef` to `EvidenceItem(support="structured_declaration", …)` instead of a parallel model.

---

## 3. Snapshot consistency

### 3.1 Which snapshot each read uses (M13 path)

| Read | Snapshot used | Where | Consistent with pinned? |
|---|---|---|---|
| plan / «@» resolution | `timed_snapshot` = **pinned** | `skills.py:264-276` | — (defines pinned) |
| `StepContext.doc`, `visible_ineligible` | pinned | `specialists/__init__.py:161-171` | yes |
| `knowledge_search` search/read; `catalog_query` | `ctx.pinned` | `assistant_tools.py:265-267,396-397,605` | doc lookup yes; **FTS hits/scores from the global index** (`retrieval.py:226-246`) |
| `graph_inspect path / neighbours` | `GraphService.graph(ctx.user)` → **fresh** `knowledge.snapshot(user)` | `assistant_tools.py:768`; `graph.py:436-446` | **no** (nodes filtered by pinned `visible()`, `assistant_tools.py:770-774,788-789,819`) |
| `graph_inspect links` | `LinkService.links(user, id)` → **fresh** | `assistant_tools.py:875`; `links.py:162-164` | **no** (`links_in(snapshot, …)` exists, `links.py:166-171`, unused here) |
| generation label | `g{search.generation}` — process-global, ignores the argument | `knowledge.py:189-191`; `engine.py:288` | **no** (may be newer than pinned) |
| coauthor proposal | `AiWorkflowService.propose` → **fresh** `knowledge.snapshot(user)` | `ai_workflows.py:488` | **no** |
| verify | pinned + **current** (re-check) | `engine.py:363`; `validator.py:59-71` | the re-check point |
| synthesis passages | pinned sections of verified items | `engine.py:733-758` | yes (revision == current at verify time) |
| compose citations | pinned document; actuality **live** from the store | `compose.py:68,90`; `knowledge.py:293-296` | document yes; actuality read at output time |
| side effect | every `knowledge.snapshot(user)` call also runs `search.sync(snapshot)` | `knowledge.py:185-187` | the re-check itself can advance the global index |

### 3.2 Answers to the questions

- **One snapshot per workflow?** FACT: partially. One `KnowledgeSnapshot` object is pinned for document reads, and it
  is re-checked once against `current` before quotes are shown (`engine.py:358-375`). Graph and link projections, the
  FTS index, the generation label and the coauthor proposal are not tied to it (table above).
- **How graph(user) is obtained inside workflows.** FACT: only through `graph_inspect`, which calls
  `GraphService.graph(ctx.user)` with a fresh snapshot. The cache key is
  `(generation, snapshot.version, reader_scope, templates)` and holds one slot (`graph.py:433-446`). The entity graph is
  not used. `EntityGraphService.graph(user)` also takes a fresh snapshot (`entity_graph.py:834-866`); the pure function
  `build_entity_graph(snapshot, generation)` exists (`entity_graph.py:374`).
- **Is visibility or revision re-checked before output?**
  - FACT: yes for **quotes**: revision, status and visibility on `current` (`validator.py:67-71`).
  - FACT: no for `LinkInfo`, `SystemFact` (graph facts), `GapItem` without evidence IDs, `ExcludedSource`, and the
    actuality–revision pairing beyond the pinned revision.
  - FACT: claims and conflicts follow evidence IDs (`engine.py:534-563`), so they inherit the quote check.
- **Where it can become inconsistent** (INFERENCE unless marked):
  1. A sync between the pinned snapshot and the `graph_inspect` call adds or removes an edge, or changes an end's
     status or title. The `LinkInfo` is shown without a re-check. Only a node absent from pinned is filtered.
  2. FTS ranking from generation N+1 over documents of pinned generation N: hits missing from pinned are skipped, and
     ranks may reflect new text.
  3. `scope.generation` and `trace.generation` can name a generation other than the pinned snapshot's (FACT: the label
     comes from a global counter).
  4. A sync during synthesis (after verify) is not re-checked. Citations keep the pinned revision.
  5. An actuality change during or after the workflow: compose reads it live (good), but the history stores it frozen
     (§4.3).
  6. The old tool loop takes a new snapshot per call. This is by design and documented, and it is warned about when
     generations differ (`assistant.py:556-560`).

---

## 4. Actuality, unified editor, history, proposals

### 4.1 Actuality (PR #43)

- **Domain** (`domain/actuality.py`). FACT:
  - `ActualityStatus = unreviewed | current | needs_clarification | outdated` (`:23-24`);
  - `LIMITING_STATUSES = {needs_clarification, outdated}` (`:26-28`);
  - `DocumentActuality(status, comment, author, updated_at, assessed_revision, previous_revision, version)` (`:43-55`);
  - `SourceActuality(status, label, comment, assessed_revision, previous_revision)` (`:106-121`).
- **Service and store** (`services/actuality.py`). FACT:
  - SQLite `ActualityStore`, keyed by the stable document ID (`:108-247`);
  - `source_actuality()` returns None for unreviewed documents and sets `previous_revision = assessed != revision`
    (`:70-80`);
  - `annotate_passages` reads `store.all()` once per selection and never drops passages (`:83-100`);
  - `ActualityService.view/change` (`:255-300`).
- **API**: `api/actuality.py` (PR #43 added 45 lines). **UI**: `frontend/src/components/Actuality.tsx`;
  `AnswerSources.tsx:154-157` shows `ActualityMark` and the analyst comment next to a citation.
- **Does it reach the assistant today?**

  | Consumer | Status | Comment | assessed_revision | Where |
  |---|---|---|---|---|
  | old path passages → model prompt | yes | yes (≤ 600 characters, masked, redacted) | as `"this"/"earlier"` | `assistant.py:963`; `openai_compatible.py:204-231` (shared by `claude_cli` via `build_user_message`, `claude_cli.py:54-61,309`) |
  | old path citations | `Citation.actuality` + `actuality_warnings` | yes (≤ 300 characters in the note) | `previous_revision` flag + value | `assistant.py:1244,1310,187-204` |
  | tool-loop passages | yes (`_passage`) + label in the tool row | via the passage | via the passage | `assistant_tools.py:585,598-599` |
  | M13 synthesis model | yes, **via `annotate_passages` in the `retrieval=False` branch** | yes | `"this"/"earlier"` | `assistant.py:647-660`; `engine.py:762-766` |
  | M13 compose citations / warnings | yes (`SourceActuality` per citation, warnings recomputed) | yes | yes | `compose.py:90,284-298`; `engine.py:474` |
  | M13 evidence selection (research / focus / claims / conflicts) | **no** | no | no | not referenced in `research.py`, `focus.py`, `claims.py` |
  | `EvidenceItem` / `WorkflowResult` | **no field** | — | — | `workflow.py:86-104` |
  | AI proposals, `services/skills.py` citations, gate excerpts | **no** (documented) | — | — | `docs/DOCUMENT_ACTUALITY.md` §5 |
  | chat history re-display | stored frozen, never refreshed | frozen | frozen | `conversations.py:964-985` |

- INFERENCE (G3 gap): "approved ≠ current" is enforced only as a warning. An `outdated` source can still be a *real
  conflict* side or a `verified_fact`, because `analyse` uses only `status == "approved"` (`claims.py:160,184`). The
  package's distinction between "historical vs current rule" has no machine field today.

### 4.2 Unified editor (PR #44) — touchpoint with the assistant

- FACT: PR #44 changed `api/document_edit.py`, `api/drafts.py`, `domain/document_edit.py`, `domain/frontmatter_edit.py`,
  `domain/proposals.py`, `main.py`, `services/ai_workflows.py` (27 lines), `services/authoring.py` and
  `services/proposals.py` (`git diff --stat e18455c 8c34267 -- backend/app`). There are **no changes** in
  `orchestration/`, `services/assistant*.py` or `api/assistant.py`.
- FACT: the editor touches **AI proposals (M5.6.3)**, not the chat assistant.
  - `DraftAiPanel` in `frontend/src/components/DocumentEditor.tsx:1457-1490` calls `/api/ai/proposals` through
    `useAiProposal`.
  - Since `bacdf51`, accepted AI items of an *update* draft use `compose_update` line-level edits
    (`services/ai_workflows.py:1319-1336`).
- Conclusion: there is **no touchpoint with the M13 orchestrator or `/api/assistant/ask`** (confirmed). There **is** a
  touchpoint with `AiWorkflowService` Accept and list, which matters for PRE-05 (§4.4).

### 4.3 Conversations / history

- **Storage.** FACT: `ConversationStore` (SQLite). `finish()` stores the final `AskResponse` JSON *as sent*, including
  `workflow`, together with `evidence_of(response, snapshot, chosen)` (`conversations.py:776-797`).
- **`evidence_of`** (`conversations.py:586-632`). FACT: it collects:
  - local/gitlab citation `document_id`s;
  - Confluence pages and attachments;
  - `system_facts[*].items[*].id` split on "→" and `app_path`;
  - `effective_filters.document_id/target_id/document_ids`;
  - the chosen documents.

  It does **not** collect `workflow.*`, `excluded_sources`, gap `document_id`s or proposal evidence.
- **Re-display** (`conversations.py:889-987`). FACT:
  - a new snapshot; if any evidence document is hidden or a page is unreadable, `_withhold(turn, "sources_unavailable")`
    clears the response (`:957-962,989-994`);
  - otherwise the structured `excluded_sources` and `conversation_context.document_ids` are filtered, attachment
    excerpts are blanked, and `generation_changed` is noted (`:966-985`);
  - the `answer` **text**, `workflow` and `citation.actuality` are returned unchanged.
- INFERENCE (potential leak, P3 in demo, P1-class with ACL): the excluded-source title and ID in the answer text
  (`compose.py:274-276`; old path `assistant.py:1292-1294`) and gap `document_id`s (`compose.py:262`; `workflow.gaps`)
  survive re-display after that document becomes hidden, because they are not in `evidence`. This needs a
  deterministic test before it is classified. It is the same class as PRE-05 / AUD-04 ("lifecycle of the whole
  object").

### 4.4 Proposals (`services/ai_workflows.py`) — every re-read point (PRE-05)

| # | Re-read point | Path | Current visibility re-checked? | What leaves |
|---|---|---|---|---|
| R1 | `GET /api/ai/proposals` | `api/ai.py:33-40` → `list_proposals` (`ai_workflows.py:1130-1133`) → `AiProposalStore.find` (`:335-347`, actor-filtered, ≤ 200) | **no** | full JSON: `base.evidence_revisions` IDs, item evidence titles and quotes |
| R2 | `GET /api/ai/proposals/{id}` | `api/ai.py:43-49` → `get` (`:1120-1124`) → `_store.get` (`:328-333`) | **no** | full JSON |
| R3 | `POST …/reject` | `api/ai.py:63-70` → `reject` (`:1135-1141`) | **no** | full JSON returned in the response |
| R4 | `POST …/accept` | `api/ai.py:52-60` → `_accept` (`:1171-1215`) → `_still_valid` (`:1143-1165`) with a fresh snapshot | **partial**: base document revision, `evidence_revisions` (only when `pin_sources=True`, i.e. M13 coauthor `coauthor.py:104`), template version, link targets (`:1188-1189`) | on 409 a neutral message (DEF-M13-005). On success the full JSON, including evidence of non-pinned kinds, which is not re-checked |
| R5 | Template Studio open / settle | `template_studio.py:503,512` → `open_template_proposal` / `settle_template_proposal` (`ai_workflows.py:674-691`) | **no** | full JSON |
| R6 | coauthor REPEAT (open by key) | `coauthor.py:77,93` → `find_open` (`ai_workflows.py:1126-1128`) → `find_open_by_key` (`:316-326`) | **no** (key includes the global generation, `keys.py:60-63`) | reused proposal → `ProposalRef` in the answer → UI GET (R2) |
| R7 | coauthor lease bound to an ID | `coauthor.py:85` → `workflows.get` | **no** | as R6 |
| R8 | engine `_proposal_ref` | `engine.py:629-641` → `workflows.get` | **no** | only id/kind/status/graph_link |
| R9 | M5.6.3 workflow skills in chat | `skills.py:581-605` → `_evidence_citations(proposal, plan.snapshot)` (`skills.py:534-579`) | **yes** (re-verified at creation) | citations from the current snapshot; `summary` text from the proposal |
| R10 | history re-display of `AskResponse.proposal` | `conversations.py:915-987` | ref only, status frozen | `ProposalRef.graph_link` may contain a document ID (`/graph?focus=…`, e.g. `ai_workflows.py:1116`) |

- FACT: authorisation is `require(Action.create_proposal)` + `actor = user.user_id` in SQL (`api/ai.py:36,46`;
  `ai_workflows.py:330-331,339-341`). There is no snapshot check (matches audit §4,
  `reports/m13.1/audit/M13_1_INDEPENDENT_AUDIT.md`).
- INFERENCE: a shared helper of the form `visible_view(proposal, snapshot) -> AiProposal | Withheld` applied in R1–R5
  (and R6/R7 before reuse) would close PRE-05 by the `sources_unavailable` pattern. It needs one snapshot per request
  (`knowledge.snapshot`) and no ACL model. R4 must also check non-pinned evidence.

---

## 5. Machine-distinguishable outcome statuses today

| Package outcome | Machine field today | Set where | API | UI | Gap |
|---|---|---|---|---|---|
| no result | `AskResponse.confidence="insufficient_evidence"`; `WorkflowResult.state="insufficient_evidence"` | `compose.py:304-305`; `engine.py:404-415,507`; `assistant.py:1271-1291` | yes | `WorkflowPanel.tsx:128`; `labels.ts:98` | "not found in the full snapshot" vs "check incomplete" is separated only through `completed_partial` vs `insufficient_evidence`; `unknowns` are plain text |
| partial | `state="completed_partial"`; `StepState partial/cancelled`; `confidence="partial"`; `SystemFact.truncated` | `engine.py:505-509,234-238`; `assistant_tools.py:838,955` | yes | `WorkflowPanel.tsx:125` | truncation reason only as note text (`research.py:159,188`; `graph.py:59,101,117`) |
| budget exhausted | `state="budget_exhausted"`; step `cancelled` | `engine.py:330-353,368-373` | yes | `WorkflowPanel.tsx:126` | old tool loop: `LoopOutcome.limit` → text (`assistant.py:580-619`) |
| stale | `state="stale_snapshot"` (≥ 1 quote with a revision drift); `evidence_checked.stale` count; history `generation_changed`; `Citation.actuality.previous_revision` | `engine.py:499-500,377-382`; `conversations.py:978-982` | yes | `WorkflowPanel.tsx:127` | repository stale (`knowledge.stale_ids`, `knowledge.py:216-222`) is **never** surfaced by the assistant (grep: no consumer in `assistant*`/`orchestration`); graph/link drift not detected |
| ambiguity | `ClaimInfo.subject=None` + `candidates`; `GapItem.category="ambiguous"`; `ConflictClass="possible"` | `claims.py:105-112`; `engine.py:687-706` | yes | compose text "субъект не определён однозначно" | no entity or document **resolution** ambiguity status |
| conflict | `ConflictItem.classification real/possible/insufficient_evidence`; `GapItem.category="conflicting"` | `claims.py:162-199`; `engine.py:552-554` | yes | `WorkflowPanel.tsx:64` | frequency predicate only |
| unavailable | step `failed` + `state="tool_error"`; tool `ToolOutcome` (`ok, invalid, unknown_tool, not_found, denied, unavailable, timeout, error`); HTTP 429 `ai_busy`, 503 `assistant_disabled`/`skill_unavailable`, 504 `workflow_timeout` | `engine.py:213-216,502-503`; `models.py:443-445`; `adapters/ai/base.py:474-479`; `engine.py:127-129` | yes | `WorkflowPanel.tsx:129`; `labels.ts:194`; `lib/assistant.ts:162` | `WorkflowState "model_unavailable"` / `"cancelled"` are declared and labelled (`compose.py:30-31`; `WorkflowPanel.tsx:130`) but **never set**. Model busy or unavailable is only a note plus `trace.plan_rejected="model_unavailable:<code>"` and `trace` compose state `server_only` (`engine.py:189,431`) |
| withheld (history) | `StoredTurn.withheld = sources_unavailable \| too_large \| unreadable` | `conversations.py:63,957-962` | yes | `AssistantTurn.tsx:481` | covers citations / facts / chosen only (§4.3) |
| status of a source | `Citation.status`, `EvidenceItem.kind=unapproved_quote`, `actuality.status` | `validator.py:76`; `compose.py:90` | yes | `AnswerSources.tsx:154-157` | — |

Not existing: an `unknown` polarity or modality; a per-claim `support`; a machine reason code for truncation, depth
limit or "graph incomplete"; entity resolution states.

---

## 6. Extension points for M14 G1–G4, what not to duplicate, concrete risks

### 6.1 Extension points (minimal change; INFERENCE unless cited)

| Goal | Minimal extension point | Existing anchor |
|---|---|---|
| G1 typed graph ops | add operations to the **existing** `graph_inspect` schema (or one new read tool in `READ_TOOLS`), executed by `SystemToolExecutor` and listed in `orchestration/skills.py:READ_ONLY_TOOLS` | `domain/assistant_tools.py:112-125`; `assistant_tools.py:757-964`; `skills.py:16` |
| G1 entity graph | reuse `build_entity_graph(snapshot, generation)`, `restrict`, `EvidenceRef`, entity resolution; add a snapshot-taking accessor next to `EntityGraphService.graph(user)` (same key, `reader_scope`) | `entity_graph.py:73-87,374,818-866` |
| G1 pinned consistency | use `LinkService.links_in(pinned, id, generation=…)` and add `GraphService.graph_for(snapshot)` (`build_canonical_graph(snapshot, generation, templates)` already exists) | `links.py:166-171`; `graph.py:173-240` |
| G1 LLM chooses traversal | either enable `model_planning` for `explain_graph` with typed optional step args (an additive change to `PlanStepDraft`, which is `extra="forbid"`, `workflow.py:45-55`) or one bounded model call inside the graph step that consumes `budget.take_model_call()` | `engine.py:152-192`; `limits.py:113-117` |
| G2 claim–evidence mapping | additive fields (§2.9); fill `StepOutput.claims/inferences`; keep `analyse` for frequency | `specialists/__init__.py:89-105`; `engine.py:534-598,663-684` |
| G2 BL-Q1 | a question *frame* (asked direction, polarity, modality, scope documents) produced by the existing plan call and validated as data; `apply_focus` consumes the frame instead of new lexicons | `focus.py:77-115`; `plan.py` |
| G3 provenance and re-check | an edge verifier next to `verify`; actuality on `EvidenceItem`; one `visible_view` helper reused by proposals (R1–R7) and history `evidence_of` (+ workflow IDs, excluded, gaps) | `validator.py`; `conversations.py:586-632,957-962`; `ai_workflows.py:1120-1165` |
| G3 statuses | set `model_unavailable` when synthesis or the plan failed with `AIProviderError`; additive reason codes on `WorkflowStepInfo` / `WorkflowResult` | `engine.py:189,769-776`; `workflow.py:69-84` |
| G4 UI | `WorkflowPanel.tsx` link rendering (`:254,324-…`), state notes (`:125-130`), counters (`:383-387`); `AnswerSources.tsx` actuality; one label source in `lib/labels.ts` | — |

### 6.2 Must not be duplicated

`SystemToolExecutor` is the single authorisation boundary (AGENTS.md M13). The following must also not be duplicated:

- `ToolContext.allowed_tools` / `pinned`;
- `WorkflowLimits` / `Budget` (one deadline);
- `validator.verify` and `AssistantService._validated_response`;
- `compose.citation_for` and `actuality_warnings`;
- `annotate_passages` / `KnowledgeService.source_actuality`;
- `domain/attribution.py`, shared with M10, M12 and M13;
- `services/graph.py` `neighbours` / `shortest_path` / `reader_scope`;
- `LinkService.links_in`;
- `build_entity_graph` / `EvidenceRef`;
- `conversations._withhold` / `evidence_of`;
- `AiWorkflowService._still_valid`;
- `orchestration/keys.request_key`;
- `status_labels.py` / `labels.ts`;
- `offload.off_loop`.

Do not add a second claim model, a second citation verifier or a second graph cache keyed differently.

### 6.3 Concrete risks

1. **CPU on the event loop in M13** (FACT, uninterruptible by `asyncio.timeout`). Locations:
   - `sentences()` → `prepare_passage_text` per section, and `claims_of` per sentence (`research.py:103-133,204-212`);
   - `_mentioning` compiles a regex per link (`specialists/graph.py:32-38`);
   - `verify._section_of` runs `prepare_passage_text` for each candidate × each section, with no memo
     (`validator.py:31-39`);
   - `_Selector` scans title + body × ≤ 16 names (`focus.py:141-151`);
   - `uncovered` splits every line of the documents read (`claims.py:225-227`);
   - `excerpt_display` → `section_blocks` → markdown-it parse of the full body, `lru_cache(128)`
     (`compose.py:89`; `domain/markdown.py:299-305`) — the PRE-03 class;
   - `build_canonical_graph` on a cache miss (`graph.py:444-445`);
   - `reader_scope` sha256 over all documents (`graph.py:401-410`);
   - FTS `sync` inside `snapshot()` (`knowledge.py:185-187`);
   - M12 `_sections/_broken` inside gaps (`gaps.py:91,123`).

   Any M14 traversal or resolution added here repeats AUD-09.
2. **GIL and admission** (FACT + INFERENCE). `asyncio.to_thread` in `entity_graph.py:844` uses the default pool, with no
   admission limit. `off_loop` has 2 workers shared with the author routes. AUD-05 (c=4 neighbour wait 12.4 s) is open.
   Package 02 §5 requires admission *before* handing work to an executor.
3. **Superlinear and unbounded work** (FACT).
   - `neighbours()` BFS visits every node reachable within depth ≤ 2. `limit`/`NEIGHBOURS_MAX=200` only pages the
     result (`graph.py:316-360`), so there is no visited cap and no edge-work cap.
   - Each call filters `graph.edges` fully (O(E), `graph.py:347`) and sorts adjacency per node.
   - `shortest_path` has no node cap (`graph.py:363-398`).
   - There is no 200-node or 500-edge cap as the package proposes.
   - Small O(n²) scans: `all(e.document_id != … for e in out.excluded)` (`research.py:169,180,239`) and the compose
     `next(... for c in citations)` loops (`compose.py:121-130`). They are bounded today by ≤ 12 sources.
4. **Deadline reserve** (INFERENCE). The reserve is `min(3 s, 10 %)` (`limits.py:25-30`) and covers the re-check
   snapshot, verify, analyse, focus and compose. New edge verification or claim checking after the re-check must fit
   inside it, or it consumes useful time. Otherwise an answer becomes `budget_exhausted` without citations
   (`engine.py:368-373`). Each extra LLM call (traversal choice, entailment) is serialised on a concurrency-1 worker
   and can hit `ai_busy`, which falls back silently to the default or server-only path (`engine.py:188-190,771-775`).
5. **Cache keys** (FACT).
   - `GraphService`: `(generation, version, reader_scope, templates)`, one slot (`graph.py:443-446`).
   - `EntityGraphService`: `(generation, version, reader_scope)`, one slot (`entity_graph.py:839-864`).
   - `LinkService._reverse`: keyed by `version` only, filtered by snapshot on read (`links.py:139-147,197-200`).
   - Actuality is never cached.
   - A pinned-vs-current pair, or two readers, thrash single slots.
   - Any new cache of resolution, path or evidence results must include `reader_scope`, the ontology/schema version,
     the actuality version (if cached together), and the policy/scope (02 §2).
6. **Generation label drift** (FACT). `generation_label` ignores the snapshot (`knowledge.py:189-191`). The coauthor
   idempotency key and the trace use it (`coauthor.py:190-196`; `keys.py:60-63`). INFERENCE: a visibility change
   without a new generation keeps the same key, so an old proposal is reused (R6).
7. **AUD-03** (FACT). `Budget.model_calls` counts *logical* calls (`limits.py:113-117`). `claude_cli.answer()` delegates
   to `stream_answer()` (`claude_cli.py:328-338`), and the harness wrapper double-counts. A physical count is possible
   only at the worker (`claude_worker/runner.py:183-191`).
8. **Semantic traps** (FACT). The `path` direction is ignored (undirected). `references` (WikiLink) and declared
   relations are mixed in one path (`graph.py:363-398`; `GraphFilter` is only by type). The name `describes` exists both
   as a document `RelationType` (`models.py:47`) and as an entity-graph label (`domain/entities.py:74`), which is a
   mixing risk for G1.

---

## 7. Discrepancies

### 7.1 Package assumptions vs code

| # | Package says | Code says | Label |
|---|---|---|---|
| P1 | 02 §1, 01 §1: M13 already orchestrates `explain_graph` on top of M9/M10 graphs | `explain_graph` uses only the **document** graph through `graph_inspect`. No assistant or orchestration module uses `EntityGraphService` or M9 predicates. | FACT (`grep`; `specialists/graph.py`; `assistant_tools.py:757-964`) |
| P2 | 02 §2: one immutable snapshot; do not take a `graph(user)` of another generation | M13 **already** takes a fresh `graph(user)` and fresh `links(user)` inside a pinned workflow | FACT (`assistant_tools.py:768,875`; `graph.py:437`; `links.py:163`) |
| P3 | 02 §3/§5: path up to "the existing limit of 6 steps", 0..K paths, direction semantics | the tool caps at **4**, is **undirected** and returns **one** shortest path; `direction` is ignored for `path` | FACT (`assistant_tools.py:785-787`; `graph.py:54,363-372`) |
| P4 | 02 §3: `reads_from` / `writes_to` semantics to check | these exist only in the entity graph (`domain/entities.py:38-50`); the document graph has `consumes` / `produces` / `depends_on` … (`models.py:41-50`) | FACT |
| P5 | 02 §5: "up to 200 visited nodes / 500 edges" as a starting limit | `NEIGHBOURS_MAX=200` is a **page** size; there is no visited or edge-work cap | FACT (`graph.py:52,331-347`) |
| P6 | 02 §4: adapt `EvidenceItem` / `ClaimInfo` / `LinkInfo` | the claim contract is single-predicate (frequency), claim↔evidence is 1:1, and IDs, support, scope and derivation edges are missing (§2.8) | FACT |
| P7 | 01 §4 G1: traversal chosen by the meaning of the question | in M13 the graph step is rule-based (IDs, «@», titles); only the old tool loop lets the LLM pick graph operations | FACT (`skills.py:134`; `specialists/graph.py:41-125`) |
| P8 | 03 AUD-04: PRE-05 = GET/list | there are also `reject`, Template Studio open/settle, coauthor reuse (`find_open`, lease `get`), and Accept success for non-pinned evidence | FACT (§4.4) |
| P9 | 02 §6: history re-checks all derived data | excluded titles and IDs and gap document IDs in the `answer` text and `workflow` are not covered by `evidence_of`; stored actuality is frozen | FACT (code path) / INFERENCE (exploitability) |
| P10 | 01 §4 G3: actuality via the existing context | it reaches the M13 *synthesis model* and *citations*, but not evidence selection, conflicts or `EvidenceItem` | FACT (§4.1) |
| P11 | 02 §4 "evidence support kinds" incl. `structured_declaration` | that shape exists in M9 `EvidenceRef` (offsets, hash) but is never surfaced to the assistant | FACT (`entity_graph.py:73-87`) |

### 7.2 Project docs and reports vs code

| # | Doc / report says | Code says | Label |
|---|---|---|---|
| D1 | ADR-M13-01 §2.7: "Все шаги читают один закреплённый снимок" | false for graph and link projections, the FTS index, the generation label and the coauthor proposal snapshot (§3.1) | FACT |
| D2 | `docs/DOCUMENT_ACTUALITY.md` §5: the M13 model sees actuality "через тот же SystemToolExecutor" | M13 specialists never hand tool passages to the model. Synthesis gets actuality from `annotate_passages` in the `retrieval=False` branch. The outcome is the same, the reason differs. | FACT (`assistant.py:647-660`; `engine.py:730-766`) |
| D3 | `AUD01_AUD02_REMEDIATION.md` §5: "атрибуция не участвует в отборе цитат live-ответа" | `claims_of` (attribution) drives focus subjects and the predicate branch, and the research scoring and expansion, for frequency questions | FACT (`focus.py:164,175`; `research.py:122,208,222`) |
| D4 | `docs/M13_AI_ASSISTANT.md` §3 lists states incl. `cancelled`, `model_unavailable` | declared and labelled, never assigned | FACT (`engine.py:328-415,496-510`) |
| D5 | `docs/M13_AI_ASSISTANT.md` §3 evidence kinds `unknown / not_checked / conflict` | never emitted as `EvidenceItem`; "not checked" exists only as `GapItem.category` | FACT |
| D6 | `docs/M13_AI_ASSISTANT.md` §3b: graph path "(до 4 шагов)" vs `PATH_DEPTH_MAX=6` | consistent with the tool (4) but not with the package (6) | FACT |
| D7 | `docs/M13_AI_ASSISTANT.md` §2.1: "Каждый вызов строит снимок читателя заново" (tool loop) | true for the old loop; M13 pins **except** graph and links (P2) | FACT |

---

*End of R2. Nothing was written outside this scratchpad. The worktree is unchanged; read-only probes only, run with
`PYTHONDONTWRITEBYTECODE=1`.*
