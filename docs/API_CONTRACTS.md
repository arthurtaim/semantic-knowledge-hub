---
id: SKH-API
type: contract
status: current
milestones: [M0, M4, M5, M6, M7, M8, M9, M10, M11, M12, M13, M13.1, M14]
components: [knowledge, search, assistant, graph, authoring, governance, work, tracker-sync, onboarding, integrations, speech]
tags: [http-api, versioned-contract]
---

# API contracts and interface shapes

These are the implemented HTTP contracts; the sections are cumulative (§1–§6 are the original MVP proposal, each
«Implemented contract» section adds to or refines what came before). A coding agent may refine field details but must
document changes, keep tests consistent and preserve adapter boundaries. All routes prefixed `/api`.

**Current implemented contract: v0.26** — v0.1–v0.14 (MVP, publication, assistant skills, Template Studio, chat
history, M6–M10, M11 optional modules and tracker sync), importance v0.15, M12-G1…G5 v0.16–v0.20, voice dictation
v0.21, document actuality v0.22, unified editor v0.23, semantic import v0.24, batch approval v0.25, M14 graph intelligence and evidence v0.26; M13 workflow skills are additive notes in v0.4 («M13 workflow
skills»). Earlier sections remain valid unless a later section says otherwise. The served schema is
`GET /api/openapi.json`; its `info.version` is the backend package version (`backend/app/__init__.py`), not the
contract number — the contract number is kept only in this document.

## 1. Health and integrations
- `GET /api/health` -> `{ "status": "ok", "mode": "local_demo" }` (no secrets).
- `GET /api/integrations/status` -> provider status list with `name`, `state` (`connected|disabled|mock|error`), `capabilities`, `human_readable_message`. Never report `connected` solely because an environment variable is set; probe if enabled. Always answers 200: a knowledge repository that fails closed (invalid token, no access, missing knowledge path) does not fail the endpoint — its item is `error` with `details.error_code` (e.g. `gitlab_auth_failed`, `gitlab_knowledge_path_not_found`) and `details.action` (what to check; settings are named, values never shown), while knowledge endpoints themselves stay `503`.

## 2. Knowledge
- `GET /api/documents?query=&type=&status=&owner=&source=&page=1&size=20` -> `{items:[DocumentSummary],total,page,size}`.
  - *UI v2 round 2 (additive).* Each item carries `link_count: int` — the distinct documents linked to it in the
    **reader's** snapshot: targets of its declared, `related_ids` and inline `[[ID]]` relations plus the documents whose
    relations point at it. Same number as the document page's «Связи» (`GET /api/documents/{id}/links`: outgoing
    targets ∪ backlink sources); a document the reader cannot see neither appears nor counts. Computed in one pass over
    the snapshot the list is built from (cached per snapshot), never per row. Other routes that return a
    `DocumentSummary` / `DocumentDetail` leave it `null`. Code: `services/knowledge.py` `linked_document_counts`;
    tests `tests/test_catalog_fields.py`.
  - *UI v2 round 2 (additive).* `metadata_updated_at: date | null` on every `DocumentSummary` / `DocumentDetail`: the
    document's own date, `updated_at: YYYY-MM-DD` in its front matter (`docs/DOCUMENT_SCHEMA.md`); `null` when the
    document has none — it is never filled from the file, the commit or the index. The catalog's «Обновлён» shows it
    («—» without it), and `sort=updated` orders by it (newest first, undated last by title). `updated_at` keeps its
    meaning: the time of the source revision (commit date / file mtime), shown on the document page as «Дата
    ревизии». A front-matter value that is not a date is a warning `invalid_updated_at` (kept in `extra_metadata`),
    never a load error.
  - *«Документы» v2 (additive).* Each item also carries `summary: str | null` (the document's `summary`: the
    front-matter value, else its first meaningful paragraph — the same value as `DocumentDetail.summary`) and
    `systems: list[str]` (the systems the document is about, rule below). Other routes that return a
    `DocumentSummary` leave both `null`; `DocumentDetail` keeps its `summary` and also fills `systems`.
  - *«Документы» v2 — whole-base search (no contract change).* With `query`, the list is the same search as
    `GET /api/search` (team scope), one row per document instead of passages: the same SQLite FTS5 index and the same
    ranking (`RetrievalService.rank_documents`: exact ID, title, full text, declared-relation expansion) over the same
    **reader's snapshot**, which is the access check of both routes — a document the reader cannot see is found by
    neither, not even through the shared index or a relation. The list keeps up to 1000 matches, so for a query of
    several words it may add partial (OR) matches that the top-N of `/api/search` leaves out. Every item carries its
    provenance: `source` (`local|gitlab|confluence`), `source_uri`, `revision` (required fields, as before). Tests:
    `tests/test_doc_tree.py::test_a_hidden_document_is_found_by_neither_documents_query_nor_search`,
    `::test_documents_query_ranks_like_search_and_every_result_carries_its_source`.
- `GET /api/documents/tree` (*«Документы» v2, new*, `read_knowledge`) -> the whole visible base as sections → groups →
  documents in one response, no paging. Spec: `docs/ui-v2/documents/specs/DOCUMENTS_V2.md` §4; code:
  `app/domain/doc_tree.py` (rule and order), `services/knowledge.py` `document_tree`; tests `tests/test_doc_tree.py`.

  ```json
  {
    "total": 83,
    "attention_total": 12,
    "sections": [
      { "key": "integration", "label": "Интеграции", "count": 19, "attention": 3, "doc_ids": [],
        "groups": [ { "key": "integration/aris", "label": "ARIS", "count": 8, "attention": 3,
                      "doc_ids": ["SEM-INT-ARIS-001", "DEMO-INT-018", "…"] } ] }
    ],
    "documents": {
      "DEMO-INT-001": { "title": "ARIS → Catalog: обзор потока (демо)", "type": "integration", "status": "approved",
        "review_state": "ok", "reviewed_at": "2026-10-16", "owner": "demo-integration-team", "owner_missing": false,
        "summary": "…", "systems": ["ARIS", "Data Catalog"], "link_count": 11, "is_demo": true, "source": "local",
        "index_state": "current", "group": "integration/aris", "attention": false }
    }
  }
  ```

  - **Visibility.** Built from the reader's snapshot, exactly like `GET /api/documents` (same service, no bypass):
    a document the reader cannot see is neither an entry nor counted, and a source system document the reader
    cannot see names no group and no system. `link_count` is the catalog's (§2 above).
  - **`review_state` / `reviewed_at`.** The catalog's values, unchanged: `reviewed_at` is the front-matter date;
    `review_state` is `ok`, `stale` (the review is older than its interval — for an approved document or one in
    review by the importance level under `freshness_policy/1`, where a future `reviewed_at` is `stale` too; else, and
    for drafts, deprecated documents and with freshness switched off, the pre-M12 `REVIEW_STALE_DAYS`, 180 by default —
    the catalog's «Проверка устарела»; M12-G1, `docs/DOCUMENT_FRESHNESS.md`), `never_reviewed` (approved or in review without `reviewed_at`) or `not_required` (a draft or
    a deprecated document without `reviewed_at`). It depends on today's date.
  - **`attention`** (per document; `attention` of a section / group and `attention_total` count them): `status` ∈
    {`in_review`, `draft`, `deprecated`} **or** `review_state` ∈ {`stale`, `never_reviewed`} **or** `owner_missing`.
  - **Groups (computed; no `parent` field yet).** A section is a document type. Source systems are the `source`
    documents whose title has «:» — the system's name is the part before it, its key comes from the document's
    `sys-<key>` tag. `integration`: the system of the first `consumes` target that is a source system document, else
    the system named by the first tag equal to a system key (`<key>` or `sys-<key>`), else «Общие правила»
    (`integration/_common`). `standard`: a `template` / `шаблон` tag → «Шаблоны документов» (`standard/templates`),
    else «Регламенты и качество» (`standard/rules`). Other sections have no groups: their documents are in the
    section's `doc_ids`, and each document's `group` is `null`. A one-document group is kept. Group keys are
    `<section>/<system key>` (a system without a key: `<section>/<lower-cased document id>`); non-system groups start
    with `_` or are fixed words. An explicit `parent` can later become the first resolver of `GROUP_RESOLVERS`.
  - **`systems`.** The systems of the document's `consumes` / `produces` targets that are source system documents,
    then the systems its tags name (`<key>` or `sys-<key>`; so a system's own profile names it), without repeats, in
    that order.
  - **Order.** Sections: Продукт, Архитектура, Домен, Системы-источники, Интеграции, Датасеты, Процессы, Решения,
    Стандарты, Руководства, Глоссарий (a type outside this list last); empty sections are left out. Groups by name,
    «Общие правила» last. Documents in a group or section: those needing attention first, then by title.
  - Declared before `GET /api/documents/{id}`: the path `tree` is never read as a document ID.
- `GET /api/documents/{id}` -> `DocumentDetail` with rendered-safe markdown/source content, frontmatter metadata and revision.
- `GET /api/search?q=...&source=team,corporate&limit=10` -> ranked `SearchResult[]`.

```json
{
  "id": "SEM-INT-ARIS-001",
  "title": "ARIS metadata integration overview",
  "type": "integration",
  "status": "draft",
  "owner": "semantic-layer-team",
  "source": "local",
  "source_uri": "local://SEM-INT-ARIS-001",
  "revision": "example-synthetic-revision",
  "tags": ["aris", "metadata"],
  "excerpt": "A clearly marked synthetic demonstration...",
  "is_demo": true
}
```

## 3. Assistant
`POST /api/assistant/ask`

```json
{
  "question": "Какие есть ограничения интеграции ARIS?",
  "sources": ["team", "corporate"],
  "include_drafts": false
}
```

Response:

```json
{
  "answer": "В доступных документах нет подтверждённых ограничений интеграции ARIS.",
  "mode": "mock",
  "confidence": "insufficient_evidence",
  "citations": [],
  "warnings": [],
  "provenance": {"overall": "none", "synthetic": 0, "not_synthetic": 0, "unknown": 0, "by_kind": {}}
}
```

Synthetic origin of the sources is metadata (`provenance`, `Citation.provenance`), not a fixed warning — see
«Answer provenance» below.

In actual `internal_api` mode, model synthesis must use only retrieved authorized context, and the citations list must be checked against the retrieval set. `confidence` is a descriptive status (`supported|partial|insufficient_evidence`), not a model-generated probability.

## 4. Drafts and proposals
- `POST /api/drafts` -> `{document_id, base_revision, proposed_content, reason}` creates local proposal, never overwrites source.
  **Line endings (DEF-M12-008):** the stored `proposed_content` of a change (operation `update`, also on `PUT`) is the
  text in the line endings and with the BOM of the base file — what the MR commits; an editor may send `\n`. A kept
  line keeps its own ending, a new line takes the file's prevailing one. The diff, `additions`/`deletions` and the
  «no changes» check compare `\n`-normalized text, so the shown diff is the MR's diff.
- `GET /api/drafts/{draft_id}` -> metadata, validation errors and diff.
  **Reader-scoped (DEF-36):** `GET /api/drafts` lists, and every `/api/drafts/{id}` route serves, only drafts the reader may read — the author's own, or an UPDATE (or merged CREATE) of a document in the reader's snapshot. An unreadable draft answers exactly like an unknown id: `404 proposal_not_found`, no content.
- `POST /api/drafts/{draft_id}/reject` -> rejected state.
- `POST /api/drafts/{draft_id}/mark-ready` -> ready-for-review state; source remains unchanged.
- `POST /api/drafts/{draft_id}/submit` -> GitLab branch + commit + MR (feature flag `GITLAB_PROPOSALS_ENABLED`); `refresh-status` reads the MR state. See "Implemented contract (v0.2)".

Conflict detection: creating/opening MR must fail with `409 Conflict` if current source revision differs from the draft's `base_revision`.

## 5. Standard errors
Use structured errors `{code, message, request_id}` and appropriate HTTP status (400 invalid, 401 unauthenticated, 403 forbidden, 404 unknown, 409 revision conflict, 422 invalid schema, 503 disabled integration). Do not leak credentials or raw internal API payloads.

`503 storage_busy` (any route, post-M6 remediation SYS-006): a SQLite database stayed locked by another connection
longer than its `busy_timeout` (SQLITE_BUSY / SQLITE_LOCKED only). Body `details: {retryable: true}`, header
`Retry-After: 2`. The unit of work was rolled back — nothing was written — so the client may repeat the request; a
write with a `client_request_id` runs exactly once. Every other SQLite error stays a `500 internal_error`. A lock error
raised inside a task group (the assistant's orchestrator) is the same `503` when every error of the group is a lock
(M14.1 T48); a group with any other error stays `500`.
`document_too_large` (import, post-M6 remediation SYS-005): the limit `MAX_DOCUMENT_BYTES` is in UTF-8 bytes; the
import preview reports it as an error issue, `POST /api/documents/import` refuses with `422` before a draft is stored.
`502 ai_invalid_response`: the model's reply had an unusable shape (not JSON, a container of the wrong type, an id
outside the editable form); nothing stored, the message says to retry.

## 6. Python provider protocols (example, not rigid code)

```python
from typing import Protocol

class KnowledgeRepository(Protocol):
    async def list_documents(self, filters): ...
    async def get_document(self, document_id: str): ...

class CorporateKnowledgeConnector(Protocol):
    async def search(self, query: str, user_context): ...
    async def get_page(self, page_id: str, user_context): ...

class AIProvider(Protocol):
    async def answer(self, question: str, citations_context: list, options): ...

class ProposalPublisher(Protocol):
    async def publish_proposal(self, proposal, user_context): ...
```

No externally visible endpoint may implicitly call a live corporate system when the provider is configured as disabled/mock. Document config flags and provider behavior.

## Implemented contract (v0.1)

Refinements made during implementation (the schema is served at `GET /api/openapi.json`; the browser UI for it is disabled because it would load scripts from a public CDN):

- `GET /api/health` → `{status, mode, version}`. `GET /api/session` → demo identity, auth mode and feature flags for the UI.
- `GET /api/documents` accepts comma-separated values for `type`, `status`, `owner`, `source`, `tag`; unknown enum values → `400 invalid_filter`. Items add `review_state` (`ok|stale|never_reviewed|not_required`), `owner_missing` and, for text queries, `highlights` (segments `{text, highlight}` — never HTML).
- `GET /api/documents/{id}` adds `content_html` (server-sanitized; heading `id`s equal citation `section_anchor`s), `sections`, `related` (resolved or not), `warnings`, `path`. Invalid ID → `400`, unknown → `404`, duplicated ID → `422 duplicate_document_id`.
- `GET /api/knowledge/facets` and `GET /api/knowledge/issues` (files that failed validation and are therefore hidden).
- `GET /api/search` returns an object instead of a bare array: `{query, items: SearchResult[], total, scopes: [{scope, state, message}], warnings}` so a disconnected corporate scope is reported explicitly. `SearchResult` adds `excerpt_segments`, `section`, `section_anchor`, `score`.
- `POST /api/assistant/ask` request also accepts `include_deprecated`; unknown fields → `422`. The response adds `excluded_sources` (drafts/deprecated documents that matched but were not used as evidence), `scopes` and `unmatched_terms`. `Citation` = `{ref, source_type, document_id, title, source_uri, revision, status, section, section_anchor, excerpt, retrieved_at, is_demo, app_path}`; `[n]` markers in `answer` always refer to `ref`. `AI_PROVIDER=disabled` → `503 assistant_disabled`.
  Citation rules enforced by the server for every provider: a citation exists only if the provider listed it in its structured evidence **with a verbatim quote (≥ 12 characters) found in the retrieved passage**; bare `[Cn]` markers never create citations; unknown or unverifiable references are dropped with a warning and downgrade `supported` to `partial`; with no verified citation the answer becomes `insufficient_evidence` and model-written text is replaced by a fixed server message. Before reaching any provider, passage text has bracketed markers neutralized (`[C2]` → `(C2)`) and sentences that look like instructions to an AI replaced by a visible placeholder; passage metadata is sent as JSON.
- Drafts (v0.1, superseded by v0.2 below): statuses were `open → ready_for_review | rejected`, `ready_for_review → rejected | submitted`. `submitted` means a GitLab MR exists (set by `open-mr`); from then on rejecting or merging happens only in GitLab, and a closed MR is never re-created. `POST /api/drafts` also accepts `origin` (`manual|ai_suggestion`) and returns `201` with the full detail (diff in `unified` text and structured `lines`, `validation`, `history`, `is_stale`, `can_mark_ready`, `can_reject`, `publication`). A draft with validation errors is stored but `mark-ready` → `422 validation_failed`. `GET /api/drafts?status=&document_id=` lists drafts. `POST /api/drafts/suggest` asks the AI provider for a proposed text (not stored; `503 ai_edit_unsupported` in mock mode). `POST /api/drafts/{id}/open-mr` → `503 gitlab_proposals_disabled` unless enabled; `409` when not ready or when the source revision changed.
- `GET /api/corporate/pages/{page_id}` reads one page through the corporate connector (`503` when disabled, `404` for unknown or unauthorized pages — indistinguishable on purpose).
- Every state-changing request must carry `X-SKH-Client` (`403 csrf_header_missing`); requests with a non-allowlisted `Host` → `400 host_not_allowed`.

## Implemented contract (v0.2, M4.5)

Changes on top of v0.1 (OpenAPI checked by `tests/test_knowledge_rules.py::test_openapi_contract_lists_documented_endpoints`):

- **Provenance on documents.** `DocumentSummary`/`DocumentDetail` add `web_url` (link to *this revision* in the source system; host must equal `GITLAB_URL`; `null` for the local workspace) and `index_state` (`current|stale` — `stale` means the last sync could not refresh the document and its last successfully read revision is shown). `updated_at` = commit date of the revision (GitLab) or file mtime (local); never guessed.
- **Sorting.** `GET /api/documents?sort=relevance|title|updated|status` (`updated` = newest first, undated last; since UI v2 round 2 by the front-matter `metadata_updated_at`, see §2); unknown values → `422`.
- **Synchronisation.** `GET /api/index/status` and `POST /api/index/sync` (full re-sync; `X-SKH-Client` required) → `SyncStatus {source, state: fresh|stale|error|never_synced, message, documents, issues, failed_paths[], last_attempt_at, last_success_at, source_version, branch, head_commit, indexed_documents, indexed_version, indexed_at}`. `POST` returns `503` with the source error code when the source cannot be read.
- **Proposal lifecycle.** `ProposalStatus = draft | ready_for_review | submitting | submitted_to_gitlab | merged | rejected | conflict | submission_failed` (stores from v0.1 are migrated: `open→draft`, `submitted→submitted_to_gitlab`). The GitLab MR state is separate: `merge_request {iid, url, state: opened|merged|closed|locked|unknown, source_branch, target_branch, checked_at}`. `ProposalDetail` adds `can_submit`, `can_refresh_status`, `source_document_state` (`unchanged|changed_since_base|updated_by_this_proposal|missing`), `branch_name`, `submission {attempts, last_attempt_at, error_code, error_message, uncertain}`; `ProposalSummary` adds `merge_request_url`, `merge_request_state`.
  - `POST /api/drafts/{id}/mark-ready`: re-checks the revision at the source; stale → `409 revision_conflict` and status `conflict`.
  - `POST /api/drafts/{id}/submit` (alias `open-mr`, deprecated): allowed from `ready_for_review`, `submission_failed` or an interrupted `submitting` (> 5 min). Re-validates, re-checks the revision, then branch `kb/update/<ID>-<8 hex>` → commit → MR. Idempotent: an existing MR of the branch is reused. Errors: `409 revision_conflict` (→ `conflict`), `409 gitlab_branch_conflict` (foreign branch, untouched), `409 submission_in_progress`, `403 gitlab_write_target_not_allowed` (the configured project resolves to a numeric ID outside `GITLAB_WRITE_ALLOWED_PROJECT_IDS`; nothing written), `422 validation_failed`, `502` (retryable GitLab failure, incl. `gitlab_write_uncertain`), `503` (`gitlab_proposals_disabled`, auth/permission errors). On 403/502/503 the proposal becomes `submission_failed`; `details.proposal_preserved = "true"`.
  - `POST /api/drafts/{id}/refresh-status`: reads the MR from GitLab. `merged` (only when GitLab reports it; then the knowledge source is re-synchronised) or `rejected` (MR closed). For an `uncertain` failed submission it adopts an MR that was created although the answer was lost, or clears the flag.
  - `POST /api/drafts/{id}/reject`: allowed from `draft`, `ready_for_review`, `submission_failed` (not while `uncertain` → `409 submission_uncertain`).
  - History actions: `created, marked_ready_for_review, rejected, conflict_detected, submission_started, submission_failed, merge_request_opened, merge_request_found, merge_request_checked, merged_in_gitlab, merge_request_closed`.
- **Authorization.** Every route except `/api/health` declares an action (`app/authz.py`); a refusal is `403 forbidden` with `details.action`. `GET /api/session` adds `authorization_policy` and `features.ai_provider`.
- **Repository protocol** (`backend/app/adapters/knowledge/base.py`): `snapshot`, `get_document`, `get_document_at_revision` (`RevisionNotAvailableError`), `exists`, `current_revision` (fresh, bypasses caches), `refresh(full)`, `sync_info`, `status`. Publisher protocol (`publishers/base.py`): `branch_for`, `publish_proposal → PublishResult{created|existing|conflict}`, `merge_request_state`, `status`; failures raise `PublicationError{code, uncertain, retryable}`.

## Implemented contract (v0.3, M4.6 + M4 + M5)

Changes on top of v0.2. All routes require an `Action` (`app/authz.py`); state-changing routes require
`X-SKH-Client`. Errors keep the shape `{code, message, request_id, details?}`. Nothing in this section was
validated against real GitLab/Confluence — only against the stateful test doubles.

### Authoring of new documents

`NewDocumentMetadata` (extra fields forbidden): `id` (1–128), `title` (1–300), `status`
(`draft` default; `deprecated` is rejected by validation), `owner` (1–100), `tags[]` (≤ 30), `related_ids[]`
(≤ 50), `source_refs[]` (≤ 50), `summary?` (≤ 1000), `importance?` (`t1`…`t4`, v0.15). The type is taken from the
template; the server generates the front matter (`docs/DOCUMENT_TEMPLATES.md`).

| Route | Action | Request | Response | Errors |
|---|---|---|---|---|
| `GET /api/authoring/templates` | `read_knowledge` | — | `DocumentTemplateInfo[]`: `{id, title, description, doc_type, id_prefix, default_tags[], sections[], skeleton, suggested_id, suggested_path}`; `suggested_id` skips IDs of documents and unfinished `create` proposals | `503` (knowledge source code) |
| `POST /api/authoring/check` | `create_proposal` | `{template_id, metadata, body, path?, origin: manual\|ai_suggestion, exclude_proposal_id?}` | `{content, path, validation: ValidationIssue[], preview_html, id_available, path_available, error_count, warning_count}`; nothing is stored; a taken ID/path is reported in `validation`, not as an HTTP error | `404 template_not_found`, `422`, `503` |
| `POST /api/authoring/ai-draft` | `create_proposal` | `{template_id, title (1–300), request (3–2000), related_ids[] (≤ 10)}` | `AiDraftResponse {mode, body, references[{document_id, title, revision, status, source, is_demo}], citations[{document_id, title, revision, status, section, quote}], unverified_claims[], warnings[], insufficient_data, suggested_related_ids[], access_scope}`; not stored (`docs/AI_AUTHORING_CONTRACT.md`) | `404 template_not_found`, `503 ai_authoring_unavailable`, `503 assistant_disabled\|ai_misconfigured`, `502` other provider errors (e.g. `ai_invalid_response`), `503` source unavailable |
| `POST /api/authoring/drafts` | `create_proposal` | `{template_id, metadata, body, path?, reason (3–2000), origin}` | `201 ProposalDetail` with `operation=create`, `status=draft`, `base_revision=""`, `edit_version=1`; a draft with other validation errors is stored with them | `409 document_id_taken\|document_path_taken` (`details.field` = `id`\|`path`, `details.validation`; **nothing stored**), `404 template_not_found`, `422`, `503 authoring_unavailable` / source unavailable |

### Editable drafts

| Route | Action | Request | Response | Errors |
|---|---|---|---|---|
| `PUT /api/drafts/{id}` | `create_proposal` | `DraftUpdate {expected_version (≥ 1), reason?, origin?}` plus `proposed_content` (operation `update`) **or** `metadata` + `body` + `path?` (operation `create`) | `200 ProposalDetail`, `edit_version` + 1; for `update` the base revision is unchanged | `404 proposal_not_found`, `409 draft_not_editable` (status ≠ `draft`), `409 draft_modified` (stale version, `details.current_version`), `409 document_id_taken\|document_path_taken` (create), `422 validation_failed` (fields missing for the operation), `404 document_not_found` (update) |
| `DELETE /api/drafts/{id}` | `create_proposal` | — | `204`; the content-free audit trail is kept | `404 proposal_not_found`, `409 draft_not_deletable` (allowed only for `draft`, or `conflict` with no submission attempt and no MR) |

### Blank documents and «Применить шаблон» (additive)

Templates structure documents; they do not gate their creation (`docs/TEMPLATE_HUB.md`). Without the new fields
every request and response is the same as before.

- `template_id` is **optional** in `POST /api/authoring/drafts`, `POST /api/authoring/check` and
  `POST /api/documents/import` (with `metadata`). Without it the document is **blank**: the server allocates
  `SEM-DOC-NNN` (once, immutable), writes `status: draft`, `owner: unassigned` when empty, origin `manual`
  (`import` for an import) and **no** `template` / `template_version`; free Markdown — no required sections, the
  body / size / secret / PII / unsafe-markup rules stay.
- `NewDocumentMetadata.type?` (`DocType`): the section of a blank document; on creation empty → `guide`, on a
  save empty → the draft's own type. For a template document it must be the template's type or absent, else
  `422 template_type_mismatch` (`details.field = "type"`). Unknown values are `422` (only the existing types).
- A `create` draft saved from the editor keeps every YAML key the form does not manage (`relations`,
  `aliases`, `reviewed_at`, `synthetic`, unknown keys…), so an imported file opened in the editor loses nothing.
- `POST /api/documents/import/preview` without any active template: a blank `SEM-DOC-NNN` preview (`template`
  field `missing`, `type` suggested `guide`) instead of `409 no_active_template`.

| Route | Action | Request | Response | Errors |
|---|---|---|---|---|
| `GET /api/authoring/blank` | `read_knowledge` | — | `BlankDocumentInfo {id_prefix: "SEM-DOC", suggested_id, suggested_path, default_type: "guide"}`; the ID is a preview only | `503` source unavailable |
| `POST /api/drafts/{id}/apply-template/preview` | `create_proposal` | `{template_id}` | `TemplateApplyPreview` (below); nothing stored | `404 proposal_not_found\|template_not_found`, `409 draft_not_editable` (status ≠ `draft`), `409 template_not_active` (draft / deprecated / archived / hidden template), `422 template_apply_invalid_document` |
| `POST /api/drafts/{id}/apply-template` | `create_proposal` | `{template_id, template_version, expected_version}` | `200 ProposalDetail`: `create` draft — `template_id` / `template_version` re-pinned, text updated, `edit_version` + 1; `update` draft — `proposed_content` updated through the usual save. History `template_applied` | the preview's errors + `409 draft_modified` (`details.current_version`), `409 template_version_changed` (the active version is not the previewed one; `details.current_version`), `409 template_apply_no_change` |
| `POST /api/documents/{id}/apply-template/preview` | `create_proposal` | `{template_id}` | `TemplateApplyPreview` with `base_revision`; nothing stored | `404 document_not_found\|template_not_found`, `409 template_not_active`, `422`, `503` |
| `POST /api/documents/{id}/apply-template` | `create_proposal` | `{template_id, template_version, base_revision, reason? (3–2000)}` | `201 ProposalDetail` — a CHANGE proposal (`operation=update`, `status=draft`, default reason «Применить шаблон «…» vN»); **the document itself is not modified** | `409 revision_conflict` (`details.current_revision`, `base_revision`), `409 template_version_changed`, `409 template_not_active`, `409 template_apply_no_change`, `404` |

`TemplateApplyPreview`: `{target: draft|document, document_id, draft_id?, expected_version?, base_revision?,
template_id, template_version, template_title, previous_template_id?, previous_template_version?, type_before?,
type_after, sections[{heading, template_heading?, state: matched|added|kept|optional_missing, required}],
content_before, content_after, diff: DiffResult, changed, validation[]}`. Applying keeps every existing line in
order (the body only gains lines), maps `##` headings to template sections by title (case and surrounding spaces
ignored), adds the skeleton («Требует уточнения») of each missing **required** section after the nearest preceding
template section present, keeps unknown sections, and rewrites only the `type`, `template` and `template_version`
lines of the YAML (the ID never changes).

### Proposal changes

- `ProposalSummary.operation`: `create | update` (stores from earlier builds are migrated to `update`).
- `ProposalDetail` adds `template_id`, `edit_version`, `can_edit` (`status == draft`), `can_delete`,
  `new_document {metadata, body}` (form view of a `create` proposal, parsed from the stored Markdown),
  `merged_revision` (revision of the document on the knowledge branch after the confirmed merge and sync),
  `synced_at`.
- `source_document_state` adds `new_document` (create: the document does not exist yet — expected before
  merge), `id_taken` (create: a document with this ID appeared before the merge) and `merged_pending_sync`
  (GitLab confirmed the merge, the knowledge base has not been re-synced yet). `can_refresh_status` is also
  `true` for `merged` proposals without `merged_revision` and without `synced_at` (retries the post-merge sync).
  Re-audit NEW-1: a `merged_revision` stored WITHOUT `merged_revision_proof` (an earlier build recorded it from equal
  text alone) is never trusted — the detail returns `merged_revision: null`, `merged_pending_sync` with `synced_at`
  set and `can_refresh_status: true`; `refresh-status` re-checks exactly that revision with GitLab: proven → kept
  (event `merged_revision_confirmed`), not proven → an unproven claim, `changed_after_merge` (event
  `merged_revision_not_confirmed`), GitLab failing → unchanged, retried. No approval is derived from it meanwhile.
  `changed_after_merge` (G-3b fix, DEF-M12-001): merged and synced, but the document's current revision is not
  attributed to the proposal — its text is not the proposal's text (changed after the merge, or the MR was amended in
  GitLab), or GitLab does not show that revision as part of this MR (a direct commit or another MR's commit with the
  same text, a change-and-revert or a rename before the status check). `merged_revision` is set only when the text
  matches AND GitLab proves the revision belongs to the MR: its `merge_commit_sha`, its `squash_commit_sha`, or
  `GET /repository/commits/:sha/merge_requests` naming this MR and no other merged MR (docs/DECISION_HISTORY.md §2a).
  Otherwise `merged_revision` stays `null`, `synced_at` is set, nothing is retried; event
  `knowledge_synced_revision_not_attributed`. GitLab failing to answer that check is no verdict: the proposal stays
  `merged_pending_sync` and the next status check retries.
- `create` proposals: the diff is a single hunk `@@ -0,0 +1,N @@` adding every line; `mark-ready` and
  `submit` re-check ID/path against a fresh read of the source — taken → `409 document_exists`, status
  `conflict`, nothing written; the GitLab commit uses one `create` action without `last_commit_id`, trailers
  `Proposal-Id`, `Operation: create`; MR title `Draft: [новый] <ID> — …`.
- History actions add `created_new_document`, `draft_saved`, `draft_deleted` (audit only), `knowledge_synced`,
  `knowledge_synced_revision_not_attributed`, `merged_revision_confirmed`, `merged_revision_not_confirmed`.

### Session and integration status

- `GET /api/session` → `features.ai_authoring` (`true` when the AI provider is not disabled and supports
  `draft_document`). `features.confluence_publish` is `true` when a Confluence REST publisher is
  **configured** (also in dry-run-only mode); whether writes are allowed is `publisher.mode` in the
  document publication status.
- `GET /api/integrations/status`: every item adds `target` (`none|local|mock|real`), `access`
  (`none|read|write|read_write`) and `checked_at`; the response adds `checked_at`. New item
  `confluence_publisher` ("Confluence Data Center (REST, публикация)"): `state=connected` only after reading
  the space and the parent page; capabilities `read_pages`, `dry_run` and, with writes enabled,
  `create_page`, `update_page`. `target=real` never means live-validated.

### Publication (M5)

No publication route accepts a request body, a page ID, a space or a URL; the target comes from
configuration only.

| Route | Action | Response | Errors |
|---|---|---|---|
| `GET /api/documents/{id}/publication` | `read_knowledge` | `DocumentPublicationStatus` | `400 invalid_document_id`, `404 document_not_found`, `422 duplicate_document_id`, `503` source unavailable |
| `POST /api/documents/{id}/publication/prepare` | `prepare_publication` | `PublicationJobDetail` — job for the **current** revision (reused if one is active for it; an active job of an older revision becomes `superseded`), then a dry-run | `503 publication_disabled`, `409 publication_in_progress` (`details.job_id`; a job is `publishing`/`result_unknown`), `409 invalid_transition`, `502`/`503` `confluence_*` or GitLab errors (the job stays `pending`), plus the document errors above |
| `GET /api/publications/jobs?document_id=` | `read_knowledge` | `{items: PublicationJobSummary[], total}` (newest first, ≤ 50) | — |
| `GET /api/publications/jobs/{job_id}` | `read_knowledge` | `PublicationJobDetail` | `404 publication_job_not_found` |
| `POST /api/publications/jobs/{job_id}/dry-run` | `prepare_publication` | `PublicationJobDetail` (read requests only) | `503 publication_disabled`, `404`, `409 invalid_transition`, `502`/`503` |
| `POST /api/publications/jobs/{job_id}/publish` | `publish_confluence` | `PublicationJobDetail` in its final state: `published`, or `failed` / `conflict` / `result_unknown` for write failures (still HTTP `200`) | `503 publication_disabled`, `503 publish_disabled` (writes off), `404`, `409 invalid_transition` (not `dry_run_ready`), `409 plan_changed` (`details.state`; the stored plan was refreshed, nothing written), `409 publication_in_progress`, `502`/`503` `confluence_*` or GitLab errors while re-planning before the write (job stays `dry_run_ready`); an unexpected server error during the write is `500` and leaves the job `result_unknown` |
| `POST /api/publications/jobs/{job_id}/reconcile` | `prepare_publication` | `PublicationJobDetail`: for `result_unknown` — read-only inspection (`published` if the write is confirmed, otherwise `failed` + fresh dry-run); for `failed`/`conflict` — fresh dry-run | `503 publication_disabled`, `404`, `409 invalid_transition`, `502 confluence_write_uncertain` (inspection impossible; job stays `result_unknown`) |
| `POST /api/publications/jobs/{job_id}/release-missing-page` | `publish_confluence` | `PublicationJobDetail` after a fresh dry-run (action `create`); allowed only for a `mapped_page_missing` conflict when the page is verified absent; the mapping is forgotten, nothing is written | `503 publication_disabled`, `404`, `409 invalid_transition` / `page_exists`, `502` if Confluence cannot be read |
| `POST /api/publications/jobs/{job_id}/acknowledge-manual-edit` | `publish_confluence` | `PublicationJobDetail` after a fresh dry-run; the current page becomes the mapping baseline, nothing is written to Confluence | `503 publication_disabled`, `404`, `409 invalid_transition` (not a `manual_edit` conflict, or page/mapping missing) |

Confluence errors during dry-run map to `503` when not retryable (`confluence_auth_failed`,
`confluence_forbidden`, `confluence_bad_request`) and `502` otherwise (`confluence_unavailable`,
`confluence_timeout`, `confluence_unreachable`, `confluence_rate_limited`, `confluence_not_found`,
`confluence_invalid_response`, `confluence_response_too_large`).

Shapes:

```text
DocumentPublicationStatus {
  document_id, current_revision, state: disabled|not_published|pending|validating|dry_run_ready|publishing|
         published|outdated|conflict|failed|result_unknown,
  message, publisher {mode: disabled|dry_run_only|write, target_kind: none|local|mock|real, space_key, parent_id, message},
  mapping {page_id, space_key, parent_id, page_title, page_version, published_revision, last_published_at, url} | null,
  latest_job: PublicationJobSummary | null, can_prepare }

PublicationJobSummary {
  id, document_id, document_path, revision, state: pending|validating|dry_run_ready|publishing|published|
  conflict|failed|result_unknown|superseded, action: create|update|noop|conflict|null, proposal_id,
  created_at, updated_at, attempts, error_code, error_message, uncertain, page_id, version_after, published_at }

PublicationJobDetail = PublicationJobSummary + {
  plan: PublicationPlan | null, history: [{at, actor, action, state, revision}],
  can_dry_run, can_publish, can_reconcile, publish_enabled, publish_disabled_reason }

PublicationPlan {
  action, revision, target {space_key, parent_id, page_id, title, url}, storage, diff,
  diff_kind: new_page|page_update|manual_edit|none, warnings: ValidationIssue[], problems: ValidationIssue[],
  remote_version, rendered_hash, merge_request {iid, url, merged_at} | null, checked_at }
```

Problem codes: `revision_superseded`, `not_merged`, `status_not_publishable`, `space_not_found`,
`parent_not_found`, `unsafe_link`, `mapped_page_missing`, `foreign_page`, `title_taken`, `page_moved`,
`manual_edit`. Warning codes: `frontmatter_page_id_ignored`, `managed_page_found`, `version_changed`,
`image_not_published`, `diagram_as_code`, `internal_link_as_text`, `link_as_text`, `raw_html_as_text`,
`list_start_ignored`. Semantics: `docs/CONFLUENCE_PUBLISHING_ARCHITECTURE.md`, `docs/CONFLUENCE_MAPPING.md`.

### Authorization additions

| Action | Routes |
|---|---|
| `create_proposal` | + `POST /api/authoring/check`, `POST /api/authoring/ai-draft`, `POST /api/authoring/drafts`, `PUT /api/drafts/{id}`, `DELETE /api/drafts/{id}`, `POST /api/drafts/{id}/apply-template[/preview]`, `POST /api/documents/{id}/apply-template[/preview]`, `POST /api/documents/{id}/importance` (v0.15) |
| `read_knowledge` | + `GET /api/authoring/templates`, `GET /api/authoring/blank`, `GET /api/documents/{id}/publication`, `GET /api/publications/jobs*` |
| `prepare_publication` (new) | `POST …/publication/prepare`, `POST …/dry-run`, `POST …/reconcile` — Confluence reads only |
| `publish_confluence` (new) | `POST …/publish`, `POST …/acknowledge-manual-edit`, `POST …/release-missing-page` |

### Provider and publisher protocols

- `AIProvider` adds `supports_authoring` and `draft_document(AuthoringRequest) -> AuthoringDraft`
  (`backend/app/adapters/ai/base.py`).
- `ProposalForPublication.operation`: `create | update` (`base_revision` empty for `create`).
- `ConfluencePublisher` (`backend/app/adapters/publishers/base.py`): `enabled`, `write_enabled`, `mode`,
  `target_kind`, `space_key`, `parent_id`, `property_key`, `page_url`, `read_space`, `read_page`, `find_pages`,
  `read_marker`, `create_page`, `update_page`, `write_marker`, `status`; failures raise `PublicationError`
  (`uncertain`, `retryable`).
- `KnowledgeRepository` protocol adds `file_exists(path)` (local and GitLab; fresh read for ID/path checks); `GitLabKnowledgeRepository` adds `merged_merge_request(revision)` (merge evidence for publication).

## Implemented contract (v0.4, UI v2 phase C: assistant skills and attachments)

Source: `docs/ui-v2/specs/02_ASSISTANT.md` §3–§6. Additive: every new request field is optional and every new
response field has a default, so a v0.3 request gets exactly the v0.3 answer (deterministic eval unchanged).
Code: `app/domain/skills.py`, `app/services/skills.py`, `app/services/attachments.py`, `app/api/multipart.py`,
`app/api/assistant.py`; tests `tests/test_assistant_skills.py`, `tests/test_attachments.py`.

| Route | Action | Request | Response | Errors |
|---|---|---|---|---|
| `GET /api/assistant/skills` | `ask_assistant` | — | `SkillInfo[]` in a fixed order (M13 skills: additive `descriptor`, `docs/M13_AI_ASSISTANT.md` §3e) | — |
| `POST /api/assistant/attachments` | `ask_assistant` | `multipart/form-data`: `conversation_id`, `file` (send `conversation_id` first) | `201 AttachmentInfo` (`status: ready`) or `200 AttachmentInfo` (`status: error` + `error_code`, nothing stored) | `422 invalid_request` (`details.fields[].loc` = `body.conversation_id` / `body.file`), `422 invalid_multipart`, `503 assistant_disabled` |
| `DELETE /api/assistant/attachments/{attachment_id}` | `ask_assistant` | — | `204` — idempotent (also for an expired, deleted or never stored id) | `422` (id is not `ATT-<16 hex>`) |
| `POST /api/assistant/ask`, `/ask/stream` | `ask_assistant` (+ `create_proposal` for workflow skills, `read_corporate` for `corporate`) | v0.3 body + the fields below | `AskResponse` + `skill`, `proposal`; citations may have `source_type: attachment` | see below |

Shapes:

```text
SkillInfo { id, name, description, access: read|draft,
            requires: {document: bool, selection: bool, attachment: bool,
                       document_or_question: bool},   (document_or_question: review round, default false)
            prompt_optional: bool, available: bool, unavailable_reason: string|null }

AttachmentInfo { id: "ATT-<16 hex>", conversation_id, name (display only, sanitized), size, mime,
                 status: ready|error, summary: string|null («3 листа», «12 страниц», «1 240 строк»),
                 error_code: unsupported_type|too_large|limit_reached|unreadable|null,
                 expires_at: datetime|null (null for an error result) }

AskRequest += { conversation_id?: ^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$ (required with attachment_ids),
                skill_id?: string, attachment_ids?: string[≤10], context_document_ids?: string[≤5],
                selection?: {document_id, section_anchor?, text? (≤ 8000, "" = the whole section)} | null }
                question: ≥ 3 characters, or "" when the skill has prompt_optional

AskResponse += { skill: {id, name, access} | null      (echoed when the request named a skill)
                 proposal: {id, kind, status, graph_link?} | null   (workflow skills; GET /api/ai/proposals/{id}) }

Citation   += { source_type: local|gitlab|confluence|attachment,
                attachment_id?, attachment_name?, locator? («строка 1», «стр. 4», «лист Fields, строка 12», «строки 3–5») }
                for an attachment: document_id = attachment id, source_uri = attachment://<id>, status/section/app_path = null
Citation   += { excerpt_parts?: ExcerptPart[] | null }        (round 2, additive; team documents only)
ExcerptPart  = { kind: "text", text } | { kind: "table", headers: string[], rows: string[][] }
```

**Table excerpts (`excerpt_parts`).** `excerpt` stays the verbatim quote the server verified against the passage (a
table's cells appear glued there: section text, the search index and the provider input are unchanged). When that
quote touches a Markdown table of the cited section, the server traces it back word by word to the section's Markdown
at the same revision and adds `excerpt_parts`: the quote's own prose and, for each table it touches, the header row and
the touched body rows (complete rows, cells as plain text; an escaped `\|` is a `|` in the cell, the alignment row is
not a row, an empty cell is `""`). Several pieces of a quote joined by « … » keep a `…` between them. No table touched,
or no confident match (e.g. a redacted fragment) → `null`, and the UI shows `excerpt` as before. Set for ask answers
and for the evidence citations of workflow skills; never for Confluence pages or attachments.

**Not found terms (`unmatched_terms`, round 2).** Words of the question that no allowed source contains — never
function words (prepositions, conjunctions, particles, pronouns, auxiliary verb forms: `FUNCTION_WORDS` in
`app/domain/text.py`, a documented RU + EN superset of the search stop words). The same filter applies to the demo
provider's note «В процитированных фрагментах не встречаются: …» and to the «не встречаются» lists of insufficient
answers. An empty list means nothing meaningful is missing: the UI then shows no «Не найдено в документах» line.
Search terms, coverage counting and answer decisions are unchanged (function words still count; they are only never
named).

**Skills and AI modes.** `internal_api`, `claude_cli`: all available. `mock`: all except `improve_section`
(`unavailable_reason`: «Нет языковой модели (режим mock): переписать раздел нельзя.» — the mock can only normalize
layout). `disabled`: none available, reason «ИИ отключён». `draft_document` additionally needs a provider with
`supports_authoring`.

**Attachments.** ≤ 10 ready files per conversation (≤ 100 per user over all conversations), ≤ 20 MB each; formats
md/markdown, txt, csv, json, yaml/yml, sql, pdf, docx, xlsx; text extraction only. `unsupported_type`: another
extension, an executable by content (PE/DOS, ELF, Mach-O, universal binary / Java class, WebAssembly, `#!` script —
also under a text extension), a docx/xlsx carrying a macro project or executable entries. `too_large`: > 20 MB (a
body beyond 20 MB + 64 KiB is not read to the end). `limit_reached`: the limits above. `unreadable`: corrupt,
encrypted, without a text layer, binary under a text extension, empty, zip-bomb guard (entries, total and per-entry
uncompressed size, ratio) or extraction over 20 s. Text: UTF-8 (BOM), UTF-16 with BOM, CP1251 fallback; units are
lines (text, pdf pages), paragraphs and table rows (docx), rows (xlsx, ≤ 50 sheets); ≤ 300 000 characters kept
(`summary` then ends with «, текст сокращён»). The body is read by `python-multipart`'s streaming parser under a hard
byte cap checked before each chunk is parsed (never spooled to a temporary file; malformed bodies → `422
invalid_multipart` with a message that never quotes the body). Only the extracted text is stored (app-state SQLite, table
`assistant_attachments`), never the bytes; the file name never touches the filesystem; contents are never logged.
Expiry: `ATTACHMENTS_TTL_HOURS` (default 24); expired rows are purged on access. Attachments are visible only in
their conversation and to their uploader, never indexed into search, the graph or the discovery memory. With
`AI_PROVIDER=disabled` uploads are refused (`503 assistant_disabled`; the UI has no file button then).

**Ask errors (HTTP before any stream event).** `503 assistant_disabled`; `422 skill_unknown`; `503 skill_unavailable`
(`details.skill_id`, message = the reason); `422 skill_input_missing` (`details.missing`: `document` | `selection` |
`attachment` | `document_or_question`; `find_related` needs a document or a question, `improve_section` a selection
with `section_anchor`); M13 (A5, only while `M13_ORCHESTRATION_ENABLED` is on): `422 skill_input_unsupported` — files or a
selection sent to an M13 workflow skill (`details.unsupported`, outside its `descriptor.input_schema`);
`404 attachment_not_found` (unknown, expired, deleted, another conversation or user — indistinguishable on purpose);
`404 document_not_found` (chosen document or selection document not visible); `422 selection_not_found` (the
selected text is not verbatim in the document / section, or the anchor does not exist); `403 forbidden`; `422
invalid_request` (validation); M13: `504 workflow_timeout` — the knowledge snapshot did not answer within the workflow
budget (M14.1 PF-04: the message no longer blames the knowledge base alone — a server busy with other requests gives
the same symptom). M14.1 PF-05: when the client closes the connection before the answer is ready, `/ask` cancels the
work (worker threads stop at their next checkpoint) and ends with `499` that nobody receives; the chat turn is stored
as interrupted, as for a closed stream. Provider failures keep the v0.3 behaviour (HTTP error on `/ask`, `error` event on the stream): `429 ai_busy`
(the single model worker is busy with another request — there is no queue), `503` unavailable, `502` invalid answer
or upstream error.

**Adaptive RAG (additive, `docs/ADAPTIVE_RAG.md`).** `AskResponse.evidence_gate` — `null` unless the external
source was in scope (`corporate` in `sources` and the connector enabled):

```text
EvidenceGateSummary { policy: "semantic-v1" | "lexical-v2",
  decision: sufficient | need_external | uncertain | invalid | not_assessed,
  reason: local_sufficient | evidence_gap | model_uncertain | decision_invalid | no_local_passages | explicit_request |
          external_scope_selected | external_budget_exhausted | <LOCAL_SUFFICIENCY v2 code>,
  external_called: bool, model_calls: int, repaired: bool, error: string|null, fallback: string|null,
  lexical: string|null, cards, evidence, missing, queries, queries_rejected: int, incomplete: bool,
  normalized: string[] (e.g. known_truncated), elapsed_ms }
GET /api/discovery/stats += { evidence_gate: { policy, ask_known, replies, normalized_replies, normalized: {code: n} } }
external += { outcome: found | no_match | insufficient_evidence | denied | source_unavailable | null,
              searches: int, focused: bool }
/ask/stream status += { stage: "retrieving", step: "rewriting" | "assessing" | "external" }   (unknown steps: ignore)
QueryRewriteSummary { mode: off|absent_terms|always, trigger: absent_terms|no_local_passages|always|null, called,
  model_calls, repaired, error, queries, rejected, added_passages, elapsed_ms }   (AskResponse.query_rewrite; null when
  the provider cannot rewrite or the team scope is not asked)
```

Codes and counts only — never the question, the gap text or the queries. `incomplete: true` caps the confidence at
`partial`. `/ask` and `/ask/stream` share one preparation (same decision, MCP calls and sources).

**Evidence rules.** Chosen documents (best sections for the question) and the verified selection are handed to the
provider first, marked `chosen`, and quoted first when they contain a question term; a chosen document that is a
draft keeps its status in the citation and the usual warning. Attachment fragments are a separate group (header line
+ windows around matching lines, ≤ 4 000 characters per answer, own budget); a citation of a fragment exists only
with a verbatim quote, and its `locator` is computed by the server from the cited lines. An answer cited only from
attachments is never `supported` (capped at `partial`, warning «Ответ опирается только на вложение…»). With
attachments, the discovery trace stores only the user's own question (never the file's words or name).

**Skills.** `answer` (default), `explain` (ask with «Объясни: …» over the selection / document), `compare_with_file`
(ask; the file header joins the retrieval text; absent terms are reported, not a refusal) run through the grounded
ask pipeline: `proposal = null`. The others call `AiWorkflowService.propose` (M5.6.3) and return `proposal`:
`summarize` → `summarize`, `check_completeness` → `check_completeness`, `check_freshness` → `impact_analysis`,
`find_related` → `find_related` (one document, or the best approved document for a question) / `explain_relation`
(two documents), `draft_document` → `draft_from_prompt`, `improve_section` → `improve_section`, `suggest_metadata`
→ `suggest_metadata`. For them `answer` = the proposal summary, `citations` = the proposal's evidence quotes
re-verified verbatim against the reader's snapshot, `confidence` = `insufficient_evidence` when the proposal is
insufficient, `supported` with verified citations, otherwise `partial`. Nothing is applied: Accept / Reject stay
`POST /api/ai/proposals/{id}/accept|reject`. On `/ask/stream` a workflow skill sends `status` retrieving →
generating → validating and `final` (no `delta`).

**M13 workflow skills** (only while `M13_ORCHESTRATION_ENABLED` is on; `docs/M13_AI_ASSISTANT.md` §3–§3f): the
answer carries an additive `workflow: WorkflowResult | null` (steps, verified evidence, claims, conflicts, gaps, links,
outline, next actions, scope, redacted `trace`); `/ask/stream` additionally sends `workflow_started`, `step_started`,
`step_completed` / `step_failed`, `evidence_checked` and `workflow_completed` before `final` (M14.1: a step event carries
only `{id, task, state}`; a classic `tool_result` event has `result_count` and `fact_ref` null — the answer's re-checked
`steps` / `tool_steps` carry them; a new `WorkflowState` `sources_changed` withholds the whole answer when a document the
workflow read was lost before it ended). A6 adds `tools: string[]`
(names of the read-only tools a step used — never arguments or text) to every step and trace step. Evidence kinds:
`verified_fact` is a verbatim quote of an APPROVED document; `unapproved_quote` (DEF-M13-001) is a verbatim quote of a
draft / in_review / deprecated document the reader allowed with `include_drafts` / `include_deprecated` — same checks,
never approved knowledge; the answer then carries the old path's warnings and is never `supported`. Old clients skip
unknown events, fields and kinds. **Session.** `SessionResponse.features.orchestration: bool` mirrors
`M13_ORCHESTRATION_ENABLED` (under the built-in fallback assistant policy the orchestrator is not wired even when it is
`true`; the M13 skills are then absent from `GET /api/assistant/skills`).

### v0.4 additions (UI v2 review round)

Additive: without the new parameters every response is the same as before.

**Proposals list filters.** `GET /api/drafts` (`read_knowledge`) adds two optional boolean query parameters that
combine with `status` and `document_id` (AND):

| Parameter | Default | Effect | Used by |
|---|---|---|---|
| `exclude_own` | `false` | leaves out the caller's own proposals (`author == user_id`): nobody reviews their own change | «Ревью»: `?status=ready_for_review&exclude_own=true` (sidebar badge, the list behind it, the home «Ждёт вашего решения») |
| `open_only` | `false` | only open proposals (`OPEN_STATUSES` in `app/domain/proposals.py`): `draft`, `ready_for_review`, `submitting`, `submitted_to_gitlab`, `submission_failed`. Closed for good: `merged`, `rejected` (also an MR closed without merge), `conflict` (the base changed; a new proposal is needed). There is no withdrawn / applied status. | the sidebar «Предложения» count and its «Открытые» list |

A non-boolean value is `422 invalid_request`. In demo single-user mode every proposal is the caller's own, so
the «Ревью» list is usually empty (no badge).

**Skill rename.** `check_freshness` is named «Что перепроверить», description «Покажет связанные документы, которые
могли устареть» (the id and the `impact_analysis` scenario behind it are unchanged).

**«One of» requirement.** `SkillInfo.requires.document_or_question` (default `false`, so older clients and skills
are unaffected): the skill needs a chosen document / a selection in one **or** a question of at least 3
characters. Only `find_related` sets it. Without either, `/ask` answers `422 skill_input_missing` with
`details.missing = ["document_or_question"]` (message «… нужно: документ или вопрос.»); the composer disables
sending and says the same in one line.

## Implemented contract (v0.5, M5.7: AI-native system awareness)

Additive only; every v0.4 field and behaviour is unchanged. Design, semantics and limits: `docs/AI_NATIVE_TOOLS.md`.

| Route | Change |
|---|---|
| `POST /api/assistant/ask` | request: `history[i].context?: TurnFactContext[]` (≤ 5, the referent of that answer); response: `system_facts`, `tool_steps`, `general_knowledge`, `conversation_context` |
| `POST /api/assistant/ask/stream` | new events `tool_call {call_id, round, tool, operation}` and `tool_result {call_id, step}`; `status: generating` carries `round`; `final` = the response above |

- `SystemFact` = `{ref ("F1"), tool, operation, label, value, unit, effective_filters, definition,
  access_scope: "visible_to_request_context", source: skh_document_registry | skh_knowledge_graph |
  skh_template_registry | skh_ai_proposals, generation, as_of, items[{id, title, kind: document | template |
  relation | proposal, status, detail, app_path}], truncated, breakdown}`. `[F1]` in `answer` refers to `ref`.
  Render values from here; a fact is computed from the reader's own snapshot.
- `ToolStepInfo` = `{call_id, round, tool, operation, outcome: ok | invalid | unknown_tool | not_found | denied |
  unavailable | timeout | error, duration_ms, result_count, fact_ref, error_code, message}` — no payloads.
- `TurnFactContext` = `{tool, operation, filters (≤ 12 keys, ≤ 1000 chars JSON), document_ids (≤ 20), value}`;
  unknown fields → 422. Context only: IDs the reader can no longer see are dropped, every tool call re-checks access.
- Confidence: an answer backed by `system_facts` may be `supported` without document citations; a general explanation
  is `partial` with `general_knowledge: true` and a warning; without either the v0.4 gate applies unchanged.
- `proposal` may now also come from a `drafts_propose` tool step (same `ProposalRef`, status `suggested`, nothing
  applied); the route requires nothing new — the tool is offered only when the user has `create_proposal`.
- Which answers use tools: a plain question (or `skill_id: "answer"`) with a provider that supports the loop
  (`internal_api`, `claude_cli`) and `AI_TOOLS_ENABLED=true`. `mock`, explicit skills and `AI_TOOLS_ENABLED=false`
  behave exactly as v0.4 (empty `system_facts` / `tool_steps`).
- Client (UI v2, `frontend/src/api/client.ts`): passes `status.round`, `tool_call` and `tool_result` to the caller; a
  malformed tool event is skipped like an unknown event (it only feeds a progress line). A follow-up echoes the
  previous answer's `conversation_context` as `history[i].context`.

## Answer provenance (additive, answer-quality fix)

Every v0.5 field and behaviour is unchanged except one removal: the fixed server warning «Используются только
демо-документы (синтетические данные) — они не являются фактами о банке.» is **no longer added** to answers (it was
added to every answer that had retrieved a demo passage, and to answers without passages whenever some accessible
document was demo — also on non-demo deployments). Provenance is now typed metadata of the VALIDATED evidence
(`app/domain/provenance.py`):

- `AskResponse.provenance: AnswerProvenance` = `{overall: synthetic | not_synthetic | unknown | mixed | none,
  synthetic, not_synthetic, unknown, by_kind: {team?, corporate?, attachment?}}` — distinct sources among the
  validated citations and the document items of the system facts the answer relies on (a skill's chosen document
  counts too). `none`: no source (insufficient evidence, general knowledge, a bare registry count). Never derived
  from retrieved-but-uncited passages or from «any document of the catalog».
- `Citation.provenance: synthetic | not_synthetic | unknown` — from `source_type` + `is_demo`: `synthetic` = marked
  synthetic/demo (front matter `synthetic: true`, a `demo` tag, `LOCAL_CONTENT_IS_DEMO`, the mock Confluence corpus);
  `not_synthetic` = a team document / corporate page without that mark; `unknown` = an attachment (no provenance
  metadata; its `is_demo: false` must not be read as «real»).
- `SystemFactItem.is_demo: bool | null` — for `kind: document` items.
- `catalog_query` (model-visible): `facets` adds `breakdown.provenance {synthetic?, not_synthetic?}` over the whole
  filtered scope (an exhaustive, scoped check the model can cite as `[F1]` when asked «are these real data?»);
  `list` rows carry `synthetic`. Passages handed to a model carry `"synthetic": true|false` in their metadata line
  (not for attachments).
- Warnings that stay (material): `MIXED_PROVENANCE_WARNING` when the evidence mixes synthetic and non-synthetic
  sources; attachment-only evidence; drafts / in_review / deprecated cited; unconfirmed Confluence pages; dropped
  citations or facts; injection-like text; index generations mixed.
- UI contract: show `provenance` as one quiet indicator per answer (e.g. «Источники: синтетические (учебные)»), a
  per-source badge from `Citation.provenance` when the sources differ (`mixed`; otherwise the indicator covers
  them), and nothing when `overall` is `none`. The mode label (`mode: mock` — «без языковой модели») is a separate
  concept from synthetic content. Implemented in `docs/UI_REDESIGN.md` «Происхождение источников и режим ИИ».

## Implemented contract (v0.6, Template Studio)

Additive only: every earlier route, field and behaviour is unchanged, except that the Template Hub routes
(`GET /api/templates*`) now declare the new `view_templates` right instead of `read_knowledge` (the local demo
operator has both). Design and rules: `docs/TEMPLATE_HUB.md` «Template Studio»; AI proposals:
`docs/AI_WORKFLOWS.md` «Template proposals».

| Route | Action | Request | Response | Errors |
|---|---|---|---|---|
| `GET /api/templates/studio/options` | `view_templates` | — | `StudioOptions {doc_types, metadata_fields, statuses, reserved_ids, prefixes {PREFIX: template_id}, template_id_pattern, id_prefix_pattern, max_sections, permissions {view, create, edit, activate}, ai {available, mode, reason}, defaults: TemplateSpec}` | — |
| `POST /api/templates/studio/validate` | `view_templates` | `{spec: TemplateSpec, template_id?}` (`template_id` = the template being edited; absent = a new one) | `StudioCheck` (below); nothing stored | `422 validation_failed` (bounds) |
| `POST /api/templates/studio` | `create_template` | `{spec, ai_proposal_id? ("AIP-…")}` | `201 StudioSaveResult {state, check}`: the template exists as a DRAFT only (status `draft` in the catalogue, not offered to documents or the AI). With `ai_proposal_id` this is the Accept of a `draft_template` proposal: it becomes `applied`, `result_template_id` set | `422 template_invalid` (`details.issues` — ID invalid / taken / reserved), `409 template_id_taken` (race), `409 ai_proposal_closed`, `404 ai_proposal_not_found` |
| `GET /api/templates/{id}/studio` | `view_templates` | — | `StudioState` (below) | `404 template_not_found` |
| `PUT /api/templates/{id}/studio/draft` | `edit_template` | `{spec, expected_revision}` | `200 StudioSaveResult`. The current version stays current. A draft may keep errors (returned in `check.issues`); only activation needs a clean check. The first write to a shipped template adopts it (`kind: adopted`, `expected_revision: 0`) | `409 template_conflict` (`details.current_revision`), `422 template_invalid` (`template_id_changed`), `404` |
| `DELETE /api/templates/{id}/studio/draft?expected_revision=` | `edit_template` | — | `200 StudioState` without the draft; `204` when a never-activated template disappears with it | `409 template_conflict`, `409 template_draft_missing` |
| `POST /api/templates/{id}/studio/activate` | `activate_template` | `{expected_revision, version?}` | `StudioActivation {action: activated \| info_updated \| reactivated, version, state}`. Without `version`: the open draft — a new schema is the next free version; the same schema corrects the catalogue text of the current version in place (no new version); the schema of an older version makes that version current again. With `version`: an existing version becomes current (a rollback, or a version a release shipped). Documents and drafts keep their pinned version | `409 template_conflict`, `409 template_draft_missing`, `409 template_version_active`, `422 template_invalid` (`details.issues`), `404 template_version_not_found` |
| `POST /api/templates/{id}/studio/acknowledge-shipped` | `edit_template` | `{expected_revision}` | `StudioState`: the studio version stays current; `shipped_update` is cleared (the shipped version stays readable) | `409 template_conflict`, `409 template_no_shipped_update` |
| `GET /api/templates/{id}/studio/compare?from=N&to=M\|draft` | `view_templates` | — | `TemplateComparison` (below) | `404 template_version_not_found\|template_draft_missing` |
| `POST /api/ai/proposals` | `create_proposal` **and** `create_template` for `kind: draft_template` | `{kind: "draft_template", prompt (10–2000)}` | `201 AiProposal`: items `template` (the proposed `TemplateSpec`, applicable) and `similar` (note: existing templates with a score and a reason); `warnings` name similar templates and every value the server replaced | `403 forbidden`, `503 ai_template_unavailable` (mock: no language model; disabled), `502 ai_invalid_response`, `422` |
| `POST /api/ai/proposals/{id}/accept` | `create_proposal` | — | unchanged for other kinds | `409 ai_proposal_use_editor` for `draft_template` (accepted only by saving it in the editor) |

- `TemplateSpec` = `{template_id, title, description, category, doc_type, id_prefix, owner, labels[], default_tags[],
  sections[{title, required, hint, content}], required_metadata[], optional_metadata[], validation[], instructions,
  ai_guidance, example, changes, breaking, migration, status: active|deprecated|archived}`; bounded by size (`422`).
- `StudioIssue` = `{field, code, message, severity: error|warning}`; `field` names a spec field or an item:
  `title`, `id_prefix`, `sections`, `sections.2.title`, `sections.0.content`, `validation.1`, `required_metadata`,
  `migration`, `source` (the file parser). Codes: `template_id_invalid|reserved|taken|changed`, `title_missing`,
  `doc_type_invalid`, `id_prefix_invalid|reserved|taken`, `tag_invalid`, `sections_missing`,
  `required_section_missing`, `section_title_missing|invalid|too_long|duplicate`, `section_content_heading`,
  `metadata_unknown|title_required|both`, `rule_empty|too_long|duplicate`, `migration_missing`, `header_too_large`,
  `template_too_large`, `template_invalid`; warnings: `description_missing`, `category_missing`, `owner_missing`.
- `StudioCheck` = `{valid, issues[], activation: new_template|new_version|info_update|reactivate|no_change,
  next_version, schema_changed, changed_fields[], source (the template file), preview {document_id (a sample),
  markdown (the new document's file), html (sanitized), sections[{title, required, hint}]}}`.
- `StudioState` = `{template_id, kind: shipped|created|adopted, revision, current_version|null, current: TemplateSpec|null,
  draft: {spec, base_version, saved_by, saved_at, check}|null, versions[{version, status, current, source:
  shipped|studio, first_seen, changes, breaking, activated_by, activated_at, documents}], events[{at, actor, action,
  version, revision, summary}], shipped_version, shipped_update, updated_by, updated_at, ai_proposal_id}`.
- `TemplateComparison` gains `fields_changed[]` (spec field names), `source_diff: DiffResult` (the template source)
  and `to_draft`; also on `GET /api/templates/{id}/compare`.
- `TemplateSummary` / `TemplateDetail` gain `source: shipped|studio`, `has_draft`, `shipped_update`. A template that
  was never activated is listed with `status: "draft"` and `versions: []`; `GET /api/templates/{id}` returns its
  draft (status `draft`, no history); `/versions/{v}` is `404` for it.
- `AiProposal.kind` gains `draft_template`; `AiProposal.result_template_id`.

## Implemented contract (v0.7, chat history)

Additive only: without the new header (or without `conversation_id`) `/ask` and `/ask/stream` behave and answer
exactly as before, and the answer never depends on the history. Code: `app/services/conversations.py`,
`app/api/assistant.py`; tests `tests/test_conversation_history.py`. Security: `docs/SECURITY.md` «Chat history».
UI: `docs/UI_REDESIGN.md` «История диалогов».

**Ownership.** A conversation is keyed by the server's user id AND the header `X-SKH-Browser`: 128 random bits as
32 lowercase hex digits (`^[0-9a-f]{32}$`), generated once by the UI and kept in `localStorage`. A missing or
malformed value counts as absent: nothing is stored, nothing is listed, every read is `404`. The same conversation
id sent from another browser is a different conversation. This is a convenience scope for one shared login
(`local_demo`), **not authentication**: with real SSO the user id is the boundary.

| Route | Action | Request | Response | Errors |
|---|---|---|---|---|
| `POST /api/assistant/ask`, `/ask/stream` | `ask_assistant` (as before) | v0.6 body + `origin?: "dialog" \| "document"` (default `dialog`; labels the stored conversation only) + header `X-SKH-Browser` | unchanged. With `conversation_id` and a valid browser id the turn is recorded: `pending` when it starts (after the input checks: a `4xx` before the answer stores nothing), then the final `AskResponse` exactly as sent (`/ask` response, the stream's `final`), or the error (`/ask` HTTP error, the stream's `error` event), or `interrupted` (client gone, stream closed before `final`) | as before |
| `GET /api/assistant/conversations?limit=&origin=&document_id=` | `ask_assistant` | `limit` 1–100 (default 20); `origin` `dialog` \| `document`; `document_id` (the document panel looks up its document's latest conversation) | `ConversationList {items: ConversationSummary[], total, enabled, retention_days}`, newest activity first; `items: []` without a browser id, with `enabled: false` when the history is off | `422` (bounds, unknown `origin`) |
| `GET /api/assistant/conversations/{id}` | `ask_assistant` | `id` `^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$` | `ConversationDetail` = summary + `index_generation` (now) + `turns: StoredTurn[]` by `seq` | `404 conversation_not_found` — unknown id, another browser's or user's conversation, no browser id, history off: indistinguishable; `422` malformed id |
| `DELETE /api/assistant/conversations/{id}` | `ask_assistant` | — | `204`, idempotent; deletes the conversation and, when it was this browser's, the files attached to it (`assistant_attachments` of that conversation) | `422` malformed id |
| `DELETE /api/assistant/conversations` | `ask_assistant` | — | `{deleted: n}` — every conversation of this user in this browser (with their files); other browsers keep theirs | — |

Shapes:

```text
ConversationSummary { id, title (the first question, ≤ 200; or the skill's name), origin: dialog|document,
                      document: {id, title}|null (origin document, while the reader can see it), turn_count,
                      created_at, updated_at, last_status: done|failed|interrupted|pending|null,
                      last_skill: {id, name, access}|null, last_sources: int|null (verified sources of the last
                      answer), context: string|null (the last turn's first file name or visible chosen document) }
StoredTurn { seq, status: done|failed|interrupted|pending, created_at, completed_at,
             request: { question, skill, sources, include_drafts, include_deprecated, search_external,
                        documents: [{id, title}] (visible ones only), attachments: [{id, name, available,
                        size?, mime?, summary?, expires_at?}] (details only while the server keeps the file),
                        selection: {document_id, section_anchor, section, lines}|null (a reference: never the text) },
             response: AskResponse|null (done and not withheld), error: {code, message, status}|null (failed),
             withheld: sources_unavailable|too_large|unreadable|null, notes: string[],
             answer_generation, generation_changed }
```

**Reading re-checks the reader, now** (the reader's snapshot; nothing of a hidden document is returned):

- At store time the server records the ids of what the answer relies on (`evidence`): team documents of its
  citations, documents named by its system facts (items, relation ends, `/documents/…` links, `document_id` /
  `target_id` / `document_ids` filters — kept only when the asker's snapshot knows them as documents), the chosen
  documents and the selection's document, Confluence pages (page id + version) and attachment ids.
- If any of those documents is no longer in the reader's snapshot (ACL changed, deleted), or a Confluence page fails
  the re-check (`read_corporate` and `ExternalEvidenceService.revalidate`: same access and version; at most 10 pages
  per read, beyond that unavailable), the answer is **withheld**: `response: null`, `withheld: "sources_unavailable"`
  and the neutral note «Ответ скрыт: часть его источников вам сейчас недоступна. Задайте вопрос заново — ответ будет
  построен по доступным документам.» — no title, id, quote or count of the hidden source. The question (the
  reader's own words) stays.
- Otherwise the stored response is returned unchanged except: `excluded_sources` and
  `conversation_context[].document_ids` keep only visible documents; an attachment citation whose file the server no
  longer keeps loses its `excerpt` / `excerpt_parts` (note «Файл больше недоступен: его фрагменты в этом ответе не
  показываются.»).
- A different index generation is said, never silently re-answered: `generation_changed: true`, note «Ответ дан по
  поколению g5; база с тех пор обновлена (сейчас g7).»
- `pending` older than 30 minutes reads as `interrupted` (nobody will finish it). A new turn in the conversation
  replaces a `failed` or `interrupted` one (the dialog shows it so).

**Limits** (`ASSISTANT_HISTORY_*`, `.env.example`): `ENABLED` (true), `RETENTION_DAYS` 30 (1–365; conversations
without activity are purged on access), `MAX_CONVERSATIONS` 100 per user and browser (1–1000; the least recently
active are pruned), `MAX_TURNS` 50 per conversation (2–500; the oldest turns are pruned, the title stays),
`MAX_ANSWER_KB` 512 (16–8192; a larger answer is not stored: `withheld: "too_large"`, note «Ответ не сохранён в
истории: он больше допустимого размера.»). Turn numbers come from the conversation row inside a
`BEGIN IMMEDIATE` transaction: two tabs appending to one conversation never collide or reorder.

**Stored where.** The app-state SQLite (`APP_STATE_PATH`, the persistent volume), tables `assistant_conversations`
(actor, browser, id, origin, document_id, title, created/updated, next_seq) and `assistant_turns` (actor, browser,
conversation_id, seq, status, request_json, response_json, evidence_json, sources, error code/message/status,
omitted, created/completed), created on startup like the other stores. Not stored: prompts sent to the model,
retrieved passages beyond what the response already contains, tokens, the `history` a client sends, attachment
contents (only ids and names), selection text. Logs: `history turn seq=… done stored=… chars=…` / `failed code=…`
/ `interrupted` — no question, answer or ids.

## Implemented contract (v0.8, M6 Work Management — steps 1–5)

Additive only. Design, semantics and the identity gate: `docs/WORK_MANAGEMENT.md`. Every route declares one action
on the global policy; the work gate then applies `local_operator` / `read_only` / `shared_login` / `membership` (§4 there). `{project_id}`
accepts the id or the key (`ARIS`); `{task_id}` the id or the key (`ARIS-12`). Request bodies are strict (unknown or
server-owned fields → `422 invalid_request`). Dates are `YYYY-MM-DD`; a scheduled task is `[start_date, end_exclusive)`.

| Route | Action | Request | Response | Errors |
|---|---|---|---|---|
| `GET /api/work/capabilities` | `view_projects` | — | `WorkCapabilities {enabled, mode, label, can_write, can_view_audit, read_only_reason, team_ready (false), identity, calendar, statuses, priorities, project_statuses, schedule_modes, link_relations, limits, features}` | `503 feature_unavailable` |
| `GET /api/work/assignees?project_id=` | `view_projects` | — | `AssigneeRef[] {id, display_name, kind: operator\|fixture\|member\|unknown, role?}` (`role` — роль в синтетической демо-команде, только описание) | `404` |
| `GET /api/projects?status=&include_archived=` | `view_projects` | — | `{items: ProjectOut[], total}`; only member projects in `membership` | `400 invalid_filter` |
| `POST /api/projects` | `manage_project` | `{key, title, description?, status?, timezone?, start_date?, target_date?, client_request_id?}` | `201 ProjectOut` (replay of `client_request_id` → the first result) | `409 conflict` (`key_taken`, `idempotency_key_reused`), `422 invalid_request\|invalid_date_range`, `403` |
| `GET /api/projects/{project_id}` | `view_projects` | — | `ProjectOut {…, version, plan_revision, is_demo, stats {total, by_status, open, blocked, overdue, milestones, unscheduled, next_milestone}, my_role}` | `404` (also not a member) |
| `PATCH /api/projects/{project_id}` | `manage_project` | `{expected_version, title?, description?, status?, timezone?, start_date?, target_date?}` | `ProjectOut` | `409 stale_project` (`details.current_version`), `422`, `403` |
| `GET /api/projects/{project_id}/members` | `view_projects` | — | `{project_id, mode, members[], note}` — empty in `local_operator` (no team roles are claimed) | `404` |
| `GET /api/projects/{project_id}/activity?limit=&before_seq=` | `view_work_audit` | — | `{items: ActivityEvent[], next_before_seq}` | `403` (read-only/viewer), `404` |
| `GET /api/projects/{project_id}/tasks` | `view_tasks` | query: `status`, `priority` (comma lists), `assignee` (id\|`none`), `parent` (id\|`root`), `q` (title/key, case-insensitive), `milestone`, `scheduled`, `overdue`, `blocked`, `include_archived`, `sort` (`key\|title\|status\|priority\|start_date\|due_date\|updated_at\|sort_order`), `order`, `limit` ≤ 500, `offset` | `{project_id, plan_revision, items: TaskOut[], total, limit, offset, today}` | `400 invalid_filter`, `404` |
| `POST /api/projects/{project_id}/tasks` | `create_task` | `TaskCreate {title, description?, parent_task_id?, status?, priority?, assignee_id?, estimate_workdays?, start_date?, end_exclusive? \| duration_workdays?, due_date?, is_milestone?, date_locked?, sort_order?, expected_plan_revision?, client_request_id?}` | `201 TaskOut` | `422 invalid_date_range` (`partial`, `end_before_start`, `no_workdays`, `duration_zero`, `duration_mismatch`, `milestone_point`, `milestone_duration`, `lock_requires_dates`, `out_of_range`), `422 invalid_hierarchy` (`too_deep`, `milestone_parent`, `parent_not_in_project`, `parent_archived`), `422 invalid_assignee`, `409 stale_schedule`, `409 conflict` (`project_archived`, `task_limit`, `idempotency_key_reused`) |
| `GET /api/tasks/{task_id}` | `view_tasks` | — | `TaskOut` (also archived) | `404` |
| `PATCH /api/tasks/{task_id}` | `edit_task` | `TaskUpdate {expected_version, …any TaskCreate field}`; `null` clears; `start_date` alone moves keeping the duration; `start_date=null, end_exclusive=null` unschedules | `TaskOut` (no change → same version) | `409 stale_task` (`details.current_version`), `409 conflict` (`task_archived`, `milestone_has_children`), `422 invalid_hierarchy` (`parent_cycle`, `self_parent`, `dependency_with_ancestor`…), `422 schedule_conflict` (`fs_violation` with `violations[]`, `task_locked`), `422 invalid_date_range` |
| `DELETE /api/tasks/{task_id}?expected_version=&cascade=` | `edit_task` | — | `{archived: TaskOut[], removed_dependency_ids, plan_revision}` (soft delete) | `409 conflict` (`has_children` + `children`), `409 stale_task` |
| `POST /api/tasks/{task_id}/restore?expected_version=` | `edit_task` | — | `TaskOut` (+ the subtree archived by the same operation) | `409 conflict` (`parent_archived`, `task_active`) |
| `GET /api/tasks/{task_id}/activity` | `view_work_audit` | — | `ActivityPage` (also dependency events where the task is the predecessor) | `403`, `404` |
| `GET /api/tasks/{task_id}/dependencies` | `view_tasks` | — | `{task_id, plan_revision, predecessors[], successors[]}` each `{dependency: DependencyOut {…, satisfied}, task: TaskBrief}` | `404` |
| `POST /api/tasks/{task_id}/dependencies` | `schedule_task` | `{predecessor_task_id \| successor_task_id, kind: "FS", lag_workdays: 0, expected_plan_revision?}` | `201 {dependency, plan_revision}` | `422 invalid_dependency` (`self`, `not_in_project` — also for unknown ids, `archived`, `duplicate`, `hierarchy`), `422 dependency_cycle` (`cycle`, `cycle_keys`), `422 schedule_conflict` (`dependency_violated`, `earliest_start`), `409 stale_schedule` |
| `DELETE /api/tasks/{task_id}/dependencies/{dependency_id}?expected_plan_revision=` | `schedule_task` | — | `{dependency_id, plan_revision}` | `404`, `409 stale_schedule` |
| `GET /api/projects/{project_id}/gantt` | `view_tasks` | — | `{project_id, project_key, plan_revision, snapshot_at, today, calendar, tasks (tree order), dependencies, unscheduled_task_ids, violations[], range_start, range_end_exclusive, critical_path: null, features}` — one snapshot | `404` |
| `POST /api/projects/{project_id}/schedule/preview` | `schedule_task` | `{mode: only_this_task\|shift_successors\|resolve_violations, changes: [{task_id, start_date, end_exclusive \| duration_workdays}] ≤ 100, add_dependencies: [{predecessor_task_id, successor_task_id}] ≤ 20, base_plan_revision?}` | `SchedulePreview {preview_id, base_plan_revision, input_hash, operations[{task_id, key, change, before, after, shift_workdays, reason, because_of, version}], added_dependencies, conflicts[], warnings[], blocked_tasks[], unchanged[], can_apply, critical_path: null, created_at, expires_at}`; writes no task/revision/audit | `404` (unknown task), `422` (validation, `dependency_cycle`, `invalid_dependency`, `invalid_date_range`), `409 stale_schedule`, `403` |
| `POST /api/projects/{project_id}/schedule/apply` | `schedule_task` | `{preview_id, expected_plan_revision, client_request_id, accept_warnings?}` | `ScheduleApplyResult {preview_id, applied, plan_revision, changed_tasks, added_dependencies, correlation_id, replayed}` | `409 stale_schedule` (`plan_revision`, `snapshot_changed`, `expired`, `already_applied`, `task_changed`, `revalidation_failed`), `422 schedule_conflict` (`conflicts`, `warnings_not_accepted`), `409 conflict` (`idempotency_key_reused`), `404` (unknown or someone else's preview) |
| `GET /api/tasks/{task_id}/links` | `view_tasks` | — | `TaskLinks {task_id, task_key, knowledge_available, generation, items: TaskLinkOut[]}`; `TaskLinkOut {id, task_id, relation, source_system: "skh", state: current\|revision_changed\|revision_unknown\|unavailable\|unverified, document: {document_id, title, type, status, version, revision, is_demo, app_path} \| null, revision_at_link, deprecated, approved, created_by, created_at}` — `document`/`revision_at_link` are `null` unless the reader can see the document NOW | `404` |
| `POST /api/tasks/{task_id}/links` | `edit_task` | `{document_id, relation?: implements\|requires\|documents\|verifies\|blocks, client_request_id?}` (the server records the canonical id and the revision it sees) | `201 TaskLinkOut` | `404 not_found` (document missing or not visible — the same answer), `409 conflict` (`link_exists`, `task_archived`, `project_archived`, `idempotency_key_reused`), `503 knowledge_unavailable`, `403` |
| `DELETE /api/tasks/{task_id}/links/{link_id}` | `edit_task` | — | `{link_id, task_id}` (status `removed`, the row stays as history) | `404`, `409 conflict` (`task_archived`) |
| `POST /api/tasks/{task_id}/links/{link_id}/acknowledge` | `edit_task` | — | `TaskLinkOut` with the current revision recorded (explicit only; no-op when equal) | `404` (link, or document not visible), `503 knowledge_unavailable` |
| `GET /api/projects/{project_id}/documents` | `view_tasks` | — | `{project_id, knowledge_available, items: [{document, task_count, changed_count}]}` — visible documents only | `404` |
| `GET /api/documents/{document_id}/tasks` | `view_tasks` (+ `read_knowledge`) | — | `{document_id, revision, items: [{link_id, relation, state, revision_at_link, task_id, task_key, title, status, project_id, project_key, project_title, app_path}], total}` — active tasks of projects the reader may view | `404 document_not_found` (not visible), `503 knowledge_unavailable\|feature_unavailable` |
| `POST /api/work-ai/proposals` | `propose_work` | `WorkPlanCreate {project_id, request (3–2000), document_ids ≤ 5, start_date?, parent_task_id?}` | `201 WorkProposalOut {id (WAP-…), project_id, project_key, kind: task_plan, schema_version, status: suggested\|applied\|rejected, state: ready\|stale\|applied\|rejected, stale_reasons[], provider, request, goal, start_date, parent_task_id, parent_task_key, base_plan_revision, current_plan_revision, created_at, expires_at, decided_at, tasks: ProposedTask[], dependencies[{predecessor, successor, kind: FS}], sources: ProposalSourceRef[], assumptions[], issues[{code, message, local_id, severity}], can_apply, applied_task_keys[]}`; writes NO task | `403` (read-only — before any model call), `404` (project / document not visible), `422 proposal_invalid` (`dependency_cycle`, `unknown_task_in_dependency`, `self_dependency`, `hierarchy_dependency`, `unknown_parent`, `parent_cycle`, `milestone_parent`, `too_deep`, `duplicate_local_id`, `no_sources`; nothing stored), `503 feature_unavailable` (no planning-capable provider), `502/503 ai_*`, `503 knowledge_unavailable` |
| `GET /api/work-ai/proposals/{proposal_id}` | `propose_work` | — | `WorkProposalOut` (state re-computed: `stale` when the plan revision, a source revision or its visibility changed, or it expired) | `404` (someone else's: proposals are personal) |
| `POST /api/work-ai/proposals/{proposal_id}/preview` | `propose_work` | `WorkProposalEdits {tasks: [{local_id, include?, title?, description?, priority?, estimate_workdays?, assignee_id?}], excluded_dependencies: [{predecessor, successor}], start_date?}` | `WorkProposalOut` with the edits and server-computed dates; writes nothing | `422 proposal_invalid` (`unknown_local_id`, `unknown_dependency`, `milestone_estimate`), `422 invalid_request` |
| `POST /api/work-ai/proposals/{proposal_id}/apply` | `apply_work_proposal` | `WorkProposalEdits + {expected_plan_revision, client_request_id}` | `WorkProposalApplyResult {proposal_id, project_id, applied, plan_revision, created_tasks: TaskOut[], created_dependencies, created_links, replayed}` — one transaction | `409 proposal_stale` (`plan_changed`, `source_changed`, `source_unavailable`, `expired`, `already_applied`, `already_rejected`), `422 proposal_invalid` (`nothing_to_apply` …), `422 invalid_assignee`, `422 invalid_hierarchy`, `503 knowledge_unavailable`, `403` |
| `POST /api/work-ai/proposals/{proposal_id}/reject` | `propose_work` | — | `WorkProposalOut` (`rejected`; no task) | `409 proposal_stale` (`already_*`) |

- `TaskOut` = `{id, project_id, key, number, parent_task_id, depth, title, description, status, priority, assignee_id,
  assignee, reporter_id, estimate_workdays, start_date, end_exclusive, last_day, duration_workdays, due_date,
  is_milestone, date_locked, scheduled, sort_order, is_demo, version, created_by, created_at, updated_by, updated_at,
  archived_at, blocked_by[], is_blocked, overdue, late, child_count, link_count, document_ids}` — `link_count` /
  `document_ids` count only documents the reader can see now (`null` when the knowledge source cannot be read).
  `GET …/tasks?document=ID` filters by a linked document (a hidden id matches nothing; `503 knowledge_unavailable`
  when the source cannot be read).
- `WorkCapabilities.features.document_links = true`; `features.ai_proposals` = the configured AI provider can plan
  (`internal_api`, `claude_cli`), `false` with `mock` / `disabled`.
- M5.7 tool `work_inspect` (`docs/AI_NATIVE_TOOLS.md`): system facts with `source: "skh_work"` and items of kind
  `task` / `project` (`app_path` `/tasks/KEY`, `/projects/KEY`).
- Read-only exposure: every write, preview/apply and activity route answers `403 forbidden` with `details.mode =
  "read_only"` and `details.reason`; reads keep working. Membership mode: a non-member gets `404` for the project and
  everything in it (no titles, counts or existence leaks).
- Additive elsewhere: `SessionResponse.features.work_management` (`local_operator\|read_only\|shared_login\|membership\|disabled`; the configured gate — per-request read-only on the open link is in `GET /api/work/capabilities`);
  `GET /api/integrations/status` item `task_system` is the built-in module (`connected`, target `local`, access
  `read_write`/`read`); CORS allows `PATCH`.

## Implemented contract (v0.9, M7 chat work skills — `docs/WORK_CHAT_SKILLS.md`)

All additive; requests without the new fields behave exactly as before.

- `GET /api/assistant/skills`: 13 skills; new `analyze_project` (read), `draft_task_plan` and `propose_task_changes`
  (draft); `SkillInfo.work: bool`, `SkillInfo.requires.project: bool`. Availability reflects the work module, the
  reader's global/gate rights (read-only exposure → not available, with the reason) and the provider's capabilities.
- `POST /api/assistant/ask(/stream)`: `work_context {project_key, task_keys[] ≤ 20, proposal_id (WAP-|WCP-…),
  client_request_id}` — only with a work skill (otherwise 422), strict, references only. Errors BEFORE any model call:
  `403 forbidden` (global Action or read-only gate), `503 feature_unavailable` (module off), `503 skill_unavailable`
  (mock / no capability), `422 work_project_required`, `404 not_found` (unknown = hidden project / task of another
  project / foreign proposal), `409 conflict` (`project_archived`, `task_archived`), `422 work_context_invalid` (a
  proposal of the other kind), `409 proposal_stale` (refining an applied / rejected / stale proposal).
  `AskResponse.work_proposal {kind: task_plan|task_changes, id, project_key, state, app_path, task_count,
  dependency_count, change_count, revised_from, requires_confirmation}` — separate from `proposal`. `analyze_project`
  answers with `system_facts` (`source: skh_work`); without a tool-capable model the text is composed by the server and
  labelled in `warnings`. `503 work_unavailable` when the work data cannot be read.
- Chat history: `StoredTurnRequest.work {project_key, task_keys, proposal_id, client_request_id}` (null for other turns).
- `POST /api/work-ai/proposals/{id}/revise {instruction, client_request_id?}` → `201 WorkProposalOut` (a NEW proposal;
  `revised_from` = id). `WorkProposalOut.revised_from` added.
- Change-sets of existing tasks: `POST /api/work-ai/change-proposals {project_id, request, task_keys[], document_ids[],
  client_request_id?}` → `201 WorkChangeProposalOut`; `GET …/{id}`; `POST …/{id}/preview {operation_ids[]}`;
  `POST …/{id}/apply {operation_ids[], expected_plan_revision, client_request_id}` → `WorkChangeApplyResult`;
  `POST …/{id}/revise {instruction, client_request_id?}`; `POST …/{id}/reject`. `WorkChangeProposalOut.changes[]`:
  `operation_id, task_id|null, task_key, task_title|null, field (title|description|status|priority|due_date),
  field_label, before, after, current, expected_version, current_version, reason (unverified), included, state
  (ok|no_op|task_changed|task_archived|task_unavailable)`; `state` ready|stale|applied|rejected with `stale_reasons`.
  `502 ai_invalid_response` (wrong reply types, nothing stored), `422 proposal_invalid` (`nothing_to_propose`,
  `nothing_to_apply`, `unknown_operation`, `invalid_value`), `409 proposal_stale`, `409 conflict`
  (`idempotency_key_reused`).

## Implemented contract (v0.10, «Создать задачу» + dates from the request — `docs/WORK_CHAT_SKILLS.md` §12)

All changes are additive.

- Skill `create_task` («Создать задачу», `access: draft`, `work: true`, `requires.project: false`); available in mock
  mode, unavailable with `AI_PROVIDER=disabled`, without the global `create_task` Action, or in a read-only exposure.
  `work_context` for it takes only `project_key` (+ `client_request_id`); a chosen project passes the same gate as the
  task API before any model call (`404` unknown = hidden, `403` read-only, `409 project_archived`); `task_keys` or
  `proposal_id` → `422 work_context_invalid`.
- Auto-start: `POST /api/assistant/ask(/stream)` WITHOUT `skill_id`, without attachments, whose question asks to create
  ONE task («создай / заведи / добавь / поставь / оформи … задачу …», «задача: …», «новая задача …»; never a question,
  plural or a multi-line list) runs `create_task` when this reader may use it; otherwise it is a plain answer. An
  explicit `skill_id` (also `answer`) disables it.
- `AskResponse.task_draft: TaskDraft | null` — `{project_key|null, title, description, priority, assignee_id|null,
  assignee_hint|null, due_date|null, start_date|null, end_date|null (inclusive), origin: {field → request|assistant|
  composer|default}, missing: [project|title], issues: [{field|null, code, message}], documents: [{document_id, title,
  revision}], auto_started, client_request_id}`. Nothing is written: the card creates the task with
  `POST /api/projects/{key}/tasks` (`end_exclusive` = end + 1 day, the same `client_request_id`) and links the checked
  documents with `POST /api/tasks/{id}/links` (the server records the revision it sees). Draft issue codes:
  `date_unverified`, `date_conflict`, `date_past`, `date_weekend`, `date_out_of_range`, `dates_reversed`,
  `project_conflict`, `project_unknown`, `assignee_ambiguous`, `assignee_conflict`, `assistant_unparsed`,
  `assistant_unavailable`.
- Task-plan proposals (WAP): `ProposedTask.due_date`, `fixed_start`, `fixed_end` (dates the person named; a pinned task
  keeps them, `fixed_end` = its last working day); `WorkProposalOut.suggested_start` (the named plan start; it becomes
  `start_date` when the person chose none). `ProposalTaskEdit.due_date` (null clears) and `unpin_dates`. Apply writes
  `due_date` and, for a pinned task, `start_date`/`end_exclusive` with `date_locked = true`. New issue codes:
  `date_unverified`, `date_past`, `date_weekend`, `date_conflict`, `start_needs_estimate`. The model protocol returns
  only verbatim quotes (`due_quote`, `start_quote`, `end_quote`, `plan_start_quote`); bare date values stay ignored
  (`dates_ignored`).

## Implemented contract (v0.11, M8 bulk import «Массовый импорт» — `docs/KNOWLEDGE_ONBOARDING.md`)

All changes are additive; the single-file import (`/api/metadata/import-preview`, `/api/drafts/import`) is unchanged.
Every route requires `create_proposal` (a reader gets `403`); a batch belongs to its author — another user's batch is
`404 batch_not_found`. `batch_id` is 32 hex characters, `item_id` 16. Nothing here changes the catalog, the FTS index,
the graph or GitLab: drafts are created through the existing `ProposalService` and become knowledge only after review,
merge and sync (`BatchOut.index_unchanged = true`).

| Route | Body | Success | Errors |
|---|---|---|---|
| `GET /api/onboarding/capabilities` | — | `{formats[], parsers{markdown,text,pdf,docx: available\|unavailable}, upload_mb, expanded_mb, max_files, file_mb, ttl_hours, ai_available, ai_items_per_batch}` (+ v0.24 semantic fields) | — |
| `POST /api/onboarding/batches` | multipart: `files` parts (filename = relative path; one `.zip` part = an archive), `source_kind` = `zip\|folder\|files` | `201 BatchOut` | `413 upload_too_large\|too_many_files\|archive_too_large\|archive_ratio_exceeded`, `422 upload_empty\|archive_corrupt\|archive_encrypted` (no batch stored) |
| `GET /api/onboarding/batches` | — | `[BatchListItem {batch_id, state, created_at, expires_at, file_count, counts}]` (own, newest first) | — |
| `GET /api/onboarding/batches/{batch_id}` | — | `BatchOut` | `404` |
| `GET /api/onboarding/batches/{batch_id}/items/{item_id}` | — | `ItemDetail` | `404 item_not_found` |
| `PATCH /api/onboarding/batches/{batch_id}/items/{item_id}` | `ItemPatch {expected_revision, excluded?, operation?, fields?, selected_links?, selected_relations? (≤ 25), relation_reasons? {relation_id: reason ≤ 500}, reviewed?}`; text limits = the draft's (`title` 300, `owner` 100, `summary` 1000). Waits for a running confirm of the batch | `200 ItemDetail` (revision + 1) | `409 stale_revision\|item_confirmed\|batch_closed`, `410 staging_expired`, `422 item_not_importable\|operation_invalid\|update_fields_locked\|field_not_editable\|field_invalid {field, max_length}\|link_unknown\|link_unresolved\|relation_unknown\|relation_unresolved\|conflict_reason_required {relation_id}` |
| `POST /api/onboarding/batches/{batch_id}/suggest` | `{item_ids (1–10)}` | `SuggestResult {batch_id, revision, states{item_id: done\|failed\|skipped\|unavailable}, note, outcome{done, already_done, failed, not_sent, calls, stop_code, reason}, usage{documents_done, documents_limit, calls, failures, retries}}` (no model → every file `unavailable`; a provider that cannot serve stops the request: `stop_code`; the batch budget counts files with suggestions, not attempts; ids are de-duplicated) | `422 item_unknown`, `409`, `410` |
| `POST /api/onboarding/batches/{batch_id}/preview` | `{item_ids}` | `BatchPreview {batch_id, revision, fingerprint, planned[PlannedItem], blocked[PlannedItem with errors], skipped[ItemSummary], creates, updates, index_unchanged}` — no side effects | `422 item_unknown`, `409`, `410` |
| `POST /api/onboarding/batches/{batch_id}/confirm` | `{expected_revision, fingerprint, item_ids, idempotency_key (8–64)}` | `ConfirmResult {batch_id, state, outcomes{item_id: DraftOutcome{state, proposal_id, document_id, operation, code, message}}, created, failed, replayed}`. Drafts are made from the rows the plan was built from. A file's own failure is its outcome (`draft_failed` with `code`: an API code, `draft_invalid`, `staging_missing`, `batch_closed` when the batch was cancelled/expired during the confirm — then `state` stays `rejected`/`expired`) | `409 stale_revision\|fingerprint_mismatch\|idempotency_key_reused`, `422 selection_invalid` (blocked items carry `secret_detected`, `conflict_reason_required`, `field_invalid`, …), `410` |
| `POST /api/onboarding/batches/{batch_id}/cancel` | — | `BatchOut` (`state = rejected`, staged text and every quote dropped in one transaction; created drafts stay). Does not wait for a running confirm or model call: they stop before their next file | `409 batch_closed` |

- `BatchOut`: `{batch_id, state: uploaded|parsed|review|confirmed|partially_confirmed|rejected|expired, source_kind,
  created_at, expires_at, file_count, bytes_total, revision, counts{total, parsed, invalid, unsupported, duplicate,
  conflict, updates, excluded, draft_created, draft_failed}, items[ItemSummary], ai_available, index_unchanged}`.
- `ItemSummary`: `{item_id, path, display_name, size, media_type, parser, parse_status: parsed|invalid|unsupported|
  duplicate|conflict, status (+ reviewed|skipped|draft_created|draft_failed), proposed_operation: create|update|skip,
  document_id, title, template_id, doc_type, existing_doc{document_id, title, revision, status}|null,
  duplicates[DuplicateRef{kind: exact_hash|existing_content|same_id|open_draft|similar_title, ...}], errors, warnings,
  links, needs_review, excluded, ai_state, revision, outcome}`.
- `ItemDetail` adds `checksum_sha256, diagnostics[{severity, code, field, message}], fields[FieldSuggestion{field,
  value, origin: frontmatter|parser|heuristic|model|user|system, confidence, evidence[{file, line, snippet,
  document_id}], needs_review, note}], candidate_links[CandidateLink], decisions, body_preview, preview_html, diff,
  diff_stats, ai_note`. Model suggestions are listed with `origin: model` and never fill a field by themselves.
- `CandidateLink`: `{link_id, link_kind: wikilink|related_id|mention|similar, target_document_id, target_title,
  target_item_id, resolve_state: resolved|in_batch|missing|ambiguous, evidence, selected_by_user, status: "candidate",
  bound_to_entity_graph: false}`. Selected links become the draft's `related_ids`.
- Drafts: `DraftCreate.client_request_id` (optional, `^[A-Za-z0-9_-]{8,64}$`) makes `POST /api/drafts` (operation
  `update`) idempotent like the create paths; the import uses `onb-<batch16>-<item16>` per file, `origin = import`.
- Diagnostic codes (per file, never a request error): `unsafe_path`, `path_collision`, `special_file`,
  `nested_archive`, `file_too_large`, `unsupported_format`, `parser_unavailable`, `parse_failed`, `binary_content`,
  `executable_content`, `empty_file`, `encoding_guessed`, `extracted_text`, `invalid_yaml`, `yaml_repair`,
  `existing_document`, `declared_id_not_used`, `template_section_missing`.

## Implemented contract (v0.12, M9 entity graph + M10 relationship discovery — `docs/ENTITY_GRAPH.md`, `docs/RELATIONSHIP_DISCOVERY.md`)

All changes are additive; `/api/graph/*` is unchanged.

**Documents.** Optional frontmatter `entities: [{key, kind, name, aliases?, scope?, description?}]` and
`entity_relations: [{subject, predicate, object, quote?}]` (ontology `skh-entities/1`; validated like `relations`).
`NewDocumentMetadata` adds optional `entities`, `entity_relations` (written into the generated frontmatter).

**M9 `/api/entity-graph`** (`read_knowledge`; `proposals` needs `create_proposal`). Every response is computed from the
reader's snapshot: a hidden document contributes no entity, relation, evidence, count or diagnostic; an unknown and a
hidden entity are both `404 entity_not_found`. `status` = comma list of `verified|declared|deprecated` or `all`
(default `verified`).

| Route | Success | Errors |
|---|---|---|
| `GET /ontology` | `{version, kinds[{id,label}], predicates[{id,label,domain[],range[]}], statuses[], limits}` | — |
| `GET /entities?kind=&q=&status=&cursor=&limit≤200` | `{items[EntitySummary], total, next_cursor (opaque keyset), generation, stale, fingerprint, ontology_version}` | `422 invalid_status\|invalid_cursor` |
| `GET /entities/{ent:kind:KEY}?status=` | `EntityDetail` = summary + `{description, provenance[Evidence], relations[{id, predicate, predicate_label, direction: out\|in, other: EntitySummary, status, evidence[Evidence]}], documents[], diagnostics[], generation, stale, ontology_version}` | `404` |
| `GET /entities/{id}/neighbors?depth≤2&predicate=&status=&limit≤200&cursor=` | `{nodes[EntitySummary], edges[{id, source, target, predicate, predicate_label, status, evidence[]}], focus, total_nodes, partial, next_cursor, generation, stale}` | `404`, `422 invalid_predicate` |
| `GET /path?source=&target=&predicate=&max_depth≤6&directed=&status=` | `{found, nodes[], edges[], generation}` | `404` (either end unknown or hidden) |
| `GET /diagnostics` | `{items[{code, severity, message, document_id, document_title, field, label, candidates[]}], counts, generation, stale}` — codes `unresolved_reference`, `ambiguous_reference`, `domain_range_violation`, `self_entity_relation`, `entity_name_conflict`, `entity_key_kind_conflict`, `entity_key_alias_conflict`, `projection_failed`, `entity_relation_contradicted` (warning, DEF-16: a verified relation denied by another approved document — `document_id` = the denying one, `label` = the relation id, `candidates` = both ends; never auto-resolved) | — |
| `POST /preview` `{document_id, base_revision, expected_generation?, add_entities[], add_relations[], remove_relations[]}` | `{document_id, base_revision, generation, valid, issues[], diff[], additions, deletions, impact{new_entities[], new_relations[], removed_relations[]}, note}` — no writes | `404 document_not_found`, `409 revision_conflict\|generation_changed` |
| `POST /proposals` (preview body + `reason`, `client_request_id?`) | `201 ProposalDetail` (operation `update`, status `draft`) | preview errors + `422 declaration_invalid` (`details.issues`), `409 declaration_no_change` |

`EntitySummary`: `{id, kind, kind_label, key, name, aliases[], status, degree, sources, synthetic, scope}`.
`Evidence`: `{document_id, document_title, revision, status, field, path, section, start_offset, end_offset, excerpt,
snippet_hash, url}` + provenance `{owner, version, reviewed_at, metadata_updated_at, updated_at, web_url,
merge_request_url, merge_proposal_id, merge_synced_at}` (also on `documents[]`). The three `merge_*` fields (post-audit,
DEF-19) name the MR that approved THIS revision and are set together only on an exact match: the revision is the
document's revision in the reader's snapshot, exactly one merged draft has a claim on it and it is that draft's
`merged_revision` (recorded only with GitLab's proof that the revision belongs to the draft's MR — merge commit, squash
commit or the MR's own commit, DEF-M12-001, stored as `merged_revision_proof`; a merged draft whose identical text sat
on the revision without that proof — including a `merged_revision` an earlier build stored without proof — also
counts as a claim, so two claims name no MR), the text at that revision equals the draft's proposed text,
and the reader may read that draft; otherwise all three are `null`. No GitLab call is made for them (the proof is
taken once, at the post-merge sync); merge commit, squash and fast-forward merges are covered on the GitLab test
double only.

**M10 `/api/relationship-discovery`** (reading `read_knowledge`; runs, review, preview and submit `create_proposal` —
a reader gets `403` for any candidate id; a candidate from a hidden document is `404 candidate_not_found` like a
missing one).

| Route | Success | Errors |
|---|---|---|
| `GET /status` | `{model_available, schema_version, limits{max_documents, model_calls, model_calls_per_document}, note}` | — |
| `POST /runs` `{mode: auto\|rules\|model, document_ids?}` | `202 Run` — a bounded background job | `422 too_many_documents` |
| `GET /runs`, `GET /runs/{id}` | `Run {id, actor, mode, state: queued\|running\|completed\|completed_rules_only\|failed\|interrupted, documents_total, documents_done, documents_model, documents_rules_only, documents_failed, candidates, negatives, unsupported, suppressed, superseded, already_verified, model_calls, model_provider, model_version, prompt_version, note, …}` — every finished document is read by the model or by rules only (`documents_model` + `documents_rules_only`), a failed one by neither; the note names an exhausted model budget, a model failure and failed documents (DEF-31); `completed_rules_only` = a `model` run in which the model read no document; `failed` = every document failed; `prompt_version` `skh-relations/2` | `404 run_not_found` (another actor's run) |
| `GET /candidates?state=open\|all\|<state>&document_id=` | `{items[Candidate], total, counts}` | — |
| `GET /candidates/{id}` | `Candidate` + `events[{action, actor, reason, request_id, source_revision, created_at, before, after}]` | `404` |
| `POST /candidates/{id}/review` `{action: accept\|reject\|edit\|needs_more_evidence, expected_source_revision, expected_revision, reason? (required for reject), edit?{predicate?, subject?{entity_id?\|key,kind,name}, object?{…}}}` | `200 Candidate` (a replayed decision adds no event). Leaving `rejected` lifts the rejection's suppression (DEF-46); an edit supersedes the original triple for that source revision (DEF-47) | `409 candidate_stale\|stale_revision\|candidate_closed`, `422 rejection_reason_required\|endpoint_unresolved\|conflict_reason_required\|endpoint_not_in_quote\|domain_range_violation\|invalid_entity\|entity_unknown` (stale answers come before `rejection_reason_required`) |
| `POST /candidates/preview-promotion` `{candidate_ids}` | `{documents[{document_id, document_title, base_revision, valid, issues[], diff[], impact, candidate_ids}], fingerprint, note}` — no writes; declarations follow the text order (the order of `candidate_ids` does not matter); `valid: false` = the document's own validation fails or the change would ADD an error to the reader's entity graph. `fingerprint` (64 hex) binds, from what THIS reader may see only: per target document its id, base revision and resulting content (so its `diff`), the reader's entity graph (`issues`, `impact`), and every candidate as the reader sees it (ends, predicate, quote, source revision) | `404`, `409 candidate_stale\|candidate_not_accepted`, `422 endpoint_unresolved` |
| `POST /candidates/submit` `{candidate_ids, client_request_id, preview_fingerprint}` — **`preview_fingerprint` is required** (post-audit DEF-33) | `{proposals[ProposalDetail], candidates[], note}` — one UPDATE draft per source document, exactly the previewed `diff`; idempotent also under concurrency within ONE backend process (submits are serialized in-process; two processes
on one database with overlapping selections can duplicate a decision — R-9; the proposal store keeps one draft per `(author, request key)`, the key derived from the document, the candidate ids and their earlier drafts — the body's `client_request_id` is validated, not used for idempotency). An exact replay (same selection, nothing changed) returns the same drafts | `422 invalid_request` (`details.fields[{loc: ["body","preview_fingerprint"], type: "missing"\|"string_pattern_mismatch"}]`) — fingerprint missing or malformed; preview errors (`404`, `409 candidate_stale\|candidate_not_accepted`); `409 preview_mismatch` — the fingerprint differs from the preview recomputed now: another selection, an edited candidate, a changed target document or reader's entity graph, or part of one document's selection already went into another draft; `422 declaration_invalid` (`details.document_id`, `details.issues`) — the preview showed `valid: false`. None of these errors creates a draft |

`Candidate`: `{id, extraction_run_id, source_doc_id, source_title, source_revision, current_source_revision,
source_status, triple_key, supporting_documents, subject{label, kind, resolution: resolved|ambiguous|new (`unknown` is no longer returned; kept in the schema),
entity_id, candidates[], proposed_key, entity_name, entity_scope, candidate_entities[{id, name, scope, kind}]},
predicate, predicate_label, object{…}, section, start_offset, end_offset, excerpt, excerpt_hash, confidence, method:
rule|model, certainty: explicit|uncertain, explanation, model_provider, model_version, prompt_version, review_state:
pending_review|accepted_for_submission|rejected|needs_more_evidence|stale|submitted|draft_rejected|
materialized_verified, reviewer, reviewed_at, rejection_reason, supersedes_candidate, proposal_id, revision,
created_at, conflicts[{kind: negation|opposite_direction|competing_constraint, source_doc_id, excerpt, start_offset?,
end_offset?, requires_reason, message}]}`.

- **Reader-scoped (DEF-48, post-audit R-6).** Endpoints, `triple_key`, `supporting_documents`, `conflicts`,
  `review_state`, review (`accept` / `edit`), preview, `fingerprint` and submit use the endpoints as THIS reader may
  see them. An end stored with an entity of a document they cannot read (resolved to it, or ambiguous between it and
  others) is named the way the reader's own extraction names that label: a key → `resolution: new` with that
  `proposed_key` and the kind of its prefix / cue word / typed mention; a name no entity of theirs carries →
  `new` without key or kind; a name only one of their entities carries → `resolved` to it. A hidden entity and one that
  exists nowhere give the same answers (apart from the key text itself); nothing of the hidden declaration (id, kind,
  name, ambiguity candidate) is returned or hashed. Submitting such a key declares it as a new entity in the source
  document's draft — the same as for a nonexistent key; a collision with the hidden declaration shows up only for
  those who see both documents, after merge and sync (same kind → one entity, `entity_name_conflict` if the names
  differ; another kind → `entity_key_kind_conflict` and an `ambiguous_reference` error on the new relation) and in
  the MR review.
  `entity_name` / `entity_scope` (resolved end) and `candidate_entities` (ambiguous end) come from the reader's graph
  (additive; `candidates: list[str]` is kept).
- **Conflicts (DEF-30).** From OTHER documents only: `negation` (the same relation denied), `opposite_direction`
  (`reads_from` ↔ `writes_to` on the same pair, from a live candidate or a verified relation), `competing_constraint`
  (another constraint `applies_to` the same target — a warning). `requires_reason: true` → accept needs a `reason`
  (`422 conflict_reason_required`). Offsets are `null` for a declaration without a quote.
- **`draft_rejected` (DEF-45, computed, in the open queue).** The promotion draft ended without merge (rejected,
  MR closed in GitLab, conflict, deleted); the journal gets one `draft_rejected` event per (candidate, draft) with the
  draft decision's actor, time, comment and `after.draft_outcome: rejected|merge_request_closed|conflict|deleted`. A
  new decision is required (`accept` → a NEW draft on submit; submit before that is `409 candidate_not_accepted`).

**M8 (additive).** `ItemSummary.relations`, `ItemDetail.relation_candidates[{relation_id, subject, predicate,
predicate_label, object, excerpt, section, start_offset, end_offset, method, certainty, explanation, selectable,
unresolved_reason, conflicts[{path, excerpt}], selected_by_user, status: "candidate", bound_to_entity_graph: false}]`
(endpoint `resolution` may be `in_batch`); `ItemPatch.selected_relations` (`422 relation_unknown|relation_unresolved`);
`PlannedItem.entity_relations`. A selected relation is written into the file's draft as an `entity_relations`
declaration with its quote.

**M8 conflicts (post-audit, DEF-16, additive).** A conflict is `{kind: negation|opposite_direction, path, document_id,
source: batch|knowledge, excerpt, start_offset, end_offset, requires_reason, message}`, computed with the same rule set
as M10 (`relationship_discovery/conflicts.py`) over the staged files, the approved documents of the READER's snapshot
and the reader's verified graph (`competing_constraint` is not shown in M8). `path` is the staged file or the knowledge
document id. A contested relation declared in a file's YAML `entity_relations` appears as a candidate with
`method: "declared"`, `selectable: false`, `selected_by_user: true` and needs `relation_reasons[id]`. New errors:
`422 too_many_contested_relations` (more than 25 reasons in one file); warning `relation_conflicts_incomplete` (a
knowledge document could not be checked). The draft reason lists every contested relation on its own line; a draft
with `origin=import` accepts a reason up to 64 000 characters (any other draft: 2000 — on save the STORED origin
decides), and the MR description quotes the reason line by line up to 200 000 characters, saying so when it cuts.

## Implemented contract (v0.14, M11-A4 optional modules — `docs/OPTIONAL_MODULES.md`)

`GET /api/extensions` (core; `view_system`, readable through the read-only gateway) lists the allowlisted optional
modules: `{items: [{id, title, installed, enabled, state, version, capabilities, message}]}` with `state` one of
`not_installed | disabled | enabled | error` and `capabilities` the frontend slots the module serves
(`project_panel`, `task_badges` for `tracker_sync`). No secrets, no internals.

The routes of the Tracker Sync contract below exist ONLY when the module package is installed: a core-only
installation answers `404` for `/api/tracker/*` and `/api/tasks/{id}/tracker*`, and `/api/integrations/status` has no
`task_tracker_sync` row. Installed but disabled, they behave as described below for `TRACKER_SYNC=disabled`.

## Implemented contract (v0.13, M11-A external task-tracker sync — `docs/M11_TRACKER_SYNC_ARCHITECTURE.md`)

All changes are additive. **FAKE_ONLY:** the only trackers are the synthetic «Тестовый трекер A/B»; no response ever
reports a real tracker as connected. `TRACKER_SYNC=disabled` (default): `GET /api/tracker/status` answers
`{enabled:false, mode:"disabled", real_tracker_connected:false, …}`, `GET /api/tasks/{id}/tracker` answers `[]`, every
other route below answers `503 feature_unavailable`; nothing else in the API changes.

Rights: the status and the task labels need `view_tasks` (labels follow the task's own visibility); every other route
needs the new global action `manage_tracker_sync` AND, in the work gate, the single local operator (or a project admin
in the team mode). The read-only / shared-login public stand and the integration principal are refused (`403`). No
route accepts or builds the integration principal; it exists only inside the sync worker.

| Route | Success | Errors |
|---|---|---|
| `GET /tracker/status` | `{enabled, mode: fake, fake_only: true, label: "Тестовый трекер (FAKE_ONLY)", real_tracker_connected: false, message, can_manage, connections[{id, title, adapter_id, adapter_label, kind: fake, fake_only, mode, state: active\|paused\|paused_auth\|disabled, pause_reason, last_sync_at, queue_depth, open_conflicts, groups[{group_key, total, completed, blocked, waiting, since}] (unfinished multi-task groups — AI plan, Gantt, change-set, initial export — checked as a whole before the first remote write), bindings[{id, project_id, project_key, remote_space_id, direction, state: draft\|active\|paused\|paused_schema_changed\|disabled, pause_reason, create_unit_type_id, auto_export_new, auto_import_new, activated_at, profiles[{unit_type_id, version, state}], links}]}]}` | — |
| `POST /tracker/connections` `{adapter_id: fake_a\|fake_b, title?}` | `201 {id, title, adapter_id, fake_only: true}` | `403`, `422` |
| `GET /tracker/connections/{id}/discovery` | `{connection_id, fake_only, capabilities{adapter, fake_only, schema_version, capabilities{name: {state: supported\|unsupported\|unknown\|requires_permission, evidence, limits}}}, spaces[{id, code, title, unit_types[{id, title, schema_version, required_on_create[], fields[{name, type, required_on_create, max_length, values[], read_only}], states[], initial_state, actions[{code, from, to, required_fields[]}], template_available}]}]}` | `404`, `502 tracker_error` (`details.code`) |
| `POST /tracker/connections/{id}/state` `{state: active\|paused\|disabled}` | `{id, state}` | `403`, `404` |
| `POST /tracker/connections/{id}/sync` | one worker tick: `{connection_id, acquired, stopped, outbound{created, updated, no_change, blocked, retry, dead, uncertain, …}, inbound{stored, created, applied, no_change, needs_mapping, conflict, …}}` | `403`, `404` |
| `POST /tracker/bindings` `{connection_id, project_id (key or id), remote_space_id, direction: bidirectional\|inbound_only\|outbound_only, create_unit_type_id, auto_export_new?, auto_import_new?}` | `201 {id, state: draft, project_key}` — a draft copies nothing | `409 conflict` (`already_bound`, `space_already_bound`), `422 invalid_space\|invalid_unit_type` |
| `POST /tracker/bindings/{id}/state` `{state}` | `{id, state}` — `active` only resumes an operator pause; the first activation is the initial-sync apply | `409`, `422` |
| `POST /tracker/bindings/{id}/profiles` `{unit_type_id, profile?: MappingProfile, template?: bool}` | `201 {id, version, state: draft, unit_type_id, report{ok, errors[], warnings[], lossiness[]}, profile}` — validated against the CURRENT remote schema/workflow | `422 invalid_profile\|no_template` |
| `POST /tracker/profiles/{id}/approve` | `{id, state: approved, binding_state, report}`; supersedes the previous approved version; resumes a `paused_schema_changed` binding | `409 stale_profile` (schema changed since validation), `422 profile_invalid` (`details.errors`) |
| `POST /tracker/bindings/{id}/initial-sync/preview` `{link_pairs[{task_id, remote_task_id}]}` | `{preview_id, fingerprint, counts{create_local, create_remote, link_existing, skip, mapping_required, unsupported}, rows[{side: remote\|local\|link, action, reason, selectable?, demo?, same_title_as?, issues?, differing_fields?, …}], note}` — a full scan of the space; nothing is selected; a title match is only a hint | `409` (binding not draft, no approved profile) |
| `POST /tracker/bindings/{id}/initial-sync/apply` `{preview_id, fingerprint, create_local[remote_task_id], create_remote[task_id], link[{task_id, remote_task_id}]}` | `{binding_id, state: active, create_remote, create_local, link_existing, ignored_remote}` — the preview is recomputed and must match; only selected rows are queued; unselected remote tasks are ignored for good | `404`, `409 stale_preview` (`already_applied\|expired\|fingerprint\|changed\|binding`), `422 invalid_selection` |
| `GET /tracker/bindings/{id}/links` | `[{id, task_id, task_key, title, remote_task_id, remote_code, origin, sync_state, last_synced_at}]` | `403`, `404` |
| `GET /tracker/conflicts?binding_id=&state=open\|resolved\|dismissed` | `[{id, kind, state, field, values[{field, last_common, local, remote, remote_as_local}], detail, task_id, task_key, task_title, remote_task_id, remote_code, binding_id, connection_id, created_at, resolved_by, resolved_at, resolution, actions[]}]` | `403` |
| `POST /tracker/conflicts/{id}/resolve` `{action: keep_local\|keep_remote\|dismiss\|retry\|detach\|link_remote\|confirm_not_created, remote_task_id?}` | `{id, state: resolved\|dismissed, action}` — the next tick carries the decision out | `409` (closed), `422 invalid_action` (`details.allowed`) |
| `GET /tasks/{id}/tracker` | `[{connection_title, adapter_label, fake_only: true, remote_code, remote_url, sync_state, last_synced_at, open_conflicts?, remote_state?, remote_fields?}]` (the last three only for someone who may manage) | the task's own `404` |
| `GET /tasks/{id}/tracker/history` | `[{at, actor_id, operation, outcome, details}]` from the append-only `tracker_sync_events` | `403`, `404` |

`GET /api/integrations/status` adds the item `task_tracker_sync`: `state` `disabled` (target `none`) or `mock` (target
`mock`, `details.fake_only = "true"`, `details.real_tracker_connected = "false"`, queue depth, open conflicts) — never
`connected`. Inbound task writes appear in the ordinary work audit with `actor_id = tracker:<connection_id>`.

## Implemented contract (v0.15, document importance tiers — `docs/DOCUMENT_SCHEMA.md` «Importance»)

All changes are additive; without the new field every request and response behaves as before (a document without a
level is `importance: null`). `DocumentImportance = "t1" | "t2" | "t3" | "t4"`; `null` is «Не определён». A person's
level — never computed, never set by an AI, never part of search ranking or the assistant's relevance.

| Level | Name | Meaning |
|---|---|---|
| `t1` | T1 — Опорный | Основополагающий документ: ключевые определения, принципы, архитектура |
| `t2` | T2 — Значимый | Существенная спецификация, контракт или решение |
| `t3` | T3 — Рабочий | Документ для текущей операционной или технической работы |
| `t4` | T4 — Справочный | Вспомогательный, информационный или исследовательский материал |
| `null` | Не определён | no level chosen (every document written before the field) |

**Read models.** `importance: DocumentImportance | null` on `DocumentSummary` / `DocumentDetail`, `DocumentTreeEntry`,
`SearchResult` (team documents; display only — `score` and the order never depend on it), `RelatedLink`
(`DocumentDetail.related[]`), the link targets / sources of `GET /api/documents/{id}/links` (`LinkedDocument`),
`ProposalDetail` (the level of the proposed file) and the M8 `ItemSummary` / `ItemDetail` (the level the draft will
get). `ProposalDetail.importance_required: bool` — a NEW document (`operation=create`, not merged/rejected/conflict)
still without a level. `DocumentFacets.importance: FacetCount[]` — `t1`…`t4` and `none`, counted over the reader's
snapshot only (a hidden document never counts).

**Catalog.** `GET /api/documents?importance=t1,t2,none` (comma-separated, values of one key combine with «или»;
`none` = «Не определён»; unknown values → `400 invalid_filter`) filters the reader's matches — after ranking when a
`query` is given, so the relevance order is unchanged. `GET /api/documents?sort=importance` orders T1 → T2 → T3 → T4 →
«Не определён», ties by title then ID; the default order (section, title) and `relevance` are unchanged. The UI's
«Таблица» filters and sorts `GET /api/documents/tree` the same way on the client (`importance=…`, `sort=importance`
URL keys).

**Validation.** Only the four exact lower-case values are valid (`T2`, `high`, a number → `invalid_importance`,
`field: importance`, the message lists `t1`–`t4`):
- knowledge snapshot: a load issue (`GET /api/knowledge/issues`) and a document remark; the document **stays
  visible** with `importance: null`;
- a request body (`NewDocumentMetadata.importance`, `ImportanceChange.importance`): `422 invalid_importance`
  (`details.fields[].loc`, `details.field = "importance"`);
- a proposal / draft whose file states an invalid value: a validation error that blocks «Готово к ревью»;
- `POST /api/documents/import` (single file with otherwise valid YAML): `422 invalid_importance`;
- M8: the item's diagnostic `invalid_importance` and a blocked plan entry until the person sets `fields.importance`
  (`t1`…`t4` or `null`) with `PATCH …/items/{item_id}`; any other value → `422 field_invalid`.

**Writing.** The generated front matter of a new document writes `importance: <level>` (after `status`) only when
`metadata.importance` is set — never `importance: null`; a save without it removes a previous line (the form owns the
field). Every other write of an existing file changes only that line; template application, AI section edits, M10
declarations and re-saves keep it.

**Review gate of NEW documents.** `POST /api/drafts/{id}/mark-ready` and `POST /api/drafts/{id}/submit` of a `create`
proposal without a valid level → `422 importance_required` (`details.field = "importance"`); saving the draft stays
allowed. Proposals of existing documents are never blocked for lacking a level. (A `create` proposal that was marked
«Готово к ревью» before this version and has no level is refused at submission: reject it and create it again with a
level; a submission whose MR may already exist — `uncertain` or with an MR — is left to the publisher.)

**AI.** `POST /api/drafts` / `PUT /api/drafts/{id}` with `origin: ai_suggestion | external_page` whose content
changes `importance` against the base → validation error `ai_cannot_change_importance` (blocks review).
`POST /api/drafts/suggest`: when the model's text changes the level, the base level is put back and `warnings` says so.
AI-created drafts (`draft_from_prompt`, chat skills) never get a level; an AI proposal item for `importance` is refused
(`422 ai_cannot_change_importance`).

| Route | Action | Request | Response | Errors |
|---|---|---|---|---|
| `POST /api/documents/{id}/importance` | `create_proposal` | `ImportanceChange {importance: t1\|t2\|t3\|t4\|null, reason (3–1500), base_revision}` (extra fields forbidden) | `201 ProposalDetail` — a CHANGE proposal (`operation=update`, `status=draft`, `origin=manual`) built from the document's CURRENT file in the reader's snapshot with ONLY the `importance` line replaced, inserted or removed (`null`); reason «Важность: <было> → <стало>. Причина: <reason>» (the first line becomes the MR title). **The document itself is not modified**; it changes after review → Draft MR → merge → sync | `400 invalid_document_id`, `404 document_not_found`, `409 revision_conflict` (`details.current_revision`, `base_revision`; nothing written), `422 importance_unchanged`, `422 invalid_importance`, `422 importance_invalid_document`, `422 importance_layout_unsupported` (the line cannot be changed without rewriting other YAML lines, e.g. a one-line `{…}` front matter; nothing created), `422 duplicate_document_id`, `503` source unavailable |

A draft of a NEW document saves its level with the draft itself (`PUT /api/drafts/{id}` `metadata.importance`) — no
second proposal. Tests: `backend/tests/test_document_importance*.py`, `frontend/src/__tests__/importance.test.tsx`,
`frontend/e2e/importance.spec.ts`.

## Implemented contract (v0.16, M12-G1 document freshness — `docs/DOCUMENT_FRESHNESS.md`)

Additive; `FRESHNESS_ENABLED=false` restores the v0.15 behaviour (`freshness: null`, the new parameters and routes
`503 feature_disabled`, `review_state` by `REVIEW_STALE_DAYS` for every level).

**Read models.** `freshness: DocumentFreshness | null` on `DocumentSummary` / `DocumentDetail` and `DocumentTreeEntry`:
`state` (`current` | `overdue_for_review` | `never_reviewed` | `needs_classification` | `review_date_invalid` |
`deprecated_document` | `not_applicable` | `source_stale`), `reasons[]` (`source_stale`, `status_deprecated`,
`review_date_missing`, `review_date_future`, `importance_missing`, `review_deadline_passed`,
`review_older_than_general_limit`, `owner_missing` — in this order), `needs_review` (a due, missing or future human
review date only), `reviewed_at`, `next_review_at` (only for a deadline by the importance level — never invented),
`interval_days`, `deadline_basis` (`importance` | null), `policy_version` (`freshness_policy/1` for the proposed intervals, `freshness_policy/1+<12 hex>` for any other set of intervals or general limit), `source_revision`,
`evaluated_on` (UTC day). `review_state` is the projection of the same evaluation.

**Catalog.** `GET /api/documents?needs_review=true|false`, `freshness_reason=<reason>[,…]` (any of; unknown →
`400 invalid_filter`), `sort=next_review` (earliest deadline first, ties by title; documents without a deadline last).
Built from the reader's snapshot: a hidden document is neither a row nor a count.

**`GET /api/documents/{id}/freshness`** (`read_knowledge`) → `FreshnessDetail {document_id, title, status, importance,
owner, revision, freshness, policy: {version, days, general_limit_days}, status_changes_automatically: false}`; a
hidden or missing document `404 document_not_found`.

**`POST /api/documents/{id}/freshness/confirm`** (`create_proposal`) — body `{base_revision, policy_version, reason
(3…1500), reviewed_at?: YYYY-MM-DD}` (extra fields refused) → `201 ProposalDetail` (operation `update`, status
`draft`, origin `manual`) whose content is the current file with ONLY the `reviewed_at` line replaced or inserted
(found by the YAML parser; every other byte — comments, quoting, line endings, BOM — kept). The same request again
while that confirmation is open (same author, same date, same revision) → `200` with the SAME proposal.
Errors: `409 revision_conflict` (`details.current_revision`), `409 freshness_policy_changed`
(`details.current_policy_version`), `409 freshness_confirmation_open` (another open confirmation of this revision;
`details: {proposal_id, status, reviewed_at, author}`), `422 freshness_not_applicable` (draft / deprecated),
`422 review_date_future`, `422 review_date_unchanged`, `422 invalid_request`, `422 freshness_invalid_document`,
`422 freshness_layout_unsupported` (the line cannot be changed without rewriting other YAML lines; nothing created),
`400 invalid_document_id`, `404 document_not_found` (missing or hidden), `422 duplicate_document_id` (several files
with the ID).
Another open proposal of the document does not block (docs/DOCUMENT_FRESHNESS.md §4.1). The document never changes
here; the date counts only after the MR is merged and synced.

**Session.** `SessionResponse.features.freshness: bool`.

## Implemented contract (v0.17, M12-G2 impact preview — `docs/DOCUMENT_IMPACT.md`)

Additive and read-only; `IMPACT_PREVIEW_ENABLED=false` answers `503 feature_disabled` on both routes.

**`POST /api/documents/{id}/impact`** (`read_knowledge`) — body `{base_revision, proposed_content, depth?: 1|2}` →
`ImpactPreview`. **`GET /api/drafts/{id}/impact?depth=1|2`** (`read_knowledge`; a draft the reader may not read is
`404 proposal_not_found`) → the same preview for a change proposal (`operation` `update` or `create`).

`ImpactPreview {mode: "read_only_preview", algorithm: "impact/1", document_id, document_title, operation, base_revision
(null for a new document), proposed_revision ("sha256:<hex>"), depth, generation, snapshot_fingerprint (sha256 of the
document, operation, base revision, proposed text, depth, snapshot version, generation, reader scope, user,
entities_state, tasks_state and the visible task link ids),
source_stale, entities_state (available | disabled | unavailable), tasks_state (available | not_permitted | disabled |
unavailable; also said for a new document), truncated (objects past 200, text fragments past 50 or links past 200
were cut — a warning names which), limit (200), summary {documents, entities, tasks, may_require_review} (counted
before the cut), changes[],
potentially_affected[], visible_task_links[] (DocumentTaskRef), warnings[], side_effects {drafts_created: 0,
tasks_modified: 0, gitlab_writes: 0}}`.

`changes[]`: `ImpactChange {kind, …}` — `text_change {section, before, after}`; `link_added | link_removed {via
(wikilink | related_ids | typed_relation), relation, target_id, target_title (only when visible), target_found, line,
note ("не найден среди доступных" for a hidden or missing target alike)}`; `field_changed {field, before, after}` (the
front matter as written); `entity_added | entity_removed | entity_changed | entity_status_changed |
entity_source_removed {entity_id, entity_kind, name, status_before, status_after, remaining_sources, provenance[]}`;
`entity_relation_added | entity_relation_removed | entity_relation_status_changed | entity_relation_source_removed
{relation_id, subject, predicate, object, status_before, status_after, remaining_sources, provenance[]}`.

`potentially_affected[]`: `AffectedItem {kind (document | entity), id, title, status, type, revision, source_revision,
depth (1 | 2), via (the depth-1 document of a depth-2 item), evidence_kind, evidence[] {kind (wikilink_backlink |
related_ids | typed_relation | entity_reference | entity_declaration), source_document_id, source_revision, field,
location, relation, line, excerpt}, label (may_require_review | related_only), why, quotes[] {term, text, section},
app_path}` — only documents the reader can see, only explicit links.

Errors: `404 document_not_found`, `409 impact_stale_revision` (`details.current_revision`), `422 impact_invalid_content`,
`422 impact_document_id_changed`, `422` for `depth` outside 1…2 or `proposed_content` over 512 Ki characters (the draft
bound, refused before parsing), `503 feature_disabled`. Nothing is written.

**Session.** `SessionResponse.features.impact_preview: bool`.

## Implemented contract (v0.18, M12-G3 quality review — `docs/DOCUMENT_QUALITY_REVIEW.md`)

Additive. `QUALITY_REVIEW_ENABLED=false` answers `503 feature_disabled` on every route; all routes need `read_knowledge`.
No route writes a document, a proposal, a status or GitLab; a review and its decisions are stored per reader in
`app_state.sqlite3` (tables `quality_reviews`, `quality_finding_decisions`, the last 20 reviews per reader and target;
created only while the feature is enabled — DEF-M12-016).

- **`GET /api/documents/{id}/quality-review`** → `QualityReviewState`; **`POST`** with `QualityReviewRun` →
  `QualityReview` (`409 quality_review_stale_revision`, `details {current_revision, base_revision}`, when
  `base_revision` is not the current one; `404 document_not_found` for a hidden or missing document).
- **`GET` / `POST /api/drafts/{id}/quality-review`** — the same for the text of a change proposal (`base_revision`
  not needed; a proposal the reader may not read is `404 proposal_not_found`). `possible_impact` comes from the G2 preview
  at depth 1 and only while `IMPACT_PREVIEW_ENABLED=true`.
- **`POST /api/quality-reviews/{review_id}/findings/{finding_id}/decision`** with `{decision: confirmed | rejected |
  needs_clarification}` → the updated `QualityReview`. `404 quality_review_not_found` (also another reader's review),
  `404 finding_not_found`, `409 quality_review_stale` (`details {current_revision, reviewed_revision}`); a review pruned
  while the decision was being recorded is `404 quality_review_not_found` too.

`QualityReviewRun {base_revision?, mode: rules | ai = rules, scope: linked | document = linked}` (extra fields refused).

`QualityReviewState {target: document | draft, target_id, document_id, current_revision, model {available, reason},
modes[], latest: QualityReview | null}` — `latest` as the reader may see it now (`stale`, hidden evidence omitted).

`QualityReview {review_id, policy_version ("quality_review/1"), target, target_id, document_id, document_title,
reviewed_revision (a document revision, or "sha256:<hex>" of the proposal's text), generation, scope, requested_mode,
mode (rules_only | rules_and_ai), degraded, degradation (model_unavailable | not_synthetic | model_failed | null),
model_id, prompt_version ("skh-quality/1" when the model ran), status (completed_with_findings | completed_no_findings),
stale, created_at, created_by, findings[], summary {total, errors, warnings, suggestions, decided}, model_rejected
{reason: count} (no text; withdrawn once a document the model read is hidden), model_context[] (the linked documents
the model read), notes[], note_sources {note: [document ids]} (a note that counts other documents is withdrawn once
one of them is hidden), warnings[], changes_written: 0, approved_documents_modified: 0}`.

`QualityFinding {id ("QF-" + 12 hex, stable for the same finding), category (schema_error | incomplete_section |
broken_reference | stale_evidence | possible_contradiction | unclear_definition | possible_impact), severity (error |
warning | suggestion), origin (rules | ai), rule, code, status (pending_human_review | confirmed | rejected |
needs_clarification), evidence_state (verified | insufficient_evidence), hypothesis, statement, evidence[]
{document_id, title, status, revision, quote, section, line, field, verified_quote}, template {id, version, pinned} |
null, impact {draft_id, may_require_review, snapshot_fingerprint} | null, confidence (the model's own estimate, origin
ai only), decided_by, decided_at, automatically_applied: false, sources[] (every other document the finding drew on —
a successor named in its text, every document the model read, the documents behind a `possible_impact` count; the
finding is omitted once any of them is hidden from the reader)}`.

**AI provider capability (optional).** A provider with `supports_quality_review = True` implements
`async review_quality(QualityReviewRequest) -> str` (`QualityReviewRequest {documents: (QualityReviewDocument {document_id,
title, revision, text}, …)}`, the reviewed document first). `internal_api` and `claude_cli` have it; `mock` and
`disabled` do not. The reply is parsed by `app/adapters/ai/quality_protocol.py` and every quote is verified by the
server before a finding is shown.

**Session.** `SessionResponse.features.quality_review: bool`.

## Implemented contract (v0.19, M12-G5 decision history — `docs/DECISION_HISTORY.md`)

Additive and read-only; `DECISION_HISTORY_ENABLED=false` answers `503 feature_disabled`. (v0.17 is M12-G2, v0.18 is
M12-G3; the numbers follow the recommended merge order.)

**`GET /api/documents/{id}/decisions`** (`read_knowledge`) → `DecisionHistory {mode: "read_only", algorithm:
"decision_history/1", document_id, document_title, document_status, document_type, source, revision, generation,
source_stale, current_revision, events[], summary {decisions, supersedes, superseded_by}, notes[], warnings[]}`. A
hidden or missing document is `404 document_not_found` alike.

`current_revision: RevisionAttribution {revision, revision_date (the commit date for source gitlab, else null), state
(verified_merge_request | not_verified), merge_request_url, proposal_id, proposed_by (the SKH author of the proposal),
approved_by (always null — the GitLab merger is not known), merge_synced_at (when SKH recorded the merge), note}` —
`verified_merge_request` only by the strict match `ProposalService.merged_approvals` (exactly one merged draft has a
claim on exactly this revision and it is its `merged_revision` — recorded only when GitLab proved the revision belongs
to that MR, DEF-M12-001 —, its text equals the revision's text, the reader may read the draft); otherwise every MR
field is null. The whole response — document, links, MR matches, `generation` — is computed from ONE reader snapshot
read once per request (DEF-M12-007).

`events[]: DecisionEvent {kind (document_declared | supersedes | superseded_by | related_decision), document
{id, title, status, type, revision, app_path, stale}, direction (self | outgoing | incoming | both), links[] {direction,
relation, via[] (inline | related_ids | typed), lines[], excerpts[]}, supersedes_confirmed (true only for an explicit
typed supersedes in an approved / deprecated document, and false for both events of a reciprocal pair — two reviewed
documents declaring supersedes on each other, DEF-M12-019: a contradiction, explained in `why` and in a note, not
counted in `summary`), evidence_eligible (the declaring document is approved or
deprecated; false: shown for information, not counted in `summary`), merge_request_url (the strict MR of the event
document's current revision; null also when `document.stale`), proposed_by, why}` — from the reader's snapshot only;
`related_ids` and WikiLinks are never a replacement.

**Session.** `SessionResponse.features.decision_history: bool`.

## Implemented contract (v0.20, M12-G4 tables with merged cells — `docs/ADR_M12_STRUCTURED_TABLES.md`)

(The number follows the recommended merge order G1 v0.16 → G2 v0.17 → G3 v0.18 → G5 v0.19 → G4 v0.20.)

No new route, request field or response field except the session flag. Everything below is additive. Format: a
fenced block ```` ```skh-table ```` with one JSON object `skh-table/1`, see `docs/DOCUMENT_SCHEMA.md` «Body format».

**Session.** `GET /api/session` → `features.structured_tables: bool` — `STRUCTURED_TABLES_ENABLED`, default `false`.
A client treats an absent field as `false` (older backends). The UI offers conversion and merge / unmerge only when it
is `true`.

**Rendered HTML** (`DocumentDetail.content_html`, `POST /api/authoring/check` → `preview_html`, the import and M8
item previews; template previews in Template Hub / Template Studio always show the block as code):
- flag off — byte for byte what it was before: the block is `<pre><code class="language-skh-table">…`;
- flag on — a valid block is `<table><tbody><tr><th|td rowspan? colspan? class="md-align-left|center|right"?>…`.
  `rowspan` / `colspan` appear only for values 2…20, and the sanitizer drops any other value. The cell text is inline
  Markdown rendered without raw HTML. `merged_from` is never rendered;
- flag on, invalid block — `<p><span class="md-table-error">Таблица skh-table № N не показана: <причина> Исходный блок
  — ниже.</span></p>` followed by the code block.

**Validation** (independent of the flag). An invalid block is a `ValidationIssue`:
`{code: "structured_table_invalid", severity: "error", field: "body", message: "Таблица skh-table № N: <причина>"}`.
The reason names the cell and its position. It appears in:
- `ProposalDetail.validation` (`can_mark_ready: false`). With the flag OFF, in a CHANGE proposal an invalid block left
  byte for byte as in the base document is the same issue with `severity: "warning"` and the note «Блок не изменён
  правкой…» — it does not block «Готово к ревью» (DEF-M12-025); a new or edited block is an error;
- `POST /api/drafts/{id}/mark-ready` and `…/submit` → `422 validation_failed`;
- `POST /api/authoring/check` (`error_count`);
- M8 item diagnostics;
- `POST /api/documents/import` with `keep_original_metadata` (valid YAML) → `422 structured_table_invalid`
  (`details.field: "body"`, the same message), and the M8 confirm of such a file → the outcome `draft_failed` with
  that code — not `invalid_importance` (DEF-M12-020; an invalid `importance` in the same file is still reported first
  as `invalid_importance`);
- the knowledge snapshot's load issues (`GET /api/knowledge/issues`) — the error is load-tolerated, the document stays
  visible.

Drafts store the text exactly as sent; nothing is repaired or rewritten.

**Sections, search, assistant** (independent of the flag):
- `DocumentDetail.sections[].text`, excerpts, citations and the FTS index contain the cell texts in reading order;
- the JSON keys, positions and `merged_from` are never indexed;
- `section_blocks` returns the table as a grid.

**Confluence publication** (`PublicationJobDetail` storage and issues):
- flag off — the code macro, as before;
- flag on — `<table><tbody><tr><th|td rowspan colspan>…` with the same spans as the app;
- an invalid block is the publication issue `structured_table_invalid` (severity `error`), and publication is blocked;
- raw HTML in a cell is the warning `raw_html_as_text`;
- a `javascript:` link in a cell is `unsafe_link` (an error), as anywhere else.

Tests: `backend/tests/test_structured_table*.py`, `frontend/src/__tests__/structuredTable*.test.ts(x)`,
`frontend/e2e/structuredTables.spec.ts`.

## Implemented contract (v0.21, voice dictation — `docs/SPEECH_TO_TEXT.md`)

Additive. Speech is recognised in the browser (Web Speech API); the backend has **no** audio or transcription route
and never receives audio or a transcript. The assistant request (`AskRequest`) is unchanged: the recognised text only
fills the composer field, and the person sends it as an ordinary question. Independent of `AI_PROVIDER`.

`GET /api/session` → `features.speech_to_text` (additive):
`{adapter: "disabled" | "web_speech" | "sber_browser", allow_cloud: boolean}` from `STT_ADAPTER` (default `disabled`
— the UI shows no microphone) and `STT_ALLOW_CLOUD` (default `false` — on-device recognition only). An unknown
`STT_ADAPTER` value fails the start.

Tests: `backend/tests/test_speech.py`, `frontend/src/__tests__/speechInput.test.ts`,
`frontend/src/__tests__/voiceDictation.test.tsx`, `frontend/e2e/dictation.spec.ts`.

## Implemented contract (v0.22, document actuality — `docs/DOCUMENT_ACTUALITY.md`)

Additive. The analyst's assessment of a document, kept in the application state (no proposal, no MR, no revision).

**Read models.**
- `actuality: DocumentActuality` on `DocumentSummary` / `DocumentDetail` and `DocumentTreeEntry`, always present:
  `{status: "unreviewed" | "current" | "needs_clarification" | "outdated", comment, author, author_name, updated_at,
  assessed_revision, previous_revision, version}`.
- `«Не оценён»` is `{status: "unreviewed", …nulls, previous_revision: false, version: 0}`.
- `previous_revision` is true when the assessment was given for an earlier revision than the one returned.

**Routes.**
- `GET /api/documents/{id}/actuality` (`read_knowledge`) → `ActualityView {document_id, revision, actuality, history:
  ActualityEvent[] (newest first, ≤ 100), can_assess}`.
- `ActualityEvent = {status, previous_status, comment, author, author_name, at, assessed_revision}`.
- `PUT /api/documents/{id}/actuality` (new action `assess_actuality`) with
  `{status, comment (≤ 2000), revision, expected_version}` → `DocumentActuality`. Errors:
  - `404 document_not_found` — missing or hidden, the same answer; checked before the comment, revision and version
    checks (the `assess_actuality` right — `403 forbidden` — and the body format — `422 invalid_request` — are
    checked earlier);
  - `422 actuality_comment_required` — `needs_clarification` / `outdated` with a comment shorter than 10 characters
    after trimming;
  - `409 revision_conflict` (`details.current_revision`);
  - `409 actuality_conflict` (`details.current_status`, `current_version`, `author`).
- Repeating the request that produced the current version returns it (`200`), with no second history event.
- `GET /api/documents?actuality=a,b` filters the catalog (values combine with «или»); an unknown value is
  `400 invalid_filter`.

**Assistant.**
- `Citation.actuality: SourceActuality | null` — `{status, label, comment, assessed_revision, previous_revision}`
  for a cited team document with an assessment.
- `AskResponse.warnings` gains one note per cited `needs_clarification` / `outdated` source.
- Passage metadata for the model gains `actuality: {status, label, assessed_revision: "this" | "earlier",
  analyst_comment}`.
- Retrieval and the eligibility of sources do not change.

Tests: `backend/tests/test_document_actuality.py`, `frontend/src/__tests__/actuality.test.tsx`,
`frontend/e2e/actuality.spec.ts`.

## Implemented contract (v0.23, unified document editor — `docs/UNIFIED_DOCUMENT_EDITOR.md`)

Additive (v0.22 is «Актуальность», `docs/DOCUMENT_ACTUALITY.md`). An existing document is edited in the form of
«Новый документ»; the client never sends the YAML of an existing document — the server applies only the changed form
fields to the file, each on its own lines (`set_frontmatter_value`), and replaces the Markdown after the front matter.
Everything else (`id`, `type`, `status`, `template`, `relations`, `entities`, provenance, unknown keys, YAML comments,
CRLF, BOM) stays byte for byte. Old clients that send `proposed_content` are unchanged.

`DocumentEditFields` = the fields the person CHANGED, any subset of `{title (1–300), owner, tags[], related_ids[],
source_refs[], summary | null, importance | null}`: a key that is not sent is not touched (the form shows some YAML values
only approximately, so the client sends only fields that differ from the form of the file the change applies to — the
document, then the saved draft). `title`, `owner` and the lists cannot be null; unknown keys → `422`. An empty owner of
a document that had one is written as `unassigned`; `summary` / `importance` null removes the key; an empty list for a
key the file does not have adds nothing. Accepted AI items of an update draft use the same line-level edit
(`compose_update`); only a layout that cannot be edited line by line falls back to re-serialising the front matter.

| Route | Action | Request | Response | Errors |
|---|---|---|---|---|
| `GET /api/documents/{id}/edit-view` | `read_knowledge` | — | `DocumentEditStart {document_id, revision, path, metadata, body}` of the reader's current revision | `404 document_not_found` (also a hidden document), `422 frontmatter_*` (`details.field = "frontmatter"`) |
| `POST /api/drafts` | `create_proposal` | `{document_id, base_revision, reason, origin?, client_request_id?}` plus **exactly one of** `proposed_content` **or** `fields` + `body` | `201 ProposalDetail` (`operation=update`) | as before; `422` when both or neither mode is sent; `422 frontmatter_layout_unsupported` (a changed key cannot be rewritten on its own lines — nothing stored) |
| `PUT /api/drafts/{id}` (update draft) | `create_proposal` | `{expected_version, reason?, origin?}` plus `proposed_content` **or** `fields` + `body` — the form applies to the draft's STORED `proposed_content` | `200 ProposalDetail` | as before; `422` as above |
| `POST /api/drafts/check-edit` | `create_proposal` | `DocumentEditCheckRequest {document_id, base_revision, proposal_id (32 hex) | null, fields, body, origin}` | `AuthoringCheckResponse` (the file the form would propose, validation against the base, `preview_html`); nothing stored | `404 proposal_not_found` (unreadable draft, a draft of another document or a `create` draft), `409 revision_conflict` (no `proposal_id` and a stale `base_revision`), `422 frontmatter_*` |

`ProposalDetail.document_fields: {metadata, body} | null` — the form of an `update` proposal (null for `create`, or
when the proposed file cannot be read). Tests: `backend/tests/test_document_edit.py`,
`frontend/src/__tests__/documentEdit.test.tsx`, `frontend/e2e/unifiedEditor.spec.ts`.

## Implemented contract (v0.24, semantic import «AI Knowledge Onboarding 2.0» — `docs/KNOWLEDGE_ONBOARDING.md` §10)

Additive to v0.11/v0.12; every route requires `create_proposal` and the batch's author, like v0.11. Nothing here
changes the catalog, the FTS index, the graph or GitLab: profiles, batch-review verdicts and merge decisions are staging
state of the batch (`onboarding_ai_runs` + the item's `ai_json`), dropped with its text on cancel or expiry.

- `POST /api/onboarding/batches` multipart adds `ai_mode = basic | ai` (API default `basic`, as before; `ai` starts the
  semantic analysis in the background right after parsing). Other values → `422 validation_failed`.
- `GET /api/onboarding/capabilities` adds `{ai_semantic_available, ai_concurrency, ai_batch_review_calls, ai_model}`.
- `ItemDetail` adds `profile: ItemProfile | null` and `relation_candidates[]` entries with `method: "model"`,
  `polarity`, `state`, `review_verdict: confirm | reject | unclear | null`. `ItemPatch` adds `selected_entities[] (≤ 50,
  be: ids)` and `selected_doc_relations[] (≤ 50, dl: ids)`.
- `NewDocumentMetadata.relations?: {relation_type: [document_id]}` (≤ 9 types, the schema's `relations` keys) — typed
  links to other documents written into the generated front matter.

| Route | Body | Success | Errors |
|---|---|---|---|
| `GET /api/onboarding/batches/{batch_id}/ai-run` | — | `AiRunOut` | `404`, `410 staging_expired` |
| `POST /api/onboarding/batches/{batch_id}/ai-run` | `{action: start\|pause\|cancel, item_ids?}` (`start` with `item_ids` re-analyses only those files; a start while pausing continues) | `AiRunOut` (the run goes on in the background; poll `GET`) | `409 ai_unavailable\|batch_closed`, `422 item_unknown`, `410` |
| `GET /api/onboarding/batches/{batch_id}/semantic` | — | `SemanticView` | `404`, `410` |
| `GET /api/onboarding/batches/{batch_id}/graph?layer=entities\|documents` | — | `PreviewGraph {preliminary: true, note, nodes[], edges[]}`; edges carry `origin: "ai_suggestion"`, `verified: false`, `status: "candidate"`; negative relations are not drawn | `404`, `410` |
| `POST /api/onboarding/batches/{batch_id}/merges/{merge_id}` | `{decision: pending\|accepted\|rejected, expected_revision}` (`merge_id` `^em:[0-9a-f]{12}$`) | `SemanticView` | `404 merge_not_found`, `409 stale_revision\|batch_closed`, `422 merge_existing_entities` (two entities of the verified graph), `410` |
| `POST /api/onboarding/batches/{batch_id}/accept` | `AcceptRequest {item_ids (1–200), parts[] ⊆ fields\|tags\|entities\|relations\|doc_relations (all by default), dry_run = true, expected_revisions?}` | `AcceptResult {dry_run, items[AcceptItem {item_id, path, changes[{part, name, label, value, previous}], skipped[{part, name, reason}], revision, refused}], changes, skipped, refused}` — `dry_run` stores nothing; apply writes each file's decisions under its revision (a stale or closed file is `refused`, not an error) | `422 item_unknown`, `409 batch_closed`, `410` |

- `AiRunOut`: `{mode: ai|basic, available, state: idle|running|pausing|paused|stopped|interrupted|completed|cancelled,
  phase: profiles|batch_review|done, documents, done, failed, pending, stale, not_eligible, calls, batch_review_calls,
  failures, retries, documents_limit, batch_review_limit, concurrency, estimate_calls, stop_code, reason, note,
  started_at, updated_at, finished_at}`. `calls` counts physical model calls (profiles + batch review), answered or not;
  `documents_limit` (`ONBOARDING_AI_ITEMS`) counts unique files with a successful analysis; a provider that cannot serve
  stops the run (`state = stopped`, `stop_code` = `ai_rate_limited | ai_auth_failed | ai_unavailable | ai_busy |
  ai_timeout | …`); there are no automatic retries.
- `ItemProfile`: `{version: "skh-onboarding-profile/1", stale, temporal: current|historical|planned|unknown,
  temporal_quote, tags[ProfileTag {tag, canonical, kind, reason, quote, existing}], terms[], entities[ProfileEntity
  {entity_id (be:), name, kind, kind_label, aliases, quote, key, status: new|existing|ambiguous, existing_id,
  selectable, unresolved_reason, selected_by_user}], doc_relations[DocRelationSuggestion], constraints[], ambiguities[],
  template_note, dropped{field: count}}`. No confidence numbers.
- `DocRelationSuggestion`: `{rel_id (dl:), predicate, predicate_label, target_label, target_item_id, target_path,
  target_document_id, resolve_state: in_batch|resolved|missing|ambiguous, excerpt, polarity, state, origin:
  profile|batch_review, reason, selectable, unresolved_reason, selected_by_user}`.
- `SemanticView`: `{batch_id, revision, run: AiRunOut, summary {documents, parsed, duplicates, errors, ai_done,
  ai_failed, ai_pending, types{}, tags, entities, relations, doc_relations, disputed}, entities[SemanticEntity
  {entity_id, key, kind, kind_label, name, aliases, status, existing_id, documents[QuoteRef {item_id, path, quote}]}],
  merges[EntityMerge {merge_id, entity_ids, names, basis: alias|similar_name, evidence[QuoteRef], model_verdict:
  same|different|unclear|null, model_reason, decision: pending|accepted|rejected}], relations[RelationSuggestion +
  {item_id, path}], doc_relations[DocRelationSuggestion + {item_id, path}], conflicts[BatchConflict {kind:
  negation|contradiction|same_name_other_kind|template_mismatch|planned_or_historical, message, item_ids, relation_ids,
  quotes, origin: rules|batch_review}], tags[TagGroup {tag, kind, count, variants, existing, item_ids}]}`. It is
  computed on every read from the verified profiles; nothing of it is knowledge.
- Provider protocol `skh-onboarding-profile/1` (`app/adapters/ai/onboarding_profile_protocol.py`): `AIProvider`
  flag `supports_onboarding_profiles` and two methods, `profile_onboarding(message)` and
  `review_onboarding_batch(message)`; implemented by the internal OpenAI-compatible provider and the Claude CLI
  provider; the mock provider has none (the semantic analysis is then unavailable and the UI says so).

Tests: `backend/tests/test_onboarding_semantic.py`, `backend/tests/test_onboarding_protocol.py`.

## Implemented contract (v0.25, batch approval and one GitLab MR — `docs/GITLAB_KNOWLEDGE_WORKFLOW.md` §4b)

Additive. A proposal batch groups ordinary draft proposals; it adds no second lifecycle and no knowledge store
(`proposal_batches` table in `app_state`, `proposals.proposal_batch_id`, `audit_events.operation_id` — additive columns,
no data migration). Rights are the existing ones: `read_knowledge` to read, `create_proposal` to build and change a
batch, `review_proposal` to approve, `submit_proposal` to send and refresh. Mutating requests need `X-SKH-Client`.

| Route | Body | Success | Errors |
|---|---|---|---|
| `GET /api/proposal-batches` | — | `ProposalBatchListItem[] {id, title, origin: import\|drafts, state, members, created_at, updated_at, merge_request_url}` (the reader's own) | — |
| `POST /api/proposal-batches` | `{proposal_ids (1–500), title?}` | `201 ProposalBatchOut` | `422 proposal_unknown\|proposal_not_batchable\|proposal_in_other_batch\|conflicting_changes`, `409 proposal_changed` |
| `GET /api/proposal-batches/{id}` | — | `ProposalBatchOut` | `404 proposal_batch_not_found` |
| `GET /api/proposal-batches/{id}/check` | — (side-effect free, one fresh sync) | `BatchCheck {batch_id, version, fingerprint, checked_at, summary, members[], batch_errors[], approvable, may_submit}` | `404` |
| `PATCH /api/proposal-batches/{id}/members` | `{expected_version, exclude[], add[]}` | `ProposalBatchOut` (a change resets an approval: state `open`) | `409 stale_version\|batch_locked`, `422 proposal_not_in_batch` + the `POST` codes for `add` |
| `POST /api/proposal-batches/{id}/importance` | `MemberEditRequest {expected_version, level: t1\|t2\|t3\|t4\|null, proposal_ids? (null: every member), exclude[], only_unset, overwrite = false, dry_run = true, fingerprint?}` | `MemberEditResult` — the level written into the NEW documents' drafts (`importance:` line only); apply with the dry run's `fingerprint`, all or none | `403 forbidden`, `409 invalid_transition\|stale_version\|fingerprint_mismatch`, `422 proposal_not_in_batch` |
| `POST /api/proposal-batches/{id}/source-ready` | `MemberEditRequest` without `level` | `MemberEditResult` — «Готовая документация»: `status: approved` in the NEW documents' drafts (not `deprecated`) | as above, `422 validation_failed` with `level` |
| `POST /api/proposal-batches/{id}/approve` | `{expected_version, fingerprint}` | `ProposalBatchOut` (`approved`) | `403 forbidden`, `409 stale_version\|fingerprint_mismatch\|invalid_transition`, `422 batch_not_approvable` |
| `POST /api/proposal-batches/{id}/submit` | — | `ProposalBatchOut` (`submitted`, `merge_request`) — idempotent | `409 invalid_transition\|batch_changed\|submission_in_progress\|batch_conflict {conflicts[]}`, `422 batch_not_approvable`, `403 gitlab_write_target_not_allowed`, `413 gitlab_request_too_large`, `502/503` GitLab errors with `{batch_state: submission_failed, uncertain}`, `503 gitlab_proposals_disabled` |
| `POST /api/proposal-batches/{id}/refresh-status` | — | `ProposalBatchOut` (`merged` → one sync, members `merged` with the attributed revision; `closed` → members `rejected`) | `502 merge_request_missing`, GitLab errors as for `submit` |

- `ProposalBatchOut`: `{id, title, origin, source_batch_id, state: open|approved|submitting|submitted|submission_failed|
  conflict|merged|closed, author, created_at, updated_at, version, approved_by, approved_at, branch_name,
  merge_request {iid, url, state, source_branch, target_branch, checked_at}, error_code, error_message, uncertain,
  members[BatchMember], excluded[{proposal_id, document_id, document_title, excluded_at, excluded_by}], max_files,
  max_bytes, publisher_enabled, can_approve, can_submit, can_refresh, can_edit_members}`.
- `BatchMember`: `{proposal_id, document_id, document_title, document_path, operation, status, origin, author,
  additions, deletions, importance, doc_status, doc_type, template_id, owner, tags[], entities, entity_relations,
  relations, related, errors[BatchIssue], warnings[BatchIssue], merge_request_state, merged_revision}`;
  `BatchIssue {severity: error|warning, code, message, proposal_id?, document_id?}`.
- `BatchSummary`: `{members, creates, updates, excluded, importance {t1…t4, none}, errors, warnings, entities,
  entity_relations, relations, bytes}`.
- `MemberEditResult`: `{kind: importance|source_ready, dry_run, value, fingerprint, matched, changes, overwrites, kept,
  unchanged, skipped, excluded, items[{proposal_id, document_id, document_title, previous, value, action:
  set|overwrite|unchanged|kept|skipped|excluded, reason}], distribution_before, distribution_after, version}`. Only an
  OPEN batch; only `create` members still in `draft` change (an update and a draft after «Готово к ревью» are
  `skipped` with the reason); each changed draft gets a new `edit_version`, a fresh validation and a history event
  `importance_set_in_batch` / `source_ready_in_batch` with `operation_id` = the batch id. Right: `create_proposal`.
- Blocking codes: the existing «Готово к ревью» / submit validation codes, `importance_required`, `revision_conflict`,
  `insufficient_rights`, `access_denied`, `batch_empty`, `batch_too_large`. Warning codes: `no_template`,
  `link_target_excluded`, `link_target_missing`, and from the import's analysis `ai_suggestions_pending`,
  `relations_unconfirmed`, `temporal_state`.
- Proposals: `ProposalSummary.proposal_batch_id`; `ProposalEvent.operation_id` (the batch id on every member's
  `added_to_batch`, `excluded_from_batch`, `marked_ready_for_review` / `approved_in_batch` event). A member submitted
  alone → `409 proposal_in_batch`.
- Configuration: `GITLAB_BATCH_MAX_FILES` (default 200), `GITLAB_BATCH_MAX_MB` (default 10) — the bounds of one commit.

Onboarding additions (`docs/KNOWLEDGE_ONBOARDING.md` §11):

| Route | Body | Success | Errors |
|---|---|---|---|
| `POST /api/onboarding/batches` multipart | adds `source_ready = true\|false\|1\|0` (default false) | `BatchOut` | `422 validation_failed` |
| `PATCH /api/onboarding/batches/{batch_id}` | `{source_ready, expected_revision}` | `BatchOut` (no re-analysis) | `409 stale_revision\|batch_closed`, `410` |
| `POST /api/onboarding/batches/{batch_id}/importance` | `BulkImportanceRequest {level: t1\|t2\|t3\|t4\|null, scope {item_ids?, types[], tags[], only_unset}, exclude_item_ids[], overwrite = false, dry_run = true, fingerprint?}` | `BulkImportanceResult {dry_run, level, fingerprint, matched, changes, overwrites, kept, unchanged, skipped, excluded, items[{item_id, path, title, doc_type, previous, level, action: set\|overwrite\|unchanged\|kept\|skipped\|excluded, reason}], distribution_before, distribution_after, revision}` — the apply needs the dry run's `fingerprint`, all or none | `409 fingerprint_mismatch\|batch_closed`, `422 validation_failed`, `410` |
| `POST /api/onboarding/batches/{batch_id}/proposal-batch` | — | `{proposal_batch_id}` (repeated: the same open batch) | `409 no_drafts\|no_batchable_drafts`, `503 batch_approval_unavailable` |

- `BatchOut` adds `source_ready`, `importance_counts {t1…t4, none}`, `proposal_batch_id`; `BatchItem` adds `tags[]`;
  the preview's planned entries add `warnings[]`, `importance`, `doc_status`.

Tests: `backend/tests/test_batch_approval.py`; E2E `frontend/e2e/batchApproval.spec.ts` (BATCH-01, GitLab mock).

## Implemented contract (v0.26, M14 graph intelligence and evidence — `docs/M14_GRAPH_EVIDENCE.md`)

All additions are additive: old clients skip unknown fields, and with the flags off every response is the M13.1 one
except for the defect fixes marked «no flag».

**`graph_inspect` (in-app tool, only while `M14_GRAPH_EVIDENCE_ENABLED` and `M13_ORCHESTRATION_ENABLED` are on).**
New operations `resolve`, `neighbors`, `entity_documents`, `evidence_lookup`, `diagnostics`, and `path` over
`graph: document | entity`; new arguments `graph`, `label`, `kind`, `scope`, `entity_id`, `target_entity_id`,
`predicates`, `mode` (`connected` | `flow` | `dependency`, M14.1), `flow_direction` (`any` | `from` | `to`, M14.1
ER-03: `neighbors` of `graph: entity` only — the flows whose DATA goes from / into the node; a flow through it keeps both
edges; any other operation or graph refuses it), `item_id`, `include_unapproved`, `cursor`. Every edge
row carries `edge_id`, `graph`, `from`, `to`, `predicate`, `label`, `kind`, `flow` (data direction — only for a data-flow
predicate; `depends_on` has none since M14.1), `dependency` (M14.1: `{from, to}` only for `depends_on`), `eligibility`
(`verified` | `declared_unapproved` | `historical`), `confirmed`, `declared_in`, `revisions`, `fields`; a stopped walk
carries `truncated`, `reasons`, `visited`, `examined_edges`, and `beyond_depth` (a neighbourhood of the requested depth
has further edges — said, not a truncation). `include_unapproved` widens only up to the statuses the reader's request
included; every edge, candidate, document row, evidence row and diagnostic stands only on declarations in those
statuses, and an entity name a left-out declaration gives is shown as its key. Flag off: the new operations fail
`operation_unavailable`. A new system fact source `skh_entity_graph` and fact item kind `entity` appear in answers;
`system_facts[].named_by` (additive) lists the documents whose declarations gave the entity names a fact shows.
A `path` result (M14.1) carries `total_paths` (shortest paths found) and per path `path_id`, `graph`, `length`,
`meaning` (`data_flow` | `dependency` | `connected`, read from the edges — was `flow` | `connected` by search mode),
`eligibility`, `confirmed`, `nodes`, `edges`. An entity `neighbors` result (M14.1 GR-15) adds `total_derived_flows`
(how many derived flows there were; at most 10 are returned) and `derived_flows_truncated` (the count stopped at a cap: a
lower bound). M14.1 GR-13: `relations` with `graph: entity` and `predicates` with `graph: document` are refused (`422`
of the tool arguments) instead of silently matching nothing. The edge row's `direction` / `traversal` is the stored
arrow (subject → object of the declaration), never the data direction (GR-17). An entity-graph operation over a
projection that a failed rebuild left on an older generation fails `unavailable` / `entity_graph_stale` (GR-09).

**`WorkflowResult` (answers of M13 skills, M14 on).**

| Field | Type | Meaning |
|---|---|---|
| `links[].graph` | `document` \| `entity` | which graph the link comes from |
| `links[].direction` | adds `flow` | an edge of a derived data flow |
| `links[].edge_id`, `label`, `source_label`, `target_label` | string | the stored edge and its Russian labels |
| `links[].eligibility`, `declared_in`, `revisions` | | how far the edge is confirmed; only documents the reader still sees |
| `links[].flow_from`, `flow_to`, `path` | | direction of the data (data-flow predicates only, M14.1); number of the path |
| `links[].path_id`, `paths[]` | string, `PathInfo` | M14.1: the path a link is an edge of; each path as an object — `path_id`, `number` (one numbering across the answer), `graph`, `meaning` (`data_flow` \| `dependency` \| `connected`), `asked_from`, `asked_to`, `reverse`, `nodes`, `edge_ids`, `traversal`, `eligibility`, `confirmed`, `complete` (false: lost an edge at the re-check — its other edges are then standalone links), `truncation`, `found`, `shown` |
| `links[].named_by`, `derived_flows[].named_by` | string[] | documents whose declarations gave the entity names shown; re-checked like declarations, a dependency of a stored answer |
| `derived_flows[]` | `DerivedFlowInfo` | S → I → T derived from two edges of one integration; `derived: true`, both edges are in `links` |
| `dropped_links` | int | links / flows dropped at the re-check before the answer because a declaration the reader still sees CHANGED, or because the current entity projection could not be rebuilt for the re-check in time (timeout / failed build: every entity link and flow goes, fail-closed) (T33; also with M14 off). A LOST document withholds the whole answer (`state: sources_changed`, M14.1 SEC-03), so no counter stands on what the reader lost |
| `out_of_scope_links` | int | links left out because an exclusive document frame («только по X») bounds the answer |
| `frame` | object \| null | the checked question frame: codes and counts, no question text. M14.1 adds the counts `focus`, `excluded`, `aspects` and the codes `environment` (`any` \| `production` \| `test`), `goal` (`fact` \| `list` \| `relation` \| `path` \| `compare` \| `explain` \| `documents` \| `evidence` \| `other`); `time` adds `planned` |
| `steps[].reasons`, `trace.steps[].reasons` | string[] | M14.1 ER-09: why a step ran an extra read operation — `aspect_search`, `subject_expansion`, `evidence_lookup`, `entity_documents`, `direction_filter`, `excluded_sources`, `chain_walk`, `chain_extension` (F-141-03) (codes only). A trace step `review` (M14.1 ER-02) carries `state` = `<narrative.state>/<narrative.review>` and its model calls |
| `claims[]` | `claim_id`, `kind`, `object`, `polarity`, `modality`, `mapping`, `support`, `scope_relation`, `evidence_ids`, `derivation_edge_ids`; M14.1: `time`, `environment`, `quantified`, `modality: historical`, `scope_relation: out_of_scope` | the claim–evidence contract; `evidence_id` stays (first of `evidence_ids`, `""` for a declaration without a quote). A document-graph link claim's `mapping` is `declaration` even with a quote (M14.1 GR-08: the quote only names the other document); an entity link's quote is its declaration's excerpt (`direct`) |
| `evidence[].actuality`, `support` | | the analyst's «Актуальность» of that revision; the kind of support (`verbatim`, `structured_declaration`, `graph_edge`, `inference`) |
| `narrative` | object \| null | M14.1 ER-02: the model-written text checked against the verified quotes — `state` (`checked` \| `issues` \| `unchecked`), `review` (`not_needed` \| `done` \| `unavailable` \| `failed` \| `skipped`: whether the one structured review call ran; `skipped` — M14 final adaptive mode, no sign of risk, the sentences stay `unchecked`), `risks[]` (M14 final: `conflict` \| `conditions` \| `time` \| `environment` \| `number` — the signs that make the review run), `sentences[]` with `index`, `text` (≤ 300 characters, no markers), `kind` (`claim` \| `heading` \| `question` \| `structure`; only a claim is judged, F-141-02), `verdict` (`supported` \| `partial` \| `unsupported` \| `contradicted` \| `unchecked`), `checked_by` (`server` \| `model` \| `none`), `evidence_ids` (a workflow quote id, or `citation:<n>` — the answer's own verified citation of a document the workflow read and the reader did not exclude), `support` (`any` \| `all`), `claim_kind`, `context` (the review's reading — never a typed relation). A model verdict is an interpretation, not proof. Absent without M14 or without model text |
| `profiles[]`, `suppressed_profiles` | `ProfileInfo`, int | M14.E1 only (below) |

**Semantic profiles (M14.E1 experiment; `docs/M14_SEMANTIC_PROFILES.md`).** `GET /api/semantic-profiles` →
`ProfileListItem[]` (`profile_id`, `kind`, `subject_ref`, `label`, `state`, `experimental`, `derived: true`);
`GET /api/semantic-profiles/{profile_id}` → `ProfileInfo` (adds `algorithm`, `schema_version`, `artifact_revision`,
`claims[]` with `aspect`, `text`, `modality`, `source`, `experimental`; `gaps[]`; `manifest[]` of every document read).
`read_knowledge` is checked first (`403` without it), then `503 feature_disabled` unless
`M14_SEMANTIC_PROFILES_ENABLED`, `M14_GRAPH_EVIDENCE_ENABLED` and `M13_ORCHESTRATION_ENABLED` are on; a subject the
reader cannot see is `404 profile_not_found`, exactly like an unknown id; `503 entity_graph_stale` (M14.1 GR-09) while the
entity graph of the current generation is not built (a profile never stands on an older projection). The API reads every status the reader sees
(unapproved / deprecated edges labelled `hypothesis` / `historical`); a profile in an answer reads only the statuses the
request included. `manifest[]` also lists the documents that gave the entity names shown, each with its `status` and
the analyst's «Актуальность» (`actuality`, `assessed_revision`, `actuality_version`; M14.1 SM-01, SM-06); the profile also
carries `aggregate` (a domain), `projection` (ontology version), `statuses`, and for `llm/1` `generator` and
`rejected_claims`. `POST /api/semantic-profiles/{profile_id}/generate` (M14.1 SM-03, `ask_assistant`, flag
`M14_SEMANTIC_PROFILE_GENERATION_ENABLED`) → `ProfileInfo` with `algorithm: "llm/1"` (claims with `generated: true` and
`evidence[]`): one model call over the reader's own extractive quotes; `503 feature_disabled` / `503
generation_unsupported` (the provider cannot), `502 generation_failed`, `409 sources_changed` (an input changed during
the call; nothing kept).

**PRE-05 withheld derived results (no flag).** When a document a stored result depends on is no longer in the
reader's snapshot (access revoked or deleted — not told apart), the result is withheld on every path that serves it
again; nothing is deleted, and it reads in full when access returns:

| Surface | Response |
|---|---|
| AI proposals (`GET`, list, reuse by `request_key`, Reject, Template Studio) | `withheld: true`, one neutral warning; `summary`, `base` and `items` empty (id, kind, status, dates, mode and result ids kept). Accept → `409 ai_proposal_stale` |
| Drafts (`GET /api/drafts/{id}`, list) of an UPDATE whose base is hidden | `withheld: true`, only id, kind, status, dates; content-changing actions → `409 revision_conflict` |
| Conversation history | the turn is `withheld: "sources_unavailable"` also when only the M13 workflow's evidence, links or targets name the hidden document, or (M14) a link's / flow's / fact's `named_by` or a profile's manifest or claim source does; the list's source count is withheld |
| Publication jobs | `404 publication_job_not_found` on every route with a job id; not listed |
| Bulk import items | `withheld: true`, only the reader's own file; diagnostic `source_withheld`; batch `counts.withheld`; confirm skips the file |
| Relationship discovery runs | `withheld: true`: counts and note withheld |
| Any list filtered by a hidden `document_id` | an empty list, `total: 0` (no existence oracle) |

**M14.1 dependency model (no flag).** A stored result depends on every document whose declarations it READ — the
documents it shows, and also the ones it only counted, considered, resolved a name with or checked for existence —
so that a reader cannot tell «revoked later» from «hidden from the start» (two worlds). Additive fields:

| Field | Type | Meaning |
|---|---|---|
| `system_facts[].depends_on` | string[] \| null | every document the tool read for this fact (null: an answer stored before M14.1) |
| `system_facts[].depends_any` | string[][] | groups of which at least one document must stay visible |
| `system_facts[].depends_overflow` | bool | more than 5000 dependencies: the fact is withheld after any revocation |
| AI proposal `base.read_documents` | string[] | the documents the generator read (generation inputs) |

A stored conversation turn keeps its dependency set (version 2: documents, Confluence pages, attachments, `any_of`,
`complete`). A turn stored before M14.1 is served only if it carries no M14 graph fact, and its list row shows no
source count. An unknown version, an incomplete set or a fact without `depends_on` in a v2 turn → withheld.
A relationship-discovery run records in `scope_json` the documents it processed (a whole-base run: every approved
one), the declarations of every verified entity its registry used and the documents its texts name; a whole-base run
stored without that record and with counts is withheld. In the classic tool loop a document read during the answer
and hidden before it ends stops the answer with the note «часть прочитанных источников стала недоступна во время
ответа»: no final text, only facts that still hold, no step result counts.

**Graph defects (no flag).** `GraphEdge.verified` (`confirmed` in tool rows) is true only when an approved document
declares the edge (PRE-08); the M13 `path` reports truncation instead of «no path» (PRE-10). Without M14 the M13
`path` is bounded by its depth (4) only, as before M14; the visited / examined-edge caps of the M14 graph apply
under M14 only (M14.1, case M141-D-021).
