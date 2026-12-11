"""Models for reviewable change proposals (drafts)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.document_edit import DocumentEditFields
from app.domain.importance import DocumentImportance
from app.domain.models import DocStatus, DocType, SourceType, ValidationIssue

MAX_PROPOSED_CHARS = 512 * 1024
MAX_REASON_CHARS = 2000  # a reason a person types
# A bulk-import draft's reason lists EVERY contested relation of its file with the person's reason (≤ 25 relations ×
# ≤ ~2.4 KB, DEF-16 post-audit); it reaches the MR description in full.
MAX_IMPORT_REASON_CHARS = 64_000


def _check_edit_mode(proposed_content: str | None, fields: object | None, body: str | None) -> None:
    """Exactly one way of saying the new file: the raw text, or the unified editor's form with its body."""
    if (proposed_content is None) == (fields is None):
        raise ValueError(
            "Укажите либо proposed_content (исходный текст), либо fields и body (форма редактора)."
        )
    if fields is not None and body is None:
        raise ValueError("Для формы редактора нужен текст документа (body).")


def _check_reason(reason: str | None, origin: str | None) -> None:
    """Only an import draft (origin `import`) carries a reason longer than a typed one."""
    if reason is not None and origin is not None and origin != "import" and len(reason) > MAX_REASON_CHARS:
        raise ValueError(f"reason longer than {MAX_REASON_CHARS} characters")


class ProposalStatus(StrEnum):
    """Local lifecycle of a proposal. It is deliberately separate from the GitLab MR state:
    `ready_for_review` does not mean an MR exists, and `submitted_to_gitlab` does not mean approval."""

    draft = "draft"  # created; editable decision pending
    ready_for_review = "ready_for_review"  # validated against the current revision; not sent anywhere yet
    submitting = "submitting"  # branch/commit/MR creation in progress (guards against double submit)
    submitted_to_gitlab = "submitted_to_gitlab"  # an MR exists; review and merge happen in GitLab
    merged = "merged"  # set ONLY after GitLab confirmed the MR state `merged`
    rejected = "rejected"  # rejected locally or the MR was closed without merge in GitLab
    conflict = "conflict"  # the source document changed after the base revision; nothing was overwritten
    submission_failed = "submission_failed"  # GitLab write failed; the local proposal is preserved


# Legacy values from stores created by earlier builds (migrated on open).
LEGACY_STATUS_MAP = {"open": "draft", "submitted": "submitted_to_gitlab"}
TERMINAL_STATUSES = frozenset({ProposalStatus.merged, ProposalStatus.rejected, ProposalStatus.conflict})
MergeRequestState = Literal["opened", "merged", "closed", "locked", "unknown"]
# new_document: a `create` proposal whose document does not exist yet (expected before merge);
# id_taken: a document with the proposed ID appeared in the knowledge base before this proposal merged.
# merged_pending_sync: GitLab confirmed the merge, but the knowledge base has not been re-synced yet.
SourceDocumentState = Literal[
    "unchanged",
    "changed_since_base",
    "updated_by_this_proposal",
    "merged_pending_sync",
    # merged, the knowledge base is synced, but the document's current text is not the draft's (changed after the
    # merge, or the MR was amended in GitLab): no revision is attributed to this draft
    "changed_after_merge",
    "missing",
    "new_document",
    "id_taken",
]
# create: a new file in the knowledge base; update: a change of an existing document.
ProposalOperation = Literal["create", "update"]
# «Open»: the proposal is still in progress — it can be edited, reviewed, sent or is waiting in a GitLab MR.
# Everything else is closed for good: merged, rejected (also an MR closed without merge) and conflict (the base
# changed; a new proposal is needed). There is no withdrawn / applied status. GET /api/drafts?open_only=true.
OPEN_STATUSES = frozenset(
    {
        ProposalStatus.draft,
        ProposalStatus.ready_for_review,
        ProposalStatus.submitting,
        ProposalStatus.submitted_to_gitlab,
        ProposalStatus.submission_failed,
    }
)


# external_page: a curation proposal built from an external (Confluence) page — like an AI draft it can never
# be approved by its author; it is a draft that goes through the normal review.
# import: Markdown brought in by a user (with or without YAML) — staged, reviewed like any new document.
ProposalOrigin = Literal["manual", "ai_suggestion", "external_page", "import"]


class DiffLine(BaseModel):
    kind: Literal["context", "add", "remove", "hunk"]
    old_no: int | None = None
    new_no: int | None = None
    text: str


class DiffResult(BaseModel):
    unified: str
    lines: list[DiffLine]
    additions: int
    deletions: int
    changed: bool


class ProposalEvent(BaseModel):
    at: datetime
    actor: str
    action: str
    status: ProposalStatus | None
    operation_id: str | None = None  # the shared operation (a proposal batch) the decision was part of


class DraftCreate(BaseModel):
    """`POST /api/drafts`: a change of an existing document — either the whole file (`proposed_content`, the raw
    editor) or the form of the unified editor (`fields` + `body`, docs/UNIFIED_DOCUMENT_EDITOR.md): the server applies
    the form to the current file, changing nothing the person did not edit."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    base_revision: str = Field(min_length=1, max_length=128)
    proposed_content: str | None = Field(default=None, min_length=1, max_length=MAX_PROPOSED_CHARS)
    fields: DocumentEditFields | None = None
    body: str | None = Field(default=None, max_length=MAX_PROPOSED_CHARS)
    reason: str = Field(min_length=3, max_length=MAX_IMPORT_REASON_CHARS)
    origin: ProposalOrigin = "manual"
    # Idempotency (M8, additive): a repeated request with the same key (same author) returns the draft created.
    client_request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")

    @model_validator(mode="after")
    def _reason_bound(self) -> DraftCreate:
        _check_reason(self.reason, self.origin)
        _check_edit_mode(self.proposed_content, self.fields, self.body)
        return self


class NewDocumentMetadata(BaseModel):
    """Form fields of a new document. The application generates the YAML frontmatter from them."""

    model_config = ConfigDict(extra="forbid")

    # Empty: the backend allocates the next free ID of the template's prefix (exactly once, at creation).
    id: str = Field(default="", max_length=128)
    title: str = Field(min_length=1, max_length=300)
    status: DocStatus = DocStatus.draft
    # Empty: unknown owner, stored as `unassigned` (never invented).
    owner: str = Field(default="", max_length=100)
    tags: list[str] = Field(default_factory=list, max_length=30)
    related_ids: list[str] = Field(default_factory=list, max_length=50)
    source_refs: list[str] = Field(default_factory=list, max_length=50)
    summary: str | None = Field(default=None, max_length=1000)
    # M9/M10 (docs/ENTITY_GRAPH.md): entity declarations written into the generated frontmatter as they are; the
    # document check validates them like a hand-written file. Empty: none (a stored draft keeps its own).
    entities: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    entity_relations: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    # Typed links to other documents (`relations:` of the frontmatter, docs/DOCUMENT_SCHEMA.md): written as they are,
    # validated by the document check like a hand-written file. Empty: none (a stored draft keeps its own).
    relations: dict[str, list[str]] = Field(default_factory=dict, max_length=9)
    # The catalogue section. A document of a template takes the template's type (another value is
    # `422 template_type_mismatch`); a blank document takes this one — on creation `guide` when it is empty,
    # on a save the type it already has. Only the existing `DocType` values (never invented).
    type: DocType | None = None
    # The person's importance level (docs/DOCUMENT_SCHEMA.md): written as `importance:` only when set, never
    # `importance: null`. Optional for a draft; a NEW document needs it before «Готово к ревью» (`importance_required`).
    importance: DocumentImportance | None = None


class NewDocumentDraftCreate(BaseModel):
    """`POST /api/authoring/drafts`: a persistent draft of a NEW document (operation=create).
    Without `template_id`: a BLANK document — free Markdown, no required sections, no `template` in the YAML; a
    template can be applied later (`POST /api/drafts/{id}/apply-template`)."""

    model_config = ConfigDict(extra="forbid")

    template_id: str | None = Field(default=None, min_length=1, max_length=40)
    metadata: NewDocumentMetadata
    body: str = Field(min_length=1, max_length=MAX_PROPOSED_CHARS)
    path: str | None = Field(default=None, max_length=400)
    reason: str = Field(min_length=3, max_length=MAX_IMPORT_REASON_CHARS)
    origin: ProposalOrigin = "manual"
    # Idempotency: a repeated request with the same key (same author) returns the draft already created.
    client_request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")

    @model_validator(mode="after")
    def _reason_bound(self) -> NewDocumentDraftCreate:
        _check_reason(self.reason, self.origin)
        return self


class DraftUpdate(BaseModel):
    """`PUT /api/drafts/{id}`: save an editable draft. `expected_version` guards against lost updates
    (two tabs, two people): a stale version is answered with 409 and nothing is overwritten."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    # the editor sends an import draft's (long) reason back with every save: the import bound, unless `origin` says
    # the draft is typed
    reason: str | None = Field(default=None, min_length=3, max_length=MAX_IMPORT_REASON_CHARS)
    proposed_content: str | None = Field(default=None, min_length=1, max_length=MAX_PROPOSED_CHARS)  # update
    fields: DocumentEditFields | None = None  # update, the unified editor's form (with `body`)
    metadata: NewDocumentMetadata | None = None  # create
    body: str | None = Field(default=None, min_length=1, max_length=MAX_PROPOSED_CHARS)  # create
    path: str | None = Field(default=None, max_length=400)  # create
    origin: ProposalOrigin | None = None

    @model_validator(mode="after")
    def _reason_bound(self) -> DraftUpdate:
        _check_reason(self.reason, self.origin)
        if self.fields is not None:
            _check_edit_mode(self.proposed_content, self.fields, self.body)
        return self


class DocumentEditCheckRequest(BaseModel):
    """`POST /api/drafts/check-edit`: validation + preview of the unified editor's form (nothing is stored). Without
    `proposal_id` the form applies to the current revision (`base_revision` must be it); with it, to that draft."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    base_revision: str = Field(min_length=1, max_length=128)
    proposal_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    fields: DocumentEditFields
    body: str = Field(max_length=MAX_PROPOSED_CHARS)
    origin: ProposalOrigin = "manual"


class AuthoringCheckRequest(BaseModel):
    """Stateless validation + preview of a new document (nothing is stored). No `template_id`: a blank document."""

    model_config = ConfigDict(extra="forbid")

    template_id: str | None = Field(default=None, min_length=1, max_length=40)
    metadata: NewDocumentMetadata
    body: str = Field(min_length=1, max_length=MAX_PROPOSED_CHARS)
    path: str | None = Field(default=None, max_length=400)
    origin: ProposalOrigin = "manual"
    exclude_proposal_id: str | None = Field(default=None, max_length=64)
    # An existing draft is checked against the template version it was created with.
    template_version: int | None = Field(default=None, ge=1, le=1000)


class AuthoringCheckResponse(BaseModel):
    content: str  # the full Markdown file that would be proposed (generated frontmatter + body)
    path: str
    validation: list[ValidationIssue]
    preview_html: str
    id_available: bool
    path_available: bool
    error_count: int
    warning_count: int


class DocumentTemplateInfo(BaseModel):
    id: str
    title: str
    description: str
    doc_type: DocType
    id_prefix: str
    default_tags: list[str]
    sections: list[str]
    skeleton: str
    suggested_id: str
    suggested_path: str
    version: int = 1
    # False: not offered for new documents (still resolvable for its existing drafts, `include_hidden`).
    listed: bool = True
    previous_versions: list[int] = Field(default_factory=list)


class BlankDocumentInfo(BaseModel):
    """`GET /api/authoring/blank`: what the server will generate for a document without a template."""

    id_prefix: str
    suggested_id: str  # preview only: the ID is allocated once, at the first save
    suggested_path: str
    default_type: DocType  # the general section when the person does not choose one


# --- applying a template later (docs/TEMPLATE_HUB.md) -------------------------------------------------------
_TEMPLATE_ID = r"^[a-z][a-z0-9_]{1,40}$"
TemplateSectionState = Literal["matched", "added", "kept", "optional_missing"]


class TemplateApplyPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: str = Field(min_length=2, max_length=41, pattern=_TEMPLATE_ID)


class DraftTemplateApply(BaseModel):
    """Confirm on a draft: the template version and the draft version the person saw in the preview."""

    model_config = ConfigDict(extra="forbid")

    template_id: str = Field(min_length=2, max_length=41, pattern=_TEMPLATE_ID)
    template_version: int = Field(ge=1, le=1000)
    expected_version: int = Field(ge=1)


class DocumentTemplateApply(BaseModel):
    """Confirm on an indexed document: a change proposal is created; the document itself never changes here."""

    model_config = ConfigDict(extra="forbid")

    template_id: str = Field(min_length=2, max_length=41, pattern=_TEMPLATE_ID)
    template_version: int = Field(ge=1, le=1000)
    base_revision: str = Field(min_length=1, max_length=128)
    reason: str | None = Field(default=None, min_length=3, max_length=2000)


class TemplateSectionMapping(BaseModel):
    heading: str
    template_heading: str | None
    state: TemplateSectionState
    required: bool


class TemplateApplyPreview(BaseModel):
    """What applying the template would change. Nothing is stored."""

    target: Literal["draft", "document"]
    document_id: str
    draft_id: str | None = None
    expected_version: int | None = None  # draft: confirm with this `edit_version`
    base_revision: str | None = None  # document: confirm with this revision
    template_id: str
    template_version: int
    template_title: str
    previous_template_id: str | None
    previous_template_version: int | None
    type_before: DocType | None
    type_after: DocType
    sections: list[TemplateSectionMapping]
    content_before: str
    content_after: str
    diff: DiffResult
    changed: bool
    validation: list[ValidationIssue]  # of the result


class ImportanceChange(BaseModel):
    """`POST /api/documents/{id}/importance` — «Изменить важность»: a change proposal that changes ONLY the
    `importance` line of the document's current file (`null` removes it). The document itself never changes here."""

    model_config = ConfigDict(extra="forbid")

    importance: DocumentImportance | None
    reason: str = Field(min_length=3, max_length=1500)
    base_revision: str = Field(min_length=1, max_length=128)


class AiDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1, max_length=300)
    request: str = Field(min_length=3, max_length=2000)
    related_ids: list[str] = Field(default_factory=list, max_length=10)


class AuthoringReferenceInfo(BaseModel):
    document_id: str
    title: str
    revision: str
    status: DocStatus
    source: SourceType
    is_demo: bool


class AuthoringCitationInfo(BaseModel):
    document_id: str
    title: str
    revision: str
    status: DocStatus
    section: str | None
    quote: str


class AiDraftResponse(BaseModel):
    """Result of AI-assisted authoring. It is only a text suggestion: it is not stored, it is not
    a proposal and it never becomes approved by itself."""

    mode: str
    body: str
    references: list[AuthoringReferenceInfo]
    citations: list[AuthoringCitationInfo]  # verified verbatim excerpts with source ID and revision
    unverified_claims: list[str]
    warnings: list[str]
    insufficient_data: bool
    suggested_related_ids: list[str]
    access_scope: str


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str | None = Field(default=None, max_length=2000)


class SuggestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    base_revision: str = Field(min_length=1, max_length=128)
    instruction: str = Field(min_length=3, max_length=2000)


class SuggestResponse(BaseModel):
    document_id: str
    base_revision: str
    proposed_content: str
    mode: str
    warnings: list[str]


class PublicationState(BaseModel):
    state: Literal["local_only", "disabled", "submitted"]
    message: str
    external_url: str | None = None


class MergeRequestInfo(BaseModel):
    """What GitLab reported about the proposal's MR (never inferred locally)."""

    iid: str | None
    url: str | None
    state: MergeRequestState | None
    source_branch: str | None
    target_branch: str | None
    checked_at: datetime | None


class SubmissionInfo(BaseModel):
    attempts: int
    last_attempt_at: datetime | None
    error_code: str | None
    error_message: str | None
    # True when GitLab may have applied a write whose answer was lost (timeout). The next attempt
    # inspects GitLab first and never blindly repeats the write.
    uncertain: bool


class ProposalSummary(BaseModel):
    id: str
    operation: ProposalOperation = "update"
    document_id: str
    document_title: str
    source: SourceType
    status: ProposalStatus
    reason: str
    origin: ProposalOrigin
    author: str
    created_at: datetime
    updated_at: datetime
    base_revision: str
    additions: int
    deletions: int
    error_count: int
    warning_count: int
    merge_request_url: str | None = None
    merge_request_state: MergeRequestState | None = None
    # PRE-05 (M14): the base document of this UPDATE draft is no longer in the reader's snapshot (access revoked or the
    # document deleted — not told apart). Only what the reader created is shown (id, kind, status, dates); the title,
    # the texts, the diff, the reason and the counts are withheld, with one neutral warning. Nothing is deleted.
    withheld: bool = False
    warnings: list[str] = Field(default_factory=list)
    # the proposal batch the draft belongs to (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b): sent to GitLab only with it
    proposal_batch_id: str | None = None


class NewDocumentView(BaseModel):
    """Form view of a `create` proposal (parsed back from the stored Markdown)."""

    metadata: dict[str, object]
    body: str


class ProposalDetail(ProposalSummary):
    document_path: str
    current_revision: str | None
    is_stale: bool
    base_content: str
    proposed_content: str
    validation: list[ValidationIssue]
    diff: DiffResult
    history: list[ProposalEvent]
    review_comment: str | None
    can_mark_ready: bool
    can_reject: bool
    can_submit: bool
    can_refresh_status: bool
    publication: PublicationState
    source_document_state: SourceDocumentState
    branch_name: str | None
    merge_request: MergeRequestInfo | None
    submission: SubmissionInfo
    template_id: str | None = None
    # Template version the draft was created with, and the registry's current version (for the UI hint).
    template_version: int | None = None
    template_current_version: int | None = None
    edit_version: int = 1
    can_edit: bool = False
    can_delete: bool = False
    new_document: NewDocumentView | None = None
    # The unified editor's form of an `update` proposal (docs/UNIFIED_DOCUMENT_EDITOR.md); null when unreadable.
    document_fields: NewDocumentView | None = None
    # Revision of the document in the knowledge base after the confirmed merge and sync.
    merged_revision: str | None = None
    synced_at: datetime | None = None
    # The importance level of the proposed file (null: «Не определён»), and whether a NEW document still needs one
    # before «Готово к ревью» / the GitLab submission (an existing document is never blocked for lacking one).
    importance: DocumentImportance | None = None
    importance_required: bool = False


class ProposalList(BaseModel):
    items: list[ProposalSummary]
    total: int
