"""M8 knowledge onboarding — API shapes (docs/KNOWLEDGE_ONBOARDING.md).

A batch is a STAGED, reviewable set of uploaded files. Nothing here is knowledge: an item becomes an ordinary DRAFT
proposal only when the person confirms it, and canonical (approved, searchable, cited) only through the existing
review → GitLab merge → sync. Every suggested value carries its origin and evidence; a model suggestion is never
verified by itself, and a relation candidate is never a graph fact (M9/M10 bind them later, `bound_to_entity_graph`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.importance import DocumentImportance

BatchState = Literal[
    "uploaded", "parsed", "review", "confirmed", "partially_confirmed", "rejected", "expired"
]
ParseStatus = Literal["pending", "parsed", "invalid", "unsupported", "duplicate", "conflict"]
ItemStatus = Literal[
    "pending",
    "parsed",
    "invalid",
    "unsupported",
    "duplicate",
    "conflict",
    "reviewed",
    "skipped",
    "draft_created",
    "draft_failed",
]
Operation = Literal["create", "update", "skip"]
FieldOrigin = Literal["frontmatter", "parser", "heuristic", "model", "user", "system"]
LinkKind = Literal["wikilink", "related_id", "mention", "similar"]
ResolveState = Literal["resolved", "in_batch", "missing", "ambiguous"]
AiState = Literal["none", "done", "failed", "unavailable", "skipped"]
# `importance`: the person's level (t1…t4, null = «Не определён»), never set by a model or an import rule.
EDITABLE_FIELDS = ("title", "type", "owner", "tags", "summary", "template_id", "related_ids", "importance")
MAX_SELECTED_RELATIONS = 25
MAX_RELATION_REASON = 500

_ID_RE = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$"


class Evidence(BaseModel):
    """Where a value comes from: the uploaded file and line (a snippet of the person's text), or a document of the
    reader's snapshot. A future `EvidenceReference` (M9) adds document_id / revision / span."""

    file: str
    line: int | None = None
    snippet: str = ""
    document_id: str | None = None


class FieldSuggestion(BaseModel):
    field: str
    value: Any = None
    origin: FieldOrigin
    confidence: float | None = None  # only a model states one; heuristics are rules, not probabilities
    evidence: list[Evidence] = Field(default_factory=list)
    needs_review: bool = True
    note: str = ""


class CandidateLink(BaseModel):
    """A relation CANDIDATE found in an uploaded file. Selected by the person, it enters `related_ids` of the draft;
    it is never a canonical edge before the document is approved and synced, and never a typed entity fact (M10)."""

    link_id: str
    link_kind: LinkKind
    target_document_id: str
    target_title: str | None = None
    target_item_id: str | None = None  # another file of this batch
    resolve_state: ResolveState
    evidence: Evidence
    selected_by_user: bool = False
    status: Literal["candidate"] = "candidate"
    bound_to_entity_graph: Literal[False] = False


class Diagnostic(BaseModel):
    severity: Literal["error", "warning", "info"]
    code: str
    message: str
    field: str | None = None


class ExistingDocRef(BaseModel):
    document_id: str
    title: str
    revision: str
    status: str


class DuplicateRef(BaseModel):
    kind: Literal["exact_hash", "same_id", "same_path", "existing_content", "similar_title", "open_draft"]
    item_id: str | None = None  # another file of this batch
    document_id: str | None = None  # a document of the reader's snapshot
    message: str


class RelationSuggestion(BaseModel):
    """M10 in M8: an entity relation HYPOTHESIS found in a staged file (rules over the whole batch + the reader's
    verified entity graph). Selected by the person, it is written into the file's draft as an `entity_relations`
    declaration with its exact quote; it is never a graph fact before the draft is reviewed, merged and synced."""

    relation_id: str
    subject: dict[
        str, Any
    ]  # {label, kind, resolution: resolved|in_batch|ambiguous|new, entity_id, candidates, proposed_key}
    predicate: str
    predicate_label: str
    object: dict[str, Any]
    excerpt: str
    section: str | None = None
    start_offset: int
    end_offset: int
    method: str = "rule"
    certainty: str = "explicit"
    explanation: str = ""
    selectable: bool
    unresolved_reason: str | None = None
    conflicts: list[dict[str, Any]] = Field(
        default_factory=list
    )  # [{path, excerpt}] — a staged file denies it
    selected_by_user: bool = False
    status: Literal["candidate"] = "candidate"
    bound_to_entity_graph: Literal[False] = False
    # semantic import (`method: model`): what the text says of the relation and the batch review's verdict
    polarity: Literal["positive", "negative"] | None = None
    state: Literal["current", "planned", "historical"] | None = None
    review_verdict: Literal["confirm", "reject", "unclear"] | None = None


class ItemDecisions(BaseModel):
    """What the person decided for one file; empty = the suggestions as shown."""

    excluded: bool = False
    operation: Operation | None = None
    fields: dict[str, Any] = Field(default_factory=dict)  # EDITABLE_FIELDS only
    selected_links: list[str] | None = None  # CandidateLink.link_id; None = the defaults of the analysis
    selected_relations: list[str] | None = None  # RelationSuggestion.relation_id; None = none selected
    # relation_id → why a CONTRADICTED relation is still right (required to select it, as in the M10 queue)
    relation_reasons: dict[str, str] = Field(default_factory=dict)
    reviewed: bool = False
    # semantic import: entities of the batch (`be:` ids) the draft declares, links to other documents (`dl:` ids)
    selected_entities: list[str] | None = None
    selected_doc_relations: list[str] | None = None


class ProfileTag(BaseModel):
    """A topic tag the model proposed, normalized; `canonical` is the batch-wide form (an existing tag of the base
    when the meaning matches, else the most frequent variant)."""

    tag: str
    canonical: str
    kind: str
    reason: str = ""
    quote: str = ""
    existing: bool = False


class ProfileEntity(BaseModel):
    """An entity CANDIDATE named in the file. `entity_id` is the batch's temporary identity (`be:`), never a
    canonical id; `key` is the key a draft would declare (an existing entity's key when it is resolved)."""

    entity_id: str
    name: str
    kind: str
    kind_label: str
    aliases: list[str] = Field(default_factory=list)
    quote: str = ""
    key: str | None = None
    status: Literal["new", "existing", "ambiguous"] = "new"
    existing_id: str | None = None
    selectable: bool = True
    unresolved_reason: str | None = None
    selected_by_user: bool = False


class DocRelationSuggestion(BaseModel):
    """A typed link to ANOTHER document named in the file (or found by the batch review). Selected, it becomes the
    draft's `relations:` (or `related_ids` for `references`) once the target has an ID; never a graph fact before."""

    rel_id: str
    predicate: str
    predicate_label: str
    target_label: str
    target_item_id: str | None = None
    target_path: str | None = None
    target_document_id: str | None = None
    resolve_state: Literal["in_batch", "resolved", "missing", "ambiguous"] = "missing"
    excerpt: str = ""
    polarity: Literal["positive", "negative"] = "positive"
    state: Literal["current", "planned", "historical"] = "current"
    origin: Literal["profile", "batch_review"] = "profile"
    reason: str = ""
    selectable: bool = False
    unresolved_reason: str | None = None
    selected_by_user: bool = False


class ItemProfile(BaseModel):
    """The semantic profile of one file as the server verified it (every quote found in the file)."""

    version: str
    stale: bool = False  # made for another text or analysis configuration: the next run redoes it
    temporal: str = "unknown"
    temporal_quote: str = ""
    tags: list[ProfileTag] = Field(default_factory=list)
    terms: list[dict[str, str]] = Field(default_factory=list)
    entities: list[ProfileEntity] = Field(default_factory=list)
    doc_relations: list[DocRelationSuggestion] = Field(default_factory=list)
    constraints: list[dict[str, str]] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)
    template_note: str | None = None
    dropped: dict[str, int] = Field(default_factory=dict)


class DraftOutcome(BaseModel):
    state: Literal["draft_created", "draft_failed"]
    proposal_id: str | None = None
    document_id: str | None = None
    operation: Literal["create", "update"] | None = None
    code: str | None = None
    message: str | None = None


class ItemSummary(BaseModel):
    item_id: str
    path: str
    display_name: str
    size: int
    media_type: str
    parser: str
    parse_status: ParseStatus
    status: ItemStatus
    proposed_operation: Operation
    document_id: str | None = (
        None  # from YAML or the existing document of an UPDATE (else allocated at creation)
    )
    title: str = ""
    template_id: str | None = None
    doc_type: str | None = None
    existing_doc: ExistingDocRef | None = None
    duplicates: list[DuplicateRef] = Field(default_factory=list)
    errors: int = 0
    warnings: int = 0
    links: int = 0
    relations: int = 0  # M10 relation hypotheses found in the file
    needs_review: bool = True
    excluded: bool = False
    ai_state: AiState = "none"
    revision: int
    outcome: DraftOutcome | None = None
    risky_markup: bool = False  # DEF-14: neutralised risky markup in the file (diagnostic `risky_markup`)
    # The level the draft will get: the person's choice in the card, else a VALID one of the file's own YAML; null:
    # «Не определён» (an invalid source value is the diagnostic `invalid_importance`, never a guess).
    importance: DocumentImportance | None = None
    tags: list[str] = Field(
        default_factory=list
    )  # the person's or the file's own tags (a filter of bulk importance)
    retryable: bool = False  # DEF-15: a failed parse whose bytes are kept — `POST …/reparse` can retry it
    # PRE-05 (M14): the analysis names a document the reader no longer sees (access revoked or deleted); everything it
    # derived from documents is withheld — only the reader's own file (path, size, status, decisions) stays.
    withheld: bool = False


class ItemDetail(ItemSummary):
    checksum_sha256: str
    diagnostics: list[Diagnostic] = Field(default_factory=list)
    fields: list[FieldSuggestion] = Field(default_factory=list)
    candidate_links: list[CandidateLink] = Field(default_factory=list)
    relation_candidates: list[RelationSuggestion] = Field(default_factory=list)
    decisions: ItemDecisions = Field(default_factory=ItemDecisions)
    body_preview: str = ""  # the extracted text (plain), capped
    preview_html: str = ""  # sanitized HTML rendered by the server; raw bytes are never rendered
    diff: list[dict[str, Any]] | None = None  # UPDATE: the change against the reader's current revision
    diff_stats: dict[str, int] | None = None
    ai_note: str | None = None
    profile: ItemProfile | None = (
        None  # semantic import: the verified profile (None: not analysed by the model)
    )


class BatchCounts(BaseModel):
    total: int = 0
    parsed: int = 0
    invalid: int = 0
    unsupported: int = 0
    duplicate: int = 0
    conflict: int = 0
    updates: int = 0
    excluded: int = 0
    draft_created: int = 0
    draft_failed: int = 0
    withheld: int = 0  # PRE-05: files whose analysis names a document the reader no longer sees


class BatchOut(BaseModel):
    batch_id: str
    state: BatchState
    source_kind: Literal["zip", "files", "folder"]
    created_at: datetime
    expires_at: datetime
    file_count: int
    bytes_total: int
    revision: int
    counts: BatchCounts
    items: list[ItemSummary] = Field(default_factory=list)
    ai_available: bool = False
    index_unchanged: bool = True  # staging never touches the index, the graph or the knowledge base
    # «Готовая документация»: the person states the source texts are already agreed by the team — their NEW
    # documents' drafts get `status: approved` (in force only after review, merge and sync); AI suggestions stay
    # suggestions (docs/KNOWLEDGE_ONBOARDING.md «Пакетное согласование»)
    source_ready: bool = False
    importance_counts: dict[str, int] = Field(default_factory=dict)  # t1…t4 and `none`, files to be imported
    proposal_batch_id: str | None = None  # the proposal batch made of this import's drafts (batch approval)
    ai_run: AiRunOut | None = (
        None  # semantic import: the batch's AI analysis (None: never started, basic mode)
    )


class BatchListItem(BaseModel):
    batch_id: str
    state: BatchState
    created_at: datetime
    expires_at: datetime
    file_count: int
    counts: BatchCounts


class OnboardingCapabilities(BaseModel):
    formats: list[str]
    parsers: dict[str, Literal["available", "unavailable"]]
    upload_mb: int
    expanded_mb: int
    max_files: int
    file_mb: int
    ttl_hours: int
    ai_available: bool
    ai_items_per_batch: int
    # semantic import: whether the AI analysis (profiles + batch review) can run, and its bounds
    ai_semantic_available: bool = False
    ai_concurrency: int = 1
    ai_batch_review_calls: int = 0
    ai_model: str | None = None


class ItemPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    excluded: bool | None = None
    operation: Operation | None = None
    fields: dict[str, Any] | None = None
    selected_links: list[str] | None = Field(default=None, max_length=200)
    # ≤ 25: every relation may bring two new entities, and a draft declares at most 50 (NewDocumentMetadata)
    selected_relations: list[str] | None = Field(default=None, max_length=MAX_SELECTED_RELATIONS)
    relation_reasons: dict[str, str] | None = Field(default=None, max_length=MAX_SELECTED_RELATIONS)
    reviewed: bool | None = None
    selected_entities: list[str] | None = Field(default=None, max_length=50)
    selected_doc_relations: list[str] | None = Field(default=None, max_length=50)

    @field_validator("fields")
    @classmethod
    def _fields(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        unknown = set(value) - set(EDITABLE_FIELDS)
        if unknown:
            raise ValueError(f"not editable: {sorted(unknown)}")
        return value

    @field_validator("relation_reasons")
    @classmethod
    def _reasons(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is None:
            return None
        if any(len(k) > 64 or len(v) > MAX_RELATION_REASON for k, v in value.items()):
            raise ValueError(f"relation reason longer than {MAX_RELATION_REASON} characters")
        return value


class SelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_ids: list[str] = Field(min_length=1, max_length=2000)


class ReparseRequest(BaseModel):
    """DEF-15: retry the parse of failed files whose bytes staging kept (`ItemSummary.retryable`)."""

    model_config = ConfigDict(extra="forbid")

    item_ids: list[str] = Field(min_length=1, max_length=200)
    expected_revisions: dict[str, int] = Field(default_factory=dict, max_length=200)


class PlannedItem(BaseModel):
    item_id: str
    path: str
    operation: Operation  # `skip`: a withheld file (PRE-05), always blocked
    document_id: str | None
    title: str
    template_id: str | None
    related_ids: list[str]
    entity_relations: int = 0  # M10: selected relation declarations written into the draft
    errors: list[Diagnostic] = Field(default_factory=list)
    # non-blocking: no level yet (needed later for the batch approval), no template, unaccepted AI suggestions,
    # unconfirmed relation candidates, a planned / historical state named by the analysis
    warnings: list[Diagnostic] = Field(default_factory=list)
    importance: DocumentImportance | None = None
    doc_status: str | None = None  # `approved` for a NEW document of a ready batch


class BatchPreview(BaseModel):
    batch_id: str
    revision: int
    fingerprint: str
    planned: list[PlannedItem]
    blocked: list[PlannedItem]  # selected but not creatable as is (errors listed)
    skipped: list[ItemSummary]  # not selected, with their state
    creates: int
    updates: int
    index_unchanged: bool = True


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    fingerprint: str = Field(min_length=16, max_length=128)
    item_ids: list[str] = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")


class ConfirmResult(BaseModel):
    batch_id: str
    state: BatchState
    outcomes: dict[str, DraftOutcome]  # item_id → outcome
    created: int
    failed: int
    replayed: bool = False


class SuggestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_ids: list[str] = Field(min_length=1, max_length=10)


AiMode = Literal["ai", "basic"]
RunState = Literal["idle", "running", "pausing", "paused", "stopped", "interrupted", "completed", "cancelled"]
RunPhase = Literal["profiles", "batch_review", "done"]


class AiRunOut(BaseModel):
    """The batch's AI analysis: a background run, one call per file then a bounded batch review. Counts are the
    batch's (every run); `estimate_calls` is the most calls a run started now would make."""

    mode: AiMode = "basic"
    available: bool = False
    state: RunState = "idle"
    phase: RunPhase = "profiles"
    documents: int = 0  # files the analysis covers: parsed, not a duplicate, no likely secret
    done: int = 0  # with a current profile
    failed: int = 0
    pending: int = 0
    stale: int = 0  # profiles made for another text or analysis configuration: redone by the next run
    not_eligible: int = 0  # duplicates, unparsed files, likely secrets: never sent
    calls: int = 0  # physical model calls of the semantic analysis (profiles + batch review)
    batch_review_calls: int = 0
    failures: int = 0
    retries: int = 0
    documents_limit: int = 0  # ONBOARDING_AI_ITEMS: unique files with a successful analysis
    batch_review_limit: int = 0
    concurrency: int = 1
    estimate_calls: int = 0
    stop_code: str | None = None
    reason: str | None = None
    note: str | None = None
    started_at: datetime | None = None
    updated_at: datetime | None = None
    finished_at: datetime | None = None


class AiRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["start", "pause", "cancel"]
    item_ids: list[str] | None = Field(
        default=None, min_length=1, max_length=200
    )  # None: every eligible file


class QuoteRef(BaseModel):
    item_id: str
    path: str
    quote: str = ""


class SemanticEntity(BaseModel):
    entity_id: str  # `be:` — the batch's temporary identity
    key: str | None = None
    kind: str
    kind_label: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    status: Literal["new", "existing", "ambiguous"] = "new"
    existing_id: str | None = None
    documents: list[QuoteRef] = Field(default_factory=list)


class EntityMerge(BaseModel):
    """Two batch entities that MAY be one. Never merged by itself: an alias named by a document or the model's
    verdict is evidence for the person, who accepts or rejects it."""

    merge_id: str
    entity_ids: list[str]
    names: list[str]
    basis: Literal["alias", "similar_name"]
    evidence: list[QuoteRef] = Field(default_factory=list)
    model_verdict: Literal["same", "different", "unclear"] | None = None
    model_reason: str | None = None
    decision: Literal["pending", "accepted", "rejected"] = "pending"


class BatchConflict(BaseModel):
    kind: Literal[
        "negation", "contradiction", "same_name_other_kind", "template_mismatch", "planned_or_historical"
    ]
    message: str
    item_ids: list[str] = Field(default_factory=list)
    relation_ids: list[str] = Field(default_factory=list)
    quotes: list[QuoteRef] = Field(default_factory=list)
    origin: Literal["rules", "batch_review"] = "rules"


class TagGroup(BaseModel):
    tag: str  # canonical form
    kind: str
    count: int
    variants: list[str] = Field(default_factory=list)
    existing: bool = False
    item_ids: list[str] = Field(default_factory=list)


class BatchRelation(RelationSuggestion):
    item_id: str
    path: str


class BatchDocRelation(DocRelationSuggestion):
    item_id: str
    path: str


class SemanticSummary(BaseModel):
    documents: int = 0
    parsed: int = 0
    duplicates: int = 0
    errors: int = 0
    ai_done: int = 0
    ai_failed: int = 0
    ai_pending: int = 0
    types: dict[str, int] = Field(default_factory=dict)
    tags: int = 0
    entities: int = 0
    relations: int = 0
    doc_relations: int = 0
    disputed: int = 0


class SemanticView(BaseModel):
    """The batch as a proposed knowledge structure — candidates only, nothing here is in the index or a graph."""

    batch_id: str
    revision: int
    run: AiRunOut
    summary: SemanticSummary
    entities: list[SemanticEntity] = Field(default_factory=list)
    merges: list[EntityMerge] = Field(default_factory=list)
    relations: list[BatchRelation] = Field(default_factory=list)
    doc_relations: list[BatchDocRelation] = Field(default_factory=list)
    conflicts: list[BatchConflict] = Field(default_factory=list)
    tags: list[TagGroup] = Field(default_factory=list)


class MergeDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["pending", "accepted", "rejected"]
    expected_revision: int = Field(ge=1)


class ModePatch(BaseModel):
    """«Готовая документация» on or off for an already loaded batch: no re-analysis, only drafts created after it."""

    model_config = ConfigDict(extra="forbid")

    source_ready: bool
    expected_revision: int = Field(ge=1)


class ImportanceScope(BaseModel):
    """Which files a bulk level is for: the whole batch (`item_ids` null) or the chosen ones, narrowed by type and
    tags (a filter only: a type never decides a level) and to the files without a level."""

    model_config = ConfigDict(extra="forbid")

    item_ids: list[str] | None = Field(default=None, max_length=2000)
    types: list[str] = Field(default_factory=list, max_length=20)
    tags: list[str] = Field(default_factory=list, max_length=50)
    only_unset: bool = False


class BulkImportanceRequest(BaseModel):
    """The PERSON's level for many files at once. `dry_run` (the default) previews; the apply needs the dry run's
    fingerprint (exactly the files and revisions the person saw). A level already chosen — by the person or in the
    file — is replaced only with `overwrite`."""

    model_config = ConfigDict(extra="forbid")

    level: DocumentImportance | None  # null: «Не определён»
    scope: ImportanceScope = Field(default_factory=ImportanceScope)
    exclude_item_ids: list[str] = Field(default_factory=list, max_length=2000)
    overwrite: bool = False
    dry_run: bool = True
    fingerprint: str | None = Field(default=None, min_length=16, max_length=128)


class ImportanceChange(BaseModel):
    item_id: str
    path: str
    title: str = ""
    doc_type: str | None = None
    previous: DocumentImportance | None = None
    level: DocumentImportance | None = None
    action: Literal["set", "overwrite", "unchanged", "kept", "skipped", "excluded"]
    reason: str | None = None


class BulkImportanceResult(BaseModel):
    dry_run: bool
    level: DocumentImportance | None
    fingerprint: str
    matched: int = 0  # files the scope selects (before the person's exclusions)
    changes: int = 0  # set + overwrite
    overwrites: int = 0
    kept: int = 0  # a level already chosen, kept (no `overwrite`)
    unchanged: int = 0
    skipped: int = 0  # not applicable: an update, excluded / unparsed / duplicate file, a created draft
    excluded: int = 0  # excluded by the person in this operation
    items: list[ImportanceChange] = Field(default_factory=list)
    distribution_before: dict[str, int] = Field(default_factory=dict)
    distribution_after: dict[str, int] = Field(default_factory=dict)
    revision: int = 0


class ProposalBatchRef(BaseModel):
    proposal_batch_id: str


AcceptPart = Literal["fields", "tags", "entities", "relations", "doc_relations"]
ACCEPT_PARTS: tuple[AcceptPart, ...] = ("fields", "tags", "entities", "relations", "doc_relations")


class AcceptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_ids: list[str] = Field(min_length=1, max_length=200)
    parts: list[AcceptPart] = Field(default_factory=lambda: list(ACCEPT_PARTS))
    dry_run: bool = True
    expected_revisions: dict[str, int] | None = None


class AcceptChange(BaseModel):
    part: AcceptPart
    name: str
    label: str
    value: Any = None
    previous: Any = None


class AcceptSkip(BaseModel):
    part: AcceptPart
    name: str
    reason: str


class AcceptItem(BaseModel):
    item_id: str
    path: str
    changes: list[AcceptChange] = Field(default_factory=list)
    skipped: list[AcceptSkip] = Field(default_factory=list)
    revision: int | None = None
    refused: str | None = None


class AcceptResult(BaseModel):
    dry_run: bool
    items: list[AcceptItem] = Field(default_factory=list)
    changes: int = 0
    skipped: int = 0
    refused: int = 0


class PreviewGraph(BaseModel):
    """The PRELIMINARY graph of a batch: its files and entity candidates with the proposed links — not approved
    knowledge, never written to the index or a graph. Shapes follow the graph API (`GraphNodeOut`/`GraphEdgeOut`)."""

    preliminary: Literal[True] = True
    note: str
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)


class SuggestOutcome(BaseModel):
    """What ONE suggest request did, file by file of the request."""

    done: int = 0  # files that got model suggestions in this request
    already_done: int = 0  # files with suggestions from an earlier request: not sent again
    failed: int = 0  # files whose model call ended with an error
    not_sent: int = 0  # files not sent: stopped, batch budget, likely secret, not parsed, batch closed
    calls: int = 0  # physical model calls of this request
    stop_code: str | None = (
        None  # the provider error that stopped the request (limit, authorization, unavailable)
    )
    reason: str | None = None  # why it stopped, and that it can be continued later


class AiUsage(BaseModel):
    """Model use of one batch. `ONBOARDING_AI_ITEMS` limits `documents_done`, never the attempts."""

    documents_done: int = 0  # unique files with model suggestions
    documents_limit: int = 0
    calls: int = 0  # physical model calls, answered or not
    failures: int = 0  # calls that ended with an error
    retries: int = 0  # calls for a file that had been sent before


class SuggestResult(BaseModel):
    batch_id: str
    revision: int
    states: dict[str, AiState]
    note: str | None = None
    outcome: SuggestOutcome = Field(default_factory=SuggestOutcome)
    usage: AiUsage = Field(default_factory=AiUsage)


BatchOut.model_rebuild()  # `ai_run` names AiRunOut, defined after it

__all__ = [
    "EDITABLE_FIELDS",
    "MAX_RELATION_REASON",
    "MAX_SELECTED_RELATIONS",
    "_ID_RE",
    "AcceptChange",
    "AcceptItem",
    "AcceptRequest",
    "AcceptResult",
    "AcceptSkip",
    "AiRunOut",
    "AiRunRequest",
    "AiUsage",
    "BatchConflict",
    "BatchCounts",
    "BatchDocRelation",
    "BatchListItem",
    "BatchOut",
    "BatchPreview",
    "BatchRelation",
    "BulkImportanceRequest",
    "BulkImportanceResult",
    "CandidateLink",
    "ConfirmRequest",
    "ConfirmResult",
    "Diagnostic",
    "DocRelationSuggestion",
    "DraftOutcome",
    "DuplicateRef",
    "EntityMerge",
    "Evidence",
    "ExistingDocRef",
    "FieldSuggestion",
    "ImportanceChange",
    "ImportanceScope",
    "ItemDecisions",
    "ItemDetail",
    "ItemPatch",
    "ItemProfile",
    "ItemSummary",
    "MergeDecisionRequest",
    "ModePatch",
    "OnboardingCapabilities",
    "PlannedItem",
    "PreviewGraph",
    "ProfileEntity",
    "ProfileTag",
    "ProposalBatchRef",
    "QuoteRef",
    "ReparseRequest",
    "SelectionRequest",
    "SemanticEntity",
    "SemanticSummary",
    "SemanticView",
    "SuggestOutcome",
    "SuggestRequest",
    "SuggestResult",
    "TagGroup",
]
