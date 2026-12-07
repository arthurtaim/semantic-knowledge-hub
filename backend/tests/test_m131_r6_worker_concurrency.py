"""M13.1 R6.5: the Claude worker at CLAUDE_WORKER_MAX_CONCURRENCY=1 (unchanged) under concurrent requests.

The whole chain runs in the test process: API → provider → worker app (ASGI, one slot) → the MOCK CLI
(tests/support/fake_claude_cli.py, `slow`). No subscription, no network. Checked: one request runs, the others get
`ai_busy` at once (no hidden queue, no retry behind the reader's back); the reader sees a Russian message, never the raw
code; a cancelled request frees the slot; health and an ordinary document stay available while the worker runs; an M13
workflow degrades to a server-built answer that says the model is busy; nothing is stored twice."""

from __future__ import annotations

import asyncio
import functools
import json
import sys
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.container as container_module
from app.adapters.ai.claude_cli import ClaudeCodeCLIProvider
from claude_worker.app import create_worker_app
from claude_worker.runner import WorkerConfig
from tests.conftest import CLIENT_HEADERS

FAKE_CLI = Path(__file__).parent / "support" / "fake_claude_cli.py"
TOKEN = "FAKE-R65-TOKEN-not-real-0123456789"
CLAUDE = {
    "ai_provider": "claude_cli",
    "integration_profile": "integration_mock",
    "claude_cli_worker_url": "http://127.0.0.1:8090",
    "claude_cli_personal_use_ack": True,
}
QUESTION = {"question": "Где хранится каноническая база знаний команды?", "sources": ["team"]}
BUSY_TEXT = "Claude Code уже обрабатывает запрос"


class Stack:
    def __init__(self, client: TestClient, worker: FastAPI) -> None:
        self.client = client
        self.worker = worker
        self.runs = 0
        runner = worker.state.runner
        original = runner.run

        def counting(*args: Any, **kwargs: Any) -> Any:
            self.runs += 1
            return original(*args, **kwargs)

        runner.run = counting

    @property
    def active(self) -> int:
        return int(self.worker.state.runner.active)

    def call[T](self, fn: Callable[[httpx.AsyncClient], Coroutine[Any, Any, T]]) -> T:
        async def run() -> T:
            transport = httpx.ASGITransport(app=self.client.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://localhost", headers=CLIENT_HEADERS, timeout=60
            ) as ac:
                return await fn(ac)

        return self.client.portal.call(run)  # type: ignore[union-attr]


@pytest.fixture
def stack(
    tmp_path: Path, client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> Callable[..., Stack]:
    def factory(sleep: float = 1.5, **overrides: Any) -> Stack:
        run_dir = tmp_path / f"cli-{len(list(tmp_path.iterdir()))}"
        run_dir.mkdir()
        (run_dir / "token").write_text(TOKEN, encoding="utf-8")
        config = WorkerConfig(
            cli_command=(
                sys.executable,
                str(FAKE_CLI),
                "--fake-mode=slow",
                f"--fake-sleep={sleep}",
                f"--fake-record={run_dir / 'record.json'}",
            ),
            token_file=str(run_dir / "token"),
            home_dir=str(run_dir / "home"),
            runs_dir=str(run_dir / "runs"),
            max_concurrency=1,
        )
        worker = create_worker_app(config)
        monkeypatch.setattr(
            container_module,
            "ClaudeCodeCLIProvider",
            functools.partial(ClaudeCodeCLIProvider, transport=httpx.ASGITransport(app=worker)),
        )
        return Stack(client_factory(**{**CLAUDE, **overrides}), worker)

    return factory


async def _stream(ac: httpx.AsyncClient, payload: dict[str, Any] = QUESTION) -> list[dict[str, Any]]:
    response = await ac.post("/api/assistant/ask/stream", json=payload)
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def _reader_facing(value: Any) -> Any:
    """The response without its diagnostic trace (machine codes are fine there; the UI does not render them)."""
    if isinstance(value, dict):
        return {k: _reader_facing(v) for k, v in value.items() if k != "trace"}
    if isinstance(value, list):
        return [_reader_facing(v) for v in value]
    return value


def _last(events: list[dict[str, Any]]) -> dict[str, Any]:
    return events[-1]


def test_one_request_runs_and_the_concurrent_ones_get_ai_busy_at_once(stack: Callable[..., Stack]) -> None:
    s = stack(sleep=1.5)

    async def scenario(ac: httpx.AsyncClient) -> tuple[list[list[dict[str, Any]]], list[float]]:
        first = asyncio.ensure_future(_stream(ac))
        await asyncio.sleep(0.4)  # the first one holds the only slot
        started = time.perf_counter()
        others = await asyncio.gather(_stream(ac), _stream(ac))
        waited = time.perf_counter() - started
        return [await first, *others], [waited]

    (first, *others), (waited,) = s.call(scenario)
    assert _last(first)["type"] == "final"
    for events in others:
        error = _last(events)
        assert error["type"] == "error" and error["code"] == "ai_busy" and error["status"] == 429
        assert BUSY_TEXT in error["message"] and "ai_busy" not in error["message"]
    assert waited < 1.0, f"busy answered after {waited:.2f}s: queued behind the running request"
    assert s.runs == 1  # the busy ones never started the CLI and were not retried
    assert s.active == 0


def test_health_and_an_ordinary_document_stay_available_while_the_worker_runs(
    stack: Callable[..., Stack],
) -> None:
    s = stack(sleep=2.0)

    async def scenario(ac: httpx.AsyncClient) -> tuple[list[float], list[int], bool]:
        running = asyncio.ensure_future(_stream(ac))
        await asyncio.sleep(0.4)
        times: list[float] = []
        codes: list[int] = []
        for path in ("/api/health", "/api/documents/SEM-ARCH-001", "/api/documents?query=архитектура"):
            started = time.perf_counter()
            codes.append((await ac.get(path)).status_code)
            times.append(time.perf_counter() - started)
        still_running = not running.done()
        await running
        return times, codes, still_running

    times, codes, still_running = s.call(scenario)
    assert still_running, "the neighbours must be measured while the worker is busy"
    assert codes == [200, 200, 200]
    assert max(times) < 1.0, times


def test_a_cancelled_request_frees_the_slot_for_the_next_one(stack: Callable[..., Stack]) -> None:
    s = stack(sleep=3.0)

    async def scenario(ac: httpx.AsyncClient) -> tuple[int, list[dict[str, Any]], float]:
        running = asyncio.ensure_future(_stream(ac))
        await asyncio.sleep(0.5)
        held = s.active
        running.cancel()  # the reader's «Отменить» closes the request
        with pytest.raises(asyncio.CancelledError):
            await running
        deadline = time.perf_counter() + 5
        while s.active and time.perf_counter() < deadline:
            await asyncio.sleep(0.05)
        freed = time.perf_counter()
        nxt = await _stream(ac)
        return held, nxt, freed

    held, nxt, _ = s.call(scenario)
    assert held == 1
    assert s.active == 0
    assert _last(nxt)["type"] == "final"  # not ai_busy: the cancelled run let the slot go
    assert s.runs == 2


def test_an_m13_workflow_with_a_busy_model_says_so_and_stores_nothing(stack: Callable[..., Stack]) -> None:
    s = stack(sleep=2.0, m13_orchestration_enabled=True)

    async def scenario(ac: httpx.AsyncClient) -> tuple[dict[str, Any], int, int]:
        before = len((await ac.get("/api/ai/proposals")).json())
        running = asyncio.ensure_future(_stream(ac))
        await asyncio.sleep(0.4)
        response = await ac.post(
            "/api/assistant/ask",
            json={
                "question": "Где хранится каноническая база знаний команды?",
                "skill_id": "research_compare",
            },
        )
        assert response.status_code == 200, response.text
        await running
        after = len((await ac.get("/api/ai/proposals")).json())
        return response.json(), before, after

    body, before, after = s.call(scenario)
    shown = json.dumps(_reader_facing(body), ensure_ascii=False)
    assert "ai_busy" not in shown  # no raw code reaches the reader (the trace keeps it for diagnostics)
    assert "Модель занята другим запросом" in shown, (
        "the reader is told the model is busy, not only «unavailable»"
    )
    assert "Повторите запрос" in shown
    assert body["workflow"]["trace"]["plan_rejected"] == "model_unavailable:ai_busy"
    assert after == before
    assert s.active == 0
