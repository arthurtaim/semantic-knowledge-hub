"""M14.1 PF-01: graph operations do work bounded by their caps, whatever the degree of a hub.

The audit (PF-01, GR-12) measured the REAL work: an edge view was built for every incident relation before the cap was
checked, filtered edges were not counted at all, and every view re-scanned the whole declaration list of both ends —
O(degree · declarations). These tests count the real work (edge views built, `declared_ok` calls), not the reported
counter.
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from app.services import graph as g
from app.services import graph_ops as ops
from app.services.entity_graph import DocRef, Entity, EntityGraph, EntityRelation, EvidenceRef

HUB = "ent:system:hub"
CAPS = ops.DEFAULT_CAPS


def _ref(doc: str, status: str, field: str = "entity_relations[0]") -> EvidenceRef:
    return EvidenceRef(document_id=doc, revision=f"rev-{doc}", status=status, field=field, path=f"{doc}.md")


def _entity(ent_id: str, declared_by: list[str], status: str = "approved") -> Entity:
    kind, key = ent_id.split(":")[1:]
    return Entity(
        id=ent_id,
        kind=kind,
        key=key,
        canonical_name=key,
        aliases=(),
        normalized_key=key.casefold(),
        status="verified" if status == "approved" else "declared",
        description=None,
        scope=None,
        synthetic=True,
        provenance=tuple(_ref(d, status, "entities[0]") for d in declared_by),
    )


def _hub_graph(degree: int, *, status: str = "approved") -> EntityGraph:
    """A hub declared in every document; `degree` integrations, each in its own document, read from it."""
    docs = [f"SYN-D{i:06d}" for i in range(degree)]
    entities = {HUB: _entity(HUB, docs)}
    relations = []
    for i, doc in enumerate(docs):
        integration = f"ent:integration:i{i:06d}"
        entities[integration] = _entity(integration, [doc], status)
        relations.append(
            EntityRelation(
                id=f"rel:{integration}:reads_from:{HUB}",
                subject_id=integration,
                predicate="reads_from",
                object_id=HUB,
                status="verified" if status == "approved" else "declared",
                evidence=(_ref(doc, status),),
            )
        )
    refs = {d: DocRef(d, f"Документ {d}", status, f"rev-{d}", f"{d}.md") for d in docs}
    return EntityGraph("g1", entities, relations, [], refs)


def _gedge(edge_id: str, source: str, target: str, relation: str, declared_in: str) -> g.GraphEdge:
    return g.GraphEdge(
        id=edge_id,
        source=g.doc_node_id(source),
        target=g.doc_node_id(target),
        type=relation,
        origin="canonical_metadata",
        verified=False,
        declared_in=declared_in,
        field=f"relations.{relation}",
        path=f"{declared_in}.md",
        revision=f"rev-{declared_in}",
    )


class _Counter:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, document_id: str) -> bool:
        self.calls += 1
        return True


@contextmanager
def _views(monkeypatch: pytest.MonkeyPatch, name: str) -> Iterator[list[int]]:
    """Count the edge views `graph_ops.<name>` builds."""
    built = [0]
    original: Callable[..., Any] = getattr(ops, name)

    def counting(*args: Any, **kwargs: Any) -> Any:
        built[0] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(ops, name, counting)
    yield built


def _neighbours_doc_ok_calls(degree: int) -> int:
    graph = _hub_graph(degree)
    doc_ok = _Counter()
    adj = ops.entity_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT, declared_ok=doc_ok)
    ops.neighbourhood(adj, HUB, hops=1)
    return doc_ok.calls


def test_pf01_declaration_checks_grow_linearly_with_the_degree_of_a_hub() -> None:
    """Before M14.1 every edge view re-checked every declaration of the hub: 4× the work per doubling."""
    calls = [_neighbours_doc_ok_calls(d) for d in (200, 400, 800)]
    growth = [b / a for a, b in itertools.pairwise(calls)]
    assert all(r <= 2.2 for r in growth), (calls, growth)


def test_pf01_a_hub_of_draft_relations_builds_a_bounded_number_of_edge_views(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every relation is a draft the default request filters out: before M14.1 a view was built for each one and
    none was counted (`examined = 0`)."""
    graph = _hub_graph(12_000, status="draft")
    adj = ops.entity_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    with _views(monkeypatch, "entity_edge") as built:
        hood = ops.neighbourhood(adj, HUB, hops=1)
    assert built[0] <= CAPS.considered
    assert hood.work.considered <= CAPS.considered and "edge_limit" in hood.work.reasons
    assert hood.steps == []


def test_pf01_a_document_hub_of_filtered_edges_builds_a_bounded_number_of_views(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    degree = 12_000
    edges = [
        _gedge(f"e{i:06d}", "SYN-HUB", f"SYN-L{i:06d}", "references", f"SYN-L{i:06d}") for i in range(degree)
    ]
    nodes = {
        n: g.GraphNode(id=n, kind="document", label=n, document_id=n.removeprefix("doc:"), status="draft")
        for n in {"doc:SYN-HUB", *(e.target for e in edges)}
    }
    graph = g.CanonicalGraph("g1", nodes, edges, [])
    adj = ops.doc_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    with _views(monkeypatch, "doc_edge") as built:
        hood = ops.neighbourhood(adj, "SYN-HUB", hops=1)
        path = ops.paths_between(adj, "SYN-HUB", "SYN-L000001")
    assert built[0] <= 2 * CAPS.considered
    assert hood.steps == [] and "edge_limit" in hood.work.reasons
    assert path.status == "not_found_within_bounds" and path.work.considered <= CAPS.considered


def _flow_adjacency(references: int) -> ops.Adjacency:
    """SYN-S with `references` reference links (no data direction) and one dependency SYN-S → SYN-T."""
    edges = [("SYN-S", "references", f"SYN-M{i:05d}", "SYN-S") for i in range(references)]
    edges.append(("SYN-S", "depends_on", "SYN-T", "SYN-S"))
    ids = {x for e in edges for x in (e[0], e[2])}
    nodes = {
        g.doc_node_id(i): g.GraphNode(
            id=g.doc_node_id(i), kind="document", label=i, document_id=i, status="approved"
        )
        for i in ids
    }
    graph = g.CanonicalGraph(
        "g1",
        nodes,
        [_gedge(f"e:{s}:{t}", s, t, r, d) for s, r, t, d in edges],
        [],
    )
    return ops.doc_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT)


def _uncounted_skips(adjacency: ops.Adjacency) -> ops.Adjacency:
    """The pre-M14.1 walk (negative control): edges without a data direction are walked but never counted."""

    def adjacent(node: str, work: ops.Work, direction: Any = "both") -> Iterator[Any]:
        scratch = ops.Work(work.caps)
        for step in adjacency(node, scratch, direction):
            if ops._passes(step, "flow"):
                if not work.consider():
                    return
                yield step

    return adjacent


def _flow_search(
    references: int, wrap: Callable[[ops.Adjacency], ops.Adjacency] | None = None
) -> ops.PathResult:
    adjacency = _flow_adjacency(references)
    return ops.paths_between(wrap(adjacency) if wrap else adjacency, "SYN-S", "SYN-T", mode="flow")


def test_pf01_a_flow_search_counts_the_edges_it_skips() -> None:
    """`flow` mode skips edges without a data direction; before M14.1 they were walked and never counted. 8 000 skipped
    references reach the edge cap: the search says it was cut (never a finished «not found»); 100 skipped references
    are each counted and the finished search may say «not found» (the dependency does not carry data S → T).
    (Strengthened by the M14.1 independent pass: the status was `found` or `not_found_within_bounds`.)"""
    cut = _flow_search(8_000)
    assert cut.status == "not_found_within_bounds", cut.status
    assert cut.work.considered == CAPS.considered and "edge_limit" in cut.work.reasons
    small = _flow_search(100)
    assert small.status == "not_found" and small.work.considered == 101


def test_pf01_mutation_control_skipped_edges_not_counted_say_absent() -> None:
    """Control: the skipped edges walked without being counted — the cut search reports a finished «not found»."""
    cut = _flow_search(8_000, _uncounted_skips)
    assert cut.status == "not_found" and cut.work.considered < CAPS.considered


def test_pf01_derived_flows_through_a_hub_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    graph = _hub_graph(12_000)
    with _views(monkeypatch, "entity_edge") as built:
        _, work = ops.derived_flows(graph, HUB, declared_ok=lambda d: True)
    assert built[0] <= CAPS.considered and work.considered <= CAPS.considered
    assert work.truncated


def test_pf01_the_neighbours_of_a_64k_hub_answer_within_the_budget() -> None:
    """G-PERF: the neighbour question on a 64 000-relation hub stays far below the 2 s bound of one request."""
    graph = _hub_graph(64_000)
    allowed = set(graph.documents)
    adj = ops.entity_adjacency(
        graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT, declared_ok=allowed.__contains__
    )
    started = time.perf_counter()
    hood = ops.neighbourhood(adj, HUB, hops=2)
    ops.derived_flows(graph, HUB, declared_ok=allowed.__contains__)
    elapsed = time.perf_counter() - started
    assert elapsed < 1.0, elapsed
    assert hood.work.examined <= CAPS.examined and hood.work.visited <= CAPS.visited
    assert len(hood.steps) <= CAPS.page and hood.work.truncated


def test_pf01_mutation_control_without_the_considered_cap_views_follow_the_degree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Negative control: with the considered-edge check disabled every draft relation of the hub becomes a view."""

    def no_cap(self: ops.Work) -> bool:
        self.considered += 1
        return True

    monkeypatch.setattr(ops.Work, "consider", no_cap)
    graph = _hub_graph(12_000, status="draft")
    adj = ops.entity_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    with _views(monkeypatch, "entity_edge") as built:
        ops.neighbourhood(adj, HUB, hops=1)
    assert built[0] > CAPS.considered
