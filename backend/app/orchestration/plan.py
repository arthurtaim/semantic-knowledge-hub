"""Plan validation: a model's plan is DATA. It is parsed strictly, bounded and checked BEFORE anything runs; any defect
refuses the whole plan (the skill's default plan runs instead and the trace records why)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from app.domain.workflow import TaskType, WorkflowPlanDraft
from app.orchestration.limits import WorkflowLimits
from app.orchestration.skills import RuntimeSkill

MAX_PLAN_CHARS = 8_000
_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class PlannedStep:
    id: str
    task: TaskType
    goal: str
    depends_on: tuple[str, ...] = ()


class PlanRejected(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _load(raw: str | dict[str, Any]) -> Any:
    if isinstance(raw, dict):
        return raw
    if len(raw) > MAX_PLAN_CHARS:
        raise PlanRejected("too_large", "План слишком большой.")
    text = _FENCE.sub("", raw.strip())
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise PlanRejected("invalid_json", "Ответ не содержит JSON-объекта плана.")
    try:
        return json.loads(text[start : end + 1])
    except ValueError as exc:
        raise PlanRejected("invalid_json", "План — некорректный JSON.") from exc


def _check_cycles(steps: list[PlannedStep]) -> None:
    graph = {s.id: s.depends_on for s in steps}
    state: dict[str, int] = {}  # 1 visiting, 2 done

    def visit(node: str) -> None:
        if state.get(node) == 1:
            raise PlanRejected("cycle", "В плане есть цикл зависимостей.")
        if state.get(node) == 2:
            return
        state[node] = 1
        for dep in graph[node]:
            visit(dep)
        state[node] = 2

    for step in steps:
        visit(step.id)


def validate_plan(
    raw: str | dict[str, Any], skill: RuntimeSkill, limits: WorkflowLimits, *, allow_frame: bool = False
) -> tuple[PlannedStep, ...]:
    data = _load(raw)
    try:
        draft = WorkflowPlanDraft.model_validate(data)
    except ValidationError as exc:
        raise PlanRejected("invalid_schema", "План не соответствует схеме.") from exc
    if draft.frame is not None and not allow_frame:  # without M14 a frame is an unknown field, as before
        raise PlanRejected("invalid_schema", "План не соответствует схеме.")
    if len(draft.steps) > limits.max_steps:
        raise PlanRejected("too_many_steps", f"Шагов больше {limits.max_steps}.")
    ids = [s.id for s in draft.steps]
    if len(set(ids)) != len(ids):
        raise PlanRejected("duplicate_step", "Повторяющийся идентификатор шага.")
    steps: list[PlannedStep] = []
    for s in draft.steps:
        if s.task not in skill.allowed_tasks:
            raise PlanRejected("task_not_allowed", f"Задача {s.task} не разрешена навыком.")
        for dep in s.depends_on:
            if dep not in ids:
                raise PlanRejected("unknown_dependency", "Зависимость от несуществующего шага.")
        steps.append(PlannedStep(s.id, s.task, " ".join(s.goal.split()), tuple(dict.fromkeys(s.depends_on))))
    _check_cycles(steps)
    return tuple(steps)


def plan_frame(raw: str | dict[str, Any]) -> object | None:
    """The `frame` object of a plan that `validate_plan` accepted (M14); None when absent."""
    try:
        data = _load(raw)
    except PlanRejected:
        return None
    return data.get("frame") if isinstance(data, dict) else None


def default_plan(skill: RuntimeSkill) -> tuple[PlannedStep, ...]:
    return tuple(PlannedStep(s.id, s.task, s.goal, s.depends_on) for s in skill.default_plan)


def levels(steps: tuple[PlannedStep, ...] | list[PlannedStep], max_parallel: int) -> list[list[PlannedStep]]:
    """Topological levels in plan order; a level runs at most `max_parallel` steps at once (chunks of a level run one
    after another). Steps of one level are independent: they read the same pinned snapshot."""
    done: set[str] = set()
    pending = list(steps)
    out: list[list[PlannedStep]] = []
    while pending:
        ready = [s for s in pending if set(s.depends_on) <= done]
        if not ready:  # unreachable after validate_plan; fail closed
            raise PlanRejected("cycle", "В плане есть цикл зависимостей.")
        for i in range(0, len(ready), max(1, max_parallel)):
            out.append(ready[i : i + max_parallel])
        done |= {s.id for s in ready}
        pending = [s for s in pending if s.id not in done]
    return out
