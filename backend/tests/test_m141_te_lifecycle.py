"""M14.1 independent test pass — lifecycle of proposals and knowledge (T35, T48, T53).

Deterministic level: the mock provider, the PRE-05 revoking repository, a SQLite lock held by a second connection,
and a file changed on disk plus an explicit sync (the review → merge → sync gate seen from the answer). Every guard has
a negative control: an in-test monkeypatch that removes it and is seen to fail."""

from __future__ import annotations

import shutil
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.orchestration import engine as engine_module
from app.orchestration.specialists import coauthor as coauthor_module
from app.services import ai_workflows
from app.services.ai_workflows import AiProposal, AiWorkflowService, Evidence, ProposalItem, withheld_view
from tests.support import m141_te as te
from tests.test_m14_pre05_more_surfaces import (  # noqa: F401 — `env`, `kb` are fixtures
    HIDDEN,
    VISIBLE,
    env,
    kb,
    m13_leaks,
)
from tests.test_m131_r1_idempotency import CORPUS as M13_CORPUS
from tests.test_m131_r1_idempotency import QUESTION as COAUTHOR_QUESTION
from tests.test_m141_te_graph_answers import _integration, _sys

H = {"X-SKH-Client": "test"}


# --- T35: every kind of dependency of a stored proposal withholds it on its own (PD1–PD3), the filter oracle (PD4) ---------
def _visible_proposal(client: TestClient) -> dict[str, Any]:
    made = client.post(
        "/api/ai/proposals", json={"kind": "suggest_metadata", "document_id": VISIBLE}, headers=H
    )
    assert made.status_code in (200, 201), made.text
    return dict(made.json())


def _depending_only_through(field: str, stored: AiProposal) -> AiProposal:
    """The stored proposal rewritten so that HIDDEN is named by exactly ONE field, with no generation inputs recorded
    (a proposal saved before M14.1 has none) — the other dependency kinds must withhold it by themselves."""
    proposal = stored.model_copy(deep=True)
    proposal.base.read_documents = []
    proposal.base.evidence_revisions = {}
    if field == "item_target":  # PD1
        proposal.items.append(
            ProposalItem(
                id="te-link", kind="link", target_id=HIDDEN, proposed=HIDDEN, reason="Связанный документ"
            )
        )
    elif field == "item_evidence":  # PD2
        proposal.items.append(
            ProposalItem(
                id="te-note",
                kind="note",
                reason="Цитата из источника",
                evidence=[Evidence(document_id=HIDDEN, revision="r1", quote="Цитата закрытого документа.")],
                applicable=False,
            )
        )
    elif field == "base_document":  # PD3
        proposal.base.document_id, proposal.base.draft_id = HIDDEN, None
    return proposal


DEPENDENCY_FIELDS = ["item_target", "item_evidence", "base_document"]


def _store_and_read(
    world: tuple[TestClient, Any], field: str
) -> tuple[dict[str, Any], dict[str, Any], list[Any]]:
    client, repo = world
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    service: AiWorkflowService = container.ai_workflows
    user = container.demo_user()
    made = _visible_proposal(client)
    stored = service.get(user, made["id"])
    crafted = _depending_only_through(field, stored)
    service._store.save(user.user_id, crafted)
    before = client.get(f"/api/ai/proposals/{made['id']}", headers=H).json()
    repo.hidden.add(HIDDEN)
    after = client.get(f"/api/ai/proposals/{made['id']}", headers=H).json()
    listed = client.get("/api/ai/proposals", headers=H).json()
    return before, after, listed


@pytest.mark.parametrize("field", DEPENDENCY_FIELDS)
def test_t35_each_dependency_alone_withholds_a_stored_proposal(
    world: tuple[TestClient, Any], field: str
) -> None:
    """T35 (PD1 item target, PD2 item evidence, PD3 base document): a proposal that names the revoked document through
    only one of these fields — no generation inputs recorded — is withheld on GET and in the list, and names nothing."""
    before, after, listed = _store_and_read(world, field)
    assert before["withheld"] is False and HIDDEN in te.text_of(before)
    assert after["withheld"] is True and not m13_leaks(after), after
    assert not m13_leaks(listed)


@pytest.mark.parametrize("field", DEPENDENCY_FIELDS)
def test_t35_mutation_control_dependencies_blind_to_one_field_leak_it(
    world: tuple[TestClient, Any], field: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: `proposal_dependencies` without the one field under test (the PD1/PD2/PD3 mutants) — the revoked
    document is served in the proposal."""
    real = ai_workflows.proposal_dependencies

    def blind(proposal: AiProposal) -> set[str]:
        return real(_without(field, proposal))

    monkeypatch.setattr(ai_workflows, "proposal_dependencies", blind)
    _before, after, _listed = _store_and_read(world, field)
    assert after["withheld"] is False and m13_leaks(after)


def _without(field: str, proposal: AiProposal) -> AiProposal:
    copy = proposal.model_copy(deep=True)
    if field == "item_target":
        for item in copy.items:
            item.target_id = None
            item.proposed = None if item.kind == "link" else item.proposed
    elif field == "item_evidence":
        for item in copy.items:
            item.evidence = []
    elif field == "base_document":
        copy.base.document_id = None
    return copy


@pytest.fixture
def world(request: pytest.FixtureRequest) -> tuple[TestClient, Any]:
    return request.getfixturevalue("env")  # type: ignore[no-any-return]


def _filter_by_hidden(world: tuple[TestClient, Any]) -> tuple[list[Any], list[Any]]:
    client, repo = world
    made = client.post(
        "/api/ai/proposals", json={"kind": "suggest_metadata", "document_id": HIDDEN}, headers=H
    )
    assert made.status_code in (200, 201), made.text
    before = client.get("/api/ai/proposals", params={"document_id": HIDDEN}, headers=H).json()
    repo.hidden.add(HIDDEN)
    after = client.get("/api/ai/proposals", params={"document_id": HIDDEN}, headers=H).json()
    return before, after


def test_t35_a_filter_by_a_revoked_document_answers_nothing(world: tuple[TestClient, Any]) -> None:
    """T35 (PD4): the list filtered by a document is non-empty while the reader sees it, and EMPTY once it is revoked —
    not a list of withheld stubs that would tell the reader proposals about that document exist."""
    before, after = _filter_by_hidden(world)
    assert len(before) == 1 and before[0]["withheld"] is False
    assert after == []


def test_t35_mutation_control_a_filter_without_the_oracle_check_lists_withheld_stubs(
    world: tuple[TestClient, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_oracle(
        self: Any, user: Any, draft_id: str | None, document_id: str | None
    ) -> list[AiProposal]:
        snapshot = await self._knowledge.snapshot(user)
        items = self._store.find(user.user_id, draft_id, document_id)
        return [withheld_view(p) if await self._hidden(user, p, snapshot) else p for p in items]

    monkeypatch.setattr(AiWorkflowService, "list_proposals", no_oracle)
    _before, after = _filter_by_hidden(world)
    assert after != []


# --- T48: the M13/M14 write (the coauthor's draft proposal) while app state is locked -------------------------------------------
@pytest.fixture
def coauthor(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb_root = tmp_path / "m13-kb"
    shutil.copytree(M13_CORPUS, kb_root)
    return client_factory(local_knowledge_dir=kb_root, **te.M14_FLAGS)


def _state_db(c: TestClient) -> str:
    store = c.app.state.container.ai_workflows._store  # type: ignore[attr-defined]
    return str(store._conn.execute("PRAGMA database_list").fetchone()[2])


@contextmanager
def _write_lock(path: str) -> Iterator[None]:
    """Another connection holding the write lock of app state (a backup, a long writer)."""
    other = sqlite3.connect(path, isolation_level=None, timeout=0)
    other.execute("BEGIN IMMEDIATE")
    try:
        yield
    finally:
        other.execute("ROLLBACK")
        other.close()


def _proposals(c: TestClient) -> list[tuple[str, str]]:
    store = c.app.state.container.ai_workflows._store  # type: ignore[attr-defined]
    return [(r[0], r[1]) for r in store._conn.execute("SELECT id, status FROM ai_proposals ORDER BY id")]


def _coauthor_ask(c: TestClient) -> Any:
    quiet = TestClient(c.app, base_url="http://localhost", headers=H, raise_server_exceptions=False)
    return quiet.post(
        "/api/assistant/ask", json={"question": COAUTHOR_QUESTION, "skill_id": "coauthor_outline"}
    )


def _proposal_of(response: Any) -> str | None:
    body = response.json()
    proposal = body.get("proposal") or (body.get("workflow") or {}).get("proposal")
    return proposal["id"] if proposal else None


def test_t48_a_locked_state_writes_nothing_and_the_retries_make_exactly_one_proposal(
    coauthor: TestClient,
) -> None:
    """T48: while another connection holds the write lock of app state, the coauthor request writes no proposal; after
    the lock is gone two retries of the same request give ONE open proposal (the second reuses the first)."""
    with _write_lock(_state_db(coauthor)):
        _coauthor_ask(coauthor)
    assert _proposals(coauthor) == []
    first, again = _coauthor_ask(coauthor), _coauthor_ask(coauthor)
    assert first.status_code == again.status_code == 200, (first.text, again.text)
    assert _proposal_of(first) is not None and _proposal_of(first) == _proposal_of(again)
    assert _proposals(coauthor) == [(_proposal_of(first), "suggested")]


def test_t48_mutation_control_a_key_not_derived_from_the_request_duplicates_the_proposal(
    coauthor: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = coauthor_module.request_key
    monkeypatch.setattr(coauthor_module, "request_key", lambda **kw: real(**kw) + uuid.uuid4().hex[:6])
    _coauthor_ask(coauthor), _coauthor_ask(coauthor)
    assert len(_proposals(coauthor)) == 2


@pytest.mark.xfail(
    strict=True,
    reason="T48: a coauthor request under a held app-state write lock answers 500 internal_error, not the retryable "
    "503 storage_busy — the sqlite3 lock error is raised inside the orchestrator's TaskGroup and reaches the app as an "
    "ExceptionGroup, which the storage_busy handler does not map",
)
def test_t48_a_locked_state_is_a_neutral_retryable_answer(coauthor: TestClient) -> None:
    with _write_lock(_state_db(coauthor)):
        refused = _coauthor_ask(coauthor)
    assert refused.status_code == 503, refused.text
    assert refused.json()["code"] == "storage_busy" and refused.json()["details"] == {"retryable": True}


# --- T53: an M14 answer before and after the review → merge → sync of a declaration ---------------------------------------------
QUESTION = "Куда Ядро расчётов передаёт данные?"


def _lifecycle_world(root: Path, status: str) -> Path:
    return te.world(
        root,
        {
            "TEM-SRC-001": _sys("TEM-SRC-001", "SYS-TEM-CORE", "Ядро расчётов", ("Ядро",)),
            "TEM-SRC-002": _sys("TEM-SRC-002", "SYS-TEM-PAY", "Шлюз платежей"),
            "TEM-INT-001": _integration(
                "TEM-INT-001",
                "INT-TEM-CORE-PAY",
                "Ядро в шлюз платежей",
                [("reads_from", "SYS-TEM-CORE"), ("writes_to", "SYS-TEM-PAY")],
                status=status,
            ),
        },
    )


def _declared_by(body: dict[str, Any], document_id: str) -> list[dict[str, Any]]:
    return [link for link in body["workflow"]["links"] if document_id in (link.get("declared_in") or [])]


def _before_and_after(
    client_factory: Callable[..., TestClient], root: Path
) -> tuple[dict[str, Any], dict[str, Any], str]:
    kb_root = _lifecycle_world(root, "draft")
    c = te.client(client_factory, kb_root)
    before = te.ask(c, QUESTION)
    path = kb_root / "TEM-INT-001.md"
    path.write_text(
        path.read_text(encoding="utf-8").replace("status: draft", "status: approved"), encoding="utf-8"
    )
    synced = c.post("/api/index/sync", headers=H)
    assert synced.status_code == 200, synced.text
    after = te.ask(c, QUESTION)
    revision = c.get("/api/documents/TEM-INT-001", headers=H).json()["revision"]
    return before, after, revision


def test_t53_a_draft_declaration_is_no_link_until_approved_and_synced(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """T53: a relation declared only in a DRAFT is not a link of the answer (not verified, not a flow); once the same
    file is approved (merge) and synced, the same question shows it as verified, declared at the new revision."""
    before, after, revision = _before_and_after(client_factory, tmp_path / "kb")
    assert _declared_by(before, "TEM-INT-001") == [] and before["workflow"]["derived_flows"] == []
    links = _declared_by(after, "TEM-INT-001")
    assert links and all(
        link["eligibility"] == "verified" and link["revisions"] == [revision] for link in links
    )
    assert after["workflow"]["derived_flows"]


def test_t53_mutation_control_drafts_treated_as_approved_show_the_link_before_the_merge(
    client_factory: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = engine_module.allowed_statuses
    monkeypatch.setattr(
        engine_module, "allowed_statuses", lambda _drafts, deprecated: original(True, deprecated)
    )
    before, _after, _revision = _before_and_after(client_factory, tmp_path / "kb")
    assert _declared_by(before, "TEM-INT-001")
