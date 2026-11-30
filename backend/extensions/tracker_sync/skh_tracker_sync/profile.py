"""`MappingProfile` (schema `skh.tracker.mapping/1`): the versioned, directed mapping between an SKH task and ONE
remote unit type of ONE remote space of ONE connection (M11, ADR §4). SKH-side configuration — never part of a fake
tracker's description — approved by a person; an approved version is immutable.

The fields a profile may mention are a closed set (`SyncField`): hierarchy, FS dependencies, document links,
estimates, milestones and locks are LOCAL_ONLY by construction and cannot be mapped at all (T11)."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from skh_tracker_sync.models import RemoteSchema, WorkflowDescriptor, fingerprint

SCHEMA_ID: Literal["skh.tracker.mapping/1"] = "skh.tracker.mapping/1"
SKH_STATUSES = ("todo", "in_progress", "review", "done")
SKH_PRIORITIES = ("low", "medium", "high", "critical")

SyncField = Literal["title", "description", "status", "priority", "due_date", "assignee", "plan"]
SYNC_FIELDS: tuple[SyncField, ...] = (
    "title",
    "description",
    "status",
    "priority",
    "due_date",
    "assignee",
    "plan",
)


class FieldPolicy(StrEnum):
    bidirectional = "bidirectional"
    skh_to_remote = "skh_to_remote"  # SKH owns the field
    remote_to_skh = "remote_to_skh"  # the tracker owns the field
    local_only = "local_only"
    remote_mirror = "remote_mirror"  # READ_ONLY_MIRROR: shown from the snapshot, never written anywhere


INBOUND = frozenset({FieldPolicy.bidirectional, FieldPolicy.remote_to_skh})
OUTBOUND = frozenset({FieldPolicy.bidirectional, FieldPolicy.skh_to_remote})


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class FieldRule(_Frozen):
    policy: FieldPolicy = FieldPolicy.local_only
    remote: str | None = Field(default=None, max_length=120)  # remote field (status uses the snapshot state)
    remote_finish: str | None = Field(default=None, max_length=120)  # plan: the INCLUSIVE remote finish date
    to_remote: dict[str, str] = Field(default_factory=dict)  # explicit SKH value → remote value
    from_remote: dict[str, str] = Field(default_factory=dict)  # remote value → SKH value
    format: Literal["plain_text", "rich_text_subset_v1"] | None = None  # description
    datetime_policy: Literal["project_local_date"] | None = None  # due_date stored remotely as a datetime
    identity_map: dict[str, str] = Field(
        default_factory=dict
    )  # assignee: confirmed remote user id → SKH user id


class ApprovedDefault(_Frozen):
    """A remote value SKH cannot derive (a required custom field): allowed only for a field the verified schema
    declares required, and only with the owner's approval recorded."""

    value: str = Field(min_length=1, max_length=200)
    approved_by: str = Field(min_length=1, max_length=120)
    approved_at: str = Field(min_length=1, max_length=40)


class MappingProfile(_Frozen):
    schema_id: Literal["skh.tracker.mapping/1"] = SCHEMA_ID
    adapter_kind: Literal["FAKE_ONLY"]  # M11-A: synthetic trackers only
    unit_type_id: str = Field(min_length=1, max_length=120)
    fields: dict[SyncField, FieldRule] = Field(default_factory=dict)
    remote_defaults: dict[str, ApprovedDefault] = Field(default_factory=dict)
    transition_defaults: dict[str, dict[str, ApprovedDefault]] = Field(default_factory=dict)
    archive_policy: Literal["flag_only"] = "flag_only"

    def rule(self, name: SyncField) -> FieldRule:
        return self.fields.get(name) or FieldRule()

    def synced(self, direction: frozenset[FieldPolicy]) -> list[SyncField]:
        return [name for name in SYNC_FIELDS if self.rule(name).policy in direction]

    def canonical_json(self) -> str:
        return json.dumps(
            self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )

    @property
    def hash(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


@dataclass
class ProfileReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    lossiness: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


_FIELD_TYPES: dict[str, tuple[str, ...]] = {
    "title": ("string", "plain_text"),
    "description": ("plain_text", "rich_text"),
    "priority": ("enum",),
    "due_date": ("date", "datetime"),
    "assignee": ("user",),
    "plan": ("date",),
}


def _many_to_one(mapping: dict[str, str]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = defaultdict(list)
    for remote, local in mapping.items():
        groups[local].append(remote)
    return {local: sorted(remotes) for local, remotes in groups.items() if len(remotes) > 1}


def referenced_remote_fields(profile: MappingProfile) -> set[str]:
    """Every remote field the profile reads or writes — the only remote data the integration may store."""
    names: set[str] = set(profile.remote_defaults)
    for name in SYNC_FIELDS:
        rule = profile.rule(name)
        if rule.policy == FieldPolicy.local_only:
            continue
        names.update(n for n in (rule.remote, rule.remote_finish) if n)
    for fields in profile.transition_defaults.values():
        names.update(fields)
    return names


def validate_profile(
    profile: MappingProfile, schema: RemoteSchema, workflow: WorkflowDescriptor
) -> ProfileReport:
    """Dry-run of a profile against the CURRENT remote schema and workflow: what is uncovered, unknown, lossy or
    ambiguous. A profile with errors is never approved; warnings and lossiness are shown to the person."""
    report = ProfileReport()
    if profile.unit_type_id != schema.unit_type_id or profile.unit_type_id != workflow.unit_type_id:
        report.errors.append("unit_type: профиль относится к другому типу задач")
    mapped_remote: set[str] = set()
    for name in SYNC_FIELDS:
        rule = profile.rule(name)
        if rule.policy in (FieldPolicy.local_only, FieldPolicy.remote_mirror):
            continue
        if name == "status":
            _check_status(rule, workflow, report)
            continue
        if rule.remote is None:
            report.errors.append(f"{name}: не указано удалённое поле")
            continue
        remotes = [rule.remote] + ([rule.remote_finish] if name == "plan" and rule.remote_finish else [])
        if name == "plan" and rule.remote_finish is None:
            report.errors.append("plan: не указано удалённое поле окончания (включительно)")
        for remote_name in remotes:
            remote = schema.field(remote_name)
            if remote is None:
                report.errors.append(f"{name}: удалённого поля {remote_name} нет в схеме")
                continue
            mapped_remote.add(remote_name)
            if remote.type not in _FIELD_TYPES[name]:
                report.errors.append(f"{name}: тип поля {remote_name} ({remote.type}) не подходит")
            if rule.policy in OUTBOUND and remote.read_only:
                report.errors.append(f"{name}: поле {remote_name} только для чтения, запись невозможна")
            if name == "due_date" and remote.type == "datetime" and rule.datetime_policy is None:
                report.errors.append(
                    f"due_date: поле {remote_name} хранит datetime — нужна явная date_policy"
                )
            if name == "title" and remote.max_length is not None and remote.max_length < 200:
                report.lossiness.append(
                    f"title: удалённый предел {remote.max_length} символов < 200 в SKH — длинные названия блокируются, "
                    "не обрезаются"
                )
            if name == "description" and rule.format is None:
                report.errors.append(
                    "description: не указан формат текста (plain_text / rich_text_subset_v1)"
                )
        if name == "priority" and rule.remote is not None:
            _check_enum(name, rule, schema, report)
        if name == "assignee":
            reverse = _many_to_one(rule.identity_map)
            for local, remotes in reverse.items():
                report.errors.append(
                    f"assignee: SKH-пользователю {local} сопоставлено несколько удалённых: {remotes}"
                )
    for remote_field in schema.fields:
        if (
            remote_field.required_on_create
            and remote_field.name not in mapped_remote
            and remote_field.name not in profile.remote_defaults
        ):
            report.errors.append(
                f"обязательное при создании поле {remote_field.name} не сопоставлено и не имеет одобренного значения"
            )
    for default_name, default in profile.remote_defaults.items():
        target = schema.field(default_name)
        if target is None or not target.required_on_create:
            report.errors.append(
                f"remote_defaults: поле {default_name} не объявлено обязательным в проверенной схеме"
            )
        elif target.values and default.value not in target.values:
            report.errors.append(
                f"remote_defaults: значение {default.value} не входит в допустимые для {default_name}"
            )
    for action in workflow.actions:
        given = profile.transition_defaults.get(action.code, {})
        missing = [f for f in action.required_fields if f not in given]
        if missing:
            report.warnings.append(
                f"действие {action.code} требует {', '.join(missing)}: без одобренного значения переход будет "
                "заблокирован (workflow_blocked)"
            )
    return report


def _check_status(rule: FieldRule, workflow: WorkflowDescriptor, report: ProfileReport) -> None:
    for remote, local in rule.from_remote.items():
        if remote not in workflow.states:
            report.errors.append(f"status: состояния {remote} нет в workflow")
        if local not in SKH_STATUSES:
            report.errors.append(f"status: {local} не статус SKH")
    for local, remote in rule.to_remote.items():
        if local not in SKH_STATUSES or remote not in workflow.states:
            report.errors.append(f"status: неверная цель {local} → {remote}")
    for state in workflow.states:
        if state not in rule.from_remote:
            report.warnings.append(
                f"status: состояние {state} не сопоставлено — входящее значение уйдёт в mapping_required"
            )
    for local, remotes in _many_to_one(rule.from_remote).items():
        report.lossiness.append(f"status: {', '.join(remotes)} → {local} (обратное направление неоднозначно)")
    for local in SKH_STATUSES:
        preimages = [r for r, v in rule.from_remote.items() if v == local]
        if local not in rule.to_remote and len(preimages) != 1:
            report.warnings.append(
                f"status: для {local} нет однозначной цели — запись потребует решения человека"
            )


def _check_enum(name: str, rule: FieldRule, schema: RemoteSchema, report: ProfileReport) -> None:
    remote = schema.field(rule.remote or "")
    if remote is None:
        return
    allowed_local = SKH_PRIORITIES
    for value, local in rule.from_remote.items():
        if value not in remote.values:
            report.errors.append(f"{name}: значения {value} нет в схеме")
        if local not in allowed_local:
            report.errors.append(f"{name}: {local} не значение SKH")
    for local, value in rule.to_remote.items():
        if value not in remote.values or local not in allowed_local:
            report.errors.append(f"{name}: неверная цель {local} → {value}")
    for value in remote.values:
        if value not in rule.from_remote:
            report.warnings.append(
                f"{name}: значение {value} не сопоставлено — входящее уйдёт в mapping_required"
            )
    for local, values in _many_to_one(rule.from_remote).items():
        report.lossiness.append(f"{name}: {', '.join(values)} → {local} (обратное направление неоднозначно)")
