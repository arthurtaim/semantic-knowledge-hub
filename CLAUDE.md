# Claude Code — project operating instructions

@AGENTS.md

## 1. Mission and constraints
You are building **Semantic Knowledge Hub (SKH)**, an AI-native knowledge-base application for a bank's
semantic-layer engineering team. This repository lives in **GitHub and contains application code only**.
The team's working documentation belongs in a **separate GitLab repository**. **Confluence Data Center**
provides corporate knowledge via an approved read-only MCP connector and later serves as a published view of
selected approved GitLab documents. Demo and tests use **synthetic fixtures only** (`synthetic: true`); never
upload bank documents, tokens, credentials, database dumps, schema exports or internal URLs to GitHub.
Prioritize a working application over more planning documents; do not ask for corporate credentials.
UI language is Russian by default; code, API and identifiers are English. Before coding read `docs/README.md` (map of
the docs and «Состояние выпуска» — what is released, on the stand, limitations, what is not started), then the documents
of the component you change (front matter `components`, `make docs-impact BASE=main`), `docs/ARCHITECTURE.md`,
`docs/SECURITY.md` and `docs/API_CONTRACTS.md`. `docs/PRODUCT.md` is the original MVP intent. M14 requirements
(edition 2.0) are `docs/M14_REQUIREMENTS.md` and the owner's unmodified package `docs/m14/` — read them before any
M14 work; never edit the package.

## 2. Repository layout
- `backend/app` — FastAPI: `api/` routes, `services/` (knowledge, retrieval, assistant, graph, external,
  discovery, authoring, proposals, publications, onboarding, entity_graph, relationship_discovery; M12 governance:
  freshness_confirm, impact, quality_review, decision_history, importance_change; actuality), `orchestration/` (M13
  assistant 2.0), `work/` (M6–M7), `extensions/` (optional-module registry), `adapters/` (knowledge local/GitLab, search SQLite FTS5,
  AI mock/internal API/Claude CLI, Confluence MCP/mock/REST), `domain/` (schema, models, templates,
  template registry, dictionary, instructions), `document_templates/` (+ `history/`), `search_dictionary/`,
  `assistant_instructions/` (runtime policy of the in-app assistant), `evaluation/`, `tools/`.
- `backend/claude_worker` — isolated Claude Code CLI worker (personal test stack only).
- `frontend/src` — React + TypeScript + Vite (one stylesheet `styles/app.css`).
- `fixtures/knowledge` (83 synthetic docs: 9 core SEM-* at the top, DEMO-* in sub-folders),
  `fixtures/eval` (gold cases), `fixtures/knowledge_updates` (mutable sync snapshots),
  `fixtures/confluence_mock` (synthetic Confluence corpus), `deploy/`, `docs/` (index `docs/README.md`; running, tests,
  configuration — `docs/DEVELOPMENT.md`; rules of the docs themselves — `docs/DOCUMENTATION_GOVERNANCE.md`),
  `reports/` (snapshots, never rewritten; index and classification `reports/README.md`).

## 3. Architecture map (read the docs before changing a part)
Markdown + YAML (`docs/DOCUMENT_SCHEMA.md`, `docs/MOCK_KNOWLEDGE_BASE.md`) → KnowledgeRepository →
one snapshot → index generation (FTS5 + manifest) → retrieval pipeline and typed graph
(`docs/SEARCH_SYNC_TEMPLATES.md`, `docs/KNOWLEDGE_GRAPH.md`) → AssistantService with server-verified
citations, optional external Confluence evidence and discovery memory (`docs/EXTERNAL_RAG.md`) →
AIProvider (mock default; internal OpenAI-compatible endpoint; Claude CLI personal test only,
`docs/CLAUDE_CODE_CLI_INTEGRATION.md`; GigaCode later, `docs/GIGACODE_MIGRATION.md`). Templates: versioned
registry. GitLab MR workflow and Confluence publication: `docs/GITLAB_KNOWLEDGE_WORKFLOW.md`,
`docs/CONFLUENCE_PUBLISHING_ARCHITECTURE.md`. Overall: `docs/ARCHITECTURE.md`.
M5.6.3: metadata without YAML + WikiLinks/backlinks (`docs/METADATA_AND_LINKS.md`), Template Hub
(`docs/TEMPLATE_HUB.md`), AI-first proposals with Accept/Reject (`docs/AI_WORKFLOWS.md`).
Adaptive RAG: the local-first evidence gate decides «Оба» → Confluence with ONE small model decision
(weak-model contract, `docs/ADAPTIVE_RAG.md`).
M6: native Work Management — projects/tasks/FS scheduling/identity gate, task↔document links (reader-scoped),
`work_inspect` (read-only M5.7 tool) and typed «AI план» proposals in `backend/app/work/` (`docs/WORK_MANAGEMENT.md`).
M7: chat work skills (analyze / plan WAP / change-set WCP of existing tasks, schema v4) over the same work services;
the chat never applies — a person confirms in the project review (`docs/WORK_CHAT_SKILLS.md`).
«Создать задачу» (2026-11-27): a task-draft card from a chat phrase (auto-started by a rule); the card's button creates the
task via the regular task API; dates enter tasks only from verified quotes of the request (`WORK_CHAT_SKILLS.md` §12).
M8 «Массовый импорт»: ZIP/folder/files → actor-bound staging batch → review → ONE explicit idempotent confirm into
ordinary `origin=import` drafts; model suggestions quote-verified and person-applied (`docs/KNOWLEDGE_ONBOARDING.md`).
Semantic import (§10 there): background per-file AI profiles + bounded batch review → candidates only (preliminary
batch graph, never indexed), accepted by a person into the drafts.
M9 entity graph: `entities`/`entity_relations` declarations → a deterministic projection of the reader's snapshot
(`docs/ENTITY_GRAPH.md`); M10 relationship candidates (rules + optional model, quote-verified) reach it only as reviewed
UPDATE drafts (`docs/RELATIONSHIP_DISCOVERY.md`, `make discovery-eval`).
M11-A4: Tracker Sync is an OPTIONAL module — package `skh_tracker_sync` in `backend/extensions/tracker_sync/`, loaded by
the allowlisted registry `app/extensions/` (contract, host, own schema history in work.sqlite3; the historical core v5 is
frozen and adopted without DDL); the core runs without it (`make core-only-check`, `docs/OPTIONAL_MODULES.md`).
M11-A external task-tracker sync (FAKE_ONLY, `TRACKER_SYNC=disabled` by default): transactional outbox written by an
observer inside WorkService's own transaction, inbound only through WorkService with a server-built integration
principal, pure MappingEngine, two synthetic trackers; no real tracker (`docs/M11_TRACKER_SYNC_ARCHITECTURE.md`).
Voice dictation: the composer's microphone → the browser's speech recognition through a small frontend adapter
(`STT_ADAPTER` disabled|web_speech|sber_browser, on-device unless `STT_ALLOW_CLOUD=true`) → the text fills the field
and is never sent by itself; the backend receives no audio (`docs/SPEECH_TO_TEXT.md`).
Importance T1–T4 (PR #19): optional `importance` in YAML, set only by a person through a reviewed change
(`docs/DOCUMENT_SCHEMA.md`). M12 governance (`docs/M12_DOCUMENT_GOVERNANCE.md`): G1 «Плановая проверка» is computed
from `reviewed_at` + importance and confirmed only through a reviewed MR (`docs/DOCUMENT_FRESHNESS.md`); G2 impact, G3
quality review, G4 `skh-table` (flag off by default), G5 decision history are read-only or person-applied.
«Актуальность» (PR #43) is a separate analyst assessment stored in app state — no MR, no new revision
(`docs/DOCUMENT_ACTUALITY.md`). «Редактировать» (PR #44) edits an existing document in the new-document form and
produces an ordinary change draft (`docs/UNIFIED_DOCUMENT_EDITOR.md`).
Batch approval: a proposal batch groups ordinary drafts — one check (fingerprint), one approval recorded per member
(shared `operation_id`), ONE branch / commit / MR, one sync after a human merge; bulk importance and «Готовая
документация» are the person's explicit actions (`docs/GITLAB_KNOWLEDGE_WORKFLOW.md` §4b, `docs/KNOWLEDGE_ONBOARDING.md` §11).
M13 «Ассистент 2.0» (`docs/ADR_M13_ORCHESTRATION.md`, `docs/M13_AI_ASSISTANT.md`, flag `M13_ORCHESTRATION_ENABLED`):
one orchestrator over the reader-scoped tool loop, four versioned read-only skills, verified quotes; M13.1 stabilization,
accepted limitations and tech debt — `docs/M13_1_STABILIZATION.md`.
M14 (`docs/M14_REQUIREMENTS.md`; Core M14 in `main` since 2026-12-11, experimental, `docs/M14_GRAPH_EVIDENCE.md`, flag `M14_GRAPH_EVIDENCE_ENABLED`): teach the existing agent to use the M9 entity graph and the document
graph together with text search, with claim–evidence mapping and typed bounded graph operations inside the M13
orchestrator and the reader's snapshot — no new graph store, no second RAG; M14.E Semantic Memory is a switchable
experiment after the core baseline (`docs/M14_SEMANTIC_PROFILES.md`, flag `M14_SEMANTIC_PROFILES_ENABLED`). Stages
M14.0–M14.6 and gates: `docs/m14/06_IMPLEMENTATION_AND_RELEASE.md`; `make m14-eval`, `make m14-bench`.
Stack: FastAPI + Python 3.12, React + TypeScript + Vite, SQLite FTS5, Docker Compose. No default outbound
AI service; no embeddings, vector DB, LLM re-ranker or orchestration framework by default. Claude Code is the
current developer agent, GigaCode the future one — never couple app logic to either, never assume a
GigaCode REST agent API exists. In-app assistant policy: `docs/ASSISTANT_INSTRUCTIONS.md`; operator
procedures: `docs/OPERATOR_RUNBOOKS.md`.

## 4. Source of truth and lifecycle
draft → proposal / MR → human review → merge in GitLab → approved → indexed (new generation) → optionally
published to Confluence. GitLab and Confluence integrations may be test doubles; mark unconfigured ones as
unavailable, never fake them. AI output is never authoritative: changes need review, publication is opt-in.
Every search/answer result carries provenance (`local`, `gitlab`, `confluence`; namespaced source id,
revision, fragment).

## 5. Commands (all exist; run them, paste real output)
`make setup` · `make check` (ruff, mypy strict, tsc, eslint, pytest, vitest) · `make e2e` ·
`make preflight` · `make mock-kb-validate` · `make mock-kb-sync` · `make knowledge-eval` (deterministic,
216 cases) · `make work-eval` (M6, deterministic) · `make discovery-eval` (M10) · `make assistant-eval` (M13) ·
`make core-only-check` (core without optional modules) · `make docs-check` (project docs; part of `make check`) ·
`make docs-impact BASE=main` (which docs a change touches) · `make knowledge-eval-live` (opt-in, `SKH_LIVE_EVAL=1`) ·
`make claude-test-*` (personal stack).
Hetzner test stack: `deploy/claude-test/deploy.sh` (see `docs/CLAUDE_CODE_CLI_INTEGRATION.md`).

## 6. Changing schemas, documents and templates
- Stable document ids never change; renames keep the id; `version` (MAJOR.MINOR) is the human version,
  `revision` is computed (content hash / commit). Superseded = `deprecated` + a `supersedes` edge.
- Relations are declared in frontmatter (`relations:` typed, `related_ids` plain) — never inferred by a model.
- After any document change: `make mock-kb-validate`, then a sync, then `make knowledge-eval`; a stale term,
  edge or citation is a bug. A new template or version is a file (`document_templates/`, old versions in
  `history/`); existing drafts keep their version.
- Changing `search_dictionary/dictionary.yaml` or retrieval weights requires a before/after eval; never tune
  on holdout cases.

- Project documentation (`docs/`, agent instructions) follows `docs/DOCUMENTATION_GOVERNANCE.md`: every significant
  code change checks the related docs (`make docs-impact`), updates them or says why not in the PR «Документация»
  section; `reviewed_at`/`reviewed_commit` only after comparing a document with the code; historical reports and audit
  material are never rewritten.

## 7. Security guardrails
No secrets in Git; no corporate data to Claude or any test service; synthetic data only on personal
servers. The in-app AI has no shell, file, GitLab, Confluence or MCP access — the backend selects context.
Strict typed interfaces, explicit configuration, logging without sensitive bodies, input validation,
bounded requests and timeouts, no user-provided URL fetching (SSRF; network integrations use configured
allowlisted hosts), filesystem access only inside the
configured knowledge root (validate traversal and symlinks). Do not bypass authentication, RBAC, approvals
or branch protection.

## 8. Git workflow
Feature branch per milestone; atomic commits with a clear message; never force-push, never merge into
`main` and never push without an explicit request.

## 9. Acceptance and reporting
Definition of done per milestone: implemented, tested (unit + integration + E2E where UI changed),
measured (`make knowledge-eval`, before/after on the same cases), documented (Definition of Done of
`docs/DOCUMENTATION_GOVERNANCE.md` §4, `make docs-check` green); `make up` still works offline
with synthetic fixtures and no external services. After each milestone report: files changed, implemented
behaviour, commands executed, test results, remaining blockers, next small step. Keep implementing rather
than only describing what to do.
Developer skills for recurring tasks live in `.claude/skills/` (project documentation, knowledge authoring, sync, templates,
retrieval evaluation, external knowledge, graph exploration, quality review); bounded M13 reviewers in `.claude/agents/`.
Rules for analysts' subject documentation (GigaCode doc skills) live in a separate repository — do not copy them here.
