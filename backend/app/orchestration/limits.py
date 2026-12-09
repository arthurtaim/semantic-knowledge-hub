"""Workflow budgets: the STRICTER of the M13 limits (ADR §2.2) and the existing tool-loop settings (`AI_TOOLS_*`).

Nothing here can widen an existing budget: every value is `min(M13, existing)`.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from app.config import Settings

M13_MAX_STEPS = 4
M13_MAX_TOOL_CALLS = 12
M13_MAX_MODEL_ROUNDS = 4
M13_MAX_PARALLEL = 2
M13_MAX_DEPTH = 1
M13_MAX_SOURCES = 12
M13_CONTEXT_CHARS = 24_000
M13_REPAIRS = 1
PLAN_TIMEOUT_SECONDS = 30.0  # one planning call; never longer than what is left of the wall budget
# M13.1 R2 (DEF-M13-006): the end of the wall budget reserved for re-checking the evidence against the reader's current
# snapshot and assembling the answer. Useful work (planning, tools, steps, model calls, synthesis) ends before it.
FINALIZE_RESERVE_SECONDS = 3.0
FINALIZE_RESERVE_SHARE = 0.1


def finalize_reserve(wall_seconds: float) -> float:
    return min(FINALIZE_RESERVE_SECONDS, wall_seconds * FINALIZE_RESERVE_SHARE)


@dataclass(frozen=True)
class WorkflowLimits:
    max_steps: int = M13_MAX_STEPS
    max_tool_calls: int = 10
    max_model_rounds: int = M13_MAX_MODEL_ROUNDS
    max_parallel: int = M13_MAX_PARALLEL
    max_depth: int = M13_MAX_DEPTH
    max_sources: int = M13_MAX_SOURCES
    context_chars: int = M13_CONTEXT_CHARS
    wall_seconds: float = 45.0
    tool_timeout_seconds: float = 10.0
    repairs: int = M13_REPAIRS

    @classmethod
    def from_settings(cls, settings: Settings) -> WorkflowLimits:
        return cls(
            max_tool_calls=min(M13_MAX_TOOL_CALLS, settings.ai_tools_max_calls_total),
            max_model_rounds=min(M13_MAX_MODEL_ROUNDS, settings.ai_tools_max_rounds),
            context_chars=min(M13_CONTEXT_CHARS, settings.ai_tools_transcript_chars),
            wall_seconds=min(settings.m13_orchestration_wall_seconds, settings.ai_tools_budget_seconds),
            tool_timeout_seconds=settings.ai_tools_timeout_seconds,
        )

    def describe(self) -> dict[str, float]:
        return {
            "max_steps": self.max_steps,
            "max_tool_calls": self.max_tool_calls,
            "max_model_rounds": self.max_model_rounds,
            "max_parallel": self.max_parallel,
            "max_depth": self.max_depth,
            "max_sources": self.max_sources,
            "context_chars": self.context_chars,
            "wall_seconds": self.wall_seconds,
            "tool_timeout_seconds": self.tool_timeout_seconds,
        }


@dataclass
class Budget:
    """What one workflow has used. Shared by all its steps (parallel steps take from the same counters).

    One monotonic deadline (M13.1 R2, DEF-M13-006): `started_at` is the moment the request entered the M13 path —
    before the reader's snapshot was taken — so the snapshot, planning, tools, steps, model calls, the re-check and
    the synthesis all draw on the same `wall_seconds`. `remaining()` is the time left for USEFUL work and ends
    `finalize_reserve` before the deadline; `hard_remaining()` is what the re-check and the assembly may use."""

    limits: WorkflowLimits
    clock: Callable[[], float] = time.monotonic
    started_at: float | None = None
    started: float = field(init=False, default=0.0)
    tool_calls: int = 0
    model_calls: int = 0
    sources: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.started = self.clock() if self.started_at is None else self.started_at

    @property
    def deadline(self) -> float:
        return self.started + self.limits.wall_seconds

    @property
    def reserve(self) -> float:
        return finalize_reserve(self.limits.wall_seconds)

    def remaining(self) -> float:
        """Useful work: planning, tools, steps, model calls, synthesis."""
        return max(0.0, self.deadline - self.reserve - self.clock())

    def hard_remaining(self) -> float:
        """Up to the deadline itself: the re-check of the evidence and the assembly of the answer."""
        return max(0.0, self.deadline - self.clock())

    def take_call(self) -> bool:
        """One tool call; False when the workflow's call budget is spent (the call is not made)."""
        if self.tool_calls >= self.limits.max_tool_calls or self.remaining() <= 0:
            return False
        self.tool_calls += 1
        return True

    def take_model_call(self) -> bool:
        if self.model_calls >= self.limits.max_model_rounds or self.remaining() <= 0:
            return False
        self.model_calls += 1
        return True

    def add_source(self, document_id: str) -> bool:
        """Registers a source; False when the source budget is full and the document is new."""
        if document_id in self.sources:
            return True
        if len(self.sources) >= self.limits.max_sources:
            return False
        self.sources.add(document_id)
        return True

    def elapsed_ms(self) -> int:
        return int((self.clock() - self.started) * 1000)
