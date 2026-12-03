"""Shared harness of the synthetic trackers (FAKE_ONLY): fault injection, call counters, validation of field values
against the fake's own schema, optional JSON persistence and «remote user» hooks for tests and the local demo.

The two trackers built on it (`alpha.py`, `bravo.py`) model DIFFERENT remote systems — ids, spaces, field names,
workflows, paging, revisions and capabilities — and know nothing about SKH. Nothing here talks to a network."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

from skh_tracker_sync import errors
from skh_tracker_sync.models import (
    Capability,
    CapabilityDescriptor,
    CapabilityState,
    ChangePage,
    JsonValue,
    RemoteCreateCommand,
    RemoteField,
    RemoteSchema,
    RemoteScope,
    RemoteSpace,
    RemoteTaskSnapshot,
    RemoteUnitType,
    ScanPage,
    WorkflowAction,
    WorkflowDescriptor,
)

S, U = CapabilityState.supported, CapabilityState.unsupported
EPOCH = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)


@dataclass
class _Fault:
    method: str
    error: errors.TrackerError
    after_write: bool
    times: int


class FaultPlan:
    """Deterministic fault injection: the next call(s) of `method` raise `error` — before the write (nothing
    changes remotely) or after it (the write happened, the answer is lost)."""

    def __init__(self) -> None:
        self._faults: list[_Fault] = []

    def inject(
        self, method: str, error: errors.TrackerError, *, after_write: bool = False, times: int = 1
    ) -> None:
        self._faults.append(_Fault(method, error, after_write, times))

    def clear(self) -> None:
        self._faults.clear()

    def _take(self, method: str, after_write: bool) -> errors.TrackerError | None:
        for fault in self._faults:
            if fault.method == method and fault.after_write == after_write:
                fault.times -= 1
                if fault.times <= 0:
                    self._faults.remove(fault)
                return fault.error
        return None

    def before(self, method: str) -> None:
        error = self._take(method, False)
        if error is not None:
            raise error

    def after(self, method: str) -> None:
        error = self._take(method, True)
        if error is not None:
            raise error


def cap(state: CapabilityState, evidence: str, **limits: int | str) -> Capability:
    return Capability(state, evidence, dict(limits))


class FakeTracker:
    """Base of a synthetic tracker. Subclasses define the remote model; this class keeps the state and harness."""

    adapter_id: ClassVar[str]
    label: ClassVar[str]
    page_size: ClassVar[int]

    def __init__(self, *, state_path: Path | None = None, find_by_operation_key: bool = False) -> None:
        self.faults = FaultPlan()
        self.calls: Counter[str] = Counter()
        self.find_by_key_enabled = find_by_operation_key
        self._path = state_path
        self.state: dict[str, Any] = {
            "tasks": {},
            "order": [],
            "counter": 0,
            "clock": 0,
            "schema_bump": 0,
            "changes": [],
        }
        if state_path is not None and state_path.is_file():
            self.state = json.loads(state_path.read_text(encoding="utf-8"))

    # --- the remote model (subclasses) ------------------------------------------------------------------------
    def _spaces(self) -> list[RemoteSpace]:
        raise NotImplementedError

    def _unit_types(self, space_id: str) -> list[RemoteUnitType]:
        raise NotImplementedError

    def _schema(self, space_id: str, unit_type_id: str) -> RemoteSchema:
        raise NotImplementedError

    def _workflow(self, space_id: str, unit_type_id: str) -> WorkflowDescriptor:
        raise NotImplementedError

    def _capability_map(self) -> dict[str, Capability]:
        raise NotImplementedError

    def _new_identity(self, n: int) -> tuple[str, str]:
        raise NotImplementedError

    def _revision(self, record: Mapping[str, Any]) -> str | None:
        raise NotImplementedError

    def _post_functions(self, action: WorkflowAction, record: dict[str, Any]) -> None:
        return None

    # --- harness ----------------------------------------------------------------------------------------------
    def _enter(self, method: str) -> None:
        self.calls[method] += 1
        self.faults.before(method)

    def _tick(self) -> str:
        self.state["clock"] += 1
        return (EPOCH + timedelta(minutes=int(self.state["clock"]))).isoformat()

    def _save(self) -> None:
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(
                json.dumps(self.state, ensure_ascii=False, sort_keys=True), encoding="utf-8"
            )

    def _record_change(self, remote_id: str, space_id: str, deleted: bool = False) -> None:
        self.state["changes"].append([len(self.state["changes"]) + 1, remote_id, deleted, space_id])

    def _record(self, remote_id: str) -> dict[str, Any]:
        record = self.state["tasks"].get(remote_id)
        if record is None:
            raise errors.RemoteNotFound("no such task")
        return dict(record)

    def snapshot_of(self, record: Mapping[str, Any]) -> RemoteTaskSnapshot:
        return RemoteTaskSnapshot(
            remote_task_id=record["id"],
            remote_code=record["code"],
            space_id=record["space_id"],
            unit_type_id=record["unit_type_id"],
            state=record["state"],
            revision=self._revision(record),
            updated_at=record["updated_at"],
            fields=dict(record["fields"]),
        )

    def _space_ids(self) -> set[str]:
        return {s.id for s in self._spaces()}

    def _validate(self, schema: RemoteSchema, values: Mapping[str, JsonValue], creating: bool) -> None:
        for name, value in values.items():
            spec = schema.field(name)
            if spec is None:
                raise errors.RemoteValidationError(f"unknown field {name}")
            if spec.read_only:
                raise errors.RemoteValidationError(f"read-only field {name}")
            _check_value(spec, value)
        if creating:
            missing = [
                f.name for f in schema.fields if f.required_on_create and values.get(f.name) in (None, "")
            ]
            if missing:
                raise errors.RemoteValidationError(f"required on create: {', '.join(missing)}")

    def _write(self, record: dict[str, Any], change_space: str | None = None) -> RemoteTaskSnapshot:
        record["rev"] = int(record.get("rev", 0)) + 1
        record["updated_at"] = self._tick()
        self.state["tasks"][record["id"]] = record
        self._record_change(record["id"], change_space or record["space_id"])
        self._save()
        return self.snapshot_of(record)

    # --- TrackerPort ------------------------------------------------------------------------------------------
    async def capabilities(self) -> CapabilityDescriptor:
        self._enter("capabilities")
        caps = self._capability_map()
        caps["find_by_operation_key"] = cap(
            S if self.find_by_key_enabled else U,
            "fake: operation-key lookup " + ("on" if self.find_by_key_enabled else "off"),
        )
        return CapabilityDescriptor(self.adapter_id, True, caps, str(self.schema_version))

    @property
    def schema_version(self) -> int:
        return int(self.state.get("schema_bump", 0))

    async def list_spaces(self) -> list[RemoteSpace]:
        self._enter("list_spaces")
        return self._spaces()

    async def list_unit_types(self, space_id: str) -> list[RemoteUnitType]:
        self._enter("list_unit_types")
        if space_id not in self._space_ids():
            raise errors.RemoteNotFound("no such space")
        return self._unit_types(space_id)

    async def schema(self, space_id: str, unit_type_id: str) -> RemoteSchema:
        self._enter("schema")
        return self._with_bump(self._schema(space_id, unit_type_id))

    async def workflow(self, space_id: str, unit_type_id: str) -> WorkflowDescriptor:
        self._enter("workflow")
        return self._workflow(space_id, unit_type_id)

    def _with_bump(self, schema: RemoteSchema) -> RemoteSchema:
        if not self.schema_version:
            return schema
        extra = RemoteField("risk_class", "enum", required_on_create=True, values=("LOW", "HIGH"))
        return RemoteSchema(
            schema.space_id,
            schema.unit_type_id,
            f"{schema.version}+{self.schema_version}",
            (*schema.fields, extra),
        )

    async def list_changes(self, scope: RemoteScope, checkpoint: str | None) -> ChangePage:
        self._enter("list_changes")
        raise errors.Unsupported("this tracker has no change feed")

    async def scan_scope(self, scope: RemoteScope, cursor: str | None) -> ScanPage:
        self._enter("scan_scope")
        offset = int(cursor.split(":", 1)[1]) if cursor else 0
        items = [
            self.snapshot_of(self.state["tasks"][rid])
            for rid in self.state["order"]
            if rid in self.state["tasks"]
            and self.state["tasks"][rid]["space_id"] == scope.space_id
            and self.state["tasks"][rid]["unit_type_id"] in scope.unit_type_ids
        ]
        page = items[offset : offset + self.page_size]
        nxt = offset + self.page_size
        return ScanPage(tuple(page), f"off:{nxt}" if nxt < len(items) else None)

    async def get_task(self, remote_task_id: str) -> RemoteTaskSnapshot:
        self._enter("get_task")
        return self.snapshot_of(self._record(remote_task_id))

    async def create_task(
        self, command: RemoteCreateCommand, operation_key: str | None
    ) -> RemoteTaskSnapshot:
        self._enter("create_task")
        if command.space_id not in self._space_ids():
            raise errors.ScopeViolation("unknown space")
        if command.unit_type_id not in {u.id for u in self._unit_types(command.space_id)}:
            raise errors.RemoteValidationError("unknown unit type")
        schema = self._with_bump(self._schema(command.space_id, command.unit_type_id))
        self._validate(schema, command.fields, creating=True)
        workflow = self._workflow(command.space_id, command.unit_type_id)
        self.state["counter"] += 1
        remote_id, code = self._new_identity(int(self.state["counter"]))
        record = {
            "id": remote_id,
            "code": code,
            "space_id": command.space_id,
            "unit_type_id": command.unit_type_id,
            "state": workflow.initial,
            "fields": dict(command.fields),
            "operation_key": operation_key,
        }
        self.state["order"].append(remote_id)
        snapshot = self._write(record)
        self.faults.after("create_task")
        return snapshot

    def _check_revision(self, record: Mapping[str, Any], expected: str | None) -> None:
        return None  # trackers without CAS ignore the precondition (their capability says so)

    async def update_fields(
        self, remote_task_id: str, patch: Mapping[str, JsonValue], expected_revision: str | None
    ) -> RemoteTaskSnapshot:
        self._enter("update_fields")
        record = self._record(remote_task_id)
        self._check_revision(record, expected_revision)
        schema = self._with_bump(self._schema(record["space_id"], record["unit_type_id"]))
        self._validate(schema, patch, creating=False)
        record["fields"] = {**record["fields"], **patch}
        snapshot = self._write(record)
        self.faults.after("update_fields")
        return snapshot

    async def transition(
        self,
        remote_task_id: str,
        action_code: str,
        arguments: Mapping[str, JsonValue],
        expected_revision: str | None,
    ) -> RemoteTaskSnapshot:
        self._enter("transition")
        record = self._record(remote_task_id)
        self._check_revision(record, expected_revision)
        workflow = self._workflow(record["space_id"], record["unit_type_id"])
        action = next((a for a in workflow.actions_from(record["state"]) if a.code == action_code), None)
        if action is None:
            raise errors.WorkflowBlocked(f"action {action_code} is not available from {record['state']}")
        missing = [f for f in action.required_fields if arguments.get(f) in (None, "")]
        if missing:
            raise errors.RemoteValidationError(f"action {action_code} requires {', '.join(missing)}")
        schema = self._with_bump(self._schema(record["space_id"], record["unit_type_id"]))
        self._validate(schema, {k: v for k, v in arguments.items()}, creating=False)
        record["fields"] = {**record["fields"], **arguments}
        record["state"] = action.target
        self._post_functions(action, record)
        snapshot = self._write(record)
        self.faults.after("transition")
        return snapshot

    async def find_by_operation_key(self, operation_key: str) -> RemoteTaskSnapshot | None:
        self._enter("find_by_operation_key")
        if not self.find_by_key_enabled:
            raise errors.Unsupported("operation-key lookup is not available")
        for record in self.state["tasks"].values():
            if record.get("operation_key") == operation_key:
                return self.snapshot_of(record)
        return None

    # --- «remote users» and administrators (test / demo hooks; never called by the engine) -------------------
    def task_count(self) -> int:
        return len(self.state["tasks"])

    def remote_create(
        self, fields: Mapping[str, JsonValue], *, unit_type_id: str | None = None
    ) -> RemoteTaskSnapshot:
        space = self._spaces()[0]
        unit = unit_type_id or self._unit_types(space.id)[0].id
        self.state["counter"] += 1
        remote_id, code = self._new_identity(int(self.state["counter"]))
        workflow = self._workflow(space.id, unit)
        record = {
            "id": remote_id,
            "code": code,
            "space_id": space.id,
            "unit_type_id": unit,
            "state": workflow.initial,
            "fields": dict(fields),
            "operation_key": None,
        }
        self.state["order"].append(remote_id)
        return self._write(record)

    def remote_edit(
        self, remote_task_id: str, fields: Mapping[str, JsonValue] | None = None, state: str | None = None
    ) -> RemoteTaskSnapshot:
        record = self._record(remote_task_id)
        record["fields"] = {**record["fields"], **(fields or {})}
        if state is not None:
            record["state"] = state
        return self._write(record)

    def remote_delete(self, remote_task_id: str) -> None:
        record = self._record(remote_task_id)
        del self.state["tasks"][remote_task_id]
        self._record_change(remote_task_id, record["space_id"], deleted=True)
        self._save()

    def remote_move(self, remote_task_id: str, space_id: str) -> RemoteTaskSnapshot:
        record = self._record(remote_task_id)
        old = record["space_id"]
        record["space_id"] = space_id
        return self._write(record, change_space=old)

    def bump_schema(self) -> None:
        self.state["schema_bump"] = self.schema_version + 1
        self._save()


def _check_value(spec: RemoteField, value: JsonValue) -> None:
    if value is None:
        return
    if spec.type in ("string", "plain_text", "rich_text", "opaque", "user") and not isinstance(value, str):
        raise errors.RemoteValidationError(f"{spec.name}: text expected")
    if spec.max_length is not None and isinstance(value, str) and len(value) > spec.max_length:
        raise errors.RemoteValidationError(f"{spec.name}: longer than {spec.max_length}")
    if spec.type in ("enum", "user") and spec.values and value not in spec.values:
        raise errors.RemoteValidationError(f"{spec.name}: value not allowed")
    try:
        if spec.type == "date":
            date.fromisoformat(str(value))
        elif spec.type == "datetime" and datetime.fromisoformat(str(value)).tzinfo is None:
            raise errors.RemoteValidationError(f"{spec.name}: offset required")
    except ValueError as exc:
        raise errors.RemoteValidationError(f"{spec.name}: invalid date") from exc
