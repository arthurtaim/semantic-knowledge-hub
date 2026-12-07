"""Bounded workers for the CPU-heavy parse of the author routes (M13.1 R5 / PRE-03).

markdown-it is pure Python: a 480 KB body of `[` takes ~5 s per parse. Parsed inside a coroutine, it held the event loop
— and every other request of the process, `/api/health` included — for 2.6–11.4 s per author request
(`reports/m12/remediation/PRE-03_ON_LOOP_PARSING.md`). The pure parse / validate / render functions run here instead:

- two workers (the M12 «skh-quality» / «skh-impact» pattern): many large requests at once queue here, never on the
  default pool the knowledge repository reads through, and never more than two parses compete for the GIL;
- only pure functions of immutable inputs (a string, a frozen template, the reader's snapshot) run here — SQLite writes,
  ID allocation and the publication stay on the loop, after the parse, where they were;
- a request cancelled while its parse runs: the coroutine stops at the await (nothing after it — no insert — runs); the
  worker finishes the parse it started and the result is dropped (a thread cannot be interrupted; the two-worker bound
  limits that waste);
- the size limits are the existing ones (MAX_PROPOSED_CHARS, the max document size): nothing here changes them.

The GIL stays: a parse on a worker still competes with the loop thread for it, the loop gets it every switch interval
(5 ms) instead of waiting for the whole parse. Measured in `reports/m13.1/PERFORMANCE.md`.
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

AUTHORING_WORKERS = 2
_WORKER = ThreadPoolExecutor(max_workers=AUTHORING_WORKERS, thread_name_prefix="skh-authoring")


async def off_loop[**P, T](fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """`fn(*args, **kwargs)` on the authoring workers; the caller's event loop stays free while it runs.

    A coroutine driven WITHOUT an event loop — the M8 bulk-import analysis runs `import_preview` on its own bounded
    workers through `run_coroutine`, which refuses a real suspension — is already off the loop: `fn` runs right
    there, in that worker thread."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return fn(*args, **kwargs)
    return await loop.run_in_executor(_WORKER, functools.partial(fn, *args, **kwargs))
