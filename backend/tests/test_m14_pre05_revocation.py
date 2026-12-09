"""M14 / PRE-05: a saved AI proposal never re-serves a document the reader can no longer see.

A proposal is a derived result: its title, summary, items, quotes, pinned revisions and graph link name the documents
it was made from. When the reader loses access to ANY of them (or the document is deleted — the two read the same),
every path that re-serves the proposal withholds it: the single read, the list (and a list filtered by the hidden
document), reuse by the server-derived request key (M13.1 R1), the coauthor lease, Reject, Accept, Template Studio and
the proposal card of an M13 answer. When access returns, the proposal reads in full again (nothing was rewritten).

The class of leaks is pinned by one oracle — the hidden document's id and title must not appear in any served JSON —
and a mutation control proves the oracle sees the leak when the visibility check is removed.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.errors import ApiError
from app.services import ai_workflows as aiw
from app.services.ai_workflows import WITHHELD_MESSAGE, ProposalRequest, proposal_dependencies
from tests.test_m131_r2_hidden_source import CORPUS, HIDDEN, HIDDEN_TITLE, HidingRepository

H = {"X-SKH-Client": "test"}
VISIBLE = "SYN-INT-001"


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "m13-kb"
    shutil.copytree(CORPUS, root)
    return root


@pytest.fixture
def env(client_factory: Callable[..., TestClient], kb: Path) -> tuple[TestClient, HidingRepository, Any]:
    client = client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    repo = HidingRepository(container.knowledge._repository)
    container.knowledge._repository = repo
    return client, repo, container


def _propose(
    client: TestClient, container: Any, *, key: str | None = None, related: list[str] | None = None
) -> Any:
    request = ProposalRequest(
        kind="draft_from_prompt",
        prompt="Подготовь черновик интеграционного документа по SYN-INT-001.",
        related_ids=related if related is not None else [VISIBLE, HIDDEN],
    )

    async def make() -> Any:
        return await container.ai_workflows.propose(
            container.demo_user(), request, pin_sources=True, request_key=key
        )

    return client.portal.call(make)  # type: ignore[union-attr]


def _leaks(payload: Any) -> bool:
    text = json.dumps(payload, ensure_ascii=False)
    return HIDDEN in text or HIDDEN_TITLE in text


def _call(client: TestClient, fn: Callable[..., Any], *args: Any) -> Any:
    return client.portal.call(fn, *args)  # type: ignore[union-attr]


def test_the_dependencies_cover_every_document_a_proposal_names(
    env: tuple[TestClient, HidingRepository, Any],
) -> None:
    client, _repo, container = env
    proposal = _propose(client, container)
    deps = proposal_dependencies(proposal)
    assert {VISIBLE, HIDDEN} <= deps
    assert _leaks(
        proposal.model_dump(mode="json")
    )  # the oracle precondition: the full proposal names the source


def test_the_single_read_is_withheld_and_names_nothing(env: tuple[TestClient, HidingRepository, Any]) -> None:
    client, repo, container = env
    proposal = _propose(client, container)
    repo.hidden.add(HIDDEN)
    body = client.get(f"/api/ai/proposals/{proposal.id}", headers=H).json()
    assert body["withheld"] is True
    assert body["id"] == proposal.id and body["status"] == "suggested"
    assert body["items"] == [] and body["summary"] == "" and body["graph_link"] is None
    assert body["base"]["evidence_revisions"] == {} and body["base"]["document_id"] is None
    assert body["warnings"] == [WITHHELD_MESSAGE]
    assert not _leaks(body)


def test_access_restored_reads_the_proposal_in_full_again(
    env: tuple[TestClient, HidingRepository, Any],
) -> None:
    client, repo, container = env
    proposal = _propose(client, container)
    repo.hidden.add(HIDDEN)
    assert client.get(f"/api/ai/proposals/{proposal.id}", headers=H).json()["withheld"] is True
    repo.hidden.clear()
    body = client.get(f"/api/ai/proposals/{proposal.id}", headers=H).json()
    assert body["withheld"] is False and body["items"] == proposal.model_dump(mode="json")["items"]


def test_the_list_withholds_and_a_filter_by_the_hidden_document_answers_nothing(
    env: tuple[TestClient, HidingRepository, Any],
) -> None:
    client, repo, container = env
    hidden_dep = _propose(client, container)
    unrelated = _propose(client, container, related=[VISIBLE])
    before = client.get(f"/api/ai/proposals?document_id={HIDDEN}", headers=H)
    repo.hidden.add(HIDDEN)
    listed = client.get("/api/ai/proposals", headers=H).json()
    by_id = {p["id"]: p for p in listed}
    assert by_id[hidden_dep.id]["withheld"] is True
    assert by_id[unrelated.id]["withheld"] is False  # a proposal that never named the source is untouched
    assert not _leaks(listed)
    filtered = client.get(f"/api/ai/proposals?document_id={HIDDEN}", headers=H)
    assert (
        filtered.status_code == 200 and filtered.json() == []
    )  # no existence oracle for the hidden document
    assert before.status_code == 200


def test_reuse_by_request_key_invalidates_and_never_serves(
    env: tuple[TestClient, HidingRepository, Any],
) -> None:
    client, repo, container = env
    user = container.demo_user()
    first = _propose(client, container, key="k-pre05")
    assert _call(client, container.ai_workflows.find_open, user, "k-pre05").id == first.id
    repo.hidden.add(HIDDEN)
    assert _call(client, container.ai_workflows.find_open, user, "k-pre05") is None
    stored = container.ai_workflows.get(user, first.id)
    assert stored.status == "invalidated"  # the key is free; the hidden proposal can never be re-offered
    assert container.ai_workflows._store.find_open_by_key(user.user_id, "k-pre05") is None
    again = _propose(client, container, key="k-pre05", related=[VISIBLE])
    assert again.id != first.id and not _leaks(again.model_dump(mode="json"))


def test_the_coauthor_lease_does_not_rebind_a_hidden_proposal(
    env: tuple[TestClient, HidingRepository, Any],
) -> None:
    client, repo, container = env
    user = container.demo_user()
    proposal = _propose(client, container)
    assert _call(client, container.ai_workflows.reusable, user, proposal.id).id == proposal.id
    repo.hidden.add(HIDDEN)
    assert _call(client, container.ai_workflows.reusable, user, proposal.id) is None


def test_reject_answers_with_the_withheld_view(env: tuple[TestClient, HidingRepository, Any]) -> None:
    client, repo, container = env
    proposal = _propose(client, container)
    repo.hidden.add(HIDDEN)
    response = client.post(f"/api/ai/proposals/{proposal.id}/reject", headers=H)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "rejected" and body["withheld"] is True
    assert not _leaks(body)


def test_accept_is_refused_and_creates_nothing(env: tuple[TestClient, HidingRepository, Any]) -> None:
    client, repo, container = env
    proposal = _propose(client, container)
    drafts = len(client.get("/api/drafts", headers=H).json()["items"])
    repo.hidden.add(HIDDEN)
    items = [i.id for i in proposal.items if i.applicable]
    response = client.post(f"/api/ai/proposals/{proposal.id}/accept", json={"item_ids": items}, headers=H)
    assert response.status_code == 409 and response.json()["code"] == "ai_proposal_stale"
    assert not _leaks(response.json())
    assert len(client.get("/api/drafts", headers=H).json()["items"]) == drafts


def test_a_related_id_only_dependency_is_enough_to_withhold(
    env: tuple[TestClient, HidingRepository, Any],
) -> None:
    """A proposal whose ONLY mention of the hidden document is a proposed `related_ids` value (not pinned, not quoted)
    is withheld too — the dependency set is the whole class, not the pinned sources alone."""
    client, repo, container = env
    user = container.demo_user()
    proposal = _propose(client, container, related=[VISIBLE])
    stored = container.ai_workflows.get(user, proposal.id)
    stored.items.append(
        aiw.ProposalItem(
            id="rel-1", kind="metadata", field="related_ids", current=[], proposed=[HIDDEN], applicable=True
        )
    )
    container.ai_workflows._store.save(user.user_id, stored)
    assert HIDDEN not in stored.base.evidence_revisions
    repo.hidden.add(HIDDEN)
    body = client.get(f"/api/ai/proposals/{proposal.id}", headers=H).json()
    assert body["withheld"] is True and not _leaks(body)


def test_a_dangling_related_id_the_draft_already_has_never_withholds_its_proposal(
    env: tuple[TestClient, HidingRepository, Any],
) -> None:
    """Review P2-4: `proposed` of a related_ids item is the draft's current list PLUS the suggestions. A value the draft
    already carries (here a dangling id) is the reader's own metadata, not something the proposal relies on — only the
    NEW suggestions are dependencies."""
    client, _repo, container = env
    user = container.demo_user()
    proposal = _propose(client, container, related=[VISIBLE])
    stored = container.ai_workflows.get(user, proposal.id)
    stored.items.append(
        aiw.ProposalItem(
            id="rel-2",
            kind="metadata",
            field="related_ids",
            current=["SEM-999"],
            proposed=["SEM-999", VISIBLE],
            applicable=True,
        )
    )
    container.ai_workflows._store.save(user.user_id, stored)
    assert "SEM-999" not in proposal_dependencies(stored)
    body = client.get(f"/api/ai/proposals/{proposal.id}", headers=H).json()
    assert body["withheld"] is False


def test_template_studio_refuses_a_template_proposal_with_a_hidden_source(
    env: tuple[TestClient, HidingRepository, Any],
) -> None:
    client, repo, container = env
    user = container.demo_user()
    proposal = _propose(client, container)
    stored = container.ai_workflows.get(user, proposal.id)
    stored.kind = "draft_template"
    container.ai_workflows._store.save(user.user_id, stored)
    assert _call(client, container.ai_workflows.open_template_proposal, user, proposal.id).id == proposal.id
    repo.hidden.add(HIDDEN)
    for method in (container.ai_workflows.open_template_proposal,):
        with pytest.raises(ApiError) as refused:
            _call(client, method, user, proposal.id)
        assert refused.value.status_code == 409 and refused.value.code == "ai_proposal_stale"
    with pytest.raises(ApiError) as settled:
        _call(client, container.ai_workflows.settle_template_proposal, user, proposal.id, "tpl-x")
    assert settled.value.code == "ai_proposal_stale"
    assert container.ai_workflows.get(user, proposal.id).status == "suggested"  # nothing was settled


def test_mutation_control_without_the_check_the_oracle_sees_the_leak(
    env: tuple[TestClient, HidingRepository, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Negative control: with the visibility check removed the same read leaks the hidden source — so the tests above
    would fail if PRE-05 regressed."""
    client, repo, container = env
    proposal = _propose(client, container)
    repo.hidden.add(HIDDEN)
    monkeypatch.setattr(aiw, "hides_a_dependency", lambda proposal, snapshot: False)
    body = client.get(f"/api/ai/proposals/{proposal.id}", headers=H).json()
    assert body["withheld"] is False and _leaks(body)
