"""M12-G1 «Актуальность»: the freshness of one document and «Подтвердить актуальность» (docs/DOCUMENT_FRESHNESS.md).

There is no route that writes a review date into a document: the confirmation is a change proposal that goes through
the normal review, the GitLab MR, the merge and the sync. Every route answers 503 `feature_disabled` while
FRESHNESS_ENABLED=false (applied where the router is included, app/main.py).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response

from app.api.deps import get_container
from app.authz import Action, require
from app.container import Container
from app.domain.models import UserContext
from app.domain.proposals import ProposalDetail
from app.services.freshness_confirm import FreshnessConfirm, FreshnessDetail, FreshnessService

router = APIRouter(prefix="/api", tags=["documents"])
DocumentId = Annotated[str, Path(min_length=1, max_length=128)]


def _service(container: Container) -> FreshnessService:
    return FreshnessService(container.knowledge, container.proposals, container.repository)


@router.get("/documents/{document_id}/freshness", response_model=FreshnessDetail)
async def document_freshness(
    document_id: DocumentId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> FreshnessDetail:
    """The freshness of the reader's current revision (a hidden document is 404 exactly like a missing one)."""
    return await _service(container).detail(user, document_id)


@router.post(
    "/documents/{document_id}/freshness/confirm",
    response_model=ProposalDetail,
    status_code=201,
    responses={
        200: {"model": ProposalDetail, "description": "The same open confirmation (a repeated request)."}
    },
)
async def confirm_freshness(
    document_id: DocumentId,
    payload: FreshnessConfirm,
    response: Response,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> ProposalDetail:
    """A change proposal (status `draft`) based on `base_revision` that changes ONLY `reviewed_at` (201). The same
    request again while it is open returns it (200); another confirmation of the revision while one is open is 409
    `freshness_confirmation_open` with its id."""
    proposal, created = await _service(container).confirm(user, document_id, payload)
    if not created:
        response.status_code = 200
    return proposal
