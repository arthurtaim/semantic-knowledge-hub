"""Shared set-up of the M11 tests: a real work.sqlite3, a real WorkService with the tracker observer, a test clock,
and direct rows for connections / bindings / profiles / links where a test is about the seam, not the admin flow."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.domain.models import UserContext
from app.tracker import store as tstore
from app.tracker.mapping import local_values
from app.tracker.observer import InboundContext, TrackerObserver
from app.tracker.profile import FieldPolicy, FieldRule, MappingProfile
from app.work import store as work_store
from app.work.db import WorkDatabase
from app.work.permissions import IntegrationActor, WorkAccessGate, WorkAccessMode, WorkPrincipal
from app.work.service import WorkService

OPERATOR = UserContext(user_id="local-demo-user", display_name="demo", is_demo=True)
P = WorkPrincipal(user=OPERATOR, request_id="test-request")
START = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)

BI = FieldPolicy.bidirectional
# A profile that publishes every syncable field (the capture tests never call a tracker).
EVERYTHING = MappingProfile(
    adapter_kind="FAKE_ONLY",
    unit_type_id="Task",
    fields={
        "title": FieldRule(policy=BI, remote="name"),
        "description": FieldRule(policy=BI, remote="details", format="plain_text"),
        "status": FieldRule(policy=BI, from_remote={"Q": "todo"}, to_remote={"todo": "Q"}),
        "priority": FieldRule(policy=BI, remote="priority"),
        "due_date": FieldRule(policy=BI, remote="deadline"),
        "plan": FieldRule(policy=BI, remote="start", remote_finish="finish"),
    },
)


class Clock:
    def __init__(self) -> None:
        self.t = START

    def __call__(self) -> datetime:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t = self.t + timedelta(seconds=seconds)


def make_service(
    tmp_path: Path,
    clock: Clock,
    *,
    observer: bool = True,
    mode: WorkAccessMode = WorkAccessMode.local_operator,
) -> WorkService:
    db = WorkDatabase(tmp_path / "work.sqlite3")
    return WorkService(
        db,
        WorkAccessGate(mode),
        operator=OPERATOR,
        now=clock,
        observer=TrackerObserver(clock) if observer else None,
    )


def add_connection(svc: WorkService, connection_id: str = "conn-a", adapter: str = "fake_a") -> str:
    at = svc.now().isoformat()
    with svc.db.write() as conn:
        tstore.insert_connection(
            conn,
            {
                "id": connection_id,
                "title": f"Тестовый трекер {adapter[-1].upper()}",
                "kind": "fake",
                "adapter_id": adapter,
                "mode": "fake_write",
                "state": "active",
                "created_by": OPERATOR.user_id,
                "created_at": at,
                "updated_by": OPERATOR.user_id,
                "updated_at": at,
            },
        )
    return connection_id


def add_binding(
    svc: WorkService,
    project_id: str,
    *,
    connection_id: str = "conn-a",
    space: str = "sp-alpha",
    unit: str = "Task",
    profile: MappingProfile = EVERYTHING,
    direction: str = "bidirectional",
    state: str = "active",
) -> str:
    at = svc.now().isoformat()
    binding_id = work_store.new_id()
    with svc.db.write() as conn:
        tstore.insert_binding(
            conn,
            {
                "id": binding_id,
                "connection_id": connection_id,
                "project_id": project_id,
                "remote_space_id": space,
                "direction": direction,
                "state": state,
                "create_unit_type_id": unit,
                "created_by": OPERATOR.user_id,
                "created_at": at,
                "updated_by": OPERATOR.user_id,
                "updated_at": at,
            },
        )
        tstore.insert_profile(
            conn,
            {
                "id": work_store.new_id(),
                "binding_id": binding_id,
                "unit_type_id": unit,
                "version": 1,
                "state": "approved",
                "profile_json": profile.canonical_json(),
                "profile_hash": profile.hash,
                "schema_fingerprint": "test",
                "workflow_fingerprint": "test",
                "created_by": OPERATOR.user_id,
                "created_at": at,
                "approved_by": OPERATOR.user_id,
                "approved_at": at,
            },
        )
    return binding_id


def add_link(
    svc: WorkService, task_id: str, binding_id: str, remote_id: str, connection_id: str = "conn-a"
) -> str:
    """A linked task whose last common state equals its current SKH values (as after a clean sync)."""
    at = svc.now().isoformat()
    link_id = work_store.new_id()
    with svc.db.write() as conn:
        task = work_store.get_task(conn, task_id)
        assert task is not None
        values = local_values(task)
        binding = tstore.get_binding(conn, binding_id)
        assert binding is not None
        tstore.insert_link(
            conn,
            {
                "id": link_id,
                "connection_id": connection_id,
                "binding_id": binding_id,
                "project_id": task["project_id"],
                "task_id": task_id,
                "remote_space_id": binding["remote_space_id"],
                "remote_task_id": remote_id,
                "unit_type_id": binding["create_unit_type_id"],
                "origin": "manual_link",
                "sync_state": "linked",
                "last_common_local_json": tstore.dumps(values),
                "last_common_remote_json": tstore.dumps(values),
                "created_at": at,
                "updated_at": at,
            },
        )
    return link_id


def lease(svc: WorkService, connection_id: str = "conn-a", owner: str = "worker-1", ttl: float = 60) -> int:
    with svc.db.write() as conn:
        token = tstore.acquire_lease(conn, f"sync:{connection_id}", owner, svc.now(), ttl)
    assert token is not None
    return token


def integration(connection_id: str, context: InboundContext | None) -> WorkPrincipal:
    user = UserContext(
        user_id=f"tracker:{connection_id}", display_name="Тестовый трекер (синхронизация)", is_demo=False
    )
    return WorkPrincipal(
        user=user, request_id=f"sync-{connection_id}", integration=IntegrationActor(connection_id, context)
    )


def rows(svc: WorkService, sql: str, *params: Any) -> list[sqlite3.Row]:
    with svc.db.read() as conn:
        return list(conn.execute(sql, params))


def outbox(svc: WorkService) -> list[sqlite3.Row]:
    return rows(svc, "SELECT * FROM work_sync_outbox ORDER BY seq")


def count(svc: WorkService, table: str) -> int:
    return int(rows(svc, f"SELECT COUNT(*) FROM {table}")[0][0])  # noqa: S608 - test helper, fixed names
