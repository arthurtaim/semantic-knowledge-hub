"""M14.1 mutation campaign, area CM: the call meter's own contract (`app/adapters/ai/metering.py`, AUD-03).

The providers of the app make one attempt per logical request and nest a public call only as `answer()` →
`stream_answer()` (an async generator). So the retry count and the failure count of a NESTED public coroutine are not
exercised by any real provider today; the module still promises them («counted, not assumed»). These tests hold the
promise with provider doubles that only report at the boundary, exactly as a real provider does:

* retries — attempts beyond the first inside ONE logical request (two single-attempt requests are no retry);
* failed — logical requests that ENDED with `AIProviderError`: a failure inside a nested public call is counted once,
  for the outer request, and not at all when the outer request recovers.

No network, no sleeps."""

from __future__ import annotations

import asyncio

from app.adapters.ai import metering
from app.adapters.ai.base import AIProviderError
from app.evaluation.assistant_eval import _ModelCalls


class RetryingProvider:
    """A provider that retries a transient failure once: two attempts, one of which reached the endpoint."""

    async def answer(self, question: str) -> str:
        for attempt in (1, 2):
            metering.record_attempt()
            if attempt == 1:
                continue  # connection refused: the endpoint never answered
            metering.record_physical()
            return f"ответ на «{question}»"
        raise AssertionError("unreachable")

    async def rewrite_query(self, question: str) -> str:
        metering.record_attempt()
        metering.record_physical()
        return question


class NestingProvider:
    """A provider whose public coroutine awaits another public coroutine of its own."""

    def __init__(self, *, recover: bool) -> None:
        self._recover = recover

    async def answer(self, question: str) -> str:
        try:
            return await self.lookup(question)
        except AIProviderError:
            if not self._recover:
                raise
            return "ответ без справки"

    async def lookup(self, question: str) -> str:
        metering.record_attempt()
        metering.record_physical()
        raise AIProviderError("ai_upstream_error", "Синтетический отказ модели.")


def _counts(meter: metering.CallMeter) -> dict[str, int]:
    return {
        k: v
        for k, v in meter.as_dict().items()
        if k in ("logical", "attempts", "physical", "retries", "failed")
    }


# --- CM1 -----------------------------------------------------------------------------------------------------------------
def test_a_second_attempt_inside_one_request_is_one_retry() -> None:
    provider = RetryingProvider()
    calls = _ModelCalls(provider)
    asyncio.run(provider.answer("Как часто обновляется SYN-A?"))
    assert _counts(calls.meter) == {"logical": 1, "attempts": 2, "physical": 1, "retries": 1, "failed": 0}


def test_control_two_single_attempt_requests_are_no_retry() -> None:
    provider = RetryingProvider()
    calls = _ModelCalls(provider)
    asyncio.run(provider.rewrite_query("SYN-A"))
    asyncio.run(provider.rewrite_query("SYN-B"))
    assert _counts(calls.meter) == {"logical": 2, "attempts": 2, "physical": 2, "retries": 0, "failed": 0}


# --- CM4 -----------------------------------------------------------------------------------------------------------------
def test_a_failure_inside_a_nested_public_call_is_one_failed_request() -> None:
    provider = NestingProvider(recover=False)
    calls = _ModelCalls(provider)
    try:
        asyncio.run(provider.answer("Как часто обновляется SYN-A?"))
    except AIProviderError:
        pass
    else:
        raise AssertionError("the provider double must fail")
    assert _counts(calls.meter) == {"logical": 1, "attempts": 1, "physical": 1, "retries": 0, "failed": 1}


def test_a_request_that_recovers_from_a_nested_failure_is_not_failed() -> None:
    provider = NestingProvider(recover=True)
    calls = _ModelCalls(provider)
    assert asyncio.run(provider.answer("Как часто обновляется SYN-A?")) == "ответ без справки"
    assert _counts(calls.meter) == {"logical": 1, "attempts": 1, "physical": 1, "retries": 0, "failed": 0}
