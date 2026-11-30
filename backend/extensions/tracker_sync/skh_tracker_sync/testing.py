"""Shared set-up of the M11 tests: a real work.sqlite3, a real WorkService with the tracker observer, a test clock,
and direct rows for connections / bindings / profiles / links where a test is about the seam, not the admin flow."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.domain.models import UserContext
from app.extensions.schema import apply_extension_schema
from app.work import store as work_store
from app.work.db import WorkDatabase
from app.work.models import TaskUpdate
from app.work.permissions import IntegrationActor, WorkAccessGate, WorkAccessMode, WorkPrincipal
from app.work.service import PlannedTask, PlanToApply, WorkService
from skh_tracker_sync import store as tstore
from skh_tracker_sync.mapping import local_values
from skh_tracker_sync.migrations import SCHEMA
from skh_tracker_sync.observer import InboundContext, TrackerObserver
from skh_tracker_sync.profile import FieldPolicy, FieldRule, MappingProfile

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
    apply_extension_schema(
        db, SCHEMA
    )  # what activating the module does (the core alone has no tracker tables)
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
    schema_fp: str = "test",
    workflow_fp: str = "test",
    auto_import: bool = True,
    auto_export: bool = True,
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
                "auto_import_new": int(auto_import),
                "auto_export_new": int(auto_export),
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
                "schema_fingerprint": schema_fp,
                "workflow_fingerprint": workflow_fp,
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


class World:
    """One SKH project, real WorkService + work.sqlite3, synthetic trackers and SyncEngines over them."""

    def __init__(self, tmp_path: Path, key: str = "SYN") -> None:
        from app.work.models import ProjectCreate

        self.clock = Clock()
        self.svc = make_service(tmp_path, self.clock)
        self.fakes: dict[str, Any] = {}
        self.project = self.svc.create_project(P, ProjectCreate(key=key, title="Проект синхронизации")).id
        self._engines: dict[str, Any] = {}

    def connect(self, connection_id: str, fake: Any, profile: MappingProfile, **binding: Any) -> str:
        import asyncio

        self.fakes[connection_id] = fake
        add_connection(self.svc, connection_id, fake.adapter_id)
        space = asyncio.run(fake.list_spaces())[0].id
        schema = asyncio.run(fake.schema(space, profile.unit_type_id))
        workflow = asyncio.run(fake.workflow(space, profile.unit_type_id))
        return add_binding(
            self.svc,
            self.project,
            connection_id=connection_id,
            space=space,
            unit=profile.unit_type_id,
            profile=profile,
            schema_fp=schema.fingerprint,
            workflow_fp=workflow.fingerprint,
            **binding,
        )

    def engine(self, owner: str = "worker-1", **options: Any) -> Any:
        from skh_tracker_sync.engine import SyncEngine

        if owner not in self._engines or options:
            self._engines[owner] = SyncEngine(
                self.svc,
                lambda row: self.fakes[row["id"]],
                now=self.clock,
                owner=owner,
                base_backoff=1.0,
                **options,
            )
        return self._engines[owner]

    def tick(self, connection_id: str, owner: str = "worker-1") -> Any:
        import asyncio

        return asyncio.run(self.engine(owner).tick(connection_id))

    def settle(self, *connection_ids: str, max_rounds: int = 8) -> int:
        """Tick every connection until a whole round does nothing; returns the rounds used (bounded: no loops)."""
        for round_no in range(1, max_rounds + 1):
            reports = [self.tick(cid) for cid in connection_ids]
            self.clock.advance(1)
            if not any(r.busy for r in reports):
                return round_no
        raise AssertionError(f"sync did not settle in {max_rounds} rounds")

    def task(self, ref: str) -> Any:
        return self.svc.get_task(P, ref)

    def link(self, task_id: str, connection_id: str) -> sqlite3.Row:
        [row] = rows(
            self.svc,
            "SELECT * FROM tracker_task_links WHERE task_id = ? AND connection_id = ?",
            task_id,
            connection_id,
        )
        return row

    def conflicts(self, state: str = "open") -> list[sqlite3.Row]:
        return rows(self.svc, "SELECT * FROM tracker_conflicts WHERE state = ? ORDER BY created_at", state)


class Admin:
    """The operator flow through TrackerAdminService (no direct rows), over the same World."""

    def __init__(self, world: World) -> None:
        from skh_tracker_sync.service import FakeRegistry, TrackerAdminService

        self.world = world
        self.registry = FakeRegistry(None)
        engine = world.engine()
        engine.ports = self.registry.get
        self.service = TrackerAdminService(world.svc, self.registry, engine, now=world.clock)

    def run(self, coro: Any) -> Any:
        import asyncio

        return asyncio.run(coro)

    def connect(
        self, adapter: str, *, template: bool = True, direction: str = "bidirectional", **binding: Any
    ) -> tuple[str, str]:
        from skh_tracker_sync.service import BindingCreate, ConnectionCreate, ProfileCreate

        svc = self.service
        connection = svc.create_connection(P, ConnectionCreate(adapter_id=adapter))
        found = self.run(svc.discover(P, connection["id"]))
        space = found["spaces"][0]
        unit = space["unit_types"][0]["id"]
        made = self.run(
            svc.create_binding(
                P,
                BindingCreate(
                    connection_id=connection["id"],
                    project_id=self.world.project,
                    remote_space_id=space["id"],
                    direction=direction,
                    create_unit_type_id=unit,
                    **binding,
                ),
            )
        )
        if template:
            profile = self.run(
                svc.propose_profile(P, made["id"], ProfileCreate(unit_type_id=unit, template=True))
            )
            self.run(svc.approve_profile(P, profile["id"]))
        self.world.fakes[connection["id"]] = self.registry.fake(connection["id"], adapter)
        return connection["id"], made["id"]


def plan(world: World, titles: list[str], *, statuses: dict[int, str] | None = None) -> tuple[str, list[str]]:
    """«AI план» applied through the REAL WorkService path: N tasks in ONE transaction, correlation = proposal id."""
    proposal_id = f"WAP-{work_store.new_id()[:16]}"
    with world.svc.db.write() as conn:
        work_store.insert_proposal(
            conn,
            {
                "id": proposal_id,
                "project_id": world.project,
                "actor_id": P.user.user_id,
                "kind": "task_plan",
                "schema_version": "work_plan.v1",
                "status": "suggested",
                "provider": "scripted",
                "request_text": "план",
                "goal": "",
                "parent_task_id": None,
                "start_date": None,
                "base_plan_revision": 1,
                "sources_json": "[]",
                "plan_json": '{"tasks": [], "dependencies": []}',
                "issues_json": "[]",
                "assumptions_json": "[]",
                "created_at": "2026-11-30T00:00:00+00:00",
                "expires_at": "2026-12-30T00:00:00+00:00",
            },
        )
    planned = tuple(
        PlannedTask(
            local_id=f"t{i}",
            title=title,
            description="",
            priority="medium",
            estimate=None,
            milestone=False,
            parent_local_id=None,
            assignee_id=None,
            start=None,
            end=None,
            sources=(),
        )
        for i, title in enumerate(titles)
    )
    result = world.svc.apply_task_plan(
        P,
        proposal_id,
        client_request_id=f"apply-{proposal_id}",
        request_hash="h",
        prepare=lambda row, project: PlanToApply(tasks=planned, dependencies=(), anchor_id=None),
    )
    ids = [t.id for t in result.created_tasks]
    for index, status in (statuses or {}).items():
        task = world.task(ids[index])
        world.svc.update_task(P, ids[index], TaskUpdate(expected_version=task.version, status=status))
    return proposal_id, ids
