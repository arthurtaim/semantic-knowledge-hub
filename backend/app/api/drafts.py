"""Reviewable change proposals ("drafts"). None of these routes modify the source document.

Reader isolation (DEF-36): a draft carries document text, so every route that takes a draft id first asks
`ProposalService.readable_row` — someone else's draft of a document the reader cannot see answers exactly like an
unknown id (404 `proposal_not_found`), before anything is read, changed or sent to GitLab. The list is filtered the
same way (`ProposalService.list_proposals`)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response

from app.api.deps import get_container
from app.authz import Action, require
from app.container import Container
from app.domain.models import UserContext
from app.domain.proposals import (
    AuthoringCheckResponse,
    DocumentEditCheckRequest,
    DraftCreate,
    DraftUpdate,
    ProposalDetail,
    ProposalList,
    ProposalStatus,
    RejectRequest,
    SuggestRequest,
    SuggestResponse,
)

router = APIRouter(prefix="/api/drafts", tags=["drafts"])
DraftId = Annotated[str, Path(min_length=1, max_length=64)]


@router.post("", response_model=ProposalDetail, status_code=201)
async def create_draft(
    payload: DraftCreate,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> ProposalDetail:
    return await container.proposals.create(user, payload)


@router.get("", response_model=ProposalList)
async def list_drafts(
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
    status: ProposalStatus | None = None,
    document_id: Annotated[str | None, Query(max_length=128)] = None,
    exclude_own: Annotated[
        bool, Query(description="Leave out the caller's own proposals (the «Ревью» list).")
    ] = False,
    open_only: Annotated[
        bool,
        Query(
            description="Only open proposals: draft, ready_for_review, submitting, submitted_to_gitlab, submission_failed."
        ),
    ] = False,
) -> ProposalList:
    """Filters combine with AND; without them the list is the same as before (newest first)."""
    return await container.proposals.list_proposals(
        user, status, document_id, exclude_own=exclude_own, open_only=open_only
    )


@router.post("/suggest", response_model=SuggestResponse)
async def suggest_draft(
    payload: SuggestRequest,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> SuggestResponse:
    return await container.proposals.suggest(user, payload)


@router.post("/check-edit", response_model=AuthoringCheckResponse)
async def check_edit(
    payload: DocumentEditCheckRequest,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> AuthoringCheckResponse:
    """The unified editor's live check of a change (docs/UNIFIED_DOCUMENT_EDITOR.md): the file the form would propose,
    its validation and the preview. Nothing is stored."""
    return await container.proposals.check_edit(user, payload)


@router.get("/{draft_id}", response_model=ProposalDetail)
async def get_draft(
    draft_id: DraftId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> ProposalDetail:
    return await container.proposals.get(user, draft_id)


@router.put("/{draft_id}", response_model=ProposalDetail)
async def save_draft(
    draft_id: DraftId,
    payload: DraftUpdate,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> ProposalDetail:
    """Save an editable draft (status `draft` only; optimistic `expected_version`)."""
    await container.proposals.readable_row(user, draft_id)
    return await container.proposals.save_draft(user, draft_id, payload)


@router.delete("/{draft_id}", status_code=204)
async def delete_draft(
    draft_id: DraftId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> Response:
    """Delete a draft that never reached GitLab. The content-free audit trail is kept."""
    await container.proposals.readable_row(user, draft_id)
    await container.proposals.delete_draft(user, draft_id)
    return Response(status_code=204)


@router.post("/{draft_id}/reject", response_model=ProposalDetail)
async def reject_draft(
    draft_id: DraftId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.review_proposal))],
    payload: RejectRequest | None = None,
) -> ProposalDetail:
    await container.proposals.readable_row(user, draft_id)
    return await container.proposals.reject(user, draft_id, payload.comment if payload else None)


@router.post("/{draft_id}/mark-ready", response_model=ProposalDetail)
async def mark_ready(
    draft_id: DraftId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.review_proposal))],
) -> ProposalDetail:
    await container.proposals.readable_row(user, draft_id)
    return await container.proposals.mark_ready(user, draft_id)


@router.post("/{draft_id}/submit", response_model=ProposalDetail)
async def submit_draft(
    draft_id: DraftId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.submit_proposal))],
) -> ProposalDetail:
    """Create (or reuse) the GitLab branch, commit and Merge Request. Idempotent and retry-safe."""
    await container.proposals.readable_row(user, draft_id)
    return await container.proposals.submit(user, draft_id)


@router.post("/{draft_id}/open-mr", response_model=ProposalDetail, deprecated=True)
async def open_merge_request(
    draft_id: DraftId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.submit_proposal))],
) -> ProposalDetail:
    """Alias of /submit kept for earlier clients."""
    await container.proposals.readable_row(user, draft_id)
    return await container.proposals.submit(user, draft_id)


@router.post("/{draft_id}/refresh-status", response_model=ProposalDetail)
async def refresh_draft_status(
    draft_id: DraftId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.submit_proposal))],
) -> ProposalDetail:
    """Read the MR state from GitLab; `merged` is recorded only when GitLab reports it."""
    await container.proposals.readable_row(user, draft_id)
    return await container.proposals.refresh_status(user, draft_id)
