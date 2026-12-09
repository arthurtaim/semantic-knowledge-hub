"""Timing checks that measure the code, not the machine (M13.1 R5 §5.2).

A single wall-clock reading against an absolute bound mixes five things: functional correctness, the complexity of
the code, its absolute speed, the load of the machine (a full parallel suite, another job) and scheduler noise (a
preemption in the middle of the call). The bound then fails on a busy machine although the code did not change
(BASELINE.md: 1.61-1.92 s against 1.5 s on an unchanged `main`). Here the parts are separated:

- correctness: asserted on the result, by the test itself, never inside a timing;
- absolute speed: the MINIMUM of a few repeats after a warm-up, in the CPU time of the MEASURING THREAD
  (`time.thread_time`) — a busy machine or a preemption adds wall time, and another thread of this process (a parse
  left running by an earlier test, an M12 worker) adds CPU time of the process, neither is CPU time of the call; the
  bounds stay as they were. The measured call runs in the calling thread (a coroutine helper such as `off_loop` runs
  inline without an event loop);
- complexity: the growth ratio — the same call at N and at N/4; linear code grows ~4x, a quadratic regression ~16x.
  The ratio is independent of how fast or loaded the machine is.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

GROWTH_FACTOR = 4  # the input grows 4x between the two measurements
# linear code grows ~4x (fixed costs make it less), a quadratic regression ~16x: the bound sits between, with margin
LINEAR_RATIO = 10.0


def cpu_seconds(call: Callable[[], object], *, repeats: int = 3, warmup: int = 1) -> float:
    """The smallest CPU time of the calling thread spent in `call` over `repeats` runs after `warmup` unmeasured ones."""
    for _ in range(warmup):
        call()
    best = float("inf")
    for _ in range(repeats):
        started = time.thread_time()
        call()
        best = min(best, time.thread_time() - started)
    return best


def growth_ratio(
    call_at: Callable[[int], object], size: int, *, repeats: int = 3
) -> tuple[float, float, float]:
    """(ratio, seconds at size // GROWTH_FACTOR, seconds at size) — CPU minima as in `cpu_seconds`."""
    small = cpu_seconds(lambda: call_at(size // GROWTH_FACTOR), repeats=repeats)
    large = cpu_seconds(lambda: call_at(size), repeats=repeats, warmup=0)
    return large / max(small, 1e-4), small, large


BACKEND = Path(__file__).resolve().parents[1]


def growth_ratio_in_child(
    setup: str, call_at: str, size: int, *, repeats: int = 3, deadline: float = 60.0
) -> tuple[float, float, float]:
    """`growth_ratio` of `call_at` (a Python expression of `n`) measured in a fresh interpreter, at its module level.

    PRE-06: for a call that recurses deeply (markdown-it over nested «[[»), the CPU time of the same call on the same
    text depends on how many Python frames lie UNDER it — in this process that is pytest's own stack, which assertion
    rewriting and plugins change (1.15-1.86 s for one call, 8.1 s 120 frames deeper). A child runs the call at the same
    shallow depth every time. Past `deadline` seconds the child is stopped and every value is `inf`: code that does not
    finish is not linear."""
    code = (
        f"import json\n{setup}\nfrom tests.timing import growth_ratio\n"
        f"ratio, small, large = growth_ratio(lambda n: ({call_at}), {size}, repeats={repeats})\n"
        "print(json.dumps([small, large]))\n"
    )
    try:
        done = subprocess.run(  # noqa: S603 — this interpreter, test code only
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=deadline,
            cwd=BACKEND,
            env={**os.environ, "PYTHONPATH": str(BACKEND)},
        )
    except subprocess.TimeoutExpired:
        return math.inf, math.inf, math.inf
    assert done.returncode == 0, done.stderr[-2000:]
    small, large = (float(v) for v in json.loads(done.stdout.strip().splitlines()[-1]))
    return large / max(small, 1e-4), small, large
