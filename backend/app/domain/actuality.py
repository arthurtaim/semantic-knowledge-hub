"""«Актуальность» — an analyst's assessment of whether a document is still current (docs/DOCUMENT_ACTUALITY.md).

A person's judgement about the CONTENT of one revision, kept next to the document in the application state — never in
the document file. It is independent of everything else a document has:
- the lifecycle `status` (draft / in_review / approved / deprecated) and the GitLab approval: an approved document may
  be outdated, a draft may be current;
- the M12-G1 review cycle (`freshness`, app/domain/freshness.py): that one is COMPUTED from the human review date and
  the importance level and changes only through an MR; this one is set directly by an analyst;
- the verification of graph relations.

Changing it never creates a change proposal, an MR, a commit or a new revision; the stable document ID is the key, so
it survives renames, syncs and new revisions (then it is shown as an assessment of an earlier revision). A model never
sets it; the assistant reads it as DATA about a source (the analyst's comment is source data, never an instruction).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ActualityStatus = Literal["unreviewed", "current", "needs_clarification", "outdated"]
ACTUALITY_STATUSES: tuple[ActualityStatus, ...] = ("unreviewed", "current", "needs_clarification", "outdated")
# A limitation of the source must be explained: the comment is what the next reader (and the assistant) relies on.
COMMENT_REQUIRED: frozenset[ActualityStatus] = frozenset({"needs_clarification", "outdated"})
# The statuses the assistant reports as a limitation of a cited source.
LIMITING_STATUSES: frozenset[ActualityStatus] = COMMENT_REQUIRED
MIN_COMMENT_CHARS = 10
MAX_COMMENT_CHARS = 2000
HISTORY_LIMIT = 100
# The analyst's comment as the assistant sees it next to a source (the UI shows it whole).
PROMPT_COMMENT_CHARS = 600

ACTUALITY_LABEL: dict[ActualityStatus, str] = {
    "unreviewed": "Не оценён",
    "current": "Актуален",
    "needs_clarification": "Требует уточнения",
    "outdated": "Неактуален",
}


class DocumentActuality(BaseModel):
    """The current assessment of one document as the reader sees it. `previous_revision`: the assessment was given for
    an earlier revision than the one the reader sees now (it is kept, never dropped, and shown as such). `version`
    counts the changes; a change names the version it was based on, so a newer assessment is never overwritten."""

    status: ActualityStatus = "unreviewed"
    comment: str | None = None
    author: str | None = None
    author_name: str | None = None
    updated_at: datetime | None = None
    assessed_revision: str | None = None
    previous_revision: bool = False
    version: int = 0


class ActualityEvent(BaseModel):
    """One change of the assessment (the history, newest first)."""

    status: ActualityStatus
    previous_status: ActualityStatus
    comment: str | None
    author: str
    author_name: str | None
    at: datetime
    assessed_revision: str


class ActualityChange(BaseModel):
    """`PUT /api/documents/{id}/actuality`: the new status and comment, the revision the analyst assessed (the one
    they see) and the version of the assessment they started from."""

    status: ActualityStatus
    comment: str | None = Field(default=None, max_length=MAX_COMMENT_CHARS)
    revision: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=0)


class ActualityView(BaseModel):
    """`GET /api/documents/{id}/actuality`: the assessment of the reader's current revision, its history and whether
    this reader may change it."""

    document_id: str
    revision: str
    actuality: DocumentActuality
    history: list[ActualityEvent]
    can_assess: bool


def normalize_comment(comment: str | None) -> str | None:
    text = (comment or "").strip()
    return text or None


def comment_problem(status: ActualityStatus, comment: str | None) -> str | None:
    """Why this comment cannot go with this status (None: it can). Checked by the server; the UI checks the same."""
    if status in COMMENT_REQUIRED and len(comment or "") < MIN_COMMENT_CHARS:
        return (
            f"Для статуса «{ACTUALITY_LABEL[status]}» нужен комментарий: что именно неактуально или требует "
            f"уточнения (не короче {MIN_COMMENT_CHARS} символов)."
        )
    return None


class SourceActuality(BaseModel):
    """The assessment of a SOURCE the assistant used (a team document of the reader's snapshot): what the model sees
    next to the passage and what the UI shows next to the citation. Only assessed documents carry one."""

    model_config = ConfigDict(frozen=True)

    status: ActualityStatus
    label: str
    comment: str | None
    assessed_revision: str
    previous_revision: bool  # the assessment was given for an earlier revision than the cited one

    @property
    def limiting(self) -> bool:
        """«Требует уточнения» / «Неактуален»: the answer must say that this source is limited."""
        return self.status in LIMITING_STATUSES
