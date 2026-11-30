"""`TrackerPort`: the abstract capability port of an external task tracker (M11). NOT a SberTrack REST contract:
real endpoints, payloads, auth and id formats stay UNKNOWN until a confirmed OpenAPI of a concrete installation (M11-B).

The adapter knows nothing about SKH documents, UI, Gantt or local UUID keys; every integration decision is taken
above it (`skh_tracker_sync.engine`). Asynchronous, like the other network adapters of the application."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from skh_tracker_sync.models import (
    CapabilityDescriptor,
    ChangePage,
    JsonValue,
    RemoteCreateCommand,
    RemoteSchema,
    RemoteScope,
    RemoteSpace,
    RemoteTaskSnapshot,
    RemoteUnitType,
    ScanPage,
    WorkflowDescriptor,
)


class TrackerPort(Protocol):
    async def capabilities(self) -> CapabilityDescriptor: ...

    async def list_spaces(self) -> list[RemoteSpace]: ...

    async def list_unit_types(self, space_id: str) -> list[RemoteUnitType]: ...

    async def schema(self, space_id: str, unit_type_id: str) -> RemoteSchema: ...

    async def workflow(self, space_id: str, unit_type_id: str) -> WorkflowDescriptor: ...

    async def list_changes(self, scope: RemoteScope, checkpoint: str | None) -> ChangePage:
        """Only when `capabilities().supports("list_changes")`; otherwise raises `Unsupported`."""
        ...

    async def scan_scope(self, scope: RemoteScope, cursor: str | None) -> ScanPage: ...

    async def get_task(self, remote_task_id: str) -> RemoteTaskSnapshot: ...

    async def create_task(
        self, command: RemoteCreateCommand, operation_key: str | None
    ) -> RemoteTaskSnapshot: ...

    async def update_fields(
        self, remote_task_id: str, patch: Mapping[str, JsonValue], expected_revision: str | None
    ) -> RemoteTaskSnapshot: ...

    async def transition(
        self,
        remote_task_id: str,
        action_code: str,
        arguments: Mapping[str, JsonValue],
        expected_revision: str | None,
    ) -> RemoteTaskSnapshot: ...

    async def find_by_operation_key(self, operation_key: str) -> RemoteTaskSnapshot | None:
        """Only when `capabilities().supports("find_by_operation_key")`; otherwise raises `Unsupported`."""
        ...
