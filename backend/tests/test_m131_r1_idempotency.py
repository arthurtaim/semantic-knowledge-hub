"""M13.1 R1 / DEF-M13-002: the coauthor's draft proposal survives cancellation, crashes and parallel twins.

Every window is driven by a controlled point (a thread gate or an asyncio event), never by a random delay:
- the reservation (`keys.reserve`) runs in a worker thread: the test holds it inside, cancels, then lets it finish;
- the proposal (`AiWorkflowService.propose`) is held before or after its save;
- the binding (`keys.bind`) is held or fails.
Invariants: at most one open proposal per key; a repeat returns the open proposal (or says it is being prepared);
a cancelled attempt never leaves a reservation that blocks the next one; a saved proposal is never lost; nothing is
written to the knowledge base.
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import sqlite3
import threading
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.orchestration import keys as keys_module
from app.orchestration.keys import PENDING, ProposalKeyStore, request_key
from app.orchestration.specialists import StepOutput
from app.orchestration.specialists.coauthor import OPEN_STATES, _open_proposal
from app.services.ai_workflows import AiProposalStore

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "fixtures" / "m13" / "knowledge"
H = {"X-SKH-Client": "test"}
QUESTION = "Предложи план интеграционного документа по SYN-INT-001."
WAIT = 10.0


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "m13-kb"
    shutil.copytree(CORPUS, root)
    return root


@pytest.fixture
def m13(client_factory: Callable[..., TestClient], kb: Path) -> TestClient:
    return client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)


def _tree(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.md")):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()


class Gate:
    """A controlled point inside a worker-thread call: `entered` when the call reached it, `go` to let it continue,
    `done` once the wrapped call returned (or raised)."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.go = threading.Event()
        self.done = threading.Event()

    def wrap(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        def gated(*args: Any, **kwargs: Any) -> Any:
            self.entered.set()
            assert self.go.wait(WAIT), "the gate was never opened"
            try:
                return fn(*args, **kwargs)
            finally:
                self.done.set()

        return gated


class Harness:
    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.container: Any = client.app.state.container  # type: ignore[attr-defined]
        self.user = self.container.demo_user()
        self.workflows = self.container.ai_workflows
        self.keys: Any = self.container.orchestrator._services["proposal_keys"]
        self.key = request_key(
            skill="coauthor_outline", version="1.0", question=QUESTION, documents=[], generation="g"
        )
        self.ctx = SimpleNamespace(user=self.user, question=QUESTION)

    async def attempt(self) -> tuple[Any, StepOutput]:
        out = StepOutput()
        proposal = await _open_proposal(
            self.ctx,
            self.workflows,
            self.keys,
            self.key,
            ["SYN-INT-001"],
            out,  # type: ignore[arg-type]
        )
        return proposal, out

    def run(self, fn: Callable[[], Any]) -> Any:
        return self.client.portal.call(fn)  # type: ignore[union-attr]

    def drain(self) -> None:
        drain = getattr(self.keys, "drain", None)
        if callable(drain):
            drain(WAIT)

    def _listed(self) -> list[Any]:
        async def listed() -> list[Any]:
            return list(await self.workflows.list_proposals(self.user, None, None))

        return self.run(listed)  # type: ignore[no-any-return]

    def open_proposals(self) -> list[Any]:
        return [p for p in self._listed() if p.status in OPEN_STATES]

    def all_proposals(self) -> list[Any]:
        return self._listed()


@pytest.fixture
def h(m13: TestClient) -> Iterator[Harness]:
    harness = Harness(m13)
    yield harness
    harness.drain()


def _creates_one(h: Harness) -> None:
    """After a cancelled attempt the same request is not blocked: it creates exactly one open proposal."""

    async def again() -> tuple[Any, StepOutput]:
        return await h.attempt()

    proposal, out = h.run(again)
    assert proposal is not None, out.notes
    assert not out.partial, out.notes
    assert [p.id for p in h.open_proposals()] == [proposal.id]


async def _cancel(task: asyncio.Task[Any]) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# --- the six cancellation points --------------------------------------------------------------------------------------
def test_r1_cancel_before_the_reservation_reserves_nothing(h: Harness, kb: Path) -> None:
    before = _tree(kb)
    original = h.keys.reserve
    gate = Gate()
    h.keys.reserve = gate.wrap(original)

    async def scenario() -> None:
        task = asyncio.create_task(h.attempt())
        await asyncio.sleep(0)  # the task started but has not reached the worker thread of the reservation
        await _cancel(task)

    h.run(scenario)
    gate.go.set()
    h.keys.reserve = original
    h.drain()
    assert h.all_proposals() == []
    _creates_one(h)
    assert _tree(kb) == before


def test_r1_cancel_during_the_reservation_frees_the_key(h: Harness, kb: Path) -> None:
    """The worker thread finishes the INSERT after the request was cancelled: the reservation it made is released
    once it is done (not before), so the next identical request is not told «уже готовится»."""
    before = _tree(kb)
    original = h.keys.reserve
    gate = Gate()
    h.keys.reserve = gate.wrap(original)

    async def scenario() -> None:
        task = asyncio.create_task(h.attempt())
        assert await asyncio.to_thread(gate.entered.wait, WAIT)
        await _cancel(task)

    h.run(scenario)
    gate.go.set()
    assert gate.done.wait(WAIT)
    h.keys.reserve = original
    h.drain()
    assert h.all_proposals() == []
    _creates_one(h)
    assert _tree(kb) == before


def test_r1_cancel_after_the_reservation_before_the_save_frees_the_key(h: Harness, kb: Path) -> None:
    before = _tree(kb)
    original = h.workflows.propose
    entered = asyncio.Event()

    async def held(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        await asyncio.Event().wait()  # the model is still drafting when the request is cancelled
        return await original(*args, **kwargs)

    h.workflows.propose = held

    async def scenario() -> None:
        task = asyncio.create_task(h.attempt())
        await entered.wait()
        await _cancel(task)

    h.run(scenario)
    h.workflows.propose = original
    h.drain()
    assert h.all_proposals() == []
    _creates_one(h)
    assert _tree(kb) == before


def test_r1_cancel_after_the_save_before_the_binding_keeps_the_saved_proposal(h: Harness, kb: Path) -> None:
    """The proposal is saved, then the request is cancelled before the key is bound: the next identical request
    returns THAT proposal — it is neither lost nor duplicated."""
    before = _tree(kb)
    original = h.workflows.propose
    saved = asyncio.Event()

    async def saved_then_held(*args: Any, **kwargs: Any) -> Any:
        proposal = await original(*args, **kwargs)
        saved.set()
        await asyncio.Event().wait()
        return proposal

    h.workflows.propose = saved_then_held

    async def scenario() -> None:
        task = asyncio.create_task(h.attempt())
        await saved.wait()
        await _cancel(task)

    h.run(scenario)
    h.workflows.propose = original
    h.drain()
    [first] = h.all_proposals()

    async def again() -> tuple[Any, StepOutput]:
        return await h.attempt()

    proposal, out = h.run(again)
    assert proposal is not None and proposal.id == first.id, out.notes
    assert [p.id for p in h.open_proposals()] == [first.id]
    assert _tree(kb) == before


def test_r1_cancel_during_the_binding_keeps_one_proposal(h: Harness, kb: Path) -> None:
    before = _tree(kb)
    original = h.keys.bind
    gate = Gate()
    h.keys.bind = gate.wrap(original)

    async def scenario() -> Any:
        task = asyncio.create_task(h.attempt())
        assert await asyncio.to_thread(gate.entered.wait, WAIT)
        if task.done():  # the binding does not hold the answer back: the proposal is already returned
            return task.result()[0]
        await _cancel(task)
        return None

    h.run(scenario)
    gate.go.set()
    assert gate.done.wait(WAIT)
    h.keys.bind = original
    h.drain()
    [first] = h.all_proposals()

    async def again() -> tuple[Any, StepOutput]:
        return await h.attempt()

    proposal, _out = h.run(again)
    assert proposal is not None and proposal.id == first.id
    assert [p.id for p in h.open_proposals()] == [first.id]
    assert _tree(kb) == before


def test_r1_a_failed_binding_neither_fails_the_answer_nor_blocks_or_duplicates(h: Harness, kb: Path) -> None:
    """An exception between the save and the binding (a locked database): the reader still gets the saved proposal;
    the next identical request gets the same one, not «уже готовится» and not a duplicate."""
    before = _tree(kb)
    original = h.keys.bind

    def locked(*args: Any, **kwargs: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    h.keys.bind = locked

    async def attempt() -> tuple[Any, StepOutput]:
        return await h.attempt()

    proposal, out = h.run(attempt)
    h.drain()
    h.keys.bind = original
    assert proposal is not None, out.notes
    again, out2 = h.run(attempt)
    assert again is not None and again.id == proposal.id, out2.notes
    assert [p.id for p in h.open_proposals()] == [proposal.id]
    assert _tree(kb) == before


def test_r1_a_lost_http_response_is_answered_by_the_same_proposal(m13: TestClient, kb: Path) -> None:
    """After the binding the answer was lost on the way to the client: the client repeats the request and gets the
    proposal that already exists."""
    before = _tree(kb)
    first = m13.post(
        "/api/assistant/ask", json={"question": QUESTION, "skill_id": "coauthor_outline"}, headers=H
    )
    assert first.status_code == 200
    lost_id = first.json()["proposal"]["id"]  # the client never saw this
    again = m13.post(
        "/api/assistant/ask", json={"question": QUESTION, "skill_id": "coauthor_outline"}, headers=H
    )
    assert again.status_code == 200
    assert again.json()["proposal"]["id"] == lost_id
    proposals = m13.get("/api/ai/proposals", headers=H).json()
    assert [p["id"] for p in proposals] == [lost_id]
    assert _tree(kb) == before


# --- parallel twins ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("twins", [20, 50])
def test_r1_parallel_identical_requests_make_one_proposal_and_one_model_call(h: Harness, twins: int) -> None:
    original = h.workflows.propose
    calls = {"n": 0}
    reserved = threading.Semaphore(0)
    release = asyncio.Event()
    real_reserve = h.keys.reserve

    def counting_reserve(*args: Any, **kwargs: Any) -> Any:
        try:
            return real_reserve(*args, **kwargs)
        finally:
            reserved.release()

    async def held(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        await release.wait()
        return await original(*args, **kwargs)

    h.keys.reserve = counting_reserve
    h.workflows.propose = held

    def all_reserved() -> bool:
        return all(reserved.acquire(timeout=WAIT) for _ in range(twins))

    async def burst() -> list[tuple[Any, StepOutput]]:
        tasks = [asyncio.create_task(h.attempt()) for _ in range(twins)]
        assert await asyncio.to_thread(
            all_reserved
        )  # every twin passed the reservation while the first drafts
        release.set()
        return await asyncio.gather(*tasks)

    results = h.run(burst)
    h.keys.reserve = real_reserve
    h.workflows.propose = original
    made = [p for p, _ in results if p is not None]
    waiting = [out for p, out in results if p is None]
    assert calls["n"] == 1
    assert len(made) == 1 and len(waiting) == twins - 1
    assert all(out.partial and any("готовится" in n for n in out.notes) for out in waiting)
    assert [p.id for p in h.open_proposals()] == [made[0].id]

    async def second_wave() -> list[tuple[Any, StepOutput]]:
        return await asyncio.gather(*[h.attempt() for _ in range(twins)])

    again = h.run(second_wave)
    assert {p.id for p, _ in again if p is not None} == {made[0].id}
    assert all(p is not None for p, _ in again)
    assert len(h.all_proposals()) == 1


def test_r1_parallel_http_requests_make_one_proposal(m13: TestClient, kb: Path) -> None:
    before = _tree(kb)
    app = m13.app

    async def burst() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost", headers=H) as ac:
            return await asyncio.gather(
                *[
                    ac.post("/api/assistant/ask", json={"question": QUESTION, "skill_id": "coauthor_outline"})
                    for _ in range(20)
                ]
            )

    responses = m13.portal.call(burst)  # type: ignore[union-attr]
    assert {r.status_code for r in responses} == {200}
    proposals = m13.get("/api/ai/proposals", headers=H).json()
    assert len(proposals) == 1
    seen = {r.json()["proposal"]["id"] for r in responses if r.json().get("proposal")}
    assert seen == {proposals[0]["id"]}
    assert _tree(kb) == before


# --- the key store ----------------------------------------------------------------------------------------------------
def test_r1_a_reservation_is_released_only_by_its_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ProposalKeyStore(tmp_path / "state.sqlite3")
    assert store.reserve("alice", "k", "owner-a") is None
    assert store.reserve("alice", "k", "owner-a") is None  # the owner's own retry keeps it
    assert store.reserve("alice", "k", "owner-b") == PENDING
    real_now = ProposalKeyStore._now
    monkeypatch.setattr(
        ProposalKeyStore, "_now", staticmethod(lambda: real_now() + store.lease + timedelta(seconds=1))
    )
    assert store.reserve("alice", "k", "owner-b") is None  # a's lease expired: b takes it over
    monkeypatch.setattr(ProposalKeyStore, "_now", staticmethod(real_now))
    assert store.release("alice", "k", "owner-a") is False  # a (late) cannot free b's reservation
    assert store.reserve("alice", "k", "owner-c") == PENDING
    assert store.bind("alice", "k", "AIP-1", "owner-a") is False  # nor bind it
    assert store.bind("alice", "k", "AIP-1", "owner-b") is True
    assert store.reserve("alice", "k", "owner-c") == "AIP-1"
    assert store.release("alice", "k", "owner-b") is False  # a bound proposal is never released
    # the bound proposal was closed: a new attempt takes the key over only from THAT proposal (compare-and-set)
    assert store.reserve("alice", "k", "owner-c", replace="AIP-0") == "AIP-1"
    assert store.reserve("alice", "k", "owner-c", replace="AIP-1") is None


def test_r1_the_lease_is_bounded_by_the_workflow_budget(m13: TestClient) -> None:
    """A reservation can never legitimately outlive the workflow that made it (45 s + a bounded margin), so an
    abandoned one blocks a repeat for about a minute at most — not 10 minutes."""
    container: Any = m13.app.state.container  # type: ignore[attr-defined]
    keys: Any = container.orchestrator._services["proposal_keys"]
    wall = container.orchestrator.limits.wall_seconds
    assert timedelta(seconds=wall) < keys.lease <= timedelta(seconds=wall + keys_module.LEASE_MARGIN_SECONDS)
    assert keys.lease < timedelta(minutes=2)


def test_r1_the_database_keeps_at_most_one_open_proposal_per_key(m13: TestClient) -> None:
    """Even two writers that both passed the reservation (a lease taken over while the first still drafted) cannot
    both keep an open proposal: the second insert returns the first."""
    container: Any = m13.app.state.container  # type: ignore[attr-defined]
    store: AiProposalStore = container.ai_workflows._store
    user = container.demo_user()

    async def make() -> Any:
        from app.services.ai_workflows import ProposalRequest

        request = ProposalRequest(kind="draft_from_prompt", prompt=QUESTION, related_ids=["SYN-INT-001"])
        return await container.ai_workflows.propose(user, request, pin_sources=True, request_key="k-1")

    first = m13.portal.call(make)  # type: ignore[union-attr]
    second = m13.portal.call(make)  # type: ignore[union-attr]
    assert second.id == first.id
    assert store.find_open_by_key(user.user_id, "k-1") is not None
    m13.portal.call(container.ai_workflows.reject, user, first.id)  # type: ignore[union-attr]  # closed: the key is free
    assert store.find_open_by_key(user.user_id, "k-1") is None
    third = m13.portal.call(make)  # type: ignore[union-attr]
    assert third.id != first.id
    assert store.find_open_by_key(user.user_id, "k-1").id == third.id  # type: ignore[union-attr]


def test_r1_existing_m13_rows_stay_valid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The schema change is additive: a key table and a proposal table written by M13 (no owner, no request key)
    are read as before — a bound key keeps its proposal, an old reservation expires after the lease."""
    path = tmp_path / "state.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE m13_proposal_keys (actor TEXT NOT NULL, key TEXT NOT NULL, proposal_id TEXT NOT NULL, "
            "updated_at TEXT NOT NULL, PRIMARY KEY (actor, key))"
        )
        now = ProposalKeyStore._now().isoformat()
        conn.execute("INSERT INTO m13_proposal_keys VALUES ('alice', 'bound', 'AIP-OLD', ?)", (now,))
        conn.execute("INSERT INTO m13_proposal_keys VALUES ('alice', 'pending', '', ?)", (now,))
        conn.execute(
            "CREATE TABLE ai_proposals (id TEXT PRIMARY KEY, actor TEXT NOT NULL, kind TEXT NOT NULL, "
            "status TEXT NOT NULL, prompt_hash TEXT, created_at TEXT NOT NULL, decided_at TEXT, "
            "proposal_json TEXT NOT NULL)"
        )
    store = ProposalKeyStore(path)
    AiProposalStore(path).close()
    assert store.reserve("alice", "bound", "me") == "AIP-OLD"
    assert store.reserve("alice", "pending", "me") == PENDING
    real_now = ProposalKeyStore._now
    monkeypatch.setattr(
        ProposalKeyStore, "_now", staticmethod(lambda: real_now() + store.lease + timedelta(seconds=1))
    )
    assert store.reserve("alice", "pending", "me") is None
    with sqlite3.connect(path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(ai_proposals)")}
    assert "request_key" in columns
