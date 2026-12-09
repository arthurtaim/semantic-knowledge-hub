"""M13.1 R2 / DEF-M13-006: one monotonic deadline for the whole M13 workflow.

The budget starts BEFORE the reader's snapshot is taken and covers planning, model calls, tools, specialist steps,
the re-check snapshot, evidence validation and synthesis. Useful work ends at `deadline − reserve`; the reserve is for
validation and the assembly of the answer. A delay injected at any of these points (a controlled `asyncio.sleep` in a
test double — never a random one) cannot push the answer beyond the wall budget plus the stated technical margin, and
when the re-check of the sources does not fit, no quote is presented as verified.
"""

from __future__ import annotations

import asyncio
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.orchestration.limits import Budget, WorkflowLimits, finalize_reserve

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "fixtures" / "m13" / "knowledge"
H = {"X-SKH-Client": "test"}
WALL = 2.0
# HTTP round trip of the test client + building the JSON answer: the technical overhead outside the workflow budget
TECH_MARGIN = 0.75
QUESTION = "Процитируй точную частоту из SYN-INT-001."


@pytest.fixture
def m13(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "kb"
    shutil.copytree(CORPUS, kb)
    return client_factory(
        local_knowledge_dir=kb, m13_orchestration_enabled=True, m13_orchestration_wall_seconds=WALL
    )


def _container(client: TestClient) -> Any:
    return client.app.state.container  # type: ignore[attr-defined]


def _timed_ask(
    client: TestClient, skill: str = "research_compare", question: str = QUESTION
) -> tuple[dict[str, Any], float]:
    started = time.monotonic()
    response = client.post("/api/assistant/ask", json={"question": question, "skill_id": skill}, headers=H)
    elapsed = time.monotonic() - started
    assert response.status_code == 200, response.text
    return dict(response.json()), elapsed


def _slow_snapshots(client: TestClient, delays: list[float]) -> list[float]:
    """The n-th snapshot of the request waits `delays[n]` seconds (then the real one is taken)."""
    knowledge = _container(client).knowledge
    original = knowledge.snapshot
    calls: list[float] = []

    async def slow(user: Any) -> Any:
        delay = delays[len(calls)] if len(calls) < len(delays) else 0.0
        calls.append(delay)
        if delay:
            await asyncio.sleep(delay)
        return await original(user)

    knowledge.snapshot = slow
    return calls


def _slow_tools(client: TestClient, delay: float) -> None:
    executor = _container(client).orchestrator._executor
    original = executor.execute

    async def slow(*args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(delay)
        return await original(*args, **kwargs)

    executor.execute = slow


def _assert_in_time(body: dict[str, Any], elapsed: float) -> None:
    assert elapsed <= WALL + TECH_MARGIN, f"answer after {elapsed:.2f} s, budget {WALL} s + {TECH_MARGIN} s"
    assert body["workflow"]["trace"]["duration_ms"] <= WALL * 1000 + 100


def _assert_nothing_unverified(body: dict[str, Any]) -> None:
    """Every quote shown as evidence passed the re-check against the reader's current snapshot."""
    workflow = body["workflow"]
    if workflow["state"] == "budget_exhausted":
        assert all(e["kind"] != "verified_fact" or e.get("revision") for e in workflow["evidence"])


# --- the budget object --------------------------------------------------------------------------------------------------
def test_r2_the_budget_can_start_before_the_workflow() -> None:
    now = {"t": 100.0}
    limits = WorkflowLimits(wall_seconds=45.0)
    budget = Budget(limits, lambda: now["t"], started_at=90.0)  # the snapshot took 10 s before the workflow
    reserve = finalize_reserve(45.0)
    assert 0 < reserve <= 45.0 * 0.1
    assert budget.hard_remaining() == pytest.approx(35.0)
    assert budget.remaining() == pytest.approx(35.0 - reserve)  # useful work ends before the reserve
    assert budget.elapsed_ms() == 10_000
    now["t"] = 135.0 - reserve
    assert budget.remaining() == 0.0 and not budget.take_model_call() and not budget.take_call()
    assert budget.hard_remaining() == pytest.approx(reserve)


# --- delays at every stage ------------------------------------------------------------------------------------------------
def test_r2_a_slow_snapshot_is_counted_in_the_budget(m13: TestClient) -> None:
    calls = _slow_snapshots(m13, [1.2])
    _slow_tools(m13, 0.6)
    body, elapsed = _timed_ask(m13)
    assert calls and calls[0] == 1.2
    _assert_in_time(body, elapsed)
    assert body["workflow"]["trace"]["duration_ms"] >= 1200  # the plan snapshot is inside the budget
    _assert_nothing_unverified(body)


def test_r2_slow_tools_end_at_the_work_deadline(m13: TestClient) -> None:
    _slow_tools(m13, 5.0)
    body, elapsed = _timed_ask(m13)
    _assert_in_time(body, elapsed)
    assert body["workflow"]["state"] in ("budget_exhausted", "partial")


def test_r2_a_slow_recheck_snapshot_never_presents_unchecked_quotes(m13: TestClient) -> None:
    """The re-check snapshot after the steps does not come back in time: the answer is not delayed, and the quotes
    that could not be re-checked are not shown as evidence."""
    _slow_snapshots(m13, [0.0, 10.0])
    body, elapsed = _timed_ask(m13)
    _assert_in_time(body, elapsed)
    workflow = body["workflow"]
    assert workflow["state"] == "budget_exhausted"
    assert workflow["evidence"] == []
    assert body["citations"] == []
    assert any("не успели пройти повторную проверку" in w for w in body["warnings"]), body["warnings"]


def test_r2_a_slow_planning_call_is_bounded(m13: TestClient) -> None:
    provider = _container(m13).ai

    async def plan_workflow(request: Any, *, max_chars: int) -> str:
        await asyncio.sleep(10)
        return "{}"

    provider.supports_workflow_planning = True
    provider.plan_workflow = plan_workflow
    body, elapsed = _timed_ask(m13)
    _assert_in_time(body, elapsed)


def test_r2_a_slow_synthesis_is_bounded(m13: TestClient) -> None:
    assistant = _container(m13).assistant
    original = assistant.ask

    async def slow(*args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(10)
        return await original(*args, **kwargs)

    assistant.ask = slow
    body, elapsed = _timed_ask(m13)
    _assert_in_time(body, elapsed)
    _assert_nothing_unverified(body)


def test_r2_a_slow_key_reservation_is_bounded_and_leaves_no_reservation(m13: TestClient) -> None:
    keys = _container(m13).orchestrator._services["proposal_keys"]
    original = keys.reserve

    def slow(*args: Any, **kwargs: Any) -> Any:
        time.sleep(WALL + 0.5)  # a locked database: the worker thread is stuck past the deadline
        return original(*args, **kwargs)

    keys.reserve = slow
    body, elapsed = _timed_ask(
        m13, "coauthor_outline", "Предложи план интеграционного документа по SYN-INT-001."
    )
    _assert_in_time(body, elapsed)
    assert body["proposal"] is None
    keys.drain(10)
    keys.reserve = original
    import sqlite3

    with sqlite3.connect(_container(m13).settings.app_state_file) as conn:
        pending = conn.execute("SELECT COUNT(*) FROM m13_proposal_keys WHERE proposal_id = ''").fetchone()[0]
    assert pending == 0  # the reservation made after the cancel was released once the thread finished
    again, _ = _timed_ask(m13, "coauthor_outline", "Предложи план интеграционного документа по SYN-INT-001.")
    assert again["proposal"] is not None  # not blocked


def test_r2_a_slow_binding_does_not_delay_the_answer(m13: TestClient) -> None:
    keys = _container(m13).orchestrator._services["proposal_keys"]
    original = keys.bind

    def slow(*args: Any, **kwargs: Any) -> Any:
        time.sleep(WALL + 0.5)
        return original(*args, **kwargs)

    keys.bind = slow
    body, elapsed = _timed_ask(
        m13, "coauthor_outline", "Предложи план интеграционного документа по SYN-INT-001."
    )
    _assert_in_time(body, elapsed)
    assert body["proposal"] is not None
    keys.drain(10)
    keys.bind = original
