"""M14.1 mutation campaign, area EV: what an evidence item and a derived-flow claim may say about their support.

Invariants (judged by the sources the reader's snapshot holds, never by the model's confidence):

* EV1 — the analyst's «Актуальность» belongs to the revision it was given for. A quote of a LATER revision of the
  same document never carries that assessment as its own (docs/DOCUMENT_ACTUALITY.md: an edit is a new revision; the
  assessment of the old one says nothing about the new text).
* EV3 — a derived data flow is a supported, actual fact only when every edge it stands on is a verified one. A flow
  through a draft's or a deprecated document's declaration is a hypothesis (never «supported», «derived», «actual»).

Synthetic bases (`full_workspace`, a copy of `fixtures/m14/knowledge`), mock provider, no network, no sleeps."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

H = {"X-SKH-Client": "test"}
M14_CORPUS = Path(__file__).resolve().parents[2] / "fixtures" / "m14" / "knowledge"

ASSESSED = (
    "DEMO-SRC-002"  # «ARIS: условная модель процессных метаданных» — quoted by the ARIS research answer
)
ARIS_QUESTION = {"question": "Какое назначение у ARIS?", "skill_id": "research_compare"}


def _ask(client: TestClient, **body: Any) -> dict[str, Any]:
    response = client.post("/api/assistant/ask", json=body, headers=H)
    assert response.status_code == 200, response.text
    return dict(response.json())


def _quotes_of(body: dict[str, Any], document_id: str) -> list[dict[str, Any]]:
    return [
        e
        for e in body["workflow"]["evidence"]
        if e.get("document_id") == document_id and e["kind"] in ("verified_fact", "quote")
    ]


def _assess_outdated(client: TestClient, document_id: str) -> str:
    view = client.get(f"/api/documents/{document_id}/actuality", headers=H).json()
    response = client.put(
        f"/api/documents/{document_id}/actuality",
        json={
            "status": "outdated",
            "comment": "Синтетика: описание ARIS устарело, назначение изменилось.",
            "revision": view["revision"],
            "expected_version": view["actuality"]["version"],
        },
        headers=H,
    )
    assert response.status_code == 200, response.text
    return str(view["revision"])


# --- EV1 -----------------------------------------------------------------------------------------------------------------
def test_an_assessment_of_one_revision_never_labels_a_quote_of_another(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    client = client_factory(
        local_knowledge_dir=full_workspace, m13_orchestration_enabled=True, m14_graph_evidence_enabled=True
    )
    assessed_revision = _assess_outdated(client, ASSESSED)

    # non-vacuity: the quote of the assessed revision carries the assessment
    before = _quotes_of(_ask(client, **ARIS_QUESTION), ASSESSED)
    assert before, "the ARIS answer must quote the assessed document"
    assert {q["revision"] for q in before} == {assessed_revision}
    assert all(q.get("actuality") == "outdated" for q in before)

    # the document is edited after the assessment: a new revision nobody assessed
    path = next(full_workspace.rglob(f"{ASSESSED}.md"))
    path.write_text(
        path.read_text(encoding="utf-8") + "\nСинтетическая правка после оценки актуальности.\n",
        encoding="utf-8",
    )
    after = _quotes_of(_ask(client, **ARIS_QUESTION), ASSESSED)
    assert after, "the answer still quotes the edited document"
    assert all(q["revision"] != assessed_revision for q in after)
    # the quote of the new revision is not the assessed one: it carries no assessment of its own
    assert [q.get("actuality") for q in after] == [None] * len(after)


# --- EV3 -----------------------------------------------------------------------------------------------------------------
@pytest.fixture
def m14_client(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "m14-corpus" / "knowledge"
    shutil.copytree(M14_CORPUS, kb)
    return client_factory(
        local_knowledge_dir=kb,
        m13_orchestration_enabled=True,
        m14_graph_evidence_enabled=True,
        entity_graph_enabled=True,
    )


@pytest.mark.parametrize(
    ("question", "flags", "eligibility"),
    [
        # GRF-INT-004 (draft) declares INT-WMS-DWH: WMS → DWH
        ("Какие связи у WMS?", {"include_drafts": True}, "declared_unapproved"),
        # GRF-INT-005 (deprecated) declares INT-TMS-WMS: TMS → WMS
        ("Какие связи у TMS?", {"include_deprecated": True}, "historical"),
    ],
    ids=["draft-flow", "deprecated-flow"],
)
def test_a_derived_flow_through_an_unverified_declaration_is_never_a_supported_actual_fact(
    m14_client: TestClient, question: str, flags: dict[str, bool], eligibility: str
) -> None:
    body = _ask(m14_client, question=question, skill_id="explain_graph", **flags)
    flows = body["workflow"]["derived_flows"]
    claims = {
        (c["subject"], c["value"], c["object"]): c
        for c in body["workflow"]["claims"]
        if c["predicate"] == "data_flow"
    }
    unverified = [f for f in flows if f["eligibility"] == eligibility]
    verified = [f for f in flows if f["eligibility"] == "verified"]
    assert unverified, f"the reader's statuses admit a {eligibility} flow: {flows}"
    assert verified, "control: a verified flow of the same entity is in the same answer"
    for flow in unverified:
        claim = claims[(flow["source"], flow["via"], flow["target"])]
        assert (claim["support"], claim["mapping"], claim["modality"]) == (
            "partial",
            "hypothesis",
            "unknown",
        ), claim
    for flow in verified:  # the contract is not a blanket downgrade
        claim = claims[(flow["source"], flow["via"], flow["target"])]
        assert (claim["support"], claim["mapping"], claim["modality"]) == (
            "supported",
            "derived",
            "actual",
        ), claim
