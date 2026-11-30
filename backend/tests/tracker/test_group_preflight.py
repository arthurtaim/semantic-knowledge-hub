"""Group preflight (ADR decision 9.5): a multi-task operation (AI plan, Gantt apply, M7 change-set, initial-sync
export) is checked AS A WHOLE before its first remote write. One failing member → zero remote writes from the group,
an actionable item for the failing member, nobody marked done. A passing group is then sent member by member; a
network failure can still leave it partial — progress «completed/total» is visible and recovery is safe. No claim of
a distributed transaction."""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path
from typing import Any

from app.tracker import errors
from app.tracker import store as tstore
from app.tracker.fakes import FakeTrackerA, FakeTrackerB
from app.tracker.fakes.profiles import FAKE_A_PROFILE, FAKE_B_PROFILE
from app.tracker.models import RemoteCreateCommand, RemoteTaskSnapshot
from app.tracker.profile import FieldPolicy, FieldRule
from app.work import store as work_store
from app.work.models import (
    DependencyCreate,
    ScheduleApplyRequest,
    SchedulePreviewRequest,
    TaskCreate,
    TaskDateChange,
    TaskUpdate,
)
from app.work.service import PlannedTask, PlanToApply
from tests.tracker.helpers import P, World, rows


def _plan(
    world: World, titles: list[str], *, statuses: dict[int, str] | None = None
) -> tuple[str, list[str]]:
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
        world.svc.update_task(P, ids[index], TaskUpdate(expected_version=task.version, status=status))  # type: ignore[arg-type]
    return proposal_id, ids


def _group_items(world: World, group: str) -> list[Any]:
    return rows(world.svc, "SELECT * FROM work_sync_outbox WHERE group_key = ? ORDER BY seq", group)


def test_one_invalid_member_means_zero_remote_writes_and_an_actionable_item(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    group, ids = _plan(world, ["Первая", "Я" * 111, "Третья"])  # the 2nd is over the remote title limit
    world.settle("conn-b")
    assert fake.calls["create_task"] == 0 and fake.task_count() == 0  # zero writes from the group
    items = _group_items(world, group)
    assert {i["state"] for i in items} == {"blocked"} and {i["last_error_code"] for i in items} == {
        "group_preflight_failed"
    }
    [conflict] = world.conflicts()
    detail = json.loads(conflict["detail_json"])
    assert conflict["task_id"] == ids[1] and detail["code"] == "title_too_long"
    assert detail["group"] == group and detail["group_size"] == 3
    [summary] = tstore_groups(world, "conn-b")
    assert (summary["total"], summary["completed"], summary["blocked"]) == (3, 0, 3)


def tstore_groups(world: World, connection_id: str) -> list[dict[str, Any]]:
    with world.svc.db.read() as conn:
        return tstore.group_summaries(conn, connection_id)


def test_fixing_the_failing_member_releases_the_whole_group(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    group, ids = _plan(world, ["Первая", "Я" * 111, "Третья"])
    world.settle("conn-b")
    task = world.task(ids[1])
    world.svc.update_task(P, ids[1], TaskUpdate(expected_version=task.version, title="Короткое название"))
    world.settle("conn-b")
    assert fake.task_count() == 3 and fake.calls["create_task"] == 3
    assert {i["state"] for i in _group_items(world, group)} <= {"done"}
    assert tstore_groups(world, "conn-b") == []  # a completed group is no longer listed


def test_an_unreachable_status_of_one_member_fails_the_group(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    _, ids = _plan(world, ["Готовая", "Новая"])
    # the status change is a separate single update, the group itself stays the plan
    task = world.task(ids[0])
    world.svc.update_task(P, ids[0], TaskUpdate(expected_version=task.version, status="done"))
    world.settle("conn-b")
    assert fake.calls["create_task"] == 0
    assert [(c["task_id"], c["kind"]) for c in world.conflicts()] == [(ids[0], "workflow_blocked")]


def test_a_valid_group_larger_than_the_batch_is_sent_in_one_go(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    _, ids = _plan(world, [f"Задача {i}" for i in range(5)])
    world.engine("worker-1", batch=2)
    report = world.tick("conn-a")
    assert report.outbound["created"] == 5 and fake.task_count() == 5
    assert all(world.link(t, "conn-a")["sync_state"] == "linked" for t in ids)


def test_a_gantt_group_with_an_open_conflict_sends_nothing(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    rules = dict(FAKE_B_PROFILE.fields)
    rules["plan"] = FieldRule(
        policy=FieldPolicy.bidirectional, remote="planned_start", remote_finish="planned_finish"
    )
    world.connect("conn-b", fake, FAKE_B_PROFILE.model_copy(update={"fields": rules}))
    first = world.svc.create_task(
        P, world.project, TaskCreate(title="Первая", start_date=date(2026, 12, 7), duration_workdays=2)
    ).id
    second = world.svc.create_task(
        P, world.project, TaskCreate(title="Вторая", start_date=date(2026, 12, 9), duration_workdays=2)
    ).id
    world.svc.add_dependency(P, second, DependencyCreate(predecessor_task_id=first))
    world.settle("conn-b")
    remote_second = world.link(second, "conn-b")["remote_task_id"]
    task = world.task(second)
    world.svc.update_task(P, second, TaskUpdate(expected_version=task.version, title="Правка SKH"))
    fake.remote_edit(remote_second, fields={"summary": "Правка трекера"})
    world.settle("conn-b")
    assert [c["kind"] for c in world.conflicts()] == ["field_conflict"]
    writes = fake.calls["update_fields"]
    preview = world.svc.preview(
        P,
        world.project,
        SchedulePreviewRequest(
            changes=[TaskDateChange(task_id=first, start_date=date(2026, 12, 14), duration_workdays=2)]
        ),
    )
    world.svc.apply(
        P,
        world.project,
        ScheduleApplyRequest(
            preview_id=preview.preview_id,
            expected_plan_revision=preview.base_plan_revision,
            client_request_id="gantt-apply-1",
        ),
    )
    world.settle("conn-b")
    assert fake.calls["update_fields"] == writes  # the moved first task is NOT sent alone
    assert {i["last_error_code"] for i in _group_items(world, preview.preview_id)} == {
        "group_preflight_failed"
    }


def test_a_network_failure_mid_group_shows_progress_and_recovers_without_duplicates(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    _plan(world, ["Один", "Два", "Три"])
    fake.faults.inject(
        "get_task", errors.TemporarilyUnavailable("503", applied=False)
    )  # read-after-write of #1 ok?
    fake.faults.clear()
    original = fake.create_task
    calls = {"n": 0}

    async def flaky(command: RemoteCreateCommand, key: str | None) -> RemoteTaskSnapshot:
        calls["n"] += 1
        if calls["n"] == 2:
            raise errors.TemporarilyUnavailable("503", applied=False)  # certainly not applied
        return await original(command, key)

    fake.create_task = flaky  # type: ignore[method-assign]
    report = world.tick("conn-a")
    assert report.outbound["created"] == 1 and report.outbound["retry"] == 1
    [summary] = tstore_groups(world, "conn-a")
    assert (summary["total"], summary["completed"]) == (3, 1)  # partial, and said so
    world.clock.advance(3600)
    world.settle("conn-a")
    assert fake.task_count() == 3  # each member exactly once
    assert tstore_groups(world, "conn-a") == []


class Hanging(FakeTrackerA):
    during: Any = None

    async def create_task(
        self, command: RemoteCreateCommand, operation_key: str | None
    ) -> RemoteTaskSnapshot:
        snapshot = await super().create_task(command, operation_key)
        if self.during is not None:
            hook, self.during = self.during, None
            await hook()
        return snapshot


def test_a_worker_lost_mid_group_never_duplicates_and_the_group_waits_for_reconciliation(
    tmp_path: Path,
) -> None:
    world = World(tmp_path)
    fake = Hanging()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    _, ids = _plan(world, ["Один", "Два", "Три"])

    async def takeover() -> (
        None
    ):  # worker-1 hangs after its first remote create; worker-2 takes the lease over
        world.clock.advance(120)
        assert (await world.engine("worker-2").tick("conn-a")).acquired

    fake.during = takeover
    assert world.tick("conn-a", owner="worker-1").stopped == "lease_lost"
    assert fake.task_count() == 1  # nothing was created twice
    states = {
        t: world.link(t, "conn-a")["sync_state"]
        for t in ids
        if rows(world.svc, "SELECT 1 FROM tracker_task_links WHERE task_id = ?", t)
    }
    assert list(states.values()) == ["needs_reconciliation"]
    world.settle("conn-a")
    assert (
        fake.task_count() == 1
    )  # the rest of the group waits for the reconciliation, it is not sent around it


def test_concurrent_workers_send_each_group_member_once(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = Hanging()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    _plan(world, ["Один", "Два"])
    second: list[Any] = []

    async def compete() -> None:
        second.append(await world.engine("worker-2").tick("conn-a"))  # the lease is held: worker-2 stays out

    fake.during = compete
    world.tick("conn-a", owner="worker-1")
    assert second[0].acquired is False and fake.task_count() == 2 and fake.calls["create_task"] == 2


def test_the_initial_sync_export_is_a_group(tmp_path: Path) -> None:
    from app.tracker.service import ApplyRequest, PreviewRequest
    from tests.tracker.helpers import Admin

    world = World(tmp_path)
    admin = Admin(world)
    good = world.svc.create_task(P, world.project, TaskCreate(title="Подходит")).id
    bad = world.svc.create_task(P, world.project, TaskCreate(title="Будет готова сразу", status="done")).id
    cid, bid = admin.connect("fake_b")
    preview = admin.run(admin.service.preview_initial_sync(P, bid, PreviewRequest()))
    admin.run(
        admin.service.apply_initial_sync(
            P,
            bid,
            ApplyRequest(
                preview_id=preview["preview_id"],
                fingerprint=preview["fingerprint"],
                create_remote=[good, bad],
            ),
        )
    )
    world.settle(cid)
    assert (
        world.fakes[cid].calls["create_task"] == 0
    )  # «done» is unreachable from CREATED: the export waits as a whole
    assert {i["group_key"] for i in rows(world.svc, "SELECT group_key FROM work_sync_outbox")} == {
        preview["preview_id"]
    }


_ = asyncio
