"""M14.1 graph semantics (order §9.1–9.3; audit GR-01, GR-02, GR-03, GR-04, GR-06, GR-10, GR-11, GR-16).

A path is a typed object, not «Путь 1»: a stable id, the graph, the meaning (data flow / dependency / connectivity), the
ordered nodes and edges with how the walk passed each, the weakest admission, completeness and truncation. Modes never
merge: `depends_on` is a dependency, not a data flow; a reference is connectivity. A path that loses one edge at the
re-check is not a path any more (its other edges stay as standalone facts). A short draft path never hides a confirmed
one. A cut list says how much was cut.

Synthetic corpus `fixtures/m14/knowledge` (a fictional logistics landscape: correct and wrong flows, dependencies,
reverse directions, mixed chains, alternative paths, drafts, deprecated relations). Mock provider, no network."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.graph_semantics import dependency_ends, flow_ends
from app.domain.models import UserContext
from app.domain.workflow import LinkInfo, PathInfo, WorkflowResult
from app.orchestration.specialists import StepOutput
from app.services import graph as g
from app.services import graph_ops as ops

H = {"X-SKH-Client": "test"}
CORPUS = Path(__file__).resolve().parents[2] / "fixtures" / "m14" / "knowledge"


class ChangingRepository:
    """Repository double: documents in `changed` come back at another revision in every later snapshot (still
    visible — an edit the reader can see, not a revocation)."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.source = inner.source
        self.changed: set[str] = set()

    async def snapshot(self, user: UserContext) -> KnowledgeSnapshot:
        snap: KnowledgeSnapshot = await self._inner.snapshot(user)
        if not self.changed:
            return snap
        docs = {
            k: (d.model_copy(update={"revision": f"{d.revision}-edited"}) if d.id in self.changed else d)
            for k, d in snap.documents.items()
        }
        return KnowledgeSnapshot(
            version=f"{snap.version}:~{','.join(sorted(self.changed))}",
            documents=docs,
            issues=snap.issues,
            duplicates=snap.duplicates,
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@pytest.fixture
def corpus(tmp_path: Path) -> Path:
    target = tmp_path / "m14-corpus" / "knowledge"
    shutil.copytree(CORPUS, target)
    return target


@pytest.fixture
def client(client_factory: Callable[..., TestClient], corpus: Path) -> TestClient:
    client = client_factory(
        local_knowledge_dir=corpus,
        m13_orchestration_enabled=True,
        m14_graph_evidence_enabled=True,
        entity_graph_enabled=True,
    )
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = ChangingRepository(container.knowledge._repository)
    return client


def _ask(client: TestClient, question: str, **flags: bool) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask",
        json={"question": question, "skill_id": "explain_graph", **flags},
        headers=H,
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _paths(body: dict[str, Any]) -> list[dict[str, Any]]:
    return list(body["workflow"]["paths"])


def _path_links(body: dict[str, Any], path: dict[str, Any]) -> list[dict[str, Any]]:
    return [link for link in body["workflow"]["links"] if link.get("path_id") == path["path_id"]]


# --- §9.1 modes: a dependency is not a data flow (GR-04) ----------------------------------------------------------------
def test_gr04_depends_on_is_a_dependency_never_a_data_flow() -> None:
    assert flow_ends("document", "depends_on", "A", "B") is None
    assert dependency_ends("document", "depends_on", "A", "B") == ("A", "B")
    assert flow_ends("document", "produces", "I", "T") == ("I", "T")
    assert flow_ends("document", "consumes", "I", "S") == ("S", "I")
    assert dependency_ends("document", "produces", "I", "T") is None
    assert flow_ends("document", "references", "A", "B") is None


def _dgraph(edges: list[tuple[str, str, str]]) -> g.CanonicalGraph:
    """edges: (source doc, relation, target doc); each declared by its source, all approved."""
    ids = {x for e in edges for x in (e[0], e[2])}
    nodes = {
        g.doc_node_id(i): g.GraphNode(
            id=g.doc_node_id(i), kind="document", label=i, document_id=i, status="approved"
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
            verified=True,
            declared_in=s,
            field=f"relations.{t}",
            path=f"{s}.md",
            revision=f"rev-{s}",
        )
        for s, t, o in edges
    ]
    return g.CanonicalGraph(generation="g1", nodes=nodes, edges=graph_edges, dangling=[])


# the corpus shape GRF-PROC-002 —depends_on→ GRF-INT-002 —produces→ GRF-SRC-003 (and INT-002 consumes SRC-002)
MIXED = [
    ("P2", "depends_on", "I2"),
    ("I2", "produces", "S3"),
    ("I2", "consumes", "S2"),
    ("P1", "depends_on", "I1"),
    ("P2", "depends_on", "P1"),
]


def test_gr04_a_flow_search_never_walks_a_dependency_edge() -> None:
    adj = ops.doc_adjacency(_dgraph(MIXED), predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    assert ops.paths_between(adj, "P2", "S3", mode="flow").status == "not_found"
    data = ops.paths_between(adj, "S2", "S3", mode="flow")
    assert data.status == "found" and ops.path_meaning(data.paths[0]) == "data_flow"


def test_gr04_a_dependency_search_walks_only_depends_on_along_its_arrow() -> None:
    adj = ops.doc_adjacency(_dgraph(MIXED), predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    found = ops.paths_between(adj, "P2", "I1", mode="dependency")
    assert found.status == "found"
    assert [s.edge.predicate for s in found.paths[0]] == ["depends_on", "depends_on"]
    assert ops.path_meaning(found.paths[0]) == "dependency"
    assert (
        ops.paths_between(adj, "I1", "P2", mode="dependency").status == "not_found"
    )  # never against the arrow
    assert (
        ops.paths_between(adj, "P2", "S3", mode="dependency").status == "not_found"
    )  # produces is no dependency


def test_gr04_a_mixed_chain_means_only_connected() -> None:
    adj = ops.doc_adjacency(_dgraph(MIXED), predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    found = ops.paths_between(adj, "P2", "S3", mode="connected")
    assert found.status == "found"
    assert ops.path_meaning(found.paths[0]) == "connected"


def test_gr04_a_dependency_edge_carries_no_data_direction_in_the_payload() -> None:
    adj = ops.doc_adjacency(_dgraph(MIXED), predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    step = next(s for s in adj("P2", ops.Work(ops.DEFAULT_CAPS)) if s.edge.predicate == "depends_on")
    row = step.as_dict()
    assert row["flow"] is None
    assert row["dependency"] == {"from": "P2", "to": step.edge.target}


def test_gr04_the_answer_never_says_data_moves_along_depends_on(client: TestClient) -> None:
    body = _ask(client, "Как связаны GRF-PROC-002 и GRF-SRC-003?")
    links = body["workflow"]["links"]
    depends = [link for link in links if link["relation"] == "depends_on"]
    assert depends and all(link["flow_from"] is None and link["flow_to"] is None for link in depends)
    for line in body["answer"].splitlines():
        if "зависит от" in line:
            assert "данные идут" not in line, line
    assert all(p["meaning"] != "data_flow" for p in _paths(body))  # depends_on + produces: only connected


# --- §9.2 the path object (GR-01, GR-02) --------------------------------------------------------------------------------
def test_gr02_every_path_is_a_typed_object_whose_links_follow_it_in_order(client: TestClient) -> None:
    body = _ask(client, "Как связаны GRF-PROC-002 и GRF-SRC-003?")
    paths = _paths(body)
    assert paths
    for path in paths:
        links = _path_links(body, path)
        assert path["path_id"] and path["graph"] == "document" and path["complete"] is True
        assert [link["edge_id"] for link in links] == path["edge_ids"]
        assert (
            len(path["traversal"]) == len(path["edge_ids"])
            and len(path["nodes"]) == len(path["edge_ids"]) + 1
        )
        assert path["nodes"][0] == "GRF-PROC-002" and path["nodes"][-1] == "GRF-SRC-003"
        assert all(link["path"] == path["number"] and link["direction"] == "path" for link in links)
        assert path["confirmed"] == (path["eligibility"] == "verified")
    assert len({p["path_id"] for p in paths}) == len(paths)
    assert [p["number"] for p in paths] == list(range(1, len(paths) + 1))


def test_gr02_the_path_id_is_stable_across_answers(client: TestClient) -> None:
    first = [p["path_id"] for p in _paths(_ask(client, "Как связаны GRF-PROC-002 и GRF-SRC-003?"))]
    again = [p["path_id"] for p in _paths(_ask(client, "Как связаны GRF-PROC-002 и GRF-SRC-003?"))]
    assert first and first == again


def test_gr02_an_entity_path_and_a_document_path_are_never_one_path(client: TestClient) -> None:
    body = _ask(client, "Как данные из WMS попадают в ERP — GRF-SRC-001 и GRF-SRC-002?")
    paths = _paths(body)
    graphs = {p["graph"] for p in paths}
    assert graphs == {"entity", "document"}, paths
    for path in paths:
        assert {link["graph"] for link in _path_links(body, path)} == {path["graph"]}
    assert len({p["number"] for p in paths}) == len(paths)  # never two «Путь 1»
    headers = [line for line in body["answer"].splitlines() if line.startswith("Путь ")]
    assert len(headers) == len(paths)
    assert any("граф сущностей" in h for h in headers) and any("граф документов" in h for h in headers)


def test_gr01_a_flow_question_without_a_flow_says_so_and_labels_the_connection(client: TestClient) -> None:
    body = _ask(client, "Как данные из TMS попадают в архив поставок?")
    paths = _paths(body)
    assert paths and all(p["meaning"] == "connected" for p in paths)
    answer = body["answer"]
    assert "Потока данных" in answer and "не найден" in answer
    header = next(line for line in answer.splitlines() if line.startswith("Путь 1"))
    assert "связность" in header and "поток" not in header.replace("не поток", "")


def test_gr01_a_reverse_flow_is_named_as_reverse(client: TestClient) -> None:
    body = _ask(client, "Как данные из ERP попадают в WMS?")
    paths = _paths(body)
    assert paths and paths[0]["meaning"] == "data_flow" and paths[0]["reverse"] is True
    assert paths[0]["nodes"][0] == "ent:system:SYS-WMS" and paths[0]["nodes"][-1] == "ent:system:SYS-ERP"
    header = next(line for line in body["answer"].splitlines() if line.startswith("Путь 1"))
    assert "обратн" in header


def test_gr01_a_forward_flow_is_labelled_a_data_flow(client: TestClient) -> None:
    body = _ask(client, "Как данные из WMS попадают в ERP?")
    paths = _paths(body)
    assert paths and paths[0]["meaning"] == "data_flow" and paths[0]["reverse"] is False
    header = next(line for line in body["answer"].splitlines() if line.startswith("Путь 1"))
    assert "поток данных" in header


# --- §9.3 admission: a confirmed path first, drafts beside it, labelled (GR-11, GR-06) ----------------------------------
def test_gr11_a_short_draft_path_never_hides_the_confirmed_one(client: TestClient) -> None:
    body = _ask(client, "Как данные из WMS попадают в DWH?", include_drafts=True)
    paths = _paths(body)
    confirmed = [p for p in paths if p["confirmed"]]
    drafts = [p for p in paths if not p["confirmed"]]
    assert confirmed and drafts, paths
    assert paths.index(confirmed[0]) < paths.index(drafts[0])  # the confirmed path first
    assert len(confirmed[0]["edge_ids"]) > len(drafts[0]["edge_ids"])  # though it is longer
    assert drafts[0]["eligibility"] == "declared_unapproved"
    draft_header = next(
        line for line in body["answer"].splitlines() if line.startswith(f"Путь {drafts[0]['number']}")
    )
    assert "не подтверждён" in draft_header


def test_gr11_without_drafts_only_the_confirmed_path_is_shown(client: TestClient) -> None:
    paths = _paths(_ask(client, "Как данные из WMS попадают в DWH?"))
    assert paths and all(p["confirmed"] for p in paths)


def test_gr06_a_document_path_through_a_draft_is_found_when_the_reader_includes_drafts(
    client: TestClient,
) -> None:
    body = _ask(client, "Как связаны GRF-PROC-003 и GRF-PROC-004?", include_drafts=True)
    paths = _paths(body)
    assert paths and paths[0]["graph"] == "document"
    assert "GRF-DRF-001" in paths[0]["nodes"] and paths[0]["confirmed"] is False
    without = _ask(client, "Как связаны GRF-PROC-003 и GRF-PROC-004?")
    # the draft is in neither the answer nor its links (`depends_on` of a system fact is server bookkeeping: it lists
    # every declaration the walk considered, R-01 — never shown, never given to the model)
    shown = repr((without["answer"], without["workflow"]["links"], without["workflow"]["paths"]))
    assert _paths(without) == [] and "GRF-DRF-001" not in shown


# --- §9.5 truncation reaches the answer (GR-10) -------------------------------------------------------------------------
def test_gr10_a_cut_list_of_paths_says_how_many_were_shown(client: TestClient) -> None:
    body = _ask(client, "Как данные из ERP попадают в «Отчётность BI»?")
    paths = _paths(body)
    assert len(paths) == 3, paths
    assert all(p["meaning"] == "data_flow" and "path_count_limit" in p["truncation"] for p in paths)
    assert all(p["found"] == 5 and p["shown"] == 3 for p in paths)
    assert "показаны 3 из 5" in body["answer"]


# --- T08: a reference is connectivity, never «подтверждена» (GR-16) -----------------------------------------------------
def test_gr16_a_reference_line_never_says_confirmed(client: TestClient) -> None:
    body = _ask(client, "Как связаны GRF-PROC-002 и GRF-SRC-003?")
    lines = [line for line in body["answer"].splitlines() if "ссылка" in line and "—" in line]
    assert lines, body["answer"]
    assert all("подтверждена" not in line for line in lines), lines
    # nor is a path of mere connectivity «подтверждён»: it is said where its links were declared
    headers = [
        line for line in body["answer"].splitlines() if line.startswith("Путь ") and "связность" in line
    ]
    assert headers and all("подтверждён" not in h.replace("не подтверждён", "") for h in headers), headers


# --- T33 / §9.2: a path that loses an edge at the re-check is not a path (GR-03) ---------------------------------------
def test_gr03_an_edge_changed_during_the_answer_breaks_its_path_into_standalone_facts(
    client: TestClient,
) -> None:
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    original = container.orchestrator.specialists["graph_analysis"]

    async def edit_after(ctx: Any, step: Any) -> StepOutput:
        output = await original(ctx, step)
        container.knowledge._repository.changed.add("GRF-INT-002")  # the second hop's declaration is edited
        return output

    container.orchestrator.specialists = {**container.orchestrator.specialists, "graph_analysis": edit_after}
    body = _ask(client, "Как данные из WMS попадают в DWH?")
    workflow = body["workflow"]
    assert workflow["state"] != "sources_changed"  # still visible: not a revocation
    paths = workflow["paths"]
    assert paths and all(p["complete"] is False and p["confirmed"] is False for p in paths)
    assert all(link["direction"] != "path" and link.get("path_id") is None for link in workflow["links"])
    assert all("GRF-INT-002" not in link["declared_in"] for link in workflow["links"])
    assert workflow["dropped_links"] >= 1
    assert "не подтверждён целиком" in body["answer"].lower()


def _link(edge_id: str, path_id: str | None, declared_in: str, *, number: int | None = 1) -> LinkInfo:
    return LinkInfo(
        source=f"S-{edge_id}",
        target=f"T-{edge_id}",
        relation="produces",
        declared=True,
        direction="path" if path_id else "out",
        graph="document",
        edge_id=edge_id,
        eligibility="verified",
        declared_in=[declared_in],
        path=number if path_id else None,
        path_id=path_id,
    )


def _path(path_id: str, edges: list[str]) -> PathInfo:
    return PathInfo(
        path_id=path_id,
        number=1,
        graph="document",
        meaning="data_flow",
        asked_from="S-e1",
        asked_to=f"T-{edges[-1]}",
        nodes=["S-e1", *[f"T-{e}" for e in edges]],
        edge_ids=edges,
        traversal=["out"] * len(edges),
        eligibility="verified",
        confirmed=True,
    )


def test_gr03_settle_paths_breaks_an_incomplete_path_and_keeps_a_whole_one() -> None:
    from app.orchestration.graph_check import settle_paths

    result = WorkflowResult(
        skill_id="explain_graph",
        skill_version="1",
        state="completed",
        links=[_link("e1", "p-a", "D1"), _link("e3", "p-b", "D3"), _link("e4", "p-b", "D4")],
        paths=[_path("p-a", ["e1", "e2"]), _path("p-b", ["e3", "e4"])],
    )
    settle_paths(result)
    broken, whole = result.paths
    assert broken.complete is False and broken.confirmed is False
    assert whole.complete is True and whole.confirmed is True
    standalone = next(link for link in result.links if link.edge_id == "e1")
    assert standalone.path_id is None and standalone.path is None and standalone.direction != "path"
    assert all(link.path_id == "p-b" for link in result.links if link.edge_id in ("e3", "e4"))


def test_gr03_an_exclusive_frame_takes_a_path_whole_or_not_at_all() -> None:
    from app.orchestration.evidence_map import apply_frame
    from app.orchestration.frame import QuestionFrame

    result = WorkflowResult(
        skill_id="explain_graph",
        skill_version="1",
        state="completed",
        links=[_link("e1", "p-a", "D1"), _link("e2", "p-a", "D2")],
        paths=[_path("p-a", ["e1", "e2"])],
    )
    # a document link is in the frame when its SOURCE document is (the declaring side)
    result.links[0] = result.links[0].model_copy(update={"source": "D1"})
    result.links[1] = result.links[1].model_copy(update={"source": "D2"})
    frame = QuestionFrame.model_validate({"documents": ["D1"], "exclusive": True})
    apply_frame(result, frame)
    assert result.links == [] and result.paths == []
    assert result.out_of_scope_links == 2


def test_gr03_focus_keeps_a_path_whole_when_one_of_its_edges_is_about_the_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Outside explain_graph a link stays only when a quote about the question shows it; a path is one unit — the edge
    that has such a quote keeps the others of its path (the path is never shown cut)."""
    from app.domain.workflow import EvidenceItem
    from app.orchestration.focus import QuestionFocus, apply_focus

    quote = "Поток переносит остатки из складской системы в учётную систему каждый час."
    result = WorkflowResult(
        skill_id="research",
        skill_version="1",
        state="completed",
        evidence=[
            EvidenceItem(
                id="E1",
                kind="verified_fact",
                step_id="s1",
                statement=quote,
                document_id="D1",
                quote=quote,
                revision="r1",
            )
        ],
        links=[
            _link("e1", "p-a", "D1").model_copy(update={"evidence_id": "E1"}),
            _link("e2", "p-a", "D2"),
            _link("e9", None, "D9"),  # a standalone link with no quote about the question: left out
        ],
        paths=[_path("p-a", ["e1", "e2"])],
    )
    from app.orchestration import focus as focus_module

    # relevance itself is focus.py's own business (tested there): here E1 is about the question, nothing else is
    monkeypatch.setattr(focus_module._Selector, "relevant", lambda self, e: e.id == "E1")
    focus = QuestionFocus(names=(), topics=frozenset(), predicates=frozenset(), named=frozenset())
    apply_focus(result, focus, KnowledgeSnapshot(version="v", documents={}))
    assert [link.edge_id for link in result.links] == ["e1", "e2"]
