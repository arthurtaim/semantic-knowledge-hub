"""Knowledge graph: typed, directed, provenance-carrying edges between documents (and templates).

The canonical graph is a projection of ONE knowledge snapshot (the same one the catalog and the search
index serve): nodes are documents the user may read, edges are relations the documents DECLARE in their
frontmatter (`relations:` / `related_ids`). Nothing is inferred from free text or by a model. Edges whose
target is missing are kept apart as `dangling` diagnostics and never returned as active edges.

Temporary overlays (external Confluence pages and query evidence, M5.6.2 §G) are merged at read time by
the caller and are never written into the canonical graph.

Every API result is bounded: overview ≤ 200 nodes, neighbourhood depth ≤ 2, path depth ≤ 6.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.models import (
    DeclaredRelation,
    DocStatus,
    DocType,
    DocumentRecord,
    RelationType,
    UserContext,
)
from app.services.offload import off_loop_read

if TYPE_CHECKING:
    from app.services.knowledge import KnowledgeService

NodeKind = Literal[
    "document",
    "source_system",
    "integration",
    "semantic_entity",
    "dataset",
    "template",
    "external_page",
    "query_context",
]
EdgeOrigin = Literal[
    "canonical_metadata", "verified_registry", "external_discovery", "query_trace", "ai_suggestion"
]
Direction = Literal["out", "in", "both"]

OVERVIEW_DEFAULT = 150
OVERVIEW_MAX = 200
NEIGHBOURS_MAX = 200
DEPTH_MAX = 2
PATH_DEPTH_MAX = 6

KIND_BY_TYPE: dict[DocType, NodeKind] = {
    DocType.source: "source_system",
    DocType.integration: "integration",
    DocType.domain: "semantic_entity",
    DocType.dataset: "dataset",
}

KIND_LABELS: dict[str, str] = {
    "document": "Документ",
    "source_system": "Система-источник",
    "integration": "Интеграция",
    "semantic_entity": "Сущность / модель",
    "dataset": "Датасет",
    "template": "Шаблон",
    "external_page": "Внешняя страница Confluence",
    "query_context": "Контекст вопроса",
}
RELATION_LABELS: dict[str, str] = {
    RelationType.references.value: "ссылается на",
    RelationType.depends_on.value: "зависит от",
    RelationType.consumes.value: "получает данные из",
    RelationType.produces.value: "создаёт / наполняет",
    RelationType.maps_to.value: "отображается в",
    RelationType.derived_from.value: "построен на основе",
    RelationType.describes.value: "описывает",
    RelationType.constrains.value: "ограничивает",
    RelationType.supersedes.value: "заменяет",
    RelationType.uses_template.value: "использует шаблон",
    "retrieved_for": "найдена для вопроса",
    "cited_in": "процитирована в ответе",
}
ORIGIN_LABELS: dict[str, str] = {
    "canonical_metadata": "Подтверждённая связь из метаданных документа",
    "verified_registry": "Связь из реестра шаблонов",
    "external_discovery": "Временная связь: найдено во внешнем источнике",
    "query_trace": "След конкретного вопроса: найдено / использовано / процитировано",
    "ai_suggestion": "Предложение ИИ (не подтверждено)",
}


@dataclass(frozen=True)
class GraphNode:
    id: str
    kind: NodeKind
    label: str
    document_id: str | None = None
    doc_type: str | None = None
    status: str | None = None
    owner: str | None = None
    source_kind: str = "local_markdown"
    revision: str | None = None
    version: str | None = None
    url: str | None = None
    synthetic: bool = False
    expires_at: str | None = None
    degree: int = 0


@dataclass(frozen=True)
class GraphEdge:
    id: str
    source: str
    target: str
    type: str
    origin: EdgeOrigin
    verified: bool
    declared_in: str | None  # document id that declares the edge
    field: str | None  # frontmatter field (provenance)
    path: str | None  # repository-relative file
    revision: str | None  # revision of the declaring document
    status: Literal["active", "dangling"] = "active"
    expires_at: str | None = None
    feedback: str | None = None  # query edges: relevant / irrelevant / unsure / unrated
    # Every place that declares this edge: `related_ids`, `relations.<type>`, `body:<line>` (WikiLink).
    provenance: tuple[str, ...] = ()


@dataclass
class CanonicalGraph:
    generation: str
    nodes: dict[str, GraphNode]
    edges: list[GraphEdge]
    dangling: list[GraphEdge]
    out_adj: dict[str, list[GraphEdge]] = field(default_factory=dict)
    in_adj: dict[str, list[GraphEdge]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for edge in self.edges:
            self.out_adj.setdefault(edge.source, []).append(edge)
            self.in_adj.setdefault(edge.target, []).append(edge)


def doc_node_id(document_id: str) -> str:
    return f"doc:{document_id}"


def template_node_id(template_id: str) -> str:
    return f"template:{template_id}"


def _node_for(doc: DocumentRecord) -> GraphNode:
    return GraphNode(
        id=doc_node_id(doc.id),
        kind=KIND_BY_TYPE.get(doc.type, "document"),
        label=doc.title,
        document_id=doc.id,
        doc_type=doc.type.value,
        status=doc.status.value,
        owner=doc.owner,
        source_kind="gitlab_approved" if doc.source == "gitlab" else "local_markdown",
        revision=doc.revision,
        version=doc.version,
        url=f"/documents/{doc.id}",
        synthetic=doc.synthetic or doc.is_demo,
    )


def build_canonical_graph(
    snapshot: KnowledgeSnapshot, generation: str, templates: dict[str, tuple[str, int]] | None = None
) -> CanonicalGraph:
    """`templates`: registry entries template_id -> (title, current version)."""
    docs = {d.id.lower(): d for d in snapshot.documents.values()}
    nodes: dict[str, GraphNode] = {doc_node_id(d.id): _node_for(d) for d in docs.values()}
    for template_id, (title, version) in (templates or {}).items():
        nodes[template_node_id(template_id)] = GraphNode(
            id=template_node_id(template_id),
            kind="template",
            label=f"{title} (v{version})",
            source_kind="template_registry",
            version=str(version),
            url="/documents/new",
        )
    edges: list[GraphEdge] = []
    dangling: list[GraphEdge] = []
    for doc in sorted(docs.values(), key=lambda d: d.id):
        source_id = doc_node_id(doc.id)
        # One edge per (source, type, target); every declaring place is kept as provenance, so a
        # `related_ids` entry and an inline WikiLink to the same document are shown once.
        pending: dict[tuple[str, str], tuple[DeclaredRelation, list[str]]] = {}
        for rel in doc.relations:
            where = f"body:{rel.line}" if rel.field == "body" and rel.line else rel.field
            key = (rel.type.value, rel.target.lower())
            if key in pending:
                pending[key][1].append(where)
            else:
                pending[key] = (rel, [where])
        for rel, provenance in pending.values():
            target_doc = docs.get(rel.target.lower())
            target_id = doc_node_id(target_doc.id if target_doc else rel.target)
            edge = GraphEdge(
                id=f"edge:{doc.id}:{rel.type.value}:{target_doc.id if target_doc else rel.target}",
                source=source_id,
                target=target_id,
                type=rel.type.value,
                origin="canonical_metadata",
                # PRE-08 (M14, D-11): «verified» is the status of the DECLARING document — a relation declared by a
                # draft, a document in review or a deprecated one is declared, not confirmed knowledge
                verified=doc.status == DocStatus.approved,
                declared_in=doc.id,
                field=rel.field,
                path=doc.path,
                revision=doc.revision,
                status="active" if target_doc else "dangling",
                provenance=tuple(dict.fromkeys(provenance)),
            )
            (edges if target_doc else dangling).append(edge)
        if doc.template_id and template_node_id(doc.template_id) in nodes:
            edges.append(
                GraphEdge(
                    id=f"edge:{doc.id}:uses_template:{doc.template_id}",
                    source=source_id,
                    target=template_node_id(doc.template_id),
                    type=RelationType.uses_template.value,
                    origin="verified_registry",
                    verified=doc.status == DocStatus.approved,
                    declared_in=doc.id,
                    field="template",
                    path=doc.path,
                    revision=doc.revision,
                )
            )
    degree: dict[str, int] = {}
    for edge in edges:
        degree[edge.source] = degree.get(edge.source, 0) + 1
        degree[edge.target] = degree.get(edge.target, 0) + 1
    nodes = {k: _with_degree(n, degree.get(k, 0)) for k, n in nodes.items()}
    return CanonicalGraph(generation=generation, nodes=nodes, edges=edges, dangling=dangling)


def _with_degree(node: GraphNode, degree: int) -> GraphNode:
    return GraphNode(**{**node.__dict__, "degree": degree})


@dataclass(frozen=True)
class GraphFilter:
    kinds: frozenset[str] | None = None
    statuses: frozenset[str] | None = None
    doc_types: frozenset[str] | None = None
    relations: frozenset[str] | None = None
    query: str = ""
    include_deprecated: bool = True

    def node_ok(self, node: GraphNode) -> bool:
        if self.kinds is not None and node.kind not in self.kinds:
            return False
        if self.statuses is not None and node.status is not None and node.status not in self.statuses:
            return False
        if self.doc_types is not None and node.doc_type is not None and node.doc_type not in self.doc_types:
            return False
        if not self.include_deprecated and node.status == DocStatus.deprecated.value:
            return False
        if self.query:
            needle = self.query.casefold()
            haystack = f"{node.label} {node.document_id or ''}".casefold()
            return needle in haystack
        return True

    def edge_ok(self, edge: GraphEdge) -> bool:
        return self.relations is None or edge.type in self.relations


@dataclass
class Subgraph:
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    total_nodes: int
    total_edges: int
    partial: bool
    generation: str
    next_cursor: int | None = None
    focus: str | None = None


def overview(graph: CanonicalGraph, flt: GraphFilter, limit: int = OVERVIEW_DEFAULT) -> Subgraph:
    limit = max(1, min(limit, OVERVIEW_MAX))
    candidates = [n for n in graph.nodes.values() if flt.node_ok(n)]
    # Most connected first: the overview shows the backbone; the rest is reached by search / expansion.
    candidates.sort(key=lambda n: (-n.degree, n.kind, n.label.casefold(), n.id))
    chosen = candidates[:limit]
    ids = {n.id for n in chosen}
    edges = [e for e in graph.edges if e.source in ids and e.target in ids and flt.edge_ok(e)]
    matching_edges = [
        e
        for e in graph.edges
        if flt.edge_ok(e) and flt.node_ok(graph.nodes[e.source]) and flt.node_ok(graph.nodes[e.target])
    ]
    return Subgraph(
        nodes=chosen,
        edges=edges,
        total_nodes=len(candidates),
        total_edges=len(matching_edges),
        partial=len(candidates) > len(chosen),
        generation=graph.generation,
    )


def _adjacent(
    graph: CanonicalGraph, node_id: str, direction: Direction, flt: GraphFilter, read: set[str] | None = None
) -> list[GraphEdge]:
    out = graph.out_adj.get(node_id, []) if direction in ("out", "both") else []
    inc = graph.in_adj.get(node_id, []) if direction in ("in", "both") else []
    edges = [e for e in (*out, *inc) if flt.edge_ok(e)]
    if read is not None:
        record_read(edges, read)
    return edges


def record_read(edges: Iterable[GraphEdge], read: set[str]) -> None:
    """M14.1 SEC-01: the documents a walk READ — the declarer and the document ends of every edge it considered."""
    for edge in edges:
        if edge.declared_in:
            read.add(edge.declared_in)
        for end in (edge.source, edge.target):
            if end.startswith("doc:"):
                read.add(end.removeprefix("doc:"))


def neighbours(
    graph: CanonicalGraph,
    node_id: str,
    *,
    depth: int = 1,
    direction: Direction = "both",
    flt: GraphFilter | None = None,
    limit: int = 100,
    cursor: int = 0,
    read: set[str] | None = None,
) -> Subgraph | None:
    """Bounded BFS around a node. Pagination is over the discovered neighbour list (stable order). `read` collects the
    documents the walk read (M14.1 SEC-01)."""
    if node_id not in graph.nodes:
        return None
    flt = flt or GraphFilter()
    depth = max(1, min(depth, DEPTH_MAX))
    limit = max(1, min(limit, NEIGHBOURS_MAX))
    seen = {node_id}
    order: list[str] = []
    frontier = deque([(node_id, 0)])
    while frontier:
        current, level = frontier.popleft()
        if level >= depth:
            continue
        for edge in sorted(_adjacent(graph, current, direction, flt, read), key=lambda e: e.id):
            other = edge.target if edge.source == current else edge.source
            if other in seen or other not in graph.nodes or not flt.node_ok(graph.nodes[other]):
                continue
            seen.add(other)
            order.append(other)
            frontier.append((other, level + 1))
    page = order[cursor : cursor + limit]
    ids = {node_id, *page}
    edges = [e for e in graph.edges if e.source in ids and e.target in ids and flt.edge_ok(e)]
    if read is not None:
        record_read(edges, read)
    nodes = [graph.nodes[node_id], *(graph.nodes[i] for i in page)]
    next_cursor = cursor + limit if cursor + limit < len(order) else None
    return Subgraph(
        nodes=nodes,
        edges=edges,
        total_nodes=len(order) + 1,
        total_edges=len(edges),
        partial=next_cursor is not None,
        generation=graph.generation,
        next_cursor=next_cursor,
        focus=node_id,
    )


# Work caps of one traversal (docs/m14/02 §5, ADR-M14-01 §2.6): counted INSIDE the loop, not only on the output.
VISITED_MAX = 200
EXAMINED_EDGES_MAX = 500


@dataclass(frozen=True)
class PathSearch:
    """The outcome of one bounded path search. `chain` is None when no path was found; `truncated` says the search
    stopped at a bound (depth, visited nodes, examined edges) before it exhausted the reachable graph — then «no path»
    is NOT established, only «not found within the bounds» (T31)."""

    chain: list[GraphEdge] | None
    truncated: bool
    reasons: tuple[str, ...]
    visited: int
    examined: int


def bounded_shortest_path(
    graph: CanonicalGraph,
    source: str,
    target: str,
    *,
    max_depth: int = PATH_DEPTH_MAX,
    directed: bool = False,
    flt: GraphFilter | None = None,
    visited_max: int = VISITED_MAX,
    examined_max: int = EXAMINED_EDGES_MAX,
    read: set[str] | None = None,
) -> PathSearch:
    """Shortest chain of declared edges (undirected by default), with the work counted inside the BFS. `read` collects
    the documents the search read (M14.1 SEC-01)."""
    if source not in graph.nodes or target not in graph.nodes:
        return PathSearch(None, False, (), 0, 0)
    if source == target:
        return PathSearch([], False, (), 1, 0)
    flt = flt or GraphFilter()
    max_depth = max(1, min(max_depth, PATH_DEPTH_MAX))
    previous: dict[str, tuple[str, GraphEdge] | None] = {source: None}
    frontier = deque([(source, 0)])
    reasons: list[str] = []
    examined = 0
    found = False
    while frontier and not found:
        current, level = frontier.popleft()
        adjacent = sorted(
            _adjacent(graph, current, "out" if directed else "both", flt, read), key=lambda e: e.id
        )
        if level >= max_depth:
            if any((e.target if e.source == current else e.source) not in previous for e in adjacent):
                reasons.append("depth_limit")  # an unexplored neighbour beyond the depth bound
            continue
        for edge in adjacent:
            if examined >= examined_max:
                reasons.append("edge_limit")
                frontier.clear()
                break
            examined += 1
            other = edge.target if edge.source == current else edge.source
            if other in previous or not flt.node_ok(graph.nodes[other]):
                continue
            if len(previous) >= visited_max:
                reasons.append("visited_limit")
                frontier.clear()
                break
            previous[other] = (current, edge)
            if other == target:
                found = True
                break
            frontier.append((other, level + 1))
    if not found:
        return PathSearch(None, bool(reasons), tuple(dict.fromkeys(reasons)), len(previous), examined)
    chain: list[GraphEdge] = []
    node = target
    while (step := previous[node]) is not None:
        node, edge = step
        chain.append(edge)
    return PathSearch(list(reversed(chain)), False, (), len(previous), examined)


def shortest_path(
    graph: CanonicalGraph,
    source: str,
    target: str,
    *,
    max_depth: int = PATH_DEPTH_MAX,
    directed: bool = False,
    flt: GraphFilter | None = None,
) -> list[GraphEdge] | None:
    """Shortest chain of declared edges (undirected by default). None if no path within max_depth.

    The legacy, uncapped-by-work form (Graph Explorer, explain_relation): bounded by depth only, as before M14."""
    found = bounded_shortest_path(
        graph,
        source,
        target,
        max_depth=max_depth,
        directed=directed,
        flt=flt,
        visited_max=len(graph.nodes) + 1,
        examined_max=2 * len(graph.edges) + 1,
    )
    return found.chain


def reader_scope(snapshot: KnowledgeSnapshot) -> str:
    """The authorization-visible identity of a reader's snapshot: a digest of exactly which documents (id, revision,
    path) this reader sees. A cached projection is shared only by readers who see the same documents, and a change
    of access without a new generation or snapshot version changes it (audit O-01) — nothing in the
    KnowledgeSnapshot contract makes `version` track the reader's visibility."""
    digest = hashlib.sha256()
    for key in sorted(snapshot.documents):
        doc = snapshot.documents[key]
        digest.update(f"{doc.id}\x1f{doc.revision}\x1f{doc.path}\x1e".encode())
    return digest.hexdigest()


class ReaderScopes:
    """`reader_scope` computed once per snapshot object (adapters hand out the same object until it changes)."""

    def __init__(self) -> None:
        self._last: tuple[KnowledgeSnapshot, str] | None = None

    def of(self, snapshot: KnowledgeSnapshot) -> str:
        if self._last is None or self._last[0] is not snapshot:
            self._last = (snapshot, reader_scope(snapshot))
        return self._last[1]


class GraphService:
    """Caches the canonical graph per knowledge generation and reader scope (one rebuild per snapshot change)."""

    def __init__(
        self, knowledge: KnowledgeService, templates: Callable[[], dict[str, tuple[str, int]]]
    ) -> None:
        self._knowledge = knowledge
        self._templates = templates
        self._cache: tuple[tuple[str, str, str, str], CanonicalGraph] | None = None
        self._building: dict[tuple[str, str, str, str], asyncio.Task[CanonicalGraph]] = {}
        self._scopes = ReaderScopes()

    async def graph(self, user: UserContext) -> CanonicalGraph:
        snapshot = await self._knowledge.snapshot(user)
        return await self.graph_for(snapshot, self._knowledge.generation_label(snapshot))

    async def graph_for(self, snapshot: KnowledgeSnapshot, generation: str) -> CanonicalGraph:
        """The graph of exactly this (reader's, possibly pinned) snapshot — a workflow that pinned its snapshot reads
        the graph of that snapshot, never a newer one (ADR-M14-01 §2.3, D-6)."""
        templates = self._templates()
        # The reader's snapshot version AND the set of documents this reader sees are part of the key: a graph built
        # from another reader's (larger) snapshot is never served (M5.7 — no hidden node, edge or path through the
        # cache), not even under the same version, and an access change rebuilds it (audit O-01).
        key = (generation, snapshot.version, self._scopes.of(snapshot), repr(sorted(templates.items())))
        if self._cache is not None and self._cache[0] == key:
            return self._cache[1]
        pending = self._building.get(key)
        if pending is None:
            # one build per key at a time (T47), run as its OWN task: every reader awaits it through a shield, so a
            # reader that is cancelled (its tool call timed out) never cancels the build the others wait for (review P2-1)
            pending = asyncio.ensure_future(self._build(key, snapshot, generation, templates))
            self._building[key] = pending
            pending.add_done_callback(functools.partial(self._built, key))
        return await asyncio.shield(pending)

    async def _build(
        self,
        key: tuple[str, str, str, str],
        snapshot: KnowledgeSnapshot,
        generation: str,
        templates: dict[str, tuple[str, int]],
    ) -> CanonicalGraph:
        # off the event loop (PRE-09): the projection walks every relation of every visible document; on the read
        # lane, never queued behind the authoring parses (M14.1 PF-10)
        built = await off_loop_read(build_canonical_graph, snapshot, generation, templates)
        self._cache = (key, built)
        return built

    def _built(self, key: tuple[str, str, str, str], done: asyncio.Task[CanonicalGraph]) -> None:
        if self._building.get(key) is done:
            self._building.pop(key, None)
        if not done.cancelled():
            done.exception()  # retrieved: a failed build every reader stopped waiting for does not warn
