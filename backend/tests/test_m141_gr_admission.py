"""M14.1 graph admission and honesty (order §9.3–9.5; audit GR-07, GR-08, GR-09, GR-13, GR-14, GR-15, GR-17).

- GR-07: a declaration the request left out by status never shapes the answer — not even which label of the question
  is matched first (a draft's longer label must not shadow an approved one): the answer equals the world without it.
- GR-08: a document link stands on its declaration; a sentence that NEGATES it is never its quote.
- GR-09: a failed projection rebuild never serves the last healthy (older) projection as the current one.
- GR-13: a predicate of one graph is refused for the other.
- GR-14: entities resolved but no path — the text is searched (a flow described only in text is quoted).
- GR-15: a cut list of derived flows says how many were shown.
- GR-17: the tool says that `direction` is the stored arrow, not the data direction.

Synthetic corpus `fixtures/m14/knowledge` plus a two-document world built here. Mock provider, no network."""

from __future__ import annotations

import shutil
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.domain.assistant_tools import GRAPH_INSPECT_M14_DESCRIPTION, GraphInspectArgs

H = {"X-SKH-Client": "test"}
CORPUS = Path(__file__).resolve().parents[2] / "fixtures" / "m14" / "knowledge"
M14 = {"m13_orchestration_enabled": True, "m14_graph_evidence_enabled": True, "entity_graph_enabled": True}


def _ask(client: TestClient, question: str, **flags: bool) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask",
        json={"question": question, "skill_id": "explain_graph", **flags},
        headers=H,
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


@pytest.fixture
def corpus(tmp_path: Path) -> Path:
    target = tmp_path / "m14-corpus" / "knowledge"
    shutil.copytree(CORPUS, target)
    return target


@pytest.fixture
def client(client_factory: Callable[..., TestClient], corpus: Path) -> TestClient:
    return client_factory(local_knowledge_dir=corpus, **M14)


# --- GR-07: a left-out draft's label never shadows an approved one ------------------------------------------------------
def _doc(doc_id: str, title: str, status: str, front: str, body: str) -> str:
    return (
        textwrap.dedent(
            f"""\
            ---
            id: {doc_id}
            title: "{title}"
            type: integration
            status: {status}
            owner: demo-test
            version: "1.0"
            synthetic: true
            reviewed_at: 2026-12-10
            updated_at: 2026-12-10
            tags: [тест]
            summary: "{title}."
            """
        )
        + front
        + f"---\n\n# {title}\n\n{body}\n"
    )


APPROVED = _doc(
    "GRT-INT-001",
    "Поток ядра",
    "approved",
    textwrap.dedent(
        """\
        entities:
          - key: SYS-CORE
            kind: system
            name: "Core Banking"
          - key: SYS-YOZH
            kind: system
            name: "Ёжик Система"
          - key: INT-CORE
            kind: integration
            name: "Поток ядра"
        entity_relations:
          - subject: INT-CORE
            predicate: reads_from
            object: SYS-CORE
          - subject: INT-CORE
            predicate: writes_to
            object: SYS-YOZH
        """
    ),
    "Синтетический документ: поток ядра читает из Core Banking и пишет в Ёжик Систему.",
)
DRAFT = _doc(
    "GRT-DRF-001",
    "Черновик реестра",
    "draft",
    textwrap.dedent(
        """\
        entities:
          - key: SYS-LEDGER
            kind: system
            name: "Core Banking Ledger"
        """
    ),
    "Синтетический черновик: будущий реестр.",
)


def _world(tmp_path: Path, name: str, *docs: tuple[str, str]) -> Path:
    root = tmp_path / name / "knowledge"
    root.mkdir(parents=True)
    for doc_id, text in docs:
        (root / f"{doc_id}.md").write_text(text, encoding="utf-8")
    return root


def test_gr07_a_left_out_drafts_label_never_shadows_an_approved_one(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    question = "Куда передаёт данные Core Banking Ledger?"
    with_draft = client_factory(
        local_knowledge_dir=_world(tmp_path, "with", ("GRT-INT-001", APPROVED), ("GRT-DRF-001", DRAFT)), **M14
    )
    without = client_factory(
        local_knowledge_dir=_world(tmp_path, "without", ("GRT-INT-001", APPROVED)), **M14
    )

    def links(body: dict[str, Any]) -> set[tuple[str, str, str]]:
        return {(lk["source"], lk["relation"], lk["target"]) for lk in body["workflow"]["links"]}

    a, b = _ask(with_draft, question), _ask(without, question)
    assert links(b), b["answer"]  # the approved «Core Banking» is matched in the world without the draft
    assert links(a) == links(b)
    assert "Core Banking Ledger" not in a["answer"] and "SYS-LEDGER" not in repr(a["workflow"])


# --- GR-08: a negated sentence is never the quote of a declared link ---------------------------------------------------
def test_gr08_a_negated_sentence_never_supports_a_declared_link(client: TestClient) -> None:
    body = _ask(client, "Как связаны GRF-PROC-005 и GRF-INT-003?")
    workflow = body["workflow"]
    evidence = {e["id"]: e for e in workflow["evidence"]}
    depends = [lk for lk in workflow["links"] if lk["relation"] == "depends_on"]
    assert depends, body["answer"]
    for link in depends:
        quote = evidence[link["evidence_id"]]["quote"] if link.get("evidence_id") else ""
        assert "не зависит" not in quote, quote
    link_claims = [
        c for c in workflow["claims"] if c.get("derivation_edge_ids") and c["predicate"] == "depends_on"
    ]
    assert link_claims and all(c["mapping"] == "declaration" for c in link_claims), link_claims


# --- GR-09: a stale projection is never served as the current one -------------------------------------------------------
def test_gr09_a_failed_rebuild_never_serves_old_links_as_verified(client: TestClient, corpus: Path) -> None:
    question = "Как данные из WMS попадают в ERP?"
    first = _ask(client, question)
    assert any(lk["graph"] == "entity" for lk in first["workflow"]["links"])  # the healthy projection answers
    container: Any = client.app.state.container  # type: ignore[attr-defined]

    def broken(snapshot: Any, generation: str) -> Any:
        raise RuntimeError("synthetic projection failure")

    container.entity_graph.builder = broken
    declaring = corpus / "integrations" / "GRF-INT-001.md"
    declaring.write_text(
        declaring.read_text(encoding="utf-8") + "\nПравка: новая ревизия.\n", encoding="utf-8"
    )
    body = _ask(client, question)
    entity_links = [lk for lk in body["workflow"]["links"] if lk["graph"] == "entity"]
    assert entity_links == [], entity_links  # the old projection's edges are not shown as the current ones
    assert "не построен" in body["answer"]


# --- GR-13: predicates of one graph are refused for the other -----------------------------------------------------------
def test_gr13_document_relations_are_refused_for_the_entity_graph() -> None:
    with pytest.raises(ValidationError):
        GraphInspectArgs.model_validate(
            {
                "operation": "neighbors",
                "graph": "entity",
                "entity_id": "ent:system:SYS-A",
                "relations": ["depends_on"],
            }
        )


def test_gr13_entity_predicates_are_refused_for_the_document_graph() -> None:
    with pytest.raises(ValidationError):
        GraphInspectArgs.model_validate(
            {
                "operation": "neighbors",
                "graph": "document",
                "document_id": "GRF-INT-001",
                "predicates": ["reads_from"],
            }
        )


# --- GR-14: entities resolved, no path — the text is searched ------------------------------------------------------------
def test_gr14_a_flow_described_only_in_text_is_quoted_when_the_graph_has_no_path(client: TestClient) -> None:
    body = _ask(client, "Как данные из TMS попадают в отчётность BI?")
    workflow = body["workflow"]
    assert workflow["paths"] == []  # no declared path between the two systems
    quoted = {e["document_id"] for e in workflow["evidence"] if e.get("quote")}
    assert "GRF-NOTE-001" in quoted, body["answer"]
    # the text is quoted, never linked: no path is searched between two documents the search happened to find
    assert "Связи между" not in body["answer"] and not workflow["links"], body["answer"]


# --- GR-15: a cut list of derived flows says so --------------------------------------------------------------------------
def test_gr15_a_cut_list_of_derived_flows_says_how_many_were_shown(client: TestClient) -> None:
    body = _ask(client, "Кто передаёт данные в «Хранилище данных DWH»?")
    flows = body["workflow"]["derived_flows"]
    # 8 shops and ERP into DWH (the draft WMS → DWH is left out); DWH → BI goes the other way: the question asks who
    # SENDS into DWH, and the frame direction narrows the flows (M14.1 ER-03)
    # (strengthened by the M14.1 independent pass: the check was guarded by `if len(flows) < total`, so a list that was
    # not cut, or a cut list without the statement, could pass) — this corpus IS a cut list; it must say so
    total = 9
    assert 0 < len(flows) < total, len(flows)
    assert f"показаны {len(flows)} из {total}" in body["answer"], body["answer"]
    assert body["workflow"]["state"] != "completed"


# --- GR-17: the tool explains `direction` ---------------------------------------------------------------------------------
def test_gr17_the_tool_says_direction_is_the_stored_arrow_not_the_data() -> None:
    assert "направление хранимой стрелки" in GRAPH_INSPECT_M14_DESCRIPTION
    assert "не направление данных" in GRAPH_INSPECT_M14_DESCRIPTION
