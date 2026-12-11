"""Write-side contracts. Both are gated by explicit feature flags and human review."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from app.domain.models import IntegrationStatus, UserContext
from app.domain.proposals import MergeRequestState


@dataclass(frozen=True)
class ProposalForPublication:
    """Everything a publisher may use. Path and base revision come from the server-side record of
    the document, never from the client."""

    proposal_id: str
    document_id: str
    document_path: str
    base_revision: str  # empty for operation="create"
    proposed_content: str
    reason: str
    document_title: str = ""
    author: str = ""
    additions: int = 0
    deletions: int = 0
    proposal_url: str | None = None  # in-app link for reviewers, when APP_PUBLIC_URL is configured
    operation: Literal["create", "update"] = "update"


@dataclass(frozen=True)
class BatchForPublication:
    """A reviewed BATCH of proposals (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b): one branch, ONE commit carrying every
    member's file as its own action, ONE Merge Request. Paths, operations and base revisions come from the server-side
    records of the member proposals, never from the client."""

    batch_id: str
    title: str
    members: tuple[ProposalForPublication, ...]
    author: str = ""
    batch_url: str | None = None  # in-app link of the batch for reviewers (APP_PUBLIC_URL)
    importance: tuple[tuple[str, int], ...] = ()  # the levels of the batch, for the MR description


@dataclass(frozen=True)
class MergeRequestRef:
    iid: str
    url: str | None
    state: MergeRequestState
    source_branch: str
    target_branch: str
    # GitLab's own record of a MERGED MR (null until merged, and null where the merge method makes none: no merge
    # commit after a fast-forward, no squash commit without squash). Never filled from anything but GitLab's answer.
    merge_commit_sha: str | None = None
    squash_commit_sha: str | None = None


# How GitLab proves that a revision on the knowledge branch is part of a merged MR (DEF-M12-001):
# merge_commit — it is the MR's `merge_commit_sha`; squash_commit — the MR's `squash_commit_sha`;
# merge_request_commit — GitLab relates the commit to this MR and to no other merged MR
# (`GET /projects/:id/repository/commits/:sha/merge_requests`: one of the MR's own commits, e.g. after a fast-forward).
MergeEvidence = Literal["merge_commit", "squash_commit", "merge_request_commit"]


@dataclass(frozen=True)
class PublishResult:
    # created: a new MR; existing: an MR for this proposal already existed (idempotent retry);
    # conflict: the source changed after the base revision, nothing was written.
    state: Literal["created", "existing", "conflict"]
    merge_request: MergeRequestRef | None
    message: str
    # a batch: the member proposals whose file changed (update) or already exists (create) — nothing was written
    conflicts: tuple[str, ...] = ()


class PublicationError(RuntimeError):
    """A write to the canonical store did not complete.

    `uncertain`: the outcome is unknown (e.g. a timeout after the request was sent). Callers must
    not repeat the write blindly; the next attempt inspects the server state first.
    """

    def __init__(self, code: str, message: str, *, uncertain: bool = False, retryable: bool = True) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.uncertain = uncertain
        self.retryable = retryable


# Backwards-compatible name used by earlier code and tests.
PublisherDisabledError = PublicationError


class ProposalPublisher(Protocol):
    """Sends a reviewed proposal to the canonical store's review process (GitLab MR)."""

    enabled: bool

    def branch_for(self, proposal_id: str, document_id: str) -> str | None:
        """Deterministic review branch of a proposal (None when publishing is disabled)."""
        ...

    async def publish_proposal(
        self, proposal: ProposalForPublication, user: UserContext
    ) -> PublishResult: ...

    async def merge_request_state(
        self, proposal_id: str, document_id: str, iid: str | None, *, branch: str | None = None
    ) -> MergeRequestRef | None:
        """What GitLab reports NOW about the proposal's MR (None if there is none). `branch`: the review branch the
        proposal was actually sent on — a member of a batch shares the batch's branch and MR."""
        ...

    def branch_for_batch(self, batch_id: str) -> str | None:
        """Deterministic review branch of a proposal batch (None when publishing is disabled)."""
        ...

    async def publish_batch(self, batch: BatchForPublication, user: UserContext) -> PublishResult:
        """One branch, one multi-file commit (GitLab applies all its actions or none), one MR. Never splits."""
        ...

    async def merged_revision_evidence(
        self, merge_request: MergeRequestRef, revision: str
    ) -> MergeEvidence | None:
        """GitLab's own evidence that `revision` (a commit on the knowledge branch) is part of this MERGED MR, or
        None when GitLab's data does not show it — then the revision is never attributed to the MR (fail closed; text
        equality is no such evidence). Raises `PublicationError` when GitLab cannot be asked (the caller retries)."""
        ...

    async def status(self) -> IntegrationStatus: ...


class ConfluencePublisher(Protocol):
    """Remote side of M5 publication to ONE allowlisted Confluence Data Center space + parent page.

    The publication service decides; this adapter only reads and (when `write_enabled`) writes pages.
    The target space/parent come from configuration — never from a request or a document."""

    enabled: bool  # REST configured: jobs + dry-run (reads)
    write_enabled: bool  # CONFLUENCE_PUBLISH_ENABLED and an allowed profile: create/update pages
    mode: Literal["disabled", "dry_run_only", "write"]
    target_kind: Literal["none", "local", "mock", "real"]
    space_key: str
    parent_id: str
    property_key: str

    def page_url(self, page_id: str) -> str | None: ...

    async def read_space(self) -> dict[str, Any] | None: ...

    async def read_page(self, page_id: str) -> dict[str, Any] | None: ...

    async def find_pages(self, title: str) -> list[dict[str, Any]]: ...

    async def read_marker(self, page_id: str) -> dict[str, Any] | None: ...

    async def create_page(self, title: str, storage: str, marker: dict[str, Any]) -> dict[str, Any]: ...

    async def update_page(self, page_id: str, title: str, storage: str, version: int) -> dict[str, Any]: ...

    async def write_marker(self, page_id: str, marker: dict[str, Any]) -> None: ...

    async def status(self) -> IntegrationStatus: ...
