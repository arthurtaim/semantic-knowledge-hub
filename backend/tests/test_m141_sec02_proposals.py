"""M14.1 SEC-02 / RC-1: an AI proposal made on an UPDATE draft whose base document the reader later loses.

PRE-05 withholds the UPDATE draft itself; the proposal carries the same text (the current section, title, metadata,
quotes). Its dependencies now include the draft TRANSITIVELY (a withheld, missing or unreadable draft withholds the
proposal) and its GENERATION INPUTS (`base.read_documents`: every document the builder read, cited or not). Every path
that re-serves the proposal is checked: GET, list, list by draft, reuse by request key, Reject, Accept (a neutral 409,
never the 500 of parsing a withheld draft), Template Studio. Ported from the auditor's probe
`evidence/security/probes/test_sec07_ai_proposal_on_withheld_draft.py`; all four kinds the mock provider makes.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.services.ai_workflows import (
    AiProposal,
    AiWorkflowService,
    ProposalBase,
    ProposalRequest,
    hides_a_dependency,
    proposal_dependencies,
)
from tests.test_m14_pre05_more_surfaces import (  # noqa: F401 — `env`, `kb` are fixtures
    HIDDEN,
    VISIBLE,
    _update_draft,
    env,
    kb,
    m13_leaks,
)


@pytest.fixture
def world(request: pytest.FixtureRequest) -> tuple[TestClient, Any]:
    """The PRE-05 environment (a workspace with VISIBLE / HIDDEN and a revoking repository)."""
    return request.getfixturevalue("env")  # type: ignore[no-any-return]


H = {"X-SKH-Client": "test"}
KINDS = ["suggest_metadata", "improve_section", "summarize", "check_completeness"]


def _propose(client: TestClient, kind: str, draft_id: str) -> dict[str, Any]:
    body: dict[str, Any] = {"kind": kind, "draft_id": draft_id}
    if kind == "improve_section":
        content = client.get(f"/api/drafts/{draft_id}", headers=H).json()["proposed_content"]
        body["section"] = re.findall(r"^## (.+)$", content, flags=re.M)[0]
    made = client.post("/api/ai/proposals", json=body, headers=H)
    assert made.status_code in (200, 201), made.text
    return dict(made.json())


@pytest.mark.parametrize("kind", KINDS)
def test_sec02_a_proposal_on_a_withheld_draft_is_withheld_on_every_path(
    world: tuple[TestClient, Any], kind: str
) -> None:
    client, repo = world
    draft = _update_draft(client, HIDDEN, "Абзац автора M14.1 SEC-02.")
    proposal = _propose(client, kind, draft["id"])
    applicable = [i["id"] for i in proposal["items"] if i["applicable"]]
    repo.hidden.add(HIDDEN)
    assert client.get(f"/api/drafts/{draft['id']}", headers=H).json()["withheld"] is True
    got = client.get(f"/api/ai/proposals/{proposal['id']}", headers=H).json()
    listed = client.get("/api/ai/proposals", headers=H).json()
    by_draft = client.get("/api/ai/proposals", params={"draft_id": draft["id"]}, headers=H).json()
    assert got["withheld"] is True and not m13_leaks(got)
    assert not m13_leaks(listed) and not m13_leaks(by_draft)
    if applicable:  # Accept with the ids the reader saw before: a neutral 409, nothing written
        quiet = TestClient(client.app, base_url="http://localhost", headers=H, raise_server_exceptions=False)
        accepted = quiet.post(f"/api/ai/proposals/{proposal['id']}/accept", json={"item_ids": applicable})
        assert accepted.status_code == 409, accepted.text
        assert accepted.json()["code"] == "ai_proposal_stale" and not m13_leaks(accepted.json())
        assert (
            client.get(f"/api/drafts/{draft['id']}", headers=H).json()["edit_version"]
            == draft["edit_version"]
        )
    else:
        rejected = client.post(f"/api/ai/proposals/{proposal['id']}/reject", headers=H)
        assert rejected.status_code in (200, 409)
        assert not m13_leaks(rejected.json())


def test_sec02_reject_of_a_withheld_proposal_names_nothing(world: tuple[TestClient, Any]) -> None:
    client, repo = world
    draft = _update_draft(client, HIDDEN, "Абзац автора M14.1 SEC-02 reject.")
    proposal = _propose(client, "suggest_metadata", draft["id"])
    repo.hidden.add(HIDDEN)
    rejected = client.post(f"/api/ai/proposals/{proposal['id']}/reject", headers=H)
    assert rejected.status_code == 200 and rejected.json()["withheld"] is True
    assert not m13_leaks(rejected.json())


def _keyed_reuse_after_revocation(world: tuple[TestClient, Any]) -> tuple[Any, Any, Any, Any]:
    client, repo = world
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    service = container.ai_workflows
    user = container.demo_user()
    draft = _update_draft(client, HIDDEN, "Абзац автора M14.1 SEC-02 reuse.")
    request = ProposalRequest(kind="suggest_metadata", draft_id=draft["id"])
    made = asyncio.run(service.propose(user, request, request_key="m141-sec02-key"))
    assert asyncio.run(service.find_open(user, "m141-sec02-key")) is not None  # reusable while visible
    repo.hidden.add(HIDDEN)
    found = asyncio.run(service.find_open(user, "m141-sec02-key"))
    again = asyncio.run(service.propose(user, request, request_key="m141-sec02-key"))
    return made, found, again, service.get(user, made.id)


def test_sec02_a_keyed_proposal_on_a_withheld_draft_is_never_reused(world: tuple[TestClient, Any]) -> None:
    """The open proposal of the key is not served once its draft is withheld: `find_open` gives nothing and closes it
    (`invalidated`, frees the key), the repeat with the same key is a NEW proposal that names nothing hidden.
    (Strengthened by the M14.1 independent pass: `again.id != made.id or again.withheld` used to pass.)"""
    made, found, again, old = _keyed_reuse_after_revocation(world)
    assert found is None
    assert old.status == "invalidated"
    assert again.id != made.id
    assert not m13_leaks(again.model_dump(mode="json"))


def test_sec02_mutation_control_without_the_visibility_check_the_old_proposal_is_reused(
    world: tuple[TestClient, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never_hidden(*_a: Any, **_k: Any) -> bool:
        return False

    monkeypatch.setattr(AiWorkflowService, "_hidden", never_hidden)
    made, found, _again, old = _keyed_reuse_after_revocation(world)
    # the open proposal of the withheld draft is served for the key and stays open: both caught by the test above
    assert found is not None and found.id == made.id and old.status == "suggested"


def test_sec02_the_proposal_on_a_visible_draft_is_unchanged(world: tuple[TestClient, Any]) -> None:
    client, _repo = world
    draft = _update_draft(client, VISIBLE, "Абзац автора M14.1 SEC-02 visible.")
    proposal = _propose(client, "suggest_metadata", draft["id"])
    got = client.get(f"/api/ai/proposals/{proposal['id']}", headers=H).json()
    assert got["withheld"] is False and got["items"] == proposal["items"]


def test_sec02_generation_inputs_are_recorded_and_are_dependencies(world: tuple[TestClient, Any]) -> None:
    client, _repo = world
    proposal = client.post(
        "/api/ai/proposals", json={"kind": "suggest_metadata", "document_id": VISIBLE}, headers=H
    ).json()
    assert VISIBLE in proposal["base"]["read_documents"]
    unseen = AiProposal(
        id="AIP-x",
        kind="summarize",
        status="answered",
        created_at="2026-12-10T00:00:00Z",
        mode="mock",
        base=ProposalBase(read_documents=[HIDDEN]),
        summary="Сводка без ссылок",
        items=[],
    )
    assert HIDDEN in proposal_dependencies(unseen)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    _repo.hidden.add(HIDDEN)
    snapshot = asyncio.run(container.knowledge.snapshot(container.demo_user()))
    assert hides_a_dependency(unseen, snapshot)
