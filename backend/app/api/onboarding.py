"""M8 knowledge onboarding routes (docs/KNOWLEDGE_ONBOARDING.md). Every route needs `create_proposal` (the same right
as the single-file import); a batch belongs to the server-side actor that uploaded it — another user's batch is 404.
Nothing here writes knowledge, the index or the graph; `confirm` creates ordinary DRAFT proposals."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request

from app.api.deps import get_container
from app.api.multipart import MultipartError, read_form
from app.authz import Action, require
from app.container import Container
from app.domain.models import UserContext
from app.domain.onboarding import (
    AcceptRequest,
    AcceptResult,
    AiRunOut,
    AiRunRequest,
    BatchListItem,
    BatchOut,
    BatchPreview,
    BulkImportanceRequest,
    BulkImportanceResult,
    ConfirmRequest,
    ConfirmResult,
    ItemDetail,
    ItemPatch,
    MergeDecisionRequest,
    ModePatch,
    OnboardingCapabilities,
    PreviewGraph,
    ProposalBatchRef,
    ReparseRequest,
    SelectionRequest,
    SemanticView,
    SuggestRequest,
    SuggestResult,
)
from app.errors import ApiError

router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])

BatchId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]
ItemId = Annotated[str, Path(pattern=r"^[0-9a-f]{16}$")]
MergeId = Annotated[str, Path(pattern=r"^em:[0-9a-f]{12}$")]
FORM_OVERHEAD = 256 * 1024
Writer = Annotated[UserContext, Depends(require(Action.create_proposal))]
Box = Annotated[Container, Depends(get_container)]


@router.get("/capabilities", response_model=OnboardingCapabilities)
async def capabilities(container: Box, user: Writer) -> OnboardingCapabilities:
    """Formats, size limits, parser availability and whether model suggestions are available."""
    return container.onboarding.capabilities()


@router.post("/batches", response_model=BatchOut, status_code=201)
async def create_batch(request: Request, container: Box, user: Writer) -> BatchOut:
    """multipart/form-data: `files` (one ZIP, or several files — a file name may carry its folder path), optional
    `source_kind` (`zip` | `files` | `folder`), `ai_mode` (`basic` — the default for API clients — or `ai`: the
    semantic analysis starts in the background right after parsing) and `source_ready` (`true`: «Готовая
    документация» — the team already agreed the texts; default `false`). Analysed at once (deterministic, bounded, in
    worker threads with a per-file deadline; `503 onboarding_busy` while the workers are full); nothing is written to
    the knowledge base."""
    service = container.onboarding
    try:
        form = await read_form(
            request,
            max_bytes=service.limits.upload_bytes + FORM_OVERHEAD,
            max_parts=service.limits.max_files + 4,
        )
    except MultipartError as exc:
        raise ApiError(
            422, "invalid_multipart", str(exc) or "Некорректное тело multipart/form-data."
        ) from exc
    if form.truncated:
        raise ApiError(
            413,
            "upload_too_large",
            f"Загрузка больше {service.limits.upload_bytes // (1024 * 1024)} МБ или файлов "
            "слишком много: разделите пакет.",
        )
    kind = form.field("source_kind") or "files"
    if kind not in ("zip", "files", "folder"):
        raise ApiError(422, "validation_failed", "source_kind: zip, files или folder.")
    mode = form.field("ai_mode") or "basic"
    if mode not in ("ai", "basic"):
        raise ApiError(422, "validation_failed", "ai_mode: ai или basic.")
    ready = (form.field("source_ready") or "false").strip().lower()
    if ready not in ("true", "false", "1", "0"):
        raise ApiError(422, "validation_failed", "source_ready: true или false.")
    return await service.upload(
        user, form.parts, kind, mode, source_ready=ready in ("true", "1")
    )  # unpacked and analysed off the event loop (DEF-07)


@router.get("/batches", response_model=list[BatchListItem])
async def list_batches(container: Box, user: Writer) -> list[BatchListItem]:
    """This user's recent batches (to resume after a reload)."""
    return await container.onboarding.list_batches(user)


@router.get("/batches/{batch_id}", response_model=BatchOut)
async def get_batch(batch_id: BatchId, container: Box, user: Writer) -> BatchOut:
    return await container.onboarding.get_batch(user, batch_id)


@router.patch("/batches/{batch_id}", response_model=BatchOut)
async def set_mode(batch_id: BatchId, payload: ModePatch, container: Box, user: Writer) -> BatchOut:
    """«Готовая документация» on / off (`expected_revision` of the batch): no re-analysis; the drafts created after it
    get `status: approved` for their NEW documents — in force only after review, merge and sync."""
    return await container.onboarding.set_mode(user, batch_id, payload)


@router.post("/batches/{batch_id}/importance", response_model=BulkImportanceResult)
async def bulk_importance(
    batch_id: BatchId, payload: BulkImportanceRequest, container: Box, user: Writer
) -> BulkImportanceResult:
    """The person's level T1–T4 (or «Не определён») for many files: the batch, chosen files, by type / tags, only
    the files without a level, minus exclusions. `dry_run` (default) previews; the apply needs its fingerprint and
    changes all or none. A level already chosen is replaced only with `overwrite`."""
    return await container.onboarding.bulk_importance(user, batch_id, payload)


@router.post("/batches/{batch_id}/proposal-batch", response_model=ProposalBatchRef)
async def proposal_batch(batch_id: BatchId, container: Box, user: Writer) -> ProposalBatchRef:
    """The drafts this import created join ONE proposal batch for batch approval and ONE GitLab MR
    (`/api/proposal-batches/{id}`); repeated, it returns the same open batch."""
    return ProposalBatchRef(proposal_batch_id=await container.onboarding.make_proposal_batch(user, batch_id))


@router.get("/batches/{batch_id}/items/{item_id}", response_model=ItemDetail)
async def get_item(batch_id: BatchId, item_id: ItemId, container: Box, user: Writer) -> ItemDetail:
    """Diagnostics, suggestions with evidence, relation candidates, sanitized preview, the diff of an UPDATE and the
    semantic profile (entities, links to documents, canonical tags) resolved across the batch."""
    return await container.onboarding.item_detail(user, batch_id, item_id)


@router.patch("/batches/{batch_id}/items/{item_id}", response_model=ItemDetail)
async def update_item(
    batch_id: BatchId, item_id: ItemId, payload: ItemPatch, container: Box, user: Writer
) -> ItemDetail:
    """The person's decisions for one file (`expected_revision`: a stale edit is 409)."""
    return await container.onboarding.update_item(user, batch_id, item_id, payload)


@router.post("/batches/{batch_id}/suggest", response_model=SuggestResult)
async def suggest(batch_id: BatchId, payload: SuggestRequest, container: Box, user: Writer) -> SuggestResult:
    """Model suggestions for up to 10 files (bounded); without a model `unavailable`, never invented values."""
    return await container.onboarding.suggest(user, batch_id, payload.item_ids)


@router.post("/batches/{batch_id}/reparse", response_model=BatchOut)
async def reparse(batch_id: BatchId, payload: ReparseRequest, container: Box, user: Writer) -> BatchOut:
    """Retry the parse of failed files whose bytes staging kept (`retryable`); `expected_revisions` per file (a
    stale one is 409). Idempotent, under the batch lock, never creates drafts."""
    return await container.onboarding.reparse(user, batch_id, payload.item_ids, payload.expected_revisions)


@router.post("/batches/{batch_id}/preview", response_model=BatchPreview)
async def preview(batch_id: BatchId, payload: SelectionRequest, container: Box, user: Writer) -> BatchPreview:
    """What a confirm of these files would create — side-effect free, with the fingerprint confirm requires."""
    return await container.onboarding.preview(user, batch_id, payload.item_ids)


@router.post("/batches/{batch_id}/confirm", response_model=ConfirmResult)
async def confirm(batch_id: BatchId, payload: ConfirmRequest, container: Box, user: Writer) -> ConfirmResult:
    """Create DRAFT proposals of the selected files (never approved). A repeated key returns the same result."""
    return await container.onboarding.confirm(user, batch_id, payload)


@router.post("/batches/{batch_id}/cancel", response_model=BatchOut)
async def cancel(batch_id: BatchId, container: Box, user: Writer) -> BatchOut:
    """Close the batch and drop its staged text; drafts already created stay ordinary drafts."""
    return await container.onboarding.cancel(user, batch_id)


# --- semantic import (docs/KNOWLEDGE_ONBOARDING.md «Семантический импорт») -------------------------------------------
@router.get("/batches/{batch_id}/ai-run", response_model=AiRunOut)
async def ai_run(batch_id: BatchId, container: Box, user: Writer) -> AiRunOut:
    """The batch's AI analysis: state, phase, counts per file, physical model calls, the reason of a stop."""
    return container.onboarding.run_state(user, batch_id)


@router.post("/batches/{batch_id}/ai-run", response_model=AiRunOut)
async def ai_run_action(batch_id: BatchId, payload: AiRunRequest, container: Box, user: Writer) -> AiRunOut:
    """`start` (or continue: only files without a current profile are sent), `pause` or `cancel` (the call in flight
    finishes and is kept). Runs in the background; poll `GET ai-run`."""
    return await container.onboarding.run_action(user, batch_id, payload)


@router.get("/batches/{batch_id}/semantic", response_model=SemanticView)
async def semantic_view(batch_id: BatchId, container: Box, user: Writer) -> SemanticView:
    """The batch as a PROPOSED knowledge structure: summary, entity candidates, merge suggestions, relations,
    links between documents, tags and conflicts — candidates only, nothing is in the index or a graph."""
    return await container.onboarding.semantic_view(user, batch_id)


@router.get("/batches/{batch_id}/graph", response_model=PreviewGraph)
async def batch_graph(
    batch_id: BatchId,
    container: Box,
    user: Writer,
    layer: Annotated[Literal["entities", "documents"], Query()] = "entities",
) -> PreviewGraph:
    """The PRELIMINARY graph of the batch (not approved knowledge, never stored): `entities` or `documents`."""
    return await container.onboarding.preview_graph(user, batch_id, layer)


@router.post("/batches/{batch_id}/merges/{merge_id}", response_model=SemanticView)
async def merge_decision(
    batch_id: BatchId, merge_id: MergeId, payload: MergeDecisionRequest, container: Box, user: Writer
) -> SemanticView:
    """The person's decision on a merge suggestion (`expected_revision` of the batch: a stale one is 409)."""
    return await container.onboarding.merge_decision(user, batch_id, merge_id, payload)


@router.post("/batches/{batch_id}/accept", response_model=AcceptResult)
async def accept(batch_id: BatchId, payload: AcceptRequest, container: Box, user: Writer) -> AcceptResult:
    """Bulk acceptance of the model's suggestions: `dry_run` (default) previews; disputed, planned, denied, stale and
    author-set values are skipped with the reason."""
    return await container.onboarding.accept(user, batch_id, payload)
