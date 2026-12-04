"""M12-G5 «История решений» (docs/DECISION_HISTORY.md): read-only, from the reader's snapshot and the strict
merge-request match. Answers 503 `feature_disabled` while DECISION_HISTORY_ENABLED=false (applied where the router is
included, app/main.py)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from app.api.deps import get_container
from app.authz import Action, require
from app.container import Container
from app.domain.models import UserContext
from app.services.decision_history import DecisionHistory, DecisionHistoryService

router = APIRouter(prefix="/api", tags=["documents"])
DocumentId = Annotated[str, Path(min_length=1, max_length=128)]


@router.get("/documents/{document_id}/decisions", response_model=DecisionHistory)
async def document_decisions(
    document_id: DocumentId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> DecisionHistory:
    """Decisions, replacements and the merge request of the current revision (a hidden document is 404 exactly like
    a missing one; nothing is written)."""
    service = DecisionHistoryService(container.knowledge, container.links, container.proposals)
    return await service.history(user, document_id)
