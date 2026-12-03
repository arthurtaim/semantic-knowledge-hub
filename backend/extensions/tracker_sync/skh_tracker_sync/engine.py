"""SyncEngine (M11, ADR §2–3, §7): one orchestrator for every tracker — no vendor branches (T05).

A tick of ONE connection, under its lease (fencing token checked inside every write transaction):

1. capabilities; per active binding the schema / workflow fingerprints of every approved profile — a change pauses
   the binding (`paused_schema_changed`, T19) and nothing is applied with the old mapping;
2. recovery: `in_flight` outbox items of a previous lease holder go back to `pending` — except a CREATE whose remote
   outcome is unknown, which becomes `needs_reconciliation` (never a second CREATE, T14);
3. reconciliation by operation key — only when the capability is confirmed;
4. inbound: change feed when supported, else a paged full scan → `tracker_inbox` (deduplicated) + checkpoint in the
   SAME transaction; then each pending event through the MappingEngine and WorkService (integration principal);
5. outbound: each task with due outbox items: read the current remote state, three-way compare, write fields, ONE
   workflow action at most, read-after-write, refresh the last common state.

Everything a person must decide becomes a `tracker_conflicts` row; nothing is resolved by «last write wins»."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import partial
from typing import Any, TypeVar

from pydantic import ValidationError

from app.domain.models import UserContext
from app.errors import ApiError
from app.work import store as work_store
from app.work.models import TaskCreate, TaskUpdate
from app.work.permissions import IntegrationActor, WorkPrincipal
from app.work.service import WorkService
from skh_tracker_sync import errors as terr
from skh_tracker_sync import store as tstore
from skh_tracker_sync.mapping import (
    Issue,
    local_values,
    plan_create,
    plan_inbound,
    plan_update,
    project_inbound,
    remote_raw,
)
from skh_tracker_sync.models import (
    CapabilityDescriptor,
    RemoteCreateCommand,
    RemoteSchema,
    RemoteScope,
    RemoteTaskSnapshot,
    WorkflowDescriptor,
)
from skh_tracker_sync.observer import InboundContext, bounded_snapshot
from skh_tracker_sync.port import TrackerPort
from skh_tracker_sync.profile import INBOUND, OUTBOUND, MappingProfile, referenced_remote_fields

logger = logging.getLogger("skh.tracker.engine")
RESOLUTION_MARK = "__resolution__"  # a last-common value that differs from anything real: «this side changed»

T = TypeVar("T")
MAX_FEED_PAGES = 20
RETENTION_DAYS = 7  # sent outbox items and processed inbox snapshots are kept this long
MAX_SCAN_PAGES = 200
SCOPE_KEY = "main"
HELD_KINDS = (
    "field_conflict",
    "mapping_required",
    "loss_requires_decision",
    "validation_error",
    "workflow_blocked",
    "local_schedule_conflict",
)
# Fields with an open item are held in BOTH directions until a person decides.


def event_identity(binding_id: str, snapshot: RemoteTaskSnapshot) -> str | None:
    """A revisioned snapshot: binding + remote id + revision. Without revisions there is NO stable identity across
    time (a task may return to an earlier state): the caller deduplicates against the LAST observed fingerprint."""
    if snapshot.revision:
        return f"{binding_id}:{snapshot.remote_task_id}@{snapshot.revision}"
    return None


def task_fields(values: Mapping[str, Any]) -> dict[str, Any]:
    """Canonical SKH values → TaskCreate / TaskUpdate field names and types."""
    out: dict[str, Any] = {}
    for name, value in values.items():
        if name == "assignee":
            out["assignee_id"] = value
        elif name == "plan":
            out["start_date"] = date.fromisoformat(value[0]) if value else None
            out["end_exclusive"] = date.fromisoformat(value[1]) if value else None
        elif name == "due_date":
            out["due_date"] = date.fromisoformat(value) if value else None
        else:
            out[name] = value
    return out


@dataclass(frozen=True)
class UnitMapping:
    profile_id: str
    profile: MappingProfile
    schema: RemoteSchema
    workflow: WorkflowDescriptor


@dataclass
class BindingRun:
    row: sqlite3.Row
    timezone: str
    units: dict[str, UnitMapping]
    # every unit type of the space: unmapped ones are polled too, so they are STAGED (T04), never silently ignored
    scope_types: tuple[str, ...] = ()
    # the remote fields the approved profiles reference: nothing else of a remote task is ever stored
    allowed: frozenset[str] = frozenset()

    def redact(self, snapshot: RemoteTaskSnapshot) -> RemoteTaskSnapshot:
        return snapshot.redacted(self.allowed)

    @property
    def id(self) -> str:
        return str(self.row["id"])

    @property
    def space(self) -> str:
        return str(self.row["remote_space_id"])

    @property
    def inbound(self) -> bool:
        return self.row["direction"] in ("bidirectional", "inbound_only")


@dataclass
class TickReport:
    connection_id: str
    acquired: bool = False
    stopped: str | None = None
    outbound: Counter[str] = field(default_factory=Counter)
    inbound: Counter[str] = field(default_factory=Counter)

    @property
    def busy(self) -> bool:
        return bool(sum(self.outbound.values()) + sum(self.inbound.values()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "connection_id": self.connection_id,
            "acquired": self.acquired,
            "stopped": self.stopped,
            "outbound": dict(self.outbound),
            "inbound": dict(self.inbound),
        }


class _Stop(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class _Run:
    connection: sqlite3.Row
    port: TrackerPort
    token: int
    lease_name: str
    report: TickReport
    caps: CapabilityDescriptor | None = None
    bindings: dict[str, BindingRun] = field(default_factory=dict)
    correlation: str | None = None

    @property
    def cid(self) -> str:
        return str(self.connection["id"])


def _group_of(conn: sqlite3.Connection, *, cid: str, task_id: str) -> list[str] | None:
    return tstore.outbox_group_component(conn, cid, task_id)


def _unfinished(conn: sqlite3.Connection, *, cid: str, groups: list[str], task_id: str) -> list[sqlite3.Row]:
    return [
        i
        for key in groups
        for i in tstore.group_items(conn, cid, key)
        if i["task_id"] == task_id and i["state"] not in ("done", "skipped")
    ]


def _hold_rest(conn: sqlite3.Connection, *, cid: str, groups: list[str], rest: list[str]) -> None:
    ids = [
        i["id"]
        for key in groups
        for i in tstore.group_items(conn, cid, key)
        if i["task_id"] in rest and i["state"] == "pending"
    ]
    tstore.set_outbox(
        conn, ids, {"state": "blocked", "last_error_code": tstore.GROUP_BLOCKED, "lease_token": None}
    )


def _summaries(conn: sqlite3.Connection, *, cid: str, groups: list[str]) -> list[dict[str, Any]]:
    return [g for g in tstore.group_summaries(conn, cid) if g["group_key"] in groups]


def _from_preflight_of(item: sqlite3.Row, groups: list[str]) -> bool:
    """An item this unit's own earlier preflight opened: the current preflight re-checks it rather than stopping on it."""
    detail = tstore.loads(item["detail_json"], {})
    return detail.get("group") in groups or bool(set(detail.get("groups") or []) & set(groups))


def _open_items(conn: sqlite3.Connection, link: sqlite3.Row | None, groups: list[str]) -> list[sqlite3.Row]:
    if link is None:
        return []
    return [c for c in tstore.open_conflicts_for_link(conn, link["id"]) if not _from_preflight_of(c, groups)]


class SyncEngine:
    def __init__(
        self,
        work: WorkService,
        ports: Callable[[sqlite3.Row], TrackerPort],
        *,
        now: Callable[[], datetime],
        owner: str,
        lease_ttl: float = 60.0,
        max_attempts: int = 6,
        base_backoff: float = 5.0,
        max_backoff: float = 900.0,
        batch: int = 50,
    ) -> None:
        self.work = work
        self.ports = ports
        self.now = now
        self.owner = owner
        self.lease_ttl = lease_ttl
        self.max_attempts = max_attempts
        self.base_backoff = base_backoff
        self.max_backoff = max_backoff
        self.batch = batch
        self._running: set[str] = (
            set()
        )  # connections ticking in THIS process (a manual sync during the loop's tick)

    # --- db plumbing ------------------------------------------------------------------------------------------
    def _stamp(self) -> str:
        return self.now().isoformat()

    async def _read(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        def run() -> T:
            with self.work.db.read() as conn:
                return fn(conn)

        return await asyncio.to_thread(run)

    async def _tx(self, run: _Run, fn: Callable[[sqlite3.Connection], T]) -> T:
        def go() -> T:
            with self.work.db.write() as conn:
                tstore.assert_lease(conn, run.lease_name, run.token, self.now(), self.lease_ttl)
                return fn(conn)

        return await asyncio.to_thread(go)

    async def _fence(self, run: _Run) -> None:
        """Right before a remote write: still our lease (renewed)? A stalled worker stops HERE, not after writing."""
        await self._tx(run, lambda conn: None)

    def _robot(self, run: _Run, context: InboundContext) -> WorkPrincipal:
        user = UserContext(
            user_id=f"tracker:{run.cid}",
            display_name=f"{run.connection['title']} (синхронизация)",
            is_demo=False,
        )
        return WorkPrincipal(
            user=user, request_id=f"sync:{run.cid}", integration=IntegrationActor(run.cid, context)
        )

    def _backoff(self, attempts: int, retry_after: float | None) -> str:
        delay = min(self.max_backoff, self.base_backoff * 2 ** max(0, attempts - 1))
        if retry_after is not None:
            delay = max(delay, retry_after)
        return (self.now() + timedelta(seconds=delay)).isoformat()

    # --- the tick ---------------------------------------------------------------------------------------------
    async def tick_all(self) -> list[TickReport]:
        ids = await self._read(
            lambda c: [r["id"] for r in tstore.list_connections(c) if r["state"] == "active"]
        )
        return [await self.tick(cid) for cid in ids]

    async def tick(self, connection_id: str) -> TickReport:
        report = TickReport(connection_id)
        if connection_id in self._running:
            report.stopped = "busy"  # the same worker is already ticking this connection: never nest
            return report
        self._running.add(connection_id)
        try:
            return await self._tick(connection_id, report)
        finally:
            self._running.discard(connection_id)

    async def _tick(self, connection_id: str, report: TickReport) -> TickReport:
        name = f"sync:{connection_id}"

        def acquire() -> int | None:
            with self.work.db.write() as conn:
                return tstore.acquire_lease(conn, name, self.owner, self.now(), self.lease_ttl)

        token = await asyncio.to_thread(acquire)
        if token is None:
            return report  # another live worker owns this connection
        report.acquired = True
        try:
            connection = await self._read(lambda c: tstore.get_connection(c, connection_id))
            if connection is None or connection["state"] != "active" or connection["mode"] != "fake_write":
                report.stopped = "connection_inactive"
                return report
            run = _Run(connection, self.ports(connection), token, name, report)
            await self._capabilities(run)
            await self._recover(run)
            await self._load_bindings(run)
            await self._reconcile_uncertain(run)
            for binding in run.bindings.values():
                if binding.inbound:
                    await self._poll(run, binding)
            await self._process_inbox(run)
            await self._detect_drift(run)
            await self._process_outbox(run)
            cutoff = (self.now() - timedelta(days=RETENTION_DAYS)).isoformat()
            await self._tx(run, lambda c: tstore.purge_processed(c, connection_id, cutoff))
            stamp = self._stamp()
            await self._tx(
                run,
                lambda c: tstore.update_connection(
                    c, connection_id, {"last_sync_at": stamp, "last_error_code": None}
                ),
            )
        except tstore.LeaseLost:
            report.stopped = "lease_lost"
        except _Stop as stop:
            report.stopped = stop.reason
        finally:

            def release() -> None:
                with self.work.db.write() as conn:
                    tstore.release_lease(conn, name, token)

            await asyncio.to_thread(release)
        return report

    # --- connection-level -------------------------------------------------------------------------------------
    async def _connection_error(self, run: _Run, error: terr.TrackerError) -> None:
        """401 pauses the connection (no retries with refused credentials); anything else ends the tick quietly."""
        code = error.code
        if isinstance(error, terr.AuthDenied):
            stamp = self._stamp()

            def pause(conn: sqlite3.Connection) -> None:
                tstore.update_connection(
                    conn,
                    run.cid,
                    {
                        "state": "paused_auth",
                        "pause_reason": "auth_denied",
                        "last_error_code": code,
                        "updated_at": stamp,
                        "updated_by": "system:tracker-sync",
                    },
                )
                tstore.log_event(
                    conn,
                    at=stamp,
                    actor_id="system:tracker-sync",
                    connection_id=run.cid,
                    operation="connection_paused",
                    outcome="auth_denied",
                )

            await self._tx(run, pause)
            raise _Stop("auth_denied")
        await self._tx(run, lambda c: tstore.update_connection(c, run.cid, {"last_error_code": code}))
        raise _Stop(code)

    async def _capabilities(self, run: _Run) -> None:
        try:
            caps = await run.port.capabilities()
        except terr.TrackerError as error:
            await self._connection_error(run, error)
            raise  # pragma: no cover - _connection_error always raises
        run.caps = caps
        stamp = self._stamp()
        await self._tx(
            run,
            lambda c: tstore.update_connection(
                c,
                run.cid,
                {
                    "capabilities_json": tstore.dumps(caps.to_dict()),
                    "capabilities_fingerprint": caps.fingerprint,
                    "checked_at": stamp,
                },
            ),
        )

    def _supports(self, run: _Run, name: str) -> bool:
        return run.caps is not None and run.caps.supports(name)

    async def _recover(self, run: _Run) -> None:
        stamp = self._stamp()

        def recover(conn: sqlite3.Connection) -> None:
            orphans = tstore.orphaned_in_flight(conn, run.cid, run.token)
            by_task: dict[str, list[sqlite3.Row]] = {}
            for row in orphans:
                by_task.setdefault(row["task_id"], []).append(row)
            for task_id, rows in by_task.items():
                ids = [r["id"] for r in rows]
                link = tstore.link_for_task(conn, run.cid, task_id)
                if link is not None and link["sync_state"] == "create_pending":
                    # the previous holder may have created the remote object: never create again automatically
                    tstore.update_link(
                        conn, link["id"], {"sync_state": "needs_reconciliation", "updated_at": stamp}
                    )
                    tstore.set_outbox(
                        conn,
                        ids,
                        {
                            "state": "blocked",
                            "last_error_code": "awaiting_reconciliation",
                            "lease_token": None,
                        },
                    )
                    self._conflict(
                        conn,
                        run,
                        link["binding_id"],
                        kind="remote_create_uncertain",
                        link=link,
                        detail={"reason": "worker_lost_lease", "operation_key": link["create_operation_key"]},
                    )
                else:
                    tstore.set_outbox(conn, ids, {"state": "pending", "lease_token": None})
                tstore.log_event(
                    conn,
                    at=stamp,
                    actor_id="system:tracker-sync",
                    connection_id=run.cid,
                    task_id=task_id,
                    operation="recover_in_flight",
                    outcome=str(len(ids)),
                )

        await self._tx(run, recover)

    async def _load_bindings(self, run: _Run) -> None:
        def load(conn: sqlite3.Connection) -> list[tuple[sqlite3.Row, str, list[sqlite3.Row]]]:
            out = []
            for row in tstore.bindings_for_connection(conn, run.cid):
                if row["state"] != "active":
                    continue
                project = work_store.get_project(conn, row["project_id"])
                profiles = [
                    p for p in tstore.profiles_for_binding(conn, row["id"]) if p["state"] == "approved"
                ]
                out.append((row, project["timezone"] if project else "UTC", profiles))
            return out

        for row, timezone, profiles in await self._read(load):
            units: dict[str, UnitMapping] = {}
            usable = True
            for prow in profiles:
                try:
                    schema = await run.port.schema(row["remote_space_id"], prow["unit_type_id"])
                    workflow = await run.port.workflow(row["remote_space_id"], prow["unit_type_id"])
                except terr.TrackerError as error:
                    if isinstance(error, terr.AuthDenied):
                        await self._connection_error(run, error)
                    usable = False
                    break
                if (
                    schema.fingerprint != prow["schema_fingerprint"]
                    or workflow.fingerprint != prow["workflow_fingerprint"]
                ):
                    await self._pause_binding(run, row, prow["unit_type_id"], schema, workflow)
                    usable = False
                    break
                units[prow["unit_type_id"]] = UnitMapping(
                    prow["id"], MappingProfile.model_validate_json(prow["profile_json"]), schema, workflow
                )
            if usable:
                try:
                    types = tuple(t.id for t in await run.port.list_unit_types(row["remote_space_id"]))
                except terr.TrackerError:
                    types = tuple(units)
                run.bindings[row["id"]] = BindingRun(
                    row,
                    timezone,
                    units,
                    tuple(sorted(set(types) | set(units))),
                    frozenset(f for u in units.values() for f in referenced_remote_fields(u.profile)),
                )

    async def _pause_binding(
        self, run: _Run, row: sqlite3.Row, unit: str, schema: RemoteSchema, workflow: WorkflowDescriptor
    ) -> None:
        stamp = self._stamp()

        def pause(conn: sqlite3.Connection) -> None:
            tstore.update_binding(
                conn,
                row["id"],
                {
                    "state": "paused_schema_changed",
                    "pause_reason": f"schema:{unit}",
                    "updated_at": stamp,
                    "updated_by": "system:tracker-sync",
                },
            )
            self._conflict(
                conn,
                run,
                row["id"],
                kind="schema_changed",
                field=unit,
                detail={
                    "unit_type": unit,
                    "schema_version": schema.version,
                    "workflow_version": workflow.version,
                },
            )
            tstore.log_event(
                conn,
                at=stamp,
                actor_id="system:tracker-sync",
                connection_id=run.cid,
                binding_id=row["id"],
                operation="binding_paused",
                outcome="schema_changed",
                details={"unit_type": unit},
            )

        await self._tx(run, pause)
        run.report.inbound["binding_paused"] += 1

    async def _reconcile_uncertain(self, run: _Run) -> None:
        """Automatic only with a CONFIRMED operation-key lookup: found → link; proven absent → create again."""
        if not self._supports(run, "find_by_operation_key"):
            return
        links = await self._read(
            lambda c: [
                row
                for b in run.bindings
                for row in tstore.links_for_binding(c, b)
                if row["sync_state"] == "needs_reconciliation"
            ]
        )
        for link in links:
            if not link["create_operation_key"]:
                continue
            try:
                found = await run.port.find_by_operation_key(link["create_operation_key"])
            except terr.TrackerError:
                continue
            stamp = self._stamp()

            def settle(
                conn: sqlite3.Connection,
                link: sqlite3.Row = link,
                found: RemoteTaskSnapshot | None = found,
                stamp: str = stamp,
            ) -> None:
                items = tstore.outbox_items(conn, run.cid, link["task_id"], ["blocked"])
                for conflict in tstore.open_conflicts_for_link(conn, link["id"]):
                    if conflict["kind"] == "remote_create_uncertain":
                        tstore.close_conflict(
                            conn,
                            conflict["id"],
                            "resolved",
                            "system:tracker-sync",
                            stamp,
                            {"by": "operation_key", "found": found is not None},
                        )
                if found is not None and found.space_id == link["remote_space_id"]:
                    tstore.update_link(
                        conn,
                        link["id"],
                        {
                            "remote_task_id": found.remote_task_id,
                            "remote_code": found.remote_code,
                            "sync_state": "linked",
                            "last_remote_revision": found.revision,
                            "updated_at": stamp,
                        },
                    )
                    tstore.put_snapshot(conn, link["id"], bounded_snapshot(found), found.fingerprint, stamp)
                    tstore.set_outbox(
                        conn, [i["id"] for i in items], {"state": "pending", "next_attempt_at": stamp}
                    )
                    outcome = "linked_by_operation_key"
                elif found is not None:  # it exists — elsewhere: flag it, never create a second one
                    tstore.update_link(
                        conn,
                        link["id"],
                        {
                            "remote_task_id": found.remote_task_id,
                            "remote_code": found.remote_code,
                            "sync_state": "remote_moved",
                            "updated_at": stamp,
                        },
                    )
                    moved = tstore.get_link(conn, link["id"])
                    self._conflict(
                        conn,
                        run,
                        link["binding_id"],
                        kind="remote_moved",
                        link=moved,
                        detail={"to_space": found.space_id, "detected_by": "operation_key"},
                    )
                    outcome = "found_in_other_space"
                else:  # proven absent by a CONFIRMED lookup: a new create is allowed
                    tstore.delete_link(conn, link["id"])
                    tstore.set_outbox(
                        conn, [i["id"] for i in items], {"state": "pending", "next_attempt_at": stamp}
                    )
                    outcome = "absent_by_operation_key"
                tstore.release_held_imports(conn, link["binding_id"], stamp)
                tstore.log_event(
                    conn,
                    at=stamp,
                    actor_id="system:tracker-sync",
                    connection_id=run.cid,
                    task_id=link["task_id"],
                    operation="reconcile_create",
                    outcome=outcome,
                )

            await self._tx(run, settle)
            run.report.outbound["reconciled"] += 1

    # --- conflicts --------------------------------------------------------------------------------------------
    def _conflict(
        self,
        conn: sqlite3.Connection,
        run: _Run,
        binding_id: str,
        *,
        kind: str,
        link: sqlite3.Row | None = None,
        task_id: str | None = None,
        remote_task_id: str | None = None,
        field: str | None = None,
        fields: list[dict[str, Any]] | None = None,
        detail: Mapping[str, Any] | None = None,
        outbox_id: str | None = None,
        inbox_id: str | None = None,
    ) -> None:
        stamp = self._stamp()
        if link is not None:
            binding_id = link["binding_id"]  # never file a link's item under another binding (owner req. 4)
        opened = tstore.open_conflict(
            conn,
            {
                "connection_id": run.cid,
                "binding_id": binding_id,
                "link_id": link["id"] if link is not None else None,
                "task_id": task_id or (link["task_id"] if link is not None else None),
                "remote_task_id": remote_task_id or (link["remote_task_id"] if link is not None else None),
                "kind": kind,
                "field": field,
                "fields_json": tstore.dumps(fields or []),
                "detail_json": tstore.dumps(detail or {}),
                "source_outbox_id": outbox_id,
                "source_inbox_id": inbox_id,
                "created_at": stamp,
            },
        )
        if opened:
            tstore.log_event(
                conn,
                at=stamp,
                actor_id="system:tracker-sync",
                connection_id=run.cid,
                binding_id=binding_id,
                task_id=task_id or (link["task_id"] if link is not None else None),
                remote_task_id=remote_task_id,
                operation="conflict_opened",
                outcome=kind,
                details={"field": field},
            )
        if link is not None:
            self._refresh_link(conn, link["id"])

    def _issue_conflicts(
        self, conn: sqlite3.Connection, run: _Run, binding_id: str, issues: list[Issue], **where: Any
    ) -> None:
        for issue in issues:
            self._conflict(
                conn,
                run,
                binding_id,
                kind=issue.kind,
                field=issue.field,
                detail={"code": issue.code, **issue.detail},
                **where,
            )

    @staticmethod
    def _refresh_link(conn: sqlite3.Connection, link_id: str) -> None:
        link = tstore.get_link(conn, link_id)
        if link is None or link["sync_state"] not in ("linked", "conflict"):
            return
        state = "conflict" if tstore.open_conflicts_for_link(conn, link_id) else "linked"
        if state != link["sync_state"]:
            tstore.update_link(conn, link_id, {"sync_state": state})

    @staticmethod
    def _held(conn: sqlite3.Connection, link_id: str) -> set[str]:
        return {
            str(c["field"])
            for c in tstore.open_conflicts_for_link(conn, link_id)
            if c["kind"] in HELD_KINDS and c["field"]
        }

    # --- inbound: poll ----------------------------------------------------------------------------------------
    def _store_snapshot(
        self,
        conn: sqlite3.Connection,
        run: _Run,
        binding: BindingRun,
        snapshot: RemoteTaskSnapshot,
        source: str,
        *,
        state: str = "pending",
        selected: bool = False,
        result: str | None = None,
    ) -> bool:
        stamp = self._stamp()
        snapshot = binding.redact(snapshot)
        identity = event_identity(binding.id, snapshot)
        if (
            identity is None
        ):  # no revisions: the same state observed again is a duplicate, an earlier state is not
            last = tstore.latest_inbox_fingerprint(conn, run.cid, binding.id, snapshot.remote_task_id)
            if last == snapshot.fingerprint:
                return False
            identity = (
                f"{binding.id}:{snapshot.remote_task_id}@fp:{snapshot.fingerprint}:{work_store.new_id()}"
            )
        return tstore.insert_inbox(
            conn,
            {
                "connection_id": run.cid,
                "binding_id": binding.id,
                "remote_space_id": snapshot.space_id,
                "remote_task_id": snapshot.remote_task_id,
                "remote_revision": snapshot.revision,
                "snapshot_fingerprint": snapshot.fingerprint,
                "event_identity": identity,
                "source": source,
                "kind": "snapshot",
                "selected": int(selected),
                "snapshot_json": bounded_snapshot(snapshot),
                "state": state,
                "next_attempt_at": stamp,
                "received_at": stamp,
                "processed_at": stamp if state != "pending" else None,
                "result_code": result,
            },
        )

    async def _poll(self, run: _Run, binding: BindingRun) -> None:
        scope = RemoteScope(binding.space, binding.scope_types or tuple(binding.units))
        checkpoint = await self._read(lambda c: tstore.get_checkpoint(c, binding.id, SCOPE_KEY))
        if self._supports(run, "list_changes"):
            cursor = (
                checkpoint["cursor"]
                if checkpoint is not None and checkpoint["mode"] == "change_feed"
                else None
            )
            for _ in range(MAX_FEED_PAGES):
                try:
                    page = await run.port.list_changes(scope, cursor)
                except terr.TrackerError as error:
                    if isinstance(error, terr.AuthDenied):
                        await self._connection_error(run, error)
                    return
                stamp = self._stamp()

                def store_page(conn: sqlite3.Connection, page: Any = page, stamp: str = stamp) -> int:
                    stored = 0
                    for change in page.changes:
                        if change.deleted or change.snapshot is None:
                            stored += int(
                                tstore.insert_inbox(
                                    conn,
                                    {
                                        "connection_id": run.cid,
                                        "binding_id": binding.id,
                                        "remote_space_id": binding.space,
                                        "remote_task_id": change.remote_task_id,
                                        "event_identity": f"{binding.id}:{change.event_id}",
                                        "source": "change_feed",
                                        "kind": "deleted",
                                        "next_attempt_at": stamp,
                                        "received_at": stamp,
                                    },
                                )
                            )
                        else:
                            stored += int(
                                self._store_snapshot(conn, run, binding, change.snapshot, "change_feed")
                            )
                    # the checkpoint moves in the SAME transaction that made the events durable
                    tstore.put_checkpoint(
                        conn, binding.id, SCOPE_KEY, "change_feed", page.checkpoint, 0, stamp
                    )
                    return stored

                run.report.inbound["stored"] += await self._tx(run, store_page)
                cursor = page.checkpoint
                if not page.has_more:
                    break
            return
        cursor = checkpoint["cursor"] if checkpoint is not None and checkpoint["mode"] == "scan" else None
        generation = int(checkpoint["scan_generation"]) if checkpoint is not None else 0
        full_pass = cursor is None
        seen: set[str] = set()
        for _ in range(MAX_SCAN_PAGES):
            try:
                scan = await run.port.scan_scope(scope, cursor)
            except terr.TrackerError as error:
                if isinstance(error, terr.AuthDenied):
                    await self._connection_error(run, error)
                return
            stamp = self._stamp()
            seen.update(s.remote_task_id for s in scan.items)
            done = scan.cursor is None

            def store_scan(
                conn: sqlite3.Connection, scan: Any = scan, stamp: str = stamp, done: bool = done
            ) -> int:
                stored = sum(
                    int(self._store_snapshot(conn, run, binding, s, "scan"))
                    for s in scan.items
                    if s.space_id == binding.space
                )
                tstore.put_checkpoint(
                    conn, binding.id, SCOPE_KEY, "scan", scan.cursor, generation + int(done), stamp
                )
                return stored

            run.report.inbound["stored"] += await self._tx(run, store_scan)
            cursor = scan.cursor
            if done:
                if full_pass:
                    await self._detect_missing(run, binding, seen)
                return

    async def _detect_missing(self, run: _Run, binding: BindingRun, seen: set[str]) -> None:
        links = await self._read(
            lambda c: [
                row
                for row in tstore.links_for_binding(c, binding.id)
                if row["sync_state"] in ("linked", "conflict") and row["remote_task_id"] not in seen
            ]
        )
        for link in links:
            try:
                snapshot = await run.port.get_task(link["remote_task_id"])
            except terr.RemoteNotFound:
                await self._mark_gone(run, binding.id, link, "external_missing", {"detected_by": "full_scan"})
                continue
            except terr.TrackerError:
                continue
            if snapshot.space_id != link["remote_space_id"]:
                await self._mark_gone(run, binding.id, link, "remote_moved", {"to_space": snapshot.space_id})

    async def _mark_gone(
        self, run: _Run, binding_id: str, link: sqlite3.Row, state: str, detail: Mapping[str, Any]
    ) -> None:
        """Remote deleted / moved: FLAG only (owner decision 9.7) — no local archive, nothing copied anywhere."""
        stamp = self._stamp()

        def mark(conn: sqlite3.Connection) -> None:
            tstore.update_link(conn, link["id"], {"sync_state": state, "updated_at": stamp})
            # the item belongs to the link's OWN binding (not the binding whose poll noticed it)
            self._conflict(conn, run, link["binding_id"], kind=state, link=link, detail=dict(detail))

        await self._tx(run, mark)
        run.report.inbound[state] += 1

    async def _detect_drift(self, run: _Run) -> None:
        """Edits made while the observer was off (TRACKER_SYNC=disabled for a while) left no outbox row: a linked
        task whose SKH version moved past the last synced one, with nothing waiting, is compared again."""
        stamp = self._stamp()
        for binding in run.bindings.values():
            if binding.row["direction"] == "inbound_only":
                continue

            def scan(conn: sqlite3.Connection, binding: BindingRun = binding) -> int:
                queued = 0
                for link in tstore.drifted_links(conn, binding.id):
                    task = work_store.get_task(conn, link["task_id"])
                    unit = binding.units.get(link["unit_type_id"])
                    if task is None or unit is None:
                        continue
                    local = local_values(task)
                    base_local, _ = tstore.baseline(link)
                    changed = [f for f in unit.profile.synced(OUTBOUND) if local[f] != base_local.get(f)]
                    if changed:
                        tstore.insert_outbox(
                            conn,
                            {
                                "created_at": stamp,
                                "connection_id": run.cid,
                                "binding_id": binding.id,
                                "project_id": link["project_id"],
                                "task_id": task["id"],
                                "task_version": int(task["version"]),
                                "operation": "update",
                                "fields_json": tstore.dumps(changed),
                                "payload_json": tstore.dumps(
                                    {f: local[f] for f in unit.profile.synced(OUTBOUND)}
                                ),
                                "correlation_id": "drift",
                                "actor_id": "system:tracker-sync",
                                "state": "pending",
                                "next_attempt_at": stamp,
                            },
                        )
                        queued += 1
                    else:  # nothing published changed (a local-only edit): remember the version, no work
                        tstore.update_link(conn, link["id"], {"last_local_version": int(task["version"])})
                return queued

            run.report.outbound["drift_queued"] += await self._tx(run, scan)

    # --- inbound: apply ---------------------------------------------------------------------------------------
    async def _process_inbox(self, run: _Run) -> None:
        stamp = self._stamp()
        rows = await self._read(lambda c: tstore.ready_inbox(c, run.cid, stamp, self.batch * 4))
        latest: dict[tuple[str, str], sqlite3.Row] = {}  # per BINDING: one binding never supersedes another
        superseded: list[str] = []
        selected = {
            (row["binding_id"], row["remote_task_id"]) for row in rows if row["selected"]
        }  # an operator's choice is never lost
        for row in rows:
            key = (row["binding_id"], row["remote_task_id"])
            if key in latest:
                superseded.append(latest[key]["id"])
            latest[key] = row
        if superseded:
            await self._tx(
                run,
                lambda c: [
                    tstore.set_inbox(
                        c, i, {"state": "no_change", "result_code": "superseded", "processed_at": stamp}
                    )
                    for i in superseded
                ],
            )
        for row in latest.values():
            binding = run.bindings.get(row["binding_id"])
            if binding is None or not binding.inbound:
                continue  # paused or outbound-only: the event waits, nothing is lost
            await self._inbound_one(
                run, binding, row, selected=(row["binding_id"], row["remote_task_id"]) in selected
            )

    async def _binding_active(self, run: _Run, binding_id: str) -> bool:
        def check(conn: sqlite3.Connection) -> bool:
            binding = tstore.get_binding(conn, binding_id)
            connection = tstore.get_connection(conn, run.cid)
            return (
                binding is not None
                and binding["state"] == "active"
                and connection is not None
                and connection["state"] == "active"
            )

        return await self._read(check)

    async def _finish_inbox(self, run: _Run, row: sqlite3.Row, state: str, result: str, **extra: Any) -> None:
        stamp = self._stamp()
        await self._tx(
            run,
            lambda c: tstore.set_inbox(
                c, row["id"], {"state": state, "result_code": result, "processed_at": stamp, **extra}
            ),
        )
        run.report.inbound[result if state == "no_change" else state] += 1

    async def _retry_inbox(self, run: _Run, binding: BindingRun, row: sqlite3.Row, code: str) -> None:
        attempts = int(row["attempts"]) + 1
        if attempts >= self.max_attempts:
            stamp = self._stamp()

            def dead(conn: sqlite3.Connection) -> None:
                tstore.set_inbox(
                    conn,
                    row["id"],
                    {"state": "dead", "attempts": attempts, "result_code": code, "processed_at": stamp},
                )
                self._conflict(
                    conn,
                    run,
                    binding.id,
                    kind="dead_letter",
                    remote_task_id=row["remote_task_id"],
                    detail={"last_error": code},
                    inbox_id=row["id"],
                )

            await self._tx(run, dead)
            run.report.inbound["dead"] += 1
            return
        nxt = self._backoff(attempts, None)
        await self._tx(
            run,
            lambda c: tstore.set_inbox(
                c, row["id"], {"attempts": attempts, "next_attempt_at": nxt, "result_code": code}
            ),
        )
        run.report.inbound["retry"] += 1

    async def _inbound_one(
        self, run: _Run, binding: BindingRun, row: sqlite3.Row, *, selected: bool = False
    ) -> None:
        # a remote id identifies ONE task of the connection wherever it lives now (a moved task keeps its link)
        link = await self._read(lambda c: tstore.link_for_remote_any(c, run.cid, row["remote_task_id"]))
        if row["kind"] == "deleted":
            if link is not None and link["sync_state"] in ("linked", "conflict"):
                await self._mark_gone(
                    run, binding.id, link, "external_missing", {"detected_by": "change_feed"}
                )
            await self._finish_inbox(run, row, "no_change", "deleted")
            return
        if row["snapshot_json"] is None:  # a person asked to re-read the remote task (conflict resolution)
            try:
                snapshot = binding.redact(await run.port.get_task(row["remote_task_id"]))
            except terr.RemoteNotFound:
                if link is not None:
                    await self._mark_gone(
                        run, binding.id, link, "external_missing", {"detected_by": "resync"}
                    )
                await self._finish_inbox(run, row, "no_change", "deleted")
                return
            except terr.TrackerError as error:
                await self._retry_inbox(run, binding, row, error.code)
                return
        else:
            snapshot = RemoteTaskSnapshot.from_dict(tstore.loads(row["snapshot_json"], {}))
        if link is not None and link["binding_id"] != binding.id:
            # linked in ANOTHER binding: never import a second copy. Flag a move only if the task really left the
            # LINK's own space — a stale / staged event of this binding must never touch another project's link.
            if link["sync_state"] in ("linked", "conflict") and snapshot.space_id != link["remote_space_id"]:
                await self._mark_gone(run, binding.id, link, "remote_moved", {"to_space": snapshot.space_id})
            await self._finish_inbox(run, row, "no_change", "linked_elsewhere")
            return
        if link is not None:
            if snapshot.space_id != binding.space:
                if link["sync_state"] in ("linked", "conflict"):
                    await self._mark_gone(
                        run, binding.id, link, "remote_moved", {"to_space": snapshot.space_id}
                    )
                await self._finish_inbox(run, row, "blocked", "remote_moved")
                return
            if snapshot.unit_type_id != link["unit_type_id"]:
                await self._stage(
                    run,
                    binding,
                    row,
                    link,
                    [
                        Issue(
                            "unit_type_changed",
                            None,
                            {"from": link["unit_type_id"], "to": snapshot.unit_type_id},
                        )
                    ],
                )
                return
            unit = binding.units.get(link["unit_type_id"])
            if unit is None:
                await self._stage(
                    run,
                    binding,
                    row,
                    link,
                    [Issue("unknown_unit_type", None, {"unit_type": link["unit_type_id"]})],
                )
                return
            await self._inbound_update(run, binding, row, snapshot, unit, link)
            return
        if snapshot.space_id != binding.space:
            await self._finish_inbox(run, row, "blocked", "scope_violation")
            return
        # an unlinked remote task: the operator's choices come BEFORE any mapping work (no noise for ignored ones)
        ignored, uncertain = await self._read(
            lambda c: (
                tstore.is_ignored(c, binding.id, snapshot.remote_task_id),
                tstore.uncertain_creates(c, binding.id),
            )
        )
        if ignored:
            await self._finish_inbox(run, row, "no_change", "ignored_not_selected")
            return
        if not (selected or row["selected"] or binding.row["auto_import_new"]):
            await self._finish_inbox(run, row, "no_change", "import_not_enabled")
            return
        if uncertain:
            # an unlinked remote task may be OUR create whose answer was lost: importing it would duplicate the
            # work. It waits until the uncertain create is reconciled (then it is re-evaluated).
            await self._finish_inbox(run, row, "blocked", "held_uncertain_create")
            return
        unit = binding.units.get(snapshot.unit_type_id)
        if unit is None:
            await self._stage(
                run,
                binding,
                row,
                None,
                [Issue("unknown_unit_type", None, {"unit_type": snapshot.unit_type_id})],
            )
            return
        await self._inbound_create(run, binding, row, snapshot, unit)

    async def _stage(
        self, run: _Run, binding: BindingRun, row: sqlite3.Row, link: sqlite3.Row | None, issues: list[Issue]
    ) -> None:
        """Strict (owner decision 9.4): the WHOLE event waits for a mapping decision; the task is not touched."""
        stamp = self._stamp()

        def stage(conn: sqlite3.Connection) -> None:
            tstore.set_inbox(
                conn,
                row["id"],
                {"state": "needs_mapping", "result_code": issues[0].code, "processed_at": stamp},
            )
            self._issue_conflicts(
                conn,
                run,
                binding.id,
                issues,
                link=link,
                remote_task_id=row["remote_task_id"],
                inbox_id=row["id"],
            )

        await self._tx(run, stage)
        run.report.inbound["needs_mapping"] += 1

    async def _inbound_create(
        self,
        run: _Run,
        binding: BindingRun,
        row: sqlite3.Row,
        snapshot: RemoteTaskSnapshot,
        unit: UnitMapping,
    ) -> None:
        projection = project_inbound(snapshot, unit.profile, binding.timezone)
        if projection.issues:
            await self._stage(run, binding, row, None, projection.issues)
            return
        fields = tuple(unit.profile.synced(INBOUND | OUTBOUND))
        context = InboundContext(
            run.cid,
            binding.id,
            run.lease_name,
            run.token,
            "create",
            snapshot,
            unit.profile_id,
            snapshot.unit_type_id,
            remote_raw(snapshot, unit.profile),
            fields,
            inbox_id=row["id"],
        )
        try:
            body = TaskCreate(**task_fields(projection.values))
        except ValidationError:
            await self._stage(
                run, binding, row, None, [Issue("invalid_value", None, {"reason": "skh_validation"})]
            )
            return
        try:
            await asyncio.to_thread(
                self.work.create_task, self._robot(run, context), binding.row["project_id"], body
            )
        except sqlite3.IntegrityError:
            existing = await self._read(
                lambda c: tstore.link_for_remote_any(c, run.cid, snapshot.remote_task_id)
            )
            if existing is None:
                raise
            await self._finish_inbox(run, row, "no_change", "already_linked")  # a concurrent import won
            return
        except ApiError as error:
            await self._inbound_api_error(run, binding, row, None, error)
            return
        run.report.inbound["created"] += 1

    async def _inbound_update(
        self,
        run: _Run,
        binding: BindingRun,
        row: sqlite3.Row,
        snapshot: RemoteTaskSnapshot,
        unit: UnitMapping,
        link: sqlite3.Row,
    ) -> None:
        if link["sync_state"] not in ("linked", "conflict"):
            await self._finish_inbox(run, row, "blocked", f"link_{link['sync_state']}")
            return
        task, held = await self._read(
            lambda c: (work_store.get_task(c, link["task_id"]), self._held(c, link["id"]))
        )
        if task is None or task["archived_at"] is not None:
            await self._finish_inbox(run, row, "blocked", "local_archived")
            return
        base_local, base_remote = tstore.baseline(link)
        plan = plan_inbound(task, base_local, base_remote, snapshot, unit.profile, binding.timezone, held)
        if plan.staged:
            await self._stage(run, binding, row, link, plan.issues)
            return
        stamp = self._stamp()
        if plan.conflicts:

            def conflicts(conn: sqlite3.Connection) -> None:
                for c in plan.conflicts:
                    self._conflict(
                        conn,
                        run,
                        binding.id,
                        kind="field_conflict",
                        link=link,
                        field=c.field,
                        fields=[c.to_dict()],
                        inbox_id=row["id"],
                    )

            await self._tx(run, conflicts)
            run.report.inbound["conflict"] += len(plan.conflicts)
        if not plan.values:
            local = local_values(task)

            def refresh(conn: sqlite3.Connection) -> None:
                current = tstore.get_link(conn, link["id"])
                assert current is not None
                if plan.converged:
                    base_l, base_r = tstore.merge_baseline(current, local, plan.raw, plan.converged)
                    tstore.update_link(
                        conn,
                        link["id"],
                        {"last_common_local_json": base_l, "last_common_remote_json": base_r},
                    )
                tstore.update_link(
                    conn, link["id"], {"last_remote_revision": snapshot.revision, "updated_at": stamp}
                )
                tstore.put_snapshot(conn, link["id"], bounded_snapshot(snapshot), snapshot.fingerprint, stamp)
                tstore.set_inbox(
                    conn,
                    row["id"],
                    {
                        "state": "conflict" if plan.conflicts else "no_change",
                        "result_code": "conflict" if plan.conflicts else "no_change",
                        "processed_at": stamp,
                        "task_id": link["task_id"],
                    },
                )

            await self._tx(run, refresh)
            if not plan.conflicts:
                run.report.inbound["no_change"] += 1
            return
        context = InboundContext(
            run.cid,
            binding.id,
            run.lease_name,
            run.token,
            "update",
            snapshot,
            unit.profile_id,
            snapshot.unit_type_id,
            dict(plan.raw),
            tuple([*plan.values, *plan.converged]),
            inbox_id=row["id"],
            link_id=link["id"],
        )
        try:
            body = TaskUpdate(expected_version=int(task["version"]), **task_fields(plan.values))
        except ValidationError:
            await self._stage(
                run, binding, row, link, [Issue("invalid_value", None, {"reason": "skh_validation"})]
            )
            return
        try:
            await asyncio.to_thread(self.work.update_task, self._robot(run, context), task["id"], body)
        except ApiError as error:
            await self._inbound_api_error(run, binding, row, link, error)
            return
        run.report.inbound["applied"] += 1

    async def _inbound_api_error(
        self, run: _Run, binding: BindingRun, row: sqlite3.Row, link: sqlite3.Row | None, error: ApiError
    ) -> None:
        """WorkService refused the inbound change: its invariants win; the reason becomes a typed item."""
        details = dict(getattr(error, "details", {}) or {})
        if error.status_code in (403, 404) and not await self._binding_active(run, binding.id):
            # paused / disabled while this tick ran: the event waits for the binding, it is not a rights problem
            await self._tx(
                run, lambda c: tstore.set_inbox(c, row["id"], {"state": "pending", "result_code": None})
            )
            return
        if error.status_code == 409 and error.code == "stale_task":
            await self._retry_inbox(
                run, binding, row, "stale_task"
            )  # a local edit raced: re-read and re-plan
            return
        if error.code in ("schedule_conflict", "invalid_date_range"):
            kind, state, field_name = "local_schedule_conflict", "conflict", "plan"
        elif error.code == "invalid_assignee":
            kind, state, field_name = "mapping_required", "needs_mapping", "assignee"
        elif error.status_code in (403, 404):
            kind, state, field_name = "permission_denied", "dead", None
        else:
            kind, state, field_name = "validation_error", "blocked", None
        stamp = self._stamp()

        def record(conn: sqlite3.Connection) -> None:
            tstore.set_inbox(
                conn, row["id"], {"state": state, "result_code": error.code, "processed_at": stamp}
            )
            self._conflict(
                conn,
                run,
                binding.id,
                kind=kind,
                link=link,
                field=field_name,
                remote_task_id=row["remote_task_id"],
                inbox_id=row["id"],
                detail={
                    "code": error.code,
                    "reason": details.get("reason"),
                    "violations": details.get("violations", []),
                },
            )

        await self._tx(run, record)
        run.report.inbound[kind] += 1

    # --- outbound ---------------------------------------------------------------------------------------------
    async def _process_outbox(self, run: _Run) -> None:
        stamp = self._stamp()
        task_ids = await self._read(lambda c: tstore.ready_outbox_tasks(c, run.cid, stamp, self.batch))
        handled: set[str] = set()
        for task_id in task_ids:
            if task_id in handled:
                continue
            groups = await self._read(partial(_group_of, cid=run.cid, task_id=task_id))
            if groups is None:
                await self._outbound_task(run, task_id)
                handled.add(task_id)
            else:
                handled |= await self._outbound_group(run, groups)
                handled.add(task_id)

    # --- group preflight (ADR decision 9.5) ---------------------------------------------------------------------
    async def _outbound_group(self, run: _Run, groups: list[str]) -> set[str]:
        """A multi-task operation is checked AS A WHOLE before its first remote write. Overlapping groups (a task in
        two of them) form one unit. Any failing member → zero writes from the unit, an actionable item for that
        member, every member's items held (never «done»). A passing unit is sent member by member and stops at the
        first failed write; after a definite refusal the rest is held until a person decides. Progress is
        «completed/total». NOT a distributed transaction: a network failure can still leave it partial."""
        stamp = self._stamp()
        label = groups[0] if len(groups) == 1 else ",".join(groups)

        def load(conn: sqlite3.Connection) -> dict[str, Any]:
            items = [i for key in groups for i in tstore.group_items(conn, run.cid, key)]
            waiting = [
                i
                for i in items
                if i["state"] == "pending"
                or (i["state"] == "blocked" and i["last_error_code"] == tstore.GROUP_BLOCKED)
            ]
            members = list(dict.fromkeys(i["task_id"] for i in waiting))
            links = {t: tstore.link_for_task(conn, run.cid, t) for t in {i["task_id"] for i in items}}
            binding = tstore.get_binding(conn, waiting[0]["binding_id"]) if waiting else None
            return {
                "waiting": waiting,
                "members": members,
                "not_due": any(i["state"] == "pending" and i["next_attempt_at"] > stamp for i in waiting),
                "uncertain": any(
                    link is not None and link["sync_state"] in ("create_pending", "needs_reconciliation")
                    for link in links.values()
                ),
                "tasks": {t: work_store.get_task(conn, t) for t in members},
                "links": links,
                "open": {t: _open_items(conn, links.get(t), groups) for t in members},
                "total": len({i["task_id"] for i in items}),
                "binding_active": binding is not None and binding["state"] == "active",
                # a member the tracker REFUSED (or that died after retries) holds the whole unit until a person
                # decides — even when other members are edited meanwhile
                "refused": any(
                    i["state"] in ("blocked", "dead") and i["last_error_code"] != tstore.GROUP_BLOCKED
                    for i in items
                ),
            }

        state = await self._read(load)
        members: list[str] = state["members"]
        if (
            not members
            or state["not_due"]
            or state["uncertain"]
            or state["refused"]
            or not state["binding_active"]
        ):
            return set(members)  # a backoff, an uncertain create or a pause: the unit waits as a whole
        binding = run.bindings.get(state["waiting"][0]["binding_id"])
        if binding is None:
            return set(members)
        failures: dict[str, list[Issue]] = {}
        waiting_ids = [i["id"] for i in state["waiting"]]
        for task_id in members:
            try:
                issues = await self._preflight(
                    run,
                    binding,
                    state["tasks"][task_id],
                    state["links"].get(task_id),
                    state["open"][task_id],
                    {i["operation"] for i in state["waiting"] if i["task_id"] == task_id},
                )
            except (
                terr.TrackerError
            ) as error:  # a read failed: no verdict, no writes — try the whole unit later
                await self._retry_outbox(run, binding, waiting_ids, error)
                return set(members)
            if issues:
                failures[task_id] = issues
        total = int(state["total"])
        if failures:
            await self._tx(
                run,
                partial(
                    self._hold_group,
                    run=run,
                    binding=binding,
                    groups=groups,
                    members=members,
                    waiting_ids=waiting_ids,
                    failures=failures,
                    total=total,
                    label=label,
                ),
            )
            run.report.outbound["group_blocked"] += 1
            return set(members)

        def release(conn: sqlite3.Connection) -> None:
            held = [i["id"] for i in state["waiting"] if i["state"] == "blocked"]
            tstore.set_outbox(
                conn, held, {"state": "pending", "next_attempt_at": stamp, "last_error_code": None}
            )
            for member in members:  # the unit passes now: the items its earlier preflight opened are settled
                for item in tstore.open_conflicts_for_task(conn, run.cid, member):
                    if _from_preflight_of(item, groups):
                        tstore.close_conflict(
                            conn,
                            item["id"],
                            "resolved",
                            "system:tracker-sync",
                            stamp,
                            {"by": "group_preflight_passed"},
                        )
            tstore.log_event(
                conn,
                at=stamp,
                actor_id="system:tracker-sync",
                connection_id=run.cid,
                binding_id=binding.id,
                correlation_id=label,
                operation="group_preflight",
                outcome="passed",
                details={"members": len(members), "total": total, "groups": groups},
            )

        await self._tx(run, release)
        for position, task_id in enumerate(members):
            await self._outbound_task(run, task_id)
            unfinished = await self._read(partial(_unfinished, cid=run.cid, groups=groups, task_id=task_id))
            if unfinished:
                if any(i["state"] in ("blocked", "dead") for i in unfinished):
                    # a definite refusal of this member: the rest of the unit waits for a person's decision
                    await self._tx(
                        run, partial(_hold_rest, cid=run.cid, groups=groups, rest=members[position + 1 :])
                    )
                break  # never write past a failed member
        summaries = await self._read(partial(_summaries, cid=run.cid, groups=groups))
        outcome = (
            "complete" if not summaries else ";".join(f"{g['completed']}/{g['total']}" for g in summaries)
        )
        await self._tx(
            run,
            lambda c: tstore.log_event(
                c,
                at=self._stamp(),
                actor_id="system:tracker-sync",
                connection_id=run.cid,
                binding_id=binding.id,
                correlation_id=label,
                operation="group_progress",
                outcome=outcome,
            ),
        )
        return set(members)

    def _hold_group(
        self,
        conn: sqlite3.Connection,
        *,
        run: _Run,
        binding: BindingRun,
        groups: list[str],
        members: list[str],
        waiting_ids: list[str],
        failures: dict[str, list[Issue]],
        total: int,
        label: str,
    ) -> None:
        # every waiting item of every member waits with the unit (also a member's later single edits: they cannot
        # go out before the member's held items) — so a failed unit does not spin
        member_items = [i["id"] for t in members for i in tstore.outbox_items(conn, run.cid, t, ["pending"])]
        tstore.set_outbox(
            conn,
            sorted(set(waiting_ids) | set(member_items)),
            {"state": "blocked", "last_error_code": tstore.GROUP_BLOCKED, "lease_token": None},
        )
        for task_id, issues in failures.items():
            link = tstore.link_for_task(conn, run.cid, task_id)
            for issue in issues:
                if issue.code in ("open_conflict", "link_not_ready"):
                    continue  # the existing item for this member is the actionable one
                detail: dict[str, Any] = {
                    "code": issue.code,
                    **issue.detail,
                    "group": groups[0],
                    "group_size": total,
                }
                if len(groups) > 1:
                    detail["groups"] = groups
                fields = issue.detail.get("values")
                self._conflict(
                    conn,
                    run,
                    binding.id,
                    kind=issue.kind,
                    link=link,
                    task_id=task_id,
                    field=issue.field,
                    fields=[fields] if fields else None,
                    detail=detail,
                )
        tstore.log_event(
            conn,
            at=self._stamp(),
            actor_id="system:tracker-sync",
            connection_id=run.cid,
            binding_id=binding.id,
            correlation_id=label,
            operation="group_preflight",
            outcome="failed",
            details={
                "members": len(members),
                "total": total,
                "failed_tasks": sorted(failures),
                "groups": groups,
            },
        )

    async def _preflight(
        self,
        run: _Run,
        binding: BindingRun,
        task: sqlite3.Row | None,
        link: sqlite3.Row | None,
        open_conflicts: list[sqlite3.Row],
        operations: set[str],
    ) -> list[Issue]:
        """Everything a member's write would need, checked WITHOUT writing: profile and type, required fields,
        lengths and losses, the workflow step, link state, open items and (for a linked task) the remote's state."""
        if task is None or task["archived_at"] is not None:
            return []  # nothing goes out (archive is flag-only)
        if link is None:
            if "create" not in operations:
                return []
            unit = binding.units.get(binding.row["create_unit_type_id"])
            if unit is None:
                return [Issue("unknown_unit_type", None, {"unit_type": binding.row["create_unit_type_id"]})]
            plan = plan_create(task, unit.profile, unit.schema, unit.workflow, binding.timezone)
            return list(plan.issues)  # an unreachable status fails the group too
        if link["sync_state"] not in ("linked", "conflict"):
            return [Issue("link_not_ready", None, {"state": link["sync_state"]})]
        if open_conflicts:
            return [Issue("open_conflict", c["field"], {"kind": c["kind"]}) for c in open_conflicts]
        unit = binding.units.get(link["unit_type_id"])
        if unit is None:
            return [Issue("unknown_unit_type", None, {"unit_type": link["unit_type_id"]})]
        try:
            current = await run.port.get_task(link["remote_task_id"])
        except terr.RemoteNotFound:
            return [Issue("link_not_ready", None, {"state": "external_missing"})]
        if current.space_id != link["remote_space_id"] or current.unit_type_id != link["unit_type_id"]:
            return [Issue("link_not_ready", None, {"state": "remote_moved_or_retyped"})]
        base_local, base_remote = tstore.baseline(link)
        update = plan_update(
            task, base_local, base_remote, current, unit.profile, unit.schema, unit.workflow, binding.timezone
        )
        return [
            *update.issues,
            *(Issue("field_conflict", c.field, {"values": c.to_dict()}) for c in update.conflicts),
        ]

    async def _outbound_task(self, run: _Run, task_id: str) -> None:
        stamp = self._stamp()

        def claim(
            conn: sqlite3.Connection,
        ) -> tuple[list[sqlite3.Row], sqlite3.Row | None, sqlite3.Row | None]:
            items = [
                i
                for i in tstore.outbox_items(conn, run.cid, task_id, ["pending"])
                if i["next_attempt_at"] <= stamp
            ]
            tstore.set_outbox(
                conn, [i["id"] for i in items], {"state": "in_flight", "lease_token": run.token}
            )
            return items, tstore.link_for_task(conn, run.cid, task_id), work_store.get_task(conn, task_id)

        items, link, task = await self._tx(run, claim)
        if not items or task is None:
            return
        # traceability: the outbound events carry the correlation of the change(s) they publish
        run.correlation = (
            ",".join(sorted({str(i["correlation_id"]) for i in items if i["correlation_id"]}))[:200] or None
        )
        binding = run.bindings.get(items[-1]["binding_id"])
        if binding is not None and not await self._binding_active(run, binding.id):
            binding = None  # paused meanwhile: the items go back below
        ids = [i["id"] for i in items]
        if binding is None:  # paused meanwhile: give the items back, nothing is lost
            await self._tx(
                run, lambda c: tstore.set_outbox(c, ids, {"state": "pending", "lease_token": None})
            )
            return
        operations = {i["operation"] for i in items}
        if link is None:
            if "create" in operations:
                await self._create(run, binding, task, ids)
            else:
                await self._finish_outbox(run, ids, "skipped", "not_linked")
            return
        if link["sync_state"] in ("create_pending", "needs_reconciliation"):
            await self._finish_outbox(run, ids, "blocked", "awaiting_reconciliation")
            return
        if task["archived_at"] is not None:
            await self._local_archived(run, binding, link, ids)
            return
        if "restore" in operations and link["sync_state"] == "local_archived":
            await self._local_restored(run, link)
            link_id = str(link["id"])
            link = await self._read(lambda c: tstore.get_link(c, link_id))
            assert link is not None
        if link["sync_state"] not in ("linked", "conflict"):
            await self._finish_outbox(run, ids, "blocked", f"link_{link['sync_state']}")
            return
        await self._update(run, binding, task, link, ids)

    async def _finish_outbox(self, run: _Run, ids: list[str], state: str, code: str | None) -> None:
        stamp = self._stamp()
        await self._tx(
            run,
            lambda c: tstore.set_outbox(
                c,
                ids,
                {
                    "state": state,
                    "last_error_code": code,
                    "done_at": stamp if state in ("done", "skipped") else None,
                    "lease_token": None,
                },
            ),
        )
        run.report.outbound[str(code) if state == "skipped" else state] += 1

    async def _retry_outbox(
        self,
        run: _Run,
        binding: BindingRun,
        ids: list[str],
        error: terr.TrackerError,
        link: sqlite3.Row | None = None,
    ) -> None:
        if isinstance(error, terr.AuthDenied):
            await self._tx(
                run, lambda c: tstore.set_outbox(c, ids, {"state": "pending", "lease_token": None})
            )
            await self._connection_error(run, error)
        if not ids:
            return
        rows = await self._read(
            lambda c: [
                c.execute("SELECT attempts, task_id FROM work_sync_outbox WHERE id = ?", (i,)).fetchone()
                for i in ids
            ]
        )
        by_task: dict[str, list[str]] = {}
        for item_id, row in zip(ids, rows, strict=True):
            by_task.setdefault(str(row["task_id"]), []).append(item_id)
        attempts = max(int(r["attempts"]) for r in rows) + 1
        stamp = self._stamp()
        if attempts >= self.max_attempts:

            def dead(conn: sqlite3.Connection) -> None:
                tstore.set_outbox(
                    conn,
                    ids,
                    {
                        "state": "dead",
                        "attempts": attempts,
                        "last_error_code": error.code,
                        "lease_token": None,
                    },
                )
                for task_id, own in by_task.items():
                    # one item per task with its own rows and link: each decision acts on its own task only (a unit's
                    # preflight read may dead-letter several members at once)
                    own_link = (
                        link
                        if link is not None and link["task_id"] == task_id
                        else tstore.link_for_task(conn, run.cid, task_id)
                    )
                    self._conflict(
                        conn,
                        run,
                        binding.id,
                        kind="dead_letter",
                        link=own_link,
                        task_id=task_id,
                        detail={"last_error": error.code, "outbox_ids": own},
                        outbox_id=own[-1],
                    )

            await self._tx(run, dead)
            run.report.outbound["dead"] += 1
            return
        nxt = self._backoff(attempts, error.retry_after)
        await self._tx(
            run,
            lambda c: tstore.set_outbox(
                c,
                ids,
                {
                    "state": "pending",
                    "attempts": attempts,
                    "next_attempt_at": nxt,
                    "last_error_code": error.code,
                    "lease_token": None,
                },
            ),
        )
        run.report.outbound["retry"] += 1
        _ = stamp

    async def _refuse_outbox(
        self,
        run: _Run,
        binding: BindingRun,
        ids: list[str],
        error: terr.TrackerError,
        link: sqlite3.Row | None,
        task_id: str | None = None,
    ) -> None:
        """A definite refusal (validation, permission, scope, workflow): nothing to retry — a person decides."""
        kind = {
            "permission_denied": "permission_denied",
            "scope_violation": "scope_violation",
            "workflow_blocked": "workflow_blocked",
        }.get(error.code, "validation_error")

        def refuse(conn: sqlite3.Connection) -> None:
            tstore.set_outbox(
                conn, ids, {"state": "blocked", "last_error_code": error.code, "lease_token": None}
            )
            self._conflict(
                conn,
                run,
                binding.id,
                kind=kind,
                link=link,
                task_id=task_id,
                field="status" if kind == "workflow_blocked" else None,
                detail={"code": error.code, "detail": error.safe_detail[:200], "outbox_ids": ids},
                outbox_id=ids[-1],
            )

        await self._tx(run, refuse)
        run.report.outbound["blocked"] += 1

    async def _create(self, run: _Run, binding: BindingRun, task: sqlite3.Row, ids: list[str]) -> None:
        unit_type = binding.row["create_unit_type_id"]
        unit = binding.units.get(unit_type)
        if unit is None:

            def unmapped(conn: sqlite3.Connection) -> None:
                tstore.set_outbox(
                    conn,
                    ids,
                    {"state": "blocked", "last_error_code": "mapping_required", "lease_token": None},
                )
                self._conflict(
                    conn,
                    run,
                    binding.id,
                    kind="mapping_required",
                    task_id=task["id"],
                    detail={"code": "no_approved_profile", "unit_type": unit_type},
                    outbox_id=ids[-1],
                )

            await self._tx(run, unmapped)
            run.report.outbound["blocked"] += 1
            return
        plan = plan_create(task, unit.profile, unit.schema, unit.workflow, binding.timezone)
        if plan.blocked:  # T03: the tracker is not called until every required value is valid

            def blocked(conn: sqlite3.Connection) -> None:
                tstore.set_outbox(
                    conn,
                    ids,
                    {"state": "blocked", "last_error_code": plan.issues[0].code, "lease_token": None},
                )
                self._issue_conflicts(
                    conn,
                    run,
                    binding.id,
                    [i for i in plan.issues if i.field != "status"],
                    task_id=task["id"],
                    outbox_id=ids[-1],
                )

            await self._tx(run, blocked)
            run.report.outbound["blocked"] += 1
            return
        operation_key = work_store.new_id()
        local = local_values(task)
        synced = unit.profile.synced(INBOUND | OUTBOUND)
        stamp = self._stamp()
        link_id = work_store.new_id()

        def pending(conn: sqlite3.Connection) -> None:
            # BEFORE the remote call: if the answer is lost or this worker dies, the next one sees the marker
            tstore.insert_link(
                conn,
                {
                    "id": link_id,
                    "connection_id": run.cid,
                    "binding_id": binding.id,
                    "project_id": task["project_id"],
                    "task_id": task["id"],
                    "remote_space_id": binding.space,
                    "unit_type_id": unit_type,
                    "origin": "skh_export",
                    "profile_id": unit.profile_id,
                    "sync_state": "create_pending",
                    "create_operation_key": operation_key,
                    "last_common_local_json": tstore.dumps({f: local[f] for f in synced}),
                    "last_common_remote_json": tstore.dumps(plan.sent),
                    "created_at": stamp,
                    "updated_at": stamp,
                },
            )

        await self._tx(run, pending)
        await self._fence(run)
        try:
            created = await run.port.create_task(
                RemoteCreateCommand(binding.space, unit_type, plan.fields), operation_key
            )
        except terr.TrackerError as error:
            certain_not_applied = isinstance(
                error,
                terr.RemoteValidationError
                | terr.PermissionDenied
                | terr.ScopeViolation
                | terr.AuthDenied
                | terr.RateLimited
                | terr.Unsupported,
            ) or (isinstance(error, terr.TemporarilyUnavailable) and error.applied is False)
            code = error.code
            if not certain_not_applied:  # T14: unknown outcome — reconcile, never create again by timer

                def uncertain(conn: sqlite3.Connection) -> None:
                    tstore.update_link(
                        conn,
                        link_id,
                        {
                            "sync_state": "needs_reconciliation",
                            "error_code": code,
                            "updated_at": self._stamp(),
                        },
                    )
                    tstore.set_outbox(
                        conn,
                        ids,
                        {
                            "state": "blocked",
                            "last_error_code": "remote_create_uncertain",
                            "lease_token": None,
                        },
                    )
                    link = tstore.get_link(conn, link_id)
                    self._conflict(
                        conn,
                        run,
                        binding.id,
                        kind="remote_create_uncertain",
                        link=link,
                        detail={"code": code, "operation_key": operation_key},
                        outbox_id=ids[-1],
                    )

                await self._tx(run, uncertain)
                run.report.outbound["uncertain"] += 1
                return
            await self._tx(run, lambda c: tstore.delete_link(c, link_id))  # nothing was created remotely
            if error.retryable or isinstance(error, terr.AuthDenied):
                await self._retry_outbox(run, binding, ids, error)
            else:
                await self._refuse_outbox(run, binding, ids, error, None, task["id"])
            return
        final = await self._read_after_write(run, created)
        await self._settle_create(run, binding, unit, task, link_id, final, plan.sent, ids)
        run.report.outbound["created"] += 1
        if plan.action is not None or any(i.field == "status" for i in plan.issues):
            # created in the initial state: the status step (or the reason it is impossible) is a separate outbox
            # item, planned against the remote's real state by the ordinary update path — retried, refused or
            # dead-lettered like any other write, never assumed to be in sync and never lost
            stamp = self._stamp()
            await self._tx(
                run,
                lambda c: tstore.insert_outbox(
                    c,
                    {
                        "created_at": stamp,
                        "connection_id": run.cid,
                        "binding_id": binding.id,
                        "project_id": task["project_id"],
                        "task_id": task["id"],
                        "task_version": int(task["version"]),
                        "operation": "update",
                        "fields_json": tstore.dumps(["status"]),
                        "payload_json": "{}",
                        "correlation_id": run.correlation,
                        "actor_id": "system:tracker-sync",
                        "state": "pending",
                        "next_attempt_at": stamp,
                    },
                ),
            )

    async def _read_after_write(self, run: _Run, written: RemoteTaskSnapshot) -> RemoteTaskSnapshot:
        """Workflows and post-functions may change more than was written (T07): trust only a fresh read."""
        try:
            return await run.port.get_task(written.remote_task_id)
        except terr.TrackerError:
            return written

    def _own_write(
        self,
        conn: sqlite3.Connection,
        run: _Run,
        binding: BindingRun,
        link_id: str,
        final: RemoteTaskSnapshot,
        profile: MappingProfile,
    ) -> None:
        """Store the state we just read back. If it holds remote-side changes (a post-function), it is applied
        inbound; if not, it is recorded as already handled, so the next scan / feed delivery of the SAME state is
        a duplicate — no echo processing."""
        link = tstore.get_link(conn, link_id)
        assert link is not None
        _, base_remote = tstore.baseline(link)
        raw = remote_raw(final, profile)
        changed = [f for f in profile.synced(INBOUND) if f in base_remote and raw.get(f) != base_remote[f]]
        self._store_snapshot(
            conn,
            run,
            binding,
            final,
            "resync",
            state="pending" if changed else "no_change",
            result=None if changed else "own_write",
        )

    async def _settle_create(
        self,
        run: _Run,
        binding: BindingRun,
        unit: UnitMapping,
        task: sqlite3.Row,
        link_id: str,
        final: RemoteTaskSnapshot,
        sent: Mapping[str, Any],
        ids: list[str],
    ) -> None:
        local = local_values(task)
        synced = unit.profile.synced(INBOUND | OUTBOUND)
        raw = remote_raw(final, unit.profile)
        stamp = self._stamp()

        base_local = {f: local[f] for f in synced}
        if "status" in sent:
            initial = unit.profile.rule("status").from_remote.get(str(sent["status"]))
            base_local["status"] = initial if initial is not None else RESOLUTION_MARK

        def settle(conn: sqlite3.Connection) -> None:
            base_remote = {f: (sent[f] if f in sent else raw.get(f)) for f in synced}
            tstore.update_link(
                conn,
                link_id,
                {
                    "remote_task_id": final.remote_task_id,
                    "remote_code": final.remote_code,
                    "sync_state": "linked",
                    "last_local_version": int(task["version"]),
                    "last_remote_revision": final.revision,
                    "last_common_local_json": tstore.dumps(base_local),
                    "last_common_remote_json": tstore.dumps(base_remote),
                    "last_synced_at": stamp,
                    "updated_at": stamp,
                },
            )
            tstore.put_snapshot(
                conn, link_id, bounded_snapshot(binding.redact(final)), final.fingerprint, stamp
            )
            tstore.set_outbox(
                conn, ids, {"state": "done", "done_at": stamp, "lease_token": None, "last_error_code": None}
            )
            tstore.log_event(
                conn,
                at=stamp,
                actor_id="system:tracker-sync",
                connection_id=run.cid,
                binding_id=binding.id,
                task_id=task["id"],
                remote_task_id=final.remote_task_id,
                operation="outbound_create",
                outcome="created",
                correlation_id=run.correlation,
                details={"fields": sorted(sent)},
            )
            self._own_write(conn, run, binding, link_id, final, unit.profile)

        await self._tx(run, settle)

    async def _update(
        self, run: _Run, binding: BindingRun, task: sqlite3.Row, link: sqlite3.Row, ids: list[str]
    ) -> None:
        unit = binding.units.get(link["unit_type_id"])
        if unit is None:
            await self._finish_outbox(run, ids, "blocked", "mapping_required")
            return
        try:
            current = await run.port.get_task(link["remote_task_id"])
        except terr.RemoteNotFound:
            await self._mark_gone(run, binding.id, link, "external_missing", {"detected_by": "outbound_read"})
            await self._finish_outbox(run, ids, "blocked", "external_missing")
            return
        except terr.TrackerError as error:
            if error.retryable or isinstance(error, terr.AuthDenied):
                await self._retry_outbox(run, binding, ids, error, link)
            else:
                await self._refuse_outbox(run, binding, ids, error, link)
            return
        if current.space_id != link["remote_space_id"]:
            await self._mark_gone(run, binding.id, link, "remote_moved", {"to_space": current.space_id})
            await self._finish_outbox(run, ids, "blocked", "remote_moved")
            return
        if current.unit_type_id != link["unit_type_id"]:
            await self._tx(
                run,
                lambda c: self._conflict(
                    c,
                    run,
                    binding.id,
                    kind="mapping_required",
                    link=link,
                    detail={
                        "code": "unit_type_changed",
                        "from": link["unit_type_id"],
                        "to": current.unit_type_id,
                    },
                ),
            )
            await self._finish_outbox(run, ids, "blocked", "unit_type_changed")
            return
        held = await self._read(lambda c: self._held(c, link["id"]))
        base_local, base_remote = tstore.baseline(link)
        plan = plan_update(
            task,
            base_local,
            base_remote,
            current,
            unit.profile,
            unit.schema,
            unit.workflow,
            binding.timezone,
            held,
        )
        local = local_values(task)
        raw_now = remote_raw(current, unit.profile)
        stamp = self._stamp()

        def prepare(conn: sqlite3.Connection) -> None:
            for c in plan.conflicts:  # T12: both versions kept, nothing overwritten
                self._conflict(
                    conn,
                    run,
                    binding.id,
                    kind="field_conflict",
                    link=link,
                    field=c.field,
                    fields=[c.to_dict()],
                    outbox_id=ids[-1] if ids else None,
                )
            self._issue_conflicts(
                conn, run, binding.id, plan.issues, link=link, outbox_id=ids[-1] if ids else None
            )
            if plan.converged:
                fresh = tstore.get_link(conn, link["id"])
                assert fresh is not None
                base_l, base_r = tstore.merge_baseline(fresh, local, raw_now, plan.converged)
                tstore.update_link(
                    conn, link["id"], {"last_common_local_json": base_l, "last_common_remote_json": base_r}
                )

        await self._tx(run, prepare)
        written = current
        cas = self._supports(run, "cas")
        sent_fields = [f for f in plan.sent if f != "status"]
        if plan.patch:
            await self._fence(run)
            try:
                written = await run.port.update_fields(
                    link["remote_task_id"], plan.patch, current.revision if cas else None
                )
            except terr.TrackerError as error:
                if error.retryable or isinstance(error, terr.AuthDenied):
                    await self._retry_outbox(
                        run, binding, ids, error, link
                    )  # VersionConflict: re-read next time
                else:
                    await self._refuse_outbox(run, binding, ids, error, link)
                return
            await self._commit_sent(run, link["id"], local, plan.sent, sent_fields, written)
        if plan.action is not None:
            await self._fence(run)
            try:
                written = await run.port.transition(
                    link["remote_task_id"],
                    plan.action.code,
                    plan.action_arguments,
                    written.revision if cas else None,
                )
            except terr.TrackerError as error:
                if error.retryable or isinstance(error, terr.AuthDenied):
                    await self._retry_outbox(run, binding, ids, error, link)
                else:
                    await self._refuse_outbox(run, binding, ids, error, link)
                return
            await self._commit_sent(run, link["id"], local, plan.sent, ["status"], written)
        final = await self._read_after_write(run, written) if (plan.patch or plan.action) else current

        def settle(conn: sqlite3.Connection) -> None:
            tstore.update_link(
                conn,
                link["id"],
                {
                    "last_local_version": int(task["version"]),
                    "last_remote_revision": final.revision,
                    "last_synced_at": stamp,
                    "updated_at": stamp,
                },
            )
            tstore.put_snapshot(conn, link["id"], bounded_snapshot(final), final.fingerprint, stamp)
            if ids:
                tstore.set_outbox(
                    conn,
                    ids,
                    {"state": "done", "done_at": stamp, "lease_token": None, "last_error_code": None},
                )
            if plan.patch or plan.action:
                tstore.log_event(
                    conn,
                    at=stamp,
                    actor_id="system:tracker-sync",
                    connection_id=run.cid,
                    binding_id=binding.id,
                    task_id=task["id"],
                    remote_task_id=link["remote_task_id"],
                    operation="outbound_update",
                    outcome="updated",
                    correlation_id=run.correlation,
                    details={
                        "fields": sorted(plan.sent),
                        "action": plan.action.code if plan.action else None,
                    },
                )
                self._own_write(conn, run, binding, link["id"], final, unit.profile)
            self._refresh_link(conn, link["id"])

        await self._tx(run, settle)
        run.report.outbound["updated" if (plan.patch or plan.action) else "no_change"] += 1

    async def _commit_sent(
        self,
        run: _Run,
        link_id: str,
        local: Mapping[str, Any],
        sent: Mapping[str, Any],
        fields: list[str],
        written: RemoteTaskSnapshot,
    ) -> None:
        """The last common state of written fields = what SKH had and what was SENT (not what came back): a
        post-function that changed a written field then shows up as a remote change and is applied inbound."""
        stamp = self._stamp()

        def commit(conn: sqlite3.Connection) -> None:
            fresh = tstore.get_link(conn, link_id)
            assert fresh is not None
            base_l, base_r = tstore.merge_baseline(fresh, local, sent, fields)
            tstore.update_link(
                conn,
                link_id,
                {
                    "last_common_local_json": base_l,
                    "last_common_remote_json": base_r,
                    "last_remote_revision": written.revision,
                    "updated_at": stamp,
                },
            )

        await self._tx(run, commit)

    async def _local_archived(
        self, run: _Run, binding: BindingRun, link: sqlite3.Row, ids: list[str]
    ) -> None:
        """Local archive: flag only (owner decision 9.7) — the remote task is NOT closed or deleted."""
        stamp = self._stamp()

        def flag(conn: sqlite3.Connection) -> None:
            tstore.update_link(conn, link["id"], {"sync_state": "local_archived", "updated_at": stamp})
            self._conflict(
                conn, run, binding.id, kind="local_archived", link=link, detail={"policy": "flag_only"}
            )
            tstore.set_outbox(
                conn,
                ids,
                {"state": "done", "done_at": stamp, "lease_token": None, "last_error_code": "flag_only"},
            )

        await self._tx(run, flag)
        run.report.outbound["local_archived"] += 1

    async def _local_restored(self, run: _Run, link: sqlite3.Row) -> None:
        stamp = self._stamp()

        def restore(conn: sqlite3.Connection) -> None:
            tstore.update_link(conn, link["id"], {"sync_state": "linked", "updated_at": stamp})
            for conflict in tstore.open_conflicts_for_link(conn, link["id"]):
                if conflict["kind"] == "local_archived":
                    tstore.close_conflict(
                        conn,
                        conflict["id"],
                        "resolved",
                        "system:tracker-sync",
                        stamp,
                        {"by": "task_restored"},
                    )
            self._refresh_link(conn, link["id"])

        await self._tx(run, restore)
