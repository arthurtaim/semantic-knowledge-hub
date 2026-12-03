"""`TrackerObserver` — the M11 implementation of the WorkService task-write seam (app/work/observer.py).

Called by `WorkService._audit` inside the task's own transaction:

- a change by a person / AI plan / change-set (origin SKH) → one `work_sync_outbox` row per bound connection
  that should publish it (the TRANSACTIONAL OUTBOX: same file, same transaction as the task row);
- an inbound change by the integration principal of connection C → C's link, last common state, snapshot and inbox
  mark are written atomically with the task; NO outbox row for C (no echo), but other connections bound to the same
  project get one (A → SKH → B relay).

It never calls WorkService and never writes the work audit, so it cannot recurse; any exception rolls the task
change back. Pre-existing tasks that were not explicitly selected for export never produce a `create` (owner req. 7):
only tasks created after activation do, and demo (seed) tasks never do."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from app.work import store as work_store
from app.work.observer import TaskWriteEvent
from app.work.permissions import WorkPrincipal
from skh_tracker_sync import store as tstore
from skh_tracker_sync.mapping import local_values
from skh_tracker_sync.models import RemoteTaskSnapshot
from skh_tracker_sync.profile import OUTBOUND

OPERATIONS = {
    "task_created": "create",
    "task_updated": "update",
    "schedule_applied": "update",
    "task_archived": "archive",
    "task_restored": "restore",
}
# Changes are queued while a binding is paused (nothing is lost); a draft or disabled binding queues nothing.
ENQUEUE_STATES = ("active", "paused", "paused_schema_changed")
SNAPSHOT_MAX_BYTES = 32 * 1024


@dataclass(frozen=True)
class InboundContext:
    """What the sync engine hands the observer for ONE inbound WorkService write."""

    connection_id: str
    binding_id: str
    lease_name: str
    lease_token: int
    kind: Literal["create", "update"]
    snapshot: RemoteTaskSnapshot
    profile_id: str
    unit_type_id: str
    raw: dict[str, Any]  # SKH field → raw remote value of every field whose baseline is refreshed
    fields: tuple[str, ...]  # the baseline fields to refresh
    inbox_id: str | None = None
    link_id: str | None = None
    remote_url: str | None = None


def bounded_snapshot(snapshot: RemoteTaskSnapshot) -> str:
    """The stored snapshot is integration data (never written back) and size-capped: the largest fields are omitted
    first and named, so nothing is silently presented as complete."""
    data = snapshot.to_dict()
    text = tstore.dumps(data)
    omitted: list[str] = []
    fields: dict[str, Any] = dict(data["fields"])
    while len(text.encode("utf-8")) > SNAPSHOT_MAX_BYTES and fields:
        largest = max(fields, key=lambda k: len(tstore.dumps(fields[k])))
        omitted.append(largest)
        del fields[largest]
        text = tstore.dumps({**data, "fields": fields, "omitted_fields": sorted(omitted)})
    return text


class TrackerObserver:
    def __init__(self, now: Callable[[], datetime]) -> None:
        self.now = now

    # --- authorization of the integration principal ---------------------------------------------------------
    def authorize(self, conn: sqlite3.Connection, principal: WorkPrincipal, project_id: str) -> bool:
        actor = principal.integration
        if actor is None:
            return False
        binding = tstore.binding_for(conn, actor.connection_id, project_id)
        connection = tstore.get_connection(conn, actor.connection_id)
        return (
            binding is not None
            and connection is not None
            and binding["state"] == "active"
            and binding["direction"] in ("bidirectional", "inbound_only")
            and connection["state"] == "active"
            and connection["mode"] == "fake_write"
        )

    # --- the seam ---------------------------------------------------------------------------------------------
    def task_written(self, conn: sqlite3.Connection, event: TaskWriteEvent) -> None:
        task = work_store.get_task(conn, event.task_id)
        if task is None:  # pragma: no cover - _audit runs after the write
            raise RuntimeError("task_written without the task row")
        actor = event.principal.integration
        if actor is not None:
            if (
                not isinstance(actor.context, InboundContext)
                or actor.context.connection_id != actor.connection_id
            ):
                raise RuntimeError(
                    "an integration write needs its sync context"
                )  # refuse: rolls the write back
            self._record_inbound(conn, event, task, actor.context)
        operation = OPERATIONS.get(event.operation)
        if operation is None:
            return
        local = local_values(task)
        for binding in tstore.bindings_for_project(conn, event.project_id, ENQUEUE_STATES):
            if actor is not None and binding["connection_id"] == actor.connection_id:
                continue  # never echo a change back to the tracker it came from
            if binding["direction"] == "inbound_only":
                continue
            link = tstore.link_for_task(conn, binding["connection_id"], task["id"])
            if (
                link is None
                and operation == "update"
                and tstore.revive_excluded_create(conn, binding["connection_id"], task["id"], event.at)
            ):
                continue  # excluded from its group earlier, edited now: its create goes out on its own
            create_waiting = link is None and tstore.has_waiting_create(
                conn, binding["connection_id"], task["id"]
            )
            if link is None and not create_waiting:
                if operation != "create" or not binding["auto_export_new"] or task["is_demo"]:
                    continue  # an unlinked pre-existing task, or a demo task: never exported implicitly
                unit_type = binding["create_unit_type_id"]
            elif link is None:
                unit_type = binding[
                    "create_unit_type_id"
                ]  # an edit while its create is still queued: keep it
            elif link["sync_state"] == "detached":
                continue
            else:
                unit_type = link["unit_type_id"]
            found = tstore.approved_profile(conn, binding["id"], unit_type)
            allowed = found[1].synced(OUTBOUND) if found is not None else []
            if operation == "update":
                base_local = tstore.baseline(link)[0] if link is not None else {}
                waiting = tstore.waiting_outbox_payload(conn, binding["connection_id"], task["id"])
                # changed = differs from the last common state AND from what is still WAITING to be sent (no
                # duplicates while a change waits; an inbound value that refreshed the baseline is not «changed»;
                # a value equal to something sent long ago IS a change)
                changed = [
                    name
                    for name in allowed
                    if (link is None or local[name] != base_local.get(name))
                    and (waiting is None or local[name] != waiting.get(name))
                ]
                if not changed:
                    continue  # e.g. ordering, estimate, a local-only field, an already queued value
            else:
                changed = list(allowed)
            tstore.insert_outbox(
                conn,
                {
                    "created_at": event.at,
                    "connection_id": binding["connection_id"],
                    "binding_id": binding["id"],
                    "project_id": event.project_id,
                    "task_id": task["id"],
                    "task_version": int(task["version"]),
                    "operation": operation,
                    "fields_json": tstore.dumps(changed),
                    "payload_json": tstore.dumps({name: local[name] for name in allowed}),
                    "correlation_id": event.correlation_id,
                    "group_key": event.correlation_id if event.grouped else None,
                    "actor_id": event.principal.user.user_id,
                    "relay_from": actor.connection_id if actor is not None else None,
                    "profile_id": found[0]["id"] if found is not None else None,
                    "state": "pending",
                    "next_attempt_at": event.at,
                },
            )

    def _record_inbound(
        self, conn: sqlite3.Connection, event: TaskWriteEvent, task: sqlite3.Row, ctx: InboundContext
    ) -> None:
        tstore.assert_lease(
            conn, ctx.lease_name, ctx.lease_token, self.now()
        )  # a fenced-off worker commits nothing
        local = local_values(task)
        at = event.at
        if ctx.kind == "create":
            link_id = work_store.new_id()
            tstore.insert_link(
                conn,
                {
                    "id": link_id,
                    "connection_id": ctx.connection_id,
                    "binding_id": ctx.binding_id,
                    "project_id": event.project_id,
                    "task_id": task["id"],
                    "remote_space_id": ctx.snapshot.space_id,
                    "remote_task_id": ctx.snapshot.remote_task_id,
                    "remote_code": ctx.snapshot.remote_code,
                    "remote_url": ctx.remote_url,
                    "unit_type_id": ctx.unit_type_id,
                    "origin": "remote_import",
                    "profile_id": ctx.profile_id,
                    "sync_state": "linked",
                    "last_local_version": int(task["version"]),
                    "last_remote_revision": ctx.snapshot.revision,
                    "last_common_local_json": tstore.dumps({f: local[f] for f in ctx.fields}),
                    "last_common_remote_json": tstore.dumps({f: ctx.raw.get(f) for f in ctx.fields}),
                    "last_synced_at": at,
                    "created_at": at,
                    "updated_at": at,
                },
            )
        else:
            link = tstore.get_link(conn, ctx.link_id or "")
            if link is None or link["task_id"] != task["id"] or link["connection_id"] != ctx.connection_id:
                raise RuntimeError("inbound update for a link of another task or connection")
            link_id = link["id"]
            base_local, base_remote = tstore.merge_baseline(link, local, ctx.raw, ctx.fields)
            tstore.update_link(
                conn,
                link_id,
                {
                    "last_common_local_json": base_local,
                    "last_common_remote_json": base_remote,
                    "last_local_version": int(task["version"]),
                    "last_remote_revision": ctx.snapshot.revision,
                    "last_synced_at": at,
                    "updated_at": at,
                    "version": int(link["version"]) + 1,
                },
            )
        tstore.put_snapshot(conn, link_id, bounded_snapshot(ctx.snapshot), ctx.snapshot.fingerprint, at)
        if ctx.inbox_id is not None:
            tstore.set_inbox(
                conn,
                ctx.inbox_id,
                {"state": "applied", "processed_at": at, "task_id": task["id"], "result_code": "applied"},
            )
        tstore.log_event(
            conn,
            at=at,
            actor_id=event.principal.user.user_id,
            connection_id=ctx.connection_id,
            binding_id=ctx.binding_id,
            task_id=task["id"],
            remote_task_id=ctx.snapshot.remote_task_id,
            operation=f"inbound_{ctx.kind}",
            outcome="applied",
            correlation_id=event.correlation_id,
            details={"fields": list(ctx.fields)},
        )
