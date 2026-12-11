"""M13.1 R2 / DEF-M13-005: an Accept refused because a pinned source changed or became hidden never names the source.

A proposal pinned to its sources is made while the reader can see them; then the reader loses access to one source
(a permission-aware repository stops returning it). The Accept is still refused (409, the proposal is not applied, no
draft is created), but neither the API answer, the proposal's stored warnings, nor the logs reveal the hidden
document's id, title or status — and a deleted source reads exactly like a hidden one. A visible source that changed is
refused the same way.
"""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.models import UserContext
from app.services.ai_workflows import ProposalRequest

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "fixtures" / "m13" / "knowledge"
H = {"X-SKH-Client": "test"}
HIDDEN = "SYN-NOT-001"
HIDDEN_TITLE = "Вспомогательная техническая записка"
NEUTRAL = "Один из источников изменился или больше недоступен. Обновите предложение перед принятием."


class HidingRepository:
    """The reader stops seeing the documents in `hidden` (access revoked); other documents keep their revision."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.source = inner.source
        self.hidden: set[str] = set()

    async def snapshot(self, user: UserContext) -> KnowledgeSnapshot:
        snap: KnowledgeSnapshot = await self._inner.snapshot(user)
        if not self.hidden:
            return snap
        docs = {k: d for k, d in snap.documents.items() if d.id not in self.hidden}
        return KnowledgeSnapshot(
            version=f"{snap.version}:hidden", documents=docs, issues=snap.issues, duplicates=snap.duplicates
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "m13-kb"
    shutil.copytree(CORPUS, root)
    return root


@pytest.fixture
def setup(client_factory: Callable[..., TestClient], kb: Path) -> tuple[TestClient, HidingRepository]:
    client = client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    repo = HidingRepository(container.knowledge._repository)
    container.knowledge._repository = repo
    return client, repo


def _propose(client: TestClient) -> dict[str, Any]:
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    request = ProposalRequest(
        kind="draft_from_prompt",
        prompt="Подготовь черновик интеграционного документа по SYN-INT-001.",
        related_ids=["SYN-INT-001", HIDDEN],
    )

    async def make() -> Any:
        return await container.ai_workflows.propose(container.demo_user(), request, pin_sources=True)

    proposal = client.portal.call(make)  # type: ignore[union-attr]
    assert HIDDEN in proposal.base.evidence_revisions  # the reader could see it when the proposal was made
    return dict(proposal.model_dump(mode="json"))


def _accept(client: TestClient, proposal: dict[str, Any]) -> Any:
    items = [i["id"] for i in proposal["items"] if i["applicable"]]
    return client.post(f"/api/ai/proposals/{proposal['id']}/accept", json={"item_ids": items}, headers=H)


def _drafts(client: TestClient) -> int:
    return len(client.get("/api/drafts", headers=H).json()["items"])


def _assert_refused_without_naming(
    client: TestClient,
    proposal: dict[str, Any],
    response: Any,
    caplog: pytest.LogCaptureFixture,
    drafts: int,
    *,
    hidden: bool = True,
) -> None:
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["code"] == "ai_proposal_stale"
    assert body["message"] == NEUTRAL
    assert HIDDEN not in response.text and HIDDEN_TITLE not in response.text
    after = client.get(f"/api/ai/proposals/{proposal['id']}", headers=H).json()
    assert (
        after["status"] == "invalidated"
    )  # the documented gate: a proposal whose base changed is never applied
    assert after["applied_items"] == [] and after["result_draft_id"] is None
    # PRE-05 (M14): a proposal that depends on a source the reader can no longer see is shown withheld — no title,
    # summary, items or ids leak through the read; the stored content itself is untouched.
    if hidden:
        assert after["withheld"] is True and after["items"] == [] and after["summary"] == ""
        assert HIDDEN not in json.dumps(after) and HIDDEN_TITLE not in json.dumps(after)
    else:  # a visible source that only changed: the reader still sees the (invalidated) proposal in full
        assert after["withheld"] is False and after["items"] == proposal["items"]
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    stored = container.ai_workflows.get(container.demo_user(), proposal["id"])
    assert [i.model_dump(mode="json") for i in stored.items] == proposal["items"]
    assert all(HIDDEN not in w and HIDDEN_TITLE not in w for w in after["warnings"])
    assert _drafts(client) == drafts  # no draft was created
    assert HIDDEN not in caplog.text and HIDDEN_TITLE not in caplog.text


def test_r2_a_hidden_source_refuses_the_accept_without_naming_it(
    setup: tuple[TestClient, HidingRepository], caplog: pytest.LogCaptureFixture
) -> None:
    client, repo = setup
    proposal = _propose(client)
    drafts = _drafts(client)
    repo.hidden.add(HIDDEN)  # access revoked after the proposal was made
    with caplog.at_level(logging.DEBUG):
        response = _accept(client, proposal)
    _assert_refused_without_naming(client, proposal, response, caplog, drafts)


def test_r2_a_deleted_source_reads_exactly_like_a_hidden_one(
    setup: tuple[TestClient, HidingRepository], kb: Path, caplog: pytest.LogCaptureFixture
) -> None:
    client, _repo = setup
    proposal = _propose(client)
    drafts = _drafts(client)
    (kb / f"{HIDDEN}.md").unlink()
    with caplog.at_level(logging.DEBUG):
        response = _accept(client, proposal)
    _assert_refused_without_naming(client, proposal, response, caplog, drafts)


def test_r2_a_visible_source_that_changed_is_still_refused(
    setup: tuple[TestClient, HidingRepository], kb: Path, caplog: pytest.LogCaptureFixture
) -> None:
    client, _repo = setup
    proposal = _propose(client)
    drafts = _drafts(client)
    path = kb / f"{HIDDEN}.md"
    path.write_text(path.read_text(encoding="utf-8") + "\nДобавлено после предложения.\n", encoding="utf-8")
    with caplog.at_level(logging.DEBUG):
        response = _accept(client, proposal)
    _assert_refused_without_naming(client, proposal, response, caplog, drafts, hidden=False)


def test_r2_a_link_target_that_became_hidden_is_not_named(
    setup: tuple[TestClient, HidingRepository], caplog: pytest.LogCaptureFixture
) -> None:
    """A suggested link whose target the reader can no longer see: refused, and the target is not named either."""
    client, repo = setup
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    proposal = _propose(client)
    stored = container.ai_workflows._store.get(container.demo_user().user_id, proposal["id"])
    draft_item = next(i for i in stored.items if i.applicable)
    link = draft_item.model_copy(update={"id": "link-1", "kind": "link", "target_id": HIDDEN})
    stored.items.append(link)
    stored.base.evidence_revisions = {}  # only the link target is checked here
    container.ai_workflows._store.save(container.demo_user().user_id, stored)
    repo.hidden.add(HIDDEN)
    with caplog.at_level(logging.DEBUG):
        response = client.post(
            f"/api/ai/proposals/{proposal['id']}/accept", json={"item_ids": ["draft", "link-1"]}, headers=H
        )
    assert response.status_code == 409, response.text
    assert HIDDEN not in response.text and HIDDEN_TITLE not in response.text
    after = client.get(f"/api/ai/proposals/{proposal['id']}", headers=H).json()
    assert all(HIDDEN not in w for w in after["warnings"])
    assert HIDDEN not in caplog.text


def test_r2_an_unchanged_proposal_is_still_accepted(setup: tuple[TestClient, HidingRepository]) -> None:
    client, _repo = setup
    proposal = _propose(client)
    response = _accept(client, proposal)
    assert response.status_code == 200, response.text
    assert response.json()["status"] in ("applied", "partially_applied")
