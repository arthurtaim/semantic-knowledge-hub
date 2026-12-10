"""M14 graph operations (services/graph_ops.py) on small synthetic graphs: resolution, eligibility, direction semantics,
derived flows, bounded paths and neighbourhoods, structured truncation (T02–T11, T31, T44, T45).

Graphs are built directly from the projection dataclasses — no knowledge base, no model. Synthetic ids only.
"""

from __future__ import annotations

import gc
import time

import pytest

from app.services import graph as g
from app.services import graph_ops as ops
from app.services.entity_graph import DocRef, Entity, EntityGraph, EntityRelation, EvidenceRef


# --- builders -------------------------------------------------------------------------------------------------------
def _ref(doc: str, status: str = "approved", field: str = "entity_relations[0]") -> EvidenceRef:
    return EvidenceRef(document_id=doc, revision=f"rev-{doc}", status=status, field=field, path=f"{doc}.md")


def _entity(
    kind: str,
    key: str,
    *,
    name: str | None = None,
    aliases: tuple[str, ...] = (),
    scope: str | None = None,
    status: str = "verified",
    doc: str = "SYN-DOC-001",
) -> Entity:
    return Entity(
        id=f"ent:{kind}:{key}",
        kind=kind,
        key=key,
        canonical_name=name or key,
        aliases=aliases,
        normalized_key=key.casefold(),
        status=status,  # type: ignore[arg-type]
        description=None,
        scope=scope,
        synthetic=True,
        provenance=(_ref(doc, "approved" if status == "verified" else "draft", "entities[0]"),),
    )


def _rel(
    subject: str, predicate: str, obj: str, *, status: str = "verified", doc: str = "SYN-DOC-001"
) -> EntityRelation:
    return EntityRelation(
        id=f"rel:{subject}:{predicate}:{obj}",
        subject_id=subject,
        predicate=predicate,
        object_id=obj,
        status=status,  # type: ignore[arg-type]
        evidence=(
            _ref(doc, {"verified": "approved", "declared": "draft", "deprecated": "deprecated"}[status]),
        ),
    )


def _egraph(entities: list[Entity], relations: list[EntityRelation]) -> EntityGraph:
    docs = {
        d: DocRef(d, f"Документ {d}", "approved", f"rev-{d}", f"{d}.md")
        for d in {"SYN-DOC-001", "SYN-DOC-002"}
    }
    return EntityGraph("g1", {e.id: e for e in entities}, relations, [], docs)


def _dgraph(
    edges: list[tuple[str, str, str, str]], statuses: dict[str, str] | None = None
) -> g.CanonicalGraph:
    """edges: (source doc, relation, target doc, declaring doc)."""
    statuses = statuses or {}
    ids = {x for e in edges for x in (e[0], e[2], e[3])}
    nodes = {
        g.doc_node_id(i): g.GraphNode(
            id=g.doc_node_id(i), kind="document", label=i, document_id=i, status=statuses.get(i, "approved")
        )
        for i in ids
    }
    graph_edges = [
        g.GraphEdge(
            id=f"edge:{s}:{t}:{o}",
            source=g.doc_node_id(s),
            target=g.doc_node_id(o),
            type=t,
            origin="canonical_metadata",
            verified=statuses.get(d, "approved") == "approved",
            declared_in=d,
            field=f"relations.{t}",
            path=f"{d}.md",
            revision=f"rev-{d}",
        )
        for s, t, o, d in edges
    ]
    return g.CanonicalGraph(generation="g1", nodes=nodes, edges=graph_edges, dangling=[])


INT, SRC, DST = "ent:integration:INT-A", "ent:system:SRC-A", "ent:dataset:DST-A"


def _flow_graph(*, writes_status: str = "verified") -> EntityGraph:
    return _egraph(
        [_entity("integration", "INT-A"), _entity("system", "SRC-A"), _entity("dataset", "DST-A")],
        [_rel(INT, "reads_from", SRC), _rel(INT, "writes_to", DST, status=writes_status)],
    )


# --- resolve (T02, T03, T05) ----------------------------------------------------------------------------------------
def test_t02_resolution_follows_the_m9_rule_case_and_yo() -> None:
    graph = _egraph([_entity("system", "ЁЛКА-1", name="Ёлка Система", aliases=("ёлка",))], [])
    for label in ("ёлка-1", "ЕЛКА СИСТЕМА", "елка"):
        found = ops.resolve_entity(graph, label)
        assert found.status == "resolved" and found.candidates[0]["entity_id"] == "ent:system:ЁЛКА-1", label


def test_t03_two_systems_sharing_an_alias_stay_ambiguous_and_scope_narrows() -> None:
    graph = _egraph(
        [
            _entity("system", "STAGE-RU", aliases=("STAGE",), scope="Розница"),
            _entity("system", "STAGE-CORP", aliases=("STAGE",), scope="Корпоративный блок"),
        ],
        [],
    )
    both = ops.resolve_entity(graph, "stage")
    assert both.status == "ambiguous" and {c["entity_id"] for c in both.candidates} == {
        "ent:system:STAGE-RU",
        "ent:system:STAGE-CORP",
    }
    narrowed = ops.resolve_entity(graph, "stage", scope="розница")
    assert narrowed.status == "resolved" and narrowed.candidates[0]["key"] == "STAGE-RU"


def test_t05_an_unknown_label_is_unknown() -> None:
    assert ops.resolve_entity(_flow_graph(), "NOPE-404").status == "unknown"
    assert ops.resolve_entity(_flow_graph(), "INT-A", kind="dataset").status == "unknown"


def test_t45_thousands_of_same_named_entities_resolve_bounded() -> None:
    many = [_entity("system", f"DUP-{i:05d}", aliases=("ОДНО ИМЯ",)) for i in range(5000)]
    started = time.perf_counter()  # M14.1 PF-06: the timer covers building the projection too
    graph = _egraph(many, [])
    found = ops.resolve_entity(graph, "одно имя")
    assert time.perf_counter() - started < 1.0
    assert found.status == "ambiguous" and found.total == 5000
    assert len(found.candidates) == ops.DEFAULT_CAPS.page and found.truncated is True


def test_pf06_building_a_projection_of_same_named_entities_is_linear() -> None:
    """M14.1 PF-06: N entities that share one name — doubling N at most ~doubles the build (was O(N²))."""

    def entities(n: int) -> list[Entity]:
        return [_entity("system", f"DUP-{i:05d}", aliases=("ОДНО ИМЯ",)) for i in range(n)]

    def once(many: list[Entity]) -> float:
        started = time.process_time()
        _egraph(many, [])
        return time.process_time() - started

    # The build's own CPU time, not the wall clock: other processes on the machine (a parallel test run, a mutation
    # campaign) do not enter the ratio (M14.1 F-141-01). Interleaved best-of-7: CPU-frequency drift hits both sizes
    # alike; the collector's pauses are noise, not the build's complexity. The bound (2.2 per doubling) is the audit
    # card's and is not changed.
    # Contention for caches and memory bandwidth only ever INFLATES the ratio, while an O(N²) build gives ≈ 3.8 on every
    # attempt: the least ratio of up to three attempts is the estimate, the first attempt within the bound ends it.
    eight, sixteen = entities(8000), entities(16000)
    ratios: list[float] = []
    for _attempt in range(3):
        small = large = float("inf")
        gc.collect()
        gc.disable()
        try:
            for _ in range(7):
                small = min(small, once(eight))
                large = min(large, once(sixteen))
        finally:
            gc.enable()
        ratios.append(large / small)
        if ratios[-1] <= 2.2:
            break
    assert min(ratios) <= 2.2, ratios


# --- derived flows and direction (T06, T10) -------------------------------------------------------------------------
def test_t06_reads_from_plus_writes_to_is_a_derived_flow_with_both_edges() -> None:
    graph = _flow_graph()
    for start in (DST, INT, SRC):
        flows, work = ops.derived_flows(graph, start)
        assert [(f.source, f.via, f.target) for f in flows] == [(SRC, INT, DST)], start
        row = flows[0].as_dict()
        assert row["derived"] is True and row["edge_ids"] == [
            f"rel:{INT}:reads_from:{SRC}",
            f"rel:{INT}:writes_to:{DST}",
        ]
        assert not work.truncated
    reads = flows[0].reads.as_dict()
    # the stored arrow of «reads_from» is I → S; the data goes S → I — both are said, never confused
    assert (reads["from"], reads["to"]) == (INT, SRC) and reads["flow"] == {"from": SRC, "to": INT}


def test_t06_an_unapproved_half_keeps_the_flow_out_by_default_and_labelled_on_request() -> None:
    graph = _flow_graph(writes_status="declared")
    assert ops.derived_flows(graph, DST)[0] == []
    flows, _ = ops.derived_flows(graph, DST, eligible=ops.ELIGIBLE_ALL)
    assert flows and flows[0].eligibility == "declared_unapproved"


def test_flow_mode_walks_with_the_data_and_connected_mode_does_not_claim_flow() -> None:
    graph = _flow_graph()
    adj = ops.entity_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    forward = ops.paths_between(adj, SRC, DST, mode="flow")
    assert forward.status == "found" and [s.edge.predicate for s in forward.paths[0]] == [
        "reads_from",
        "writes_to",
    ]
    assert [s.traversal for s in forward.paths[0]] == ["in", "out"]
    backward = ops.paths_between(adj, DST, SRC, mode="flow")
    assert backward.status == "not_found" and not backward.work.truncated  # against the data: no flow
    assert ops.paths_between(adj, DST, SRC, mode="connected").status == "found"


def test_t10_structural_predicates_never_join_a_flow_path() -> None:
    graph = _egraph(
        [_entity("dataset", "DS-1"), _entity("business_entity", "BE-1"), _entity("attribute", "AT-1")],
        [
            _rel("ent:dataset:DS-1", "represents", "ent:business_entity:BE-1"),
            _rel("ent:business_entity:BE-1", "has_attribute", "ent:attribute:AT-1"),
        ],
    )
    adj = ops.entity_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    assert ops.paths_between(adj, "ent:dataset:DS-1", "ent:attribute:AT-1", mode="flow").status == "not_found"
    connected = ops.paths_between(adj, "ent:dataset:DS-1", "ent:attribute:AT-1", mode="connected")
    assert connected.status == "found"
    assert all(s.edge.as_dict()["flow"] is None for s in connected.paths[0])  # «linked», not «flows»


# --- document graph: transitive dependency, references, eligibility (T08, T09, T11) ---------------------------------
def test_t09_a_dependency_chain_is_a_path_of_two_edges_not_a_direct_edge() -> None:
    graph = _dgraph([("SYN-A", "depends_on", "SYN-B", "SYN-A"), ("SYN-B", "depends_on", "SYN-C", "SYN-B")])
    adj = ops.doc_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    # M14.1 GR-04: a dependency chain is found as a DEPENDENCY, never as a data flow
    assert ops.paths_between(adj, "SYN-A", "SYN-C", mode="flow").status == "not_found"
    found = ops.paths_between(adj, "SYN-A", "SYN-C", mode="dependency")
    assert found.status == "found" and [(s.start, s.end) for s in found.paths[0]] == [
        ("SYN-A", "SYN-B"),
        ("SYN-B", "SYN-C"),
    ]
    assert all(e.target != g.doc_node_id("SYN-C") or e.source != g.doc_node_id("SYN-A") for e in graph.edges)


def test_t08_a_wikilink_is_connected_but_never_a_dependency_flow() -> None:
    graph = _dgraph([("SYN-A", "references", "SYN-B", "SYN-A")])
    adj = ops.doc_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    assert ops.paths_between(adj, "SYN-A", "SYN-B", mode="flow").status == "not_found"
    step = ops.paths_between(adj, "SYN-A", "SYN-B", mode="connected").paths[0][0]
    assert step.edge.as_dict()["kind"] == "reference" and step.edge.as_dict()["flow"] is None


def test_t11_edges_of_unapproved_documents_are_out_by_default_and_labelled_on_request() -> None:
    graph = _dgraph(
        [("SYN-A", "depends_on", "SYN-B", "SYN-A"), ("SYN-B", "depends_on", "SYN-C", "SYN-B")],
        statuses={"SYN-B": "draft"},
    )
    strict = ops.doc_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    assert ops.paths_between(strict, "SYN-A", "SYN-C").status == "not_found"
    loose = ops.doc_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_ALL)
    path = ops.paths_between(loose, "SYN-A", "SYN-C").paths[0]
    assert [s.edge.eligibility for s in path] == ["verified", "declared_unapproved"]
    assert [s.edge.as_dict()["confirmed"] for s in path] == [True, False]


# --- bounds and truncation (T31, T44) -------------------------------------------------------------------------------
def _chain(n: int) -> g.CanonicalGraph:
    return _dgraph([(f"SYN-{i:05d}", "depends_on", f"SYN-{i + 1:05d}", f"SYN-{i:05d}") for i in range(n)])


def test_t31_a_path_beyond_the_depth_bound_is_not_found_within_bounds_not_absent() -> None:
    adj = ops.doc_adjacency(_chain(10), predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    cut = ops.paths_between(adj, "SYN-00000", "SYN-00009")
    assert cut.status == "not_found_within_bounds" and "depth_limit" in cut.work.reasons
    within = ops.paths_between(adj, "SYN-00000", "SYN-00006")
    assert within.status == "found" and len(within.paths[0]) == 6
    isolated = _dgraph([("SYN-X", "depends_on", "SYN-Y", "SYN-X"), ("SYN-P", "depends_on", "SYN-Q", "SYN-P")])
    exhausted = ops.paths_between(
        ops.doc_adjacency(isolated, predicates=None, eligible=ops.ELIGIBLE_DEFAULT), "SYN-X", "SYN-Q"
    )
    assert exhausted.status == "not_found" and not exhausted.work.truncated


def test_t44_cycles_and_self_loops_terminate() -> None:
    edges = [(f"SYN-{i}", "references", f"SYN-{(i + 1) % 5}", f"SYN-{i}") for i in range(5)]
    edges.append(("SYN-0", "references", "SYN-0", "SYN-0"))
    adj = ops.doc_adjacency(_dgraph(edges), predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    found = ops.paths_between(adj, "SYN-0", "SYN-3")
    assert found.status == "found" and len(found.paths[0]) == 2  # 0 → 4 → 3 the short way round
    hood = ops.neighbourhood(adj, "SYN-0", hops=2)
    assert set(hood.nodes) == {"SYN-1", "SYN-4", "SYN-2", "SYN-3"}


def test_t44_a_dense_diamond_returns_at_most_three_paths_and_says_there_are_more() -> None:
    width = 30
    edges = [("SYN-S", "depends_on", f"SYN-M{i:02d}", "SYN-S") for i in range(width)]
    edges += [(f"SYN-M{i:02d}", "depends_on", "SYN-T", f"SYN-M{i:02d}") for i in range(width)]
    adj = ops.doc_adjacency(_dgraph(edges), predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    found = ops.paths_between(adj, "SYN-S", "SYN-T", mode="dependency")  # M14.1 GR-04: not «flow»
    assert found.status == "found" and len(found.paths) == 3 and all(len(p) == 2 for p in found.paths)
    assert "path_count_limit" in found.work.reasons
    assert found.total == width  # M14.1 GR-10: how many there are, so the answer can say «3 of 30»


def test_t44_a_high_fan_out_hub_is_bounded_by_the_work_caps() -> None:
    hub = [("SYN-HUB", "references", f"SYN-L{i:05d}", "SYN-HUB") for i in range(3000)]
    adj = ops.doc_adjacency(_dgraph(hub), predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    started = time.perf_counter()
    hood = ops.neighbourhood(adj, "SYN-HUB", hops=2)
    assert time.perf_counter() - started < 2.0
    assert hood.work.visited <= ops.DEFAULT_CAPS.visited and hood.work.examined <= ops.DEFAULT_CAPS.examined
    assert hood.work.truncated and len(hood.steps) <= ops.DEFAULT_CAPS.page
    graph = _dgraph(hub)
    missing = ops.paths_between(
        adj, "SYN-L00000", "SYN-NOWHERE", known=lambda d: g.doc_node_id(d) in graph.nodes
    )
    assert missing.status == "not_found"  # an unknown node: nothing to walk, not a truncation


@pytest.mark.parametrize("size", [100, 1000, 10000])
def test_t44_long_chains_stay_bounded(size: int) -> None:
    adj = ops.doc_adjacency(_chain(size), predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    started = time.perf_counter()
    result = ops.paths_between(adj, "SYN-00000", f"SYN-{size:05d}")
    assert time.perf_counter() - started < 1.0
    assert result.status == "not_found_within_bounds" and result.work.examined <= ops.DEFAULT_CAPS.examined


def test_mutation_control_without_the_edge_cap_the_hub_bound_is_exceeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Negative control: with the examined-edge check disabled the same hub walk examines far more than the cap —
    so the bound assertion above would catch a regression."""
    hub = [("SYN-HUB", "references", f"SYN-L{i:05d}", "SYN-HUB") for i in range(3000)]
    adj = ops.doc_adjacency(_dgraph(hub), predicates=None, eligible=ops.ELIGIBLE_DEFAULT)

    def no_cap(self: ops.Work) -> bool:
        self.examined += 1
        return True

    monkeypatch.setattr(ops.Work, "examine", no_cap)
    monkeypatch.setattr(ops.Work, "visit", lambda self: True)
    hood = ops.neighbourhood(adj, "SYN-HUB", hops=2)
    assert hood.work.examined > ops.DEFAULT_CAPS.examined


# --- documents, evidence and diagnostics of an entity ---------------------------------------------------------------
def test_entity_documents_tell_a_declaration_from_relation_evidence() -> None:
    graph = _egraph(
        [_entity("integration", "INT-A", doc="SYN-DOC-001"), _entity("system", "SRC-A", doc="SYN-DOC-001")],
        [_rel(INT, "reads_from", SRC, doc="SYN-DOC-002")],
    )
    rows = {r["document_id"]: r for r in ops.entity_documents(graph, INT)}
    assert rows["SYN-DOC-001"]["roles"] == ["declares"]
    assert rows["SYN-DOC-002"]["roles"] == ["relation_evidence"]
    ev = rows["SYN-DOC-002"]["evidence"][0]  # type: ignore[index]
    assert (
        ev["support"] == "structured_declaration" and ev["revision"] == "rev-SYN-DOC-002"
    )  # no made-up quote (T12)


def test_evidence_lookup_answers_only_items_of_the_projection() -> None:
    graph = _flow_graph()
    rel_id = f"rel:{INT}:reads_from:{SRC}"
    found = ops.evidence_of_entity_item(graph, rel_id)
    assert found is not None and found["type"] == "entity_relation"
    assert ops.evidence_of_entity_item(graph, "rel:ent:system:HIDDEN:reads_from:x") is None


# --- mentions: a question against the projection's own labels (data, not a dictionary) ------------------------------
def test_mentioned_labels_are_whole_words_longest_first_in_question_order() -> None:
    graph = _egraph(
        [
            _entity("system", "SYS-ARIS", name="ARIS"),
            _entity("system", "SYS-CAT", name="Data Catalog", aliases=("Catalog",)),
            _entity("integration", "INT-ARIS-CAT", name="ARIS → Catalog"),
            _entity("attribute", "A", name="id"),  # shorter than the minimum: never matched
        ],
        [],
    )
    assert ops.mentioned_labels(graph, "Как данные из ARIS попадают в Catalog?") == ["aris", "catalog"]
    assert ops.mentioned_labels(graph, "Что делает поток ARIS → Catalog ночью?") == ["aris → catalog"]
    assert ops.mentioned_labels(graph, "Профиль SYS-ARIS и его id") == ["sys-aris"]
    assert ops.mentioned_labels(graph, "PARIS и CATALOGUE — не сущности") == []
    assert ops.mentioned_labels(graph, "ARIS, «ARIS» и снова ARIS") == ["aris"]
    assert ops.mentioned_labels(graph, "Data Catalog и ARIS", limit=1) == ["data catalog"]
