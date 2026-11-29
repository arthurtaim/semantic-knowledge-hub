"""A bounded worker for the CPU-bound part of relationship discovery (DEF-32, spec 04 «Long jobs must not block request
workers»): rule extraction and the verification of a model reply run on ONE dedicated thread, never on the asyncio event
loop, so a large document slows only its own run while every other request is served. The work itself is bounded in
extract.py (`ExtractionBounds`: input size, names per sentence, a per-document deadline); one worker keeps at most one
extraction in flight per process (runs are serialized anyway)."""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="skh-discovery")


async def run_off_loop[**P, T](fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """`fn(*args, **kwargs)` on the discovery worker; the caller's event loop stays free while it runs."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_WORKER, functools.partial(fn, *args, **kwargs))
