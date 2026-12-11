"""Proposal batches — batch approval and ONE GitLab Merge Request (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b).

A batch is a named group of ordinary draft proposals (from a bulk import or chosen in «Предложения»). It adds no
knowledge and no second lifecycle: every member stays a proposal with its own id, document id, revision, history and
status. The batch only lets a person (1) check the group at once — blocking errors apart from warnings, bound to the
exact revisions and texts by a fingerprint, (2) approve it in one action — a «Готово к ревью» decision recorded for
EVERY member with the batch as the shared operation, and (3) send it as ONE branch, ONE commit (GitLab applies every
file or none) and ONE Merge Request. Merge stays the reviewers' decision in GitLab; knowledge changes only after the
merge and the sync.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.importance import DocumentImportance
from app.domain.proposals import MergeRequestState, ProposalOperation, ProposalStatus

ProposalBatchState = Literal[
    "open",  # members can be added or excluded; not approved (or changed since the approval)
    "approved",  # the person approved exactly the checked content (fingerprint); not sent yet
    "submitting",  # the one commit / MR is being written (guards against a double submit)
    "submitted",  # the MR exists — review and merge happen in GitLab
    "submission_failed",  # nothing or not everything confirmed; `uncertain`: the next submit inspects GitLab first
    "conflict",  # a member's file changed or exists in GitLab: nothing written; exclude or redo it, approve again
    "merged",  # GitLab confirmed the merge of the batch's MR
    "closed",  # the MR was closed without a merge (a reviewers' decision)
]
BatchOrigin = Literal["import", "drafts"]
IssueSeverity = Literal["error", "warning"]

# Batch size bounds (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b): GitLab ≥ 18.7 caps a commit request at 300 MB and throttles
# requests over 20 MB; the configured bounds stay well below both, and a batch is never split silently.
DEFAULT_MAX_FILES = 200
DEFAULT_MAX_BYTES = 10 * 1024 * 1024
MAX_MEMBERS = 500


class BatchIssue(BaseModel):
    severity: IssueSeverity
    code: str
    message: str
    proposal_id: str | None = None
    document_id: str | None = None


class BatchMember(BaseModel):
    """One member: the facts of its proposal and what its stored text says (accepted metadata and semantics)."""

    proposal_id: str
    document_id: str
    document_title: str
    document_path: str
    operation: ProposalOperation
    status: ProposalStatus
    origin: str
    author: str
    additions: int = 0
    deletions: int = 0
    importance: DocumentImportance | None = None
    doc_status: str | None = None  # `status:` of the text (approved only after the merge)
    doc_type: str | None = None
    template_id: str | None = None
    owner: str | None = None
    tags: list[str] = Field(default_factory=list)
    entities: int = 0  # `entities:` declared by the text
    entity_relations: int = 0  # `entity_relations:` declared by the text (with their quotes)
    relations: int = 0  # typed links to documents (`relations:`)
    related: int = 0  # `related_ids`
    errors: list[BatchIssue] = Field(default_factory=list)
    warnings: list[BatchIssue] = Field(default_factory=list)
    merge_request_state: MergeRequestState | None = None
    merged_revision: str | None = None


class ExcludedMember(BaseModel):
    proposal_id: str
    document_id: str
    document_title: str
    excluded_at: datetime
    excluded_by: str


class BatchSummary(BaseModel):
    members: int = 0
    creates: int = 0
    updates: int = 0
    excluded: int = 0
    importance: dict[str, int] = Field(default_factory=dict)  # t1…t4 and "none"
    errors: int = 0
    warnings: int = 0
    entities: int = 0
    entity_relations: int = 0
    relations: int = 0
    bytes: int = 0


class BatchMergeRequest(BaseModel):
    iid: str | None = None
    url: str | None = None
    state: MergeRequestState | None = None
    source_branch: str | None = None
    target_branch: str | None = None
    checked_at: datetime | None = None


class ProposalBatchOut(BaseModel):
    id: str
    title: str
    origin: BatchOrigin
    source_batch_id: str | None = None  # the bulk-import batch the drafts came from
    state: ProposalBatchState
    author: str
    created_at: datetime
    updated_at: datetime
    version: int  # moves on every change of the membership; an approval is bound to it
    approved_by: str | None = None
    approved_at: datetime | None = None
    branch_name: str | None = None
    merge_request: BatchMergeRequest | None = None
    error_code: str | None = None
    error_message: str | None = None
    uncertain: bool = False
    members: list[BatchMember] = Field(default_factory=list)
    excluded: list[ExcludedMember] = Field(default_factory=list)
    max_files: int = DEFAULT_MAX_FILES
    max_bytes: int = DEFAULT_MAX_BYTES
    publisher_enabled: bool = False
    can_approve: bool = False
    can_submit: bool = False
    can_refresh: bool = False
    can_edit_members: bool = False


class BatchCheck(BaseModel):
    """The summary preview: side-effect free, bound to the exact texts and revisions (`fingerprint`)."""

    batch_id: str
    version: int
    fingerprint: str
    checked_at: datetime
    summary: BatchSummary
    members: list[BatchMember]
    batch_errors: list[BatchIssue] = Field(default_factory=list)  # rights, size, an empty batch
    approvable: bool = False  # no blocking error and the right to approve
    may_submit: bool = False  # the right to send to GitLab


class ProposalBatchListItem(BaseModel):
    id: str
    title: str
    origin: BatchOrigin
    state: ProposalBatchState
    members: int
    created_at: datetime
    updated_at: datetime
    merge_request_url: str | None = None


class CreateBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal_ids: list[str] = Field(min_length=1, max_length=MAX_MEMBERS)
    title: str | None = Field(default=None, max_length=200)


class MembersPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    exclude: list[str] = Field(default_factory=list, max_length=MAX_MEMBERS)
    add: list[str] = Field(default_factory=list, max_length=MAX_MEMBERS)


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    fingerprint: str = Field(min_length=16, max_length=128)


MemberEditKind = Literal["importance", "source_ready"]
MemberEditAction = Literal["set", "overwrite", "unchanged", "kept", "skipped", "excluded"]


class MemberEditRequest(BaseModel):
    """The PERSON's change of many drafts of an open batch in one operation (docs/KNOWLEDGE_ONBOARDING.md §11):
    a level T1–T4 (or «Не определён») or «Готовая документация» (`status: approved` for new documents). Only the
    front matter line changes, through the drafts' own compare-and-set. `dry_run` (the default) previews; the apply
    needs its fingerprint and changes every draft or none. A level already chosen is replaced only with `overwrite`."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    level: DocumentImportance | None = None  # importance only; null: «Не определён»
    proposal_ids: list[str] | None = Field(default=None, max_length=MAX_MEMBERS)  # null: every member
    exclude: list[str] = Field(default_factory=list, max_length=MAX_MEMBERS)
    only_unset: bool = False
    overwrite: bool = False
    dry_run: bool = True
    fingerprint: str | None = Field(default=None, min_length=16, max_length=128)


class MemberEditChange(BaseModel):
    proposal_id: str
    document_id: str
    document_title: str
    previous: str | None = None  # the level or the document status now
    value: str | None = None
    action: MemberEditAction
    reason: str | None = None


class MemberEditResult(BaseModel):
    kind: MemberEditKind
    dry_run: bool
    value: str | None = None
    fingerprint: str
    matched: int = 0  # members the scope selects (before the person's exclusions)
    changes: int = 0  # set + overwrite
    overwrites: int = 0
    kept: int = 0
    unchanged: int = 0
    skipped: int = 0
    excluded: int = 0
    items: list[MemberEditChange] = Field(default_factory=list)
    distribution_before: dict[str, int] = Field(default_factory=dict)  # importance: t1…t4 and "none"
    distribution_after: dict[str, int] = Field(default_factory=dict)
    version: int = 0
