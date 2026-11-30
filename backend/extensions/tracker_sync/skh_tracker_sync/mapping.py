"""MappingEngine (M11, ADR §4–5): PURE functions between an SKH task row, a remote snapshot and a `MappingProfile`.
No I/O, no clock, no knowledge of any concrete tracker — the same code serves every adapter (T05).

Conflict detection is a per-field three-way comparison against the last common state, kept in TWO vocabularies:
the SKH value (`last_common_local`) and the raw remote value (`last_common_remote`). A many-to-one mapping therefore
never fakes a remote change, and nothing is ever decided by «last write wins»."""

from __future__ import annotations

import sqlite3
from collections import deque
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from dataclasses import field as _field
from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from app.work.calendar import canonical_interval, last_workday
from skh_tracker_sync.models import RemoteSchema, RemoteTaskSnapshot, WorkflowAction, WorkflowDescriptor
from skh_tracker_sync.profile import INBOUND, OUTBOUND, SYNC_FIELDS, FieldRule, MappingProfile, SyncField
from skh_tracker_sync.richtext import html_to_markdown, markdown_to_html, markdown_to_plain

TITLE_MAX = 200  # SKH limits (app/work/models.py)
DESCRIPTION_MAX = 20_000

Change = Literal["unchanged", "local", "remote", "both"]
RowLike = sqlite3.Row | Mapping[str, Any]

# Issue code → the kind of person-facing item it becomes (tracker_conflicts.kind).
ISSUE_KIND = {
    "required_missing": "validation_error",
    "title_too_long": "validation_error",
    "description_too_long": "validation_error",
    "invalid_value": "validation_error",
    "loss_requires_decision": "loss_requires_decision",
    "plan_not_on_workdays": "loss_requires_decision",
    "unknown_value": "mapping_required",
    "unknown_user": "mapping_required",
    "ambiguous_mapping": "mapping_required",
    "unknown_unit_type": "mapping_required",
    "unit_type_changed": "mapping_required",
    "field_conflict": "field_conflict",
    "open_conflict": "field_conflict",
    "link_not_ready": "validation_error",
    "workflow_blocked": "workflow_blocked",
}


@dataclass(frozen=True)
class Issue:
    code: str
    field: str | None
    detail: dict[str, Any] = _field(default_factory=dict)

    @property
    def kind(self) -> str:
        return ISSUE_KIND.get(self.code, "validation_error")

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "field": self.field, "detail": self.detail}


@dataclass(frozen=True)
class FieldConflict:
    field: str
    last_common: Any  # SKH value at the last common state
    local: Any  # current SKH value
    remote: Any  # current RAW remote value
    remote_as_local: Any  # the remote value in SKH terms (None when it does not map)

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "last_common": self.last_common,
            "local": self.local,
            "remote": self.remote,
            "remote_as_local": self.remote_as_local,
        }


@dataclass
class CreatePlan:
    fields: dict[str, Any]
    sent: dict[str, Any]  # SKH field → raw remote value written (becomes last_common_remote)
    target_state: str | None
    action: WorkflowAction | None
    action_arguments: dict[str, Any]
    issues: list[Issue]

    @property
    def blocked(self) -> bool:
        """Status problems never block a create (the task is created in the initial state and flagged)."""
        return any(issue.field != "status" for issue in self.issues)


@dataclass
class UpdatePlan:
    patch: dict[str, Any] = _field(default_factory=dict)  # remote field → value
    sent: dict[str, Any] = _field(default_factory=dict)  # SKH field → raw value written
    target_state: str | None = None
    action: WorkflowAction | None = None
    action_arguments: dict[str, Any] = _field(default_factory=dict)
    conflicts: list[FieldConflict] = _field(default_factory=list)
    issues: list[Issue] = _field(default_factory=list)
    converged: list[str] = _field(
        default_factory=list
    )  # both sides already agree: refresh the last common state
    remote_changed: list[str] = _field(default_factory=list)  # for the inbound path


@dataclass
class InboundProjection:
    values: dict[str, Any]  # SKH field → SKH value
    raw: dict[str, Any]  # SKH field → raw remote value
    issues: list[Issue]


@dataclass
class InboundPlan:
    values: dict[str, Any] = _field(default_factory=dict)  # SKH field → value to write through WorkService
    raw: dict[str, Any] = _field(default_factory=dict)  # raw remote values of written + converged fields
    conflicts: list[FieldConflict] = _field(default_factory=list)
    issues: list[Issue] = _field(default_factory=list)
    converged: list[str] = _field(default_factory=list)

    @property
    def staged(self) -> bool:
        """Strict (owner decision 9.4): any unmappable changed field stages the WHOLE event; nothing partial."""
        return bool(self.issues)


# --- projections -----------------------------------------------------------------------------------------------
def local_values(task: RowLike) -> dict[str, Any]:
    """The canonical SKH values of every syncable field (dates as ISO strings, plan as [start, end_exclusive])."""
    start, end = task["start_date"], task["end_exclusive"]
    return {
        "title": task["title"],
        "description": task["description"] or "",
        "status": task["status"],
        "priority": task["priority"],
        "due_date": task["due_date"],
        "assignee": task["assignee_id"],
        "plan": [str(start), str(end)] if start else None,
    }


def remote_raw(snapshot: RemoteTaskSnapshot, profile: MappingProfile) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    for name in profile.synced(INBOUND | OUTBOUND):
        rule = profile.rule(name)
        if name == "status":
            raw[name] = snapshot.state
        elif name == "plan":
            start = snapshot.fields.get(rule.remote or "")
            finish = snapshot.fields.get(rule.remote_finish or "")
            raw[name] = None if start is None and finish is None else [start, finish]
        else:
            raw[name] = snapshot.fields.get(rule.remote or "")
    return raw


def diff3(
    last_local: Mapping[str, Any],
    last_remote: Mapping[str, Any],
    local: Mapping[str, Any],
    remote: Mapping[str, Any],
    fields: Collection[str],
) -> dict[str, Change]:
    """Per field: which side moved since the last common state. No baseline → `both` (a person decides)."""
    out: dict[str, Change] = {}
    for name in fields:
        if name not in last_local or name not in last_remote:
            out[name] = "both"
            continue
        local_moved = local.get(name) != last_local[name]
        remote_moved = remote.get(name) != last_remote[name]
        out[name] = (
            "both"
            if local_moved and remote_moved
            else "local"
            if local_moved
            else "remote"
            if remote_moved
            else "unchanged"
        )
    return out


# --- workflow --------------------------------------------------------------------------------------------------
def plan_transition(workflow: WorkflowDescriptor, current: str, target: str) -> WorkflowAction | None:
    """The ONE action from the current state straight to the target, or None. Never a chain of steps."""
    return next((a for a in workflow.actions_from(current) if a.target == target), None)


def transition_route(workflow: WorkflowDescriptor, current: str, target: str) -> list[str]:
    """The shortest action route, shown to a person as a hint — never executed automatically."""
    queue: deque[tuple[str, list[str]]] = deque([(current, [])])
    seen = {current}
    while queue:
        state, route = queue.popleft()
        if state == target:
            return route
        for action in workflow.actions_from(state):
            if action.target not in seen:
                seen.add(action.target)
                queue.append((action.target, [*route, action.code]))
    return []


def _enum_target(rule: FieldRule, value: str, current: Any, name: str) -> tuple[str | None, Issue | None]:
    """The remote value for an SKH value. If the current remote value already maps to it, keep it (a many-to-one
    preimage is not a change); else an explicit target; else the single preimage; else a person decides."""
    preimages = sorted(r for r, v in rule.from_remote.items() if v == value)
    if current in preimages:
        return str(current), None
    if value in rule.to_remote:
        return rule.to_remote[value], None
    if len(preimages) == 1:
        return preimages[0], None
    return None, Issue("ambiguous_mapping", name, {"value": value, "candidates": preimages})


def _transition(
    profile: MappingProfile, workflow: WorkflowDescriptor, current: str, target: str
) -> tuple[WorkflowAction | None, dict[str, Any], Issue | None]:
    action = plan_transition(workflow, current, target)
    if action is None:
        route = transition_route(workflow, current, target)
        return None, {}, Issue("workflow_blocked", "status", {"from": current, "to": target, "route": route})
    given = profile.transition_defaults.get(action.code, {})
    missing = [f for f in action.required_fields if f not in given]
    if missing:
        return (
            None,
            {},
            Issue(
                "workflow_blocked",
                "status",
                {"from": current, "to": target, "action": action.code, "missing_fields": missing},
            ),
        )
    return action, {f: given[f].value for f in action.required_fields}, None


# --- field conversions -----------------------------------------------------------------------------------------
def remote_plan(plan: list[str]) -> tuple[str, str] | None:
    """SKH `[start, end_exclusive)` → remote (start, INCLUSIVE finish = last working day); None for a milestone."""
    start, end = date.fromisoformat(plan[0]), date.fromisoformat(plan[1])
    last = last_workday(start, end)
    return None if last is None else (start.isoformat(), last.isoformat())


def _outbound(
    name: SyncField, rule: FieldRule, value: Any, schema: RemoteSchema, tz: str, current: Any
) -> tuple[Any, Issue | None]:
    remote = schema.field(rule.remote or "")
    if name == "title":
        if remote is not None and remote.max_length is not None and len(value) > remote.max_length:
            return None, Issue(
                "title_too_long", name, {"length": len(value), "max_length": remote.max_length}
            )
        return value, None
    if name == "description":
        converted = markdown_to_plain(value) if rule.format == "plain_text" else markdown_to_html(value)
        if converted is None:
            return None, Issue("loss_requires_decision", name, {"format": rule.format})
        if remote is not None and remote.max_length is not None and len(converted) > remote.max_length:
            return None, Issue("description_too_long", name, {"max_length": remote.max_length})
        return converted, None
    if name == "priority":
        return _enum_target(rule, value, current, name)
    if name == "due_date":
        if value is None:
            return None, None
        if rule.datetime_policy == "project_local_date":
            moment = datetime.combine(date.fromisoformat(value), time(23, 59, 59), tzinfo=ZoneInfo(tz))
            return moment.isoformat(), None
        return value, None
    if name == "assignee":
        if value is None:
            return None, None
        matches = [r for r, local in rule.identity_map.items() if local == value]
        if len(matches) != 1:
            return None, Issue("unknown_user", name, {"skh_user": value})
        return matches[0], None
    if name == "plan":
        if value is None:
            return None, None
        pair = remote_plan(value)
        if pair is None:
            return None, Issue("invalid_value", name, {"reason": "milestone_not_representable"})
        return [pair[0], pair[1]], None
    return None, Issue("invalid_value", name, {"reason": "unsupported_field"})


def _inbound(name: SyncField, rule: FieldRule, raw: Any, tz: str) -> tuple[Any, Issue | None]:
    if name == "title":
        if not isinstance(raw, str) or not raw.strip():
            return None, Issue("invalid_value", name, {"reason": "empty"})
        if len(raw) > TITLE_MAX:
            return None, Issue("title_too_long", name, {"length": len(raw), "max_length": TITLE_MAX})
        return raw, None
    if name == "description":
        if raw is None:
            return "", None
        text = str(raw) if rule.format == "plain_text" else html_to_markdown(str(raw))
        if text is None:
            return None, Issue("loss_requires_decision", name, {"format": rule.format})
        if len(text) > DESCRIPTION_MAX:
            return None, Issue("description_too_long", name, {"max_length": DESCRIPTION_MAX})
        return text, None
    if name in ("status", "priority"):
        mapped = rule.from_remote.get(str(raw)) if raw is not None else None
        if mapped is None:
            return None, Issue("unknown_value", name, {"remote_value": raw})
        return mapped, None
    if name == "due_date":
        if raw is None:
            return None, None
        try:
            if rule.datetime_policy == "project_local_date":
                moment = datetime.fromisoformat(str(raw))
                if moment.tzinfo is None:
                    return None, Issue("invalid_value", name, {"reason": "datetime_without_offset"})
                return moment.astimezone(ZoneInfo(tz)).date().isoformat(), None
            return date.fromisoformat(str(raw)).isoformat(), None
        except ValueError:
            return None, Issue("invalid_value", name, {"reason": "not_a_date"})
    if name == "assignee":
        if raw is None:
            return None, None
        mapped = rule.identity_map.get(str(raw))
        if mapped is None:
            return None, Issue("unknown_user", name, {"remote_user": raw})
        return mapped, None
    if name == "plan":
        if raw is None:
            return None, None
        try:
            start, finish = date.fromisoformat(str(raw[0])), date.fromisoformat(str(raw[1]))
        except (TypeError, ValueError, IndexError):
            return None, Issue("invalid_value", name, {"reason": "not_a_date_pair"})
        if finish < start:
            return None, Issue("invalid_value", name, {"reason": "finish_before_start"})
        end = finish + timedelta(days=1)
        if canonical_interval(start, end) != (start, end):
            return None, Issue("plan_not_on_workdays", name, {"start": raw[0], "finish": raw[1]})
        return [start.isoformat(), end.isoformat()], None
    return None, Issue("invalid_value", name, {"reason": "unsupported_field"})


def _put(fields: dict[str, Any], name: str, rule: FieldRule, raw: Any) -> None:
    if name == "plan":
        start, finish = (raw or [None, None])[0], (raw or [None, None])[1]
        fields[rule.remote or ""] = start
        fields[rule.remote_finish or ""] = finish
    else:
        fields[rule.remote or ""] = raw


# --- plans -----------------------------------------------------------------------------------------------------
def plan_create(
    task: RowLike,
    profile: MappingProfile,
    schema: RemoteSchema,
    workflow: WorkflowDescriptor,
    tz: str,
) -> CreatePlan:
    local = local_values(task)
    fields: dict[str, Any] = {}
    sent: dict[str, Any] = {}
    issues: list[Issue] = []
    failed_remote: set[str] = set()
    for name in profile.synced(OUTBOUND):
        if name == "status":
            continue
        rule = profile.rule(name)
        raw, issue = _outbound(name, rule, local[name], schema, tz, None)
        if issue is not None:
            issues.append(issue)
            failed_remote.update(n for n in (rule.remote, rule.remote_finish) if n)
            continue
        sent[name] = raw
        if raw is not None:
            _put(fields, name, rule, raw)
    for remote_name, default in profile.remote_defaults.items():
        fields.setdefault(remote_name, default.value)
    for remote_field in schema.fields:
        if remote_field.name in failed_remote:
            continue  # its own issue is already reported; «required» would only repeat it
        if remote_field.required_on_create and fields.get(remote_field.name) in (None, ""):
            issues.append(Issue("required_missing", None, {"remote_field": remote_field.name}))
    target = action = None
    arguments: dict[str, Any] = {}
    if profile.rule("status").policy in OUTBOUND:
        sent["status"] = workflow.initial
        target, issue = _enum_target(profile.rule("status"), local["status"], workflow.initial, "status")
        if issue is not None:
            issues.append(issue)
        elif target is not None and target != workflow.initial:
            action, arguments, issue = _transition(profile, workflow, workflow.initial, target)
            if issue is not None:
                issues.append(issue)
    plan = CreatePlan(fields, sent, target, action, arguments, issues)
    if plan.blocked:
        plan.fields, plan.sent = {}, {}
    return plan


def _first_contact(
    plan: UpdatePlan | InboundPlan,
    profile: MappingProfile,
    last_local: Mapping[str, Any],
    last_remote: Mapping[str, Any],
    local: Mapping[str, Any],
    remote: Mapping[str, Any],
    held: Collection[str],
    tz: str,
) -> None:
    """A synced field WITHOUT a common baseline (e.g. added by a new profile version): equal values become the
    baseline, different ones are a conflict for a person — never skipped silently, never decided by a side."""
    for name in profile.synced(INBOUND | OUTBOUND):
        if name in held or (name in last_local and name in last_remote):
            continue
        value, issue = _inbound(name, profile.rule(name), remote.get(name), tz)
        if issue is None and value == local[name]:
            plan.converged.append(name)
            if isinstance(plan, InboundPlan):
                plan.raw[name] = remote.get(name)
        else:
            plan.conflicts.append(
                FieldConflict(name, None, local[name], remote.get(name), None if issue else value)
            )


def plan_update(
    task: RowLike,
    last_local: Mapping[str, Any],
    last_remote: Mapping[str, Any],
    snapshot: RemoteTaskSnapshot,
    profile: MappingProfile,
    schema: RemoteSchema,
    workflow: WorkflowDescriptor,
    tz: str,
    held: Collection[str] = (),
) -> UpdatePlan:
    """Outbound plan of a linked task. Fields with an open person-facing item (`held`) are not touched; fields
    without a common baseline are never compared here (a manual link computes its conflicts separately)."""
    local = local_values(task)
    remote = remote_raw(snapshot, profile)
    names = [
        n
        for n in profile.synced(INBOUND | OUTBOUND)
        if n in last_local and n in last_remote and n not in held
    ]
    plan = UpdatePlan()
    _first_contact(plan, profile, last_local, last_remote, local, remote, held, tz)
    for name, change in diff3(last_local, last_remote, local, remote, names).items():
        rule = profile.rule(name)  # type: ignore[arg-type]
        if change == "unchanged":
            continue
        if change == "remote":
            if rule.policy in INBOUND:
                plan.remote_changed.append(name)
            continue
        if change == "both":
            value, issue = _inbound(name, rule, remote[name], tz)  # type: ignore[arg-type]
            if issue is None and value == local[name]:
                plan.converged.append(name)
            else:
                plan.conflicts.append(
                    FieldConflict(
                        name, last_local.get(name), local[name], remote[name], None if issue else value
                    )
                )
            continue
        if rule.policy not in OUTBOUND:
            continue
        if name == "status":
            target, issue = _enum_target(rule, local["status"], snapshot.state, "status")
            if issue is not None:
                plan.issues.append(issue)
            elif target == snapshot.state:
                plan.converged.append(name)
            elif target is not None:
                action, arguments, issue = _transition(profile, workflow, snapshot.state, target)
                if issue is not None:
                    plan.issues.append(issue)
                else:
                    plan.target_state, plan.action, plan.action_arguments = target, action, arguments
                    plan.sent["status"] = target
            continue
        raw, issue = _outbound(name, rule, local[name], schema, tz, remote[name])  # type: ignore[arg-type]
        if issue is not None:
            plan.issues.append(issue)
        elif raw == remote[name]:
            plan.converged.append(name)
        else:
            plan.sent[name] = raw
            _put(plan.patch, name, rule, raw)
    return plan


def project_inbound(snapshot: RemoteTaskSnapshot, profile: MappingProfile, tz: str) -> InboundProjection:
    """Every inbound field of a snapshot in SKH terms (for an import); unknown values are issues, never guesses."""
    raw = remote_raw(snapshot, profile)
    values: dict[str, Any] = {}
    issues: list[Issue] = []
    for name in profile.synced(INBOUND):
        if name == "priority" and raw.get(name) is None:
            continue  # the remote has no priority: SKH keeps/uses its own default, nothing is invented remotely
        value, issue = _inbound(name, profile.rule(name), raw.get(name), tz)
        if issue is not None:
            issues.append(issue)
        else:
            values[name] = value
    return InboundProjection(values, {k: v for k, v in raw.items() if k in profile.synced(INBOUND)}, issues)


def plan_inbound(
    task: RowLike,
    last_local: Mapping[str, Any],
    last_remote: Mapping[str, Any],
    snapshot: RemoteTaskSnapshot,
    profile: MappingProfile,
    tz: str,
    held: Collection[str] = (),
) -> InboundPlan:
    """Inbound plan of a linked task: remote-only changes of inbound fields are applied; a field changed on both
    sides is a conflict (both versions kept) unless both already agree."""
    local = local_values(task)
    remote = remote_raw(snapshot, profile)
    names = [
        n
        for n in profile.synced(INBOUND | OUTBOUND)
        if n in last_local and n in last_remote and n not in held
    ]
    plan = InboundPlan()
    _first_contact(plan, profile, last_local, last_remote, local, remote, held, tz)
    for name, change in diff3(last_local, last_remote, local, remote, names).items():
        rule = profile.rule(name)  # type: ignore[arg-type]
        if change in ("unchanged", "local") or rule.policy not in INBOUND:
            continue
        value, issue = _inbound(name, rule, remote[name], tz)  # type: ignore[arg-type]
        if change == "both":
            if issue is None and value == local[name]:
                plan.converged.append(name)
                plan.raw[name] = remote[name]
            else:
                plan.conflicts.append(
                    FieldConflict(
                        name, last_local.get(name), local[name], remote[name], None if issue else value
                    )
                )
            continue
        if issue is not None:
            plan.issues.append(issue)
            continue
        if name == "priority" and remote[name] is None:
            continue
        if value == local[name]:
            plan.converged.append(name)
        else:
            plan.values[name] = value
        plan.raw[name] = remote[name]
    return plan


def baseline_conflicts(
    task: RowLike, snapshot: RemoteTaskSnapshot, profile: MappingProfile, tz: str
) -> tuple[list[FieldConflict], dict[str, Any], dict[str, Any]]:
    """An operator's explicit link of two EXISTING records has no common history: equal fields become the baseline,
    every differing field is a conflict for a person (never resolved by either side's timestamp)."""
    local = local_values(task)
    remote = remote_raw(snapshot, profile)
    conflicts: list[FieldConflict] = []
    base_local: dict[str, Any] = {}
    base_remote: dict[str, Any] = {}
    for name in profile.synced(INBOUND | OUTBOUND):
        value, issue = _inbound(name, profile.rule(name), remote.get(name), tz)
        if issue is None and value == local[name]:
            base_local[name], base_remote[name] = local[name], remote.get(name)
        else:
            conflicts.append(
                FieldConflict(name, None, local[name], remote.get(name), None if issue else value)
            )
    return conflicts, base_local, base_remote


__all__ = [
    "SYNC_FIELDS",
    "CreatePlan",
    "FieldConflict",
    "InboundPlan",
    "InboundProjection",
    "Issue",
    "UpdatePlan",
    "baseline_conflicts",
    "diff3",
    "local_values",
    "plan_create",
    "plan_inbound",
    "plan_transition",
    "plan_update",
    "project_inbound",
    "remote_plan",
    "remote_raw",
    "transition_route",
]
