"""M14.1 mutation campaign (owner's order §15.2–15.3): the bounds and the meaning of derived data flows and of a cut
neighbourhood — survivors GL3, GL4, GL7, DF3, DF4 of the auditor's set.

Invariants (docs/m14/02 §3, §5; ADR-M14-01 §2.4):
- a derived flow «S → I → T» stands on two edges the computation EXAMINED: the result never holds more edges than the
  work it reports, and that work never exceeds its cap (GL3);
- the flows of one call are one bounded page; more than the page is said (`page_limit`), never returned (GL4);
- a flow of an entity passes through, starts at or ends at that entity (DF4);
- a flow is built from the integration's OWN `reads_from` / `writes_to` edges: an integration's other incoming edges
  are not flow input and never mark a complete list as cut (DF3);
- the server-rendered fact of a neighbourhood the walk cut says it is incomplete, as the payload does (GL7).

Synthetic graphs built from the projection dataclasses, and a synthetic two-document base for the tool. No model, no
network, no timing bound."""

from __future__ import annotations

import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.services import graph_ops as ops
from app.services.entity_graph import DocRef, Entity, EntityGraph, EntityRelation, EvidenceRef
from tests.test_m14_0_baseline_controls import OWNER
from tests.test_m14_graph_tool import Harness


# --- builders (synthetic ids only) ----------------------------------------------------------------------------------
def _ref(doc: str, field: str) -> EvidenceRef:
    return EvidenceRef(
        document_id=doc, revision=f"rev-{doc}", status="approved", field=field, path=f"{doc}.md"
    )


def _entity(kind: str, key: str) -> Entity:
    return Entity(
        id=f"ent:{kind}:{key}",
        kind=kind,
        key=key,
        canonical_name=key,
        aliases=(),
        normalized_key=key.casefold(),
        status="verified",
        description=None,
        scope=None,
        synthetic=True,
        provenance=(_ref("SYN-MUT-001", "entities[0]"),),
    )


def _rel(subject: str, predicate: str, obj: str) -> EntityRelation:
    return EntityRelation(
        id=f"rel:{subject}>{predicate}>{obj}",
        subject_id=subject,
        predicate=predicate,
        object_id=obj,
        status="verified",
        evidence=(_ref("SYN-MUT-001", "entity_relations[0]"),),
    )


def _graph(entities: list[Entity], relations: list[EntityRelation]) -> EntityGraph:
    docs = {
        "SYN-MUT-001": DocRef("SYN-MUT-001", "Синтетический документ", "approved", "rev-SYN-MUT-001", "x.md")
    }
    return EntityGraph("g-mut", {e.id: e for e in entities}, relations, [], docs)


INT, DST = "ent:integration:INT-W", "ent:dataset:DST-W"


def _fan_in(sources: int) -> EntityGraph:
    """One integration reads from `sources` systems and writes to one dataset: `sources` flows into the dataset."""
    srcs = [_entity("system", f"SRC-{i:03d}") for i in range(sources)]
    return _graph(
        [_entity("integration", "INT-W"), _entity("dataset", "DST-W"), *srcs],
        [*(_rel(INT, "reads_from", s.id) for s in srcs), _rel(INT, "writes_to", DST)],
    )


def _flow_edges(flows: list[ops.DerivedFlow]) -> set[str]:
    return {e.id for f in flows for e in (f.reads, f.writes)}


# --- GL3: every edge of a returned flow was examined, within the cap -------------------------------------------------
@pytest.mark.parametrize("caps", [ops.Caps(examined=10), ops.DEFAULT_CAPS], ids=["cap-10", "default"])
def test_every_edge_a_derived_flow_stands_on_was_examined_within_the_cap(caps: ops.Caps) -> None:
    flows, work = ops.derived_flows(_fan_in(60), DST, caps=caps)
    assert work.examined <= caps.examined
    # the reported work accounts for the result: a flow is never built from an edge the bound did not count
    assert len(_flow_edges(flows)) <= work.examined, (len(_flow_edges(flows)), work.as_dict())
    if not work.truncated:
        assert len(flows) == 60


# --- GL4: one bounded page of flows, and the cut is said --------------------------------------------------------------
def test_derived_flows_are_one_bounded_page_and_a_longer_list_says_it_was_cut() -> None:
    page = ops.DEFAULT_CAPS.paths * 10
    small, small_work = ops.derived_flows(_fan_in(page), DST)
    assert len(small) == page and not small_work.truncated  # exactly a page: complete, nothing said
    flows, work = ops.derived_flows(_fan_in(page + 10), DST)
    assert len(flows) <= page, len(flows)
    assert work.truncated and "page_limit" in work.reasons, work.as_dict()


# --- DF4: a flow of an entity touches the entity ----------------------------------------------------------------------
def test_the_flows_of_an_entity_all_pass_through_start_at_or_end_at_it() -> None:
    a, b, c = "ent:system:SYS-A", "ent:system:SYS-B", "ent:dataset:DS-C"
    graph = _graph(
        [
            _entity("integration", "INT-W"),
            _entity("system", "SYS-A"),
            _entity("system", "SYS-B"),
            _entity("dataset", "DS-C"),
        ],
        [_rel(INT, "reads_from", a), _rel(INT, "reads_from", b), _rel(INT, "writes_to", c)],
    )
    for entity, expected in ((a, {(a, INT, c)}), (b, {(b, INT, c)}), (c, {(a, INT, c), (b, INT, c)})):
        flows, _ = ops.derived_flows(graph, entity)
        found = {(f.source, f.via, f.target) for f in flows}
        assert all(entity in triple for triple in found), (entity, found)
        assert found == expected, (entity, found)


# --- DF3: only the integration's own outgoing reads / writes make a flow --------------------------------------------
def test_an_integrations_other_incoming_edges_never_cut_its_complete_flow_list() -> None:
    """A dataset fed by one integration that 60 constraints apply to (`constraint applies_to integration`): the flow
    computation reads the integration's own `reads_from` / `writes_to` edges; the constraints are not flow input, so
    the one flow is complete — not reported as cut by a bound they exhausted."""
    caps = ops.Caps(considered=50)
    constraints = [_entity("constraint", f"RULE-{i:03d}") for i in range(60)]
    src = "ent:system:SRC-ONE"
    graph = _graph(
        [
            _entity("integration", "INT-W"),
            _entity("dataset", "DST-W"),
            _entity("system", "SRC-ONE"),
            *constraints,
        ],
        [
            _rel(INT, "reads_from", src),
            _rel(INT, "writes_to", DST),
            *(_rel(r.id, "applies_to", INT) for r in constraints),
        ],
    )
    for entity in (DST, src):
        flows, work = ops.derived_flows(graph, entity, caps=caps)
        assert [(f.source, f.via, f.target) for f in flows] == [(src, INT, DST)]
        assert not work.truncated, work.as_dict()


# --- GL7: the fact of a cut neighbourhood says it is incomplete -----------------------------------------------------
def _doc(doc_id: str, front: str) -> str:
    return (
        textwrap.dedent(
            f"""\
            ---
            id: {doc_id}
            title: "Синтетический хаб {doc_id}"
            type: integration
            status: approved
            owner: demo-test
            version: "1.0"
            synthetic: true
            reviewed_at: 2026-12-10
            updated_at: 2026-12-10
            tags: [тест]
            summary: "Синтетический хаб."
            """
        )
        + front
        + "---\n\n# Синтетический хаб\n\nСинтетический документ мутационной кампании M14.1.\n"
    )


def _hub_base(root: Path, systems: int) -> None:
    root.mkdir(parents=True)
    keys = [f"SYS-H{i:03d}" for i in range(systems)]
    first, rest = keys[:40], keys[40:]
    ents = 'entities:\n  - key: INT-HUB\n    kind: integration\n    name: "Хаб"\n' + "".join(
        f'  - key: {k}\n    kind: system\n    name: "Система {k}"\n' for k in first
    )
    rels = "entity_relations:\n" + "".join(
        f"  - subject: INT-HUB\n    predicate: reads_from\n    object: {k}\n" for k in keys
    )
    (root / "MUT-HUB-001.md").write_text(_doc("MUT-HUB-001", ents + rels), encoding="utf-8")
    more = "entities:\n" + "".join(f'  - key: {k}\n    kind: system\n    name: "Система {k}"\n' for k in rest)
    (root / "MUT-HUB-002.md").write_text(_doc("MUT-HUB-002", more), encoding="utf-8")


@pytest.fixture
def hub(tmp_path: Path) -> Iterator[Harness]:
    root = tmp_path / "knowledge"
    _hub_base(root, 60)
    h = Harness(root, tmp_path / "s.sqlite3", {}, m14=True)
    yield h
    h.close()


def test_the_server_fact_of_a_cut_neighbourhood_says_it_is_incomplete(hub: Harness) -> None:
    result = hub.call(
        OWNER, {"operation": "neighbors", "graph": "entity", "entity_id": "ent:integration:INT-HUB"}
    )
    assert result.outcome == "ok"
    truncation = result.payload["truncation"]
    assert truncation["truncated"] is True  # 60 edges, one page of 50: the walk was cut
    assert result.payload["total_edges"] > len(result.payload["edges"])
    assert result.fact is not None
    # the authoritative, server-rendered fact tells the reader the list is not complete — as the payload does
    assert result.fact.truncated is True, result.fact
    assert result.fact.truncated == truncation["truncated"]
