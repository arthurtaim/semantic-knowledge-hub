"""M12-G2 «Влияние изменений» (docs/DOCUMENT_IMPACT.md): a read-only preview of what a proposed text of a document may
affect — for a text being edited (`POST /api/documents/{id}/impact`) or for a change proposal
(`GET /api/drafts/{id}/impact`). Nothing is written. Every route answers 503 `feature_disabled` while
IMPACT_PREVIEW_ENABLED=false (applied where the router is included, app/main.py).
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.api.deps import get_container
from app.api.work import work_principal
from app.authz import Action, require
from app.container import Container
from app.domain.models import UserContext
from app.errors import ApiError
from app.services.impact import ImpactPreview, ImpactRequest, ImpactService, TasksProvider, TasksState
from app.work.links import DocumentScope
from app.work.models import DocumentTaskRef
from app.work.permissions import WorkAccessMode

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["documents"])
DocumentId = Annotated[str, Path(min_length=1, max_length=128)]
DraftId = Annotated[str, Path(min_length=1, max_length=64)]


def _service(container: Container) -> ImpactService:
    settings = container.settings
    return ImpactService(
        container.knowledge,
        container.proposals,
        graph_builder=container.entity_graph.builder if settings.entity_graph_enabled else None,
        max_document_bytes=settings.max_document_bytes,
    )


def _tasks(request: Request, container: Container, user: UserContext) -> TasksProvider:
    """The document's tasks exactly as its «Задачи» back-links show them: only projects this reader may view, link states
    against the preview's snapshot. For a document that does not exist yet (`None`) nothing can link to it — only the
    state of the task system is said."""

    async def provider(
        document_id: str | None, snapshot: KnowledgeSnapshot, generation: str
    ) -> tuple[TasksState, list[DocumentTaskRef]]:
        if container.work.gate.mode == WorkAccessMode.disabled:
            return "disabled", []
        if not container.policy.allows(user, Action.view_tasks):
            return "not_permitted", []
        try:
            principal = await work_principal(request, container, user, with_documents=False)
            if document_id is None:
                return "available", []
            # the documents of the preview's own snapshot — never a newer one read meanwhile (DEF-M12-014); the route
            # requires `read_knowledge`, so this is exactly what `reader_documents` would give for that snapshot
            principal = replace(principal, documents=DocumentScope.from_snapshot(snapshot, generation))
            return "available", container.work.document_tasks(principal, document_id).items
        except ApiError as exc:
            if exc.status_code in (401, 403):
                return "not_permitted", []
            logger.warning("impact: tasks unavailable (%s)", exc.code)
            return "unavailable", []

    return provider


@router.post("/documents/{document_id}/impact", response_model=ImpactPreview)
async def document_impact(
    document_id: DocumentId,
    payload: ImpactRequest,
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> ImpactPreview:
    """What `proposed_content` (based on `base_revision`) may affect. `409 impact_stale_revision` if the document moved."""
    return await _service(container).for_document(
        user, document_id, payload, _tasks(request, container, user)
    )


@router.get("/drafts/{draft_id}/impact", response_model=ImpactPreview)
async def draft_impact(
    draft_id: DraftId,
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
    depth: Annotated[int, Query(ge=1, le=2)] = 1,
) -> ImpactPreview:
    """The same preview for a change proposal the reader may read (404 otherwise, like a missing one)."""
    return await _service(container).for_proposal(user, draft_id, depth, _tasks(request, container, user))
