"""DEF-M12-019 (P3): two documents that declare `relations: supersedes` on each other (A replaces B AND B replaces A,
both reviewed) are a contradiction, not two confirmed replacements: neither event is confirmed or counted, and a note
names the conflict. A claim from an unreviewed document is no contradiction (it never confirms anything anyway).
Local backend, synthetic documents."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from .conftest import make_doc, write_doc

BODY = "# Документ\n\nСинтетический текст документа для проверки взаимной замены в истории решений.\n"


def _sup(doc_id: str, target: str, status: str = "approved") -> str:
    return make_doc(
        doc_id,
        title=f"Документ {doc_id}",
        status=status,
        body=BODY,
        extra=f"relations:\n  supersedes: [{target}]\n",
    )


def _history(client: TestClient, doc_id: str) -> dict[str, Any]:
    response = client.get(f"/api/documents/{doc_id}/decisions")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def _events(data: dict[str, Any], kind: str) -> dict[str, dict[str, Any]]:
    return {e["document"]["id"]: e for e in data["events"] if e["kind"] == kind}


def test_def019_reciprocal_supersedes_is_a_conflict_not_two_confirmed_facts(
    workspace: Path, client_factory: Callable[..., TestClient]
) -> None:
    write_doc(workspace, "DEF19-A.md", _sup("DEF19-A", "DEF19-B"))
    write_doc(workspace, "DEF19-B.md", _sup("DEF19-B", "DEF19-A"))
    client = client_factory()
    for me, other in (("DEF19-A", "DEF19-B"), ("DEF19-B", "DEF19-A")):
        data = _history(client, me)
        replaces, replaced = _events(data, "supersedes")[other], _events(data, "superseded_by")[other]
        for event in (replaces, replaced):
            assert event["supersedes_confirmed"] is False
            assert event["evidence_eligible"] is True  # both declarers are reviewed: shown, but contradictory
            assert "друг друга" in event["why"]
        assert data["summary"] == {"decisions": 0, "supersedes": 0, "superseded_by": 0}
        conflict = [n for n in data["notes"] if "друг друга" in n]
        assert len(conflict) == 1 and other in conflict[0], data["notes"]


def test_def019_a_deprecated_document_in_a_reciprocal_pair_is_not_said_to_have_no_declared_successor(
    workspace: Path, client_factory: Callable[..., TestClient]
) -> None:
    write_doc(workspace, "DEF19-C.md", _sup("DEF19-C", "DEF19-D", status="deprecated"))
    write_doc(workspace, "DEF19-D.md", _sup("DEF19-D", "DEF19-C"))
    data = _history(client_factory(), "DEF19-C")
    assert data["summary"]["superseded_by"] == 0
    assert any("друг друга" in n for n in data["notes"])
    assert not any("замена не объявлена" in n for n in data["notes"])


def test_def019_an_unreviewed_counter_claim_is_no_conflict(
    workspace: Path, client_factory: Callable[..., TestClient]
) -> None:
    write_doc(workspace, "DEF19-E.md", _sup("DEF19-E", "DEF19-F"))
    write_doc(workspace, "DEF19-F.md", _sup("DEF19-F", "DEF19-E", status="draft"))
    data = _history(client_factory(), "DEF19-E")
    assert _events(data, "supersedes")["DEF19-F"]["supersedes_confirmed"] is True
    claim = _events(data, "superseded_by")["DEF19-F"]
    assert claim["supersedes_confirmed"] is False and claim["evidence_eligible"] is False
    assert data["summary"]["supersedes"] == 1 and data["summary"]["superseded_by"] == 0
    assert not any("друг друга" in n for n in data["notes"])


def test_def019_self_and_three_cycles_still_answer(
    workspace: Path, client_factory: Callable[..., TestClient]
) -> None:
    write_doc(workspace, "DEF19-S.md", _sup("DEF19-S", "DEF19-S", status="deprecated"))
    write_doc(workspace, "DEF19-X1.md", _sup("DEF19-X1", "DEF19-X2"))
    write_doc(workspace, "DEF19-X2.md", _sup("DEF19-X2", "DEF19-X3"))
    write_doc(workspace, "DEF19-X3.md", _sup("DEF19-X3", "DEF19-X1"))
    client = client_factory()
    # a self relation is a load error (schema: self_relation): 404 like a missing document, or no event
    own = client.get("/api/documents/DEF19-S/decisions")
    assert own.status_code in (200, 404), own.text
    if own.status_code == 200:
        assert own.json()["events"] == []
    for doc_id in ("DEF19-X1", "DEF19-X2", "DEF19-X3"):
        # a 3-cycle is no reciprocal pair: each declared edge stays as declared
        data = _history(client, doc_id)
        assert data["summary"] == {"decisions": 0, "supersedes": 1, "superseded_by": 1}
        assert not any("друг друга" in n for n in data["notes"])
