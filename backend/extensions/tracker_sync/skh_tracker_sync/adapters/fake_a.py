"""«Тестовый трекер A» (FAKE_ONLY): a simple synthetic tracker.

Numeric-string ids (`502`) with codes `ALPHA-502`; one unit type `Task`; status is set directly (every state can
move to every other — modelled as actions `set:<STATE>`); `QUEUED` and `BACKLOG` both exist (a many-to-one case for
SKH `todo`); plain-text description; date-only deadline; optimistic locking by revision (`rev-N`); a cursor change
feed. Not a model of any real product."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from skh_tracker_sync import errors
from skh_tracker_sync.adapters.common import FakeTracker, S, U, cap
from skh_tracker_sync.models import (
    Capability,
    ChangePage,
    RemoteChange,
    RemoteField,
    RemoteSchema,
    RemoteScope,
    RemoteSpace,
    RemoteUnitType,
    WorkflowAction,
    WorkflowDescriptor,
)

STATES = ("QUEUED", "BACKLOG", "ACTIVE", "QA", "CLOSED")
USERS = ("u.alpha.anna", "u.alpha.boris", "u.alpha.zoe")


class FakeTrackerA(FakeTracker):
    adapter_id = "fake_a"
    label = "Тестовый трекер A"
    page_size = 100
    feed_page = 50

    def _spaces(self) -> list[RemoteSpace]:
        return [
            RemoteSpace("sp-alpha", "ALPHA", "Synthetic Alpha"),
            RemoteSpace("sp-alpha-2", "ALPHA2", "Synthetic Alpha 2"),
        ]

    def _unit_types(self, space_id: str) -> list[RemoteUnitType]:
        return [RemoteUnitType("Task", "Task")]

    def _schema(self, space_id: str, unit_type_id: str) -> RemoteSchema:
        if unit_type_id != "Task":
            raise errors.RemoteNotFound("no such unit type")
        return RemoteSchema(
            space_id,
            "Task",
            "1",
            (
                RemoteField("name", "string", required_on_create=True, max_length=180),
                RemoteField("details", "plain_text", max_length=50_000),
                RemoteField("priority", "enum", values=("TRIVIAL", "L", "M", "H", "BLOCKER")),
                RemoteField("deadline", "date"),
                RemoteField("owner", "user", values=USERS),
            ),
        )

    def _workflow(self, space_id: str, unit_type_id: str) -> WorkflowDescriptor:
        actions = tuple(WorkflowAction(f"set:{t}", s, t) for s in STATES for t in STATES if s != t)
        return WorkflowDescriptor(space_id, "Task", "1", STATES, "QUEUED", actions)

    def _capability_map(self) -> dict[str, Capability]:
        return {
            "create": cap(S, "fake A"),
            "update_fields": cap(S, "fake A"),
            "transition": cap(S, "fake A: direct status change modelled as set:<STATE> actions"),
            "get_task": cap(S, "fake A"),
            "scan_scope": cap(S, "fake A", page_size=self.page_size),
            "list_changes": cap(S, "fake A: cursor feed", page_size=self.feed_page),
            "pagination": cap(S, "fake A"),
            "cas": cap(S, "fake A: rev-N precondition"),
            "idempotency_key": cap(U, "fake A: no idempotent create"),
            "webhooks": cap(U, "fake A: no webhooks"),
            "list_users": cap(U, "fake A"),
            "link_tasks": cap(U, "fake A"),
        }

    def _new_identity(self, n: int) -> tuple[str, str]:
        remote_id = str(500 + n)
        return remote_id, f"ALPHA-{remote_id}"

    def _revision(self, record: Mapping[str, Any]) -> str | None:
        return f"rev-{record['rev']}"

    def _check_revision(self, record: Mapping[str, Any], expected: str | None) -> None:
        if expected is not None and expected != self._revision(record):
            raise errors.VersionConflict("revision precondition failed")

    async def list_changes(self, scope: RemoteScope, checkpoint: str | None) -> ChangePage:
        self._enter("list_changes")
        after = int(checkpoint) if checkpoint else 0
        entries = [e for e in self.state["changes"] if int(e[0]) > after]
        page, has_more = entries[: self.feed_page], len(entries) > self.feed_page
        latest: dict[str, list[Any]] = {}
        for entry in page:  # the latest state of each task once per page
            seq, remote_id, deleted, space_id = entry
            record = self.state["tasks"].get(remote_id)
            current_space = record["space_id"] if record else None
            if space_id == scope.space_id or current_space == scope.space_id:
                latest.pop(remote_id, None)
                latest[remote_id] = entry
        changes: list[RemoteChange] = []
        for remote_id, (seq, _, deleted, _) in latest.items():
            record = self.state["tasks"].get(remote_id)
            if deleted or record is None:
                changes.append(RemoteChange(f"{remote_id}@deleted@{seq}", remote_id, None, deleted=True))
            else:
                snapshot = self.snapshot_of(record)
                changes.append(RemoteChange(f"{remote_id}@{snapshot.revision}", remote_id, snapshot))
        last = str(page[-1][0]) if page else checkpoint
        return ChangePage(tuple(changes), last, has_more)
