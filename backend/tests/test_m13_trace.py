"""M13-A6: the redacted workflow trace — per step: state, duration, the NAMES of the read-only tools it used, counts;
never a question, a prompt, a document text, a quote, a secret or the id of a hidden document; a cancel is logged with
codes and counts only. Synthetic M13 corpus, mock, flag on."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.models import AskRequest
from app.evaluation.m13_doubles import RestrictedTagRepository
from app.orchestration.skills import READ_ONLY_TOOLS, runtime_skill
from app.orchestration.specialists import StepOutput

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "fixtures" / "m13" / "knowledge"
H = {"X-SKH-Client": "test"}
HIDDEN = ("PRIVATE-SYS-999", "Закрытая система контура M13", "hidden_field_alpha", "M13-HIDDEN-MARKER-7731")


@pytest.fixture
def m13_client(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "m13-kb"
    shutil.copytree(CORPUS, kb)
    client = client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = RestrictedTagRepository(container.knowledge._repository)
    return client


def _ask(client: TestClient, skill: str, question: str) -> dict[str, Any]:
    response = client.post("/api/assistant/ask", json={"question": question, "skill_id": skill}, headers=H)
    assert response.status_code == 200, response.text
    return dict(response.json())


def test_m13_trace_names_the_read_only_tools_of_each_step(m13_client: TestClient) -> None:
    """A6-05: each step says which tools it used (names only, within the skill's allowlist), in the result and the
    trace alike; the totals add up."""
    body = _ask(m13_client, "gap_audit", "Каких правил не хватает для payload_text?")
    workflow = body["workflow"]
    allowed = set(runtime_skill("gap_audit").allowed_tools)
    research = next(s for s in workflow["steps"] if s["task"] == "research")
    assert research["tools"] and set(research["tools"]) <= allowed <= READ_ONLY_TOOLS
    trace_steps = {s["code"]: s for s in workflow["trace"]["steps"]}
    assert trace_steps[research["id"]]["tools"] == research["tools"]
    assert sum(s["tool_calls"] for s in workflow["steps"]) == workflow["trace"]["tool_calls"]


def test_m13_trace_and_logs_hold_no_raw_text_or_hidden_identifiers(
    m13_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """A6-05 / A6-06: the reader names a hidden document and pastes a secret — the trace and the log lines carry
    ids, codes, counts and durations only: no question, no quote, no document text, no secret, no hidden id."""
    secret = "Pa55-FAKE-M13-A6Z"
    question = f"Каких сведений не хватает в SYN-SYS-001 и PRIVATE-SYS-999? Ключ {secret}"
    with caplog.at_level(logging.DEBUG):
        body = _ask(m13_client, "gap_audit", question)
    trace = json.dumps(body["workflow"]["trace"], ensure_ascii=False)
    quotes = [e["quote"] for e in body["workflow"]["evidence"] if e.get("quote")]
    assert quotes  # the answer did quote documents — none of it may reach the trace
    for text in (secret, "Каких сведений", *HIDDEN, *(q[:40] for q in quotes)):
        assert text not in trace, text
        assert text not in caplog.text, text
    assert body["workflow"]["trace"]["tokens"] == "not_reported"


def test_m13_cancel_is_logged_with_codes_only(
    m13_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """A6-04: a cancelled workflow leaves one log line — skill, operation, elapsed time, counts — and no question."""
    container: Any = m13_client.app.state.container  # type: ignore[attr-defined]

    async def slow(ctx: Any, step: Any) -> StepOutput:
        await asyncio.sleep(3)
        return StepOutput()

    container.orchestrator.specialists = {**container.orchestrator.specialists, "research": slow}
    question = "Сравни частоту SYN-DATASET, секрет Pa55-FAKE-M13-CXL."

    async def run() -> None:
        user = container.demo_user()
        plan = await container.skills.plan(user, AskRequest(question=question, skill_id="research_compare"))
        stream = container.skills.run_stream(user, plan)
        async with contextlib.aclosing(stream):
            async for event in stream:
                if event["type"] == "step_started":
                    task = asyncio.ensure_future(stream.__anext__())
                    await asyncio.sleep(0.05)
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                        await task
                    break

    with caplog.at_level(logging.INFO, logger="skh"):
        asyncio.run(run())
    cancelled = [r.getMessage() for r in caplog.records if "workflow cancelled" in r.getMessage()]
    assert len(cancelled) == 1, caplog.text
    assert "skill=research_compare" in cancelled[0] and "op=wf-" in cancelled[0]
    assert "Сравни" not in caplog.text and "Pa55-FAKE-M13-CXL" not in caplog.text


def test_m13_completed_stream_is_not_logged_as_cancelled(
    m13_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """A6-04: only a real cancel is logged as one — a stream read to its final answer logs «workflow done»."""
    with (
        caplog.at_level(logging.INFO, logger="skh"),
        m13_client.stream(
            "POST",
            "/api/assistant/ask/stream",
            json={"question": "Сравни частоту SYN-DATASET.", "skill_id": "research_compare"},
            headers=H,
        ) as response,
    ):
        events = [json.loads(line) for line in response.iter_lines() if line.strip()]
    assert events[-1]["type"] == "final"
    assert "workflow done" in caplog.text and "workflow cancelled" not in caplog.text
