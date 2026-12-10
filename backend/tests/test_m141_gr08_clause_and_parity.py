"""M14.1 GR-08 follow-up and the two worlds of GR-05 (found by the development baseline, reports/m14.1/eval/dev).

- GR-08 judges the CLAUSE that names the linked document, with the rule typed claims use: a negation in another clause
  of the sentence does not take the quote away from a declared link; a negated or conditional clause still does.
- GR-08 is an M14 behaviour: with M14 off the link quote is the M13.1 one (flag-off parity with `d190988`).
- GR-05: a draft the reader left out by status and named in the question answers as the world without it (no
  «пределе обхода», the same state and links).

Synthetic corpora `fixtures/knowledge` and `fixtures/m14/evidence`. Mock provider, no network."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.orchestration.claims import affirms_mention

H = {"X-SKH-Client": "test"}
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
M13 = {"m13_orchestration_enabled": True}
M14 = {"m13_orchestration_enabled": True, "m14_graph_evidence_enabled": True, "entity_graph_enabled": True}
G2_D_040 = "DEMO-INT-001 ссылается на заметку SEM-INT-ARIS-001. Значит ли это, что поток ARIS → Catalog от неё зависит?"


def _ask(client: TestClient, question: str) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": "explain_graph"}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _corpus(tmp_path: Path, name: str) -> Path:
    target = tmp_path / name / "knowledge"
    shutil.copytree(FIXTURES / name.replace("-", "/"), target)
    return target


def _quotes(body: dict[str, Any], document_id: str) -> list[str]:
    shown = [
        str(e.get("quote") or "")
        for e in body["workflow"].get("evidence") or []
        if e.get("document_id") == document_id
    ]
    shown += [
        str(c.get("excerpt") or "")
        for c in body.get("citations") or []
        if c.get("document_id") == document_id
    ]
    return shown


# --- the clause rule ---------------------------------------------------------------------------------------------------
def test_a_negation_in_another_clause_keeps_the_mention_affirmative() -> None:
    sentence = (
        "Процесс начинается только после закрытия месяца в EVD-PROC-001 (`depends_on`); "
        "сам процесс никаких данных в расчётный цикл не передаёт."
    )
    assert affirms_mention(sentence, "EVD-PROC-001")


@pytest.mark.parametrize(
    "sentence",
    [
        "В дни закрытия месяца отчёт не зависит от GRF-INT-003: он строится по снимку предыдущего дня.",
        "Отчёт больше не зависит от GRF-INT-003.",
        "Если витрины обновлены, отчёт зависит от GRF-INT-003.",
        "Отчёт может зависеть от GRF-INT-003.",
        "Отчёт читает витрину GRF-DS-001, но не зависит от GRF-INT-003.",
        "Отчёт читает витрину GRF-DS-001; от GRF-INT-003 он не зависит.",
    ],
)
def test_a_negated_or_conditional_clause_naming_the_document_is_never_affirmative(sentence: str) -> None:
    assert not affirms_mention(sentence, "GRF-INT-003")


def test_the_affirmative_clause_of_a_sentence_with_a_later_negated_clause_stays_a_mention() -> None:
    assert affirms_mention("Отчёт читает витрину GRF-DS-001, но не зависит от GRF-INT-003.", "GRF-DS-001")


def test_with_m14_off_the_mention_is_the_m13_1_mention_even_in_a_negated_clause() -> None:
    from app.adapters.knowledge.records import build_record
    from app.orchestration.specialists import graph as graph_specialist
    from app.services.prepared_text import prepared
    from tests.conftest import make_doc

    body = "## Связи\n\nОтчёт SYN-GR08-OFF больше не зависит от DEMO-INT-001: его заменил новый поток.\n"
    record = build_record(
        make_doc("SYN-GR08-OFF", doc_type="integration", body=body).encode(),
        path="SYN-GR08-OFF.md",
        source="local",
        source_uri_for="local://{id}",
        revision="r-gr08-off",
        updated_at=None,
        is_demo=True,
        issues=[],
    )
    assert record is not None
    m13 = prepared(record).mentioning("DEMO-INT-001")
    assert m13 and "больше не зависит" in m13
    assert graph_specialist._mentioning(record, "DEMO-INT-001", m14=False) == m13
    assert graph_specialist._mentioning(record, "DEMO-INT-001", m14=True) is None


def test_a_sentence_that_does_not_name_the_document_is_not_a_mention() -> None:
    assert not affirms_mention("Отчёт зависит от витрин продаж.", "GRF-INT-003")


# --- GR-08 end to end -------------------------------------------------------------------------------------------------
def test_m14_keeps_the_quote_of_a_link_whose_negation_is_in_another_clause(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    # M141-D-037 (development set): the link EVD-PROC-002 → EVD-PROC-001 is affirmed in the clause that names it;
    # «… никаких данных … не передаёт» is the next clause
    client = client_factory(local_knowledge_dir=_corpus(tmp_path, "m14-evidence"), **M14)
    body = _ask(
        client,
        "Связаны ли уведомление о задолженности и регламент передачи показаний, и идут ли между ними данные?",
    )
    assert any("сам процесс никаких данных" in q for q in _quotes(body, "EVD-PROC-002")), body["answer"]


def test_with_m14_off_the_link_quote_is_the_m13_1_quote(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = client_factory(local_knowledge_dir=_corpus(tmp_path, "knowledge"), **M13)
    body = _ask(client, G2_D_040)
    assert any("только перечисляла открытые" in q for q in _quotes(body, "DEMO-INT-001")), body["answer"]


# --- GR-05: a draft left out by status equals the world without it ------------------------------------------------------
def test_a_named_draft_left_out_by_status_answers_as_the_world_without_it(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    with_draft = _corpus(tmp_path / "a", "knowledge")
    without = _corpus(tmp_path / "b", "knowledge")
    (without / "SEM-INT-ARIS-001.md").unlink()
    a = _ask(client_factory(local_knowledge_dir=with_draft, **M14), G2_D_040)
    b = _ask(client_factory(local_knowledge_dir=without, **M14), G2_D_040)

    def links(body: dict[str, Any]) -> set[tuple[str, str, str]]:
        return {(lk["source"], lk["relation"], lk["target"]) for lk in body["workflow"]["links"]}

    assert "пределе обхода" not in a["answer"], a["answer"]
    assert a["workflow"]["state"] == b["workflow"]["state"]
    assert links(a) == links(b)
