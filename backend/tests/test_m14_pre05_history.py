"""M14 / PRE-05: the conversation history never re-serves a document the reader lost access to.

M13.1 withheld a stored answer whose citations, system facts or chosen documents became hidden. An M13 answer also
names documents in its workflow (evidence quotes and titles, claims, gaps, graph links) and in the graph link of its
proposal card; a turn stored before this fix kept none of them in its evidence. Both are now dependencies — checked from
the stored answer itself on every read — and the conversation list withholds the source COUNT of a hidden last answer
and answers nothing to a filter by a hidden document.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.services import conversations as conv
from tests.test_assistant_tools import FIXTURE, ScopedRepository, render
from tests.test_conversation_history import BROWSER, GUEST, OWNER, ask, conversation, listing

SECRET = "M57-SEC-001"
SECRET_TITLE = "Секретный план миграции ARIS"
CONV_ID = "conv-pre05-workflow"


@pytest.fixture
def scoped_client(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    """The history test corpus; the owner sees the restricted document, the guest does not (as in M13.1)."""
    root = tmp_path / "history-kb"
    root.mkdir()
    for spec in FIXTURE:
        (root / f"{spec.id}.md").write_text(render(spec), encoding="utf-8")
    client = client_factory(local_knowledge_dir=root)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = ScopedRepository(container.knowledge._repository)
    container.demo_user = lambda: OWNER
    return client


def _leaks(payload: Any) -> bool:
    text = json.dumps(payload, ensure_ascii=False)
    return SECRET in text or "Секретный" in text


def _workflow_answer(base: dict[str, Any], **workflow: Any) -> dict[str, Any]:
    return {
        **base,
        "citations": [],
        "system_facts": [],
        "workflow": {
            "skill_id": "analyze_documents",
            "skill_version": "1.0",
            "state": "completed",
            **workflow,
        },
    }


def _store(client: TestClient, answer: dict[str, Any], conversation_id: str = CONV_ID) -> None:
    service = client.app.state.container.conversations  # type: ignore[attr-defined]
    handle = service.begin_raw(OWNER, BROWSER, conversation_id, question="Что известно о миграции ARIS?")
    service.finish(handle, answer)


def _base(client: TestClient) -> dict[str, Any]:
    return ask(client, "Что такое формат обмена?")


def _as_guest(client: TestClient) -> None:
    client.app.state.container.demo_user = lambda: GUEST  # type: ignore[attr-defined]


EVIDENCE = {
    "id": "E1",
    "kind": "verified_fact",
    "step_id": "s1",
    "statement": "План миграции описан в закрытом документе.",
    "document_id": SECRET,
    "title": SECRET_TITLE,
    "revision": "r1",
    "quote": "Секретный план миграции ARIS выполняется поэтапно.",
}


@pytest.mark.parametrize(
    "workflow",
    [
        {"evidence": [EVIDENCE]},
        {"gaps": [{"category": "ambiguous", "topic": "миграция", "explanation": "x", "document_id": SECRET}]},
        {
            "links": [
                {"source": "M57-SRC-001", "target": SECRET, "relation": "references", "declared": False},
            ]
        },
    ],
    ids=["evidence", "gap", "link"],
)
def test_a_workflow_only_dependency_withholds_the_answer(
    scoped_client: TestClient, workflow: dict[str, Any]
) -> None:
    _store(scoped_client, _workflow_answer(_base(scoped_client), **workflow))
    [turn] = conversation(scoped_client, CONV_ID)["turns"]
    assert turn["withheld"] is None and _leaks(
        turn["response"]
    )  # the owner sees it (the oracle precondition)
    _as_guest(scoped_client)
    [turn] = conversation(scoped_client, CONV_ID)["turns"]
    assert turn["withheld"] == "sources_unavailable" and turn["response"] is None
    assert not _leaks(conversation(scoped_client, CONV_ID))


def test_an_m13_answer_withholds_for_an_excluded_source_its_text_names(scoped_client: TestClient) -> None:
    """The M13 answer text lists the sources it did not use by title and id; the classic answer does not."""
    excluded = [{"document_id": SECRET, "title": SECRET_TITLE, "status": "draft", "reason": "черновик"}]
    base = _base(scoped_client)
    m13 = _workflow_answer(base, next_actions=[])
    m13["excluded_sources"] = excluded
    m13["answer"] = f"Ответ.\n\nНе использовано как подтверждение:\n— {SECRET_TITLE} ({SECRET}): черновик."
    _store(scoped_client, m13)
    classic = {**base, "excluded_sources": excluded}
    _store(scoped_client, classic, "conv-pre05-classic")
    _as_guest(scoped_client)
    [turn] = conversation(scoped_client, CONV_ID)["turns"]
    assert turn["withheld"] == "sources_unavailable" and not _leaks(turn)
    [kept] = conversation(scoped_client, "conv-pre05-classic")["turns"]
    assert (
        kept["withheld"] is None and kept["response"]["excluded_sources"] == []
    )  # filtered, the answer stays
    assert not _leaks(kept)


def test_an_owner_action_names_a_dependency(scoped_client: TestClient) -> None:
    action = {"kind": "ask_owner", "label": f"Уточнить у владельца {SECRET}", "target": SECRET}
    _store(scoped_client, _workflow_answer(_base(scoped_client), next_actions=[action]))
    _as_guest(scoped_client)
    [turn] = conversation(scoped_client, CONV_ID)["turns"]
    assert turn["withheld"] == "sources_unavailable" and not _leaks(turn)


def test_the_proposal_card_link_is_a_dependency(scoped_client: TestClient) -> None:
    answer = {
        **_base(scoped_client),
        "citations": [],
        "proposal": {
            "id": "AIP-0000000000000001",
            "kind": "draft_from_prompt",
            "status": "suggested",
            "graph_link": f"/graph?focus={SECRET}&depth=1",
        },
    }
    _store(scoped_client, answer)
    _as_guest(scoped_client)
    [turn] = conversation(scoped_client, CONV_ID)["turns"]
    assert turn["withheld"] == "sources_unavailable" and not _leaks(turn)


def test_a_turn_stored_before_the_fix_is_checked_from_the_answer_itself(scoped_client: TestClient) -> None:
    """Old rows kept no workflow documents in their evidence: the read derives them from the stored answer."""
    _store(scoped_client, _workflow_answer(_base(scoped_client), evidence=[EVIDENCE]))
    path = scoped_client.app.state.container.settings.app_state_file  # type: ignore[attr-defined]
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE assistant_turns SET evidence_json = ? WHERE conversation_id = ?",
            (json.dumps({"documents": [], "pages": [], "attachments": []}), CONV_ID),
        )
    _as_guest(scoped_client)
    [turn] = conversation(scoped_client, CONV_ID)["turns"]
    assert turn["withheld"] == "sources_unavailable" and not _leaks(turn)


def test_the_list_withholds_the_source_count_of_a_hidden_last_answer(scoped_client: TestClient) -> None:
    sent = ask(scoped_client, "Какой закрытый план переноса ARIS?")
    assert SECRET in {c["document_id"] for c in sent["citations"]}
    owner_view = listing(scoped_client)["items"][0]
    assert owner_view["last_sources"] == len(sent["citations"]) and owner_view["last_sources"] > 0
    _as_guest(scoped_client)
    guest_view = listing(scoped_client)["items"][0]
    assert guest_view["last_sources"] is None and not _leaks(guest_view)
    detail = conversation(scoped_client)
    assert detail["last_sources"] is None


def test_a_filter_by_a_hidden_document_answers_nothing(scoped_client: TestClient) -> None:
    service = scoped_client.app.state.container.conversations  # type: ignore[attr-defined]
    request = conv.StoredTurnRequest(question="Вопрос по документу").model_dump(mode="json")
    service._begin(
        OWNER, BROWSER, "conv-pre05-doc", request, origin="document", document_id=SECRET, title="Вопрос"
    )
    assert listing(scoped_client, document_id=SECRET)["total"] == 1
    _as_guest(scoped_client)
    hidden = listing(scoped_client, document_id=SECRET)
    assert hidden["items"] == [] and hidden["total"] == 0


def test_mutation_control_without_the_answer_check_the_old_turn_leaks(
    scoped_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Negative control: without the read-time dependencies an old turn re-serves the hidden quote and title."""
    _store(scoped_client, _workflow_answer(_base(scoped_client), evidence=[EVIDENCE]))
    path = scoped_client.app.state.container.settings.app_state_file  # type: ignore[attr-defined]
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE assistant_turns SET evidence_json = ? WHERE conversation_id = ?",
            (json.dumps({"documents": [], "pages": [], "attachments": []}), CONV_ID),
        )
    monkeypatch.setattr(conv, "answer_documents", lambda response: set())
    _as_guest(scoped_client)
    [turn] = conversation(scoped_client, CONV_ID)["turns"]
    assert turn["withheld"] is None and _leaks(turn["response"])
