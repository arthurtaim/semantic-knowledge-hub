---
id: SKH-ARCHITECTURE
type: architecture
status: current
milestones: [M0, M4, M5, M8, M9, M10, M11, M12, M13, M13.1, M14]
components: [knowledge, search, assistant, graph, governance, authoring, integrations, ai-providers, tracker-sync, speech, security]
tags: [topology, adapters]
reviewed_at: 2026-12-09
reviewed_commit: 5e96f7e
---

# Architecture and technology decisions

## 1. Topology (as implemented, M4.6 + M4 readiness + M5)

Later milestones add services inside the same backend, not new deployables: M8–M11 — §12–§14, M12 — §15,
M13 / M13.1 — §16–§17, «Актуальность», the unified editor and dictation — §18.

```text
Browser (React/Vite, CSP, no external resources)
   │
FastAPI backend — every route: require(Action) → AuthorizationPolicy (LocalDemoPolicy | DenyAllPolicy)
   │
   ├─ KnowledgeService ──── KnowledgeRepository: LocalKnowledgeRepository | GitLabKnowledgeRepository
   │   (sync, sort,           (GitLab REST v4: head probe, keyset tree, commit-SHA revisions,
   │    staleness)             merge evidence per commit)
   ├─ SearchService ─────── SQLite FTS5 index (doc_versions: source + revision)
   │                        CorporateKnowledgeConnector: Disabled | Mock | ConfluenceMCPConnector (READ-ONLY,
   │                          Streamable HTTP, service-account token — single-user only)
   ├─ AssistantService ──── AIProvider.answer (mock | internal_api | claude_cli | disabled) + citation validation
  │                        optional StreamingAIProvider.stream_answer → POST /api/assistant/ask/stream (NDJSON)
  │                        claude_cli (EXPERIMENTAL, personal test) → claude-worker container → Claude Code CLI
  │                        M5.7: optional ToolCallingAIProvider.tool_turn → bounded ToolLoop → SystemToolExecutor
  │                        (catalog / search / graph / templates / proposals / work_inspect; reader's snapshot;
  │                         docs/AI_NATIVE_TOOLS.md)
   ├─ WorkService (M6) ──── work.sqlite3 (versioned core migrations v1–v4, backup before migrating; the frozen M11-A v5 is adopted by the optional module, §14): projects, tasks,
   │   (identity gate,       FS dependencies, schedule previews, task↔document links, AI task-plan proposals, audit;
   │    scheduler,           links read the READER's knowledge snapshot on every request (no document copies);
   │    links, AI plan)      WorkAiService: AIProvider.plan_work (optional capability) → validated typed proposal →
   │                         explicit apply in one transaction (docs/WORK_MANAGEMENT.md)
   ├─ AuthoringService ──── templates (files) · generated frontmatter · ID/path checks · safe preview
   │                        AIProvider.draft_document + verbatim citation check (scope "team")
   ├─ ProposalService ───── ProposalStore (SQLite: proposals, content-free audit)
   │   (create|update,        ProposalPublisher: Disabled | GitLabMRPublisher
   │    editable drafts,        (kb/update/* branch → one update|create commit → Draft MR; MR state read back)
   │    lifecycle, conflicts)
   └─ PublicationService ── PublicationStore (SQLite: jobs, mappings, events)
       (jobs, read-only       render_storage (Markdown → Confluence DC storage format)
        dry-run, explicit     ConfluencePublisher: Disabled | ConfluenceRESTPublisher
        publish, reconcile)     (ConfluenceDCClient → /rest/api; one space + parent; dedicated token)

Post-merge hook: ProposalService (GitLab reports `merged`) → knowledge sync + FTS → merged_revision (only when
GitLab proves the revision belongs to the MR, DEF-M12-001) →
PublicationService.on_document_merged (job + dry-run; never publishes by itself).

GitLab = source of truth (Markdown + YAML, branches, MRs, human review). Confluence DC: read through MCP,
write only through the REST publisher after a confirmed merge. GitHub holds application code only.
TEST DOUBLES (backend/tests/support, never in the app image): gitlab_mock.py (GitLab REST v4 subset),
mcp_mock.py (MCP server), confluence_mock.py (Confluence DC REST subset), mock_scenario.py (Docker scenario).
```

Run modes (`INTEGRATION_PROFILE`, enforced at startup by `security_violations`; details in
`docs/M4_M5_INTEGRATION_READINESS.md` §0):

| Profile | Targets | Writes |
|---|---|---|
| `offline` (default) | none — local workspace, mock AI, built-in synthetic corporate pages | proposals stay local |
| `integration_mock` | only declared test doubles (loopback or `MOCK_SERVICE_HOSTS`: `*.example`, `*.test`, `*.invalid`, `*.localhost`, `<name>-mock`) | GitLab MR and Confluence pages — to the doubles only |
| `live_read_only` | real test systems, `https` only (prepared, not run) | none; Confluence publication is dry-run only |
| `live_write_staging` | separate test project / `[TEST]` space, `https` only (prepared, not run) | GitLab MR; Confluence only with `CONFLUENCE_PUBLISH_STAGING_ACK` = target space and a corporate CA |

Docker: `docker-compose.yml` (offline; backend on an `internal` network), `docker-compose.mock.yml`
(`integration_mock`: three doubles on the internal network, no host ports, separate project `skh-mock`, UI on
`127.0.0.1:5174`), `docker-compose.integration.yml` (egress + secrets directory for the test environment).

## 2. Stack for local MVP
- Python 3.12+ and FastAPI with Pydantic v2; pytest, httpx, ruff.
- React, TypeScript, Vite; UI styling simple and coherent; Vitest for component tests.
- Search: SQLite FTS5 index of local test documents (or well-tested deterministic fallback if FTS5 unavailable). Rebuildable from source Markdown. Store no canonical knowledge in search index.
- Local draft/audit state: SQLite or a simple atomic file store under ignored workspace. Database stores derived app state only, not authoritative knowledge.
- `docker compose` runs UI and API bound to localhost by default. A documented non-Docker developer workflow is required.
- No LangGraph, specialized vector DB or message broker in MVP.

## 3. Clean component boundaries
Implement separate protocols/interfaces:
- `KnowledgeRepository`: list/get/search-index input/read version, optional propose-change. Implementations: `LocalKnowledgeRepository` and `GitLabKnowledgeRepository` (`app/adapters/gitlab/repository.py`, GitLab REST v4, read-only).
- `SearchService`: lexical search over accessible documents; optional corporate search connector; deduplicated source-aware results.
- `AIProvider`: `answer(question, passages, options)` plus optional capabilities (`app/adapters/ai/base.py`); `MockAIProvider` returns deterministic supported snippets, `OpenAICompatibleAIProvider` uses explicitly configured internal endpoint. Future `GigaCodeAdapter` only if documented accessible integration exists.
- `CorporateKnowledgeConnector`: `search(query,user_context)`, `get_page(page_id,user_context)`; `DisabledCorporateConnector` / `MockCorporateConnector` / `ConfluenceMCPConnector` (read-only).
- `ProposalStore`: create/get/list/reject/mark_ready diff proposals with version preconditions; editable drafts (`save_draft` with `expected_version`, `delete_draft`); do not write approved source silently.
- `ProposalPublisher`: `DisabledProposalPublisher` (offline) or `GitLabMRPublisher` (branch + one `update`/`create` commit + Draft MR).
- `AuthoringService`: templates (files, `app/document_templates/` or `DOCUMENT_TEMPLATES_DIR`), generated frontmatter, validation incl. ID/path uniqueness, safe preview, AI-assisted drafts with server-side citation verification. Never writes the knowledge base.
- `ConfluencePublisher`: `DisabledConfluencePublisher` (no `CONFLUENCE_REST_URL`) or `ConfluenceRESTPublisher` (reads always; writes only when `write_enabled`); no calls in the offline demo.
- `PublicationService` + `PublicationStore`: durable jobs, document→page mappings, content-free events; dry-run with read requests only; explicit publish.

## 4. Source semantics and precedence
- Approved GitLab documents: authoritative for team product definitions.
- Authorized Confluence pages: authoritative for corporate requirements within their scope.
- A conflict between two sources must be shown, not silently decided by the LLM.
- Draft/Deprecated documents are shown with visible status and excluded from default authoritative evidence unless user explicitly includes them.
- Synthetic fixtures are for demo only, visibly marked `DEMO`; never cited as actual bank facts.

## 5. Data flow: question
1. Authenticate/identify viewer (localhost demo identity in MVP only).
2. Check allowed repositories/spaces; select document filters.
3. Retrieve top-ranked accessible documents with exact metadata and references.
4. Bound input size; preserve stable citation IDs and source locations.
5. If AI enabled, call configured `AIProvider` with untrusted source content clearly delimited and prompt-injection protections. If mock, return deterministic evidence snippets.
6. Validate citations refer to retrieved accessible documents. If insufficient context, disclose it.
7. Show answer, references, source types and reliability state. Avoid storing sensitive question/answer bodies in logs.

## 6. Data flow: proposed change
1. Viewer requests change to a known document at revision `base_commit_sha` or equivalent.
2. Compute a proposed new Markdown file without updating approved content.
3. Validate schema, sanitize preview, compute diff and store proposal locally.
4. User reviews and rejects or marks ready; future GitLab adapter opens branch and MR in GitLab.
5. Merge decisions happen through GitLab reviewer rules and protected branches.
6. After GitLab confirms the merge, the knowledge base is re-synced and the merged revision recorded; a publication job with a read-only dry-run is prepared when publication is configured. Publishing is a separate explicit action; never direct write to GitHub application repo.

## 7. Deployability
Local: `docker compose` or documented `uvicorn` and Vite commands, localhost bindings, synthetic fixtures. Future on-prem: reverse proxy, corporate SSO and RBAC, allowlisted network, secret manager, persistent volume for derived state, GitLab/Confluence credentials, monitoring. The app must reject insecure production configuration, especially `AUTH_MODE=local_demo` with public binding.

## 8. Correctness constraints
- Stable document IDs are separate from filenames and Confluence page IDs.
- All adapters return consistent document metadata and `source_uri`.
- Preserve commit SHA/content revision in proposals; reject conflicts.
- No hidden automatic publishing, migrations, backups or Git push without explicit user operation.
- The network is disabled by default; mocks are named mocks; external integrations are feature gated.

## 9. M4.5 implementation notes
- **Knowledge provider contract** (`adapters/knowledge/base.py`): list (`snapshot`), get, get at revision,
  exists, fresh `current_revision` for conflict checks, manual `refresh(full)`, `sync_info`. Business logic
  depends on the protocol only; no service imports the GitLab HTTP client.
- **Synchronisation:** described in `docs/GITLAB_KNOWLEDGE_WORKFLOW.md` §8. The search index is derived
  state and keeps one row per document with source and revision. Stale data is flagged per document
  (`index_state`) and globally (`/api/index/status`), never shown as current.
- **Lifecycle:** `docs/GITLAB_KNOWLEDGE_WORKFLOW.md` §4–7. Writes are never retried blindly. Uncertain
  outcomes are stored and resolved by reading GitLab state.
- **Authorization seam:** `app/authz.py` (ADR-024). Only the loopback single-operator policy exists.
  Requirements for SSO and RBAC are in `docs/SSO_RBAC_REQUIREMENTS.md`.
- **Network modes:**
  - *Offline* (default): local workspace, mock AI, no integrations; the backend container sits on an
    `internal` network with no route out.
  - *Integration mock* (`docker-compose.mock.yml`): stateful test doubles on the same internal network.
  - *Integration* (`docker-compose.integration.yml`): egress network, secrets from an external directory,
    corporate CA, allowlisted hosts only; passes `INTEGRATION_PROFILE` (default `live_read_only`) and the
    `CONFLUENCE_REST_*` / `CONFLUENCE_TARGET_SPACE` / `CONFLUENCE_PARENT_PAGE_ID` / `CONFLUENCE_PUBLISH_*` variables.

  The application allowlist does **not** replace infrastructure firewall rules (PB-06).

## 10. M4.6 authoring and M5 publication notes
- **Three independent state machines:** document status (front matter, changed only by a GitLab merge),
  proposal status (`docs/GITLAB_KNOWLEDGE_WORKFLOW.md` §5) and publication job state
  (`docs/CONFLUENCE_PUBLISHING_ARCHITECTURE.md` §3). They are never merged into one status.
- **New documents** are `create` proposals: same review → branch → MR → merge path; `create` commit action
  without `last_commit_id`; the file must not exist (checked against a fresh read and enforced by GitLab).
  Workflow: `docs/DOCUMENT_CREATION_WORKFLOW.md`; templates: `docs/DOCUMENT_TEMPLATES.md`.
- **Proposal batches** (`ProposalBatchService`, `docs/GITLAB_KNOWLEDGE_WORKFLOW.md` §4b): a group of ordinary
  proposals checked together (fingerprint), approved in one transaction (a «Готово к ревью» record per member with a
  shared `operation_id`) and sent as one branch, ONE multi-file commit and ONE MR through the same publisher; after
  the merge one sync. No second lifecycle and no knowledge store: the batch keeps only membership and decisions.
- **AI authoring** (`AIProvider.draft_document`) receives only approved team documents (scope `team`);
  citations are re-verified verbatim by `AuthoringService`; the result is a suggestion that is never stored
  or approved by itself (`docs/AI_AUTHORING_CONTRACT.md`).
- **Publication** uses the Confluence Data Center REST API (not MCP, not Cloud v2) with a dedicated token;
  space and parent come from configuration only; ownership = durable mapping + content property
  `skh-managed-document` (`docs/CONFLUENCE_MAPPING.md`). Merge evidence comes from GitLab
  (`GET /projects/:id/repository/commits/:sha/merge_requests`). Execution is synchronous with durable state
  (SQLite); one active job per document; no queue system.
- **Integration status labels:** `target` (`none|local|mock|real`), `access` (`none|read|write|read_write`),
  `checked_at` on every item of `GET /api/integrations/status`; `real` never implies live validation.
- **Readiness probe:** `python -m app.readiness` (read-only requests through the app's own adapters) next to
  the offline `python -m app.preflight`.

## 11. Experimental Claude Code CLI provider (personal test)
- `AI_PROVIDER=claude_cli` — `ClaudeCodeCLIProvider` (`app/adapters/ai/claude_cli.py`) implements the unchanged
  `AIProvider` contract plus the optional `StreamingAIProvider.stream_answer`. It calls the isolated worker
  `backend/claude_worker` over HTTP NDJSON; the worker runs `claude -p --output-format stream-json` as a
  subprocess without a shell, with every tool, MCP server, settings file and session persistence disabled, in an
  empty per-request directory with an allow-listed environment.
- Docker (`docker-compose.claude-test.yml`, project `semantic-kb-claude-test`): backend on `internal` + `ai`
  (both internal, still no egress, no Claude credentials); `claude-worker` on `ai` + `egress-proxy` (both
  internal), read-only FS, only the token directory mounted read-only; `egress-proxy` is the only container with
  internet access and tunnels `CONNECT api.anthropic.com:443` only; frontend on `127.0.0.1:5180`, reached via SSH.
- Same server-side citation validation; conversation history comes from the client as data (max 6 turns, never
  stored, never evidence); cancellation closes the stream down to the worker, which kills the process group.
- Fail closed: explicit `CLAUDE_CLI_PERSONAL_USE_ACK`, `local_demo` only, never in `offline`, worker URL loopback
  or a single-label Docker service name. Details and the GigaCode path: `docs/CLAUDE_CODE_CLI_INTEGRATION.md`.

## 12. M8 bulk knowledge onboarding

«Массовый импорт» (`backend/app/services/onboarding/`, `docs/KNOWLEDGE_ONBOARDING.md`, ADR-050) is a staging layer in
front of the existing draft lifecycle, not a second one: ingest (bounded, in memory) → per-file `import_preview` →
batch-level duplicates / conflicts / UPDATE detection → person's decisions → one explicit idempotent confirm that calls
`ProposalService` (`origin=import`). Canonical knowledge, FTS5 and the graph change only after review + merge + sync.
Optional model suggestions go through the vendor-neutral `onboarding_protocol.py` and are verified by the server.

Semantic import (AI Knowledge Onboarding 2.0, `docs/KNOWLEDGE_ONBOARDING.md` §10) extends the same batch rather than
adding a second import, graph or ontology. A background `asyncio` task of the backend process (`onboarding/run.py`,
state in the app-state table `onboarding_ai_runs`, no broker or extra service) asks the model for one **profile** per
unique file and then for a bounded **batch review** over compact profiles, both through the vendor-neutral
`onboarding_profile_protocol.py` (`skh-onboarding-profile/1`). The server verifies every quote, the type/template
pair and the `skh-entities/1` vocabulary (`onboarding/profile.py`); negated, planned and historical relations are
never selectable. Batch semantics — entities, merge proposals, in-batch relations, conflicts and the preliminary graph
— are computed at read time from the stored profiles and the person's decisions (`onboarding/semantic.py`); the
preliminary graph is never stored and never enters the entity graph. Batch review groups cover the file pairs that
share entities or links first (`review_groups`, at most `ONBOARDING_BATCH_REVIEW_CALLS` calls). Accepted entities and
relations reach knowledge only as the fields of an ordinary `origin=import` draft — review, merge and sync as before.
A provider failure stops the run with its reason; there are no automatic retries.

## 13. M9 entity graph and M10 relationship discovery

Entities and typed entity relations are declared in document frontmatter (`entities`, `entity_relations`, ontology
`skh-entities/1`) and projected by `services/entity_graph.py` from the reader's snapshot — the same snapshot and
generation as FTS5 and the document graph; no graph database (ADR-051). Relationship discovery
(`services/relationship_discovery/`) proposes candidates with rules and an optional provider-neutral model
(`adapters/ai/discovery_protocol.py`), verifies every quote, keeps candidates and review events in a versioned
app-state store and promotes accepted ones only as UPDATE drafts of the source documents (ADR-052, ADR-053). M8
batches run the same rules across their files. Docs: `docs/ENTITY_GRAPH.md`, `docs/RELATIONSHIP_DISCOVERY.md`.

## 14. Optional modules (M11-A4)

The core (knowledge, assistant, documents, work management) runs with or without optional modules. A module is a
separate installable package loaded only from the allowlisted registry `app/extensions/registry.py` (fixed module
paths in code, never from configuration); the minimal contract (`app/extensions/contracts.py`) covers configuration
checks, its own schema history inside `work.sqlite3` (`app/extensions/schema.py`, table `work_extension_schema`),
API routers (registered when installed), activation when enabled (it may attach the generic `TaskWriteObserver` seam
of WorkService — the outbox stays in the same SQLite transaction as the task change), start/stop and status, and the
frontend slots reported by `GET /api/extensions`. The one module today is Tracker Sync
(`backend/extensions/tracker_sync/`, M11). The historical core migration v5 of M11-A stays frozen in the core history
for verification and is adopted by the module without DDL. Docs: `docs/OPTIONAL_MODULES.md`,
`docs/ADR_M11_OPTIONAL_TRACKER_EXTENSION.md`.

## 15. M12 document governance

Six phases on top of the existing lifecycle — no second store of document truth, every runtime phase has a flag
(`docs/M12_DOCUMENT_GOVERNANCE.md` §2.4). A disabled phase answers `503 feature_disabled` (`app/api/features.py`) and
the UI hides it.

- **G0** — ADR, baseline and fixtures; no runtime code.
- **G1 «Плановая проверка»** (`FRESHNESS_ENABLED`, on): `domain/freshness.py` computes the next review from
  `reviewed_at` and the MANUAL importance T1–T4 (`FRESHNESS_POLICY_DAYS` = `t1=90,t2=180,t3=365,t4=730`; without a
  level only `REVIEW_STALE_DAYS` applies). «Подтвердить проверку» (`services/freshness_confirm.py`) is an ordinary
  change proposal that sets only `reviewed_at`: review, MR and merge as usual. `docs/DOCUMENT_FRESHNESS.md`; naming
  debt PRE-07 there.
- **G2 «Влияние изменений»** (`IMPACT_PREVIEW_ENABLED`, on): `services/impact.py` — a read-only projection of the
  reader's snapshot (base vs proposed text, explicit links only); nothing is stored. `docs/DOCUMENT_IMPACT.md`.
- **G3 «Проверка качества»** (`QUALITY_REVIEW_ENABLED`, on): `services/quality_review.py` — deterministic rules plus
  an optional model layer (`QUALITY_REVIEW_MODEL_ENABLED`, off by default and on the demo stand; synthetic documents
  only). A person decides every finding; reviews and decisions live in `app_state.sqlite3`; the document is never
  written. `docs/DOCUMENT_QUALITY_REVIEW.md`.
- **G4 structured tables** (`STRUCTURED_TABLES_ENABLED`, off by default and on the stand): a `skh-table` code block
  with merged cells, one server definition in `domain/structured_table.py`; the validator runs regardless of the
  flag. `docs/ADR_M12_STRUCTURED_TABLES.md`, `docs/DOCUMENT_TABLES.md`.
- **G5 «История решений»** (`DECISION_HISTORY_ENABLED`, on): `services/decision_history.py`, read-only — the MR of a
  revision only by the strict match `ProposalService.merged_approvals` (DEF-M12-001), replacements only from a
  declared `supersedes`. `docs/DECISION_HISTORY.md`.

## 16. M13 AI Assistant 2.0 — bounded orchestration

`M13_ORCHESTRATION_ENABLED` is off by default (on on the demo stand since 2026-12-06); off, the M13 skills are not
listed and the assistant works as in M12. ADR: `docs/ADR_M13_ORCHESTRATION.md`; behaviour and API:
`docs/M13_AI_ASSISTANT.md`.

- **Skills are code, versioned** (`app/orchestration/skills.py`): `research_compare` «Исследовать и сравнить»,
  `explain_graph` «Объяснить связи», `coauthor_outline` «Соавтор: план документа», `gap_audit` «Найти пробелы». A
  skill only NARROWS the read-only tools (`catalog_query`, `knowledge_search`, `graph_inspect`, `templates_inspect`)
  and the budget; a document or prompt cannot create a skill or a tool.
- **`WorkflowOrchestrator`** (`app/orchestration/engine.py`): plan (a model plan is data, validated by `plan.py`;
  otherwise the skill's default plan) → steps over ONE pinned reader snapshot through the existing reader-scoped
  `ToolLoop` / `SystemToolExecutor` (`services/assistant_loop.py`, `services/assistant_tools.py`) — no second
  authorization boundary → evidence validator (`validator.py`: verbatim quote, eligible status, same revision in the
  reader's current snapshot) → the server's typed answer (`compose.py`). NDJSON events; closing the stream cancels.
- **Specialists** (`app/orchestration/specialists/`: research, graph, coauthor, gaps) are bounded functions: depth 1,
  at most 2 steps in parallel, one shared budget, no write privilege.
- **Budget** — the stricter of the M13 limits and the existing `AI_TOOLS_*` (`limits.py`): ≤ 4 steps, ≤ 4 model
  rounds, tool calls `min(12, AI_TOOLS_MAX_CALLS_TOTAL)` = 10 by default, ≤ 12 sources, 24 000 context characters,
  wall time `min(M13_ORCHESTRATION_WALL_SECONDS = 45, AI_TOOLS_BUDGET_SECONDS)`.
- **The only write**: `coauthor_outline` creates a draft PROPOSAL through `AiWorkflowService.propose`
  (`draft_from_prompt`), applied by a person; owner, status, importance, typed relations and the GitLab destination
  are never set by the model.

## 17. M13.1 stabilization

No new authority, services, queues or flags (`docs/M13_1_STABILIZATION.md`, «Где в коде»):

- claim attribution shared by M10, M12 and M13 — `app/domain/attribution.py` (relation-word roles, linear cost;
  AUD-01, AUD-02);
- the coauthor draft is created once, also after a cancellation, a crash or a lost response — `orchestration/keys.py`
  (additive `app_state.sqlite3` columns);
- one monotonic deadline for the whole workflow, including the snapshot and the evidence re-check (`limits.py`
  `Budget`); the Accept refusal is neutral and never names a hidden source (`services/ai_workflows.py`);
- status words everywhere — `app/domain/status_labels.py`, `frontend/src/lib/labels.ts`;
- evidence focus before the synthesis — `orchestration/focus.py`;
- PRE-03: heavy authoring parsing runs off the event loop in a two-thread pool `skh-authoring` (`services/offload.py`).
- M14.1 PF-03/PF-08/PF-10: reader-side derived data (the document graph, semantic profiles, the prepared text of a
  document revision) is built in the read lane `offload.off_loop_read` — default-executor threads, at most two builds at
  once, never queued behind the authoring parses and never in the event loop.

Accepted limitations and debt (TD-AUD-02R, PRE-05, AUD-03, BL-Q1 — the last one in
`reports/m13.1/QUALITY_EVALUATION.md`) are listed in `docs/M13_1_STABILIZATION.md` «Ограничения». PRE-05, AUD-03 and
BL-Q1 are addressed by M14 (§19).

## 18. Analyst «Актуальность», unified editor, dictation

- **«Актуальность»** is the analyst's assessment — not a status and not M12-G1: `services/actuality.py`, tables
  `document_actuality` and its history in `app_state.sqlite3` (compare-and-swap, content-free audit), no MR.
  `docs/DOCUMENT_ACTUALITY.md`.
- **Unified editor**: an existing document is edited in the creation form; the result is an ordinary `update`
  proposal bound to its base revision (`domain/document_edit.py`, `GET /api/documents/{id}/edit-view`).
  `docs/UNIFIED_DOCUMENT_EDITOR.md`.
- **Dictation**: the browser recognizes speech (Web Speech adapter, `frontend/src/lib/webSpeech.ts`); the text only
  fills the composer and is never sent by itself; the backend has two settings (`STT_ADAPTER`, `STT_ALLOW_CLOUD`) and
  never receives audio. `docs/SPEECH_TO_TEXT.md`.

## 19. M14 graph intelligence and evidence reasoning

ADR-M14-01 (`docs/ADR_M14_GRAPH_EVIDENCE.md`); behaviour, flags and limits — `docs/M14_GRAPH_EVIDENCE.md`. No new
service, store, queue, model or tool: `M14_GRAPH_EVIDENCE_ENABLED` (off by default, effective only with M13) changes
what the existing M13 orchestrator and `graph_inspect` do over the two existing projections of the reader's snapshot.

```text
question → M13 skill step graph_analysis ──► graph specialist (specialists/graph.py)
              │ frame (frame.py: model plan or rules)        │ graph_inspect M14 ops (graph_tool_m14.py)
              │                                              ▼
              │                       graph_ops.py: bounded typed ops over services/graph.py (documents)
              │                                     and services/entity_graph.py (M9 entities); eligibility
              ▼
   evidence_map.py: apply_frame (narrow only) + claim mapping; claims.py T20
              ▼
   graph_check.py: links / flows / facts re-checked on the CURRENT snapshot (also with M14 off) → answer
```

- **One snapshot per workflow**: the projections, links and graph facts come from the pinned snapshot; the re-check
  before the answer uses the current one (T33).
- **Bounded work**: hops 2, path length 6, 3 paths, 200 nodes, 500 edges per call, counted inside the loops; a stopped
  walk reports truncation. The document graph is built off the event loop with single flight (PRE-09).
- **Eligibility**: only `verified` edges by default; draft / deprecated declarations only when the reader included
  those statuses, always labelled.
- **Defect fixes without a flag**: PRE-05 (withheld derived results on every surface), PRE-08…PRE-12, AUD-03
  (`adapters/ai/metering.py`).
- **M14.E1 Semantic Profiles** (`services/semantic_profiles.py`, `M14_SEMANTIC_PROFILES_ENABLED`, experiment):
  extractive, computed on read from the reader's snapshot, cached in memory by the reader-visible inputs; never a
  citation. `docs/M14_SEMANTIC_PROFILES.md`.
