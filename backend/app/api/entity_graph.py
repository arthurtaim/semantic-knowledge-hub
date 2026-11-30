"""M9 entity graph API (docs/ENTITY_GRAPH.md, API v0.12). Read-only and bounded; computed from the reader's snapshot,
so a hidden document contributes no entity, relation, evidence, count or diagnostic. A structured change is previewed
without writes; a proposal is an ordinary UPDATE draft of the declaring document (review → merge → sync).
The document graph (`/api/graph/*`) is unchanged."""

from __future__ import annotations

import base64
import json
import re
from collections import deque
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_container
from app.authz import Action, require
from app.container import Container
from app.domain.entities import (
    DOMAIN_RANGE,
    ENTITY_KEY_RE,
    KIND_LABELS,
    ONTOLOGY_VERSION,
    PREDICATE_LABELS,
    EntityKind,
    EntityPredicate,
    normalize_label,
)
from app.domain.models import UserContext
from app.domain.proposals import DraftCreate, ProposalDetail
from app.errors import ApiError
from app.services import entity_declarations as decl
from app.services.entity_graph import (
    DocRef,
    Entity,
    EntityGraph,
    EntityRelation,
    EvidenceRef,
    GraphDiagnostic,
)
from app.services.proposals import MergedApproval, compute_diff

router = APIRouter(prefix="/api/entity-graph", tags=["entity-graph"])

ENTITY_ID_PATTERN = r"^ent:[a-z_]{3,20}:[A-Z0-9][A-Z0-9_.-]{1,63}$"
EntityIdPath = Annotated[str, Path(min_length=8, max_length=100, pattern=ENTITY_ID_PATTERN)]
EntityIdQuery = Annotated[str, Query(min_length=8, max_length=100, pattern=ENTITY_ID_PATTERN)]
KIND_ORDER = {k.value: i for i, k in enumerate(EntityKind)}
STATUS_LABELS = {"verified": "Подтверждено", "declared": "Объявлено, не утверждено", "deprecated": "Устарело"}
PAGE_DEFAULT, PAGE_MAX = 50, 200
NEIGHBOURS_DEFAULT, NEIGHBOURS_MAX = 100, 200
DEPTH_MAX, PATH_DEPTH_MAX = 2, 6
IDS_MAX = 100  # `ids=` batch lookup of the entity list
_ENTITY_ID_RE = re.compile(ENTITY_ID_PATTERN)
# A NEW declaration proposed through this API meets the M10 bar for its quote (one sentence, audit O-12): an existing
# document with such a quote keeps its relation (shown without the quote, with a warning), a new one is not accepted.
PREVIEW_BLOCKING = frozenset({"entity_quote_crosses_sentence"})


# --- DTOs ---------------------------------------------------------------------------------------------------------
class EntitySummaryOut(BaseModel):
    id: str
    kind: str
    kind_label: str
    key: str
    name: str
    aliases: list[str]
    status: str
    degree: int
    sources: int
    synthetic: bool
    scope: str | None = None


class ProvenanceOut(BaseModel):
    """Who owns the source document and when it was reviewed / changed — document facts of the reader's snapshot
    only (null when the document does not say); nothing the snapshot does not hold is invented (DEF-19).

    The approving merge request (R-7): set only on an EXACT match — the revision is the document's revision in the
    reader's snapshot, exactly one merged draft recorded it as its merged revision, the text at that revision is the
    draft's proposed text and the reader may read that draft. Otherwise all three are null — never guessed."""

    owner: str | None = None
    version: str | None = None
    reviewed_at: date | None = None
    metadata_updated_at: date | None = None  # front matter `updated_at`
    updated_at: datetime | None = None  # time of the source revision (commit date / file mtime)
    web_url: str | None = None  # this revision in GitLab, if configured
    merge_request_url: str | None = None  # the MR that approved this revision
    merge_proposal_id: str | None = None  # the SKH draft that carried it (`/drafts/{id}`)
    # when SKH recorded this revision as the merge result (GitLab's own merge time is not stored)
    merge_synced_at: datetime | None = None


class EvidenceOut(ProvenanceOut):
    document_id: str
    document_title: str
    revision: str
    status: str
    field: str
    path: str
    section: str | None
    start_offset: int | None
    end_offset: int | None
    excerpt: str | None
    snippet_hash: str | None
    url: str


class RelationOut(BaseModel):
    id: str
    predicate: str
    predicate_label: str
    direction: Literal["out", "in"]
    other: EntitySummaryOut
    status: str
    evidence: list[EvidenceOut]


class DiagnosticOut(BaseModel):
    code: str
    severity: str
    message: str
    document_id: str | None
    document_title: str | None
    field: str | None
    label: str | None
    candidates: list[str]


class DocumentRefOut(ProvenanceOut):
    id: str
    title: str
    status: str
    revision: str
    url: str


class EntityDetailOut(EntitySummaryOut):
    description: str | None
    provenance: list[EvidenceOut]
    relations: list[RelationOut]
    documents: list[DocumentRefOut]
    diagnostics: list[DiagnosticOut]
    generation: str
    stale: bool
    ontology_version: str


class EntityPageOut(BaseModel):
    items: list[EntitySummaryOut]
    total: int
    next_cursor: str | None
    generation: str
    stale: bool
    fingerprint: str
    ontology_version: str


class EdgeOut(BaseModel):
    id: str
    source: str
    target: str
    predicate: str
    predicate_label: str
    status: str
    evidence: list[EvidenceOut]


class SubgraphOut(BaseModel):
    nodes: list[EntitySummaryOut]
    edges: list[EdgeOut]
    focus: str | None
    total_nodes: int
    partial: bool
    next_cursor: int | None
    generation: str
    stale: bool


class PathOut(BaseModel):
    found: bool
    nodes: list[EntitySummaryOut]
    edges: list[EdgeOut]
    generation: str


class DiagnosticsOut(BaseModel):
    items: list[DiagnosticOut]
    counts: dict[str, int]
    generation: str
    stale: bool


class KindOut(BaseModel):
    id: str
    label: str


class PredicateOut(BaseModel):
    id: str
    label: str
    domain: list[str]
    range: list[str]


class OntologyOut(BaseModel):
    version: str
    kinds: list[KindOut]
    predicates: list[PredicateOut]
    statuses: list[KindOut]
    limits: dict[str, int]


class EntityIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=ENTITY_KEY_RE.pattern)
    kind: EntityKind
    name: str = Field(min_length=1, max_length=200)
    aliases: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(
        default_factory=list, max_length=10
    )
    scope: str | None = Field(default=None, pattern=ENTITY_KEY_RE.pattern)
    description: str | None = Field(default=None, max_length=500)


class RelationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str = Field(min_length=1, max_length=200)
    predicate: EntityPredicate
    object: str = Field(min_length=1, max_length=200)
    quote: str | None = Field(default=None, max_length=500)


class DeclarationChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
    base_revision: str = Field(min_length=1, max_length=128)
    expected_generation: str | None = Field(default=None, max_length=32)
    add_entities: list[EntityIn] = Field(default_factory=list, max_length=50)
    add_relations: list[RelationIn] = Field(default_factory=list, max_length=100)
    remove_relations: list[RelationIn] = Field(default_factory=list, max_length=100)


class DeclarationProposalIn(DeclarationChangeIn):
    reason: str = Field(min_length=3, max_length=2000)
    client_request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")


class IssueOut(BaseModel):
    code: str
    severity: str
    message: str
    field: str | None


class ImpactRelationOut(BaseModel):
    subject_id: str
    predicate: str
    object_id: str
    status: str


class ImpactOut(BaseModel):
    new_entities: list[EntitySummaryOut]
    new_relations: list[ImpactRelationOut]
    removed_relations: list[ImpactRelationOut]


class DeclarationPreviewOut(BaseModel):
    document_id: str
    base_revision: str
    generation: str
    valid: bool
    issues: list[IssueOut]
    diff: list[dict[str, object]]
    additions: int
    deletions: int
    impact: ImpactOut
    note: str


# --- helpers ------------------------------------------------------------------------------------------------------
def _statuses(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset({"verified"})
    chosen = frozenset(s.strip() for s in raw.split(",") if s.strip())
    if not chosen or not chosen <= set(STATUS_LABELS) | {"all"}:
        raise ApiError(422, "invalid_status", "status: verified, declared, deprecated или all.")
    return frozenset(STATUS_LABELS) if "all" in chosen else chosen


def _ids(raw: str | None) -> frozenset[str] | None:
    """`ids=` of the entity list: comma-separated entity ids, at most IDS_MAX. A malformed id is a 422 (it says
    nothing about existence); an unknown or hidden one is just not in the result."""
    if not raw:
        return None
    chosen = [i.strip() for i in raw.split(",") if i.strip()]
    if not chosen or len(set(chosen)) > IDS_MAX or not all(_ENTITY_ID_RE.fullmatch(i) for i in chosen):
        raise ApiError(
            422,
            "invalid_ids",
            f"ids: до {IDS_MAX} идентификаторов сущностей вида ent:<вид>:<KEY> через запятую.",
        )
    return frozenset(chosen)


def _predicates(raw: str | None) -> frozenset[str] | None:
    if not raw:
        return None
    chosen = frozenset(p.strip() for p in raw.split(",") if p.strip())
    if not chosen <= {p.value for p in EntityPredicate}:
        raise ApiError(422, "invalid_predicate", "Неизвестный тип связи.")
    return chosen


Approvals = dict[tuple[str, str], MergedApproval]  # (document id, revision) → the MR that approved it (R-7)


class _View:
    """The reader's projection filtered by status (and predicate): what one request may show. `approvals` decorate
    the provenance per request (R-7); they are never part of the cached projection."""

    def __init__(
        self,
        graph: EntityGraph,
        statuses: frozenset[str],
        predicates: frozenset[str] | None = None,
        approvals: Approvals | None = None,
    ) -> None:
        self.graph = graph
        self.approvals: Approvals = approvals or {}
        self.entities = {k: e for k, e in graph.entities.items() if e.status in statuses}
        self.relations = [
            r
            for r in graph.relations
            if r.status in statuses
            and r.subject_id in self.entities
            and r.object_id in self.entities
            and (predicates is None or r.predicate in predicates)
        ]
        self.degree: dict[str, int] = {}
        self.adj: dict[str, list[EntityRelation]] = {}
        for r in self.relations:
            for end in (r.subject_id, r.object_id):
                self.degree[end] = self.degree.get(end, 0) + 1
                self.adj.setdefault(end, []).append(r)

    def summary(self, ent: Entity) -> EntitySummaryOut:
        return EntitySummaryOut(
            id=ent.id,
            kind=ent.kind,
            kind_label=KIND_LABELS.get(ent.kind, ent.kind),
            key=ent.key,
            name=ent.canonical_name,
            aliases=list(ent.aliases),
            status=ent.status,
            degree=self.degree.get(ent.id, 0),
            sources=len({p.document_id for p in ent.provenance}),
            synthetic=ent.synthetic,
            scope=ent.scope,
        )

    def evidence(self, ev: EvidenceRef) -> EvidenceOut:
        doc = self.graph.documents.get(ev.document_id)
        return EvidenceOut(
            **_provenance(doc, self.approvals.get((ev.document_id, ev.revision))),
            document_id=ev.document_id,
            document_title=doc.title if doc else ev.document_id,
            revision=ev.revision,
            status=ev.status,
            field=ev.field,
            path=ev.path,
            section=ev.section,
            start_offset=ev.start_offset,
            end_offset=ev.end_offset,
            excerpt=ev.excerpt,
            snippet_hash=ev.snippet_hash,
            url=f"/documents/{ev.document_id}",
        )

    def edge(self, r: EntityRelation) -> EdgeOut:
        return EdgeOut(
            id=r.id,
            source=r.subject_id,
            target=r.object_id,
            predicate=r.predicate,
            predicate_label=PREDICATE_LABELS.get(r.predicate, r.predicate),
            status=r.status,
            evidence=[self.evidence(e) for e in r.evidence],
        )

    def diagnostic(self, d: GraphDiagnostic) -> DiagnosticOut:
        doc = self.graph.documents.get(d.document_id) if d.document_id else None
        return DiagnosticOut(
            code=d.code,
            severity=d.severity,
            message=d.message,
            document_id=d.document_id,
            document_title=doc.title if doc else None,
            field=d.field,
            label=d.label,
            candidates=[c for c in d.candidates if c in self.graph.entities],
        )

    def get(self, entity: str) -> Entity:
        ent = self.entities.get(entity)
        if ent is None:  # unknown and hidden are indistinguishable
            raise ApiError(404, "entity_not_found", "Сущность не найдена.")
        return ent


def _provenance(doc: DocRef | None, approval: MergedApproval | None = None) -> dict[str, Any]:
    if doc is None:
        return {}
    return {
        "owner": doc.owner,
        "version": doc.version,
        "reviewed_at": doc.reviewed_at,
        "metadata_updated_at": doc.metadata_updated_at,
        "updated_at": doc.updated_at,
        "web_url": doc.web_url,
        "merge_request_url": approval.merge_request_url if approval else None,
        "merge_proposal_id": approval.proposal_id if approval else None,
        "merge_synced_at": approval.synced_at if approval else None,
    }


def _sort_key(ent: Entity) -> tuple[int, str, str]:
    return (KIND_ORDER.get(ent.kind, 99), ent.canonical_name.casefold(), ent.id)


def _encode(key: tuple[int, str, str]) -> str:
    return base64.urlsafe_b64encode(json.dumps(list(key), ensure_ascii=False).encode()).decode().rstrip("=")


def _decode(cursor: str) -> tuple[int, str, str]:
    """A cursor is exactly what `_encode` writes — `[kind order, name, id]` — or a 422: never coerced, so a float
    overflow (`1e400`, `Infinity`), NaN, a bool or a string number cannot reach `int()` (DEF-18)."""
    invalid = ApiError(422, "invalid_cursor", "Некорректный курсор страницы.")
    try:
        raw = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except ValueError as exc:  # bad base64 (binascii.Error), bad UTF-8, bad JSON
        raise invalid from exc
    if not (
        isinstance(raw, list)
        and len(raw) == 3
        and type(raw[0]) is int
        and isinstance(raw[1], str)
        and isinstance(raw[2], str)
    ):
        raise invalid
    return raw[0], raw[1], raw[2]


async def _graph(container: Container, user: UserContext) -> EntityGraph:
    return await container.entity_graph.graph(user)


async def _approvals(container: Container, user: UserContext, graph: EntityGraph) -> Approvals:
    """The approving MRs of the projection's document revisions for THIS reader, looked up per request (R-7)."""
    return await container.proposals.merged_approvals(
        user, {(d.id, d.revision) for d in graph.documents.values()}
    )


# --- routes -------------------------------------------------------------------------------------------------------
@router.get("/ontology", response_model=OntologyOut)
async def ontology(_: Annotated[UserContext, Depends(require(Action.read_knowledge))]) -> OntologyOut:
    return OntologyOut(
        version=ONTOLOGY_VERSION,
        kinds=[KindOut(id=k.value, label=KIND_LABELS[k.value]) for k in EntityKind],
        predicates=[
            PredicateOut(
                id=p.value,
                label=PREDICATE_LABELS[p.value],
                domain=sorted(k.value for k in DOMAIN_RANGE[p][0]),
                range=sorted(k.value for k in DOMAIN_RANGE[p][1]),
            )
            for p in EntityPredicate
        ],
        statuses=[KindOut(id=k, label=v) for k, v in STATUS_LABELS.items()],
        limits={
            "page_max": PAGE_MAX,
            "neighbours_max": NEIGHBOURS_MAX,
            "depth_max": DEPTH_MAX,
            "path_depth_max": PATH_DEPTH_MAX,
        },
    )


@router.get("/entities", response_model=EntityPageOut)
async def entities(
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
    kind: Annotated[EntityKind | None, Query()] = None,
    q: Annotated[str, Query(max_length=200)] = "",
    status: Annotated[str | None, Query(max_length=60)] = None,
    cursor: Annotated[str | None, Query(max_length=400)] = None,
    limit: Annotated[int, Query(ge=1)] = PAGE_DEFAULT,
    ids: Annotated[str | None, Query(max_length=IDS_MAX * 101)] = None,
    predicate: Annotated[str | None, Query(max_length=200)] = None,
) -> EntityPageOut:
    """`ids` — a batch lookup (≤ 100 entity ids, comma-separated): ids the reader cannot see, or that do not exist,
    are simply absent. `predicate` — only entities with at least one relation of that type (comma list: any of them)
    visible to the reader under `status`. Both narrow the same sorted, cursor-paged list as the other filters."""
    graph = await _graph(container, user)
    view = _View(graph, _statuses(status))
    wanted = _ids(ids)
    chosen = _predicates(predicate)
    related = (
        {end for r in view.relations if r.predicate in chosen for end in (r.subject_id, r.object_id)}
        if chosen is not None
        else None
    )
    needle = normalize_label(q)
    rows = sorted(
        (
            e
            for e in view.entities.values()
            if (kind is None or e.kind == kind.value)
            and (wanted is None or e.id in wanted)
            and (related is None or e.id in related)
            and (
                not needle or any(needle in normalize_label(x) for x in (e.canonical_name, e.key, *e.aliases))
            )
        ),
        key=_sort_key,
    )
    after = _decode(cursor) if cursor else None
    remaining = [e for e in rows if after is None or _sort_key(e) > after]
    page = remaining[: min(limit, PAGE_MAX)]
    more = len(remaining) > len(page)
    return EntityPageOut(
        items=[view.summary(e) for e in page],
        total=len(rows),
        next_cursor=_encode(_sort_key(page[-1])) if more and page else None,
        generation=graph.generation,
        stale=graph.stale,
        fingerprint=graph.fingerprint(),
        ontology_version=graph.ontology_version,
    )


@router.get("/entities/{entity}", response_model=EntityDetailOut)
async def entity_detail(
    entity: EntityIdPath,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
    status: Annotated[str | None, Query(max_length=60)] = None,
) -> EntityDetailOut:
    graph = await _graph(container, user)
    view = _View(graph, _statuses(status))
    ent = view.get(entity)
    view.approvals = await _approvals(container, user, graph)
    relations = [
        RelationOut(
            id=r.id,
            predicate=r.predicate,
            predicate_label=PREDICATE_LABELS.get(r.predicate, r.predicate),
            direction="out" if r.subject_id == ent.id else "in",
            other=view.summary(view.entities[r.object_id if r.subject_id == ent.id else r.subject_id]),
            status=r.status,
            evidence=[view.evidence(e) for e in r.evidence],
        )
        for r in sorted(view.adj.get(ent.id, []), key=lambda r: r.id)
    ]
    docs = sorted({p.document_id for p in ent.provenance})
    return EntityDetailOut(
        **view.summary(ent).model_dump(),
        description=ent.description,
        provenance=[view.evidence(p) for p in ent.provenance],
        relations=relations,
        documents=[
            DocumentRefOut(
                **_provenance(graph.documents[d], view.approvals.get((d, graph.documents[d].revision))),
                id=d,
                title=graph.documents[d].title,
                status=graph.documents[d].status,
                revision=graph.documents[d].revision,
                url=f"/documents/{d}",
            )
            for d in docs
            if d in graph.documents
        ],
        diagnostics=[view.diagnostic(d) for d in graph.diagnostics if ent.id in d.candidates],
        generation=graph.generation,
        stale=graph.stale,
        ontology_version=graph.ontology_version,
    )


@router.get("/entities/{entity}/neighbors", response_model=SubgraphOut)
async def neighbours(
    entity: EntityIdPath,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
    depth: Annotated[int, Query(ge=1)] = 1,
    predicate: Annotated[str | None, Query(max_length=200)] = None,
    status: Annotated[str | None, Query(max_length=60)] = None,
    limit: Annotated[int, Query(ge=1)] = NEIGHBOURS_DEFAULT,
    cursor: Annotated[int, Query(ge=0)] = 0,
) -> SubgraphOut:
    graph = await _graph(container, user)
    view = _View(graph, _statuses(status), _predicates(predicate))
    focus = view.get(entity)
    view.approvals = await _approvals(container, user, graph)
    depth, limit = min(depth, DEPTH_MAX), min(limit, NEIGHBOURS_MAX)
    seen, order = {focus.id}, []
    frontier = deque([(focus.id, 0)])
    while frontier:
        current, level = frontier.popleft()
        if level >= depth:
            continue
        for r in sorted(view.adj.get(current, []), key=lambda r: r.id):
            other = r.object_id if r.subject_id == current else r.subject_id
            if other not in seen:
                seen.add(other)
                order.append(other)
                frontier.append((other, level + 1))
    page = order[cursor : cursor + limit]
    # A page carries every edge whose ends are the focus or nodes of this or an EARLIER page, with at least one end
    # on this page: paging through the neighbourhood delivers each edge exactly once and none is lost between
    # nodes of different pages (DEF-17). The first page is the focus plus its nodes, as before.
    held = {focus.id, *order[: cursor + limit]}
    fresh = set(page) if cursor else {focus.id, *page}
    next_cursor = cursor + limit if cursor + limit < len(order) else None
    return SubgraphOut(
        nodes=[view.summary(focus), *(view.summary(view.entities[i]) for i in page)],
        edges=[
            view.edge(r)
            for r in view.relations
            if r.subject_id in held
            and r.object_id in held
            and (r.subject_id in fresh or r.object_id in fresh)
        ],
        focus=focus.id,
        total_nodes=len(order) + 1,
        partial=next_cursor is not None,
        next_cursor=next_cursor,
        generation=graph.generation,
        stale=graph.stale,
    )


@router.get("/path", response_model=PathOut)
async def path(
    source: EntityIdQuery,
    target: EntityIdQuery,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
    predicate: Annotated[str | None, Query(max_length=200)] = None,
    max_depth: Annotated[int, Query(ge=1)] = PATH_DEPTH_MAX,
    directed: bool = False,
    status: Annotated[str | None, Query(max_length=60)] = None,
) -> PathOut:
    graph = await _graph(container, user)
    view = _View(graph, _statuses(status), _predicates(predicate))
    start, goal = view.get(source), view.get(target)
    previous: dict[str, tuple[str, EntityRelation] | None] = {start.id: None}
    frontier = deque([(start.id, 0)])
    while frontier:
        current, level = frontier.popleft()
        if current == goal.id or level >= min(max_depth, PATH_DEPTH_MAX):
            continue
        for r in sorted(view.adj.get(current, []), key=lambda r: r.id):
            if directed and r.subject_id != current:
                continue
            other = r.object_id if r.subject_id == current else r.subject_id
            if other not in previous:
                previous[other] = (current, r)
                frontier.append((other, level + 1))
    if goal.id not in previous:
        return PathOut(found=False, nodes=[], edges=[], generation=graph.generation)
    view.approvals = await _approvals(container, user, graph)
    chain: list[EntityRelation] = []
    nodes = [goal.id]
    node = goal.id
    while (step := previous[node]) is not None:
        node, rel = step
        chain.append(rel)
        nodes.append(node)
    return PathOut(
        found=True,
        nodes=[view.summary(view.entities[n]) for n in reversed(nodes)],
        edges=[view.edge(r) for r in reversed(chain)],
        generation=graph.generation,
    )


@router.get("/diagnostics", response_model=DiagnosticsOut)
async def diagnostics(
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> DiagnosticsOut:
    graph = await _graph(container, user)
    view = _View(graph, frozenset(STATUS_LABELS))
    items = [view.diagnostic(d) for d in graph.diagnostics]
    counts: dict[str, int] = {}
    for item in items:
        counts[item.code] = counts.get(item.code, 0) + 1
    return DiagnosticsOut(items=items, counts=counts, generation=graph.generation, stale=graph.stale)


async def _prepare(
    container: Container, user: UserContext, change: DeclarationChangeIn
) -> tuple[EntityGraph, DeclarationPreviewOut, str]:
    snapshot = await container.knowledge.snapshot(user)
    graph = await _graph(container, user)
    if change.expected_generation and change.expected_generation != graph.generation:
        raise ApiError(
            409,
            "generation_changed",
            "Граф обновился: проверьте изменение заново.",
            {"current_generation": graph.generation},
        )
    doc = snapshot.get(change.document_id)
    if doc is None:
        raise ApiError(404, "document_not_found", "Документ не найден.")
    if doc.revision != change.base_revision:
        raise ApiError(
            409,
            "revision_conflict",
            "Документ изменился: обновите страницу.",
            {"current_revision": doc.revision},
        )
    raw = decl.apply_declarations(
        doc.raw,
        decl.DeclarationChange(
            add_entities=[e.model_dump(mode="json") for e in change.add_entities],
            add_relations=[r.model_dump(mode="json") for r in change.add_relations],
            remove_relations=[r.model_dump(mode="json") for r in change.remove_relations],
        ),
    )
    issues = [
        IssueOut(code=i.code, severity=i.severity, message=i.message, field=i.field)
        for i in decl.validate(raw)
    ]
    new_entities: list[EntitySummaryOut] = []
    new_relations: list[ImpactRelationOut] = []
    removed: list[ImpactRelationOut] = []
    if not issues:
        result = decl.impact(snapshot, graph, doc, raw)
        if result is not None:
            before = {(d.code, d.field, d.label) for d in graph.diagnostics if d.document_id == doc.id}
            issues += [
                IssueOut(code=d.code, severity=d.severity, message=d.message, field=d.field)
                for d in result.diagnostics
                if (d.severity == "error" or d.code in PREVIEW_BLOCKING)
                and (d.code, d.field, d.label) not in before
            ]
            after = _View(result.after, frozenset(STATUS_LABELS))
            new_entities = [after.summary(result.after.entities[i]) for i in result.new_entities]
            new_relations = [
                ImpactRelationOut(
                    subject_id=r.subject_id, predicate=r.predicate, object_id=r.object_id, status=r.status
                )
                for r in result.new_relations
            ]
            removed = [
                ImpactRelationOut(
                    subject_id=r.subject_id, predicate=r.predicate, object_id=r.object_id, status=r.status
                )
                for r in result.removed_relations
            ]
    diff = compute_diff(doc.raw, raw, doc.path)
    preview = DeclarationPreviewOut(
        document_id=doc.id,
        base_revision=doc.revision,
        generation=graph.generation,
        valid=not issues,
        issues=issues,
        diff=[line.model_dump() for line in diff.lines],
        additions=diff.additions,
        deletions=diff.deletions,
        impact=ImpactOut(new_entities=new_entities, new_relations=new_relations, removed_relations=removed),
        note="Изменение станет фактом графа только после ревью, merge и синхронизации документа.",
    )
    return graph, preview, raw


@router.post("/preview", response_model=DeclarationPreviewOut)
async def preview(
    change: DeclarationChangeIn,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.read_knowledge))],
) -> DeclarationPreviewOut:
    """No writes: the changed declarations, their validation and their impact on this reader's graph."""
    _, result, _ = await _prepare(container, user, change)
    return result


@router.post("/proposals", response_model=ProposalDetail, status_code=201)
async def propose(
    change: DeclarationProposalIn,
    container: Annotated[Container, Depends(get_container)],
    user: Annotated[UserContext, Depends(require(Action.create_proposal))],
) -> ProposalDetail:
    """An ordinary UPDATE draft of the declaring document — never a graph write."""
    _, result, raw = await _prepare(container, user, change)
    if not result.valid:
        raise ApiError(
            422,
            "declaration_invalid",
            "Изменение не проходит проверку.",
            {"issues": [i.model_dump() for i in result.issues]},
        )
    if not result.additions and not result.deletions:
        raise ApiError(409, "declaration_no_change", "Эти сущности и связи уже объявлены в документе.")
    return await container.proposals.create(
        user,
        DraftCreate(
            document_id=change.document_id,
            base_revision=change.base_revision,
            proposed_content=raw,
            reason=change.reason,
            origin="manual",
            client_request_id=change.client_request_id,
        ),
    )
