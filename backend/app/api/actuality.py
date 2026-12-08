"""«Актуальность»: the analyst's assessment of a document (docs/DOCUMENT_ACTUALITY.md).

Read with the document right; changed with its own right (`assess_actuality`). A change is stored in the application
state only: no change proposal, no MR, no commit, no new revision. A hidden document answers exactly like a missing one.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from app.api.deps import get_container
from app.authz import Action, require
from app.container import Container
from app.domain.actuality import ActualityChange, ActualityView, DocumentActuality
from app.domain.models import UserContext

router = APIRouter(prefix="/api", tags=["documents"])
DocumentId = Annotated[str, Path(min_length=1, max_length=128)]


@router.get("/documents/{document_id}/actuality", response_model=ActualityView)
async def document_actuality(
    document_id: DocumentId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> ActualityView:
    """The assessment of the reader's current revision, its history (newest first) and whether this reader may
    change it."""
    can_assess = container.policy.allows(user, Action.assess_actuality)
    return await container.actuality.view(user, document_id, can_assess=can_assess)


@router.put("/documents/{document_id}/actuality", response_model=DocumentActuality)
async def change_actuality(
    document_id: DocumentId,
    payload: ActualityChange,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.assess_actuality))],
) -> DocumentActuality:
    """Set the status and the comment for the revision the analyst read. `409 revision_conflict`: the document changed
    since; `409 actuality_conflict`: someone changed the assessment since `expected_version`; `422
    actuality_comment_required`: «Требует уточнения» and «Неактуален» need a comment."""
    return await container.actuality.change(user, document_id, payload)
