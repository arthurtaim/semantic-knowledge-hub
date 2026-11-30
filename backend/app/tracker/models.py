"""Value types of the tracker port (M11). They describe a remote tracker in the abstract — capabilities, spaces,
unit types, field schemas, workflow actions and opaque task snapshots — never a concrete vendor's HTTP payloads."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

JsonValue = Any


def fingerprint(payload: Any) -> str:
    """A stable short hash of a JSON-compatible structure (schema, workflow, snapshot, capability set)."""
    data = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:32]


class CapabilityState(StrEnum):
    supported = "supported"
    unsupported = "unsupported"
    unknown = "unknown"
    requires_permission = "requires_permission"


# Every capability the engine may ask about. A name missing from a descriptor is UNKNOWN, never SUPPORTED.
CAPABILITY_NAMES = (
    "create",
    "update_fields",
    "transition",
    "get_task",
    "scan_scope",
    "list_changes",
    "pagination",
    "cas",
    "idempotency_key",
    "find_by_operation_key",
    "webhooks",
    "list_users",
    "link_tasks",
)


@dataclass(frozen=True)
class Capability:
    state: CapabilityState
    evidence: str | None = None
    limits: dict[str, int | str] = field(default_factory=dict)


@dataclass(frozen=True)
class CapabilityDescriptor:
    adapter: str
    fake_only: bool
    capabilities: dict[str, Capability]
    schema_version: str | None = None

    def state(self, name: str) -> CapabilityState:
        found = self.capabilities.get(name)
        return found.state if found is not None else CapabilityState.unknown

    def supports(self, name: str) -> bool:
        return self.state(name) == CapabilityState.supported

    def to_dict(self) -> dict[str, Any]:
        return {
            "adapter": self.adapter,
            "fake_only": self.fake_only,
            "schema_version": self.schema_version,
            "capabilities": {
                name: {"state": self.state(name).value, "evidence": cap.evidence, "limits": cap.limits}
                for name, cap in sorted(self.capabilities.items())
            }
            | {
                name: {"state": CapabilityState.unknown.value, "evidence": None, "limits": {}}
                for name in CAPABILITY_NAMES
                if name not in self.capabilities
            },
        }

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.to_dict())


@dataclass(frozen=True)
class RemoteSpace:
    id: str
    code: str
    title: str


@dataclass(frozen=True)
class RemoteUnitType:
    id: str
    title: str


# Remote field types the mapping engine understands; anything else is `opaque` (mirrored, never written).
FIELD_TYPES = ("string", "plain_text", "rich_text", "enum", "date", "datetime", "user", "opaque")


@dataclass(frozen=True)
class RemoteField:
    name: str
    type: str
    required_on_create: bool = False
    max_length: int | None = None
    values: tuple[str, ...] = ()
    read_only: bool = False


@dataclass(frozen=True)
class RemoteSchema:
    space_id: str
    unit_type_id: str
    version: str
    fields: tuple[RemoteField, ...]

    def field(self, name: str) -> RemoteField | None:
        return next((f for f in self.fields if f.name == name), None)

    @property
    def fingerprint(self) -> str:
        return fingerprint(asdict(self))


@dataclass(frozen=True)
class WorkflowAction:
    """An action from ONE concrete state (not a target status): `code` moves `source` → `target`."""

    code: str
    source: str
    target: str
    required_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class WorkflowDescriptor:
    space_id: str
    unit_type_id: str
    version: str
    states: tuple[str, ...]
    initial: str
    actions: tuple[WorkflowAction, ...]

    def actions_from(self, state: str) -> list[WorkflowAction]:
        return [a for a in self.actions if a.source == state]

    @property
    def fingerprint(self) -> str:
        return fingerprint(asdict(self))


@dataclass(frozen=True)
class RemoteTaskSnapshot:
    """An opaque external record. Ids and codes are strings even when a tracker uses numbers; `updated_at` is never
    treated as a monotonic revision."""

    remote_task_id: str
    remote_code: str | None
    space_id: str
    unit_type_id: str
    state: str
    revision: str | None
    updated_at: str | None
    fields: dict[str, JsonValue]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RemoteTaskSnapshot:
        return cls(
            remote_task_id=str(data["remote_task_id"]),
            remote_code=data.get("remote_code"),
            space_id=str(data["space_id"]),
            unit_type_id=str(data["unit_type_id"]),
            state=str(data["state"]),
            revision=data.get("revision"),
            updated_at=data.get("updated_at"),
            fields=dict(data.get("fields") or {}),
        )

    @property
    def fingerprint(self) -> str:
        return fingerprint(
            {"space": self.space_id, "type": self.unit_type_id, "state": self.state, "fields": self.fields}
        )

    def redacted(self, allowed: frozenset[str] | set[str]) -> RemoteTaskSnapshot:
        """The same snapshot with only the allowed remote fields (nothing else of a remote task is stored)."""
        return RemoteTaskSnapshot(
            remote_task_id=self.remote_task_id,
            remote_code=self.remote_code,
            space_id=self.space_id,
            unit_type_id=self.unit_type_id,
            state=self.state,
            revision=self.revision,
            updated_at=self.updated_at,
            fields={k: v for k, v in self.fields.items() if k in allowed},
        )


@dataclass(frozen=True)
class RemoteScope:
    space_id: str
    unit_type_ids: tuple[str, ...]


@dataclass(frozen=True)
class RemoteChange:
    event_id: str
    remote_task_id: str
    snapshot: RemoteTaskSnapshot | None  # None with deleted=True
    deleted: bool = False


@dataclass(frozen=True)
class ChangePage:
    changes: tuple[RemoteChange, ...]
    checkpoint: str | None
    has_more: bool


@dataclass(frozen=True)
class ScanPage:
    items: tuple[RemoteTaskSnapshot, ...]
    cursor: str | None  # None: the scan of the scope is complete


@dataclass(frozen=True)
class RemoteCreateCommand:
    space_id: str
    unit_type_id: str
    fields: dict[str, JsonValue]
