"""M14.1 mutation campaign (owner's order §15.2–15.3): a stored AI proposal or change draft never re-serves a
document the reader cannot see — survivors PD1–PD5 of the auditor's set (PRE-05 / M14.1 SEC-02).

Invariants:
- a stored proposal is withheld when the reader loses ANY document it names or stands on — the document it is about
  (PD3), a document its items quote (PD2), a document an item targets (PD1) — whatever version of the product saved
  it. Proposals saved before M14.1 have no `base.read_documents` (the generation inputs, SEC-02): for them the named
  documents are the only dependencies, so the test reads such a row (built by the real builder, then saved the way the
  M13.1 store holds it);
- a proposal list filtered by a document the reader cannot see answers exactly what a filter by a document that never
  existed answers — nothing (no existence oracle, PD4);
- a change draft of an existing document is withheld while the reader's snapshot cannot be read (fail closed, PD5).

Synthetic base `fixtures/m13/knowledge`; the hidden document is SYN-NOT-001. Mock provider, no network."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.base import KnowledgeSnapshot, RepositoryUnavailableError
from app.domain.models import UserContext
from app.services.ai_workflows import AiProposal, ProposalRequest
from tests.test_m14_pre05_more_surfaces import RevokingRepository, _update_draft, m13_leaks
from tests.test_m131_r2_hidden_source import CORPUS, HIDDEN

H = {"X-SKH-Client": "test"}


class FlakyRepository(RevokingRepository):
    """The permission-aware double of PRE-05 that can also be unreachable (GitLab down: the snapshot cannot be read)."""

    down = False

    async def snapshot(self, user: UserContext) -> KnowledgeSnapshot:
        if self.down:
            raise RepositoryUnavailableError("knowledge_unavailable", "Источник знаний недоступен.")
        return await super().snapshot(user)


def _install(container: Any) -> FlakyRepository:
    inner = container.knowledge._repository
    repo = FlakyRepository(inner)
    for service in vars(container).values():
        if getattr(service, "_repository", None) is inner:
            service._repository = repo
    return repo


@pytest.fixture
def env(client_factory: Callable[..., TestClient], tmp_path: Path) -> tuple[TestClient, FlakyRepository, Any]:
    root = tmp_path / "pd-kb"
    shutil.copytree(CORPUS, root)
    client = client_factory(local_knowledge_dir=root, work_seed_demo=False)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    return client, _install(container), container


def _propose(client: TestClient, container: Any, request: ProposalRequest) -> AiProposal:
    async def make() -> AiProposal:
        return await container.ai_workflows.propose(container.demo_user(), request)

    proposal: AiProposal = client.portal.call(make)  # type: ignore[union-attr]
    return proposal


def _saved_before_m141(container: Any, proposal: AiProposal) -> AiProposal:
    """The same proposal as the M13.1 store holds it: no generation inputs (`read_documents` is an M14.1 field)."""
    legacy = proposal.model_copy(deep=True)
    legacy.base.read_documents = []
    container.ai_workflows._store.save(container.demo_user().user_id, legacy)
    return legacy


def _read(client: TestClient, proposal_id: str) -> dict[str, Any]:
    response = client.get(f"/api/ai/proposals/{proposal_id}", headers=H)
    assert response.status_code == 200, response.text
    return dict(response.json())


def assert_withheld(body: dict[str, Any]) -> None:
    assert body["withheld"] is True, body
    assert body["items"] == [] and body["summary"] == ""
    assert not m13_leaks(body), body


# --- PD3: the document the proposal is about ------------------------------------------------------------------------
def test_a_stored_proposal_about_a_document_the_reader_lost_is_withheld(
    env: tuple[TestClient, FlakyRepository, Any],
) -> None:
    client, repo, container = env
    proposal = _propose(client, container, ProposalRequest(kind="suggest_metadata", document_id=HIDDEN))
    legacy = _saved_before_m141(container, proposal)
    assert legacy.base.document_id == HIDDEN and m13_leaks(
        _read(client, legacy.id)
    )  # the oracle sees the document
    repo.hidden.add(HIDDEN)
    assert_withheld(_read(client, legacy.id))


# --- PD2: a document the proposal quotes ----------------------------------------------------------------------------
def test_a_stored_proposal_quoting_a_document_the_reader_lost_is_withheld(
    env: tuple[TestClient, FlakyRepository, Any],
) -> None:
    client, repo, container = env
    request = ProposalRequest(kind="explain_relation", document_id="SYN-RUN-001", target_id=HIDDEN)
    legacy = _saved_before_m141(container, _propose(client, container, request))
    # the link SYN-NOT-001 → SYN-RUN-001 is declared by the hidden document: the item quotes it as its evidence
    assert legacy.base.document_id is None
    assert {e.document_id for i in legacy.items for e in i.evidence} == {HIDDEN}
    repo.hidden.add(HIDDEN)
    assert_withheld(_read(client, legacy.id))


# --- PD1: a document an item targets (control: the item also quotes it) --------------------------------------------
def test_a_stored_proposal_whose_item_targets_a_document_the_reader_lost_is_withheld(
    env: tuple[TestClient, FlakyRepository, Any],
) -> None:
    client, repo, container = env
    legacy = _saved_before_m141(
        container,
        _propose(client, container, ProposalRequest(kind="impact_analysis", document_id="SYN-RUN-001")),
    )
    targeted = [i for i in legacy.items if i.target_id == HIDDEN]
    assert targeted, [
        i.target_id for i in legacy.items
    ]  # SYN-NOT-001 links to SYN-RUN-001: a task to check it
    repo.hidden.add(HIDDEN)
    assert_withheld(_read(client, legacy.id))


# --- PD1–PD3, adjacent: both ends an `explain_relation` proposal names ----------------------------------------------
@pytest.mark.parametrize(
    ("source", "lost"),
    [
        ("SYN-RUN-001", "SYN-RUN-001"),  # linked in one step; the link is declared by the target
        ("SYN-CND-001", "SYN-CND-001"),  # no link found: the row depends on nothing
        ("SYN-CND-001", HIDDEN),
    ],
    ids=["linked-source-lost", "unlinked-source-lost", "unlinked-target-lost"],
)
def test_a_stored_relation_explanation_is_withheld_when_the_reader_loses_either_end(
    env: tuple[TestClient, FlakyRepository, Any], source: str, lost: str
) -> None:
    client, repo, container = env
    request = ProposalRequest(kind="explain_relation", document_id=source, target_id=HIDDEN)
    legacy = _saved_before_m141(container, _propose(client, container, request))
    assert (
        lost in _read(client, legacy.id)["summary"]
    )  # the row names the document the reader is about to lose
    repo.hidden.add(lost)
    body = _read(client, legacy.id)
    assert body["withheld"] is True, body["summary"]
    assert lost not in f"{body['summary']} {body.get('graph_link') or ''}"


def test_a_stored_relation_explanation_whose_ends_cannot_be_read_is_withheld(
    env: tuple[TestClient, FlakyRepository, Any],
) -> None:
    """A row saved before M14.1 records its two ends only in the server-built summary and the graph link: when the
    summary is in no known form, the server cannot tell which documents the row names — it is withheld (fail closed),
    even though the reader still sees every document."""
    client, _repo, container = env
    request = ProposalRequest(kind="explain_relation", document_id="SYN-RUN-001", target_id=HIDDEN)
    legacy = _saved_before_m141(container, _propose(client, container, request))
    legacy.summary = f"Связь {HIDDEN} описана иначе."
    container.ai_workflows._store.save(container.demo_user().user_id, legacy)
    assert_withheld(_read(client, legacy.id))


# --- PD4: a filter by a hidden document ---------------------------------------------------------------------------
def test_a_list_filtered_by_a_hidden_document_answers_as_a_filter_by_a_document_that_never_existed(
    env: tuple[TestClient, FlakyRepository, Any],
) -> None:
    client, repo, container = env
    _propose(client, container, ProposalRequest(kind="suggest_metadata", document_id=HIDDEN))
    assert len(client.get("/api/ai/proposals", params={"document_id": HIDDEN}, headers=H).json()) == 1
    repo.hidden.add(HIDDEN)
    hidden = client.get("/api/ai/proposals", params={"document_id": HIDDEN}, headers=H)
    never = client.get("/api/ai/proposals", params={"document_id": "SYN-NONE-404"}, headers=H)
    assert hidden.status_code == never.status_code == 200
    assert hidden.json() == never.json() == []


# --- PD5: the reader's snapshot cannot be read -------------------------------------------------------------------
def test_a_change_draft_is_withheld_while_the_readers_snapshot_cannot_be_read(
    env: tuple[TestClient, FlakyRepository, Any],
) -> None:
    client, repo, _container = env
    draft = _update_draft(client, HIDDEN, "Абзац автора M14.1.")
    listed = client.get("/api/drafts", headers=H).json()
    assert m13_leaks(listed)  # while the source answers, the author's own draft names its document
    repo.down = True
    listed = client.get("/api/drafts", headers=H)
    assert listed.status_code == 200, listed.text
    entry = next(i for i in listed.json()["items"] if i["id"] == draft["id"])
    assert entry["withheld"] is True, entry
    assert not m13_leaks(listed.json()), listed.json()
