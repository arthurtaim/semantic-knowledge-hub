// Mirrors backend Pydantic models (backend/app/domain/models.py, proposals.py).

/**
 * Importance level of a document (docs/DOCUMENT_SCHEMA.md «importance»): a person's manual judgement, t1 «Опорный» …
 * t4 «Справочный»; null / absent — «Не определён». Not status, priority, confidence or quality (lib/importance.ts).
 */
export type DocumentImportance = "t1" | "t2" | "t3" | "t4";

export type DocType =
  | "overview"
  | "architecture"
  | "source"
  | "domain"
  | "dataset"
  | "integration"
  | "process"
  | "decision"
  | "standard"
  | "guide"
  | "glossary";
export type DocStatus = "draft" | "in_review" | "approved" | "deprecated";
export type SourceType = "local" | "gitlab" | "confluence";
export type IntegrationState = "connected" | "disabled" | "mock" | "error";
export type Confidence = "supported" | "partial" | "insufficient_evidence";
export type SearchScope = "team" | "corporate";
/**
 * The AI provider behind assistant answers and AI drafts. `claude_cli` is EXPERIMENTAL (Claude Code CLI through an
 * isolated worker, personal test only); its answers pass the same citation validation as every other provider.
 */
export type AiMode = "mock" | "internal_api" | "claude_cli" | "disabled";
export type ReviewState = "ok" | "stale" | "never_reviewed" | "not_required";

/*
 * M12-G1 «Актуальность» (docs/DOCUMENT_FRESHNESS.md): the server's ONE evaluation of a document's human review cycle —
 * policy `freshness_policy/1` maps the manual importance level to a review interval applied to `reviewed_at`. It never
 * changes the status; `review_state` above is its projection. Absent (null) while FRESHNESS_ENABLED=false.
 */
export type FreshnessState =
  | "current"
  | "overdue_for_review"
  | "never_reviewed"
  | "needs_classification"
  | "review_date_invalid"
  | "deprecated_document"
  | "not_applicable"
  | "source_stale";

export type FreshnessReason =
  | "source_stale"
  | "status_deprecated"
  | "review_date_missing"
  | "review_date_future"
  | "importance_missing"
  | "review_deadline_passed"
  | "review_older_than_general_limit"
  | "owner_missing";

/** «Актуальность» — the analyst's assessment of a document (docs/DOCUMENT_ACTUALITY.md). Not a status, not the review cycle. */
export type ActualityStatus = "unreviewed" | "current" | "needs_clarification" | "outdated";

export interface DocumentActuality {
  status: ActualityStatus;
  comment: string | null;
  /** User id and display name of the last change; null while «Не оценён». */
  author: string | null;
  author_name: string | null;
  updated_at: string | null;
  /** The revision the analyst assessed. */
  assessed_revision: string | null;
  /** The assessment was given for an earlier revision than the one shown now (kept, never dropped). */
  previous_revision: boolean;
  /** Counts the changes; a change names the version it started from (409 `actuality_conflict` otherwise). */
  version: number;
}

export interface ActualityEvent {
  status: ActualityStatus;
  previous_status: ActualityStatus;
  comment: string | null;
  author: string;
  author_name: string | null;
  at: string;
  assessed_revision: string;
}

/** GET /api/documents/{id}/actuality */
export interface ActualityView {
  document_id: string;
  revision: string;
  actuality: DocumentActuality;
  /** Newest first. */
  history: ActualityEvent[];
  /** This reader may change the assessment (the server checks it again on PUT). */
  can_assess: boolean;
}

/** PUT /api/documents/{id}/actuality */
export interface ActualityChangeRequest {
  status: ActualityStatus;
  comment: string | null;
  /** The revision the analyst read (409 `revision_conflict` once the document moved). */
  revision: string;
  expected_version: number;
}

/** The assessment of a cited team document (null without one). */
export interface SourceActuality {
  status: ActualityStatus;
  label: string;
  comment: string | null;
  assessed_revision: string;
  previous_revision: boolean;
}

export interface DocumentFreshness {
  state: FreshnessState;
  reasons: FreshnessReason[];
  /** «Требует проверки»: the human review date is due, missing or in the future. */
  needs_review: boolean;
  reviewed_at: string | null;
  /** Only for a deadline by the importance level; null otherwise (no deadline is invented). */
  next_review_at: string | null;
  interval_days: number | null;
  deadline_basis: "importance" | null;
  policy_version: string;
  /** The revision the evaluation is about (the reader's indexed revision). */
  source_revision: string;
  /** The UTC calendar day of the evaluation. */
  evaluated_on: string;
}

/** POST /api/documents/{id}/freshness/confirm: a change proposal of ONLY `reviewed_at` (status `draft`). */
export interface FreshnessConfirmRequest {
  base_revision: string;
  policy_version: string;
  reason: string;
  /** The day of the human review (YYYY-MM-DD, not after today UTC); default: today UTC. */
  reviewed_at?: string | null;
}
export type SyncState = "fresh" | "stale" | "error" | "never_synced";
/** "stale": the last sync could not refresh this document; it is shown with its last known revision. */
export type IndexState = "current" | "stale";
export type DocumentSort = "relevance" | "title" | "updated" | "status" | "importance";
/**
 * Local lifecycle of a proposal. Deliberately separate from the GitLab MR state:
 * `ready_for_review` does not mean an MR exists, `submitted_to_gitlab` does not mean approval.
 */
export type ProposalStatus =
  | "draft"
  | "ready_for_review"
  | "submitting"
  | "submitted_to_gitlab"
  | "merged"
  | "rejected"
  | "conflict"
  | "submission_failed";
export type MergeRequestState = "opened" | "merged" | "closed" | "locked" | "unknown";
/**
 * `new_document`: a `create` proposal whose document is not in the knowledge base yet (expected before merge);
 * `id_taken`: a document with the proposed ID/path appeared in the knowledge base before this proposal merged;
 * `merged_pending_sync`: GitLab confirmed the merge, the knowledge base has not been re-synced yet
 * (`merged_revision` is null; "refresh status" retries the sync) — or, with `synced_at` set, an earlier SKH build
 * recorded the revision from equal text alone and "refresh status" re-checks it with GitLab (re-audit NEW-1);
 * `changed_after_merge`: merged and synced, but the document's current revision is not attributed to the proposal:
 * its text is not this proposal's text (changed after the merge, or the MR was amended in GitLab — G-3b), or GitLab
 * does not show that revision as part of this MR (a direct commit or another MR's commit with the same text,
 * DEF-M12-001).
 */
export type SourceDocumentState =
  | "unchanged"
  | "changed_since_base"
  | "updated_by_this_proposal"
  | "missing"
  | "new_document"
  | "id_taken"
  | "merged_pending_sync"
  | "changed_after_merge";
/** `create`: a new file in the knowledge base; `update`: a change of an existing document. */
export type ProposalOperation = "create" | "update";
/**
 * `external_page`: a draft proposed from a Confluence page cited in an answer («Предложить в базу»);
 * `import`: Markdown brought in by a user (with or without YAML) — a draft like any other.
 */
export type ProposalOrigin = "manual" | "ai_suggestion" | "external_page" | "import";
/** Statuses a NEW document may have; `deprecated` is invalid for a new document. */
export type NewDocumentStatus = Exclude<DocStatus, "deprecated">;

export interface HighlightSegment {
  text: string;
  highlight: boolean;
}

export interface DocumentSummary {
  id: string;
  title: string;
  type: DocType;
  status: DocStatus;
  owner: string;
  source: SourceType;
  source_uri: string;
  revision: string;
  tags: string[];
  excerpt: string;
  is_demo: boolean;
  reviewed_at: string | null;
  updated_at: string | null;
  review_state: ReviewState;
  owner_missing: boolean;
  /** Link to this exact revision in the source system (host validated by the backend); null for local. */
  web_url: string | null;
  index_state: IndexState;
  highlights?: HighlightSegment[] | null;
  /** Why the document matched the query (with a query only), e.g. «Точное совпадение идентификатора». */
  match_reasons?: string[] | null;
  /** Found through a declared relation of this document ID (graph expansion), not by its own text. */
  related_via?: string | null;
  version?: string | null;
  /**
   * Distinct documents linked to this one in the reader's snapshot — the document page's «Связи». Set by
   * GET /api/documents; null (or absent) elsewhere.
   */
  link_count?: number | null;
  /**
   * The document's own date — `updated_at` in its front matter (YYYY-MM-DD), the catalog's «Обновлён»; null when
   * the document has none. `updated_at` above is the time of the source revision (commit date / file mtime).
   */
  metadata_updated_at?: string | null;
  /** «Документы» v2: the document's `summary` (front matter, else its first paragraph). Set by GET /api/documents. */
  summary?: string | null;
  /** «Документы» v2: the systems the document is about (consumes / produces sources, then tags). GET /api/documents. */
  systems?: string[] | null;
  /** The importance level a person chose; null — «Не определён». */
  importance?: DocumentImportance | null;
  /** M12-G1 «Плановая проверка»; absent / null when the stand switched it off (FRESHNESS_ENABLED=false). */
  freshness?: DocumentFreshness | null;
  /** «Актуальность»: the analyst's assessment («Не оценён» without one). */
  actuality?: DocumentActuality;
}

/** One document of GET /api/documents/tree (docs/ui-v2/documents/specs/DOCUMENTS_V2.md §4). */
export interface DocumentTreeEntry {
  title: string;
  type: DocType;
  status: DocStatus;
  review_state: ReviewState;
  reviewed_at: string | null;
  owner: string;
  owner_missing: boolean;
  summary: string | null;
  systems: string[];
  link_count: number;
  is_demo: boolean;
  source: SourceType;
  index_state: IndexState;
  /** The full group key (`integration/aris`); null when the document sits directly in its section. */
  group: string | null;
  /** in_review / draft / deprecated, or a stale / missing review, or no owner. */
  attention: boolean;
  /** The importance level a person chose; null — «Не определён». */
  importance?: DocumentImportance | null;
  /** M12-G1 «Плановая проверка»; absent / null when the stand switched it off (FRESHNESS_ENABLED=false). */
  freshness?: DocumentFreshness | null;
  /** «Актуальность»: the analyst's assessment («Не оценён» without one). */
  actuality?: DocumentActuality;
}

export interface DocumentTreeGroup {
  key: string;
  label: string;
  count: number;
  attention: number;
  doc_ids: string[];
}

export interface DocumentTreeSection {
  /** The document type (an unknown one may arrive: it is shown last, by its key). */
  key: string;
  label: string;
  count: number;
  attention: number;
  groups: DocumentTreeGroup[];
  /** Documents directly in the section (empty when every document is in a group). */
  doc_ids: string[];
}

/** GET /api/documents/tree: the whole visible base, sections in the tree's order, counts from the server. */
export interface DocumentTree {
  total: number;
  attention_total: number;
  sections: DocumentTreeSection[];
  documents: Record<string, DocumentTreeEntry>;
}

export interface Section {
  heading: string;
  anchor: string;
  level: number;
  text: string;
}

export interface ValidationIssue {
  severity: "error" | "warning";
  code: string;
  message: string;
  field: string | null;
}

export interface RelatedLink {
  id: string;
  title: string | null;
  status: DocStatus | null;
  resolved: boolean;
  importance?: DocumentImportance | null;
}

export interface DocumentDetail extends DocumentSummary {
  summary: string | null;
  related: RelatedLink[];
  source_refs: string[];
  content_markdown: string;
  content_html: string;
  raw: string;
  path: string;
  sections: Section[];
  warnings: ValidationIssue[];
  extra_metadata: Record<string, string>;
  /** Template the document was created with and its pinned version (M5.6.3); null for older documents. */
  template_id?: string | null;
  template_version?: number | null;
  /** Number of inline WikiLinks (`[[ID|Title]]`) in the body. */
  wikilink_count?: number;
}

export interface DocumentPage {
  items: DocumentSummary[];
  total: number;
  page: number;
  size: number;
  /** Notes about the query itself, e.g. an ambiguous abbreviation. */
  notes?: string[];
}

export interface FacetCount {
  value: string;
  count: number;
}

export interface DocumentFacets {
  types: FacetCount[];
  statuses: FacetCount[];
  owners: FacetCount[];
  sources: FacetCount[];
  tags: FacetCount[];
  total: number;
  /** `t1`…`t4` and `none` («Не определён») over the reader's visible documents. */
  importance?: FacetCount[];
}

export interface LoadIssue {
  path: string;
  code: string;
  message: string;
  document_id: string | null;
}

export interface ScopeStatus {
  scope: SearchScope;
  state: IntegrationState;
  message: string;
}

/** One passage of GET /api/search (backend `SearchResult`); a document may appear with several sections. */
export interface SearchResult {
  id: string;
  title: string;
  type: DocType | null;
  status: DocStatus | null;
  owner: string | null;
  source: SourceType;
  source_uri: string;
  revision: string;
  tags: string[];
  excerpt: string;
  excerpt_segments: HighlightSegment[];
  section: string | null;
  section_anchor: string | null;
  score: number;
  is_demo: boolean;
  match_reasons?: string[];
  matched_fields?: string[];
  related_via?: string | null;
  /** A team document's importance level (display only — never part of the score). */
  importance?: DocumentImportance | null;
}

/** GET /api/search: ranked passages plus the state of every requested scope. */
export interface SearchResponse {
  query: string;
  items: SearchResult[];
  total: number;
  scopes: ScopeStatus[];
  warnings: string[];
}

export type CitationSourceKind = "local_markdown" | "gitlab_approved" | "confluence_mcp";
/** Status of a Confluence page as the page itself declares it; never the same as an approved team document. */
export type ExternalStatus = "approved" | "draft" | "unknown";
/**
 * Where a cited excerpt comes from (UI v2): a knowledge source, or a file attached to this conversation.
 * An attachment is never a knowledge-base document — show it in its own group («Вложения этого диалога»).
 */
export type CitationSourceType = SourceType | "attachment";

export interface Citation {
  ref: number;
  source_type: CitationSourceType;
  /** For an attachment: its id (ATT-…). */
  document_id: string;
  title: string;
  source_uri: string;
  revision: string;
  status: DocStatus | null;
  section: string | null;
  section_anchor: string | null;
  excerpt: string;
  retrieved_at: string;
  is_demo: boolean;
  app_path: string | null;
  source_kind?: CitationSourceKind;
  /** Stable source key, e.g. "confluence:demo-wiki:200101:3" (page 200101, version 3) or "local:DEMO-INT-013". */
  source_id?: string;
  external_status?: ExternalStatus | null;
  fragment_id?: string | null;
  content_hash?: string | null;
  /** UI v2, `source_type: "attachment"` only. */
  attachment_id?: string | null;
  attachment_name?: string | null;
  /** Computed by the server from the cited lines: «строка 1», «стр. 4», «лист Fields, строка 12», «строки 3–5». */
  locator?: string | null;
  /**
   * Display of `excerpt` when the verified quote touches a Markdown table (v0.4, additive): the quote's prose and the
   * table rows it touches (with the header row), taken by the server from the cited section of the same revision.
   * Absent / null: show `excerpt` as is. `excerpt` stays the verbatim, verified quote.
   */
  excerpt_parts?: ExcerptPart[] | null;
  /**
   * Origin of this source from its metadata (answer-quality fix, additive): "synthetic" — marked synthetic/demo,
   * "not_synthetic" — no such mark, "unknown" — no provenance metadata (an attachment; `is_demo` is false there, so
   * never read `is_demo: false` as «real»). Show it as a quiet per-source badge, not as a warning.
   */
  provenance?: ProvenanceOrigin | null;
  /** «Актуальность» of a cited team document (null without an assessment). */
  actuality?: SourceActuality | null;
}

export type ProvenanceOrigin = "synthetic" | "not_synthetic" | "unknown";

/**
 * Origin of the evidence an answer ACTUALLY relies on (validated citations + documents named by its system facts),
 * counted in distinct sources. Replaces the former fixed warning «Используются только демо-документы…» on every
 * answer: show one quiet indicator; the server adds a warning only when it is material (mixed origins).
 * `overall: "none"` — the answer relies on no source (insufficient evidence, general knowledge, a bare count).
 */
export interface AnswerProvenance {
  overall: ProvenanceOrigin | "mixed" | "none";
  synthetic: number;
  not_synthetic: number;
  unknown: number;
  /** "team" | "corporate" | "attachment" → distinct sources. */
  by_kind: Record<string, number>;
}

/** A piece of a cited excerpt: prose of the quote, or the rows of a table the quote touches. */
export interface ExcerptPart {
  kind: "text" | "table";
  /** `kind: "text"`: the quote's own text. */
  text?: string | null;
  /** `kind: "table"`: the header row and the touched body rows (cells as plain text, never glued). */
  headers?: string[] | null;
  rows?: string[][] | null;
}

export interface ExcludedSource {
  document_id: string;
  title: string;
  status: DocStatus;
  reason: string;
}

/** An earlier turn of the same conversation (context for the model only — never evidence, never stored). */
export interface ConversationTurn {
  /** 1..2000 characters. */
  question: string;
  /** The validated answer of that turn, at most 4000 characters. */
  answer: string;
  /** M5.7: `conversation_context` of that answer, echoed back so «а из них…» keeps its referent (≤ 5). */
  context?: TurnFactContext[];
}

// --- M5.7: system facts of an AI-native answer (docs/AI_NATIVE_TOOLS.md) -------------------------------------------

export type SystemFactSource =
  | "skh_document_registry"
  | "skh_knowledge_graph"
  | "skh_template_registry"
  | "skh_ai_proposals"
  /** M6: read-only work facts (`work_inspect`): projects, tasks, dependencies, plan summaries. */
  | "skh_work"
  /** M14: the entity graph of the reader's snapshot (`graph_inspect` with graph=entity). */
  | "skh_entity_graph";

/** One visible object of a structured observation. `app_path` is an in-app link when the app can open it. */
export interface SystemFactItem {
  id: string;
  title: string;
  kind: "document" | "template" | "relation" | "proposal" | "task" | "project" | "entity";
  status: string | null;
  /** e.g. «guide · владелец не назначен · обновлён 2026-11-21», «references · body:12», «v2 · действующая». */
  detail: string | null;
  app_path: string | null;
  /** A document item: marked synthetic/demo in its metadata (absent / null for templates, relations, proposals). */
  is_demo?: boolean | null;
}

/**
 * An authoritative, server-computed observation of SKH state — the evidence of a system claim, the way a verified
 * Citation is the evidence of a document claim. Render `value` / `items` from here, never from the answer text.
 * `[F1]` markers in `AskResponse.answer` refer to `ref`.
 */
export interface SystemFact {
  ref: string;
  /** catalog_query | graph_inspect | templates_inspect | drafts_propose */
  tool: string;
  /** count | list | facets | get_metadata | links | neighbours | path | get | draft_from_prompt | … */
  operation: string;
  /** Russian label, e.g. «Документы в доступном каталоге SKH». */
  label: string;
  /** The number (count / total / version); null for a list without one. 0 is a real «no matches in this scope». */
  value: number | null;
  /** "documents" | "templates" | "relations" | "version" | "items" */
  unit: string | null;
  /** The filters really applied (e.g. {status: ["approved"], tags: ["aris"]}); {} = the whole visible catalog. */
  effective_filters: Record<string, unknown>;
  /** How the number is defined, e.g. a text match is NOT a system tag. */
  definition: string | null;
  access_scope: "visible_to_request_context";
  source: SystemFactSource;
  /** Index generation of the snapshot it was computed from (e.g. "g3"), or the template registry label. */
  generation: string | null;
  as_of: string;
  /** Bounded; `truncated` when more exist (`value` is then the full total). */
  items: SystemFactItem[];
  truncated: boolean;
  /** facets: {status: {approved: 73, …}, type: {…}, owner: {…}, tag: {…}}. */
  breakdown: Record<string, Record<string, number>> | null;
  /** M14: documents whose declarations gave the entity names shown (re-checked server-side; not rendered). */
  named_by?: string[];
}

/** ok · invalid (schema/limit/duplicate) · unknown_tool · not_found (unknown and hidden look the same) · denied ·
 *  unavailable · timeout · error. Zero results are `ok` with value 0. */
export type ToolOutcome =
  | "ok"
  | "invalid"
  | "unknown_tool"
  | "not_found"
  | "denied"
  | "unavailable"
  | "timeout"
  | "error";

/** One executed (or refused) tool call of an answer, without payloads. */
export interface ToolStepInfo {
  /** T1, T2, … in call order. */
  call_id: string;
  round: number;
  tool: string;
  operation: string | null;
  outcome: ToolOutcome;
  duration_ms: number;
  result_count: number | null;
  /** The SystemFact this step produced (only for `ok`). */
  fact_ref: string | null;
  error_code: string | null;
  /** Sanitized Russian text for a failed step («Реестр документов сейчас недоступен…»). */
  message: string | null;
}

/** Minimal referent of an answer for a follow-up: filters + visible IDs (re-checked by the server every time). */
export interface TurnFactContext {
  tool: string;
  operation: string;
  filters: Record<string, unknown>;
  /** ≤ 20 document IDs. */
  document_ids: string[];
  value: number | null;
}

/** A fragment selected in a document (UI v2). The server checks that `text` really is in that document/section. */
export interface AskSelection {
  document_id: string;
  /** Section heading anchor (`DocumentDetail.sections[].anchor`); required by `improve_section`. */
  section_anchor?: string | null;
  /** Verbatim selected text, ≤ 8000 characters; "" means the whole section. */
  text?: string;
}

export interface AskRequest {
  /** ≥ 3 characters, or "" when the chosen skill has `prompt_optional: true`. */
  question: string;
  sources: SearchScope[];
  include_drafts: boolean;
  include_deprecated: boolean;
  /** Earlier completed turns, oldest first, at most 6. */
  history?: ConversationTurn[];
  /** Ask the server to consult Confluence even when the team documents look sufficient. */
  search_external?: boolean;
  // --- UI v2 (docs/ui-v2/specs/02_ASSISTANT.md §5); all optional ---
  /** Client-generated id of the dialog, `^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$`; required with `attachment_ids`. */
  conversation_id?: string;
  /** A skill id from GET /api/assistant/skills; omitted = the plain grounded answer. */
  skill_id?: string;
  /** Ready attachments of THIS conversation, at most 10. */
  attachment_ids?: string[];
  /** Documents chosen with «@», at most 5: cited first when relevant. */
  context_document_ids?: string[];
  selection?: AskSelection | null;
  /** Chat history (v0.7): where the conversation lives — the dialog (default) or a document's assistant panel. */
  origin?: "dialog" | "document";
  /** M7: what a WORK skill acts on (only with a work skill). References only — the server re-checks every one. */
  work_context?: AskWorkContext | null;
}

/** M7 chat work skills (docs/WORK_CHAT_SKILLS.md): the project chosen in the composer (never guessed), optional task
 * keys of that project, the proposal a follow-up refines (a NEW proposal is created) and one send's idempotency key. */
export interface AskWorkContext {
  project_key: string;
  task_keys?: string[];
  proposal_id?: string | null;
  client_request_id?: string | null;
}

// --- Chat history (docs/API_CONTRACTS.md v0.7): this user's conversations in THIS browser ---

export type StoredTurnStatus = "done" | "failed" | "interrupted" | "pending";

/** A file of a stored turn: id and name; size, summary and expiry only while the server still keeps it. */
export interface StoredAttachmentRef {
  id: string;
  name: string;
  available: boolean;
  size: number | null;
  mime: string | null;
  summary: string | null;
  expires_at: string | null;
}

/** What a stored turn was asked with (no contents: a selection is a reference). */
export interface StoredTurnRequest {
  question: string;
  skill: AskSkillRef | null;
  sources: SearchScope[];
  include_drafts: boolean;
  include_deprecated: boolean;
  search_external: boolean;
  documents: { id: string; title: string }[];
  attachments: StoredAttachmentRef[];
  selection: { document_id: string; section_anchor: string | null; section?: string | null; lines: number } | null;
  /** M7: a work skill's project / task keys / proposal reference (absent or null for other turns). */
  work?: { project_key: string; task_keys: string[]; proposal_id: string | null; client_request_id?: string | null } | null;
}

export interface StoredTurn {
  seq: number;
  status: StoredTurnStatus;
  created_at: string;
  completed_at: string | null;
  request: StoredTurnRequest;
  /** The AskResponse as it was sent; null unless `done` and not withheld. */
  response: AskResponse | null;
  error: { code: string; message: string; status: number } | null;
  /** Why a completed answer is not shown: its sources are no longer visible to the reader, too large, unreadable. */
  withheld: "sources_unavailable" | "too_large" | "unreadable" | null;
  /** Neutral server notes: the index generation changed, a file is gone, why the answer is withheld. */
  notes: string[];
  answer_generation: string | null;
  generation_changed: boolean;
}

export interface ConversationSummary {
  id: string;
  /** The first question (or the skill's name). */
  title: string;
  origin: "dialog" | "document";
  document: { id: string; title: string } | null;
  turn_count: number;
  created_at: string;
  updated_at: string;
  last_status: StoredTurnStatus | null;
  last_skill: AskSkillRef | null;
  last_sources: number | null;
  /** The last turn's first file name or chosen document title. */
  context: string | null;
}

export interface StoredConversation extends ConversationSummary {
  /** The generation the reader's snapshot is at now. */
  index_generation: string | null;
  turns: StoredTurn[];
}

export interface ConversationList {
  items: ConversationSummary[];
  total: number;
  /** False when the server keeps no history (ASSISTANT_HISTORY_ENABLED=false). */
  enabled: boolean;
  retention_days: number;
}

/** The skill that produced an answer (echoed when the request named one). */
export interface AskSkillRef {
  id: string;
  name: string;
  access: SkillAccess;
}

/** An AI proposal a skill created (GET /api/ai/proposals/{id}); nothing was applied. */
export interface AskProposalRef {
  id: string;
  kind: AiProposalKind;
  status: AiProposalStatus;
  graph_link?: string | null;
}

/** M7: a WORK proposal a chat skill stored for review — a task plan (WAP, opened in the project's «AI план» review) or
 * a change-set of existing tasks (WCP, opened in the change review). Never a document AI proposal: never fetched from
 * /api/ai/proposals. `state` is as of the answer — the card re-reads the current one. Nothing was applied. */
export interface WorkProposalRef {
  kind: "task_plan" | "task_changes";
  id: string;
  project_key: string;
  state: string;
  /** Built by the server: /projects/KEY?proposal=WAP-… or /projects/KEY?changes=WCP-… */
  app_path: string;
  task_count: number;
  dependency_count: number;
  change_count: number;
  revised_from?: string | null;
  requires_confirmation: boolean;
}

/** Why the server consulted the external source (AskResponse.external.trigger). */
export type ExternalTrigger =
  | "no_local_passages"
  | "unmatched_entities"
  | "low_term_coverage"
  | "no_single_local_source"
  | "specific_terms_not_covered"
  | "external_scope_selected"
  | "explicit_request"
  // Adaptive RAG (docs/ADAPTIVE_RAG.md): the local-first evidence gate.
  | "evidence_gap"
  | "model_uncertain"
  | "decision_invalid";

/** What can honestly be said about the external source for one answer (never «it is not there»). */
export type ExternalOutcome = "found" | "no_match" | "insufficient_evidence" | "denied" | "source_unavailable";

/** How the external source (Confluence through MCP) took part in one answer. */
export interface ExternalRetrievalSummary {
  called: boolean;
  trigger: ExternalTrigger | string | null;
  candidates: number;
  fetched: number;
  cache_hits: number;
  mcp_calls: number;
  fragments: number;
  rejected: { page_id: string; version: string | number | null; reason: string }[];
  degraded: boolean;
  elapsed_ms: number;
  policy_version: string;
  /** Adaptive RAG (additive): outcome, MCP searches and whether the gate's focused queries were used. */
  outcome?: ExternalOutcome | null;
  searches?: number;
  focused?: boolean;
}

/** Adaptive RAG, query rewrite: the model's phrasings of a question asked in other words than the documents. */
export interface QueryRewriteSummary {
  mode: string;
  trigger: string | null;
  called: boolean;
  model_calls: number;
  repaired: boolean;
  error: string | null;
  queries: number;
  rejected: number;
  added_passages: number;
  elapsed_ms: number;
}

/** Adaptive RAG: how the answer decided whether to consult the external source (codes and counts only). */
export interface EvidenceGateSummary {
  policy: string;
  decision: "sufficient" | "need_external" | "uncertain" | "invalid" | "not_assessed";
  reason: string;
  external_called: boolean;
  model_calls: number;
  repaired: boolean;
  error: string | null;
  fallback: string | null;
  lexical: string | null;
  cards: number;
  evidence: number;
  missing: number;
  queries: number;
  queries_rejected: number;
  incomplete: boolean;
  /** What the server normalized in the model's reply (e.g. known_truncated): codes only, never content. */
  normalized?: string[];
  elapsed_ms: number;
}

export interface AskResponse {
  answer: string;
  mode: AiMode;
  confidence: Confidence;
  citations: Citation[];
  warnings: string[];
  excluded_sources: ExcludedSource[];
  scopes: ScopeStatus[];
  unmatched_terms: string[];
  /** Key of the evidence graph of this answer (GET /api/graph/query/{id}); expires after the retention period. */
  retrieval_trace_id?: string | null;
  index_generation?: string | null;
  instructions_version?: string | null;
  external?: ExternalRetrievalSummary | null;
  evidence_gate?: EvidenceGateSummary | null;
  /** Adaptive RAG: whether the model rephrased the question for the team search (codes and counts only). */
  query_rewrite?: QueryRewriteSummary | null;
  /** UI v2: the skill used (null for a plain question). */
  skill?: AskSkillRef | null;
  /** UI v2: the proposal a workflow skill created — show it as a card with a link. M5.7: also a drafts_propose step. */
  proposal?: AskProposalRef | null;
  /** M7: the work proposal a chat work skill stored (task plan or change-set); separate from `proposal`. */
  work_proposal?: WorkProposalRef | null;
  /** «Создать задачу» (design 2026-11-27): a task draft for a card; nothing was written. */
  task_draft?: TaskDraft | null;
  /** M5.7: authoritative structured observations the answer relies on (`[F1]` markers in `answer`). */
  system_facts?: SystemFact[];
  /** M5.7: the tool steps executed for this answer (what was checked and how it ended). */
  tool_steps?: ToolStepInfo[];
  /** M5.7: the text relies (partly) on the model's general knowledge — label it, it is not SKH evidence. */
  general_knowledge?: boolean;
  /** M5.7: send back as `history[i].context` of this turn so a follow-up keeps its referent. */
  conversation_context?: TurnFactContext[];
  /** Origin of the validated evidence (additive; absent from older servers). */
  provenance?: AnswerProvenance;
  /** M13 (only an M13 workflow skill, flag on): the typed result — verified facts, comparison, gaps, outline, scope. */
  workflow?: WorkflowResult | null;
}

// --- M13 «Ассистент 2.0»: typed workflow result (backend app/domain/workflow.py; docs/M13_AI_ASSISTANT.md) ---

export type WorkflowTask = "research" | "graph_analysis" | "knowledge_gaps" | "coauthor_outline";
export type WorkflowState =
  | "completed"
  | "completed_partial"
  | "insufficient_evidence"
  | "budget_exhausted"
  | "cancelled"
  | "stale_snapshot"
  | "tool_error"
  | "model_unavailable"
  | "sources_changed";
export type WorkflowStepState = "completed" | "partial" | "failed" | "skipped" | "cancelled";
/** `verified_fact` — a verbatim quote of an approved document; `unapproved_quote` — a verbatim quote of a draft /
 *  in_review / deprecated document the reader allowed: not approved knowledge (DEF-M13-001). */
export type EvidenceKind = "verified_fact" | "unapproved_quote" | "inference" | "unknown" | "not_checked" | "conflict";
export type GapCategory = "missing_in_visible_kb" | "ambiguous" | "conflicting" | "not_checked";

export interface WorkflowStepInfo {
  id: string;
  task: WorkflowTask;
  goal: string;
  depends_on: string[];
  state: WorkflowStepState;
  tool_calls: number;
  /** Names of the read-only tools the step used (no arguments). */
  tools?: string[];
  sources: number;
  duration_ms: number;
  note?: string | null;
  /** M14.1: why the step ran an extra read operation (codes only; absent in older answers). */
  reasons?: WorkflowStepReason[];
}

export type WorkflowStepReason =
  | "aspect_search"
  | "subject_expansion"
  | "evidence_lookup"
  | "entity_documents"
  | "direction_filter"
  | "excluded_sources"
  | "chain_walk"
  | "chain_extension";

export interface EvidenceItem {
  id: string;
  kind: EvidenceKind;
  step_id: string;
  statement: string;
  document_id?: string | null;
  title?: string | null;
  status?: string | null;
  /** Shown, never a measure of correctness. */
  importance?: string | null;
  revision?: string | null;
  section?: string | null;
  section_anchor?: string | null;
  quote?: string | null;
  premises: string[];
}

export interface ConflictItem {
  classification: "real" | "possible" | "insufficient_evidence";
  subject: string;
  predicate: string;
  evidence_ids: string[];
  explanation: string;
  resolution: string;
}

export interface GapItem {
  category: GapCategory;
  topic: string;
  explanation: string;
  document_id?: string | null;
  evidence_ids: string[];
}

export interface OutlineSection {
  heading: string;
  required: boolean;
  state: "evidenced" | "partial" | "missing";
  evidence_ids: string[];
  missing: string[];
}

export interface OutlineInfo {
  template_id: string;
  template_version: number;
  title: string;
  sections: OutlineSection[];
}

export interface WorkflowNextAction {
  kind: "open_document" | "open_proposal" | "ask_owner" | "add_source" | "check_external" | "run_skill";
  label: string;
  target?: string | null;
}

export interface WorkflowScope {
  checked: string;
  not_checked: string[];
  statuses: string[];
  generation?: string | null;
}

export interface WorkflowLink {
  source: string;
  target: string;
  relation: string;
  /** true only for a typed relation people declared; a WikiLink / related_ids is a reference, never a dependency. */
  declared: boolean;
  via: string[];
  /** flow (M14): an edge of a derived data flow. */
  direction: "in" | "out" | "path" | "flow";
  status?: string | null;
  evidence_id?: string | null;
  /* M14 (absent / default in answers without M14): the stored edge, its declaration and how far it is confirmed. */
  graph?: "document" | "entity";
  /** Present only for an M14 link; an M13 link has none and reads as before. */
  edge_id?: string | null;
  /** The predicate in Russian, e.g. «читает из». */
  label?: string | null;
  source_label?: string | null;
  target_label?: string | null;
  eligibility?: GraphEligibility | null;
  /** Documents that declare the link — only those the reader still sees. */
  declared_in?: string[];
  revisions?: string[];
  /** Which way the data goes, when the predicate carries data. */
  flow_from?: string | null;
  flow_to?: string | null;
  /** Number of the path a `path` link belongs to (`WorkflowPath.number`). */
  path?: number | null;
  /** M14.1: the path (`WorkflowPath.path_id`) this link is an edge of. */
  path_id?: string | null;
  /** M14: documents whose declarations gave the entity names shown (re-checked server-side; not rendered). */
  named_by?: string[];
}

/** M14.1: a found path as one object. Its edges are the links with this `path_id`, in walk order. `meaning`: a data flow,
 *  a dependency (depends_on — not a data flow) or only connectivity; never merged across graphs. A path that lost an edge
 *  during the answer is `complete: false` — its other edges are shown as standalone links. */
export interface WorkflowPath {
  path_id: string;
  number: number;
  graph: "document" | "entity";
  meaning: "data_flow" | "dependency" | "connected";
  asked_from: string;
  asked_to: string;
  reverse: boolean;
  nodes: string[];
  edge_ids: string[];
  traversal: ("out" | "in")[];
  eligibility: GraphEligibility;
  confirmed: boolean;
  complete: boolean;
  truncation: string[];
  /** How many shortest paths the search found (≥ shown). */
  found?: number | null;
  shown: number;
}

/** verified — declared in an approved document; declared_unapproved — only in a draft / in review; historical — in a
 *  deprecated document. */
export type GraphEligibility = "verified" | "declared_unapproved" | "historical";

/** M14: a data flow S → I → T the server derives from two declared links of one integration — not a link itself. */
export interface DerivedFlow {
  source: string;
  via: string;
  target: string;
  source_label?: string | null;
  via_label?: string | null;
  target_label?: string | null;
  edge_ids: string[];
  eligibility: GraphEligibility;
  derived: true;
  named_by?: string[];
}

export interface WorkflowTraceStep {
  code: string;
  state: string;
  duration_ms: number;
  tool_calls: number;
  tools?: string[];
  model_calls: number;
  sources: number;
  /** M14.1: reason codes of the step (absent in older answers). */
  reasons?: WorkflowStepReason[];
}

/** Redacted: ids, codes, counts and durations only. */
export interface WorkflowTrace {
  operation_id: string;
  skill_id: string;
  skill_version: string;
  instructions_sha?: string | null;
  plan_source: "model" | "default";
  plan_rejected?: string | null;
  generation?: string | null;
  steps: WorkflowTraceStep[];
  tool_calls: number;
  model_calls: number;
  duration_ms: number;
  tokens: string;
  limits: Record<string, number>;
}

/** M14.E1 (docs/m14/09 §3.2): a derived passport — «производное знание», never a verified citation. */
export interface SemanticProfileClaim {
  claim_id: string;
  aspect: string;
  text: string;
  modality: "asserted" | "conditional" | "negated" | "hypothesis" | "historical" | "unknown";
  source: {
    kind: "quote" | "edge" | "metadata";
    document_id: string | null;
    revision: string | null;
    section: string | null;
    edge_id: string | null;
    declared_in: string[];
    /** M14.1 SM-01: the analyst's «Актуальность» that limits the claim (outdated / needs_clarification) */
    actuality?: string | null;
  } | null;
  experimental: boolean;
}

export interface SemanticProfile {
  profile_id: string;
  kind: "system" | "domain";
  subject_ref: string;
  label: string;
  state: "usable" | "incomplete" | "stale" | "failed";
  algorithm: string;
  schema_version: number;
  artifact_revision: string;
  experimental: boolean;
  /** M14.1 SM-02: a domain profile is an aggregate of the scope's documents, not a description of the domain */
  aggregate?: boolean;
  derived: true;
  claims: SemanticProfileClaim[];
  gaps: string[];
  /** M14.1 SM-01, SM-06: the document's status and the analyst's «Актуальность» as the profile read them */
  manifest: {
    document_id: string;
    revision: string;
    status?: string | null;
    actuality?: string | null;
    assessed_revision?: string | null;
    actuality_version?: number | null;
  }[];
  projection?: string | null;
  statuses?: string[];
}

/** M14.1 ER-02: one sentence of the model-written text and what stands behind it. «model» is the answer review's
 * interpretation of the quotes, never a proof; a free claim kind never becomes a typed relation. */
export interface NarrativeSentence {
  index: number;
  text: string;
  /** M14.1 F-141-02: only a «claim» is judged; headings, table rows and questions are listed apart */
  kind?: "claim" | "heading" | "question" | "structure";
  verdict: "supported" | "partial" | "unsupported" | "contradicted" | "unchecked";
  checked_by: "server" | "model" | "none";
  /** verified evidence ids; `citation:<n>` is the answer's own verified citation [n] */
  evidence_ids: string[];
  support?: "any" | "all" | null;
  claim_kind?:
    | "purpose"
    | "source"
    | "target"
    | "attribute"
    | "composition"
    | "format"
    | "constraint"
    | "condition"
    | "integration"
    | "relation"
    | "state"
    | "change"
    | "frequency"
    | "other"
    | null;
  context?: "current" | "historical" | "planned" | "test" | "production" | "conditional" | "hypothesis" | null;
}

export interface NarrativeCheck {
  state: "checked" | "issues" | "unchecked";
  review: "not_needed" | "done" | "unavailable" | "failed" | "skipped";
  /** M14 final: the signs of risk that made the review run (adaptive mode); empty when it was skipped. */
  risks?: Array<"conflict" | "conditions" | "time" | "environment" | "number">;
  sentences: NarrativeSentence[];
}

export interface WorkflowResult {
  skill_id: string;
  skill_version: string;
  state: WorkflowState;
  steps: WorkflowStepInfo[];
  evidence: EvidenceItem[];
  claims: unknown[];
  conflicts: ConflictItem[];
  gaps: GapItem[];
  links: WorkflowLink[];
  /** M14: derived data flows (absent in answers without M14). */
  derived_flows?: DerivedFlow[];
  /** M14.1: the found paths, each a typed object (absent in older answers). */
  paths?: WorkflowPath[];
  /** M14: links / flows dropped because the reader lost a source during the answer. */
  dropped_links?: number;
  /** M14: links an exclusive document frame («только по X») left out — counted, not silently gone */
  out_of_scope_links?: number;
  /** M14.E1: derived semantic profiles of the subjects the question names (never citations). */
  profiles?: SemanticProfile[];
  /** M14.E1: profiles suppressed whole because an input became invisible during the answer. */
  suppressed_profiles?: number;
  outline?: OutlineInfo | null;
  next_actions: WorkflowNextAction[];
  scope?: WorkflowScope | null;
  dropped_evidence: number;
  /** M13.1 R4: verified quotes left out as not about the question (absent in answers before M13.1). */
  unfocused_evidence?: number;
  tool_calls: number;
  trace?: WorkflowTrace | null;
  /** M14.1 ER-02: the model's text checked against the quotes (M14 evidence answers only). */
  narrative?: NarrativeCheck | null;
}

// --- UI v2: assistant skills and conversation attachments (docs/ui-v2/specs/02_ASSISTANT.md §3–§5) ---

/** "read" — «чтение»; "draft" — «создаёт черновик» (never applies anything: a proposal or a draft for review). */
export type SkillAccess = "read" | "draft";

export interface SkillRequires {
  /** A chosen document (`context_document_ids[0]`) or a selection in one. */
  document: boolean;
  selection: boolean;
  attachment: boolean;
  /** «One of»: a chosen document / selection OR a question of at least 3 characters (API v0.4; absent = false). */
  document_or_question?: boolean;
  /** M7: a project chosen in the composer (`work_context.project_key`); absent = false. */
  project?: boolean;
}

/** GET /api/assistant/skills — the registry, with availability in the current AI mode. */
export interface AssistantSkill {
  id: string;
  name: string;
  description: string;
  access: SkillAccess;
  requires: SkillRequires;
  /** true: Enter with an empty question runs the skill. */
  prompt_optional: boolean;
  available: boolean;
  /** One Russian line when unavailable (e.g. «ИИ отключён»). */
  unavailable_reason: string | null;
  /** M7: a work skill (projects and tasks); absent = false. */
  work?: boolean;
  /** M13 (A5): the versioned contract of a workflow skill; absent / null for every other skill. */
  descriptor?: SkillDescriptor | null;
}

/** M13 (A5): what the server enforces for a workflow skill. Informational: it grants nothing. */
export interface SkillDescriptor {
  id: string;
  version: string;
  input_schema: Record<string, unknown>;
  output_schema: string;
  allowed_tasks: string[];
  allowed_tools: string[];
  budget: Record<string, number>;
  model_planning: boolean;
  evidence_policy: string;
  instructions_sha: string;
  feature_flag: string;
  writes: "none" | "draft_proposal_only";
}

export type AttachmentStatus = "ready" | "error";
export type AttachmentErrorCode = "unsupported_type" | "too_large" | "limit_reached" | "unreadable";

/** POST /api/assistant/attachments: HTTP 201 when `ready`, HTTP 200 with `status: "error"` when not accepted. */
export interface AssistantAttachment {
  id: string;
  conversation_id: string;
  /** Display name only (sanitized). */
  name: string;
  size: number;
  mime: string;
  status: AttachmentStatus;
  /** «3 листа», «12 страниц», «1 240 строк» (no-break space between digit groups). */
  summary: string | null;
  error_code: AttachmentErrorCode | null;
  /** null for an error result (nothing was stored). */
  expires_at: string | null;
}

// --- POST /api/assistant/ask/stream: NDJSON events, one JSON object per line ---

export type AskStreamStage = "retrieving" | "generating" | "validating";

/** `generating` carries the number of retrieved passages and the provider; absent when nothing was found.
 *  M5.7 tool loop: one `generating` per model round with `round` (1, 2, …); a new round starts a NEW preliminary
 *  text (discard earlier deltas). */
export interface AskStreamStatusEvent {
  type: "status";
  stage: AskStreamStage;
  passages?: number;
  provider?: AiMode;
  round?: number;
  /** Adaptive RAG: what `retrieving` is doing now — checking the team documents' completeness, searching Confluence. */
  step?: AskStreamRetrievalStep;
}

export type AskStreamRetrievalStep = "rewriting" | "assessing" | "external";

/** M5.7: the backend is about to execute an allowlisted tool the model asked for. */
export interface AskStreamToolCallEvent {
  type: "tool_call";
  call_id: string;
  round: number;
  tool: string;
  operation: string | null;
}

/** M5.7: the outcome of that call (no payload). */
export interface AskStreamToolResultEvent {
  type: "tool_result";
  call_id: string;
  step: ToolStepInfo;
}

/** PRELIMINARY model text: NOT validated, may contain raw markers like [C1]. Only streaming providers send it. */
export interface AskStreamDeltaEvent {
  type: "delta";
  text: string;
}

/** Terminal event: the validated answer, the same shape as the POST /api/assistant/ask response. */
export interface AskStreamFinalEvent {
  type: "final";
  response: AskResponse;
}

/** Terminal event: the generation failed; `message` is a safe Russian text, `status` the HTTP-equivalent code. */
export interface AskStreamErrorEvent {
  type: "error";
  code: string;
  message: string;
  status: number;
}

/** M13: the plan of a workflow, before its first step runs. */
export interface AskStreamWorkflowStartedEvent {
  type: "workflow_started";
  skill_id: string;
  steps: { id: string; task: WorkflowTask }[];
}

/** M13: a step started, finished or failed (no payloads). */
export interface AskStreamStepEvent {
  type: "step_started" | "step_completed" | "step_failed";
  step: { id: string; task: WorkflowTask; state?: WorkflowStepState };
}

/** M13: the server re-checked every candidate quote against the reader's current snapshot. */
export interface AskStreamEvidenceCheckedEvent {
  type: "evidence_checked";
  kept: number;
  dropped: number;
  stale: boolean;
}

export type AskStreamEvent =
  | AskStreamStatusEvent
  | AskStreamDeltaEvent
  | AskStreamFinalEvent
  | AskStreamErrorEvent
  | AskStreamToolCallEvent
  | AskStreamToolResultEvent
  | AskStreamWorkflowStartedEvent
  | AskStreamStepEvent
  | AskStreamEvidenceCheckedEvent;

/**
 * Where an integration points: `none` not configured · `local` built into this app (fixtures, demo) ·
 * `mock` a declared local test double · `real` a real server (NOT live-validated by this application).
 */
export type IntegrationTarget = "none" | "local" | "mock" | "real";
export type IntegrationAccess = "none" | "read" | "write" | "read_write";

export interface IntegrationStatus {
  name: string;
  title: string;
  kind: string;
  state: IntegrationState;
  capabilities: string[];
  human_readable_message: string;
  details: Record<string, string>;
  target: IntegrationTarget;
  access: IntegrationAccess;
  checked_at: string | null;
}

export interface IntegrationsResponse {
  items: IntegrationStatus[];
  checked_at: string;
}

/** State of the knowledge source synchronisation and of the derived search index. */
export interface SyncStatus {
  source: SourceType;
  state: SyncState;
  message: string;
  documents: number;
  issues: number;
  failed_paths: string[];
  last_attempt_at: string | null;
  last_success_at: string | null;
  source_version: string | null;
  branch: string | null;
  head_commit: string | null;
  indexed_documents: number;
  indexed_version: string | null;
  indexed_at: string | null;
  /** Monotonic number of the applied index generation. */
  generation?: number | string | null;
  last_sync?: LastSync | null;
  search_dictionary?: string | null;
  template_registry?: string | null;
}

/** What the last incremental sync (or full rebuild) changed; lists hold document IDs. */
export interface LastSync {
  generation: number | string;
  applied: boolean;
  added: string[] | number;
  updated: string[] | number;
  renamed: unknown[] | number;
  deleted: string[] | number;
  unchanged: number | unknown[];
  rejected: { path: string; code: string; document_id: string | null }[];
  checksum: string;
  elapsed_ms: number;
  full_rebuild: boolean;
  finished_at: string | null;
}

export interface SessionResponse {
  user: { user_id: string; display_name: string; roles: string[]; is_demo: boolean };
  auth_mode: string;
  demo_content: boolean;
  knowledge_backend: string; // "local" | "gitlab"
  features: {
    ai_mode: AiMode;
    ai_edit_suggestions: boolean;
    /** AI-assisted authoring of new documents (POST /api/authoring/ai-draft) is available. */
    ai_authoring: boolean;
    corporate_search: IntegrationState;
    gitlab_proposals: boolean;
    confluence_publish: boolean;
    /** M6 Work Management mode (details: GET /api/work/capabilities). Optional for older backends. */
    work_management?: WorkAccessMode;
    /** DEF-53 feature gates: false = the section is switched off on this stand (its API answers 503). */
    onboarding?: boolean;
    entity_graph?: boolean;
    relationship_discovery?: boolean;
    /** M12-G1 «Актуальность документов» (FRESHNESS_ENABLED); absent on older backends. */
    freshness?: boolean;
    /** M12-G2 «Влияние изменений» (absent on an older backend: treated as off). */
    impact_preview?: boolean;
    /** M12-G3 «Проверка качества»; false: the section is hidden and its routes answer 503. */
    quality_review?: boolean;
    /** M12-G5 «История решений» (docs/DECISION_HISTORY.md); absent from an older server: off. */
    decision_history?: boolean;
    /** M12-G4 merged table cells (```skh-table): rendered and editable; absent or false = off. */
    structured_tables?: boolean;
    /** M13 AI Assistant 2.0 workflow skills (M13_ORCHESTRATION_ENABLED); absent or false = off. */
    orchestration?: boolean;
    /** Voice dictation (docs/SPEECH_TO_TEXT.md); absent or `disabled` = no microphone in the composer. */
    speech_to_text?: SpeechToTextFeature;
  };
}

/**
 * `features.speech_to_text` (docs/SPEECH_TO_TEXT.md): the browser adapter the composer's microphone uses (STT_ADAPTER;
 * `disabled` = no microphone) and whether the browser may use its cloud recognition (STT_ALLOW_CLOUD).
 */
export interface SpeechToTextFeature {
  adapter: "disabled" | "web_speech" | "sber_browser";
  allow_cloud: boolean;
}

export interface DiffLine {
  kind: "context" | "add" | "remove" | "hunk";
  old_no: number | null;
  new_no: number | null;
  text: string;
}

export interface DiffResult {
  unified: string;
  lines: DiffLine[];
  additions: number;
  deletions: number;
  changed: boolean;
}

export interface ProposalEvent {
  at: string;
  actor: string;
  action: string;
  status: ProposalStatus | null;
  /** The shared operation (a proposal batch) the decision was part of; absent on older backends. */
  operation_id?: string | null;
}

export interface ProposalSummary {
  id: string;
  operation: ProposalOperation;
  document_id: string;
  document_title: string;
  source: SourceType;
  status: ProposalStatus;
  reason: string;
  origin: ProposalOrigin;
  author: string;
  created_at: string;
  updated_at: string;
  /** Empty for `create` proposals: a new file has no base revision. */
  base_revision: string;
  additions: number;
  deletions: number;
  error_count: number;
  warning_count: number;
  merge_request_url: string | null;
  merge_request_state: MergeRequestState | null;
  /** PRE-05 (M14): the base document is no longer visible to the reader — title, texts, reason and counts are
   * withheld (empty); only what the reader created stays, with one neutral warning. */
  withheld?: boolean;
  warnings?: string[];
  /** The proposal batch the draft belongs to (batch approval, ONE MR); absent on older backends. */
  proposal_batch_id?: string | null;
}

export interface PublicationState {
  state: "local_only" | "disabled" | "submitted";
  message: string;
  external_url: string | null;
}

/** What GitLab reported about the proposal's MR (never inferred locally). */
export interface MergeRequestInfo {
  iid: string | null;
  url: string | null;
  state: MergeRequestState | null;
  source_branch: string | null;
  target_branch: string | null;
  checked_at: string | null;
}

export interface SubmissionInfo {
  attempts: number;
  last_attempt_at: string | null;
  error_code: string | null;
  error_message: string | null;
  /** GitLab may have applied a write whose answer was lost; the next attempt inspects GitLab first. */
  uncertain: boolean;
}

export interface ProposalDetail extends ProposalSummary {
  document_path: string;
  current_revision: string | null;
  is_stale: boolean;
  base_content: string;
  proposed_content: string;
  validation: ValidationIssue[];
  diff: DiffResult;
  history: ProposalEvent[];
  review_comment: string | null;
  can_mark_ready: boolean;
  can_reject: boolean;
  can_submit: boolean;
  can_refresh_status: boolean;
  publication: PublicationState;
  source_document_state: SourceDocumentState;
  branch_name: string | null;
  merge_request: MergeRequestInfo | null;
  submission: SubmissionInfo;
  template_id: string | null;
  /** Template version the draft was created with (it is validated against this version). */
  template_version?: number | null;
  /** Current version of the same template in the registry. */
  template_current_version?: number | null;
  /** Optimistic-locking version for PUT /api/drafts/{id} (`expected_version`). */
  edit_version: number;
  can_edit: boolean;
  can_delete: boolean;
  /** Form view of a `create` proposal (frontmatter fields + Markdown body); null for updates. */
  new_document: NewDocumentView | null;
  /** The unified editor's form of an `update` proposal (docs/UNIFIED_DOCUMENT_EDITOR.md); null when unreadable or
   * from an older server. */
  document_fields?: NewDocumentView | null;
  /** Revision of the document in the knowledge base after the confirmed merge and sync — only with GitLab's proof
   * that it belongs to this MR (DEF-M12-001); null until then. */
  merged_revision: string | null;
  synced_at: string | null;
  /** The importance level of the proposed file; null — «Не определён». */
  importance?: DocumentImportance | null;
  /** A NEW document still needs a level before «Готово к ревью» / the GitLab submission (the server refuses it). */
  importance_required?: boolean;
}

export interface NewDocumentView {
  metadata: Record<string, unknown>;
  body: string;
}

export interface ProposalList {
  items: ProposalSummary[];
  total: number;
}

/** `POST /api/drafts`: either the whole file (the raw editor) or the unified editor's form (`fields` + `body`). */
export type DraftCreate = {
  document_id: string;
  base_revision: string;
  reason: string;
  origin?: ProposalOrigin;
  /** Idempotency: a repeated request with the same key returns the draft already created. */
  client_request_id?: string;
} & ({ proposed_content: string } | { fields: DocumentEditFields; body: string });

/**
 * The unified editor's fields of an EXISTING document (docs/UNIFIED_DOCUMENT_EDITOR.md). The server rewrites only the
 * keys that changed; the ID, type, status, path, template, relations, entities and unknown keys stay as they are.
 */
/**
 * The unified editor's fields the person CHANGED: a key that is not sent is not touched (the form shows some YAML values
 * only approximately); `summary` / `importance` null remove the key.
 */
export interface DocumentEditFields {
  title?: string;
  owner?: string;
  tags?: string[];
  related_ids?: string[];
  source_refs?: string[];
  summary?: string | null;
  importance?: DocumentImportance | null;
}

/** GET /api/documents/{id}/edit-view: the form of the reader's current revision. */
export interface DocumentEditStart extends NewDocumentView {
  document_id: string;
  revision: string;
  path: string;
}

/** POST /api/drafts/check-edit: the live check of the form (nothing stored). */
export interface DocumentEditCheckRequest {
  document_id: string;
  base_revision: string;
  /** A saved draft: the form applies to its stored text. */
  proposal_id: string | null;
  fields: DocumentEditFields;
  body: string;
  origin: ProposalOrigin;
}

export interface SuggestResponse {
  document_id: string;
  base_revision: string;
  proposed_content: string;
  mode: string;
  warnings: string[];
}

export interface CorporatePage {
  page_id: string;
  space: string;
  title: string;
  body: string;
  source_uri: string;
  version: string;
  updated_at: string | null;
  is_mock: boolean;
}

// --- authoring of new documents (backend/app/domain/proposals.py, api/authoring.py) ---

export interface DocumentTemplateInfo {
  id: string;
  title: string;
  description: string;
  doc_type: DocType;
  id_prefix: string;
  default_tags: string[];
  sections: string[];
  /** Markdown body skeleton WITHOUT the `# Title` heading. */
  skeleton: string;
  suggested_id: string;
  suggested_path: string;
  /** Current version of the template (1 for a template that never changed). */
  version?: number;
  /** false: not offered for new documents (e.g. external_import); returned only with includeHidden. */
  listed?: boolean;
  previous_versions?: number[];
}

export interface NewDocumentMetadata {
  /** Empty: the server allocates the next free ID of the template prefix, once, at creation (immutable after). */
  id: string;
  title: string;
  status: NewDocumentStatus;
  /** Empty: unknown owner, stored as `unassigned` (never invented). */
  owner: string;
  tags: string[];
  related_ids: string[];
  source_refs: string[];
  summary: string | null;
  /**
   * Catalogue section of a BLANK document (no template): an existing type only; empty → `guide` on creation, the
   * draft's own type on a save. A document of a template takes the template's type (leave it out).
   */
  type?: DocType | null;
  /**
   * The importance level the person chose; absent / null — «Не определён» (no `importance:` line is written). A NEW
   * document needs one before «Отправить на ревью»; saving a draft without it is allowed.
   */
  importance?: DocumentImportance | null;
}

/** POST /api/documents/{id}/importance — «Изменить важность»: a change proposal for ONLY the `importance` line. */
export interface ImportanceChangeRequest {
  /** null removes the line («Не определён»). */
  importance: DocumentImportance | null;
  reason: string;
  /** The revision the person saw; a stale one is answered with 409 `revision_conflict`. */
  base_revision: string;
}

export interface AuthoringCheckRequest {
  /** Null / absent: a blank document (no template, free Markdown). */
  template_id?: string | null;
  metadata: NewDocumentMetadata;
  body: string;
  path?: string | null;
  origin: ProposalOrigin;
  /** The draft being edited, so that it does not collide with itself. */
  exclude_proposal_id?: string | null;
  /** Template version of the draft being edited (an older draft is checked against its own version). */
  template_version?: number | null;
}

export interface AuthoringCheckResponse {
  /** The full Markdown file that would be proposed (generated YAML frontmatter + body). */
  content: string;
  path: string;
  validation: ValidationIssue[];
  /** Sanitized HTML; render only through <SafeHtml>. */
  preview_html: string;
  id_available: boolean;
  path_available: boolean;
  error_count: number;
  warning_count: number;
}

export interface AiDraftRequest {
  template_id: string;
  title: string;
  request: string;
  related_ids: string[];
}

export interface AuthoringReference {
  document_id: string;
  title: string;
  revision: string;
  status: DocStatus;
  source: SourceType;
  is_demo: boolean;
}

export interface AuthoringCitation {
  document_id: string;
  title: string;
  revision: string;
  status: DocStatus;
  section: string | null;
  quote: string;
}

/** A text suggestion only: not stored, never a proposal by itself. */
export interface AiDraftResponse {
  mode: AiMode;
  /** Markdown body including the `# title` heading. */
  body: string;
  references: AuthoringReference[];
  citations: AuthoringCitation[];
  unverified_claims: string[];
  warnings: string[];
  insufficient_data: boolean;
  suggested_related_ids: string[];
  access_scope: string;
}

export interface NewDocumentDraftCreate {
  /** Null / absent: a blank document — `SEM-DOC-NNN`, no `template` in the YAML; a template can be applied later. */
  template_id?: string | null;
  metadata: NewDocumentMetadata;
  body: string;
  path?: string | null;
  reason: string;
  origin: ProposalOrigin;
  /** Idempotency key (`^[A-Za-z0-9_-]{8,64}$`): a repeated request returns the draft already created. */
  client_request_id?: string;
}

/** PUT /api/drafts/{id} for a `create` draft. */
export interface NewDocumentDraftUpdate {
  expected_version: number;
  reason?: string;
  origin?: ProposalOrigin;
  metadata: NewDocumentMetadata;
  body: string;
  path?: string | null;
}

/** PUT /api/drafts/{id} for an `update` draft. */
export type ChangeDraftUpdate = {
  expected_version: number;
  reason?: string;
  origin?: ProposalOrigin;
} & ({ proposed_content: string } | { fields: DocumentEditFields; body: string });

// --- «Пустой документ» and «Применить шаблон» (api/authoring.py, api/template_apply.py) ---

/** GET /api/authoring/blank: what the server generates for a document without a template. */
export interface BlankDocumentInfo {
  id_prefix: string;
  /** Preview only: the ID is allocated once, at the first save. */
  suggested_id: string;
  suggested_path: string;
  /** The general section when the author does not choose one. */
  default_type: DocType;
}

export type TemplateSectionState = "matched" | "added" | "kept" | "optional_missing";

export interface TemplateSectionMapping {
  heading: string;
  template_heading: string | null;
  /** matched: an existing `##` section maps to the template; added: a skeleton of a missing required section;
   * kept: a section the template does not know (kept as is); optional_missing: optional, not added. */
  state: TemplateSectionState;
  required: boolean;
}

/** POST …/apply-template/preview: the result as a diff; nothing is stored. */
export interface TemplateApplyPreview {
  target: "draft" | "document";
  document_id: string;
  draft_id: string | null;
  /** Draft: confirm with this `edit_version`. */
  expected_version: number | null;
  /** Document: confirm with this revision (a change proposal is created on it). */
  base_revision: string | null;
  template_id: string;
  template_version: number;
  template_title: string;
  previous_template_id: string | null;
  previous_template_version: number | null;
  type_before: DocType | null;
  type_after: DocType;
  sections: TemplateSectionMapping[];
  content_before: string;
  content_after: string;
  diff: DiffResult;
  changed: boolean;
  validation: ValidationIssue[];
}

export interface DraftTemplateApply {
  template_id: string;
  template_version: number;
  expected_version: number;
}

export interface DocumentTemplateApply {
  template_id: string;
  template_version: number;
  base_revision: string;
  reason?: string | null;
}

// --- M5: publication of merged GitLab documents to Confluence (backend/app/domain/publications.py) ---

export type PublicationJobState =
  | "pending"
  | "validating"
  | "dry_run_ready"
  | "publishing"
  | "published"
  | "conflict"
  | "failed"
  | "result_unknown"
  | "superseded";
export type PublicationAction = "create" | "update" | "noop" | "conflict";
export type DocumentPublicationState =
  | "disabled"
  | "not_published"
  | "pending"
  | "validating"
  | "dry_run_ready"
  | "publishing"
  | "published"
  | "outdated"
  | "conflict"
  | "failed"
  | "result_unknown";
export type PublisherMode = "disabled" | "dry_run_only" | "write";
export type PublicationDiffKind = "new_page" | "page_update" | "manual_edit" | "none";

export interface PublicationTarget {
  space_key: string;
  parent_id: string;
  page_id: string | null;
  title: string;
  url: string | null;
}

export interface MergeEvidence {
  iid: string;
  url: string | null;
  merged_at: string | null;
}

/** Result of a dry-run (read requests only). */
export interface PublicationPlan {
  action: PublicationAction;
  revision: string;
  target: PublicationTarget;
  /** Exact Confluence storage XHTML that would be written — show as code, never render as HTML. */
  storage: string;
  /** Unified diff: current page → new body (or, for `manual_edit`, last published → current page). */
  diff: string;
  diff_kind: PublicationDiffKind;
  warnings: ValidationIssue[];
  /** Blocking problems. */
  problems: ValidationIssue[];
  remote_version: number | null;
  rendered_hash: string;
  merge_request: MergeEvidence | null;
  checked_at: string;
}

export interface PublicationEvent {
  at: string;
  actor: string;
  action: string;
  state: string | null;
  revision: string | null;
}

export interface PublicationJobSummary {
  id: string;
  document_id: string;
  document_path: string;
  revision: string;
  state: PublicationJobState;
  action: PublicationAction | null;
  proposal_id: string | null;
  created_at: string;
  updated_at: string;
  attempts: number;
  error_code: string | null;
  error_message: string | null;
  /** A write may have happened without a confirmed answer; the next step inspects Confluence first. */
  uncertain: boolean;
  page_id: string | null;
  version_after: number | null;
  published_at: string | null;
}

export interface PublicationJobDetail extends PublicationJobSummary {
  plan: PublicationPlan | null;
  history: PublicationEvent[];
  can_dry_run: boolean;
  can_publish: boolean;
  can_reconcile: boolean;
  publish_enabled: boolean;
  publish_disabled_reason: string | null;
}

export interface PublicationJobList {
  items: PublicationJobSummary[];
  total: number;
}

export interface PublicationMapping {
  page_id: string;
  space_key: string;
  parent_id: string;
  page_title: string;
  page_version: number;
  published_revision: string;
  last_published_at: string;
  url: string | null;
}

export interface PublisherInfo {
  mode: PublisherMode;
  target_kind: IntegrationTarget;
  space_key: string | null;
  parent_id: string | null;
  message: string;
}

export interface DocumentPublicationStatus {
  document_id: string;
  current_revision: string | null;
  state: DocumentPublicationState;
  message: string;
  publisher: PublisherInfo;
  mapping: PublicationMapping | null;
  latest_job: PublicationJobSummary | null;
  can_prepare: boolean;
}

// --- M5.6: knowledge graph (backend/app/api/graph.py) ---

export type GraphNodeKind =
  | "document"
  | "source_system"
  | "integration"
  | "semantic_entity"
  | "dataset"
  | "template"
  | "external_page"
  | "query_context"
  // M9 entity view only (`lib/entityGraph.ts`): systems, integrations, datasets and business entities reuse the kinds above
  | "attribute"
  | "constraint";
export type GraphSourceKind = "local_markdown" | "gitlab_approved" | "template_registry" | "confluence_mcp" | "query_trace";
export type GraphRelation =
  | "references"
  | "depends_on"
  | "consumes"
  | "produces"
  | "maps_to"
  | "derived_from"
  | "describes"
  | "constrains"
  | "supersedes"
  | "uses_template"
  | "retrieved_for"
  | "cited_in"
  // M9 entity predicates (entity view only)
  | "exposes"
  | "reads_from"
  | "writes_to"
  | "represents"
  | "has_attribute"
  | "applies_to";
/** Where an edge comes from; only `canonical_metadata` and `verified_registry` are confirmed knowledge. */
export type GraphOrigin = "canonical_metadata" | "verified_registry" | "external_discovery" | "query_trace" | "ai_suggestion";
export type GraphFeedback = "relevant" | "irrelevant" | "unsure" | "unrated";

export interface GraphNode {
  /** "doc:DEMO-INT-002" | "template:integration" | "ext:confluence:demo-wiki:200101:3" | "query:TRACE-…" */
  id: string;
  kind: GraphNodeKind;
  label: string;
  document_id: string | null;
  doc_type: string | null;
  /** A document status; for an external page the status the page declares ("unknown" when it declares none). */
  status: string | null;
  owner: string | null;
  source_kind: GraphSourceKind;
  revision: string | null;
  version: string | null;
  /** In-app path (/documents/…, /corporate/…), never an external URL. */
  url: string | null;
  synthetic: boolean;
  /** Temporary nodes (external pages, query context) disappear after this moment. */
  expires_at: string | null;
  degree: number;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  type: GraphRelation;
  origin: GraphOrigin;
  verified: boolean;
  /** "Why linked": the document that declares the edge, its field, file path and revision. */
  declared_in: string | null;
  field: string | null;
  path: string | null;
  revision: string | null;
  status: "active" | "dangling";
  expires_at: string | null;
  feedback: GraphFeedback | null;
  /** Every place that declares this edge: "related_ids", "body:12" (WikiLink on line 12), "relations.depends_on". */
  provenance?: string[];
}

export interface GraphLimits {
  overview_default: number;
  overview_max: number;
  neighbours_max: number;
  depth_max: number;
  path_depth_max: number;
}

export interface Subgraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  total_nodes: number;
  total_edges: number;
  /** Not every matching node is included (a limit or a page of neighbours). */
  partial: boolean;
  generation: string;
  /** Next page of neighbours (GET …/neighbors?cursor=); null when everything is loaded. */
  next_cursor: number | null;
  focus: string | null;
  limits: GraphLimits;
}

export interface GraphLegend {
  kinds: Record<string, string>;
  relations: Record<string, string>;
  origins: Record<string, string>;
  limits: GraphLimits;
}

export interface GraphPath {
  found: boolean;
  nodes: GraphNode[];
  edges: GraphEdge[];
  generation: string;
}

export interface GraphDiagnostics {
  generation: string;
  nodes: number;
  edges: number;
  edges_by_type: Record<string, number>;
  dangling: GraphEdge[];
  orphans: string[];
}

// --- M5.6: discovery memory (backend/app/api/discovery.py) ---

export type DiscoveryVerdict = "relevant" | "irrelevant" | "unsure";

export interface DiscoveryFeedbackResponse {
  recorded: boolean;
  note: string;
}

export interface DiscoveryPurgeResponse {
  removed_records: number;
  removed_cache_pages: number;
}

export interface DiscoveryMemoryStats {
  traces: number;
  links_by_feedback: Record<string, number>;
  invalidated_sources: number;
  retention_hours: number;
  stores_query_text: boolean;
  policy_version: string;
}

export interface ExternalSourceStats {
  requests: number;
  mcp_calls: number;
  cache_hits: number;
  cache_misses: number;
  timeouts: number;
  errors: number;
  rejected: number;
  revoked_or_deleted: number;
  evicted: number;
  cache_pages: number;
  cache_limit: number;
  cache_ttl_seconds: number;
  /** Circuit breaker of the external source: "closed" (normal), "open" (calls paused), "half_open". */
  breaker: string;
  max_concurrent_seen: number;
  concurrency_limit: number;
  latency_p50_ms: number | null;
  latency_p95_ms: number | null;
  limits: Record<string, number>;
}

export interface DiscoveryStats {
  discovery: DiscoveryMemoryStats | { enabled: false };
  external: ExternalSourceStats | { enabled: false };
}

// --- M5.6.3: Template Hub (backend/app/services/template_hub.py) ---

export type TemplateStatus = "draft" | "active" | "deprecated" | "archived";

export interface TemplateSummary {
  id: string;
  title: string;
  description: string;
  doc_type: DocType;
  category: string;
  owner: string;
  labels: string[];
  status: TemplateStatus | string;
  version: number;
  versions: number[];
  updated: string;
  listed: boolean;
  required_sections: number;
  optional_sections: number;
  /** Visible documents created with this template (any version). */
  documents: number;
  /** Template Studio: a file of the release or created in the studio (older backends omit it). */
  source?: "shipped" | "studio";
  /** An open, not yet activated draft (a new version or catalogue corrections). */
  has_draft?: boolean;
  /** A release shipped this version of a template edited in the studio; not current until someone activates it. */
  shipped_update?: number | null;
}

export interface TemplateSection {
  title: string;
  required: boolean;
  hint: string;
}

export interface TemplateVersionRow {
  version: number;
  status: string;
  active: boolean;
  first_seen: string;
  changes: string;
  breaking: boolean;
}

export interface TemplateUsage {
  document_id: string;
  title: string;
  status: DocStatus;
  template_version: number | null;
}

export interface TemplateDetail extends TemplateSummary {
  id_prefix: string;
  default_tags: string[];
  sections: TemplateSection[];
  required_metadata: string[];
  optional_metadata: string[];
  validation: string[];
  instructions: string;
  ai_guidance: string;
  example: string;
  /** Sanitized HTML of the synthetic example; render only through <SafeHtml>. */
  example_html: string;
  skeleton: string;
  changes: string;
  breaking: boolean;
  migration: string;
  history: TemplateVersionRow[];
  used_by: TemplateUsage[];
  /** "v<N>" → number of the reader's open drafts pinned to that version. */
  my_open_drafts: Record<string, number>;
}

export interface TemplateComparison {
  template_id: string;
  from_version: number;
  to_version: number;
  sections_added: string[];
  sections_removed: string[];
  became_required: string[];
  became_optional: string[];
  metadata_required_added: string[];
  metadata_required_removed: string[];
  validation_added: string[];
  validation_removed: string[];
  status_change: string | null;
  breaking: boolean;
  migration: string;
  changes: string;
  /** Template Studio (additive): every changed field of the spec, and the line diff of the template source. */
  fields_changed?: string[];
  source_diff?: DiffResult | null;
  /** The «стало» side is the open draft, not a version. */
  to_draft?: boolean;
}

// --- Template Studio (backend/app/services/template_studio.py, docs/TEMPLATE_HUB.md) ---

export interface TemplateSectionSpec {
  title: string;
  required: boolean;
  /** One line: the «Требует уточнения: …» placeholder of the section. */
  hint: string;
  /** Free Markdown after the hint (a table, a list); never a `#`/`##` heading. */
  content: string;
}

export type TemplateVersionStatus = "active" | "deprecated" | "archived";

/** What the editor edits: catalogue fields and the schema. */
export interface TemplateSpec {
  template_id: string;
  title: string;
  description: string;
  category: string;
  doc_type: string;
  id_prefix: string;
  owner: string;
  labels: string[];
  default_tags: string[];
  sections: TemplateSectionSpec[];
  required_metadata: string[];
  optional_metadata: string[];
  validation: string[];
  instructions: string;
  ai_guidance: string;
  example: string;
  changes: string;
  breaking: boolean;
  migration: string;
  status: TemplateVersionStatus;
}

/** A validation finding bound to a field: `title`, `id_prefix`, `sections.2.title`, `validation.0`, `source`… */
export interface StudioIssue {
  field: string;
  code: string;
  message: string;
  severity: "error" | "warning";
}

export interface StudioPermissions {
  view: boolean;
  create: boolean;
  edit: boolean;
  activate: boolean;
}

export interface StudioOptions {
  doc_types: string[];
  metadata_fields: string[];
  statuses: TemplateVersionStatus[];
  reserved_ids: string[];
  /** ID prefix → template id of the active templates (a new template needs a free prefix). */
  prefixes: Record<string, string>;
  template_id_pattern: string;
  id_prefix_pattern: string;
  max_sections: number;
  permissions: StudioPermissions;
  /** «Создать с помощью AI»: unavailable without a language model (mock) or with AI off (disabled). */
  ai: { available: boolean; mode: string; reason: string | null };
  defaults: TemplateSpec;
}

/** What «Активировать» would do with this spec. */
export type ActivationOutcome = "new_template" | "new_version" | "info_update" | "reactivate" | "no_change";

export interface StudioCheck {
  valid: boolean;
  issues: StudioIssue[];
  activation: ActivationOutcome;
  next_version: number;
  schema_changed: boolean;
  changed_fields: string[];
  /** The template file this spec stands for (the format of the shipped templates). */
  source: string;
  preview: {
    document_id: string;
    markdown: string;
    /** Sanitized HTML; render only through <SafeHtml>. */
    html: string;
    sections: TemplateSection[];
  };
}

export interface StudioVersion {
  version: number;
  status: string;
  current: boolean;
  source: "shipped" | "studio";
  first_seen: string;
  changes: string;
  breaking: boolean;
  activated_by: string | null;
  activated_at: string | null;
  /** Visible documents pinned to this version. */
  documents: number;
}

export interface StudioEvent {
  at: string;
  actor: string;
  action: string;
  version: number | null;
  revision: number;
  summary: string;
}

export interface StudioState {
  template_id: string;
  kind: "shipped" | "created" | "adopted";
  /** Name it as `expected_revision` in every write; a stale one is 409 `template_conflict`. */
  revision: number;
  current_version: number | null;
  current: TemplateSpec | null;
  draft: { spec: TemplateSpec; base_version: number | null; saved_by: string; saved_at: string; check: StudioCheck } | null;
  versions: StudioVersion[];
  events: StudioEvent[];
  shipped_version: number | null;
  shipped_update: number | null;
  updated_by: string | null;
  updated_at: string | null;
  ai_proposal_id: string | null;
}

export interface StudioSaveResult {
  state: StudioState;
  check: StudioCheck;
}

export interface StudioActivation {
  action: "info_updated" | "reactivated" | "activated";
  version: number;
  state: StudioState;
}

// --- M5.6.3: links of documents (backend/app/services/links.py) ---

/** How a link is declared: an inline WikiLink, a `related_ids` entry or a typed relation. */
export type LinkVia = "inline" | "related_ids" | "typed";

export interface LinkedDocument {
  document_id: string;
  title: string;
  status: DocStatus;
  type: DocType;
  importance?: DocumentImportance | null;
}

export interface OutgoingLink {
  target: LinkedDocument;
  relation: string;
  via: LinkVia[];
  labels: string[];
  lines: number[];
}

export interface Backlink {
  source: LinkedDocument;
  relation: string;
  via: LinkVia[];
  lines: number[];
  /** The linking line(s) of the source body (inline links only). */
  excerpts: string[];
}

export type UnresolvedReason = "missing" | "title_link" | "ambiguous_title" | "self";

export interface UnresolvedLink {
  raw_target: string;
  label: string;
  line: number;
  excerpt: string;
  reason: UnresolvedReason;
  /** Visible documents whose title/alias matches (repair chooser). */
  candidates: LinkedDocument[];
}

export interface DocumentLinks {
  document_id: string;
  generation: string;
  outgoing: OutgoingLink[];
  backlinks: Backlink[];
  unresolved: UnresolvedLink[];
}

export interface LinkSuggestion {
  document_id: string;
  title: string;
  status: DocStatus;
  type: DocType;
  matched: "id" | "title" | "alias";
  alias: string | null;
  /** What the editor inserts: `[[ID|Title]]`. */
  insert: string;
}

export interface LinkDiagnostic {
  document_id: string;
  problem: UnresolvedLink;
}

// --- M5.6.3: metadata without YAML, import (backend/app/services/metadata.py, api/metadata.py) ---

export interface DocumentTypeInfo {
  type: DocType;
  templates: string[];
  required_fields: string[];
  system_fields: string[];
  human_fields: string[];
}

export interface StagingItem {
  path: string;
  code: string;
  message: string;
  /** The backend can read it for a preview; otherwise paste the content. */
  readable: boolean;
}

/** system: set by the server · parsed: from the text · existing: from the file's YAML · suggested · missing. */
export type FieldOrigin = "system" | "parsed" | "existing" | "suggested" | "missing";

export interface MetadataField {
  field: string;
  value: unknown;
  origin: FieldOrigin;
  note: string;
  /** Document IDs / headings that support a suggestion. */
  evidence: string[];
}

export interface TemplateSuggestion {
  template_id: string;
  version: number;
  title: string;
  score: number;
  reasons: string[];
}

export type ImportState = "ready" | "needs_metadata_review" | "invalid_metadata" | "conflict";

export interface ImportPreviewRequest {
  content?: string;
  /** A staged file of the knowledge root. */
  path?: string;
  filename?: string;
}

export interface ImportPreview {
  state: ImportState;
  has_frontmatter: boolean;
  /** Kept from valid YAML, or the ID the backend would allocate. */
  document_id: string;
  title: string;
  fields: MetadataField[];
  missing: string[];
  templates: TemplateSuggestion[];
  issues: ValidationIssue[];
  body: string;
  /** Sanitized HTML; render only through <SafeHtml>. */
  preview_html: string;
  /** The original text (for the create call). */
  content: string;
  source_path: string | null;
  keeps_original_metadata: boolean;
}

export interface ImportCreateRequest {
  content: string;
  keep_original_metadata: boolean;
  template_id?: string | null;
  metadata?: NewDocumentMetadata | null;
  reason: string;
  client_request_id?: string;
}

// --- M5.6.3: AI-first workflows (backend/app/services/ai_workflows.py) ---

export type AiProposalKind =
  | "draft_from_prompt"
  | "suggest_metadata"
  | "improve_section"
  | "summarize"
  | "explain"
  | "check_completeness"
  | "find_related"
  | "explain_relation"
  | "impact_analysis"
  | "draft_template";
export type AiProposalStatus = "suggested" | "applied" | "partially_applied" | "rejected" | "invalidated" | "answered";
export type AiItemKind = "metadata" | "section" | "link" | "template" | "draft" | "task" | "note";

export interface AiEvidence {
  document_id: string;
  title: string;
  revision: string;
  status: string;
  quote: string;
  reason: string;
}

export interface AiProposalItem {
  id: string;
  kind: AiItemKind;
  field: string | null;
  section: string | null;
  target_id: string | null;
  current: unknown;
  proposed: unknown;
  reason: string;
  evidence: AiEvidence[];
  /** false: information or a plan item, never applied. */
  applicable: boolean;
}

export interface AiProposalBase {
  draft_id: string | null;
  edit_version: number | null;
  document_id: string | null;
  revision: string | null;
  template_id: string | null;
  template_version: number | null;
  index_generation: string;
  /** M13-A3: revisions of the source documents a coauthor proposal was built on (empty otherwise). */
  evidence_revisions?: Record<string, string>;
}

export interface AiProposal {
  id: string;
  kind: AiProposalKind;
  status: AiProposalStatus;
  created_at: string;
  decided_at: string | null;
  mode: string;
  base: AiProposalBase;
  summary: string;
  items: AiProposalItem[];
  warnings: string[];
  insufficient: boolean;
  /** In-app link to the Local Graph of the explained documents. */
  graph_link: string | null;
  applied_items: string[];
  /** The draft the accepted items went into (the same draft, a new update draft or a new document draft). */
  result_draft_id: string | null;
  /** draft_template: the template created when the person saved the (edited) proposal in the editor. */
  result_template_id?: string | null;
}

export interface AiProposalRequest {
  kind: AiProposalKind;
  draft_id?: string;
  document_id?: string;
  target_id?: string;
  section?: string;
  selection?: string;
  prompt?: string;
  title?: string;
  template_id?: string;
  goal?: string;
  /** draft_from_prompt: approved documents the draft should rely on (M13-A3). */
  related_ids?: string[];
}

// --- M6: native Work Management (docs/WORK_MANAGEMENT.md, docs/API_CONTRACTS.md «v0.7») ---------------------------
// Dates are project-local `YYYY-MM-DD`; a scheduled task occupies [start_date, end_exclusive). Show `last_day`
// (the last occupied working day), never `end_exclusive`, as «по …». A milestone is a point: start == end.

export type WorkAccessMode = "local_operator" | "read_only" | "shared_login" | "membership" | "disabled";
export type TaskStatus = "todo" | "in_progress" | "review" | "done";
export type TaskPriority = "low" | "medium" | "high" | "critical";
export type ProjectStatus = "active" | "on_hold" | "completed" | "archived";
export type ProjectRole = "admin" | "member" | "viewer";
export type ScheduleMode = "only_this_task" | "shift_successors" | "resolve_violations";
export type TaskSort = "key" | "title" | "status" | "priority" | "start_date" | "due_date" | "updated_at" | "sort_order";

export interface WorkCalendar {
  id: string; // "mon_fri_v1"
  kind: "mon_fri";
  workdays: number[]; // ISO weekday numbers, 1 = Monday
  holidays: string[]; // P0: always empty
  timezone: string;
  interval: "[start_date, end_exclusive)";
}

export interface WorkCapabilities {
  enabled: boolean;
  mode: WorkAccessMode;
  /** e.g. «Локальная демонстрация — один оператор» — show it; never present the demo as a team. */
  label: string;
  can_write: boolean;
  can_view_audit: boolean;
  read_only_reason: string | null;
  /** Always false until a real identity provider + ProjectMember RBAC are integrated. */
  team_ready: boolean;
  identity: { user_id: string; display_name: string; kind: "local_operator" | "member" | "anonymous" };
  calendar: WorkCalendar;
  statuses: TaskStatus[];
  priorities: TaskPriority[];
  project_statuses: ProjectStatus[];
  schedule_modes: ScheduleMode[];
  link_relations: string[];
  limits: {
    max_depth: number;
    title_max: number;
    description_max: number;
    page_max: number;
    preview_changes_max: number;
    preview_dependencies_max: number;
    max_tasks_per_project: number;
    preview_ttl_seconds: number;
  };
  /** Feature flags the later stages switch on (document links, AI proposals); CPM stays off (no fake path). */
  features: { critical_path: boolean; comments: boolean; document_links: boolean; ai_proposals: boolean; lag: boolean };
}

/** «Создать задачу» (design 2026-11-27 §5.3): where a draft value came from. */
export type TaskDraftField = "project" | "title" | "description" | "priority" | "assignee" | "due_date" | "start_date" | "end_date";
export type TaskDraftOrigin = "request" | "assistant" | "composer" | "default";

export interface TaskDraftIssue {
  field: TaskDraftField | null;
  code: string;
  message: string;
}

export interface TaskDraftDocument {
  document_id: string;
  title: string;
  revision: string;
}

/** ONE task's fields from the person's phrase; the person creates the task from the card (regular task API). */
export interface TaskDraft {
  project_key: string | null;
  title: string;
  description: string;
  priority: TaskPriority;
  assignee_id: string | null;
  /** A name from the phrase that matched no selectable assignee. */
  assignee_hint: string | null;
  due_date: string | null;
  start_date: string | null;
  /** The last day, inclusive (the card sends `end_exclusive`). */
  end_date: string | null;
  origin: Partial<Record<TaskDraftField, TaskDraftOrigin>>;
  missing: ("project" | "title")[];
  issues: TaskDraftIssue[];
  documents: TaskDraftDocument[];
  auto_started: boolean;
  client_request_id: string;
}

export interface AssigneeRef {
  id: string;
  display_name: string;
  /** fixture = a person of the synthetic demo team, NOT an account; member = a project member of a real identity provider. */
  kind: "operator" | "fixture" | "member" | "unknown";
  /** The role in the synthetic demo team («Аналитик», «Разработчик», …): descriptive only, grants nothing. */
  role?: string | null;
}

export interface MilestoneRef {
  task_id: string;
  key: string;
  title: string;
  date: string;
}

export interface ProjectStats {
  total: number;
  by_status: Record<TaskStatus, number>;
  open: number;
  blocked: number;
  overdue: number;
  milestones: number;
  unscheduled: number;
  next_milestone: MilestoneRef | null;
}

export interface WorkProject {
  id: string;
  key: string;
  title: string;
  description: string;
  status: ProjectStatus;
  timezone: string;
  calendar: string;
  start_date: string | null;
  target_date: string | null;
  is_demo: boolean;
  /** Row version for PATCH (`expected_version`). */
  version: number;
  /** Monotonic data revision of the project's plan: every task/dependency/schedule change increments it. */
  plan_revision: number;
  created_by: string;
  created_at: string;
  updated_by: string;
  updated_at: string;
  archived_at: string | null;
  stats: ProjectStats | null;
  /** local_operator | read_only | admin | member | viewer | none */
  my_role: string;
}

export interface WorkProjectList {
  items: WorkProject[];
  total: number;
}

export interface ProjectCreate {
  key: string; // ^[A-Z][A-Z0-9]{1,9}$, immutable
  title: string;
  description?: string;
  status?: ProjectStatus;
  timezone?: string; // IANA; default from the server
  start_date?: string | null;
  target_date?: string | null;
  client_request_id?: string; // idempotency, 8–80 chars [A-Za-z0-9._:-]
}

export interface ProjectUpdate {
  expected_version: number;
  title?: string;
  description?: string;
  status?: ProjectStatus;
  timezone?: string;
  start_date?: string | null;
  target_date?: string | null;
}

export interface ProjectMembers {
  project_id: string;
  mode: string;
  members: { user_id: string; display_name: string; role: ProjectRole; active: boolean }[];
  note: string;
}

export interface WorkTask {
  id: string;
  project_id: string;
  key: string; // e.g. "ARIS-12" — also accepted in every /api/tasks/{task_id} path
  number: number;
  parent_task_id: string | null;
  depth: number; // 1..4
  title: string;
  description: string; // Markdown (render with the existing sanitizing renderer)
  status: TaskStatus;
  priority: TaskPriority;
  assignee_id: string | null;
  assignee: AssigneeRef | null;
  reporter_id: string | null;
  estimate_workdays: number | null;
  start_date: string | null;
  end_exclusive: string | null;
  /** Last occupied working day (inclusive) — what the UI shows; null for milestones and unscheduled tasks. */
  last_day: string | null;
  duration_workdays: number | null;
  /** Inclusive deadline, independent of the planned interval. */
  due_date: string | null;
  is_milestone: boolean;
  date_locked: boolean;
  scheduled: boolean;
  sort_order: number;
  is_demo: boolean;
  version: number;
  created_by: string;
  created_at: string;
  updated_by: string;
  updated_at: string;
  archived_at: string | null;
  /** Unfinished FS predecessors (computed; there is no «blocked» status). */
  blocked_by: string[];
  is_blocked: boolean;
  overdue: boolean;
  late: boolean;
  child_count: number;
  /** Active links to documents THIS reader can see now; null when the knowledge source cannot be read right now. */
  link_count: number | null;
  /** The canonical ids of those documents (the document filter); null when they cannot be checked. */
  document_ids: string[] | null;
}

export interface WorkTaskPage {
  project_id: string;
  plan_revision: number;
  items: WorkTask[];
  total: number;
  limit: number;
  offset: number;
  today: string;
}

export interface WorkTaskQuery {
  status?: TaskStatus[];
  priority?: TaskPriority[];
  /** an assignee id or "none" */
  assignee?: string;
  /** a task id or "root" */
  parent?: string;
  q?: string;
  milestone?: boolean;
  scheduled?: boolean;
  overdue?: boolean;
  blocked?: boolean;
  include_archived?: boolean;
  /** a linked document the reader can see (a hidden one matches nothing) */
  document?: string;
  sort?: TaskSort;
  order?: "asc" | "desc";
  limit?: number;
  offset?: number;
}

/** Schedule input: both dates, or start_date + duration_workdays (0 for a milestone), or nothing (unscheduled). */
export interface TaskCreate {
  title: string;
  description?: string;
  parent_task_id?: string | null;
  status?: TaskStatus;
  priority?: TaskPriority;
  assignee_id?: string | null;
  estimate_workdays?: number | null;
  start_date?: string | null;
  end_exclusive?: string | null;
  duration_workdays?: number | null;
  due_date?: string | null;
  is_milestone?: boolean;
  date_locked?: boolean;
  sort_order?: number;
  expected_plan_revision?: number;
  client_request_id?: string;
}

/** PATCH: only the given fields change; `null` clears a nullable field; start_date + end_exclusive = null unschedules. */
export interface TaskUpdate {
  expected_version: number;
  title?: string;
  description?: string;
  parent_task_id?: string | null;
  status?: TaskStatus;
  priority?: TaskPriority;
  assignee_id?: string | null;
  estimate_workdays?: number | null;
  start_date?: string | null;
  end_exclusive?: string | null;
  duration_workdays?: number;
  due_date?: string | null;
  is_milestone?: boolean;
  date_locked?: boolean;
  sort_order?: number;
}

export interface TaskArchiveResult {
  archived: WorkTask[];
  removed_dependency_ids: string[];
  plan_revision: number;
}

export interface WorkDependency {
  id: string;
  project_id: string;
  predecessor_id: string;
  successor_id: string;
  kind: "FS";
  lag_workdays: number;
  created_by: string;
  created_at: string;
  /** FS satisfied by the stored dates; null when an end is unscheduled. */
  satisfied: boolean | null;
}

export interface TaskBrief {
  id: string;
  key: string;
  title: string;
  status: TaskStatus;
  start_date: string | null;
  end_exclusive: string | null;
  is_milestone: boolean;
}

export interface TaskDependencies {
  task_id: string;
  plan_revision: number;
  predecessors: { dependency: WorkDependency; task: TaskBrief }[];
  successors: { dependency: WorkDependency; task: TaskBrief }[];
}

export interface DependencyCreate {
  /** exactly one of the two; the path task is the other end */
  predecessor_task_id?: string;
  successor_task_id?: string;
  kind?: "FS";
  lag_workdays?: 0;
  expected_plan_revision?: number;
}

export interface ScheduleViolation {
  dependency_id: string;
  predecessor_id: string;
  successor_id: string;
  earliest_start: string;
  actual_start: string;
}

export interface WorkGantt {
  project_id: string;
  project_key: string;
  plan_revision: number;
  snapshot_at: string;
  today: string;
  calendar: WorkCalendar;
  /** Tree order: parents before children, siblings by sort_order. */
  tasks: WorkTask[];
  dependencies: WorkDependency[];
  unscheduled_task_ids: string[];
  violations: ScheduleViolation[];
  range_start: string | null;
  range_end_exclusive: string | null;
  /** P1 (CPM): always null now — never draw a critical path. */
  critical_path: string[] | null;
  features: { critical_path: boolean; dependency_kinds: string[]; lag: boolean };
}

export interface TaskDateChange {
  task_id: string;
  start_date: string;
  /** exactly one of end_exclusive / duration_workdays */
  end_exclusive?: string;
  duration_workdays?: number;
}

export interface SchedulePreviewRequest {
  mode?: ScheduleMode; // default shift_successors
  changes?: TaskDateChange[];
  add_dependencies?: { predecessor_task_id: string; successor_task_id: string; kind?: "FS"; lag_workdays?: 0 }[];
  base_plan_revision?: number;
}

export interface ScheduleInterval {
  start_date: string | null;
  end_exclusive: string | null;
  last_day: string | null;
  duration_workdays: number | null;
}

export interface ScheduleOperation {
  task_id: string;
  key: string;
  title: string;
  change: "requested" | "shifted";
  before: ScheduleInterval;
  after: ScheduleInterval;
  shift_workdays: number;
  reason: "requested" | "fs_predecessor";
  because_of: string[];
  version: number;
}

export interface ScheduleConflict {
  /** task_locked | locked_successor | successor_violation | requested_violates_predecessor | out_of_range */
  code: string;
  task_id: string;
  key: string;
  related_task_ids: string[];
  message: string;
}

export interface ScheduleWarning {
  code: "due_date_exceeded" | string;
  task_id: string;
  key: string;
  due_date: string | null;
  last_day: string | null;
  message: string;
}

export interface SchedulePreview {
  preview_id: string;
  project_id: string;
  mode: ScheduleMode;
  base_plan_revision: number;
  calendar: string;
  input_hash: string;
  operations: ScheduleOperation[];
  added_dependencies: { predecessor_task_id: string; successor_task_id: string; kind: "FS"; lag_workdays: number }[];
  conflicts: ScheduleConflict[];
  warnings: ScheduleWarning[];
  blocked_tasks: { task_id: string; key: string; reason: "unscheduled" | "predecessor_unscheduled"; related_task_ids: string[]; message: string }[];
  unchanged: string[];
  /** false when there are conflicts — keep «Применить» disabled */
  can_apply: boolean;
  critical_path: string[] | null;
  created_at: string;
  expires_at: string;
}

export interface ScheduleApplyRequest {
  preview_id: string;
  expected_plan_revision: number; // = preview.base_plan_revision
  client_request_id: string; // idempotency key: reuse it on a retry of the SAME confirmation
  accept_warnings?: boolean; // required when preview.warnings is not empty
}

export interface ScheduleApplyResult {
  preview_id: string;
  project_id: string;
  applied: boolean;
  plan_revision: number;
  changed_tasks: WorkTask[];
  added_dependencies: WorkDependency[];
  correlation_id: string;
  replayed: boolean;
}

export interface WorkActivityEvent {
  seq: number;
  id: string;
  at: string;
  actor_id: string;
  actor_display: string;
  /** project_created | project_updated | task_created | task_updated | task_archived | task_restored |
   *  dependency_added | dependency_removed | schedule_applied */
  operation: string;
  entity_type: string;
  entity_id: string;
  project_id: string;
  task_id: string | null;
  task_key: string | null;
  correlation_id: string | null;
  /** {field: {before, after}}; a description change is only {changed: true} */
  changes: Record<string, unknown>;
}

export interface WorkActivityPage {
  items: WorkActivityEvent[];
  next_before_seq: number | null;
}

// --- M6 Step 4: task ↔ document links (docs/WORK_MANAGEMENT.md §10) ------------------------------------------------

export type LinkRelation = "implements" | "requires" | "documents" | "verifies" | "blocks";

/**
 * current — the revision seen when linking (or acknowledged later); revision_changed — the document changed after
 * linking; revision_unknown — no revision was recorded; unavailable — deleted, renamed away or no access (on purpose
 * indistinguishable, no details); unverified — the knowledge source cannot be read right now.
 */
export type LinkState = "current" | "revision_changed" | "revision_unknown" | "unavailable" | "unverified";

/** The document as the reader's CURRENT knowledge snapshot shows it (never copied into the work database). */
export interface LinkedDocumentRef {
  document_id: string;
  title: string;
  type: string;
  status: DocStatus;
  version: string | null;
  revision: string;
  is_demo: boolean;
  app_path: string;
}

export interface TaskLink {
  id: string;
  task_id: string;
  relation: LinkRelation;
  source_system: "skh";
  state: LinkState;
  /** Only when the reader can see the document now. */
  document: LinkedDocumentRef | null;
  revision_at_link: string | null;
  deprecated: boolean;
  approved: boolean;
  created_by: string;
  created_at: string;
}

export interface TaskLinks {
  task_id: string;
  task_key: string;
  knowledge_available: boolean;
  generation: string | null;
  items: TaskLink[];
}

export interface TaskLinkCreate {
  document_id: string;
  relation?: LinkRelation;
  client_request_id?: string;
}

export interface DocumentTaskRef {
  link_id: string;
  relation: LinkRelation;
  state: LinkState;
  revision_at_link: string | null;
  task_id: string;
  task_key: string;
  title: string;
  status: TaskStatus;
  project_id: string;
  project_key: string;
  project_title: string;
  app_path: string;
}

export interface DocumentTasks {
  document_id: string;
  revision: string;
  items: DocumentTaskRef[];
  total: number;
}

export interface ProjectDocumentRef {
  document: LinkedDocumentRef;
  task_count: number;
  changed_count: number;
}

export interface ProjectDocuments {
  project_id: string;
  knowledge_available: boolean;
  items: ProjectDocumentRef[];
}

// --- M6 Step 5: «AI план» — typed task-plan proposals (docs/WORK_MANAGEMENT.md §11) ---------------------------------

export interface WorkPlanCreate {
  project_id: string;
  request: string;
  document_ids?: string[];
  start_date?: string | null;
  parent_task_id?: string | null;
}

export interface ProposalSourceRef {
  /** null when the reader cannot see the document now (nothing about it is shown). */
  document_id: string | null;
  revision: string | null;
  /** Kept only when the server found it verbatim in the document. */
  quote: string | null;
  verified: boolean;
  title: string | null;
  status: string | null;
  state: LinkState;
}

export interface ProposalIssue {
  code: string;
  message: string;
  local_id: string | null;
  severity: "info" | "warning";
}

export interface ProposedTask {
  local_id: string;
  title: string;
  description: string;
  priority: TaskPriority;
  /** null: no estimate — the task stays without dates. */
  estimate_workdays: number | null;
  is_milestone: boolean;
  parent_local_id: string | null;
  assignee_id: string | null;
  sources: ProposalSourceRef[];
  duplicate_of: string | null;
  /** Computed by the server from the chosen start and the FS dependencies (Mon–Fri). */
  start_date: string | null;
  end_exclusive: string | null;
  last_day: string | null;
  included: boolean;
  /** Design 2026-11-27: a due date the person named in the request (never moves the Gantt). */
  due_date?: string | null;
  /** Dates the person named: the task is pinned to them (fixed_end = its last working day). */
  fixed_start?: string | null;
  fixed_end?: string | null;
}

export interface WorkProposal {
  id: string;
  project_id: string;
  project_key: string;
  kind: "task_plan";
  schema_version: string;
  status: "suggested" | "applied" | "rejected";
  state: "ready" | "stale" | "applied" | "rejected";
  stale_reasons: string[];
  provider: string;
  request: string;
  goal: string;
  start_date: string | null;
  parent_task_id: string | null;
  parent_task_key: string | null;
  base_plan_revision: number;
  current_plan_revision: number;
  created_at: string;
  expires_at: string;
  decided_at: string | null;
  tasks: ProposedTask[];
  dependencies: { predecessor: string; successor: string; kind: "FS" }[];
  sources: ProposalSourceRef[];
  assumptions: string[];
  issues: ProposalIssue[];
  can_apply: boolean;
  applied_task_keys: string[];
  /** M7: the proposal this one refines (that one is unchanged). */
  revised_from?: string | null;
  /** The plan start the person named in the request (prefills «Плановое начало»). */
  suggested_start?: string | null;
}

export interface ProposalTaskEdit {
  local_id: string;
  include?: boolean;
  title?: string;
  description?: string;
  priority?: TaskPriority;
  estimate_workdays?: number;
  assignee_id?: string | null;
  /** Design 2026-11-27: the due date (null clears it). */
  due_date?: string | null;
  /** Drop the dates named in the request: the task is scheduled like any other. */
  unpin_dates?: boolean;
}

export interface WorkProposalEdits {
  tasks?: ProposalTaskEdit[];
  excluded_dependencies?: { predecessor: string; successor: string }[];
  start_date?: string | null;
}

export interface WorkProposalApply extends WorkProposalEdits {
  expected_plan_revision: number;
  client_request_id: string;
}

export interface WorkProposalApplyResult {
  proposal_id: string;
  project_id: string;
  applied: boolean;
  plan_revision: number;
  created_tasks: WorkTask[];
  created_dependencies: number;
  created_links: number;
  replayed: boolean;
}

// --- M7: change-sets of EXISTING tasks (WCP, docs/WORK_CHAT_SKILLS.md) -----------------------------------------------

export type ChangeField = "title" | "description" | "status" | "priority" | "due_date";

/** One field-level operation: `before` is what the SERVER read when the proposal was made, `current` what is there now,
 * `after` the proposed value. `reason` is the model's note — unverified. */
export interface TaskChange {
  operation_id: string;
  task_id: string | null;
  task_key: string;
  task_title: string | null;
  field: ChangeField;
  field_label: string;
  before: string | null;
  after: string | null;
  current: string | null;
  expected_version: number;
  current_version: number | null;
  reason: string;
  included: boolean;
  state: "ok" | "no_op" | "task_changed" | "task_archived" | "task_unavailable";
}

export interface WorkChangeProposal {
  id: string;
  project_id: string;
  project_key: string;
  kind: "task_changes";
  schema_version: string;
  status: "suggested" | "applied" | "rejected";
  state: "ready" | "stale" | "applied" | "rejected";
  stale_reasons: string[];
  provider: string;
  request: string;
  goal: string;
  base_plan_revision: number;
  current_plan_revision: number;
  created_at: string;
  expires_at: string;
  decided_at: string | null;
  changes: TaskChange[];
  issues: ProposalIssue[];
  assumptions: string[];
  sources: ProposalSourceRef[];
  can_apply: boolean;
  applied_operation_ids: string[];
  applied_task_keys: string[];
  revised_from?: string | null;
}

export interface WorkChangeApply {
  operation_ids: string[];
  expected_plan_revision: number;
  client_request_id: string;
}

export interface WorkChangeApplyResult {
  proposal_id: string;
  project_id: string;
  applied: boolean;
  plan_revision: number;
  applied_operations: number;
  updated_tasks: WorkTask[];
  replayed: boolean;
}

// --- M8 knowledge onboarding (docs/KNOWLEDGE_ONBOARDING.md) -----------------------------------------------------
export type OnboardingBatchState = "uploaded" | "parsed" | "review" | "confirmed" | "partially_confirmed" | "rejected" | "expired";
export type OnboardingParseStatus = "pending" | "parsed" | "invalid" | "unsupported" | "duplicate" | "conflict";
export type OnboardingItemStatus = OnboardingParseStatus | "reviewed" | "skipped" | "draft_created" | "draft_failed";
export type OnboardingOperation = "create" | "update" | "skip";
export type OnboardingFieldOrigin = "frontmatter" | "parser" | "heuristic" | "model" | "user" | "system";
export type OnboardingAiState = "none" | "done" | "failed" | "unavailable" | "skipped";

export interface OnboardingEvidence {
  file: string;
  line: number | null;
  snippet: string;
  document_id: string | null;
}

export interface OnboardingField {
  field: string;
  value: unknown;
  origin: OnboardingFieldOrigin;
  confidence: number | null;
  evidence: OnboardingEvidence[];
  needs_review: boolean;
  note: string;
}

export interface OnboardingLink {
  link_id: string;
  link_kind: "wikilink" | "related_id" | "mention" | "similar";
  target_document_id: string;
  target_title: string | null;
  target_item_id: string | null;
  resolve_state: "resolved" | "in_batch" | "missing" | "ambiguous";
  evidence: OnboardingEvidence;
  selected_by_user: boolean;
  status: "candidate";
  bound_to_entity_graph: false;
}

export interface OnboardingDiagnostic {
  severity: "error" | "warning" | "info";
  code: string;
  message: string;
  field: string | null;
}

export interface OnboardingDuplicate {
  kind: "exact_hash" | "same_id" | "same_path" | "existing_content" | "similar_title" | "open_draft";
  item_id: string | null;
  document_id: string | null;
  message: string;
}

export interface OnboardingOutcome {
  state: "draft_created" | "draft_failed";
  proposal_id: string | null;
  document_id: string | null;
  operation: "create" | "update" | null;
  code: string | null;
  message: string | null;
}

export interface OnboardingExistingDoc {
  document_id: string;
  title: string;
  revision: string;
  status: string;
}

export interface OnboardingItem {
  item_id: string;
  path: string;
  display_name: string;
  size: number;
  media_type: string;
  parser: string;
  parse_status: OnboardingParseStatus;
  status: OnboardingItemStatus;
  proposed_operation: OnboardingOperation;
  document_id: string | null;
  title: string;
  template_id: string | null;
  doc_type: string | null;
  existing_doc: OnboardingExistingDoc | null;
  duplicates: OnboardingDuplicate[];
  errors: number;
  warnings: number;
  links: number;
  relations?: number;
  /** DEF-14: the whole staged text carries neutralised risky markup (diagnostic `risky_markup`); absent on older backends. */
  risky_markup?: boolean;
  /** DEF-15: a failed file whose bytes staging kept: `POST …/reparse` may parse it again; absent on older backends. */
  retryable?: boolean;
  needs_review: boolean;
  excluded: boolean;
  ai_state: OnboardingAiState;
  revision: number;
  outcome: OnboardingOutcome | null;
  /**
   * The level the draft will get: the person's choice in the card, else a VALID one of the file's YAML; null —
   * «Не определён» (an invalid source value is the diagnostic `invalid_importance`). Absent on older backends.
   */
  importance?: DocumentImportance | null;
  /** The person's or the file's own tags (a filter of bulk importance); absent on older backends. */
  tags?: string[];
}

export interface OnboardingDecisions {
  excluded: boolean;
  operation: OnboardingOperation | null;
  fields: Record<string, unknown>;
  selected_links: string[] | null;
  selected_relations?: string[] | null;
  /** relation_id → why a contradicted relation is still right (required to select it). */
  relation_reasons?: Record<string, string>;
  reviewed: boolean;
  /** Semantic import: the entity candidates of the profile the person declares (`entity_id`); null — none chosen. */
  selected_entities?: string[] | null;
  /** Semantic import: the links to other documents the person chose (`rel_id`); null — none chosen. */
  selected_doc_relations?: string[] | null;
}

export interface OnboardingItemDetail extends OnboardingItem {
  checksum_sha256: string;
  diagnostics: OnboardingDiagnostic[];
  fields: OnboardingField[];
  candidate_links: OnboardingLink[];
  /** M10: entity relation hypotheses across the batch (unchecked; a chosen one becomes a declaration of the draft). */
  relation_candidates?: OnboardingRelation[];
  decisions: OnboardingDecisions;
  body_preview: string;
  preview_html: string;
  diff: DiffLine[] | null;
  diff_stats: { additions: number; deletions: number } | null;
  ai_note: string | null;
  /** Semantic import: the file's semantic profile from the AI analysis (null — not analysed); absent on older backends. */
  profile?: OnboardingItemProfile | null;
}

export interface OnboardingCounts {
  total: number;
  parsed: number;
  invalid: number;
  unsupported: number;
  duplicate: number;
  conflict: number;
  updates: number;
  excluded: number;
  draft_created: number;
  draft_failed: number;
}

export interface OnboardingBatch {
  batch_id: string;
  state: OnboardingBatchState;
  source_kind: "zip" | "files" | "folder";
  created_at: string;
  expires_at: string;
  file_count: number;
  bytes_total: number;
  revision: number;
  counts: OnboardingCounts;
  items: OnboardingItem[];
  ai_available: boolean;
  index_unchanged: boolean;
  /** Semantic import: the batch's AI analysis (null — never started: basic mode); absent on older backends. */
  ai_run?: OnboardingAiRun | null;
  /** «Готовая документация»: drafts of NEW documents get `status: approved` (in force only after merge and sync). */
  source_ready?: boolean;
  /** Levels of the files to be imported: t1…t4 and `none`. */
  importance_counts?: Record<string, number>;
  /** The proposal batch made of this import's drafts (batch approval, ONE MR). */
  proposal_batch_id?: string | null;
}

export interface OnboardingBatchListItem {
  batch_id: string;
  state: OnboardingBatchState;
  created_at: string;
  expires_at: string;
  file_count: number;
  counts: OnboardingCounts;
}

export interface OnboardingCapabilities {
  formats: string[];
  parsers: Record<string, "available" | "unavailable">;
  upload_mb: number;
  expanded_mb: number;
  max_files: number;
  file_mb: number;
  ttl_hours: number;
  ai_available: boolean;
  ai_items_per_batch: number;
  /** Semantic import (absent on older backends): the model can make semantic profiles, its parallel calls, the calls
   * of the batch review and the model's name. */
  ai_semantic_available?: boolean;
  ai_concurrency?: number;
  ai_batch_review_calls?: number;
  ai_model?: string | null;
}

export interface OnboardingItemPatch {
  expected_revision: number;
  excluded?: boolean;
  operation?: OnboardingOperation;
  fields?: Record<string, unknown>;
  selected_links?: string[];
  selected_relations?: string[];
  relation_reasons?: Record<string, string>;
  reviewed?: boolean;
  selected_entities?: string[];
  selected_doc_relations?: string[];
}

export interface OnboardingPlanned {
  item_id: string;
  path: string;
  operation: "create" | "update";
  document_id: string | null;
  title: string;
  template_id: string | null;
  related_ids: string[];
  errors: OnboardingDiagnostic[];
  /** Non-blocking: no level yet, no template, unaccepted AI suggestions, unconfirmed relations, planned / historical. */
  warnings?: OnboardingDiagnostic[];
  importance?: DocumentImportance | null;
  doc_status?: string | null;
}

export interface OnboardingPreview {
  batch_id: string;
  revision: number;
  fingerprint: string;
  planned: OnboardingPlanned[];
  blocked: OnboardingPlanned[];
  skipped: OnboardingItem[];
  creates: number;
  updates: number;
  index_unchanged: boolean;
}

export interface OnboardingConfirmResult {
  batch_id: string;
  state: OnboardingBatchState;
  outcomes: Record<string, OnboardingOutcome>;
  created: number;
  failed: number;
  replayed: boolean;
}

/** What ONE suggest request did with the files it was given. */
export interface OnboardingSuggestOutcome {
  /** Files that got model suggestions in this request. */
  done: number;
  /** Files with suggestions from an earlier request: not sent again. */
  already_done: number;
  failed: number;
  /** Not sent: the request stopped, the batch budget, a likely secret, not parsed. */
  not_sent: number;
  /** Physical model calls of this request. */
  calls: number;
  /** The provider error that stopped the request (rate limit, authorization, unavailable); later files were not sent. */
  stop_code: string | null;
  reason: string | null;
}

/** Model use of the batch: `documents_limit` (ONBOARDING_AI_ITEMS) limits files with suggestions, not attempts. */
export interface OnboardingAiUsage {
  documents_done: number;
  documents_limit: number;
  calls: number;
  failures: number;
  retries: number;
}

export interface OnboardingSuggestResult {
  batch_id: string;
  revision: number;
  states: Record<string, OnboardingAiState>;
  note: string | null;
  outcome: OnboardingSuggestOutcome;
  usage: OnboardingAiUsage;
}


// --- Semantic import (AI Knowledge Onboarding 2.0): a background AI analysis of a staged batch ----------------------
// The model's profile of each file and a bounded batch review are SUGGESTIONS: nothing is applied by itself; the person
// accepts them per file or in bulk (dry run first). The preliminary graph is never stored.

export type OnboardingAiMode = "ai" | "basic";
export type OnboardingRunState = "idle" | "running" | "pausing" | "paused" | "stopped" | "interrupted" | "completed" | "cancelled";
export type OnboardingRunPhase = "profiles" | "batch_review" | "done";
export type OnboardingPolarity = "positive" | "negative";
export type OnboardingTemporalState = "current" | "planned" | "historical";

/** The batch's AI analysis (`AiRunOut`): counts are the batch's over every run; no confidence anywhere. */
export interface OnboardingAiRun {
  mode: OnboardingAiMode;
  available: boolean;
  state: OnboardingRunState;
  phase: OnboardingRunPhase;
  /** Files the analysis covers: parsed, not a duplicate, no likely secret. */
  documents: number;
  done: number;
  failed: number;
  pending: number;
  /** Profiles made for another text or analysis configuration: the next run redoes them. */
  stale: number;
  /** Duplicates, unparsed files, likely secrets: never sent. */
  not_eligible: number;
  /** Physical model calls (profiles + batch review), failures and retries — counted separately. */
  calls: number;
  batch_review_calls: number;
  failures: number;
  retries: number;
  documents_limit: number;
  batch_review_limit: number;
  concurrency: number;
  /** The most calls a run started now would make. */
  estimate_calls: number;
  stop_code: string | null;
  reason: string | null;
  note: string | null;
  started_at: string | null;
  updated_at: string | null;
  finished_at: string | null;
}

export interface OnboardingProfileTag {
  tag: string;
  canonical: string;
  kind: string;
  reason: string;
  quote: string;
  existing: boolean;
}

export interface OnboardingProfileEntity {
  entity_id: string;
  name: string;
  kind: string;
  kind_label: string;
  aliases: string[];
  quote: string;
  key: string | null;
  status: "new" | "existing" | "ambiguous";
  existing_id: string | null;
  selectable: boolean;
  unresolved_reason: string | null;
  selected_by_user: boolean;
}

export interface OnboardingDocRelation {
  rel_id: string;
  predicate: string;
  predicate_label: string;
  target_label: string;
  target_item_id: string | null;
  target_path: string | null;
  target_document_id: string | null;
  resolve_state: "in_batch" | "resolved" | "missing" | "ambiguous";
  excerpt: string;
  polarity: OnboardingPolarity;
  state: OnboardingTemporalState;
  origin: "profile" | "batch_review";
  reason: string;
  selectable: boolean;
  unresolved_reason: string | null;
  selected_by_user: boolean;
}

/** One file's semantic profile: every value carries a quote verified in the file's text. */
export interface OnboardingItemProfile {
  version: string;
  stale: boolean;
  temporal: string;
  temporal_quote: string;
  tags: OnboardingProfileTag[];
  terms: { term: string; quote: string }[];
  entities: OnboardingProfileEntity[];
  doc_relations: OnboardingDocRelation[];
  constraints: { text: string; quote: string }[];
  ambiguities: string[];
  template_note: string | null;
  /** What the server dropped (a quote not found in the text, an unknown kind…): kind → count. */
  dropped: Record<string, number>;
}

export interface OnboardingQuoteRef {
  item_id: string;
  path: string;
  quote: string;
}

export interface OnboardingSemanticEntity {
  /** `be:…` — the batch's temporary identity. */
  entity_id: string;
  key: string | null;
  kind: string;
  kind_label: string;
  name: string;
  aliases: string[];
  status: "new" | "existing" | "ambiguous";
  existing_id: string | null;
  documents: OnboardingQuoteRef[];
}

export interface OnboardingEntityMerge {
  merge_id: string;
  entity_ids: string[];
  names: string[];
  basis: "alias" | "similar_name";
  evidence: OnboardingQuoteRef[];
  model_verdict: "same" | "different" | "unclear" | null;
  model_reason: string | null;
  decision: "pending" | "accepted" | "rejected";
}

export interface OnboardingBatchConflict {
  kind: "negation" | "contradiction" | "same_name_other_kind" | "template_mismatch" | "planned_or_historical";
  message: string;
  item_ids: string[];
  relation_ids: string[];
  quotes: OnboardingQuoteRef[];
  origin: "rules" | "batch_review";
}

export interface OnboardingTagGroup {
  tag: string;
  kind: string;
  count: number;
  variants: string[];
  existing: boolean;
  item_ids: string[];
}

export interface OnboardingBatchRelation extends OnboardingRelation {
  item_id: string;
  path: string;
}

export interface OnboardingBatchDocRelation extends OnboardingDocRelation {
  item_id: string;
  path: string;
}

export interface OnboardingSemanticSummary {
  documents: number;
  parsed: number;
  duplicates: number;
  errors: number;
  ai_done: number;
  ai_failed: number;
  ai_pending: number;
  types: Record<string, number>;
  tags: number;
  entities: number;
  relations: number;
  doc_relations: number;
  disputed: number;
}

/** GET …/semantic: the batch as a whole — entities, merges, relations, conflicts, tag groups. */
export interface OnboardingSemanticView {
  batch_id: string;
  revision: number;
  run: OnboardingAiRun;
  summary: OnboardingSemanticSummary;
  entities: OnboardingSemanticEntity[];
  merges: OnboardingEntityMerge[];
  relations: OnboardingBatchRelation[];
  doc_relations: OnboardingBatchDocRelation[];
  conflicts: OnboardingBatchConflict[];
  tags: OnboardingTagGroup[];
}

export type OnboardingAcceptPart = "fields" | "tags" | "entities" | "relations" | "doc_relations";

export interface OnboardingAcceptRequest {
  item_ids: string[];
  parts?: OnboardingAcceptPart[];
  /** true (the default): only shows what WOULD change and what is skipped and why. */
  dry_run: boolean;
  expected_revisions?: Record<string, number>;
}

export interface OnboardingAcceptChange {
  part: OnboardingAcceptPart;
  name: string;
  label: string;
  value?: unknown;
  previous?: unknown;
}

export interface OnboardingAcceptSkip {
  part: OnboardingAcceptPart;
  name: string;
  reason: string;
}

export interface OnboardingAcceptItem {
  item_id: string;
  path: string;
  changes: OnboardingAcceptChange[];
  skipped: OnboardingAcceptSkip[];
  revision: number | null;
  /** Why nothing of this file can be accepted (a draft exists, excluded, no current profile, changed elsewhere). */
  refused: string | null;
}

export interface OnboardingAcceptResult {
  dry_run: boolean;
  items: OnboardingAcceptItem[];
  changes: number;
  skipped: number;
  refused: number;
}

/** GET …/graph: the PRELIMINARY graph of a batch (graph API shapes; edges are hypotheses, never stored). */
export interface OnboardingPreviewGraph {
  preliminary: true;
  note: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
}


// --- M9 entity knowledge graph (docs/ENTITY_GRAPH.md, API v0.12) -------------------------------------------------
export type EntityKind = "system" | "integration" | "dataset" | "business_entity" | "attribute" | "constraint";
export type EntityPredicate = "exposes" | "reads_from" | "writes_to" | "represents" | "has_attribute" | "applies_to";
export type EntityStatus = "verified" | "declared" | "deprecated";

export interface EntitySummary {
  id: string;
  kind: EntityKind;
  kind_label: string;
  key: string;
  name: string;
  aliases: string[];
  status: EntityStatus;
  /** Relations shown under the current status filter (hidden documents never count). */
  degree: number;
  sources: number;
  synthetic: boolean;
  scope: string | null;
}

export interface EntityEvidence {
  document_id: string;
  document_title: string;
  revision: string;
  status: string;
  /** "entities[0]" | "entity_relations[2]" — the frontmatter field that declares it. */
  field: string;
  path: string;
  section: string | null;
  start_offset: number | null;
  end_offset: number | null;
  /** The exact excerpt of the document body; null when the declaration has no quote. */
  excerpt: string | null;
  snippet_hash: string | null;
  url: string;
  /** The MR that approved THIS revision — only on an exact server-side match the reader may see; else null (DEF-19). */
  merge_request_url?: string | null;
  /** The SKH draft behind that MR (`/drafts/{id}`), set together with `merge_request_url`. */
  merge_proposal_id?: string | null;
}

export interface EntityRelationView {
  id: string;
  predicate: EntityPredicate;
  predicate_label: string;
  direction: "out" | "in";
  other: EntitySummary;
  status: EntityStatus;
  evidence: EntityEvidence[];
}

export interface EntityDiagnostic {
  code: string;
  severity: "error" | "warning";
  message: string;
  document_id: string | null;
  document_title: string | null;
  field: string | null;
  label: string | null;
  candidates: string[];
}

export interface EntityDetail extends EntitySummary {
  description: string | null;
  provenance: EntityEvidence[];
  relations: EntityRelationView[];
  documents: { id: string; title: string; status: string; revision: string; url: string }[];
  diagnostics: EntityDiagnostic[];
  generation: string;
  stale: boolean;
  ontology_version: string;
}

export interface EntityPage {
  items: EntitySummary[];
  total: number;
  next_cursor: string | null;
  generation: string;
  stale: boolean;
  fingerprint: string;
  ontology_version: string;
}

export interface EntityEdge {
  id: string;
  source: string;
  target: string;
  predicate: EntityPredicate;
  predicate_label: string;
  status: EntityStatus;
  evidence: EntityEvidence[];
}

export interface EntitySubgraph {
  nodes: EntitySummary[];
  edges: EntityEdge[];
  focus: string | null;
  total_nodes: number;
  partial: boolean;
  next_cursor: number | null;
  generation: string;
  stale: boolean;
}

export interface EntityPath {
  found: boolean;
  nodes: EntitySummary[];
  edges: EntityEdge[];
  generation: string;
}

export interface EntityOntology {
  version: string;
  kinds: { id: EntityKind; label: string }[];
  predicates: { id: EntityPredicate; label: string; domain: EntityKind[]; range: EntityKind[] }[];
  statuses: { id: EntityStatus; label: string }[];
  limits: Record<string, number>;
}

export interface EntityDiagnostics {
  items: EntityDiagnostic[];
  counts: Record<string, number>;
  generation: string;
  stale: boolean;
}

// --- M10 relationship discovery (docs/RELATIONSHIP_DISCOVERY.md, API v0.12) ---------------------------------------
export type CandidateState =
  | "pending_review"
  | "accepted_for_submission"
  | "rejected"
  | "needs_more_evidence"
  | "stale"
  | "submitted"
  | "materialized_verified"
  /** The promotion draft ended without merge (rejected, MR closed, conflict, deleted): a new decision is needed (DEF-45). */
  | "draft_rejected";

/** An entity an ambiguous end may mean, named from the reader's graph. */
export interface CandidateEntityChoice {
  id: string;
  name: string;
  scope: string | null;
  kind: EntityKind;
}

/** negation — another document denies it; opposite_direction — the flow the other way round; competing_constraint —
 * another constraint on the same target (a warning). */
export type CandidateConflictKind = "negation" | "opposite_direction" | "competing_constraint";

export interface CandidateConflict {
  kind?: CandidateConflictKind;
  source_doc_id: string;
  excerpt: string;
  /** null: a declaration without a quote. */
  start_offset: number | null;
  end_offset: number | null;
  /** Accepting the relation needs a reason (`conflict_reason_required`). */
  requires_reason?: boolean;
  message?: string | null;
}

export interface CandidateEndpoint {
  label: string;
  kind: EntityKind | null;
  /** resolved — a known entity; ambiguous — several match (choose one); new — not in the graph yet (needs a key). */
  resolution: "resolved" | "ambiguous" | "new" | "unknown";
  entity_id: string | null;
  candidates: string[];
  proposed_key: string | null;
  /** A resolved end: the entity's name and scope in the reader's graph (DEF-34). */
  entity_name?: string | null;
  entity_scope?: string | null;
  /** An ambiguous end: the entities to choose from, named (only those the reader may see). */
  candidate_entities?: CandidateEntityChoice[];
}

export interface RelationCandidate {
  id: string;
  extraction_run_id: string;
  source_doc_id: string;
  source_title: string;
  source_revision: string;
  current_source_revision: string | null;
  source_status: string;
  triple_key: string;
  supporting_documents: number;
  subject: CandidateEndpoint;
  predicate: EntityPredicate;
  predicate_label: string;
  object: CandidateEndpoint;
  section: string | null;
  start_offset: number;
  end_offset: number;
  excerpt: string;
  excerpt_hash: string;
  confidence: number | null;
  method: "rule" | "model";
  certainty: "explicit" | "uncertain";
  explanation: string;
  model_provider: string | null;
  model_version: string | null;
  prompt_version: string | null;
  review_state: CandidateState;
  reviewer: string | null;
  reviewed_at: number | null;
  rejection_reason: string | null;
  supersedes_candidate: string | null;
  proposal_id: string | null;
  revision: number;
  created_at: number;
  conflicts: CandidateConflict[];
}

export interface RelationCandidateDetail extends RelationCandidate {
  events: {
    action: string;
    actor: string;
    reason: string | null;
    request_id: string | null;
    source_revision: string;
    created_at: number;
    before?: Record<string, unknown>;
    /** `draft_rejected`: `{review_state, draft_outcome: rejected | merge_request_closed | conflict | deleted, proposal_id}`. */
    after?: Record<string, unknown>;
  }[];
}

export interface CandidatePage {
  items: RelationCandidate[];
  total: number;
  counts: Record<string, number>;
}

export interface DiscoveryRun {
  id: string;
  actor: string;
  mode: "auto" | "rules" | "model";
  state: "queued" | "running" | "completed" | "completed_rules_only" | "failed" | "interrupted";
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  documents_total: number;
  documents_done: number;
  candidates: number;
  negatives: number;
  unsupported: number;
  suppressed: number;
  already_verified: number;
  model_calls: number;
  /** DEF-31: every finished document was read by the model, by the rules only, or failed. */
  documents_model?: number;
  documents_rules_only?: number;
  documents_failed?: number;
  /** Hypotheses not created again because a person had corrected them in this revision (DEF-47). */
  superseded?: number;
  model_provider: string | null;
  model_version: string | null;
  prompt_version: string | null;
  note: string | null;
  /** PRE-05 (M14): a document of the run is no longer visible — the counts are zero and `note` says why. */
  withheld?: boolean;
}

export interface DiscoveryStatus {
  model_available: boolean;
  schema_version: number;
  limits: Record<string, number>;
  note: string | null;
}

export interface CandidateReview {
  action: "accept" | "reject" | "edit" | "needs_more_evidence";
  expected_source_revision: string;
  expected_revision: number;
  reason?: string;
  edit?: {
    predicate?: EntityPredicate;
    subject?: { entity_id?: string; key?: string; kind?: EntityKind; name?: string };
    object?: { entity_id?: string; key?: string; kind?: EntityKind; name?: string };
  };
}

export interface PromotionPreview {
  documents: {
    document_id: string;
    document_title: string;
    base_revision: string;
    valid: boolean;
    issues: { code: string; message: string }[];
    diff: DiffLine[];
    impact: { new_entities: { id: string; name: string; kind: string }[]; new_relations: { subject_id: string; predicate: string; object_id: string; status: string }[] };
    candidate_ids: string[];
  }[];
  /** Send back with the submit: the drafts are exactly what this preview showed (DEF-33). */
  fingerprint: string;
  note: string;
}

export interface PromotionResult {
  proposals: { id: string; document_id: string; status: string }[];
  candidates: RelationCandidateDetail[];
  note: string;
}

/** A conflict of a bulk-import relation hypothesis (DEF-16): a staged file or an approved knowledge-base document of the
 * reader's snapshot denies it (`negation`) or asserts the opposite direction (`opposite_direction`). The fields after
 * `excerpt` are additive (post-audit). */
export interface OnboardingRelationConflict {
  path: string;
  excerpt: string;
  kind?: "negation" | "opposite_direction";
  document_id?: string | null;
  source?: "batch" | "knowledge";
  start_offset?: number | null;
  end_offset?: number | null;
  requires_reason?: boolean;
  message?: string;
}

export interface OnboardingRelation {
  relation_id: string;
  subject: CandidateEndpoint | (Omit<CandidateEndpoint, "resolution"> & { resolution: "in_batch" });
  predicate: EntityPredicate;
  predicate_label: string;
  object: CandidateEndpoint | (Omit<CandidateEndpoint, "resolution"> & { resolution: "in_batch" });
  excerpt: string;
  section: string | null;
  start_offset: number;
  end_offset: number;
  method: string;
  certainty: string;
  explanation: string;
  selectable: boolean;
  unresolved_reason: string | null;
  conflicts: OnboardingRelationConflict[];
  selected_by_user: boolean;
  status: "candidate";
  bound_to_entity_graph: false;
  /** Semantic import (absent on older backends): a denial, a planned or past state, the batch review's verdict. */
  polarity?: OnboardingPolarity | null;
  state?: OnboardingTemporalState | null;
  review_verdict?: "confirm" | "reject" | "unclear" | null;
}

// --- Optional extensions (GET /api/extensions, a core route readable by every viewer) -------------------------------
// What the backend has installed and enabled. A module's own routes and types live in its frontend extension
// (src/extensions/<id>/); the core only reads this list to decide which extension slots to fill.

export type ExtensionState = "not_installed" | "disabled" | "enabled" | "error";

export interface ExtensionInfo {
  id: string;
  title: string;
  installed: boolean;
  enabled: boolean;
  state: ExtensionState;
  /** null while not installed. */
  version: string | null;
  /** The UI slots the installed module serves (enabled or disabled), e.g. `project_panel`, `task_badges`. */
  capabilities: string[];
  message: string;
}

export interface ExtensionsResponse {
  items: ExtensionInfo[];
}

// --- M12-G2 «Влияние изменений» (docs/DOCUMENT_IMPACT.md) ----------------------------------------------------------------

export type ImpactLabel = "may_require_review" | "related_only";
export type ImpactEvidenceKind = "wikilink_backlink" | "related_ids" | "typed_relation" | "entity_reference" | "entity_declaration";
export type ImpactChangeKind =
  | "text_change"
  | "link_added"
  | "link_removed"
  | "field_changed"
  | "entity_added"
  | "entity_removed"
  | "entity_changed"
  | "entity_status_changed"
  | "entity_source_removed"
  | "entity_relation_added"
  | "entity_relation_removed"
  | "entity_relation_status_changed"
  | "entity_relation_source_removed";

export interface ImpactEvidence {
  kind: ImpactEvidenceKind;
  source_document_id: string;
  source_revision: string;
  field: string;
  location: string;
  relation: string | null;
  line: number | null;
  excerpt: string | null;
}

export interface ImpactQuote {
  term: string;
  text: string;
  section: string | null;
}

export interface ImpactEntityProvenance {
  document_id: string;
  revision: string;
  status: string;
  field: string;
  excerpt: string | null;
}

export interface ImpactChange {
  kind: ImpactChangeKind;
  section?: string | null;
  before?: string | null;
  after?: string | null;
  via?: "wikilink" | "related_ids" | "typed_relation" | null;
  relation?: string | null;
  target_id?: string | null;
  target_title?: string | null;
  target_found?: boolean | null;
  line?: number | null;
  note?: string | null;
  field?: string | null;
  entity_id?: string | null;
  entity_kind?: string | null;
  name?: string | null;
  relation_id?: string | null;
  subject?: string | null;
  predicate?: string | null;
  object?: string | null;
  status_before?: string | null;
  status_after?: string | null;
  remaining_sources: string[];
  provenance: ImpactEntityProvenance[];
}

export interface ImpactAffectedItem {
  kind: "document" | "entity";
  id: string;
  title: string;
  status: string;
  type: string;
  revision: string | null;
  source_revision: string | null;
  depth: number;
  via: string | null;
  evidence_kind: ImpactEvidenceKind;
  evidence: ImpactEvidence[];
  label: ImpactLabel;
  why: string;
  quotes: ImpactQuote[];
  app_path: string;
}

export interface ImpactPreview {
  mode: "read_only_preview";
  algorithm: string;
  document_id: string;
  document_title: string;
  operation: "create" | "update";
  base_revision: string | null;
  proposed_revision: string;
  depth: number;
  generation: string;
  snapshot_fingerprint: string;
  source_stale: boolean;
  entities_state: "available" | "disabled" | "unavailable";
  tasks_state: "available" | "not_permitted" | "disabled" | "unavailable";
  truncated: boolean;
  limit: number;
  summary: { documents: number; entities: number; tasks: number; may_require_review: number };
  changes: ImpactChange[];
  potentially_affected: ImpactAffectedItem[];
  visible_task_links: DocumentTaskRef[];
  warnings: string[];
  side_effects: { drafts_created: number; tasks_modified: number; gitlab_writes: number };
}

// --- M12-G3 «Проверка качества» (docs/DOCUMENT_QUALITY_REVIEW.md) ---------------------------------------------------

export type QualityCategory =
  | "schema_error"
  | "incomplete_section"
  | "broken_reference"
  | "stale_evidence"
  | "possible_contradiction"
  | "unclear_definition"
  | "possible_impact";
export type QualitySeverity = "error" | "warning" | "suggestion";
export type QualityFindingStatus = "pending_human_review" | "confirmed" | "rejected" | "needs_clarification";
export type QualityDecision = "confirmed" | "rejected" | "needs_clarification";
export type QualityRequestedMode = "rules" | "ai";
export type QualityScope = "document" | "linked";

export interface QualityEvidence {
  document_id: string;
  title: string;
  status: DocStatus | null;
  revision: string;
  quote: string | null;
  section: string | null;
  /** 1-based line of the Markdown body. */
  line: number | null;
  field: string | null;
  /** The quote was located verbatim in exactly this revision. */
  verified_quote: boolean;
}

export interface QualityFinding {
  id: string;
  category: QualityCategory;
  severity: QualitySeverity;
  origin: "rules" | "ai";
  rule: string;
  code: string | null;
  status: QualityFindingStatus;
  evidence_state: "verified" | "insufficient_evidence";
  /** Conditional wording: a hypothesis, not a verified fact. */
  hypothesis: boolean;
  statement: string;
  evidence: QualityEvidence[];
  template: { id: string; version: number; pinned: boolean } | null;
  /** A reference to the «Влияние изменений» preview of the same proposal — not evidence of its own. */
  impact: { draft_id: string; may_require_review: number; snapshot_fingerprint: string } | null;
  /** The model's own estimate (origin ai), never a fact. */
  confidence: number | null;
  decided_by: string | null;
  decided_at: string | null;
  automatically_applied: false;
  /** Documents besides the reviewed one this finding drew on (all visible; the finding is omitted once one is hidden). */
  sources: string[];
}

export interface QualityReview {
  review_id: string;
  policy_version: string;
  target: "document" | "draft";
  target_id: string;
  document_id: string;
  document_title: string;
  reviewed_revision: string;
  generation: string;
  scope: QualityScope;
  requested_mode: QualityRequestedMode;
  mode: "rules_only" | "rules_and_ai";
  degraded: boolean;
  degradation: "model_unavailable" | "not_synthetic" | "model_failed" | null;
  model_id: string | null;
  prompt_version: string | null;
  status: "completed_with_findings" | "completed_no_findings";
  /** The document / proposal changed after this review: decisions are refused (409). */
  stale: boolean;
  created_at: string;
  created_by: string;
  findings: QualityFinding[];
  summary: { total: number; errors: number; warnings: number; suggestions: number; decided: number };
  model_rejected: Record<string, number>;
  /** The linked documents the model read next to the reviewed one. */
  model_context: string[];
  notes: string[];
  note_sources: Record<string, string[]>;
  warnings: string[];
  changes_written: 0;
  approved_documents_modified: 0;
}

export interface QualityReviewState {
  target: "document" | "draft";
  target_id: string;
  document_id: string;
  current_revision: string;
  model: { available: boolean; reason: string | null };
  modes: QualityRequestedMode[];
  latest: QualityReview | null;
}

export interface QualityReviewRun {
  base_revision?: string;
  mode: QualityRequestedMode;
  scope: QualityScope;
}

// --- M12-G5 «История решений» (docs/DECISION_HISTORY.md) ---------------------------------------------------------

export type DecisionEventKind = "document_declared" | "supersedes" | "superseded_by" | "related_decision";

export interface DecisionDocument {
  id: string;
  title: string;
  status: DocStatus;
  type: DocType;
  revision: string;
  app_path: string;
  /** Its index did not refresh after the last sync: no MR of its «current» revision is claimed. */
  stale: boolean;
}

/** One declared link between the document and the event's document, as the reader's snapshot holds it. */
export interface DecisionEventLink {
  direction: "outgoing" | "incoming";
  relation: string;
  via: LinkVia[];
  lines: number[];
  /** The linking lines of the OTHER document's text (incoming links only). */
  excerpts: string[];
}

export interface DecisionEvent {
  kind: DecisionEventKind;
  document: DecisionDocument;
  direction: "self" | "outgoing" | "incoming" | "both";
  links: DecisionEventLink[];
  /** Only an explicit typed `relations: supersedes` in an approved / deprecated document; a WikiLink or related_ids never. */
  supersedes_confirmed: boolean;
  /** The declaring document is approved or deprecated; false: shown for information, never counted or confirmed. */
  evidence_eligible: boolean;
  /** The MR of the event document's CURRENT revision (strict match), or null. */
  merge_request_url: string | null;
  proposed_by: string | null;
  why: string;
}

export interface DecisionRevision {
  revision: string;
  /** The commit date the source reports (GitLab); null when the source has none. */
  revision_date: string | null;
  state: "verified_merge_request" | "not_verified";
  merge_request_url: string | null;
  proposal_id: string | null;
  /** The SKH user who proposed exactly this text. */
  proposed_by: string | null;
  /** Who merged in GitLab is not known to SKH: always null («неизвестно»). */
  approved_by: null;
  merge_synced_at: string | null;
  note: string;
}

export interface DecisionHistory {
  mode: "read_only";
  algorithm: string;
  document_id: string;
  document_title: string;
  document_status: DocStatus;
  document_type: DocType;
  source: string;
  revision: string;
  generation: string;
  source_stale: boolean;
  current_revision: DecisionRevision;
  events: DecisionEvent[];
  summary: { decisions: number; supersedes: number; superseded_by: number };
  notes: string[];
  warnings: string[];
}

// --- Batch approval (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b, docs/KNOWLEDGE_ONBOARDING.md «Пакетное согласование») ---
export interface OnboardingImportanceScope {
  item_ids?: string[] | null;
  types?: string[];
  tags?: string[];
  only_unset?: boolean;
}

export interface OnboardingImportanceRequest {
  level: DocumentImportance | null;
  scope?: OnboardingImportanceScope;
  exclude_item_ids?: string[];
  overwrite?: boolean;
  dry_run: boolean;
  fingerprint?: string | null;
}

export interface OnboardingImportanceChange {
  item_id: string;
  path: string;
  title: string;
  doc_type: string | null;
  previous: DocumentImportance | null;
  level: DocumentImportance | null;
  action: "set" | "overwrite" | "unchanged" | "kept" | "skipped" | "excluded";
  reason: string | null;
}

export interface OnboardingImportanceResult {
  dry_run: boolean;
  level: DocumentImportance | null;
  fingerprint: string;
  matched: number;
  changes: number;
  overwrites: number;
  kept: number;
  unchanged: number;
  skipped: number;
  excluded: number;
  items: OnboardingImportanceChange[];
  distribution_before: Record<string, number>;
  distribution_after: Record<string, number>;
  revision: number;
}

/** The person's bulk change of an open proposal batch's drafts (docs/KNOWLEDGE_ONBOARDING.md §11): a level T1–T4 or
 * «Готовая документация». `dry_run` previews; the apply needs its fingerprint — all drafts or none. */
export interface BatchMemberEditRequest {
  expected_version: number;
  level?: DocumentImportance | null;
  proposal_ids?: string[] | null;
  exclude?: string[];
  only_unset?: boolean;
  overwrite?: boolean;
  dry_run: boolean;
  fingerprint?: string | null;
}

export interface BatchMemberEditChange {
  proposal_id: string;
  document_id: string;
  document_title: string;
  previous: string | null;
  value: string | null;
  action: "set" | "overwrite" | "unchanged" | "kept" | "skipped" | "excluded";
  reason: string | null;
}

export interface BatchMemberEditResult {
  kind: "importance" | "source_ready";
  dry_run: boolean;
  value: string | null;
  fingerprint: string;
  matched: number;
  changes: number;
  overwrites: number;
  kept: number;
  unchanged: number;
  skipped: number;
  excluded: number;
  items: BatchMemberEditChange[];
  distribution_before: Record<string, number>;
  distribution_after: Record<string, number>;
  version: number;
}

export type ProposalBatchState =
  | "open"
  | "approved"
  | "submitting"
  | "submitted"
  | "submission_failed"
  | "conflict"
  | "merged"
  | "closed";

export interface BatchIssue {
  severity: "error" | "warning";
  code: string;
  message: string;
  proposal_id: string | null;
  document_id: string | null;
}

export interface BatchMember {
  proposal_id: string;
  document_id: string;
  document_title: string;
  document_path: string;
  operation: "create" | "update";
  status: ProposalStatus;
  origin: string;
  author: string;
  additions: number;
  deletions: number;
  importance: DocumentImportance | null;
  doc_status: string | null;
  doc_type: string | null;
  template_id: string | null;
  owner: string | null;
  tags: string[];
  entities: number;
  entity_relations: number;
  relations: number;
  related: number;
  errors: BatchIssue[];
  warnings: BatchIssue[];
  merge_request_state: string | null;
  merged_revision: string | null;
}

export interface BatchExcluded {
  proposal_id: string;
  document_id: string;
  document_title: string;
  excluded_at: string;
  excluded_by: string;
}

export interface BatchSummary {
  members: number;
  creates: number;
  updates: number;
  excluded: number;
  importance: Record<string, number>;
  errors: number;
  warnings: number;
  entities: number;
  entity_relations: number;
  relations: number;
  bytes: number;
}

export interface BatchMergeRequest {
  iid: string | null;
  url: string | null;
  state: string | null;
  source_branch: string | null;
  target_branch: string | null;
  checked_at: string | null;
}

export interface ProposalBatch {
  id: string;
  title: string;
  origin: "import" | "drafts";
  source_batch_id: string | null;
  state: ProposalBatchState;
  author: string;
  created_at: string;
  updated_at: string;
  version: number;
  approved_by: string | null;
  approved_at: string | null;
  branch_name: string | null;
  merge_request: BatchMergeRequest | null;
  error_code: string | null;
  error_message: string | null;
  uncertain: boolean;
  members: BatchMember[];
  excluded: BatchExcluded[];
  max_files: number;
  max_bytes: number;
  publisher_enabled: boolean;
  can_approve: boolean;
  can_submit: boolean;
  can_refresh: boolean;
  can_edit_members: boolean;
}

export interface BatchCheck {
  batch_id: string;
  version: number;
  fingerprint: string;
  checked_at: string;
  summary: BatchSummary;
  members: BatchMember[];
  batch_errors: BatchIssue[];
  approvable: boolean;
  may_submit: boolean;
}

export interface ProposalBatchListItem {
  id: string;
  title: string;
  origin: "import" | "drafts";
  state: ProposalBatchState;
  members: number;
  created_at: string;
  updated_at: string;
  merge_request_url: string | null;
}
