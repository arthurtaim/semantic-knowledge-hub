"""M14 typed graph operations over the reader's two projections (ADR-M14-01 §2.2–2.6; docs/m14/02 §3, §5).

Pure, bounded functions over the document graph (`services/graph.py`, a projection of the reader's snapshot) and the
entity graph (`services/entity_graph.py`, the same). Nothing is materialised: no transitive edge, no «flow S→T» edge,
no edge a model inferred. Every result is built from stored edges only, each carrying its id, its declaring
document(s) and revision(s) and its eligibility:

* `verified` — declared by an approved document (entity relation status `verified`);
* `declared_unapproved` — declared only by a draft / in-review document;
* `historical` — declared only by a deprecated document.

By default a traversal walks `verified` edges only; the others join only on an explicit request and stay labelled —
a path that contains one is never a «confirmed» path (docs/m14/02 §3, О-4).

Work is counted INSIDE the loops (visited nodes, examined edges, depth, page) and a stopped search returns a structured
truncation: «not found within the bounds» is never «does not exist» (T31). Paths are the up-to-K shortest of the same
minimal length found by one layered BFS — never an enumeration of all simple paths (T44).
"""

from __future__ import annotations

import hashlib
import re
import weakref
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Literal, Protocol

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.entities import entity_id as make_entity_id
from app.domain.entities import normalize_label
from app.domain.graph_semantics import PathMeaning, dependency_ends, flow_ends, semantics
from app.domain.text import stem
from app.services import graph as g
from app.services.entity_graph import STATUS_RANK, Entity, EntityGraph, EntityRelation, EvidenceRef

GraphKind = Literal["document", "entity"]
Eligibility = Literal["verified", "declared_unapproved", "historical"]
PathMode = Literal["connected", "flow", "dependency"]
Direction = Literal["out", "in", "both"]
Traversal = Literal["out", "in"]

ELIGIBLE_DEFAULT: frozenset[str] = frozenset({"verified"})
ELIGIBLE_ALL: frozenset[str] = frozenset({"verified", "declared_unapproved", "historical"})


@dataclass(frozen=True)
class Caps:
    """Starting bounds of one call (docs/m14/02 §5). Not a quota to fill — an upper bound of the work."""

    hops: int = 2
    path_length: int = 6
    paths: int = 3
    visited: int = 200
    examined: int = 500
    page: int = 50
    # M14.1 PF-01: raw incident edges LOOKED AT, the filtered ones included (a predicate, a direction, a status the
    # request left out). An edge view is built only for a considered edge, so this bounds the real work of a call
    # whatever the degree of a hub.
    considered: int = 5000


DEFAULT_CAPS = Caps()


@dataclass
class Work:
    caps: Caps
    visited: int = 0
    examined: int = 0
    considered: int = 0
    reasons: list[str] = field(default_factory=list)
    # a neighbourhood has more beyond the REQUESTED depth: the question's own bound, not a cut search (review P2-6)
    beyond_depth: bool = False

    def stop(self, reason: str) -> None:
        if reason not in self.reasons:
            self.reasons.append(reason)

    def examine(self) -> bool:
        """Count one examined edge; False (and the reason) once the bound is reached."""
        if self.examined >= self.caps.examined:
            self.stop("edge_limit")
            return False
        self.examined += 1
        return True

    def consider(self) -> bool:
        """Count one incident edge looked at — before its view is built or a filter drops it (M14.1 PF-01)."""
        if self.considered >= self.caps.considered:
            self.stop("edge_limit")
            return False
        self.considered += 1
        return True

    def visit(self) -> bool:
        if self.visited >= self.caps.visited:
            self.stop("visited_limit")
            return False
        self.visited += 1
        return True

    @property
    def truncated(self) -> bool:
        return bool(self.reasons)

    def as_dict(self) -> dict[str, object]:
        return {
            "truncated": self.truncated,
            "reasons": list(self.reasons),
            "visited": self.visited,
            "examined_edges": self.examined,
            # `considered` is NOT shown: it counts edges the request's statuses filtered out, and a counter of them
            # would tell a world with such a document from a world without it (M14.1 SEC-03 / GR-05)
            "beyond_depth": self.beyond_depth,
        }


@dataclass(frozen=True)
class Edge:
    """One STORED edge, uniform across the two graphs. `source`/`target` are document ids (document graph) or entity ids
    (`ent:<kind>:<KEY>`); the arrow is the declared one."""

    graph: GraphKind
    id: str
    source: str
    target: str
    predicate: str
    eligibility: Eligibility
    declared_in: tuple[str, ...]
    revisions: tuple[str, ...]
    fields: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        sem = semantics(self.graph, self.predicate)
        ends = flow_ends(self.graph, self.predicate, self.source, self.target)
        needs = dependency_ends(self.graph, self.predicate, self.source, self.target)
        return {
            "edge_id": self.id,
            "graph": self.graph,
            "from": self.source,
            "to": self.target,
            "predicate": self.predicate,
            "label": sem.label,
            "kind": sem.kind,
            # data moves only along a data-flow predicate; a dependency has its own direction (M14.1 GR-04)
            "flow": {"from": ends[0], "to": ends[1]} if ends else None,
            "dependency": {"from": needs[0], "to": needs[1]} if needs else None,
            "eligibility": self.eligibility,
            "confirmed": self.eligibility == "verified",
            "declared_in": list(self.declared_in),
            "revisions": list(self.revisions),
            "fields": list(self.fields),
        }


@dataclass(frozen=True)
class Step:
    """An edge as a walk passed it: along the declared arrow (`out`) or against it (`in`)."""

    edge: Edge
    traversal: Traversal

    @property
    def start(self) -> str:
        return self.edge.source if self.traversal == "out" else self.edge.target

    @property
    def end(self) -> str:
        return self.edge.target if self.traversal == "out" else self.edge.source

    def as_dict(self) -> dict[str, object]:
        return {
            **self.edge.as_dict(),
            "traversal": self.traversal,
            "walk": {"from": self.start, "to": self.end},
        }


@dataclass
class Basis:
    """Everything a graph computation READ (M14.1 SEC-01/SEC-03): the documents that declare every edge it CONSIDERED —
    admitted or not, shown or only counted — and the entities at their ends (expanded to every document declaring them
    by `documents_of`). A stored result stands on all of them: in a world without one of them the walk, its counts and
    its truncation could differ (docs/M14_GRAPH_EVIDENCE.md, two worlds)."""

    documents: set[str] = field(default_factory=set)
    entities: set[str] = field(default_factory=set)
    graph: EntityGraph | None = (
        None  # the projection the entities belong to (expands them to their declarations)
    )

    def entity_relation(self, rel: EntityRelation) -> None:
        self.documents.update(e.document_id for e in rel.evidence)
        self.entities.update((rel.subject_id, rel.object_id))

    def doc_edge(self, edge: g.GraphEdge) -> None:
        if edge.declared_in:
            self.documents.add(edge.declared_in)
        for end in (edge.source, edge.target):
            if end.startswith("doc:"):
                self.documents.add(_doc_id(end))

    def all_documents(self) -> set[str]:
        out = set(self.documents)
        if self.graph is not None:
            for item in self.entities:
                ent = self.graph.entities.get(item)
                if ent is not None:
                    out.update(r.document_id for r in ent.provenance)
        return out


class Adjacency(Protocol):
    """The admitted steps from a node, lazily, in a stable order. Every incident edge looked at is counted on `work`
    BEFORE its view is built or a filter drops it; the iteration ends once the considered-edge bound is reached."""

    def __call__(self, node: str, work: Work, direction: Direction = "both") -> Iterator[Step]: ...


# M14.1 PF-01: the incident edges of a node sorted by id, once per projection object (held weakly: a cache never keeps
# an old projection alive); the projections' own adjacency lists keep their order
_ORDERED: list[tuple[weakref.ref[object], dict[tuple[str, str], tuple[object, ...]]]] = []


def _ordered_cache(graph: object) -> dict[tuple[str, str], tuple[object, ...]]:
    for ref, cached in _ORDERED:
        if ref() is graph:
            return cached
    fresh: dict[tuple[str, str], tuple[object, ...]] = {}
    _ORDERED[:] = [(weakref.ref(graph), fresh)] + [(r, c) for r, c in _ORDERED[:7] if r() is not None]
    return fresh


def _incident[E: (g.GraphEdge, EntityRelation)](
    graph: object, adjacency: dict[str, list[E]], side: str, node: str
) -> Sequence[E]:
    cache = _ordered_cache(graph)
    found = cache.get((side, node))
    if found is not None:
        return found  # type: ignore[return-value]
    ordered: tuple[E, ...] = tuple(sorted(adjacency.get(node) or [], key=lambda e: e.id))
    cache[(side, node)] = ordered
    return ordered


def _sides(direction: Direction) -> tuple[Literal["out", "in"], ...]:
    return ("out", "in") if direction == "both" else (direction,)


# whether a declaring document is in a status the reader's own request included (None: no narrowing)
DocOk = Callable[[str], bool]


def admitted_eligibilities(statuses: Iterable[str]) -> frozenset[str]:
    """The edge eligibilities a reader's included document statuses admit: verified always; draft / in-review
    declarations with drafts; deprecated ones («historical») with deprecated documents (О-4, review P2-5)."""
    included = {str(s) for s in statuses}
    admitted = {"verified"}
    if included & {"draft", "in_review"}:
        admitted.add("declared_unapproved")
    if "deprecated" in included:
        admitted.add("historical")
    return frozenset(admitted)


_RANK_STATUS = {2: "verified", 1: "declared", 0: "deprecated"}


def _entity_status(doc_status: str) -> str:
    return (
        "verified" if doc_status == "approved" else "deprecated" if doc_status == "deprecated" else "declared"
    )


def admitted_status(graph: EntityGraph, entity_id: str, declared_ok: DocOk | None) -> str | None:
    """The entity's status as the reader's included statuses admit it: the best status among its admitted
    declarations (None: no declaration admitted). Without a filter, the projection's own status."""
    ent = graph.entities.get(entity_id)
    if ent is None:
        return None
    if declared_ok is None:
        return ent.status
    best = -1
    for ref in ent.provenance:
        rank = STATUS_RANK[_entity_status(ref.status)]
        if rank > best and declared_ok(ref.document_id):
            best = rank
            if best == STATUS_RANK["verified"]:
                break  # nothing ranks higher
    return _RANK_STATUS[best] if best >= 0 else None


def name_source(entity: Entity) -> EvidenceRef | None:
    """The declaration that gives the entity its shown name — the projection's own choice (best status, then the
    lowest document id). Its document is what a shown name depends on."""
    if not entity.provenance:
        return None
    return min(entity.provenance, key=lambda r: (-STATUS_RANK[_entity_status(r.status)], r.document_id))


def admitted_name_source(entity: Entity, declared_ok: DocOk | None) -> EvidenceRef | None:
    """The declaration that gives the entity its name as the reader's request admits it: M9's rule (best status, then
    the lowest document id) over the declarations in an included status. None when no declaration is admitted."""
    refs = [r for r in entity.provenance if declared_ok is None or declared_ok(r.document_id)]
    if not refs:
        return None
    return min(refs, key=lambda r: (-STATUS_RANK[_entity_status(r.status)], r.document_id))


def display_name(graph: EntityGraph, entity_id: str, declared_ok: DocOk | None = None) -> str:
    """The entity's name as the reader's request admits it: the name of the best admitted declaration, else the key
    (a name a left-out draft gave is never shown, and a left-out draft never hides an admitted name — M14.1 SA5)."""
    ent = graph.entities.get(entity_id)
    if ent is None:
        return entity_id
    if declared_ok is None:
        return ent.canonical_name
    source = admitted_name_source(ent, declared_ok)
    if source is None:
        return ent.key
    declared = {(doc_id, fld): name for doc_id, fld, name in ent.names}
    if (source.document_id, source.field) in declared:
        return declared[(source.document_id, source.field)]
    lead = name_source(ent)
    return ent.canonical_name if lead is not None and lead == source else ent.key


def entity_admitted(graph: EntityGraph, entity_id: str, declared_ok: DocOk | None) -> bool:
    """At least one declaration of the entity is in a status the reader included."""
    return admitted_status(graph, entity_id, declared_ok) is not None


# --- the two graphs as uniform adjacency ---------------------------------------------------------------------------
_ELIGIBILITY_OF_STATUS: dict[str, Eligibility] = {
    "approved": "verified",
    "verified": "verified",
    "deprecated": "historical",
}


def _eligibility(status: str | None) -> Eligibility:
    return _ELIGIBILITY_OF_STATUS.get(status or "", "declared_unapproved")


def doc_edge(edge: g.GraphEdge, graph: g.CanonicalGraph) -> Edge:
    declaring = graph.nodes.get(g.doc_node_id(edge.declared_in)) if edge.declared_in else None
    return Edge(
        graph="document",
        id=edge.id,
        source=_doc_id(edge.source),
        target=_doc_id(edge.target),
        predicate=edge.type,
        eligibility=_eligibility(declaring.status if declaring else None),
        declared_in=(edge.declared_in,) if edge.declared_in else (),
        revisions=(edge.revision,) if edge.revision else (),
        fields=edge.provenance or ((edge.field,) if edge.field else ()),
    )


def entity_edge(
    rel: EntityRelation,
    declared_ok: DocOk | None = None,
    graph: EntityGraph | None = None,
    *,
    status_of: Callable[[str], str | None] | None = None,
) -> Edge | None:
    """The stored relation as an edge. With `declared_ok` it stands only on its declarations in an included status
    (None: none is), and its status is never better than the projection's own nor than those admitted declarations
    and (with `graph`) the admitted statuses of its two ends (None: an end is admitted by no declaration)."""
    evidence = [e for e in rel.evidence if declared_ok is None or declared_ok(e.document_id)]
    status: str = rel.status
    if declared_ok is not None:
        if not evidence:
            return None
        ranks = [STATUS_RANK[rel.status], max(STATUS_RANK[_entity_status(e.status)] for e in evidence)]
        if graph is not None:
            for end in (rel.subject_id, rel.object_id):
                end_status = (
                    status_of(end) if status_of is not None else admitted_status(graph, end, declared_ok)
                )
                if end_status is None:
                    return None
                ranks.append(STATUS_RANK[end_status])
        status = _RANK_STATUS[min(ranks)]
    docs = tuple(dict.fromkeys(e.document_id for e in evidence))
    revisions = tuple(dict.fromkeys(e.revision for e in evidence))
    return Edge(
        graph="entity",
        id=rel.id,
        source=rel.subject_id,
        target=rel.object_id,
        predicate=rel.predicate,
        eligibility=_eligibility(status),
        declared_in=docs,
        revisions=revisions,
        fields=tuple(dict.fromkeys(e.field for e in evidence)),
    )


def _doc_id(node_id: str) -> str:
    return node_id.removeprefix("doc:")


def ends_admitted(edge: g.GraphEdge, declared_ok: DocOk | None) -> bool:
    """M14.1 GR-05 / SEC-04: both document ends of an edge are in a status the request includes — an end outside them
    is answered as in a world without that document (the reference dangles), never walked, listed or `verified`."""
    if declared_ok is None:
        return True
    return all(declared_ok(_doc_id(end)) for end in (edge.source, edge.target) if end.startswith("doc:"))


def doc_adjacency(
    graph: g.CanonicalGraph,
    *,
    predicates: frozenset[str] | None,
    eligible: frozenset[str],
    declared_ok: DocOk | None = None,
    basis: Basis | None = None,
) -> Adjacency:
    def admitted(edge: g.GraphEdge) -> Edge | None:
        if basis is not None:
            basis.doc_edge(edge)
        view = doc_edge(edge, graph)
        if view.eligibility not in eligible:
            return None
        if declared_ok is not None and view.declared_in and not declared_ok(view.declared_in[0]):
            return None
        if not ends_admitted(edge, declared_ok):
            return None
        return view

    def adjacent(node: str, work: Work, direction: Direction = "both") -> Iterator[Step]:
        node_id = g.doc_node_id(node)
        for side in _sides(direction):
            incident = _incident(graph, graph.out_adj if side == "out" else graph.in_adj, side, node_id)
            for edge in incident:
                if not work.consider():
                    return
                other = edge.target if side == "out" else edge.source
                if (
                    other.startswith("doc:")
                    and (predicates is None or edge.type in predicates)
                    and (view := admitted(edge)) is not None
                ):
                    yield Step(view, side)

    return adjacent


def entity_adjacency(
    graph: EntityGraph,
    *,
    predicates: frozenset[str] | None,
    eligible: frozenset[str],
    declared_ok: DocOk | None = None,
    basis: Basis | None = None,
) -> Adjacency:
    """With `declared_ok`, an edge stands only on its declarations in an included status (its `declared_in` and
    revisions are narrowed to them) and leads only to entities such a declaration names (review P2-5)."""

    # M14.1 PF-01: an end's admitted status is computed once per adjacency, not once per edge — a hub declared in
    # every document made each of its edge views re-scan all its declarations (O(degree · declarations))
    statuses: dict[str, str | None] = {}

    def status_of(entity_id: str) -> str | None:
        if entity_id not in statuses:
            statuses[entity_id] = admitted_status(graph, entity_id, declared_ok)
        return statuses[entity_id]

    def admitted(rel: EntityRelation) -> Edge | None:
        if basis is not None:
            basis.entity_relation(rel)
        view = entity_edge(rel, declared_ok, graph, status_of=status_of)
        return view if view is not None and view.eligibility in eligible else None

    def adjacent(node: str, work: Work, direction: Direction = "both") -> Iterator[Step]:
        for side in _sides(direction):
            incident = _incident(graph, graph.out_adj if side == "out" else graph.in_adj, side, node)
            for rel in incident:
                if not work.consider():
                    return
                if (predicates is None or rel.predicate in predicates) and (
                    view := admitted(rel)
                ) is not None:
                    yield Step(view, side)

    return adjacent


# --- resolve --------------------------------------------------------------------------------------------------------
@dataclass
class Resolution:
    status: Literal["resolved", "ambiguous", "unknown"]
    candidates: list[dict[str, object]]
    total: int
    truncated: bool


# M14.1 SEC-06: every declaration label of a snapshot (key, name, aliases) → [(entity id, declaring document)], built
# once per snapshot object (held weakly: a cache never keeps an old snapshot alive)
_DECLARATION_LABELS: list[tuple[weakref.ref[KnowledgeSnapshot], dict[str, list[tuple[str, str]]]]] = []


def declaration_labels(snapshot: KnowledgeSnapshot) -> dict[str, list[tuple[str, str]]]:
    for ref, cached in _DECLARATION_LABELS:
        if ref() is snapshot:
            return cached
    index: dict[str, list[tuple[str, str]]] = {}
    for doc in snapshot.documents.values():
        for decl in doc.entities:
            ent_id = make_entity_id(decl.kind, decl.key)
            for label in {decl.key, decl.name, *decl.aliases}:
                index.setdefault(normalize_label(label), []).append((ent_id, doc.id))
    _DECLARATION_LABELS[:] = [(weakref.ref(snapshot), index)] + [
        (r, i) for r, i in _DECLARATION_LABELS[:3] if r() is not None
    ]
    return index


@dataclass(frozen=True)
class AdmittedLabels:
    """The declarations a request ADMITS (its included statuses) as the only vocabulary of a resolution (T04, G3): a
    left-out declaration — a draft without «include drafts» — never resolves, names, lists or scopes an entity, so the
    answer is the one of a world without it (M14.1 SEC-06)."""

    snapshot: KnowledgeSnapshot
    index: dict[str, list[tuple[str, str]]]
    declared_ok: DocOk

    def rank(self, graph: EntityGraph, ent_id: str) -> int:
        status = admitted_status(graph, ent_id, self.declared_ok)
        return STATUS_RANK[status] if status is not None else -1

    def resolve(
        self, graph: EntityGraph, label: str
    ) -> tuple[Literal["resolved", "ambiguous", "unknown"], list[str]]:
        """`EntityGraph.resolve`'s rule over the admitted declarations only."""
        keyed = [e for e in graph.by_key.get(label.strip().casefold(), []) if self.rank(graph, e) >= 0]
        labelled = sorted(
            {
                e
                for e, doc_id in self.index.get(normalize_label(label), [])
                if e in graph.entities and self.declared_ok(doc_id)
            }
        )
        named = [e for e in labelled if e not in keyed]

        def best(ids: list[str]) -> int:
            return max(self.rank(graph, e) for e in ids)

        hits = keyed if keyed and not (named and best(named) > best(keyed)) else labelled
        if not hits:
            return "unknown", []
        top = best(hits)
        ids = sorted(e for e in hits if self.rank(graph, e) == top)
        return ("resolved" if len(ids) == 1 else "ambiguous"), ids

    def names(self, graph: EntityGraph, label: str) -> bool:
        """An admitted declaration gives the (normalised) `label` to an entity of the projection (M14.1 GR-07)."""
        return any(e in graph.entities and self.declared_ok(d) for e, d in self.index.get(label, []))

    def shown(self, graph: EntityGraph, ent_id: str) -> tuple[str, list[str], str | None]:
        """(name, aliases, scope) from the admitted declarations, by M9's own rule: the best admitted status, then the
        lowest document id, gives the name; aliases and scope only from declarations of that status."""
        ent = graph.entities[ent_id]
        decls = []
        for ref in sorted(ent.provenance, key=lambda r: r.document_id):
            doc = self.snapshot.get(ref.document_id) if self.declared_ok(ref.document_id) else None
            index = ref.field.removeprefix("entities[").removesuffix("]")
            decl = next((d for d in doc.entities if str(d.index) == index), None) if doc else None
            if decl is not None:
                decls.append((STATUS_RANK[_entity_status(ref.status)], decl))
        if not decls:
            return ent.key, [], None
        top = max(rank for rank, _ in decls)
        lead = [d for rank, d in decls if rank == top]
        names = {d.name for _rank, d in decls}
        aliases = list(dict.fromkeys(a for d in lead for a in d.aliases if a not in names))
        return lead[0].name, aliases, next((d.scope for d in lead if d.scope), None)


def admitted_labels(
    graph: EntityGraph, snapshot: KnowledgeSnapshot | None, declared_ok: DocOk | None
) -> AdmittedLabels | None:
    """The admitted vocabulary of a request (None without a status filter or a snapshot: the projection decides)."""
    if declared_ok is None or snapshot is None:
        return None
    return AdmittedLabels(snapshot, declaration_labels(snapshot), declared_ok)


def resolve_entity(
    graph: EntityGraph,
    label: str,
    *,
    kind: str | None = None,
    scope: str | None = None,
    caps: Caps = DEFAULT_CAPS,
    declared_ok: DocOk | None = None,
    snapshot: KnowledgeSnapshot | None = None,
) -> Resolution:
    """M9's own rule (`EntityGraph.resolve`: exact key, then names / aliases, best status only), narrowed by an
    optional kind and scope and — with `declared_ok` — to the declarations in an included status: with the reader's
    `snapshot`, ONLY those declarations resolve, name, list aliases and scope (M14.1 SEC-06). Several survivors stay
    `ambiguous` — never the first one (T03)."""
    admitted = admitted_labels(graph, snapshot, declared_ok)
    state, ids = admitted.resolve(graph, label) if admitted is not None else graph.resolve(label)
    if state == "unknown":
        return Resolution("unknown", [], 0, False)

    def shown(ent_id: str) -> tuple[str, list[str], str | None]:
        if admitted is not None:
            return admitted.shown(graph, ent_id)
        ent = graph.entities[ent_id]
        return display_name(graph, ent_id, declared_ok), list(ent.aliases), ent.scope

    survivors = [
        i
        for i in ids
        if (kind is None or graph.entities[i].kind == kind) and entity_admitted(graph, i, declared_ok)
    ]
    if scope is not None:
        wanted = normalize_label(scope)
        survivors = [i for i in survivors if normalize_label(shown(i)[2] or "") == wanted]
    if not survivors:
        return Resolution("unknown", [], 0, False)
    shown_ids = survivors[: caps.page]
    rows: list[dict[str, object]] = []
    for ent_id in shown_ids:
        ent = graph.entities[ent_id]
        name, aliases, ent_scope = shown(ent_id)
        rows.append(
            {
                "entity_id": ent.id,
                "kind": ent.kind,
                "key": ent.key,
                "name": name,
                "aliases": aliases,
                "scope": ent_scope,
                "status": admitted_status(graph, ent_id, declared_ok),
                "declared_in": sorted(
                    {
                        p.document_id
                        for p in ent.provenance
                        if declared_ok is None or declared_ok(p.document_id)
                    }
                ),
            }
        )
    return Resolution(
        "resolved" if len(survivors) == 1 else "ambiguous",
        rows,
        len(survivors),
        len(survivors) > len(shown_ids),
    )


MENTION_MIN_CHARS = 3
MENTION_TEXT_MAX = 1000


def mentioned_labels(
    graph: EntityGraph,
    text: str,
    *,
    limit: int = 4,
    admitted: AdmittedLabels | None = None,
    inflected: bool = False,
) -> list[str]:
    """The labels (normalised names, aliases and keys) of the projection's entities that `text` names as whole words:
    longest first, non-overlapping, in the order of the text, each once. The reader's own projection is the vocabulary
    — no dictionary, no model — and a label shorter than three characters is never matched. A label is only a
    CANDIDATE: `resolve_entity` decides (an ambiguous one is never picked). With `admitted`, only the labels its
    declarations give are the vocabulary (M14.1 GR-07): a left-out draft's longer label never shadows an approved one
    («Core Banking Ledger» of a draft would take the words «Core Banking» of the question).

    `inflected` (M14 final RC-1, the graph specialist only): a label made of words also matches its word forms
    (`_inflected_spans`, the search's own suffix stripping): «личном кабинете» names «личный кабинет», «начислений»
    names «Начисления», «сборка» does not name «Сбор». A word shorter than four letters, and a label with other signs
    («CATIA → Catalog», a key), match only as written."""
    norm = normalize_label(text[:MENTION_TEXT_MAX])
    spans: list[tuple[int, int, str]] = []
    vocabulary = admitted.index if admitted is not None else graph.by_label
    for label in vocabulary:
        if len(label) < MENTION_MIN_CHARS or label not in norm:
            continue
        if admitted is not None and not admitted.names(graph, label):
            continue
        for match in re.finditer(rf"(?<![\w-]){re.escape(label)}(?![\w-])", norm):
            spans.append((match.start(), match.end(), label))
    if inflected:
        spans += _inflected_spans(graph, norm, vocabulary, admitted)
    taken: list[tuple[int, int, str]] = []
    for span in sorted(spans, key=lambda s: (s[0] - s[1], s[0])):
        if all(span[1] <= t[0] or span[0] >= t[1] for t in taken):
            taken.append(span)
    return list(dict.fromkeys(label for _start, _end, label in sorted(taken)))[:limit]


_LABEL_WORD_RE = re.compile(r"\w+")
_FORM_MIN_CHARS = 4  # a shorter word matches only as written
_HEAD_CHARS = 3  # `domain.text.stem` never cuts a word below three letters


def _word_form(word: str) -> str:
    return stem(word) if len(word) >= _FORM_MIN_CHARS else word


@lru_cache(maxsize=65536)
def _label_words(label: str) -> tuple[tuple[str, str], ...]:
    """(word, stem) of a label made of words and spaces only; () for any other label (it matches only as written)."""
    if len(label) < MENTION_MIN_CHARS or _LABEL_WORD_RE.sub("", label).strip():
        return ()
    return tuple((w, _word_form(w)) for w in _LABEL_WORD_RE.findall(label))


def _word_matches(word: str, form: str, label_word: str, label_form: str, *, prefix: bool) -> bool:
    if len(label_word) < _FORM_MIN_CHARS:
        return word == label_word
    return form == label_form or (
        prefix and len(label_form) >= _FORM_MIN_CHARS and word.startswith(label_form)
    )


def _inflected_spans(
    graph: EntityGraph, norm: str, vocabulary: Iterable[str], admitted: AdmittedLabels | None
) -> list[tuple[int, int, str]]:
    """Word forms of the labels in `norm`. A one-word label needs the same stem («начислений» — «Начисления»; «сборка»
    is not «Сбор»); in a label of several words, where every word must line up, a word may also begin with the
    label word's stem — the authorized search's own rule (`term_matches_text`), which the light stemmer needs for
    «кабинета» (stem «кабинет») against «кабинет» (stem «кабин»)."""
    words: list[tuple[int, int, str, str]] = []
    for m in _LABEL_WORD_RE.finditer(norm):
        # a part of a hyphenated identifier («aris» of «int-aris-nightly») names nothing — as in the exact match — and
        # no label runs across it
        compound = norm[m.start() - 1 : m.start()] == "-" or norm[m.end() : m.end() + 1] == "-"
        word = "\0" if compound else m.group()
        words.append((m.start(), m.end(), word, word if compound else _word_form(word)))
    by_form: dict[str, list[int]] = {}
    by_prefix: dict[str, list[int]] = {}
    for i, (_start, _end, word, form) in enumerate(words):
        if word != "\0":
            by_form.setdefault(form, []).append(i)
            by_prefix.setdefault(word[:_FORM_MIN_CHARS], []).append(i)
    # a stem keeps at least the first three letters of its word: only a label whose first word begins like a word of
    # the text is stemmed (the vocabulary of a large projection costs a slice and a set lookup per label — PF-01)
    heads = {word[:_HEAD_CHARS] for _start, _end, word, _form in words}
    spans: list[tuple[int, int, str]] = []
    for label in vocabulary:
        if label.split(" ", 1)[0][:_HEAD_CHARS] not in heads:
            continue
        wanted = _label_words(label)
        if not wanted:
            continue
        prefix = len(wanted) > 1
        first_form = wanted[0][1]
        starts = set(by_form.get(first_form, ()))
        if prefix and len(first_form) >= _FORM_MIN_CHARS:
            starts.update(by_prefix.get(first_form[:_FORM_MIN_CHARS], ()))
        found = [
            i
            for i in sorted(starts)
            if i + len(wanted) <= len(words)
            and all(
                _word_matches(words[i + j][2], words[i + j][3], lw, lf, prefix=prefix)
                for j, (lw, lf) in enumerate(wanted)
            )
        ]
        if not found or (admitted is not None and not admitted.names(graph, label)):
            continue
        spans += [(words[i][0], words[i + len(wanted) - 1][1], label) for i in found]
    return spans


# --- neighbourhood --------------------------------------------------------------------------------------------------
@dataclass
class Neighbourhood:
    start: str
    steps: list[Step]
    nodes: list[str]
    work: Work
    total_edges: int
    next_cursor: int | None


def neighbourhood(
    adjacent: Adjacency,
    start: str,
    *,
    direction: Direction = "both",
    hops: int = 1,
    caps: Caps = DEFAULT_CAPS,
    cursor: int = 0,
    limit: int | None = None,
) -> Neighbourhood:
    """Bounded BFS from `start` up to `hops` (≤ caps.hops). Edges are paged in a stable discovery order."""
    work = Work(caps)
    hops = max(1, min(hops, caps.hops))
    page = max(1, min(limit or caps.page, caps.page))
    seen = {start}
    work.visit()
    order: list[str] = []
    steps: list[Step] = []
    edge_seen: set[str] = set()
    frontier = deque([(start, 0)])
    while frontier and not work.truncated:
        node, level = frontier.popleft()
        stepped = adjacent(node, work, direction)  # lazy: an edge is counted before its view is built (PF-01)
        if level >= hops:
            if any(s.end not in seen for s in stepped):
                work.beyond_depth = True
            continue
        for step in stepped:
            if not work.examine():
                frontier.clear()
                break
            if step.edge.id not in edge_seen:
                edge_seen.add(step.edge.id)
                steps.append(step)
            if step.end in seen:
                continue
            if not work.visit():
                frontier.clear()
                break
            seen.add(step.end)
            order.append(step.end)
            frontier.append((step.end, level + 1))
    shown = steps[cursor : cursor + page]
    next_cursor = cursor + page if cursor + page < len(steps) else None
    if next_cursor is not None:
        work.stop("page_limit")
    return Neighbourhood(start, shown, order, work, len(steps), next_cursor)


# --- paths ----------------------------------------------------------------------------------------------------------
@dataclass
class PathResult:
    status: Literal["found", "not_found", "not_found_within_bounds"]
    paths: list[list[Step]]
    mode: PathMode
    work: Work
    # how many shortest paths the search found (≥ len(paths); more than `caps.paths` → `path_count_limit`), M14.1 GR-10
    total: int = 0


def _passes(step: Step, mode: PathMode) -> bool:
    """`flow`: only a data-flow edge walked WITH the data; `dependency`: only `depends_on` walked from the dependent to
    what it depends on; `connected`: any edge either way. The modes never mix (M14.1 GR-04)."""
    if mode == "connected":
        return True
    edge = step.edge
    ends = (flow_ends if mode == "flow" else dependency_ends)(
        edge.graph, edge.predicate, edge.source, edge.target
    )
    return ends is not None and ends == (step.start, step.end)


def path_meaning(path: list[Step]) -> PathMeaning:
    """What a found path states (order §9.1): a data flow when every edge moves data the way the walk goes, a dependency
    when every edge is `depends_on` walked along its arrow, otherwise only connectivity — a mixed chain never becomes a
    flow or a dependency."""
    if path and all(_passes(s, "flow") for s in path):
        return "data_flow"
    if path and all(_passes(s, "dependency") for s in path):
        return "dependency"
    return "connected"


def path_id(graph: GraphKind, meaning: PathMeaning, path: list[Step]) -> str:
    """A stable id of a path: its graph, its meaning and its edges in walk order (the same path in another answer gets
    the same id; a path of another graph or meaning never does)."""
    key = "|".join([graph, meaning, *(f"{s.edge.id}>{s.traversal}" for s in path)])
    return "path:" + hashlib.sha256(key.encode()).hexdigest()[:16]


def path_eligibility(path: list[Step]) -> Eligibility:
    """The weakest admission of the path's edges: a path is confirmed only when every edge is."""
    order = {"verified": 2, "declared_unapproved": 1, "historical": 0}
    return min((s.edge.eligibility for s in path), key=lambda e: order[e], default="verified")


def paths_between(
    adjacent: Adjacency,
    source: str,
    target: str,
    *,
    mode: PathMode = "connected",
    caps: Caps = DEFAULT_CAPS,
    max_length: int | None = None,
    known: Callable[[str], bool] | None = None,
) -> PathResult:
    """Up to `caps.paths` shortest paths (all of the same minimal length) found by one layered BFS.

    `connected`: edges in either direction — the answer means «linked», never «flows» or «depends». `flow`: only edges
    that carry a data / dependency direction, walked WITH it (a `references` link never joins a flow)."""
    work = Work(caps)
    length = max(1, min(max_length or caps.path_length, caps.path_length))
    if known is not None and not (known(source) and known(target)):
        return PathResult("not_found", [], mode, work)  # an end the projection does not hold: nothing to walk
    if source == target:
        return PathResult("found", [[]], mode, work)
    work.visit()
    dist = {source: 0}
    parents: dict[str, list[Step]] = {}
    layer = [source]
    found = False
    depth = 0
    while layer and not found and work.truncated is False:
        if depth >= length:
            if any(s.end not in dist for n in layer for s in adjacent(n, work) if _passes(s, mode)):
                work.stop("depth_limit")
            break
        nxt: list[str] = []
        for node in layer:
            for step in adjacent(node, work):
                if not _passes(step, mode):
                    continue  # skipped, but counted: the adjacency considered it (PF-01)
                if not work.examine():
                    break
                other = step.end
                if other in dist and dist[other] <= depth:
                    continue  # an earlier layer: not on a shortest path
                if other not in dist:
                    if not work.visit():
                        break
                    dist[other] = depth + 1
                    nxt.append(other)
                parents.setdefault(other, []).append(step)
                if other == target:
                    found = True
            if work.truncated:
                break
        layer = nxt
        depth += 1
    if not found:
        return PathResult("not_found_within_bounds" if work.truncated else "not_found", [], mode, work)
    # how many shortest paths exist (counted over the parent DAG, layer by layer — no enumeration)
    count: dict[str, int] = {source: 1}
    for node in sorted(dist, key=lambda n: dist[n]):
        if node != source:
            count[node] = sum(
                count.get(s.start, 0) for s in parents.get(node, []) if dist.get(s.start) == dist[node] - 1
            )
    total = count.get(target, 0)
    if total > caps.paths:
        work.stop("path_count_limit")
    paths: list[list[Step]] = []

    def unwind(node: str, tail: list[Step]) -> None:
        if node == source:
            paths.append(list(reversed(tail)))
            return
        for step in parents.get(node, []):
            if len(paths) >= caps.paths:
                return
            if dist.get(step.start, -1) == dist[node] - 1:
                unwind(step.start, [*tail, step])

    unwind(target, [])
    return PathResult("found", paths, mode, work, total=max(total, len(paths)))


# --- derived data flows (entity graph) ------------------------------------------------------------------------------
@dataclass(frozen=True)
class DerivedFlow:
    """«S → I → T» concluded from TWO stored edges, `I reads_from S` and `I writes_to T`. A labelled conclusion, never a
    new edge; its eligibility is the weaker of the two."""

    source: str
    via: str
    target: str
    reads: Edge
    writes: Edge

    @property
    def eligibility(self) -> Eligibility:
        order = {"verified": 2, "declared_unapproved": 1, "historical": 0}
        return min((self.reads.eligibility, self.writes.eligibility), key=lambda e: order[e])

    def as_dict(self) -> dict[str, object]:
        return {
            "derived": True,
            "kind": "data_flow",
            "from": self.source,
            "via": self.via,
            "to": self.target,
            "edge_ids": [self.reads.id, self.writes.id],
            "edges": [self.reads.as_dict(), self.writes.as_dict()],
            "eligibility": self.eligibility,
            "note": "Вывод из двух объявленных связей (читает из + записывает в), а не отдельная связь в графе.",
        }


def derived_flows(
    graph: EntityGraph,
    entity: str,
    *,
    eligible: frozenset[str] = ELIGIBLE_DEFAULT,
    caps: Caps = DEFAULT_CAPS,
    declared_ok: DocOk | None = None,
    basis: Basis | None = None,
) -> tuple[list[DerivedFlow], Work]:
    """Data flows that pass through, start at or end at `entity`, each from a `reads_from` and a `writes_to` edge of
    the same integration. Bounded by the examined-edge cap."""
    work = Work(caps)
    adjacent = entity_adjacency(
        graph,
        predicates=frozenset({"reads_from", "writes_to"}),
        eligible=eligible,
        declared_ok=declared_ok,
        basis=basis,
    )
    integrations: list[str] = []
    for step in adjacent(entity, work):
        if not work.examine():
            break
        # the entity is the integration itself (out), or the dataset / system an integration reads or writes (in)
        integrations.append(entity if step.traversal == "out" else step.edge.source)
    flows: list[DerivedFlow] = []
    for integration in dict.fromkeys(integrations):
        reads: list[Edge] = []
        writes: list[Edge] = []
        for step in adjacent(integration, work, "out"):
            if not work.examine():
                break
            (reads if step.edge.predicate == "reads_from" else writes).append(step.edge)
        for r in reads:
            for w in writes:
                if entity in (r.target, integration, w.target):
                    flows.append(DerivedFlow(r.target, integration, w.target, r, w))
        if work.truncated:
            break
    if len(flows) > caps.paths * 10:
        work.stop("page_limit")
        flows = flows[: caps.paths * 10]
    return flows, work


# --- documents, evidence and diagnostics of the entity graph --------------------------------------------------------
def _evidence_row(ref: EvidenceRef) -> dict[str, object]:
    return {
        "document_id": ref.document_id,
        "revision": ref.revision,
        "status": ref.status,
        "field": ref.field,
        "section": ref.section,
        "start_offset": ref.start_offset,
        "end_offset": ref.end_offset,
        "excerpt": ref.excerpt,
        "snippet_hash": ref.snippet_hash,
        # a declaration without an exact span is a STRUCTURED declaration: the field and revision, never a made-up quote
        "support": "verbatim" if ref.excerpt else "structured_declaration",
    }


def entity_documents(
    graph: EntityGraph, entity: str, *, caps: Caps = DEFAULT_CAPS, declared_ok: DocOk | None = None
) -> list[dict[str, object]]:
    """The visible documents that DECLARE the entity (`entities[i]`) apart from those that only give evidence of a
    relation of it (`entity_relations[i]`) — a declaration is not a mention. With `declared_ok`, only documents in a
    status the reader included."""
    ent = graph.entities.get(entity)
    if ent is None:
        return []
    by_doc: dict[str, dict[str, object]] = {}
    for ref in ent.provenance:
        if declared_ok is not None and not declared_ok(ref.document_id):
            continue
        row = by_doc.setdefault(
            ref.document_id, {"document_id": ref.document_id, "roles": [], "evidence": []}
        )
        _append(row, "declares", ref)
    for rel in (*graph.out_adj.get(entity, ()), *graph.in_adj.get(entity, ())):
        for ref in rel.evidence:
            if declared_ok is not None and not declared_ok(ref.document_id):
                continue
            row = by_doc.setdefault(
                ref.document_id, {"document_id": ref.document_id, "roles": [], "evidence": []}
            )
            _append(row, "relation_evidence", ref)
    rows = []
    for doc_id in sorted(by_doc):
        row = by_doc[doc_id]
        doc = graph.documents.get(doc_id)
        if doc is None:
            continue  # not in the reader's projection
        row.update({"title": doc.title, "status": doc.status, "revision": doc.revision})
        rows.append(row)
    return rows[: caps.page]


def _append(row: dict[str, object], role: str, ref: EvidenceRef) -> None:
    roles = row["roles"]
    evidence = row["evidence"]
    assert isinstance(roles, list) and isinstance(evidence, list)
    if role not in roles:
        roles.append(role)
    if len(evidence) < 5:
        evidence.append(_evidence_row(ref))


def evidence_of_entity_item(
    graph: EntityGraph, item_id: str, declared_ok: DocOk | None = None
) -> dict[str, object] | None:
    """The exact support of an entity or an entity relation of the reader's projection, or None (absent = unknown).
    With `declared_ok`, only declarations in a status the reader included count."""

    def admitted(refs: tuple[EvidenceRef, ...]) -> list[dict[str, object]]:
        return [_evidence_row(r) for r in refs if declared_ok is None or declared_ok(r.document_id)]

    if item_id in graph.entities:
        if not entity_admitted(graph, item_id, declared_ok):
            return None
        return {"id": item_id, "type": "entity", "evidence": admitted(graph.entities[item_id].provenance)}
    for rel in graph.relations:
        if rel.id == item_id:
            view = entity_edge(rel, declared_ok, graph)
            if view is None:
                return None
            return {
                "id": rel.id,
                "type": "entity_relation",
                "edge": view.as_dict(),
                "evidence": admitted(rel.evidence),
            }
    return None


def evidence_of_doc_edge(
    graph: g.CanonicalGraph, edge_id: str, declared_ok: DocOk | None = None
) -> dict[str, object] | None:
    for edge in graph.edges:
        if edge.id == edge_id:
            if declared_ok is not None and edge.declared_in and not declared_ok(edge.declared_in):
                return None
            if not ends_admitted(edge, declared_ok):
                return None
            view = doc_edge(edge, graph)
            return {
                "id": edge.id,
                "type": "document_relation",
                "edge": view.as_dict(),
                "evidence": [
                    {
                        "document_id": edge.declared_in,
                        "revision": edge.revision,
                        "field": place,
                        "support": "structured_declaration",
                    }
                    for place in (edge.provenance or ((edge.field,) if edge.field else ()))
                ],
            }
    return None


def entity_diagnostics(
    graph: EntityGraph,
    item_id: str,
    *,
    caps: Caps = DEFAULT_CAPS,
    declared_ok: DocOk | None = None,
    basis: Basis | None = None,
) -> list[dict[str, object]]:
    """Conflicts, ambiguities and gaps of the reader's projection that concern `item_id` (an entity, a relation or a
    document). The projection holds only visible documents, so a diagnostic never names a hidden source."""
    rows: list[dict[str, object]] = []
    ent = graph.entities.get(item_id)
    labels = {normalize_label(x) for x in (ent.key, ent.canonical_name, *ent.aliases)} if ent else set()
    for diag in graph.diagnostics:
        hit = (
            item_id in diag.candidates
            or diag.document_id == item_id
            or diag.label == item_id
            or (diag.label is not None and normalize_label(diag.label) in labels)
        )
        if hit and basis is not None:
            basis.documents.update(diag.sources)
            if diag.document_id:
                basis.documents.add(diag.document_id)
            basis.entities.update(c for c in diag.candidates if c.startswith("ent:"))
        if hit and (declared_ok is None or diag.document_id is None or declared_ok(diag.document_id)):
            rows.append(
                {
                    "code": diag.code,
                    "severity": diag.severity,
                    "message": diag.message,
                    "document_id": diag.document_id,
                    "field": diag.field,
                    "candidates": list(diag.candidates),
                }
            )
        if len(rows) >= caps.page:
            break
    return rows
