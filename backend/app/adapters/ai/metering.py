"""Provider-neutral accounting of model calls (AUD-03, M14).

Before M14 the evaluation harness counted every call of a provider's public coroutine. `ClaudeCodeCLIProvider.answer()`
iterates its own `stream_answer()`, so one worker run was counted twice (audit M13.1: 123 counted vs 82 runs). The
meter separates what was mixed:

- logical  — model requests of the application: the OUTERMOST public model method only (a nested public call made
             by the provider itself is part of the same request);
- attempts — tries of a logical request at the provider boundary (configuration and connection failures included);
- physical — calls that reached the model endpoint (the worker or the HTTP service answered with a status);
- retries  — attempts beyond the first inside one logical request (the app has none today; counted, not assumed);
- cancelled / failed — logical requests that ended by cancellation (or an abandoned stream) / by `AIProviderError`;
- derived  — logical requests made for derived-knowledge generation (`purpose("derived")`, Semantic Memory).

Providers report `record_attempt()` / `record_physical()` at their real boundary; without an active meter both are
no-ops, so production behaviour does not change. `status()` is not a model request and is never counted.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
from collections.abc import AsyncGenerator, Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from app.adapters.ai.base import AIProviderError

NON_MODEL_METHODS = frozenset({"status"})


@dataclass
class CallMeter:
    logical: int = 0
    attempts: int = 0
    physical: int = 0
    retries: int = 0
    cancelled: int = 0
    failed: int = 0
    derived: int = 0
    # the pre-M14 method (every public coroutine call, nested ones and status() included) — only for comparing
    # with historical reports; never a cost figure
    legacy: int = 0
    by_method: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "logical": self.logical,
            "attempts": self.attempts,
            "physical": self.physical,
            "retries": self.retries,
            "cancelled": self.cancelled,
            "failed": self.failed,
            "derived": self.derived,
            "legacy": self.legacy,
            "by_method": dict(sorted(self.by_method.items())),
        }


@dataclass
class _Open:
    meter: CallMeter
    attempts: int = 0


_OPEN: ContextVar[_Open | None] = ContextVar("skh_model_call_open", default=None)
_PURPOSE: ContextVar[str] = ContextVar("skh_model_call_purpose", default="answer")


@contextlib.contextmanager
def purpose(name: str) -> Iterator[None]:
    """Marks the model requests made inside the block (e.g. `derived` for Semantic Memory generation)."""
    token = _PURPOSE.set(name)
    try:
        yield
    finally:
        _PURPOSE.reset(token)


def record_attempt() -> None:
    """Called by a provider right before it tries to reach the model endpoint."""
    current = _OPEN.get()
    if current is None:
        return
    current.meter.attempts += 1
    current.attempts += 1
    if current.attempts > 1:
        current.meter.retries += 1


def record_physical() -> None:
    """Called by a provider when the model endpoint answered (any HTTP status): one physical call."""
    current = _OPEN.get()
    if current is not None:
        current.meter.physical += 1


def _begin(meter: CallMeter, name: str) -> tuple[_Open | None, Any]:
    meter.legacy += 1
    if name in NON_MODEL_METHODS or _OPEN.get() is not None:
        return None, None  # not a model request, or nested inside one: part of the outer logical request
    meter.logical += 1
    meter.by_method[name] = meter.by_method.get(name, 0) + 1
    if _PURPOSE.get() == "derived":
        meter.derived += 1
    opened = _Open(meter)
    return opened, _OPEN.set(opened)


def _end(token: Any) -> None:
    if token is not None:
        with contextlib.suppress(ValueError):  # a stream finalised from another context
            _OPEN.reset(token)


def meter_provider(provider: Any, meter: CallMeter) -> CallMeter:
    """Wraps the public async methods of `provider` (in place, on the instance) to count into `meter`."""
    for name in dir(type(provider)):
        if name.startswith("_"):
            continue
        func = getattr(type(provider), name, None)
        if inspect.iscoroutinefunction(func):
            setattr(provider, name, _wrap_coro(meter, name, getattr(provider, name)))
        elif inspect.isasyncgenfunction(func):
            setattr(provider, name, _wrap_gen(meter, name, getattr(provider, name)))
    return meter


def _wrap_coro(meter: CallMeter, name: str, bound: Callable[..., Any]) -> Callable[..., Any]:
    async def metered(*args: Any, **kwargs: Any) -> Any:
        opened, token = _begin(meter, name)
        try:
            return await bound(*args, **kwargs)
        except asyncio.CancelledError:
            if opened is not None:
                meter.cancelled += 1
            raise
        except AIProviderError:
            if opened is not None:
                meter.failed += 1
            raise
        finally:
            _end(token)

    return metered


def _wrap_gen(meter: CallMeter, name: str, bound: Callable[..., Any]) -> Callable[..., Any]:
    async def metered(*args: Any, **kwargs: Any) -> AsyncGenerator[Any, None]:
        opened, token = _begin(meter, name)
        try:
            async with contextlib.aclosing(bound(*args, **kwargs)) as events:
                async for item in events:
                    yield item
        except (asyncio.CancelledError, GeneratorExit):
            # GeneratorExit: the consumer stopped reading before the end (a deadline, a disconnect)
            if opened is not None:
                meter.cancelled += 1
            raise
        except AIProviderError:
            if opened is not None:
                meter.failed += 1
            raise
        finally:
            _end(token)

    return metered
