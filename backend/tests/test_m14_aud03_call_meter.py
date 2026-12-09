"""AUD-03 (M14, T42, E21): one model request is counted once, at the boundary of the real provider.

The audit of M13.1 found the eval counter counting `answer()` and the `stream_answer()` it iterates: 123 counted vs 82
worker runs. `app/adapters/ai/metering.py` counts logical requests at the outermost public model method and lets the
provider report attempts and physical calls itself. No socket is opened: the worker and the HTTP service are
`httpx.MockTransport` doubles that count what reached them."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.adapters.ai import metering
from app.adapters.ai.base import AIProviderError, AnswerComplete, AnswerDelta, AnswerOptions
from app.adapters.ai.claude_cli import EVIDENCE_MARKER, ClaudeCodeCLIProvider
from app.adapters.ai.mock import MockAIProvider
from app.adapters.ai.openai_compatible import OpenAICompatibleAIProvider
from app.evaluation.assistant_eval import _ModelCalls

QUESTION = "Как часто обновляется SYN-A?"
FINAL = (
    "Ответ по фрагментам.\n" + EVIDENCE_MARKER + '\n{"confidence": "insufficient_evidence", "citations": []}'
)


def _worker(runs: list[str], *, status: int = 200, deltas: int = 0) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        runs.append(f"{request.method} {request.url.path}")
        if status != 200:
            return httpx.Response(status, text="")
        lines = [json.dumps({"type": "delta", "text": f"часть {i} "}) for i in range(deltas)]
        lines.append(json.dumps({"type": "result", "text": FINAL}, ensure_ascii=False))
        return httpx.Response(200, text="\n".join(lines) + "\n")

    return httpx.MockTransport(handle)


def _cli(runs: list[str], **kwargs: Any) -> ClaudeCodeCLIProvider:
    return ClaudeCodeCLIProvider(worker_url="http://127.0.0.1:8090", transport=_worker(runs, **kwargs))


def assert_one_run_counted_once(meter: metering.CallMeter, runs: list[str]) -> None:
    """The invariant under test: one logical request, one attempt, one physical call per worker run."""
    assert [r for r in runs if r.startswith("POST")] == ["POST /v1/run"]
    assert (meter.logical, meter.attempts, meter.physical, meter.retries) == (1, 1, 1, 0)


def test_one_answer_over_the_worker_is_one_logical_one_attempt_one_physical_call() -> None:
    runs: list[str] = []
    provider = _cli(runs)
    calls = _ModelCalls(provider)
    answer = asyncio.run(provider.answer(QUESTION, [], AnswerOptions(terms=[])))
    assert answer.confidence == "insufficient_evidence"
    assert_one_run_counted_once(calls.meter, runs)
    assert calls.count == 1
    # the pre-M14 method saw two public calls for this one run — the AUD-03 defect, kept only for history
    assert calls.meter.legacy == 2
    assert calls.meter.by_method == {"answer": 1}


def test_negative_control_a_meter_without_the_nesting_guard_is_caught(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mutation control: bring the double count back (every public call treated as outermost) — the invariant
    `assert_one_run_counted_once` must fail. Proves the test above detects the AUD-03 defect."""
    real_begin = metering._begin

    def no_guard(meter: metering.CallMeter, name: str) -> tuple[Any, Any]:
        token = metering._OPEN.set(None)
        try:
            return real_begin(meter, name)
        finally:
            metering._OPEN.reset(token)

    monkeypatch.setattr(metering, "_begin", no_guard)
    runs: list[str] = []
    provider = _cli(runs)
    calls = _ModelCalls(provider)
    asyncio.run(provider.answer(QUESTION, [], AnswerOptions(terms=[])))
    assert calls.meter.logical == 2  # the defect is back …
    with pytest.raises(AssertionError):
        assert_one_run_counted_once(calls.meter, runs)  # … and the invariant catches it


def test_a_stream_read_to_the_end_is_one_call_and_status_is_never_a_model_call() -> None:
    runs: list[str] = []
    provider = _cli(runs, deltas=3)
    calls = _ModelCalls(provider)

    async def consume() -> list[Any]:
        events = [e async for e in provider.stream_answer(QUESTION, [], AnswerOptions(terms=[]))]
        await provider.status()
        return events

    events = asyncio.run(consume())
    assert isinstance(events[-1], AnswerComplete) and any(isinstance(e, AnswerDelta) for e in events)
    assert_one_run_counted_once(calls.meter, runs)
    assert "GET /v1/health" in runs  # status() did reach the worker, but it is not a model request
    assert calls.meter.by_method == {"stream_answer": 1}


def test_a_worker_error_is_an_attempt_a_physical_call_and_a_failed_request() -> None:
    runs: list[str] = []
    provider = _cli(runs, status=500)
    calls = _ModelCalls(provider)
    with pytest.raises(AIProviderError):
        asyncio.run(provider.answer(QUESTION, [], AnswerOptions(terms=[])))
    m = calls.meter
    assert (m.logical, m.attempts, m.physical, m.failed, m.cancelled) == (1, 1, 1, 1, 0)


def test_a_misconfigured_worker_is_an_attempt_without_a_physical_call() -> None:
    provider = ClaudeCodeCLIProvider(worker_url="http://worker.example.com:8090")  # not a loopback worker
    calls = _ModelCalls(provider)
    with pytest.raises(AIProviderError):
        asyncio.run(provider.answer(QUESTION, [], AnswerOptions(terms=[])))
    m = calls.meter
    assert (m.logical, m.attempts, m.physical, m.failed) == (1, 1, 0, 1)


def test_a_stream_abandoned_by_its_reader_is_counted_as_cancelled() -> None:
    runs: list[str] = []
    provider = _cli(runs, deltas=5)
    calls = _ModelCalls(provider)

    async def first_delta_only() -> None:
        stream = provider.stream_answer(QUESTION, [], AnswerOptions(terms=[]))
        async for _ in stream:
            break
        await stream.aclose()  # type: ignore[attr-defined]

    asyncio.run(first_delta_only())
    m = calls.meter
    assert (m.logical, m.physical, m.cancelled, m.failed) == (1, 1, 1, 0)


def test_a_cancelled_request_is_counted_as_cancelled() -> None:
    gate = asyncio.Event()

    class Slow(MockAIProvider):
        async def suggest_edit(self, instruction: str, document_markdown: str) -> str:
            await gate.wait()
            return ""

    provider = Slow()
    calls = _ModelCalls(provider)

    async def cancel_it() -> None:
        task = asyncio.create_task(provider.suggest_edit("x", "y"))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_it())
    assert (calls.meter.logical, calls.meter.cancelled) == (1, 1)


def test_derived_generation_is_counted_separately() -> None:
    provider = MockAIProvider()
    calls = _ModelCalls(provider)

    async def both() -> None:
        await provider.answer(QUESTION, [], AnswerOptions(terms=[]))
        with metering.purpose("derived"):
            await provider.answer(QUESTION, [], AnswerOptions(terms=[]))

    asyncio.run(both())
    assert (calls.meter.logical, calls.meter.derived, calls.meter.physical) == (
        2,
        1,
        0,
    )  # the mock has no boundary


def test_concurrent_requests_count_into_their_own_meters() -> None:
    runs_a: list[str] = []
    runs_b: list[str] = []
    provider_a, provider_b = _cli(runs_a), _cli(runs_b)
    calls_a, calls_b = _ModelCalls(provider_a), _ModelCalls(provider_b)

    async def together() -> None:
        await asyncio.gather(
            provider_a.answer(QUESTION, [], AnswerOptions(terms=[])),
            provider_b.answer(QUESTION, [], AnswerOptions(terms=[])),
            provider_b.answer(QUESTION, [], AnswerOptions(terms=[])),
        )

    asyncio.run(together())
    assert (calls_a.meter.logical, calls_a.meter.physical) == (1, 1)
    assert (calls_b.meter.logical, calls_b.meter.physical) == (2, 2)


def _chat(handler: Callable[[httpx.Request], httpx.Response]) -> OpenAICompatibleAIProvider:
    return OpenAICompatibleAIProvider(
        base_url="https://llm.internal.example/v1",
        model="internal-model",
        api_key=SecretStr("sk-test-secret-key"),
        timeout_seconds=5,
        allowed_hosts=["llm.internal.example"],
        transport=httpx.MockTransport(handler),
    )


def test_the_internal_http_provider_reports_its_physical_calls_too() -> None:
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        content = json.dumps(
            {"answer": "Нет данных.", "confidence": "insufficient_evidence", "citations": []}
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    provider = _chat(handle)
    calls = _ModelCalls(provider)
    asyncio.run(provider.answer(QUESTION, [], AnswerOptions(terms=[])))
    assert len(seen) == 1
    assert (calls.meter.logical, calls.meter.attempts, calls.meter.physical) == (1, 1, 1)


def test_without_an_active_meter_the_provider_boundary_is_a_no_op() -> None:
    runs: list[str] = []
    answer = asyncio.run(_cli(runs).answer(QUESTION, [], AnswerOptions(terms=[])))
    assert answer.confidence == "insufficient_evidence" and runs == ["POST /v1/run"]
