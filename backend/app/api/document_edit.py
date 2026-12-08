"""The unified document editor (docs/UNIFIED_DOCUMENT_EDITOR.md): the form of an existing document's current revision.
Saving goes through the ordinary change drafts (`POST /api/drafts`, `PUT /api/drafts/{id}` with `fields` + `body`)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from app.api.deps import get_container
from app.authz import Action, require
from app.container import Container
from app.domain.document_edit import DocumentEditStart
from app.domain.models import UserContext

router = APIRouter(prefix="/api", tags=["documents"])
DocumentId = Annotated[str, Path(min_length=1, max_length=128)]


@router.get("/documents/{document_id}/edit-view", response_model=DocumentEditStart)
async def document_edit_view(
    document_id: DocumentId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> DocumentEditStart:
    """The form (front matter as read + Markdown body) of the reader's current revision."""
    return await container.proposals.edit_start(user, document_id)
