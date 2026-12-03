"""«Изменить важность»: a change proposal for the `importance` line of an existing document (docs/API_CONTRACTS.md).

There is no route that writes a level into a document directly: the proposal goes through the normal review, the
GitLab MR, the merge and the sync. A draft of a NEW document saves its level with the draft itself (`PUT /api/drafts`).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from app.api.deps import get_container
from app.authz import Action, require
from app.container import Container
from app.domain.models import UserContext
from app.domain.proposals import ImportanceChange, ProposalDetail
from app.services.importance_change import ImportanceChangeService

router = APIRouter(prefix="/api", tags=["documents"])
DocumentId = Annotated[str, Path(min_length=1, max_length=128)]


@router.post("/documents/{document_id}/importance", response_model=ProposalDetail, status_code=201)
async def propose_importance(
    document_id: DocumentId,
    payload: ImportanceChange,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> ProposalDetail:
    """A change proposal (status `draft`) based on `base_revision` that changes ONLY `importance`."""
    service = ImportanceChangeService(container.proposals, container.repository)
    return await service.propose(user, document_id, payload)
