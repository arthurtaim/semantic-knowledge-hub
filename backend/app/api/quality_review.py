"""M12-G3 «Проверка качества» (docs/DOCUMENT_QUALITY_REVIEW.md): findings a person decides — for a document of the
reader's snapshot or for the text of a change proposal. No route writes a document, a proposal or GitLab. Every route
answers 503 `feature_disabled` while QUALITY_REVIEW_ENABLED=false (applied where the router is included, app/main.py).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request

from app.api.deps import get_container
from app.api.impact import _service as impact_service
from app.api.impact import _tasks as impact_tasks
from app.authz import Action, require
from app.container import Container
from app.domain.models import UserContext
from app.services.impact import ImpactPreview
from app.services.quality_review import (
    FindingDecisionRequest,
    ImpactRunner,
    QualityReview,
    QualityReviewRun,
    QualityReviewState,
)

router = APIRouter(prefix="/api", tags=["documents"])
DocumentId = Annotated[str, Path(min_length=1, max_length=128)]
DraftId = Annotated[str, Path(min_length=1, max_length=64)]
ReviewId = Annotated[str, Path(min_length=1, max_length=64)]
FindingId = Annotated[str, Path(min_length=1, max_length=64)]


def _impact(request: Request, container: Container, user: UserContext) -> ImpactRunner | None:
    """The G2 preview of the same proposal at depth 1, exactly as «Влияние изменений» computes it — or None when that
    feature is off on this stand (then no `possible_impact` finding is made)."""
    if not container.settings.impact_preview_enabled:
        return None
    service, tasks = impact_service(container), impact_tasks(request, container, user)

    async def run(draft_id: str) -> ImpactPreview:
        return await service.for_proposal(user, draft_id, 1, tasks)

    return run


@router.get("/documents/{document_id}/quality-review", response_model=QualityReviewState)
async def document_review_state(
    document_id: DocumentId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> QualityReviewState:
    """Whether the model is available for this document, and the reader's latest review (`stale` if it moved)."""
    return await container.quality_review.state(user, "document", document_id)


@router.post("/documents/{document_id}/quality-review", response_model=QualityReview)
async def review_document(
    document_id: DocumentId,
    payload: QualityReviewRun,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> QualityReview:
    """Review the document at `base_revision`; `409 quality_review_stale_revision` if it moved."""
    return await container.quality_review.run(user, "document", document_id, payload)


@router.get("/drafts/{draft_id}/quality-review", response_model=QualityReviewState)
async def draft_review_state(
    draft_id: DraftId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> QualityReviewState:
    return await container.quality_review.state(user, "draft", draft_id)


@router.post("/drafts/{draft_id}/quality-review", response_model=QualityReview)
async def review_draft(
    draft_id: DraftId,
    payload: QualityReviewRun,
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> QualityReview:
    """Review the proposal's current text (404 for a proposal the reader may not read, like a missing one)."""
    return await container.quality_review.run(
        user, "draft", draft_id, payload, impact=_impact(request, container, user)
    )


@router.post("/quality-reviews/{review_id}/findings/{finding_id}/decision", response_model=QualityReview)
async def decide_finding(
    review_id: ReviewId,
    finding_id: FindingId,
    payload: FindingDecisionRequest,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> QualityReview:
    """A person's decision on one finding of their own review. Nothing is written to the document; a review of an
    older revision is `409 quality_review_stale`."""
    return await container.quality_review.decide(user, review_id, finding_id, payload.decision)
