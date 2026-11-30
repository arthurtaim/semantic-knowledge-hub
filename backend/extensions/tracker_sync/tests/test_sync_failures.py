"""M11 failure modes on the real path (WorkService + work.sqlite3 + SyncEngine + synthetic trackers):
T03, T05, T14, T17, T19, T21, T23 and the owner's idempotency requirements (req. 2): lost answers after a successful
write, worker restart, lease expiry and competing workers — never a duplicate task."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from skh_tracker_sync import errors
from skh_tracker_sync import store as tstore
from skh_tracker_sync.adapters import FakeTrackerA, FakeTrackerB
from skh_tracker_sync.adapters.profiles import FAKE_A_PROFILE, FAKE_B_PROFILE
from skh_tracker_sync.models import RemoteCreateCommand, RemoteTaskSnapshot
from skh_tracker_sync.testing import P, World, count, rows

from app.work.models import DependencyCreate, TaskCreate, TaskUpdate

SOURCES = Path(__file__).resolve().parents[1] / "skh_tracker_sync"


def _create(world: World, title: str = "Задача", **fields: object) -> str:
    return world.svc.create_task(P, world.project, TaskCreate(title=title, **fields)).id  # type: ignore[arg-type]


def _edit(world: World, task_id: str, **fields: object) -> None:
    task = world.task(task_id)
    world.svc.update_task(P, task_id, TaskUpdate(expected_version=task.version, **fields))  # type: ignore[arg-type]


def _remote(world: World, task_id: str, connection_id: str) -> dict[str, Any]:
    fake = world.fakes[connection_id]
    record: dict[str, Any] = fake.state["tasks"][world.link(task_id, connection_id)["remote_task_id"]]
    return record


def test_t03_required_fields_block_the_create_before_any_remote_call(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    no_component = FAKE_B_PROFILE.model_copy(
        update={"remote_defaults": {"unitType": FAKE_B_PROFILE.remote_defaults["unitType"]}}
    )
    world.connect("conn-b", fake, no_component)
    task_id = _create(world)
    world.settle("conn-b")
    assert fake.calls["create_task"] == 0 and fake.task_count() == 0
    [conflict] = world.conflicts()
    assert conflict["kind"] == "validation_error" and conflict["task_id"] == task_id
    assert json.loads(conflict["detail_json"]) == {
        "code": "required_missing",
        "remote_field": "service_component",
    }


def test_t05_no_vendor_branches_in_the_orchestrator() -> None:
    vendor = re.compile(
        r"\bfake_[ab]\b|\bALPHA|\bQAX\b|qa-space|sp-alpha|\bQUEUED\b|\bBACKLOG\b|\bCREATED\b|\bChangeRequest\b"
        r"|[Ss]ber[Tt]rack|[Ss]ber[Tt]ech|\bunitType\b|service_component"
    )
    for name in ("engine.py", "mapping.py", "observer.py", "store.py", "profile.py", "richtext.py"):
        text = (SOURCES / name).read_text(encoding="utf-8")
        assert not vendor.findall(text), (name, vendor.findall(text))


def test_t14_a_lost_create_acknowledgement_never_creates_twice(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    fake.faults.inject("create_task", errors.RemoteCreateUncertain("timeout after commit"), after_write=True)
    task_id = _create(world)
    for _ in range(4):
        world.tick("conn-b")
        world.clock.advance(3600)
    assert fake.task_count() == 1 and fake.calls["create_task"] == 1
    link = world.link(task_id, "conn-b")
    assert link["sync_state"] == "needs_reconciliation" and link["remote_task_id"] is None
    assert [c["kind"] for c in world.conflicts()] == ["remote_create_uncertain"]
    assert count(world.svc, "work_tasks") == 1  # our own uncertain create was NOT imported back as a new task
    held = rows(world.svc, "SELECT result_code FROM tracker_inbox WHERE state = 'blocked'")
    assert [r[0] for r in held] == ["held_uncertain_create"]


def test_t14_with_a_confirmed_operation_key_lookup_the_link_is_recovered(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB(find_by_operation_key=True)
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    fake.faults.inject(
        "create_task", errors.TemporarilyUnavailable("504"), after_write=True
    )  # outcome unknown
    task_id = _create(world)
    world.settle("conn-b")
    link = world.link(task_id, "conn-b")
    [remote] = fake.state["tasks"].values()
    assert link["sync_state"] == "linked" and link["remote_task_id"] == remote["id"]
    assert fake.calls["create_task"] == 1 and world.conflicts() == []
    assert world.conflicts("resolved")[0]["kind"] == "remote_create_uncertain"
    assert (
        count(world.svc, "work_tasks") == 1
    )  # the held import was re-evaluated as the linked task, no duplicate


def test_owner_req2_lost_answer_after_a_successful_update_is_not_written_twice(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = _create(world)
    world.settle("conn-a")
    fake.faults.inject(
        "update_fields", errors.TemporarilyUnavailable("timeout", applied=None), after_write=True
    )
    _edit(world, task_id, title="Записано, ответ потерян")
    report = world.tick("conn-a")
    assert report.outbound["retry"] == 1 and fake.calls["update_fields"] == 1
    world.clock.advance(60)
    world.settle("conn-a")
    assert (
        fake.calls["update_fields"] == 1
    )  # the retry saw the value already there: converged, no second write
    assert _remote(world, task_id, "conn-a")["fields"]["name"] == "Записано, ответ потерян"
    assert rows(world.svc, "SELECT COUNT(*) FROM work_sync_outbox WHERE state = 'done'")[0][0] == 2


def test_owner_req2_competing_workers_and_a_lease_takeover_never_duplicate(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = HangingTracker()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    with world.svc.db.write() as conn:  # worker-1 holds the lease
        assert tstore.acquire_lease(conn, "sync:conn-a", "worker-1", world.clock(), 60) is not None
    assert world.tick("conn-a", owner="worker-2").acquired is False  # the second worker stays out
    world.clock.advance(61)
    task_id = _create(world)
    fake.during_create = lambda: _takeover(world)  # worker-1 hangs after the remote create; its lease expires
    report = world.tick("conn-a", owner="worker-1")
    assert report.stopped == "lease_lost"  # its late commit is fenced off
    assert fake.task_count() == 1 and fake.calls["create_task"] == 1
    link = world.link(task_id, "conn-a")
    assert link["sync_state"] == "needs_reconciliation"  # worker-2 recovered it: no second create
    world.settle("conn-a")
    assert fake.task_count() == 1


class HangingTracker(FakeTrackerA):
    during_create: Any = None

    async def create_task(
        self, command: RemoteCreateCommand, operation_key: str | None
    ) -> RemoteTaskSnapshot:
        snapshot = await super().create_task(command, operation_key)
        if self.during_create is not None:
            hook, self.during_create = self.during_create, None
            await hook()
        return snapshot


async def _takeover(world: World) -> None:
    world.clock.advance(120)
    report = await world.engine("worker-2").tick("conn-a")
    assert report.acquired


def test_t17_inbound_dates_that_break_fs_or_a_lock_become_a_conflict(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    first = _create(world, title="Предшественник", start_date=date(2026, 12, 7), duration_workdays=3)
    second = _create(world, title="Последователь", start_date=date(2026, 12, 10), duration_workdays=2)
    locked = _create(
        world, title="Закреплённая", start_date=date(2026, 12, 14), duration_workdays=1, date_locked=True
    )
    world.svc.add_dependency(P, second, DependencyCreate(predecessor_task_id=first))
    world.settle("conn-b")
    before = {t: (world.task(t).start_date, world.task(t).end_exclusive) for t in (first, second, locked)}
    fake.remote_edit(
        world.link(second, "conn-b")["remote_task_id"],
        fields={"planned_start": "2026-12-08", "planned_finish": "2026-12-09"},
    )
    fake.remote_edit(
        world.link(locked, "conn-b")["remote_task_id"],
        fields={"planned_start": "2026-12-21", "planned_finish": "2026-12-21"},
    )
    world.settle("conn-b")
    assert {
        t: (world.task(t).start_date, world.task(t).end_exclusive) for t in (first, second, locked)
    } == before
    kinds = {(c["task_id"], c["kind"], c["field"]) for c in world.conflicts()}
    assert {(second, "local_schedule_conflict", "plan"), (locked, "local_schedule_conflict", "plan")} <= kinds
    reasons = {json.loads(c["detail_json"])["reason"] for c in world.conflicts()}
    assert {"fs_violation", "task_locked"} <= reasons


def test_t19_a_schema_change_pauses_the_binding_and_keeps_the_queue(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    binding = world.connect("conn-b", fake, FAKE_B_PROFILE)
    task_id = _create(world)
    world.settle("conn-b")
    fake.bump_schema()
    _edit(world, task_id, title="После смены схемы")
    world.tick("conn-b")
    [row] = rows(world.svc, "SELECT state, pause_reason FROM tracker_project_bindings WHERE id = ?", binding)
    assert tuple(row) == ("paused_schema_changed", "schema:ChangeRequest")
    assert fake.calls["update_fields"] == 0
    assert rows(world.svc, "SELECT COUNT(*) FROM work_sync_outbox WHERE state = 'pending'")[0][0] == 1  # kept
    assert [c["kind"] for c in world.conflicts()] == ["schema_changed"]
    world.settle("conn-b")
    assert fake.calls["update_fields"] == 0  # nothing applied with the old mapping


def test_t21_auth_permission_rate_limit_and_outage_are_typed_and_never_success(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = _create(world)
    world.settle("conn-a")
    # 429: retried after Retry-After, not before
    fake.faults.inject("update_fields", errors.RateLimited(retry_after=30))
    _edit(world, task_id, title="429")
    assert world.tick("conn-a").outbound["retry"] == 1
    [item] = rows(world.svc, "SELECT * FROM work_sync_outbox WHERE state = 'pending'")
    assert datetime.fromisoformat(item["next_attempt_at"]) >= world.clock() + timedelta(seconds=30)
    assert world.tick("conn-a").outbound["updated"] == 0
    world.clock.advance(31)
    assert world.tick("conn-a").outbound["updated"] == 1
    # 403 on the task: a typed item for a person, no retries
    fake.faults.inject("get_task", errors.PermissionDenied("forbidden"))
    _edit(world, task_id, title="403")
    world.tick("conn-a")
    assert [c["kind"] for c in world.conflicts()] == ["permission_denied"]
    assert rows(world.svc, "SELECT state FROM work_sync_outbox ORDER BY seq DESC LIMIT 1")[0][0] == "blocked"
    # 5xx forever: bounded backoff, then dead letter — never «done»
    fast = world.engine("worker-3", max_attempts=3)
    fake.faults.inject("get_task", errors.TemporarilyUnavailable("503", applied=False), times=99)
    _edit(world, task_id, priority="high")
    for _ in range(4):
        asyncio.run(fast.tick("conn-a"))
        world.clock.advance(3600)
    assert rows(world.svc, "SELECT state FROM work_sync_outbox ORDER BY seq DESC LIMIT 1")[0][0] == "dead"
    assert "dead_letter" in [c["kind"] for c in world.conflicts()]
    fake.faults.clear()
    # 401: the connection pauses; no further calls until a person resumes it
    fake.faults.inject("capabilities", errors.AuthDenied("expired"))
    assert world.tick("conn-a").stopped == "auth_denied"
    assert rows(world.svc, "SELECT state FROM tracker_connections")[0][0] == "paused_auth"
    calls = sum(fake.calls.values())
    assert world.tick("conn-a").stopped == "connection_inactive" and sum(fake.calls.values()) == calls


def test_t23_archive_delete_move_are_flagged_never_propagated(tmp_path: Path) -> None:
    world = World(tmp_path)
    a, b = FakeTrackerA(), FakeTrackerB()
    world.connect("conn-a", a, FAKE_A_PROFILE)
    world.connect("conn-b", b, FAKE_B_PROFILE)
    archived, deleted, moved = (
        _create(world, "В архив"),
        _create(world, "Удалят"),
        _create(world, "Перенесут"),
    )
    world.settle("conn-a", "conn-b")
    remote_before = json.dumps(_remote(world, archived, "conn-a"), sort_keys=True)
    task = world.task(archived)
    world.svc.archive_task(P, archived, task.version, cascade=False)
    a.remote_delete(world.link(deleted, "conn-a")["remote_task_id"])
    b.remote_move(world.link(moved, "conn-b")["remote_task_id"], "qa-space-02")
    world.settle("conn-a", "conn-b")
    assert (
        json.dumps(_remote(world, archived, "conn-a"), sort_keys=True) == remote_before
    )  # not closed remotely
    assert world.link(archived, "conn-a")["sync_state"] == "local_archived"
    assert world.link(deleted, "conn-a")["sync_state"] == "external_missing"
    assert world.link(moved, "conn-b")["sync_state"] == "remote_moved"
    assert (
        world.task(deleted).archived_at is None and world.task(moved).archived_at is None
    )  # nothing archived here
    assert {c["kind"] for c in world.conflicts()} >= {"local_archived", "external_missing", "remote_moved"}
    restored = world.svc.restore_task(P, archived, world.task(archived).version)
    world.settle("conn-a", "conn-b")
    assert restored.archived_at is None and world.link(archived, "conn-a")["sync_state"] == "linked"
    assert count(world.svc, "work_tasks") == 3
