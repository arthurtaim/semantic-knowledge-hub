"""M10 relationship discovery API (docs/RELATIONSHIP_DISCOVERY.md, API v0.12). Runs are bounded background jobs;
candidates are hypotheses with provenance; review is audited and never touches the graph; promotion creates ordinary
UPDATE drafts of the source documents. Reading needs `read_knowledge`; running, reviewing and submitting need
`create_proposal` (a reader gets 403 whether or not the candidate exists). A candidate from a document the reader
cannot see is 404 exactly like a missing one."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_container
from app.authz import Action, require
from app.container import Container
from app.domain.models import UserContext
from app.domain.proposals import ProposalDetail
from app.errors import request_id_of
from app.services import entity_declarations as decl
from app.services.proposals import compute_diff

router = APIRouter(prefix="/api/relationship-discovery", tags=["relationship-discovery"])

HexId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["auto", "rules", "model"] = "auto"
    document_ids: list[Annotated[str, Field(min_length=1, max_length=128)]] | None = Field(
        default=None, max_length=1000
    )


class RunOut(BaseModel):
    id: str
    actor: str
    mode: str
    state: str
    created_at: float
    started_at: float | None
    finished_at: float | None
    documents_total: int
    documents_done: int
    candidates: int
    negatives: int
    unsupported: int
    suppressed: int
    already_verified: int
    superseded: int = 0  # hypotheses a person had corrected in this source revision (DEF-47)
    model_calls: int
    # DEF-31: what the run really did — every finished document was read by the model or by the rules only
    documents_model: int = 0
    documents_rules_only: int = 0
    documents_failed: int = 0
    model_provider: str | None
    model_version: str | None
    prompt_version: str | None
    note: str | None


class EntityChoiceOut(BaseModel):
    id: str
    name: str
    scope: str | None
    kind: str


class EndpointOut(BaseModel):
    """An end of a candidate as THIS reader may see it: an entity they cannot read is not named and leaves no kind,
    id or ambiguity candidate behind (DEF-48)."""

    label: str
    kind: str | None
    resolution: str
    entity_id: str | None
    candidates: list[str]
    proposed_key: str | None
    entity_name: str | None = None  # the resolved entity's canonical name (reader's graph)
    entity_scope: str | None = None
    candidate_entities: list[EntityChoiceOut] = []  # an ambiguous end: the entities to choose from, named


class ConflictOut(BaseModel):
    kind: str = "negation"  # negation | opposite_direction | competing_constraint
    source_doc_id: str
    excerpt: str
    start_offset: int | None  # None: a declaration without a quote
    end_offset: int | None
    requires_reason: bool = True  # accept needs a reason (`conflict_reason_required`)
    message: str | None = None


class EventOut(BaseModel):
    action: str
    actor: str
    reason: str | None
    request_id: str | None
    source_revision: str
    created_at: float
    before: dict[str, Any]
    after: dict[str, Any]


class CandidateOut(BaseModel):
    id: str
    extraction_run_id: str
    source_doc_id: str
    source_title: str
    source_revision: str
    current_source_revision: str | None
    source_status: str
    triple_key: str
    supporting_documents: int
    subject: EndpointOut
    predicate: str
    predicate_label: str
    object: EndpointOut
    section: str | None
    start_offset: int
    end_offset: int
    excerpt: str
    excerpt_hash: str
    confidence: float | None
    method: str
    certainty: str
    explanation: str
    model_provider: str | None
    model_version: str | None
    prompt_version: str | None
    review_state: str
    reviewer: str | None
    reviewed_at: float | None
    rejection_reason: str | None
    supersedes_candidate: str | None
    proposal_id: str | None
    revision: int
    created_at: float
    conflicts: list[ConflictOut]


class CandidateDetailOut(CandidateOut):
    events: list[EventOut]


class CandidatePageOut(BaseModel):
    items: list[CandidateOut]
    total: int
    counts: dict[str, int]


class EndpointEditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_id: str | None = Field(default=None, max_length=100)
    key: str | None = Field(default=None, max_length=64)
    kind: str | None = Field(default=None, max_length=40)
    name: str | None = Field(default=None, max_length=200)


class EditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    predicate: str | None = Field(default=None, max_length=40)
    subject: EndpointEditIn | None = None
    object: EndpointEditIn | None = None


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["accept", "reject", "edit", "needs_more_evidence"]
    expected_source_revision: str = Field(min_length=1, max_length=128)
    expected_revision: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=500)
    edit: EditIn | None = None


class SelectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_ids: list[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]] = Field(
        min_length=1, max_length=100
    )


class SubmitIn(SelectionIn):
    client_request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")
    # the `fingerprint` of the preview the reviewer saw; the UI always sends it (DEF-33)
    preview_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class PromotionDocOut(BaseModel):
    document_id: str
    document_title: str
    base_revision: str
    valid: bool
    issues: list[dict[str, Any]]
    diff: list[dict[str, Any]]
    impact: dict[str, Any]
    candidate_ids: list[str]


class PromotionOut(BaseModel):
    documents: list[PromotionDocOut]
    fingerprint: str  # send it back with the submit: the drafts are exactly what this preview showed
    note: str


class SubmitOut(BaseModel):
    proposals: list[ProposalDetail]
    candidates: list[CandidateDetailOut]
    note: str


@router.get("/status")
async def status(
    container: Annotated[Container, Depends(get_container)],
    _: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> dict[str, Any]:
    return container.relationship_discovery.status()


@router.post("/runs", response_model=RunOut, status_code=202)
async def start_run(
    body: RunIn,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> dict[str, Any]:
    return await container.relationship_discovery.start_run(user, body.document_ids, body.mode)


@router.get("/runs", response_model=list[RunOut])
async def runs(
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> list[dict[str, Any]]:
    return container.relationship_discovery.list_runs(user)


@router.get("/runs/{run_id}", response_model=RunOut)
async def get_run(
    run_id: HexId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> dict[str, Any]:
    return container.relationship_discovery.get_run(user, run_id)


@router.get("/candidates", response_model=CandidatePageOut)
async def list_candidates(
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
    state: Annotated[str | None, Query(max_length=40)] = None,
    document_id: Annotated[str | None, Query(max_length=128)] = None,
) -> CandidatePageOut:
    service = container.relationship_discovery
    all_items = await service.list_candidates(user, "all", document_id)
    counts: dict[str, int] = {}
    for item in all_items:
        counts[item["review_state"]] = counts.get(item["review_state"], 0) + 1
    items = await service.list_candidates(user, state, document_id)
    return CandidatePageOut(
        items=[CandidateOut.model_validate(i) for i in items], total=len(items), counts=counts
    )


@router.get("/candidates/{candidate_id}", response_model=CandidateDetailOut)
async def get_candidate(
    candidate_id: HexId,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> dict[str, Any]:
    return await container.relationship_discovery.get_candidate(user, candidate_id)


@router.post("/candidates/preview-promotion", response_model=PromotionOut)
async def preview_promotion(
    body: SelectionIn,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> PromotionOut:
    """No writes: per source document, the declarations that would be added, their check and their graph impact."""
    service = container.relationship_discovery
    snapshot = await container.knowledge.snapshot(user)
    graph = await container.entity_graph.graph(user)
    documents = []
    plans = await service.preview_promotion(user, body.candidate_ids)
    for plan in plans:
        doc, raw = plan["document"], plan["raw"]
        issues = [i.model_dump() for i in decl.validate(raw)]
        impact: dict[str, Any] = {"new_entities": [], "new_relations": []}
        if not issues:
            result = decl.impact(snapshot, graph, doc, raw)
            if result is not None:
                impact = {
                    "new_entities": [
                        {
                            "id": i,
                            "name": result.after.entities[i].canonical_name,
                            "kind": result.after.entities[i].kind,
                        }
                        for i in result.new_entities
                    ],
                    "new_relations": [
                        {
                            "subject_id": r.subject_id,
                            "predicate": r.predicate,
                            "object_id": r.object_id,
                            "status": r.status,
                        }
                        for r in result.new_relations
                    ],
                }
                before = {(d.code, d.field, d.label) for d in graph.diagnostics if d.document_id == doc.id}
                issues += [  # only problems this change would ADD — the same rule as submit
                    {"code": d.code, "severity": d.severity, "message": d.message, "field": d.field}
                    for d in result.diagnostics
                    if d.severity == "error" and (d.code, d.field, d.label) not in before
                ]
        documents.append(
            PromotionDocOut(
                document_id=doc.id,
                document_title=doc.title,
                base_revision=doc.revision,
                valid=not issues,
                issues=issues,
                diff=[line.model_dump() for line in compute_diff(doc.raw, raw, doc.path).lines],
                impact=impact,
                candidate_ids=[r["id"] for r in plan["rows"]],
            )
        )
    return PromotionOut(
        documents=documents,
        fingerprint=service.selection_fingerprint([r for plan in plans for r in plan["rows"]]),
        note="Связи станут фактами графа только после ревью, merge и синхронизации этих документов.",
    )


@router.post("/candidates/submit", response_model=SubmitOut)
async def submit(
    body: SubmitIn,
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> SubmitOut:
    proposals, candidates = await container.relationship_discovery.submit(
        user, body.candidate_ids, request_id_of(request), body.preview_fingerprint
    )
    return SubmitOut(
        proposals=proposals,
        candidates=[CandidateDetailOut.model_validate(c) for c in candidates],
        note="Созданы черновики изменения документов: дальше — обычное ревью, merge и синхронизация.",
    )


@router.post("/candidates/{candidate_id}/review", response_model=CandidateDetailOut)
async def review(
    candidate_id: HexId,
    body: ReviewIn,
    request: Request,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> dict[str, Any]:
    return await container.relationship_discovery.review(
        user,
        candidate_id,
        action=body.action,
        expected_source_revision=body.expected_source_revision,
        expected_revision=body.expected_revision,
        reason=body.reason,
        edit=body.edit.model_dump(exclude_none=True) if body.edit else None,
        request_id=request_id_of(request),
    )
