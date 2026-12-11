"""Proposal batches — batch approval and ONE GitLab Merge Request (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b).

The same rights as for one proposal: grouping drafts is `create_proposal`, the approval (each member's «Готово к
ревью») is `review_proposal`, the GitLab write and the status check are `submit_proposal`. A batch with a member the
reader may not read answers exactly like an unknown batch (404). None of these routes changes a knowledge document:
knowledge changes only after the reviewers' merge in GitLab and the sync."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from app.api.deps import get_container
from app.authz import Action, require
from app.container import Container
from app.domain.models import UserContext
from app.domain.proposal_batches import (
    ApproveRequest,
    BatchCheck,
    CreateBatchRequest,
    MemberEditRequest,
    MemberEditResult,
    MembersPatch,
    ProposalBatchListItem,
    ProposalBatchOut,
)

router = APIRouter(prefix="/api/proposal-batches", tags=["proposal-batches"])
BatchId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]
Box = Annotated[Container, Depends(get_container)]


@router.get("", response_model=list[ProposalBatchListItem])
async def list_batches(
    container: Box, user: Annotated[UserContext, Depends(require(Action.read_knowledge))]
) -> list[ProposalBatchListItem]:
    return await container.proposal_batches.list_batches(user)


@router.post("", response_model=ProposalBatchOut, status_code=201)
async def create_batch(
    payload: CreateBatchRequest,
    container: Box,
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> ProposalBatchOut:
    """Group compatible drafts (draft / «Готово к ревью», no other active batch, one change per document)."""
    return await container.proposal_batches.create(user, payload)


@router.get("/{batch_id}", response_model=ProposalBatchOut)
async def get_batch(
    batch_id: BatchId, container: Box, user: Annotated[UserContext, Depends(require(Action.read_knowledge))]
) -> ProposalBatchOut:
    return await container.proposal_batches.get(user, batch_id)


@router.get("/{batch_id}/check", response_model=BatchCheck)
async def check_batch(
    batch_id: BatchId, container: Box, user: Annotated[UserContext, Depends(require(Action.read_knowledge))]
) -> BatchCheck:
    """The summary preview: blocking errors apart from warnings, counts, importance, accepted metadata and semantics,
    files — bound to the exact texts and revisions by `fingerprint` (side-effect free)."""
    return await container.proposal_batches.check(user, batch_id)


@router.patch("/{batch_id}/members", response_model=ProposalBatchOut)
async def update_members(
    batch_id: BatchId,
    payload: MembersPatch,
    container: Box,
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> ProposalBatchOut:
    """Exclude or add drafts (`expected_version`); any change resets an approval: the new set is approved anew."""
    return await container.proposal_batches.update_members(user, batch_id, payload)


@router.post("/{batch_id}/importance", response_model=MemberEditResult)
async def bulk_importance(
    batch_id: BatchId,
    payload: MemberEditRequest,
    container: Box,
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> MemberEditResult:
    """The person's level T1–T4 (or «Не определён», `level: null`) for many NEW documents' drafts of an open batch:
    `dry_run` (default) previews, the apply needs its fingerprint — all drafts or none; a chosen level is replaced only
    with `overwrite`."""
    return await container.proposal_batches.edit_members(user, batch_id, "importance", payload)


@router.post("/{batch_id}/source-ready", response_model=MemberEditResult)
async def source_ready(
    batch_id: BatchId,
    payload: MemberEditRequest,
    container: Box,
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> MemberEditResult:
    """«Готовая документация» for the NEW documents' drafts of an open batch: `status: approved` in their text — in
    force only after review, merge and sync; the model's hypotheses are not accepted by it. Preview first, as above."""
    return await container.proposal_batches.edit_members(user, batch_id, "source_ready", payload)


@router.post("/{batch_id}/approve", response_model=ProposalBatchOut)
async def approve_batch(
    batch_id: BatchId,
    payload: ApproveRequest,
    container: Box,
    user: Annotated[UserContext, Depends(require(Action.review_proposal))],
) -> ProposalBatchOut:
    """ONE action: «Готово к ревью» for every member, recorded per member with the batch as the shared operation —
    exactly the checked texts and revisions (`fingerprint`), all members or none."""
    return await container.proposal_batches.approve(user, batch_id, payload)


@router.post("/{batch_id}/submit", response_model=ProposalBatchOut)
async def submit_batch(
    batch_id: BatchId, container: Box, user: Annotated[UserContext, Depends(require(Action.submit_proposal))]
) -> ProposalBatchOut:
    """One branch, ONE multi-file commit and ONE Merge Request. Idempotent: a repeat finds the same commit and MR."""
    return await container.proposal_batches.submit(user, batch_id)


@router.post("/{batch_id}/refresh-status", response_model=ProposalBatchOut)
async def refresh_batch(
    batch_id: BatchId, container: Box, user: Annotated[UserContext, Depends(require(Action.submit_proposal))]
) -> ProposalBatchOut:
    """GitLab's state of the batch's MR; after the merge, one sync and each member's merged revision."""
    return await container.proposal_batches.refresh(user, batch_id)
