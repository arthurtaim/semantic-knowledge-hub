"""«Актуальность» of one document and «Подтвердить актуальность» (M12-G1, docs/DOCUMENT_FRESHNESS.md).

A person confirms that they re-read a SPECIFIC revision. The confirmation is never written directly: it is an ordinary
change proposal built from the document's CURRENT file in the reader's snapshot with ONLY the `reviewed_at` line
replaced or inserted (app/domain/frontmatter_edit.py), so the GitLab diff shows exactly that line. It then follows the
normal path — check → «Готово к ревью» → GitLab Draft MR → human merge → sync. Until then the catalog keeps showing
the old date: a click in SKH is not a GitLab confirmation. The base revision and the policy the person saw are checked
(409), the status never changes. One open confirmation per revision: a repeated one returns it, a different one is 409
with a pointer to it (DEF-M12-011); another open proposal of the document does not block (docs/DOCUMENT_FRESHNESS.md
§4.1).
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.adapters.knowledge.base import (
    DocumentNotFoundError,
    DuplicateDocumentIdError,
    KnowledgeRepository,
)
from app.domain.freshness import REVIEW_CYCLE_STATUSES, DocumentFreshness, FreshnessPolicy
from app.domain.frontmatter_edit import FrontmatterLayoutError, key_only_change, set_frontmatter_value
from app.domain.importance import DocumentImportance
from app.domain.models import DocStatus, DocumentRecord, UserContext
from app.domain.proposals import DraftCreate, ProposalDetail
from app.domain.schema import FrontmatterError, is_valid_document_id
from app.errors import ApiError
from app.services.knowledge import KnowledgeService
from app.services.proposals import ProposalService

logger = logging.getLogger("skh.freshness")

REVIEWED_AT_KEY = "reviewed_at"
# Where a missing `reviewed_at` line goes: after the first of these keys the file has.
REVIEWED_AT_ANCHORS = ("updated_at", "owner", "status")


class FreshnessPolicyView(BaseModel):
    version: str
    days: dict[str, int]
    general_limit_days: int


class FreshnessDetail(BaseModel):
    """`GET /api/documents/{id}/freshness`: the evaluation of the reader's current revision and the policy behind it."""

    document_id: str
    title: str
    status: DocStatus
    importance: DocumentImportance | None
    owner: str
    revision: str
    freshness: DocumentFreshness
    policy: FreshnessPolicyView
    # Always false: overdue never changes `status` — a person does, through an MR.
    status_changes_automatically: bool = False


class FreshnessConfirm(BaseModel):
    """`POST /api/documents/{id}/freshness/confirm` — «Подтвердить актуальность»: a change proposal that sets ONLY
    `reviewed_at` of the revision the person read (`base_revision`) under the policy they saw (`policy_version`)."""

    model_config = ConfigDict(extra="forbid")

    base_revision: str = Field(min_length=1, max_length=128)
    policy_version: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=3, max_length=1500)
    reviewed_at: date | None = None  # the day of the human review; default: today (UTC)


def policy_view(policy: FreshnessPolicy) -> FreshnessPolicyView:
    return FreshnessPolicyView(
        version=policy.version, days=dict(policy.days), general_limit_days=policy.general_limit_days
    )


def confirmation_reason(before: date | None, after: date, reason: str) -> str:
    """The proposal's reason (and so the MR title and description): the change first, then the person's words."""
    was = before.isoformat() if before else "дата не указана"
    return (
        f"Подтверждение актуальности: проверено {after.isoformat()} (было {was}). Причина: {reason.strip()}"
    )


class FreshnessService:
    def __init__(
        self, knowledge: KnowledgeService, proposals: ProposalService, repository: KnowledgeRepository
    ) -> None:
        self._knowledge = knowledge
        self._proposals = proposals
        self._repository = repository

    async def _document(self, user: UserContext, document_id: str) -> DocumentRecord:
        if not is_valid_document_id(document_id):
            raise ApiError(400, "invalid_document_id", "Некорректный идентификатор документа.")
        try:
            return await self._repository.get_document(document_id, user)
        except DocumentNotFoundError as exc:
            raise ApiError(404, "document_not_found", f"Документ {document_id} не найден.") from exc
        except DuplicateDocumentIdError as exc:
            raise ApiError(
                422, "duplicate_document_id", f"Идентификатор {document_id} неоднозначен: несколько файлов."
            ) from exc

    async def _evaluated(self, user: UserContext, doc: DocumentRecord) -> DocumentFreshness:
        snapshot = await self._knowledge.snapshot(user)
        stale = doc.id.lower() in self._knowledge.stale_ids(snapshot)
        fresh = self._knowledge.freshness(doc, stale=stale)
        if fresh is None:  # the routes are gated; this is a programming error, not a user state
            raise ApiError(503, "feature_disabled", "«Актуальность документов» выключена на этом стенде.")
        return fresh

    async def detail(self, user: UserContext, document_id: str) -> FreshnessDetail:
        doc = await self._document(user, document_id)
        return FreshnessDetail(
            document_id=doc.id,
            title=doc.title,
            status=doc.status,
            importance=doc.importance,
            owner=doc.owner,
            revision=doc.revision,
            freshness=await self._evaluated(user, doc),
            policy=policy_view(self._knowledge.freshness_policy),
        )

    async def confirm(
        self, user: UserContext, document_id: str, req: FreshnessConfirm
    ) -> tuple[ProposalDetail, bool]:
        """(the change proposal — operation `update`, status `draft` when new —, whether it was created now). The
        document is never modified here."""
        doc = await self._document(user, document_id)
        if req.base_revision != doc.revision:
            raise ApiError(
                409,
                "revision_conflict",
                "Документ изменился после того, как вы его открыли: подтверждение не создано. Обновите документ, "
                "перечитайте текущую ревизию и подтвердите ещё раз.",
                {"current_revision": doc.revision, "base_revision": req.base_revision},
            )
        policy = self._knowledge.freshness_policy
        if req.policy_version != policy.version:
            raise ApiError(
                409,
                "freshness_policy_changed",
                "Правила актуальности изменились после того, как вы открыли документ. Обновите страницу и "
                "проверьте сроки ещё раз.",
                {"current_policy_version": policy.version, "policy_version": req.policy_version},
            )
        if doc.status.value not in REVIEW_CYCLE_STATUSES:
            raise ApiError(
                422,
                "freshness_not_applicable",
                "Подтверждать актуальность можно у утверждённого документа или документа на ревью. Черновик "
                "правят напрямую, устаревший документ выведен из работы.",
            )
        today = self._knowledge.today()
        reviewed_at = req.reviewed_at or today
        if reviewed_at > today:
            raise ApiError(
                422,
                "review_date_future",
                f"Дата проверки {reviewed_at.isoformat()} ещё не наступила (сегодня по UTC {today.isoformat()}).",
            )
        if reviewed_at == doc.reviewed_at:
            raise ApiError(
                422,
                "review_date_unchanged",
                f"В документе уже указана дата проверки {reviewed_at.isoformat()}: изменений нет.",
            )
        if not req.reason.strip():
            raise ApiError(422, "invalid_request", "Укажите, что вы проверили: причина не может быть пустой.")
        try:
            proposed = set_frontmatter_value(doc.raw, REVIEWED_AT_KEY, reviewed_at, after=REVIEWED_AT_ANCHORS)
        except FrontmatterLayoutError as exc:
            raise ApiError(422, "freshness_layout_unsupported", exc.message) from exc
        except FrontmatterError as exc:
            raise ApiError(
                422, "freshness_invalid_document", f"Метаданные документа не разобрать: {exc.message}"
            ) from exc
        async with self._proposals.unique_proposal_lock:  # the check and the insert are one step: never two
            open_one = self._open_confirmation(doc)
            if open_one is not None:
                row, its_date = open_one
                if row["author"] == user.user_id and its_date == reviewed_at:
                    # A double click or a retried request: the same confirmation, not a second one.
                    return await self._proposals.get(user, row["id"]), False
                raise ApiError(
                    409,
                    "freshness_confirmation_open",
                    f"У этой ревизии документа уже есть открытое подтверждение актуальности (дата проверки "
                    f"{_day(its_date)}). Новое не создано: откройте его — доведите до merge в GitLab или отклоните, "
                    "затем при необходимости подтвердите снова.",
                    {
                        "proposal_id": row["id"],
                        "status": row["status"],
                        "reviewed_at": _day(its_date),
                        "author": row["author"],
                    },
                )
            created = await self._proposals.create(
                user,
                DraftCreate(
                    document_id=doc.id,
                    base_revision=req.base_revision,
                    proposed_content=proposed,
                    reason=confirmation_reason(doc.reviewed_at, reviewed_at, req.reason),
                    origin="manual",
                ),
            )
        logger.info(
            "freshness confirmation proposed document=%s proposal=%s reviewed_at=%s",
            doc.id,
            created.id,
            reviewed_at.isoformat(),
        )
        return created, True

    def _open_confirmation(self, doc: DocumentRecord) -> tuple[Any, Any] | None:
        """(row, its `reviewed_at`) of the oldest open proposal of THIS revision whose only change is `reviewed_at` —
        an open confirmation, also one a person wrote by hand. A confirmation edited into another change is an ordinary
        proposal; one of an older revision can no longer be sent (its base check stops it), so neither blocks."""
        for row in self._proposals.open_update_rows(doc.id):
            if row["base_revision"] != doc.revision:
                continue
            only, value = key_only_change(row["base_content"], row["proposed_content"], REVIEWED_AT_KEY)
            if only:
                return row, value
        return None


def _day(value: Any) -> str:
    return value.isoformat() if isinstance(value, date) else str(value)
