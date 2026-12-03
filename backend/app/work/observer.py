"""The generic seam of WorkService for an OPTIONAL module (docs/OPTIONAL_MODULES.md): an observer of task writes.
Its one user today is the optional module Tracker Sync (docs/M11_TRACKER_SYNC_ARCHITECTURE.md §1.2); the core never
imports any module — the module attaches its observer when it is enabled.

`WorkService._audit` calls `task_written` for every audited task event (`entity_type == "task"`) ON THE SAME
connection, inside the same `BEGIN IMMEDIATE` transaction, after the task row was written. Whatever the observer
writes (the transactional outbox, inbound bookkeeping) commits or rolls back together with the task change; an
exception from it rolls the whole unit of work back. Without an observer (no module enabled) WorkService behaves
exactly as before M11.

The observer never calls WorkService or writes the work audit itself — so it cannot recurse."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Protocol

from app.work.permissions import WorkPrincipal


@dataclass(frozen=True)
class TaskWriteEvent:
    principal: WorkPrincipal
    operation: str  # task_created · task_updated · task_archived · task_restored · schedule_applied
    task_id: str
    project_id: str
    correlation_id: str | None
    at: str
    # True for an operation that writes SEVERAL tasks in one transaction under one explicit correlation (schedule
    # apply, AI plan apply, change-set apply): the tracker sync checks such a group as a whole (ADR decision 9.5)
    grouped: bool = False


class TaskWriteObserver(Protocol):
    def task_written(self, conn: sqlite3.Connection, event: TaskWriteEvent) -> None: ...

    def authorize(self, conn: sqlite3.Connection, principal: WorkPrincipal, project_id: str) -> bool:
        """Whether an integration principal may write tasks of this project NOW (an active binding of its
        connection that allows inbound changes)."""
        ...
