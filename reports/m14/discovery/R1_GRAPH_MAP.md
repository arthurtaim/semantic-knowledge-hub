# R1 — Graph map for M14.0 «Discovery & Baseline»

- Code inspected: worktree `<worktree>`, branch `feature/m14-0-discovery` = `main 5e96f7e` (code
  identical to release `eb04832`). Read-only; nothing in the worktree or the main checkout was changed
  (`git status --short` empty after the measurement runs).
- Package compared: `M14_Graph_Intelligence_Package/` 01 §3–§4, 02 §1–§3 and §5, 03 §3, 05 (T02–T14, T31–T33, T43–T47).
- Labels: **FACT** = read in code at the cited `file:line` or measured by a command below; **INFERENCE** = my reading
  of consequences, not executed end to end. Paths are relative to `backend/` unless they start with `frontend/`,
  `docs/` or `fixtures/`.
- Package-vs-code discrepancies are marked **[D-n]** and gathered in §8.

---

## 1. Inventory of the two graphs

The code has two **separate** projections of the same reader snapshot. They share the reader-scope digest
(`services/graph.py:401-422`) but have different node, edge, status and path implementations.

### 1a. Document knowledge graph (`services/graph.py`, `api/graph.py`)

| Aspect | What the code does | Where |
|---|---|---|
| Nodes | `GraphNode`: `doc:<document id>` for every document in the reader's snapshot, `template:<id>` for registry templates. Node `kind` comes from the **document type** (`source`→`source_system`, `integration`, `domain`→`semantic_entity`, `dataset`), else `document` | FACT `services/graph.py:96-112`, `148-153`, `56-61`, `178-187` |
| Edges | `GraphEdge` id `edge:<doc>:<type>:<target>`. One edge per (source, type, target); every declaring place is kept in `provenance` (`relations.<type>`, `related_ids`, `body:<line>`) | FACT `services/graph.py:114-130`, `190-219` |
| Edge sources | `relations.<type>` → typed edge; `related_ids` → `references` unless the same target already has a typed relation; an inline WikiLink `[[ID]]` → `references` with `field="body"`. The WikiLink is still added when a typed relation to the same target exists, so a pair can carry both a `depends_on` and a `references` edge | FACT `adapters/knowledge/records.py:91-117`. Measured: 28 such pairs in fixtures (§6) |
| Relation vocabulary | `RelationType`: references, depends_on, consumes, produces, maps_to, derived_from, describes, constrains, supersedes, uses_template. Direction: from the declaring document to each target. `references` cannot be declared in `relations:` | FACT `domain/models.py:34-50`; `domain/schema.py:71-72`, `270-296` |
| Edge "status" | `origin="canonical_metadata"` and `verified=True` for **every** declared edge, whatever the declaring document's status is (draft, in_review, deprecated). `status` is only `active` or `dangling` | FACT `services/graph.py:205-219`. Measured: 4 `depends_on` and 16 `references` edges come from non-approved documents and still have `verified=True` (§6) |
| Template edges | `uses_template` from the `template` field, `origin=verified_registry` | FACT `services/graph.py:220-234` |
| Dangling | A relation whose target is missing from the reader's snapshot is kept in `CanonicalGraph.dangling`, never in `edges`. A target that is hidden and a target that does not exist look the same | FACT `services/graph.py:203-219`; `api/graph.py:237-255` |
| Filters | `GraphFilter`: kinds, statuses, doc types, relations, query; `include_deprecated` defaults to True | FACT `services/graph.py:247-272` |
| Neighbourhood | Bounded BFS with `direction` out/in/both, depth ≤ 2, page ≤ 200, cursor paging | FACT `services/graph.py:316-360`, limits `50-54` |
| Path | `shortest_path`: BFS that returns ONE chain. **Undirected by default**; `directed=True` follows only outgoing edges. Clamp `max_depth ≤ 6`, relation filter, deterministic (edges sorted by id). The only bound is depth — there is no visited-node or examined-edge budget | FACT `services/graph.py:363-398` |
| Visibility | Built from the reader's snapshot. The API answers `404 graph_node_not_found` for both unknown and hidden nodes; `found:false` means «both exist, no path» | FACT `api/graph.py:199-201`, `216-218` |
| Cache | One cache slot, key `(generation, snapshot.version, reader_scope, templates)`. The rebuild runs **synchronously on the event loop** | FACT `services/graph.py:425-446` |
| Generation label | `generation_label(snapshot)` ignores its argument and returns the **current** search generation | FACT `services/knowledge.py:190-192` |
| Links / backlinks | `LinkService.links_in(snapshot, id)`: outgoing links and backlinks, with `via` (inline / related_ids / typed). The reverse-index cache key is `snapshot.version` **only**, not the reader scope | FACT `services/links.py:134-225`, cache `139-149` |
| Retrieval expansion | One hop over typed relations other than `references`, outgoing only, 3 seeds, at most 5 added. Used by `/api/search` (`search.py:81`). **Not** used by assistant passages (`retrieval.py:349-351`) or the `knowledge_search` tool (`assistant_tools.py:659`) | FACT `services/retrieval.py:39-42`, `297-327` |
| Query graph | `/api/graph/query/{trace}`: an answer's sources as temporary `retrieved_for` / `cited_in` edges, external pages re-validated | FACT `api/graph.py:262-375` |
| API | `/api/graph/legend`, `overview`, `nodes/{id}/neighbors`, `path`, `diagnostics`, `query/{trace}`. `max_depth` accepts values up to 100 and is clamped to 6 | FACT `api/graph.py:161-375` |
| Frontend | `pages/GraphPage.tsx` with `lib/graph.ts` (the «Карта знаний» map). `api.graphPath(source, target, maxDepth)` has no `directed` parameter, so the map's path is always undirected | FACT `frontend/src/api/client.ts:752-764` |

### 1b. M9 entity graph (`domain/entities.py`, `services/entity_graph.py`, `api/entity_graph.py`)

| Aspect | What the code does | Where |
|---|---|---|
| Ontology | `skh-entities/1`. Kinds: system, integration, dataset, business_entity, attribute, constraint. Predicates and their domain → range: `exposes` system→integration; `reads_from` / `writes_to` integration→{dataset, system}; `represents` dataset→business_entity; `has_attribute` {dataset, business_entity}→attribute; `applies_to` constraint→{attribute, dataset, integration, business_entity} | FACT `domain/entities.py:15`, `28-57` |
| `describes` | Appears only as a Russian label in `PREDICATE_LABELS`. It is **not** an entity edge. «Document describes entity» exists only as `Entity.provenance` and the detail `documents` list | FACT `domain/entities.py:67-75`; `api/entity_graph.py:573-590`; no `describes` in `services/entity_graph.py` |
| IDs | `ent:<kind>:<KEY>`, key regex `^[A-Z0-9][A-Z0-9_.-]{1,63}$`. The API path pattern is `^ent:[a-z_]{3,20}:[A-Z0-9][A-Z0-9_.-]{1,63}$`. Relation id: `rel:<subject>><predicate>><object>` (deterministic, parseable) | FACT `domain/entities.py:16`, `83-85`; `api/entity_graph.py:47`; `services/entity_graph.py:624` |
| Declaration limits | ≤ 50 entities and ≤ 100 relations per document, ≤ 10 aliases, quote ≤ 500 characters and ≥ 2 words | FACT `domain/entities.py:17-25`, `97-106` |
| Data model | `EvidenceRef` (document, revision, doc status, field, path, section, offsets, excerpt, sha256). `Entity` (kind, key, name, aliases, status, description, scope, provenance). `EntityRelation` (id, s, p, o, status, evidence tuple). `GraphDiagnostic`. `DocRef` (owner, version, reviewed_at, dates, web_url). `EntityGraph` with `by_key`, `by_label`, `out_adj`, `in_adj` and the `_triples` index | FACT `services/entity_graph.py:72-200` |
| Statuses | Projection status is only `verified` (approved document) / `declared` (draft or in_review) / `deprecated`. An entity takes the best status of its sources. A relation takes `worst(best evidence, subject status, object status)`, and each piece of evidence counts no better than the declarations its ends were resolved through. **No `hypothesis` or `draft` status exists in the projection**: `draft` maps to `declared`; `hypothesis` is only a frontend overlay state for M10 candidates | FACT `services/entity_graph.py:49-61`, `412`, `607-621`; `frontend/src/lib/entityGraph.ts:122-136` |
| Reference resolution while building | For each `entity_relations` end: (1) exact key, unless a name or alias of a **better-status** entity matches (DEF-01); (2) a name or alias declared in the same document, if unique; (3) global names / aliases / keys, where only the best status competes. Several hits → `ambiguous_reference` (error, edge dropped); none → `unresolved_reference`. Comparison is case-insensitive, «ё/е» and markup quotes are ignored. **`scope` is stored but not used** | FACT `services/entity_graph.py:434-510`, `519-541`; `domain/entities.py:88-91`, `148`; `docs/ENTITY_GRAPH.md:263-264` |
| `EntityGraph.resolve(label)` | Same rule without the same-document step. Returns `resolved` / `ambiguous` / `unknown` with **all** best-status ids sorted — it never picks the first. It has **no production caller** (tests only) | FACT `services/entity_graph.py:202-219`; grep: callers only in `tests/test_entity_graph*.py` |
| Other resolvers | M10 `Registry.lookup` (key → label, verified entities only) | FACT `services/relationship_discovery/extract.py:622-635` |
| Rejected declarations | `domain_range_violation`, `self_entity_relation`, `entity_quote_negated` (quote denies the relation → edge dropped). `entity_quote_crosses_sentence` → edge kept, quote dropped | FACT `services/entity_graph.py:544-606` |
| Contradictions (DEF-16) | A `verified` relation explicitly denied by another **approved** document → `entity_relation_contradicted` warning naming both documents. The graph does not choose a side | FACT `services/entity_graph.py:655-787` |
| Visibility | Built from the reader's snapshot only, so a hidden document contributes no entity, edge, count or diagnostic. Unknown and hidden ids answer the same `404 entity_not_found` | FACT `services/entity_graph.py:374-376`; `api/entity_graph.py:411-415` |
| `restrict()` | Restricts a projection to visible documents. Used **only** for the stale fallback after a failed rebuild (`stale=True`, `projection_failed`). Otherwise `503 entity_graph_unavailable` | FACT `services/entity_graph.py:794-815`, `845-863` |
| Cache | **One slot**, key `(generation, snapshot.version, reader_scope)`. Two readers with different visibility evict each other. No single-flight lock: concurrent misses each start a build | FACT `services/entity_graph.py:830`, `839-841`, `865`; INFERENCE on thrash and duplicate builds |
| Build placement | `asyncio.to_thread(builder, …)` on the **default** executor. This is not `services/offload.py` and has no admission bound | FACT `services/entity_graph.py:844` |
| Fingerprint | sha256 of the JSON of all entities, relations and diagnostics. Recomputed on **every** `GET /entities` request, on the loop | FACT `services/entity_graph.py:221-231`; `api/entity_graph.py:545` |
| Per-request view | `_View` filters by status (default `verified` only; `all` widens) and predicate, keeping relations whose two ends both pass. It also builds degrees and undirected adjacency | FACT `api/entity_graph.py:289-295`, `325-352` |
| Per-request provenance | `merged_approvals` (the MR that approved a revision) is looked up for **all** documents of the graph on detail, neighbours and path | FACT `api/entity_graph.py:465-469`, `560`, `612`, `680` |
| Neighbours | Undirected BFS (no in/out parameter), depth ≤ 2, page ≤ 200, cursor with exactly-once edge paging | FACT `api/entity_graph.py:598-648`, limits `52-55` |
| Path | BFS inside the **route handler**, not a service function. ONE shortest path; `directed=False` by default; `max_depth ≤ 6`; `status=` may widen to declared/deprecated/all, so one path can mix statuses; `predicate=` filter. Depth is the only bound | FACT `api/entity_graph.py:651-693` |
| Diagnostics | `/diagnostics`: every diagnostic of the reader's projection with per-code counts. Per-entity diagnostics are in the detail view | FACT `api/entity_graph.py:696-707`, `591` |
| Writes | `/preview` writes nothing; `/proposals` creates an ordinary UPDATE draft (`create_proposal`) | FACT `api/entity_graph.py:787-825` |
| Flags | `ENTITY_GRAPH_ENABLED=true` and `RELATIONSHIP_DISCOVERY_ENABLED=true` by default | FACT `config.py:184-185` |
| Frontend | `EntityGraphPage.tsx` calls `api.entityPath(id, target, status, predicate)` with **no `directed`**. Path steps are rendered as «A — predicate → B» **without per-edge status**. The «not found» text says «Подтверждённого пути нет (до 6 шагов)» even when `status=all` is on | FACT `frontend/src/api/client.ts:768-777`; `frontend/src/pages/EntityGraphPage.tsx:473-480`, `590-601` |
| Other consumers | M12 impact (`services/impact.py:52`, `633-649`, `1347`), M8 onboarding relations, M10 discovery | FACT grep `app/**` |

---

## 2. M10 relationship discovery

| Aspect | What the code does | Where |
|---|---|---|
| Candidate | `Candidate`: source document, revision, status, subject/object `Endpoint` (label, kind, resolution, entity_id, candidates, proposed_key), predicate, section, offsets, excerpt, sha256, method `rule` or `model`, certainty `explicit` or `uncertain`, confidence and model metadata. `triple_key = subject.ref \| predicate \| object.ref` | FACT `services/relationship_discovery/extract.py:647-685` |
| Resolution | `Registry.from_graph`: **only `verified` entities** resolve. `lookup`: exact key, then label; several → `ambiguous`; none → `unknown` / new proposed key | FACT `extract.py:601-635` |
| Checks | Quote in the text; both names inside it; the verb of exactly this predicate, nearest the object; one sentence (`crosses_sentence`); clause boundary (`out_of_clause`); negation or refutation → a `Negative`, not a candidate (`statement_denied`); condition or question → `uncertain`; ontology domain/range | FACT `extract.py:478-511`, `766-783`, `1121-1160`; `docs/RELATIONSHIP_DISCOVERY.md:94-99` |
| Bounds | ≤ 1 Mi characters per document, ≤ 64 names per sentence, 10 s per document. Runs on one dedicated worker thread | FACT `extract.py:721-734`; `relationship_discovery/offload.py` |
| Conflicts | `negation`; `opposite_direction` (the **only** code that states flow semantics: «X reads from Y is Y → X, X writes to Y is X → Y»); `competing_constraint` | FACT `services/relationship_discovery/conflicts.py:26-28`, `112-133` |
| Storage | App-state SQLite: `rd_runs`, `rd_candidates`, `rd_negatives`, `rd_events`, `rd_suppressions`, `rd_superseded`; schema version 2 | FACT `store.py:26-34`; `docs/RELATIONSHIP_DISCOVERY.md:135-150` |
| States | Stored: `pending_review`, `accepted_for_submission`, `rejected`, `needs_more_evidence`, `stale`, `submitted`. Computed: `stale` (source revision changed), `draft_rejected` (draft closed without merge), `materialized_verified` (the reader's graph holds a `verified` relation with evidence from the source document) | FACT `store.py:27-34`; `service.py:581-605` |
| Promotion | accept → preview (`preview_fingerprint`) → submit → ordinary UPDATE draft with an `entity_relations` declaration and quote → review → merge → sync → the projection rebuilds. Hypotheses are **never edges** of either graph | FACT `docs/RELATIONSHIP_DISCOVERY.md:66-80`; `services/entity_graph.py:374` builds only from snapshot declarations |
| How they appear | Only through `/api/relationship-discovery/*` and the opt-in overlay «Показать гипотезы» on the entity map (dashed, `hyp:` ids, hidden ends as «скрытая сущность»). Not in the path and not in the verified neighbourhood | FACT `frontend/src/pages/EntityGraphPage.tsx:144-189`; `frontend/src/lib/entityGraph.ts:125-163` |
| Minor | `_store_candidate` reports `already_verified` when a relation with evidence from the same document exists **at any status** (it does not check `status == "verified"`) | FACT `service.py:538-541`; INFERENCE: harmless today (declared ⇒ the document already declares it) |

---

## 3. M13 `explain_graph` and graph tools

### 3.1 Flow

1. **Skill selection is explicit.** M13 skills are `SkillDefinition(runner="orchestrate")` built from
   `RUNTIME_SKILLS`. The client sends `skill_id` and the server never routes to them by itself. They exist only while
   `M13_ORCHESTRATION_ENABLED` is on (default off; on at the stand per the package).
   FACT `domain/skills.py:221-236`; `domain/models.py:613`; `config.py:176`; `container.py:659-680`.
2. **Descriptor.** `explain_graph` v1.0: `allowed_tasks=(graph_analysis, research)`,
   `allowed_tools=(graph_inspect, knowledge_search, catalog_query)`, **`model_planning=False`**. The plan is therefore
   always the default one: a single step `graph_analysis`, and the `research` task is never planned.
   FACT `orchestration/skills.py:122-137`; `engine.py:152-159`.
   `research_compare` and `gap_audit` allow `graph_analysis` and may get it from a model plan.
   FACT `orchestration/skills.py:111-114`, `165-171`.
3. **Pinned snapshot.** The workflow pins `plan.snapshot` in `ToolContext.pinned` and restricts tools to the skill's
   allowlist. FACT `engine.py:279-288`.
4. **`graph_analysis` specialist** (`orchestration/specialists/graph.py`):
   - Focus documents, **no LLM and no entity resolution**: document IDs matched by `DOC_ID_RE` in the question, then
     the «@» documents, otherwise `knowledge_search` plus a word-overlap title score. At most 2 focus documents.
     FACT `specialists/graph.py:27-29`, `41-69`; `specialists/research.py:20`, `82-111`.
   - Two focus documents → `graph_inspect {operation: path}`; one → `graph_inspect {operation: links, direction: both, limit: 12}`.
     FACT `specialists/graph.py:94-125`.
   - For each link, the candidate quote is the first sentence of the source that names the target id, or of the target
     that names the source, plus one best quote per focus document. FACT `specialists/graph.py:32-38`, `126-149`.
   - The «not found» text says «(до 4 шагов)». FACT `specialists/graph.py:108`.
5. **`graph_inspect` executor** (`services/assistant_tools.py:741-964`):
   - **`links`**: `LinkService.links(ctx.user, id)` reads the **current** snapshot, not the pinned one, although
     `links_in(snapshot, …)` exists. FACT `assistant_tools.py:875`; `links.py:162-171`.
   - **`neighbours` and `path`**: `GraphService.graph(ctx.user)` is the **current** graph. The pinned snapshot is used
     only to find the document and in the `visible()` filter. FACT `assistant_tools.py:758-775`.
   - **`path`**: `max_depth=4` hard-coded and **undirected** (no `directed` argument). The relations filter is optional.
     FACT `assistant_tools.py:785-787`; `domain/assistant_tools.py:112-125`.
   - **No `allowed_statuses` filter** on links, neighbours or path nodes. Draft, in_review and deprecated documents
     appear as link ends; only their quotes are later dropped by the validator. FACT `assistant_tools.py:757-964`
     (no use of `ctx.allowed_statuses`).
   - Row `"confirmed": edge.verified` (always True) and `"origin": "canonical_metadata"`. For `links`, `status` is the
     **other end's** document status; path rows carry **no status**.
     FACT `assistant_tools.py:746-755`, `884-897`, `912-925`.
6. **Engine assembly.** Each `LinkDraft` becomes `LinkInfo(declared = relation != "references", via, direction, status, evidence_id)`.
   FACT `engine.py:574-585`; `domain/workflow.py:205-218`.
   - The validator re-checks **only candidate quotes**: pinned vs current revision, status, verbatim match.
     **Links are not re-validated.** FACT `orchestration/validator.py:42-91`; `engine.py:356-377`.
   - `focus` keeps all links when the skill is about links (`explain_graph`) or when the question has link stems
     («связ», «ссыл», «завис», «граф», «пут» …). FACT `engine.py:397-402`; `focus.py:60-74`, `92-115`, `213-226`.
   - Graph `SystemFact`s become `system_facts` with provenance. FACT `engine.py:458-466`.
7. **Plain chat.** `graph_inspect` is in `READ_TOOLS`, offered to the LLM tool loop when the provider has
   `supports_tools` (`claude_cli` and `openai_compatible` yes, `mock` no). There `ToolContext` has **no `pinned`**
   snapshot. FACT `domain/assistant_tools.py:38`, `288-295`; `services/assistant.py:316-329`, `444-448`;
   `adapters/ai/mock.py:176`, `claude_cli.py:219`, `openai_compatible.py:412`.

### 3.2 Tool registry and skill narrowing

- **Tools.** `ToolName` = catalog_query, knowledge_search, graph_inspect, templates_inspect, drafts_propose, work_inspect.
  Strict pydantic arguments: `extra=forbid`, `Literal`s, bounds. FACT `domain/assistant_tools.py:30-46`, `48-51`, `209-242`.
- **Graph arguments.** `GraphInspectArgs`: `operation ∈ {links, neighbours, path}`, `document_id`, `target_id`,
  `direction`, `relations` (RelationType ≤ 10), `depth` 1–2, `limit` 1–50. **No entity operations exist.**
  FACT `domain/assistant_tools.py:112-125`.
- **Narrowing.** `READ_ONLY_TOOLS` frozenset; each `RuntimeSkill.__post_init__` refuses a tool outside it;
  `ToolContext.allowed_tools` narrows `available()`, and every call is validated against `available()`.
  FACT `orchestration/skills.py:16`, `94-98`; `assistant_tools.py:211-220`; `specialists/__init__.py:128-137`.
- **Wiring.** `SystemToolExecutor(knowledge, links, graph, templates, …)` takes **no entity graph**, and the M13
  `services` dict has `graph` and `links` but no `entity_graph`. FACT `container.py:643-679`.
- **The entity graph is not reachable** from any LLM tool, specialist, retrieval or assistant module (grep over
  `services/assistant*.py`, `orchestration/`, `services/retrieval.py`; only the API, impact, onboarding and M10 use it).
  `docs/ENTITY_GRAPH.md:265` says so too.
- **Budget.** ≤ 10–12 tool calls, ≤ 4 model rounds, ≤ 2 parallel steps, depth 1, ≤ 12 sources, 24 000 context
  characters, 45 s wall time, 10 s per tool, a finalize reserve. FACT `orchestration/limits.py:14-44`.
- **History.** Re-checking a stored answer collects document ids from citations, `system_facts` items (`a→b` split)
  and filters. `ent:` / `rel:` ids would not be recognised.
  FACT `services/conversations.py:586-627`, `955-963`; INFERENCE for future entity facts.

---

## 4. Predicate semantics

| Predicate | Graph | Stored arrow (subject → object) | Allowed kinds | What it means (direction of data or meaning) | Where |
|---|---|---|---|---|---|
| `reads_from` | entity | I → S | integration → dataset \| system | Data flows **S → I**, opposite to the stored arrow | FACT `domain/entities.py:49`; `conflicts.py:26` |
| `writes_to` | entity | I → T | integration → dataset \| system | Data flows **I → T**, same as the arrow | FACT `domain/entities.py:50`; `conflicts.py:26` |
| `exposes` | entity | Sys → I | system → integration | «System provides the integration» — a provision relation, not a data-flow edge | FACT `domain/entities.py:48`; INFERENCE on meaning |
| `represents` | entity | DS → BE | dataset → business_entity | Semantic | FACT `domain/entities.py:51` |
| `has_attribute` | entity | DS/BE → A | {dataset, business_entity} → attribute | Structural | FACT `domain/entities.py:52` |
| `applies_to` | entity | C → X | constraint → {attribute, dataset, integration, business_entity} | Normative | FACT `domain/entities.py:53-56` |
| `describes` | **document** graph (typed `relations.describes`, 16 edges in fixtures); the entity-level «document describes entity» is provenance only | doc → doc | — | **[D-1]**: the same word means two different things | FACT `domain/models.py:47`; `domain/entities.py:74` |
| `references` | document | declaring doc → target (`related_ids` or WikiLink); backlink = incoming | — | A mention, **not** a dependency | FACT `records.py:95-117`; `domain/workflow.py:208-209`; `assistant_tools.py:84-86` |
| `depends_on` | document | declaring doc → target | — | Typed dependency declared by people | FACT `domain/models.py:37`, `42` |
| `consumes` / `produces` | document | integration doc → source doc | — | Doc-level analogue of reads/writes (e.g. DEMO-INT-001 consumes DEMO-SRC-002, produces DEMO-SRC-007) | FACT measured §6 |

**Answering «what flows from S to T».** The answer needs two **entity** edges, `I reads_from S` and `I writes_to T`,
read as the derived flow S → I → T.

- The stored arrows both leave I. A `directed=True` path S → T therefore **cannot be found**.
  FACT, measured on fixtures: `SYS-ARIS → SYS-CAT` directed = `found=False`.
- The undirected path finds S–I–T, and **equally** T–I–S. Undirected search cannot tell «flows into T» from
  «flows out of T». FACT, measured: CAT → ARIS undirected = the same two edges reversed.
- No code derives a flow from two edges. Only M10 `OPPOSITE` encodes flow direction. FACT `conflicts.py:26-27`.
- Fixtures hold exactly 3 such derived flows: ARIS → INT-ARIS-CAT → CAT (verified), ARIS → INT-ARIS-NIGHTLY → CAT
  (deprecated), CATIA → INT-CATIA-CAT → CAT (verified). FACT (§6).

**Transitivity and conflation.**

- No code **materializes** a transitive or derived edge. FACT: both path functions return stored edges only
  (`graph.py:393-398`; `api/entity_graph.py:681-693`); retrieval expansion is one hop (`retrieval.py:305-326`).
- Both path searches compose **any** allowed predicates, in **either** direction by default, with no rule about how
  they combine. Example: `ATTR-PROCESS-ID → SYS-CAT` = has_attribute⁻¹, applies_to⁻¹, applies_to, writes_to.
  FACT (§7 NC-05).
- `references` vs `depends_on` is kept apart in the labels and in `LinkInfo.declared`. FACT `engine.py:580`.
  But `graph_inspect` path and neighbours mix both by default (no relations filter), and edges declared in
  non-approved documents carry `verified=True` / `confirmed=True`. FACT `graph.py:209-211`; `assistant_tools.py:752`.
  The answer composer therefore relies on the LLM and the UI label to keep them apart. INFERENCE.

---

## 5. Package operations (02 §3) vs what exists

| Op | Document graph today | Entity graph today | Reuse point | Gap / required change (extension point only) |
|---|---|---|---|---|
| **resolve** | `snapshot.get(id)` (exact id); `LinkService.title_candidates` (exact title or alias) `links.py:151-160`; focus by `DOC_ID_RE` + title score | `EntityGraph.resolve` `entity_graph.py:202-219` (status-aware, all candidates, unused); M10 `Registry.lookup` `extract.py:630-635`; API `q=` substring `api/entity_graph.py:521-531` | `EntityGraph.resolve` | Not exposed as a tool; no `kind` / `scope` parameter; **scope is ignored** **[D-2]**; result has no labels, status or kind payload. Extension points: new args model in `domain/assistant_tools.py`, a method in `SystemToolExecutor`. Hidden-safe by construction (built per reader) |
| **neighbors** | `services/graph.neighbours(direction=…)` + `graph_inspect links / neighbours` | Route-level BFS `api/entity_graph.py:598-648` (undirected only); `out_adj` / `in_adj` exist `entity_graph.py:183-197` | `EntityGraph.out_adj/in_adj`, `_View` status/predicate filter | Entity side has no in/out parameter and no service-level function (logic sits in the route); `partial` / cursor exist. Needs a pure function next to `build_entity_graph` reusing `_View` semantics |
| **path** | `shortest_path(directed, flt)` `graph.py:363-398`; tool = depth 4, undirected | Route-level BFS `api/entity_graph.py:651-693` (`directed` flag, status mix) | Both BFS cores | One path only (package: ≤ 3); no visited / examined-edge budget (package: 200 / 500) **[D-3]**; no data-flow mode (reads_from inverted) **[D-4]**; tool cap 4 ≠ API cap 6 **[D-5]**; status may mix (`status=all`); per-edge evidence not attached in the doc tool |
| **entity_documents** | — | Detail `documents` + `provenance` (declaring documents only) `api/entity_graph.py:573-590`; impact `_entity_references` `impact.py:1347` | Entity detail, impact | No «mentions» index: only declarations plus the first whole-word mention offsets (`entity_graph.py:349-371`). Declaration vs mention is not distinguishable beyond that |
| **evidence_lookup** | Edge id deterministic, `provenance` field list; no lookup endpoint | `EntityGraph.relation(s, p, o)` `entity_graph.py:199-200`; `rel:` id parseable `:624`; `EvidenceRef` with offsets and `snippet_hash` | `relation()`, `snippet_hash`, `DocRef.revision` | No lookup by id; revision-drift re-check exists only for M13 quote candidates (`validator.py:67-71`) and M10 candidates, not for graph edges / links |
| **diagnostics** | `/api/graph/diagnostics` (counts, dangling, orphans) | `/api/entity-graph/diagnostics` + per-entity in detail | Both | Not a tool; per-reader by construction; `restrict()` drops stale diagnostics naming hidden documents (`entity_graph.py:807-811`) |

**Cross-cutting changes needed (extension points, no new classes designed here).**

- **Pin the graph to the workflow snapshot.**
  - `EntityGraphService.graph(user)` and `GraphService.graph(user)` both take a **fresh** snapshot
    (`entity_graph.py:834-836`, `graph.py:436-439`).
  - M14 needs a «graph for this snapshot» entry on each service. It can reuse the same cache key, which already
    includes `reader_scope`.
  - `graph_inspect` must also use `links_in(pinned)` instead of `links(user)`.
  - This is the package's 02 §2 requirement; today it is **not met** for graph tools **[D-6]**.
- **Wire the entity graph into `SystemToolExecutor`** (`container.py:643-666`) and into the M13 `services` dict.
  Add the operation(s) to `READ_TOOLS` / `READ_ONLY_TOOLS` and `TOOL_DESCRIPTIONS`, and to the skill allowlists that
  should get them (`orchestration/skills.py:113`, `133`, `170`).
- **Additive contract fields.** `LinkInfo` / `EvidenceItem` / `ClaimInfo` (`domain/workflow.py:86-121`, `205-218`)
  have no edge-status, kind, edge-id or derived-chain field. `EvidenceKind` already has `inference` with `premises`
  (`domain/workflow.py:31`, `104`).
- **History re-check.** `conversations.evidence_of` (`conversations.py:586-627`) must learn the evidence documents
  behind entity facts.
- **Focus selection.** The `graph_analysis` focus (regex plus title words) is the keyword routing the package G1
  forbids extending. Entity choice should come from the LLM plan plus `resolve` — an owner/ADR decision, since
  `explain_graph` has `model_planning=False`.

---

## 6. Cost and complexity (measured)

**Commands** (read-only; the script loads `fixtures/knowledge` through `LocalKnowledgeRepository._refresh_sync`, the
same entry as `app/tools/kb_validate.py:39-40`):

```bash
cd <worktree>/backend
PYTHONPATH=. ../.venv/bin/python \
  <scratch>/m14/measure_graphs.py \
  ../fixtures/knowledge   # raw output: measure_graphs.out.json in the same folder
```

Further inline read-only probes (entity listing, warm timing, path replication, scale probe) used the same imports.
Machine: developer Mac, single process, no load control. These are indicative numbers, not a baseline under load.

### 6.1 Graph sizes on `fixtures/knowledge`

**Corpus.** 83 documents: 73 approved, 4 in_review, 3 draft, 3 deprecated.

**Document graph: 83 nodes, 326 edges, 0 dangling.**

| Breakdown | Counts |
|---|---|
| Node kinds | document 40, integration 19, source_system 12, semantic_entity 9, dataset 3 |
| Edges by type | references **241**, depends_on 34, describes 16, consumes 8, constrains 7, derived_from 7, maps_to 4, produces 4, uses_template 3, supersedes 2 |
| `references` by origin | related_ids only 157, WikiLink only 35, both 49 |
| Edges from non-approved declarers (all with `verified=True`) | depends_on: draft 1, in_review 3; references: in_review 9, draft 4, deprecated 3 |
| Pair shape | 28 pairs carry both `references` and a typed edge; 0 reciprocal typed pairs; 0 self-loops |
| Highest degree | DEMO-SEM-002 (20), DEMO-INT-001 (19) |

**Entity graph: 11 entities, 11 relations, 0 diagnostics.**

| Breakdown | Counts |
|---|---|
| Entity kinds | system 3, integration 3, constraint 2, dataset 1, attribute 1, business_entity 1 |
| Entity statuses | verified 9, declared 1, deprecated 1 |
| Relations by predicate and status | reads_from 3 (2 verified, 1 deprecated); writes_to 3 (2 verified, 1 deprecated); applies_to 3 (2 verified, 1 declared); has_attribute 1 verified; represents 1 verified; **exposes 0** |
| Evidence | 11 of 11 pieces carry a quote |
| Sources | relations declared in 6 documents (DEMO-INT-001/003/004/017/018, DEMO-SEM-009); entities declared in 9 |
| Ambiguity | **no label shared by two entities**; one scoped entity (ATTR-PROCESS-ID scope DATASET-PROCESS-OVERVIEW) |

### 6.2 Timings and memory

| Measurement | Result |
|---|---|
| Snapshot load + parse (once) | 482 ms |
| `build_canonical_graph` | median **2.8 ms** (min 2.4, max 4.9, n=20); peak 174 KiB |
| `build_entity_graph` | warm median **45 ms** (min 39, p90 56, max 67, n=30); cold run of 20 median 115, max 576 ms; peak 259 KiB |
| — contradiction scan inside it | median 36 ms. The doc says «≈ 17 ms» (`docs/ENTITY_GRAPH.md:128`); the difference is machine-dependent, not a regression claim |
| `fingerprint()` | 0.39 ms |
| Doc-graph `shortest_path` | 1 560 pairs (40×39, depth 6) in 178 ms ≈ 0.11 ms per call; all pairs connected |

### 6.3 Scale probe (synthetic, in memory)

One hub system, N integrations reading from it and writing to 10 sinks; the target is unreachable; the route BFS loop
was copied 1:1.

| E / V | Index build | `_View` | BFS depth 6 | Visited / examined | `fingerprint()` |
|---|---|---|---|---|---|
| 2 000 / 1 012 | 2 ms | 1 ms | 1 ms | 1 011 / 4 000 | 45 ms |
| 20 000 / 10 012 | 42 ms | 8 ms | 9 ms | 10 011 / 40 000 | 293 ms |
| 100 000 / 50 012 | 216 ms | 46 ms | 56 ms | 50 011 / 200 000 | **1 428 ms** |

- The depth-only bound visits the **whole component** (FACT). The package's 200-node / 500-edge work caps do not
  exist **[D-3]**.
- The largest per-request cost at scale is `fingerprint()` on every `/entities` list call, on the loop
  (`api/entity_graph.py:545`). INFERENCE: it should be cached with the projection.

### 6.4 Where CPU work runs

| Work | Where | Bound |
|---|---|---|
| Doc graph rebuild | **Event loop**, synchronous (`graph.py:444-445`) | Single slot, rebuilt per generation or scope change |
| Entity graph rebuild | `asyncio.to_thread` on the default pool (`entity_graph.py:844`) | No admission limit, no single-flight; a single-slot cache means two readers with different visibility alternate rebuilds (INFERENCE) |
| `_View` + BFS + fingerprint + approvals | Event loop, per request (`api/entity_graph.py:461-693`) | Depth only |
| `graph_inspect` | Event loop (`assistant_tools.py:757-964`) | 10 s `wait_for` per call (`specialists/__init__.py:141-148`). `wait_for` cannot interrupt synchronous CPU work; the call only fails after it returns (INFERENCE) |
| `services/offload.py` | 2 workers, used only by authoring, metadata, proposals, ai_workflows and template_apply (grep). **Not by any graph code** | — |
| M10 extraction | Own single worker (`relationship_discovery/offload.py`) | `ExtractionBounds` |

---

## 7. Graph negative controls to freeze in the baseline (synthetic fixtures)

All are on `fixtures/knowledge` (`synthetic: true`) unless noted. «Observed now» is a FACT from the probes; «Expected»
is the M14 contract behaviour.

| ID | Class (package T-id) | Concrete fixture | Observed now | Expected |
|---|---|---|---|---|
| NC-01 | WikiLink ≠ dependency (T08) | `DEMO-GOV-001` → `DEMO-INT-013`: only a WikiLink, body line 64 «[[DEMO-INT-013]] (`approved`) — инкрементальная загрузка каждые 6 ч»; no typed relation either way | Edge `references`, provenance `body:64`; `LinkInfo.declared=false` | «Зависит ли DEMO-GOV-001 от DEMO-INT-013?» → no declared dependency, only a reference. Existing twin: `fixtures/m13_1_relations` `M131-REL-002` |
| NC-02 | Typed and WikiLink on one pair (T08/T25) | `DEMO-INT-002` → `DEMO-INT-001`: both `depends_on` and `references` | Two edges, two provenances | The dependency claim cites `relations.depends_on`, not the WikiLink line; one pair, two separate evidence kinds |
| NC-03 | Storage arrow vs data flow (T06) | `ent:system:SYS-ARIS`, `ent:integration:INT-ARIS-CAT`, `ent:system:SYS-CAT`; quotes in `DEMO-INT-001` `entity_relations[0..1]` | Path ARIS→CAT undirected = [INT reads_from ARIS, INT writes_to CAT]; **directed = found:false**; CAT→ARIS undirected = the same edges | «Кто передаёт данные в SYS-CAT?» → ARIS → INT-ARIS-CAT → CAT marked **derived from two edges**, both quotes. «Что передаёт данные в ARIS?» → no confirmed incoming flow (no `writes_to SYS-ARIS`), never the reversed path |
| NC-04 | Reversed direction in the doc graph (T07/T10) | `DEMO-SRC-007` (Data Catalog) → `DEMO-SRC-002` (ARIS) | Directed path = [SRC-007 **references** INT-001 (related_ids), INT-001 **consumes** SRC-002]; undirected = [INT-001 produces SRC-007, INT-001 consumes SRC-002] | Never «Catalog supplies ARIS»; the references hop is not a flow; the flow reading is SRC-002 → INT-001 → SRC-007 |
| NC-05 | Path ≠ transitive relation (T09/T10) | (a) `SYS-CATIA` → `SYS-ARIS` (entity, undirected); (b) `ATTR-PROCESS-ID` → `SYS-CAT` | (a) 4 hops via SYS-CAT: two integrations both **writing into** Catalog; (b) has_attribute⁻¹, applies_to⁻¹, applies_to, writes_to | A path is a sequence of edges: no CATIA→ARIS flow, no «attribute is written to Catalog» claim; the meaning of each edge explained |
| NC-06 | Chain without a direct edge (T09) | `DEMO-PROC-002` depends_on `DEMO-INT-016` depends_on `DEMO-GOV-009`; also `DEMO-GOV-011` → `DEMO-GOV-001` → `DEMO-GOV-009` | Directed `depends_on` path found; **no direct PROC-002→GOV-009 edge** (checked) | Path A–B–C shown; no stored or claimed A→C edge; «косвенно, через B» marked as inference |
| NC-07 | Declared (draft) shown as verified (T11) | `ent:constraint:RULE-ARIS-HOURLY` applies_to `INT-ARIS-CAT` (declared; `DEMO-INT-017` draft) vs `RULE-ARIS-VALIDATION` applies_to `INT-ARIS-CAT` (verified; `DEMO-INT-003`) | Default `verified` view hides HOURLY (404 / absent); `status=declared,verified` path mixes declared + verified edges; the UI path list shows no per-edge status | «Какие правила применяются к ARIS → Catalog?» → only RULE-ARIS-VALIDATION as fact; HOURLY only on explicit request, marked «объявлено в черновике» |
| NC-08 | Non-approved document inside a doc-graph path (T11) | `DEMO-PROC-004` → `DEMO-GOV-001` | Tool-style path (undirected, ≤ 4) = [PROC-004 depends_on **GOV-012 (in_review)**, GOV-001 **references** GOV-012]; both rows `confirmed:true`; directed depends_on path also goes through GOV-012 | In approved-only mode the path is marked as running through an unapproved document, or refused; the second hop is a reversed reference, not a dependency |
| NC-09 | Deprecated in a flow (T11/T15) | `ent:integration:INT-ARIS-NIGHTLY` (`DEMO-INT-018` deprecated) reads_from SYS-ARIS, writes_to SYS-CAT; `DEMO-INT-001` supersedes `DEMO-INT-018` | `status=all`: NIGHTLY→CAT path via a deprecated edge; default: NIGHTLY = 404 | «Через какие потоки ARIS попадает в каталог?» → current: INT-ARIS-CAT; NIGHTLY only as historical, labelled |
| NC-10 | Hidden document in a path (T04/T33) | Snapshot without `DEMO-GOV-012`; or snapshot without `DEMO-INT-001` (entity) | (a) Doc path PROC-004→GOV-001 (≤ 4) re-routes through 4 hops [PROC-002 references PROC-004 → …]; GOV-012 appears only as `dangling` from visible declarers, identical to a non-existent id. (b) Entity: INT-ARIS-CAT vanishes; only the deprecated NIGHTLY flow remains; `unresolved_reference` in DEMO-INT-003 / DEMO-INT-017 with the label as written in the visible YAML | No hidden id, title, count or quote; no «dependency» claim from the detour; with INT-001 hidden the answer must not present the deprecated flow as current; differential test against a world where the document never existed |
| NC-11 | Ambiguous alias (T03) | `fixtures/m13_1_relations/knowledge/SYN-RTEN-001.md`: `DATASET-RELP-DEMO` and `DATASET-RELQ-DEMO` both named «Витрина REL»; text «Интеграция INT-RELP-DEMO пишет в Витрина REL.» | `resolve("Витрина REL")` = `ambiguous` [both ids] | ambiguous, both candidates, none picked. **`fixtures/knowledge` has no ambiguous label** (FACT); the package's «STAGE» case exists only inside tests (`tests/test_entity_graph.py:175-181`) → a new synthetic fixture is needed for T03 on the main corpus |
| NC-12 | Unknown (T05) | `fixtures/knowledge` | `resolve("STAGE")` = `unknown` | unknown; no invented entity or edge |
| NC-13 | Natural-language near-ambiguity (T02/T45) | «поток ARIS»: INT-ARIS-CAT (verified, alias «поток ARIS в каталог») vs INT-ARIS-NIGHTLY (deprecated) | Exact `resolve` matches neither label | Agent asks or lists both with status; never silently picks the deprecated one; INFERENCE: tests the LLM side, not `resolve` |
| NC-14 | Negation / condition is not an edge (T20/T21) | `SYN-RTEN-001`: «INT-RELJ-DEMO не пишет в DATASET-RELJ-DEMO», «Если окно обслуживания открыто, INT-RELK-DEMO пишет в DATASET-RELK-DEMO» | Not entity edges (only 2 entities declared there, 0 relations); M10 makes them Negative / uncertain | No graph fact; a text answer keeps the polarity and the condition |

Mutation hooks for these controls (to prove RED):

- set `directed=True` → `False` in a flow tool;
- drop the status filter in `_View`;
- remove `visible()` / pinning in `graph_inspect`;
- treat `references` as `declared` in `engine.py:580`.

---

## 8. Package assumptions vs code — discrepancies

| # | Package says | Code says |
|---|---|---|
| D-1 | «`describes` — производное отношение документа» (02 §3) | At entity level it is **not** materialized (provenance only). `describes` is also a **declarable document-graph type** (`relations.describes`, 16 edges in fixtures). Two meanings of one word must be kept apart (`domain/models.py:47`; `domain/entities.py:74`) |
| D-2 | Use «scope» for resolution (01 G1; T03) | `scope` is stored and shown but never used to disambiguate (`docs/ENTITY_GRAPH.md:263-264`; resolution code `entity_graph.py:495-510`). T03 «две STAGE с разными scope → ambiguous» holds only *because* scope is ignored |
| D-3 | «до 200 посещённых узлов и 500 проверенных рёбер», «не более 3 путей» (02 §5) | No visited or examined cap anywhere; depth is the only bound; exactly 1 path (`graph.py:363-398`; `api/entity_graph.py:651-693`) |
| D-4 | Path «direction semantics» (02 §3) | `directed` = stored arrow only. Data-flow direction (`reads_from` inverted) exists only in M10 `OPPOSITE` (`conflicts.py:26`); directed S→T flow is unfindable |
| D-5 | «путь до существующего лимита 6 шагов» (02 §5) | 6 in both APIs, but the **LLM / M13 tool path is 4**, undirected (`assistant_tools.py:786`; `specialists/graph.py:108`) |
| D-6 | One pinned snapshot; «не брать несогласованный `graph(user)`» (02 §2) | `graph_inspect` calls `GraphService.graph(user)` / `LinkService.links(user)` on the **current** snapshot inside a pinned workflow (`assistant_tools.py:768`, `875`). The generation label is the current one regardless of the snapshot (`knowledge.py:190-192`). Links are not re-validated (`validator.py`) |
| D-7 | «M13 уже имеет … `explain_graph`» implies graph-aware reasoning over the M9 graph (01 §1; 02 §1) | `explain_graph` uses **only the document graph**; the entity graph is reachable by no tool or specialist (`docs/ENTITY_GRAPH.md:265`; grep). Focus is regex + title words; `model_planning=False` |
| D-8 | Statuses «declared / verified / deprecated / hypothesis / draft» | The projection has 3 statuses; draft maps to declared; hypothesis lives only in the M10 store and the UI overlay (`entity_graph.py:49-61`; `lib/entityGraph.ts:122`) |
| D-9 | Cache must include policy/scope (02 §2) | Both projections key on `reader_scope` (OK). `LinkService` reverse-index cache keys on `snapshot.version` only (`links.py:139-149`); INFERENCE: possible incomplete backlinks for a second reader, no leak (filtered at `links.py:196-197`) |
| D-10 | «Длительные CPU-операции не в event loop; ограничить допуск» (02 §5) | Doc graph rebuild, entity `_View` / BFS / fingerprint and `graph_inspect` run on the loop. Entity rebuild uses `to_thread` without admission or single-flight. `offload.py` is unused by graph code |
| D-11 | Graph edges carry approval status | Doc-graph edges are `verified=True` / `confirmed=True` even when declared in draft, in_review or deprecated documents (`graph.py:209-211`) — 20 such edges in fixtures |
| D-12 | Existing graph eval as a baseline | knowledge-eval graph cases check path **existence and length** only, undirected, no type or direction (`evaluation/knowledge_eval.py:339-366`). The M13.1 R6.3 graph gold (`fixtures/m13_1_relations/eval/gold_cases.jsonl`, 5 cases) is document-graph only. **No entity-graph eval exists** |
