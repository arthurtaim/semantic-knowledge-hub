"""Bounded worker threads for the CPU-heavy part of a bulk upload (M8, DEF-07): unpacking, parsing (PDF / DOCX),
the per-file analysis, the batch-level resolution and the staging write never run on the event loop, so one editor's
upload does not stop the single-process backend for everyone.

- **Bounded.** `workers` threads (shared per process) and at most `workers` uploads analysed at once; the next
  upload waits up to `queue_seconds`, then gets an honest `503 onboarding_busy` (nothing is stored).
- **Per-file deadline.** A file's analysis that runs longer than `file_seconds` (counted from the moment a worker
  starts it, not from the queue) is abandoned: the caller gets `AnalysisTimeout` and records a refused row; the
  worker stops at its next stage boundary (a Python thread cannot be killed mid-statement — each stage is bounded
  by the M8 size limits).
- **No disk, no network.** Threads only — no subprocess, no temporary files.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager

from app.errors import ApiError

QUEUE_SECONDS = 10.0

_EXECUTORS: dict[int, ThreadPoolExecutor] = {}
_EXECUTORS_LOCK = threading.Lock()


class AnalysisTimeout(Exception):
    """A file's analysis ran past its deadline: the file becomes a refused row, the upload goes on."""


class Abandoned(Exception):
    """Raised inside a worker whose caller has given up (deadline or busy): its result is never used."""


def _executor(workers: int) -> ThreadPoolExecutor:
    """One pool per size per process (every app built in one process — e.g. tests — shares it)."""
    with _EXECUTORS_LOCK:
        pool = _EXECUTORS.get(workers)
        if pool is None:
            pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"skh-onboarding-{workers}")
            _EXECUTORS[workers] = pool
        return pool


def busy() -> ApiError:
    return ApiError(
        503,
        "onboarding_busy",
        "Сервер сейчас разбирает другие пакеты: повторите загрузку через минуту. Ничего не сохранено.",
        {"retryable": True},
    )


class WorkerPool:
    def __init__(self, workers: int, file_seconds: float, queue_seconds: float = QUEUE_SECONDS) -> None:
        self.workers = workers
        self.file_seconds = file_seconds
        self.queue_seconds = queue_seconds
        self._executor = _executor(workers)
        self._slots: asyncio.Semaphore | None = None

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        """Backpressure: at most `workers` uploads are analysed at once; the next one waits, then is refused."""
        if self._slots is None:
            self._slots = asyncio.Semaphore(self.workers)
        try:
            await asyncio.wait_for(self._slots.acquire(), self.queue_seconds)
        except TimeoutError:
            raise busy() from None
        try:
            yield
        finally:
            self._slots.release()

    async def run[T](self, fn: Callable[[threading.Event], T], deadline: float | None = None) -> T:
        """`fn(abandoned)` in a worker thread. `abandoned` is set once the caller gives up: `fn` checks it between
        its stages (`check`). A deadline counts from the start of the work; the wait for a free worker is bounded
        by `queue_seconds` (`503 onboarding_busy`)."""
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        abandoned = threading.Event()

        def job() -> T:
            loop.call_soon_threadsafe(started.set)
            check(abandoned)
            return fn(abandoned)

        future = loop.run_in_executor(self._executor, job)
        try:
            await asyncio.wait_for(started.wait(), self.queue_seconds)
        except TimeoutError:
            abandoned.set()
            future.cancel()
            raise busy() from None
        if deadline is None:
            return await future
        try:
            return await asyncio.wait_for(future, deadline)
        except TimeoutError:
            abandoned.set()
            raise AnalysisTimeout() from None


def check(abandoned: threading.Event) -> None:
    """A stage boundary of a worker: stop if the caller has given up."""
    if abandoned.is_set():
        raise Abandoned()
