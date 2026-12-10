"""M14.1 mutation campaign (owner's order §15.2–15.3): the graph re-check before the answer (T33) — survivors T33b,
T33c, T33f, T33g, T33h, T33i, T33j of the auditor's set.

Since M14.1 SEC-03 a document the workflow read and the reader LOST withholds the whole answer; the re-check of links,
flows, names and graph facts (`orchestration/graph_check.py`) is what stands between the reader and a document that
CHANGED while the answer was built (still visible, another revision or status) and a re-check that could not run.

Invariants:
- every link shown stands on the declaration the reader has at answer time: its revisions are the current revisions of
  its declaring documents, and a «confirmed» link is declared by a document that is approved now (T33b, T33c);
- a derived flow is shown only with both of its edges (T33g);
- the answer counts what the re-check left out — links and flows (T33j);
- a name shown is the name the base gives at answer time: a name from a document that changed is not shown (T33h);
- when the current entity projection cannot be built, or the reader's snapshot cannot be re-read before the deadline,
  nothing graph-derived — no entity / graph fact — is shown (fail closed; T33f, T33i).

Synthetic tmp_path base; the change happens right after the graph step, through the real file. Mock provider, no
network, no timing bound."""

from __future__ import annotations

import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.orchestration.specialists import StepOutput

H = {"X-SKH-Client": "test"}
M14 = {"m13_orchestration_enabled": True, "m14_graph_evidence_enabled": True, "entity_graph_enabled": True}
QUESTION = "Кто отправляет данные в SYS-R2?"
OLD_NAME, NEW_NAME = "Перенос один", "Перенос первый"


def _doc(doc_id: str, doc_type: str, front: str, status: str = "approved") -> str:
    return (
        textwrap.dedent(
            f"""\
            ---
            id: {doc_id}
            title: "Документ {doc_id}"
            type: {doc_type}
            status: {status}
            owner: demo-test
            version: "1.0"
            synthetic: true
            reviewed_at: 2026-12-10
            updated_at: 2026-12-10
            tags: [тест]
            summary: "Синтетический документ {doc_id}."
            """
        )
        + front
        + f"---\n\n# Документ {doc_id}\n\nСинтетический документ мутационной кампании M14.1.\n"
    )


def _relations(i: int) -> str:
    return (
        f"entity_relations:\n  - subject: INT-R{i}\n    predicate: reads_from\n    object: SYS-R1\n"
        f"  - subject: INT-R{i}\n    predicate: writes_to\n    object: SYS-R2\n"
    )


def _entities(*rows: tuple[str, str, str]) -> str:
    return "entities:\n" + "".join(
        f'  - key: {k}\n    kind: {kind}\n    name: "{n}"\n' for k, kind, n in rows
    )


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    """Two integrations into SYS-R2. The names of SYS-R1, SYS-R2, INT-R2 come from MUTR-NAM-A, the name of INT-R1 from
    MUTR-NAM-B; the relations of INT-R1 are declared in MUTR-INT-001, those of INT-R2 in MUTR-INT-002."""
    root = tmp_path / "kb"
    root.mkdir()
    docs = {
        "MUTR-NAM-A": _doc(
            "MUTR-NAM-A",
            "source",
            _entities(
                ("SYS-R1", "system", "Источник Р"),
                ("SYS-R2", "system", "Приёмник Р"),
                ("INT-R2", "integration", "Перенос два"),
            ),
        ),
        "MUTR-NAM-B": _doc("MUTR-NAM-B", "source", _entities(("INT-R1", "integration", OLD_NAME))),
        "MUTR-INT-001": _doc("MUTR-INT-001", "integration", _relations(1)),
        "MUTR-INT-002": _doc("MUTR-INT-002", "integration", _relations(2)),
    }
    for doc_id, text in docs.items():
        (root / f"{doc_id}.md").write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def client(client_factory: Callable[..., TestClient], kb: Path) -> TestClient:
    return client_factory(local_knowledge_dir=kb, **M14)


def _container(client: TestClient) -> Any:
    return client.app.state.container  # type: ignore[attr-defined]


def _ask(client: TestClient, question: str = QUESTION) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": "explain_graph"}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _after_graph_step(client: TestClient, change: Callable[[], None]) -> None:
    """`change` runs right after the graph step: the base changes while the answer is being built."""
    container = _container(client)
    original = container.orchestrator.specialists["graph_analysis"]

    async def then_change(ctx: Any, step: Any) -> StepOutput:
        output = await original(ctx, step)
        change()
        return output

    container.orchestrator.specialists = {**container.orchestrator.specialists, "graph_analysis": then_change}


def _edit(path: Path, old: str, new: str) -> Callable[[], None]:
    def run() -> None:
        text = path.read_text(encoding="utf-8")
        assert old in text
        path.write_text(text.replace(old, new), encoding="utf-8")

    return run


def _now(client: TestClient, doc_id: str) -> dict[str, Any]:
    response = client.get(f"/api/documents/{doc_id}", headers=H)
    assert response.status_code == 200, response.text
    return dict(response.json())


def assert_links_stand_on_the_current_declarations(client: TestClient, body: dict[str, Any]) -> None:
    for link in body["workflow"]["links"]:
        if not link.get("edge_id"):
            continue
        for doc_id, revision in zip(link["declared_in"], link["revisions"], strict=False):
            now = _now(client, doc_id)
            assert now["revision"] == revision, (link["edge_id"], doc_id, revision, now["revision"])
            if link["eligibility"] == "verified":
                assert now["status"] == "approved", (link["edge_id"], doc_id, now["status"])


def assert_flows_carry_both_edges(body: dict[str, Any]) -> None:
    shown = {link["edge_id"] for link in body["workflow"]["links"] if link.get("edge_id")}
    for flow in body["workflow"]["derived_flows"]:
        assert flow["edge_ids"] and set(flow["edge_ids"]) <= shown, (flow, shown)


def _vias(body: dict[str, Any]) -> set[str]:
    return {f["via"] for f in body["workflow"]["derived_flows"]}


# --- T33b, T33g, T33j: a declaring document changed during the answer -----------------------------------------------
def test_links_and_flows_of_a_declaration_that_became_a_draft_during_the_answer_are_not_shown(
    client: TestClient, kb: Path
) -> None:
    base = _ask(client)
    assert _vias(base) == {"ent:integration:INT-R1", "ent:integration:INT-R2"}  # the world before the change
    _after_graph_step(client, _edit(kb / "MUTR-INT-001.md", "status: approved", "status: draft"))
    body = _ask(client)
    assert_links_stand_on_the_current_declarations(client, body)
    assert_flows_carry_both_edges(body)
    # the declaration that did not change still answers
    assert _vias(body) == {"ent:integration:INT-R2"}
    assert {link["declared_in"][0] for link in body["workflow"]["links"]} == {"MUTR-INT-002"}


def test_the_answer_counts_every_link_and_flow_the_recheck_left_out(client: TestClient, kb: Path) -> None:
    base = _ask(client)
    _after_graph_step(client, _edit(kb / "MUTR-INT-001.md", "status: approved", "status: draft"))
    body = _ask(client)
    left_out = (len(base["workflow"]["links"]) - len(body["workflow"]["links"])) + (
        len(base["workflow"]["derived_flows"]) - len(body["workflow"]["derived_flows"])
    )
    assert left_out == 3  # two links and the flow they derive
    assert body["workflow"]["dropped_links"] == left_out, body["workflow"]["dropped_links"]


# --- T33c: a document link whose declaration changed ----------------------------------------------------------------
def test_a_document_link_whose_declaring_document_changed_during_the_answer_is_not_shown(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    root = tmp_path / "docs"
    root.mkdir()
    (root / "MUTR-DOC-A.md").write_text(
        _doc("MUTR-DOC-A", "process", "relations:\n  depends_on: [MUTR-DOC-B]\n"), encoding="utf-8"
    )
    (root / "MUTR-DOC-B.md").write_text(_doc("MUTR-DOC-B", "source", ""), encoding="utf-8")
    client = client_factory(local_knowledge_dir=root, **M14)
    question = "Как связаны MUTR-DOC-A и MUTR-DOC-B?"
    base = _ask(client, question)
    assert [link["edge_id"] for link in base["workflow"]["links"]] == [
        "edge:MUTR-DOC-A:depends_on:MUTR-DOC-B"
    ]
    # the declaring document gets a new revision (a sync) while the answer is built; it stays approved and visible
    _after_graph_step(client, _edit(root / "MUTR-DOC-A.md", "кампании M14.1.", "кампании M14.1. Правка."))
    body = _ask(client, question)
    assert_links_stand_on_the_current_declarations(client, body)


# --- T33h: a name from a document that changed --------------------------------------------------------------------
def test_a_name_from_a_document_that_changed_during_the_answer_is_not_shown(
    client: TestClient, kb: Path
) -> None:
    base = _ask(client)
    assert OLD_NAME in base["answer"]
    _after_graph_step(client, _edit(kb / "MUTR-NAM-B.md", f'name: "{OLD_NAME}"', f'name: "{NEW_NAME}"'))
    body = _ask(client)
    labels = {
        str(x)
        for link in body["workflow"]["links"]
        for x in (link.get("source_label"), link.get("target_label"))
    } | {str(f.get("via_label")) for f in body["workflow"]["derived_flows"]}
    assert OLD_NAME not in labels, labels  # the base no longer gives this name
    assert OLD_NAME not in body["answer"], body["answer"]
    assert "Перенос два" in labels  # the names that did not change still answer


# --- T33f: the current entity projection cannot be built ------------------------------------------------------------
def test_entity_facts_go_with_the_entity_links_when_the_current_projection_cannot_be_built(
    client: TestClient, kb: Path
) -> None:
    base = _ask(client)
    assert any(f["source"] == "skh_entity_graph" for f in base["system_facts"])
    container = _container(client)

    def a_sync_and_a_broken_rebuild() -> None:
        # an unrelated document arrives (a new snapshot) and the projection of it fails to build
        (kb / "MUTR-OTHER-001.md").write_text(_doc("MUTR-OTHER-001", "guide", ""), encoding="utf-8")

        def broken(snapshot: Any, generation: str) -> Any:
            raise RuntimeError("synthetic projection failure")

        container.entity_graph.builder = broken

    _after_graph_step(client, a_sync_and_a_broken_rebuild)
    body = _ask(client)
    assert [link for link in body["workflow"]["links"] if link["graph"] == "entity"] == []
    assert [f for f in body["system_facts"] if f["source"] == "skh_entity_graph"] == [], body["system_facts"]


# --- T33i: the reader's snapshot cannot be re-read before the deadline ----------------------------------------------
def test_no_graph_fact_is_shown_when_the_recheck_could_not_read_the_readers_snapshot(
    client: TestClient,
) -> None:
    base = _ask(client)
    assert any(f["tool"] == "graph_inspect" for f in base["system_facts"])
    orchestrator = _container(client).orchestrator

    async def not_in_time(user: Any, budget: Any, operation_id: str) -> None:
        return None  # `_current`: the reader's snapshot did not answer before the deadline

    orchestrator._current = not_in_time
    body = _ask(client)
    assert body["workflow"]["links"] == [] and body["workflow"]["derived_flows"] == []
    assert [f for f in body["system_facts"] if f["tool"] == "graph_inspect"] == [], body["system_facts"]
