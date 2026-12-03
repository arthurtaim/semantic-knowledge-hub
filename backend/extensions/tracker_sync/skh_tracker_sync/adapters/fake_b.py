"""«Тестовый трекер B» (FAKE_ONLY): a synthetic tracker with spaces, unit types and a strict workflow.

Opaque ids (`unit-7f2`) with codes `QAX-9002`; unit types `ChangeRequest` (three fields required on create:
`summary`, `unitType`, `service_component`) and `Incident` (for «unknown unit type» cases); status changes ONLY
through actions from the current state (`CREATED → EXECUTING → ACCEPTANCE → FINISHED`, `approve` needs
`resolution_code`, its post-function sets `closed_at` and resets `priority` to `M`); rich-text (HTML subset)
description; datetime deadline with an offset; inclusive planned dates; a decomposition link that is NOT an SKH
parent; no optimistic locking and no change feed — only a paged full scan (2 per page). Not a model of any real
product."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from skh_tracker_sync import errors
from skh_tracker_sync.adapters.common import FakeTracker, S, U, cap
from skh_tracker_sync.models import (
    Capability,
    RemoteField,
    RemoteSchema,
    RemoteSpace,
    RemoteUnitType,
    WorkflowAction,
    WorkflowDescriptor,
)

USERS = ("usr-41a", "usr-77c")


class FakeTrackerB(FakeTracker):
    adapter_id = "fake_b"
    label = "Тестовый трекер B"
    page_size = 2
    # action → field → value set by the workflow itself after the transition (a «post-function»)
    post_functions: dict[str, dict[str, str]] = {"approve": {"priority": "M"}}  # noqa: RUF012 - test-tunable

    def _spaces(self) -> list[RemoteSpace]:
        return [
            RemoteSpace("qa-space-01", "QAX", "Synthetic QA space"),
            RemoteSpace("qa-space-02", "QAY", "Synthetic QA 2"),
        ]

    def _unit_types(self, space_id: str) -> list[RemoteUnitType]:
        return [RemoteUnitType("ChangeRequest", "Change request"), RemoteUnitType("Incident", "Incident")]

    def _schema(self, space_id: str, unit_type_id: str) -> RemoteSchema:
        if unit_type_id == "Incident":
            return RemoteSchema(
                space_id,
                "Incident",
                "3",
                (
                    RemoteField("summary", "string", required_on_create=True, max_length=110),
                    RemoteField("severity", "enum", required_on_create=True, values=("S1", "S2", "S3")),
                ),
            )
        if unit_type_id != "ChangeRequest":
            raise errors.RemoteNotFound("no such unit type")
        return RemoteSchema(
            space_id,
            "ChangeRequest",
            "7",
            (
                RemoteField("summary", "string", required_on_create=True, max_length=110),
                RemoteField("details", "rich_text", max_length=60_000),
                RemoteField("unitType", "enum", required_on_create=True, values=("ChangeRequest",)),
                RemoteField(
                    "service_component",
                    "enum",
                    required_on_create=True,
                    values=("DEMO-COMPONENT", "DEMO-BACKEND"),
                ),
                RemoteField("priority", "enum", values=("L", "M", "H", "BLOCKER")),
                RemoteField("deadline", "datetime"),
                RemoteField("planned_start", "date"),
                RemoteField("planned_finish", "date"),
                RemoteField("assignee", "user", values=USERS),
                RemoteField("sprint", "opaque"),
                RemoteField("resolution_code", "enum", values=("ACCEPTED", "REJECTED")),
                RemoteField("decomposition_parent", "opaque"),
                RemoteField("closed_at", "datetime", read_only=True),
            ),
        )

    def _workflow(self, space_id: str, unit_type_id: str) -> WorkflowDescriptor:
        if unit_type_id == "Incident":
            return WorkflowDescriptor(
                space_id,
                "Incident",
                "3",
                ("OPEN", "CLOSED"),
                "OPEN",
                (WorkflowAction("close", "OPEN", "CLOSED"),),
            )
        return WorkflowDescriptor(
            space_id,
            "ChangeRequest",
            "7",
            ("CREATED", "EXECUTING", "ACCEPTANCE", "FINISHED", "CANCELLED"),
            "CREATED",
            (
                WorkflowAction("start_work", "CREATED", "EXECUTING"),
                WorkflowAction("send_to_acceptance", "EXECUTING", "ACCEPTANCE"),
                WorkflowAction("approve", "ACCEPTANCE", "FINISHED", required_fields=("resolution_code",)),
                WorkflowAction("return_to_work", "ACCEPTANCE", "EXECUTING"),
                WorkflowAction("cancel", "CREATED", "CANCELLED"),
            ),
        )

    def _capability_map(self) -> dict[str, Capability]:
        return {
            "create": cap(S, "fake B"),
            "update_fields": cap(S, "fake B"),
            "transition": cap(S, "fake B: workflow actions only"),
            "get_task": cap(S, "fake B"),
            "scan_scope": cap(S, "fake B: paged full scan", page_size=self.page_size),
            "pagination": cap(S, "fake B"),
            "list_changes": cap(U, "fake B: no change feed"),
            "cas": cap(U, "fake B: no revision precondition"),
            "idempotency_key": cap(U, "fake B"),
        }

    def _new_identity(self, n: int) -> tuple[str, str]:
        return f"unit-{0x7F1 + n:x}", f"QAX-{9001 + n}"

    def _revision(self, record: Mapping[str, Any]) -> str | None:
        return None  # no revisions: conflicts are detected against the last common state only

    def _post_functions(self, action: WorkflowAction, record: dict[str, Any]) -> None:
        if action.code == "approve":
            record["fields"]["closed_at"] = self._tick()
        for name, value in self.post_functions.get(action.code, {}).items():
            record["fields"][name] = value
