"""M13.1 R5 §5.2: the timing method of `tests/timing.py` still tells linear from super-linear code, and a waiting process
(a busy machine, a preemption) costs wall time, not the CPU time it measures. Pure Python, no fixtures."""

from __future__ import annotations

import time

from tests.timing import GROWTH_FACTOR, LINEAR_RATIO, cpu_seconds, growth_ratio


def _linear(n: int) -> int:
    total = 0
    for i in range(n):
        total += i & 7
    return total


def _quadratic(n: int) -> int:
    total = 0
    for i in range(n):
        for j in range(n):
            total += (i ^ j) & 1
    return total


def test_linear_code_grows_about_as_its_input() -> None:
    ratio, small, large = growth_ratio(_linear, 400_000)
    assert ratio < LINEAR_RATIO, f"{small:.4f}s → {large:.4f}s"
    assert ratio > GROWTH_FACTOR / 2, "the measurement is not dominated by fixed costs"


def test_a_quadratic_regression_is_caught_by_the_growth_ratio() -> None:
    """The guard the timing tests keep: 4x the input of a quadratic loop costs ~16x — over the bound, on any machine."""
    ratio, small, large = growth_ratio(_quadratic, 1_200)
    assert ratio > LINEAR_RATIO, f"{small:.4f}s → {large:.4f}s: a quadratic loop passed as linear"


def test_waiting_is_wall_time_not_process_cpu_time() -> None:
    """What a busy machine adds to a call — time this process is not running — is not counted."""
    started = time.perf_counter()
    cpu = cpu_seconds(lambda: time.sleep(0.05), repeats=2, warmup=0)
    assert time.perf_counter() - started >= 0.1
    assert cpu < 0.02, f"{cpu:.3f}s CPU for a sleep"
