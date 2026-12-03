"""Findings of the independent audit of PR #15 (2026-11-30), each pinned by the CORRECT behaviour: overlapping groups,
dismissed refusals, cross-binding retries, resolution on stale values, cross-binding superseding, refusals inside a
group, a dismissed group member, edits made while the sync was off, foreign counters, traceability, a reported
downgrade and a pause in the middle of a tick."""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from skh_tracker_sync import errors
from skh_tracker_sync.adapters import FakeTrackerA, FakeTrackerB
from skh_tracker_sync.adapters.profiles import FAKE_A_PROFILE, FAKE_B_PROFILE
from skh_tracker_sync.engine import SyncEngine
from skh_tracker_sync.profile import FieldPolicy, FieldRule
from skh_tracker_sync.service import FakeRegistry, ResolveRequest, TrackerAdminService
from skh_tracker_sync.testing import Clock, P, World, add_binding, add_connection, count, make_service, rows
from skh_tracker_sync.testing import plan as _plan

from app.domain.models import UserContext
from app.errors import ApiError
from app.tools import work_db
from app.work.db import WorkDatabase
from app.work.models import (
    ProjectCreate,
    ScheduleApplyRequest,
    SchedulePreviewRequest,
    TaskCreate,
    TaskDateChange,
    TaskUpdate,
)
from app.work.permissions import WorkAccessMode, WorkPrincipal
from app.work.service import WorkService

ANNA = WorkPrincipal(user=UserContext(user_id="anna", display_name="Анна", is_demo=False), request_id="r1")
BORIS = WorkPrincipal(user=UserContext(user_id="boris", display_name="Борис", is_demo=False), request_id="r2")


def _edit(world: World, task_id: str, **fields: object) -> None:
    task = world.task(task_id)
    world.svc.update_task(P, task_id, TaskUpdate(expected_version=task.version, **fields))  # type: ignore[arg-type]


def _admin(world: World, connection_id: str) -> TrackerAdminService:
    registry = FakeRegistry(None)
    registry._instances[connection_id] = world.fakes[connection_id]
    return TrackerAdminService(world.svc, registry, world.engine(), now=world.clock)


def _b_with_plan() -> Any:
    rules = dict(FAKE_B_PROFILE.fields)
    rules["plan"] = FieldRule(
        policy=FieldPolicy.bidirectional, remote="planned_start", remote_finish="planned_finish"
    )
    return FAKE_B_PROFILE.model_copy(update={"fields": rules})


def _gantt(world: World, changes: list[tuple[str, date]], key: str) -> str:
    preview = world.svc.preview(
        P,
        world.project,
        SchedulePreviewRequest(
            changes=[TaskDateChange(task_id=t, start_date=d, duration_workdays=2) for t, d in changes]
        ),
    )
    world.svc.apply(
        P,
        world.project,
        ScheduleApplyRequest(
            preview_id=preview.preview_id,
            expected_plan_revision=preview.base_plan_revision,
            client_request_id=key,
        ),
    )
    return preview.preview_id


# --- D1: overlapping groups ---------------------------------------------------------------------------------------
def test_d1_overlapping_groups_are_checked_together_and_send_nothing_if_one_member_fails(
    tmp_path: Path,
) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, _b_with_plan())
    ids = [
        world.svc.create_task(
            P, world.project, TaskCreate(title=f"T{i}", start_date=date(2026, 12, 7), duration_workdays=2)
        ).id
        for i in (1, 2, 3)
    ]
    world.settle("conn-b")
    t1, t2, t3 = ids
    remote = {t: world.link(t, "conn-b")["remote_task_id"] for t in ids}
    _edit(world, t3, title="T3 SKH")
    fake.remote_edit(remote[t3], fields={"summary": "T3 remote"})
    world.settle("conn-b")
    before = {t: dict(fake.state["tasks"][remote[t]]["fields"]) for t in ids}
    _gantt(world, [(t1, date(2026, 12, 14)), (t2, date(2026, 12, 14))], "gantt-apply-g1")
    _gantt(world, [(t2, date(2026, 12, 21)), (t3, date(2026, 12, 21))], "gantt-apply-g2")
    writes = fake.calls["update_fields"]
    world.settle("conn-b")
    assert fake.calls["update_fields"] == writes  # G1 and G2 share T2: one failing member holds BOTH
    assert {t: dict(fake.state["tasks"][remote[t]]["fields"]) for t in ids} == before


# --- D2: a dismissed refusal must not linger as «waiting» ----------------------------------------------------------
def test_d2_a_dismissed_refusal_does_not_swallow_a_later_revert(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = world.svc.create_task(P, world.project, TaskCreate(title="A")).id
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    _edit(world, task_id, title="B")
    fake.faults.inject("update_fields", errors.RemoteValidationError("refused"))
    world.settle("conn-a")
    [conflict] = world.conflicts()
    asyncio.run(_admin(world, "conn-a").resolve_conflict(P, conflict["id"], ResolveRequest(action="dismiss")))
    world.settle("conn-a")
    _edit(world, task_id, title="C")
    world.settle("conn-a")
    _edit(world, task_id, title="B")
    world.settle("conn-a")
    assert fake.state["tasks"][remote_id]["fields"]["name"] == world.task(task_id).title == "B"
    assert rows(world.svc, "SELECT COUNT(*) FROM work_sync_outbox WHERE state = 'blocked'")[0][0] == 0


# --- D3 / D5: cross-binding isolation ---------------------------------------------------------------------------------
def _two_projects(tmp_path: Path, p1_profile: Any = FAKE_A_PROFILE, p2_first: bool = False) -> dict[str, Any]:
    clock = Clock()
    svc = make_service(tmp_path, clock, mode=WorkAccessMode.membership)
    p1 = svc.create_project(ANNA, ProjectCreate(key="ONE", title="Проект Анны")).id
    p2 = svc.create_project(BORIS, ProjectCreate(key="TWO", title="Проект Бориса")).id
    fake = FakeTrackerA()
    add_connection(svc, "conn-a")
    fps = {
        s: (
            asyncio.run(fake.schema(s, "Task")).fingerprint,
            asyncio.run(fake.workflow(s, "Task")).fingerprint,
        )
        for s in ("sp-alpha", "sp-alpha-2")
    }
    order = [("b2", p2, "sp-alpha-2", FAKE_A_PROFILE), ("b1", p1, "sp-alpha", p1_profile)]
    if not p2_first:
        order.reverse()
    out: dict[str, Any] = {"svc": svc, "clock": clock, "fake": fake, "p1": p1, "p2": p2}
    for name, project, space, profile in order:
        out[name] = add_binding(
            svc, project, space=space, profile=profile, schema_fp=fps[space][0], workflow_fp=fps[space][1]
        )
        clock.advance(1)
    out["engine"] = SyncEngine(svc, lambda row: fake, now=clock, owner="w")
    registry = FakeRegistry(None)
    registry._instances["conn-a"] = fake
    out["admin"] = TrackerAdminService(svc, registry, out["engine"], now=clock)
    return out


def _tick(w: dict[str, Any]) -> Any:
    report = asyncio.run(w["engine"].tick("conn-a"))
    w["clock"].advance(1)
    return report


def test_d3_a_retry_in_one_project_never_flags_another_projects_link(tmp_path: Path) -> None:
    rules = dict(FAKE_A_PROFILE.fields)
    status = rules["status"]
    rules["status"] = status.model_copy(
        update={"from_remote": {k: v for k, v in status.from_remote.items() if k != "ACTIVE"}}
    )
    w = _two_projects(tmp_path, FAKE_A_PROFILE.model_copy(update={"fields": rules}))
    fake, svc = w["fake"], w["svc"]
    record = fake.remote_create({"name": "Задача"})
    fake.remote_edit(record.remote_task_id, state="ACTIVE")
    _tick(w)
    [staged] = rows(svc, "SELECT * FROM tracker_conflicts WHERE state = 'open'")
    fake.remote_move(record.remote_task_id, "sp-alpha-2")
    _tick(w)
    [t2] = [r["id"] for r in rows(svc, "SELECT id FROM work_tasks WHERE project_id = ?", w["p2"])]
    asyncio.run(w["admin"].resolve_conflict(ANNA, staged["id"], ResolveRequest(action="retry")))
    _tick(w)
    [link] = rows(svc, "SELECT * FROM tracker_task_links WHERE task_id = ?", t2)
    assert link["sync_state"] == "linked"
    task = svc.get_task(BORIS, t2)
    svc.update_task(BORIS, t2, TaskUpdate(expected_version=task.version, title="Борис правит"))
    _tick(w)
    assert fake.state["tasks"][record.remote_task_id]["fields"]["name"] == "Борис правит"


def test_d5_events_of_two_bindings_do_not_supersede_each_other(tmp_path: Path) -> None:
    w = _two_projects(tmp_path, p2_first=True)
    svc = w["svc"]
    with svc.db.write() as conn:
        conn.execute("UPDATE tracker_project_bindings SET auto_import_new = 0 WHERE id = ?", (w["b1"],))
    record = w["fake"].remote_create({"name": "Задача"})
    _tick(w)
    w["fake"].remote_move(record.remote_task_id, "sp-alpha-2")
    _tick(w)
    _tick(w)
    assert len(rows(svc, "SELECT id FROM work_tasks WHERE project_id = ?", w["p2"])) == 1


def test_d10_status_counters_cover_only_the_readers_projects(tmp_path: Path) -> None:
    w = _two_projects(tmp_path)
    svc = w["svc"]
    task = svc.create_task(BORIS, w["p2"], TaskCreate(title="Задача Бориса"))
    _tick(w)
    remote = rows(svc, "SELECT remote_task_id FROM tracker_task_links WHERE task_id = ?", task.id)[0][0]
    svc.update_task(
        BORIS, task.id, TaskUpdate(expected_version=svc.get_task(BORIS, task.id).version, title="B")
    )
    w["fake"].remote_edit(remote, fields={"name": "R"})
    _tick(w)
    [connection] = w["admin"].status(ANNA)["connections"]
    assert connection["open_conflicts"] == 0 and connection["queue_depth"] == 0 and connection["groups"] == []
    assert [b["project_key"] for b in connection["bindings"]] == ["ONE"]


# --- D4: resolution on what the operator saw ---------------------------------------------------------------------------
def test_d4_keep_local_on_a_changed_remote_value_is_refused_and_the_values_refreshed(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = world.svc.create_task(P, world.project, TaskCreate(title="Base")).id
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    _edit(world, task_id, title="L")
    fake.remote_edit(remote_id, fields={"name": "R1"})
    world.settle("conn-a")
    [conflict] = world.conflicts()
    fake.remote_edit(remote_id, fields={"name": "R2"})  # changes again while the item is open
    world.settle("conn-a")
    admin = _admin(world, "conn-a")
    with pytest.raises(ApiError) as stale:
        asyncio.run(admin.resolve_conflict(P, conflict["id"], ResolveRequest(action="keep_local")))
    assert stale.value.code == "stale_conflict"
    [shown] = admin.conflicts(P, None, "open")
    assert (
        shown["values"][0]["remote"] == "R2" and shown["values"][0]["local"] == "L"
    )  # the person sees R2 now
    asyncio.run(admin.resolve_conflict(P, conflict["id"], ResolveRequest(action="keep_local")))
    world.settle("conn-a")
    assert fake.state["tasks"][remote_id]["fields"]["name"] == "L"


def test_d4_keep_remote_on_a_changed_local_value_is_refused_and_the_values_refreshed(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = world.svc.create_task(P, world.project, TaskCreate(title="Base")).id
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    _edit(world, task_id, title="L1")
    fake.remote_edit(remote_id, fields={"name": "R"})
    world.settle("conn-a")
    [conflict] = world.conflicts()
    _edit(world, task_id, title="L2")
    world.settle("conn-a")
    admin = _admin(world, "conn-a")
    with pytest.raises(ApiError) as stale:
        asyncio.run(admin.resolve_conflict(P, conflict["id"], ResolveRequest(action="keep_remote")))
    assert stale.value.code == "stale_conflict"
    assert admin.conflicts(P, None, "open")[0]["values"][0]["local"] == "L2"
    asyncio.run(admin.resolve_conflict(P, conflict["id"], ResolveRequest(action="keep_remote")))
    world.settle("conn-a")
    assert world.task(task_id).title == "R"


# --- D6 / D7: refusals and decisions inside a group -------------------------------------------------------------------
def test_d6_a_definite_refusal_mid_group_holds_the_rest_until_a_decision(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    _plan(world, ["Один", "Два", "Три"])
    original = fake.create_task
    calls = {"n": 0}

    async def refuse_second(command: Any, key: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:
            raise errors.RemoteValidationError("refused by the tracker")
        return await original(command, key)

    fake.create_task = refuse_second  # type: ignore[method-assign]
    for _ in range(4):
        world.tick("conn-a")
        world.clock.advance(3600)
    assert fake.task_count() == 1  # the third member did NOT go out without a decision
    [conflict] = world.conflicts()
    asyncio.run(_admin(world, "conn-a").resolve_conflict(P, conflict["id"], ResolveRequest(action="retry")))
    world.settle("conn-a")
    assert fake.task_count() == 3


def test_d7_dismissing_a_held_members_item_releases_the_rest_of_the_group(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    _, ids = _plan(world, ["Первая", "Я" * 111, "Третья"])
    world.settle("conn-b")
    [conflict] = world.conflicts()
    asyncio.run(_admin(world, "conn-b").resolve_conflict(P, conflict["id"], ResolveRequest(action="dismiss")))
    world.settle("conn-b")
    assert fake.task_count() == 2  # the dismissed member stays out, the others are no longer stuck
    assert not rows(world.svc, "SELECT 1 FROM tracker_task_links WHERE task_id = ?", ids[1])


# --- D9: edits made while the sync was off -----------------------------------------------------------------------------
def test_d9_an_edit_made_while_the_sync_was_off_is_sent_after_it_is_on_again(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = world.svc.create_task(P, world.project, TaskCreate(title="До выключения")).id
    world.settle("conn-a")
    observer, world.svc.observer = world.svc.observer, None  # TRACKER_SYNC=disabled for a while
    _edit(world, task_id, title="Правка при выключенной синхронизации")
    world.svc.observer = observer
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    assert fake.state["tasks"][remote_id]["fields"]["name"] == "Правка при выключенной синхронизации"


# --- D11: traceability -------------------------------------------------------------------------------------------------
def test_d11_outbound_events_carry_the_correlation_of_the_change(tmp_path: Path) -> None:
    world = World(tmp_path)
    world.connect("conn-a", FakeTrackerA(), FAKE_A_PROFILE)
    group, _ = _plan(world, ["Один", "Два"])
    world.settle("conn-a")
    events = rows(
        world.svc, "SELECT correlation_id FROM tracker_sync_events WHERE operation = 'outbound_create'"
    )
    assert len(events) == 2 and all(group in (e[0] or "") for e in events)


# --- D12: the downgrade says what it removes ----------------------------------------------------------------------------
def test_d12_downgrade_reports_the_sync_state_it_drops(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = World(tmp_path)
    world.connect("conn-a", FakeTrackerA(), FAKE_A_PROFILE)
    world.svc.create_task(P, world.project, TaskCreate(title="Ждёт отправки"))
    path = world.svc.db.path
    assert work_db.main(["--db", str(path), "downgrade-tracker", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "outbox ожидают 1" in out and "резервной копии" in out and "backup →" in out


# --- D13: a pause in the middle of a tick -------------------------------------------------------------------------------
def test_d13_a_binding_paused_mid_tick_leaves_inbound_events_waiting_not_dead(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    binding = world.connect("conn-a", fake, FAKE_A_PROFILE)
    original = fake.list_changes

    async def pause_then_list(scope: Any, checkpoint: Any) -> Any:
        page = await original(scope, checkpoint)
        with world.svc.db.write() as conn:  # an operator pauses the binding while the tick runs
            conn.execute("UPDATE tracker_project_bindings SET state = 'paused' WHERE id = ?", (binding,))
        return page

    fake.list_changes = pause_then_list  # type: ignore[method-assign]
    fake.remote_create({"name": "Пришла во время паузы"})
    world.tick("conn-a")
    states = [r[0] for r in rows(world.svc, "SELECT state FROM tracker_inbox")]
    assert states == ["pending"] and count(world.svc, "work_tasks") == 0


_ = (WorkDatabase, WorkService, json)


# --- audit round 2 ---------------------------------------------------------------------------------------------------
def _gantt_pair_with_conflicts(world: World, fake: FakeTrackerB) -> tuple[str, str, str, dict[str, str]]:
    ids = [
        world.svc.create_task(
            P, world.project, TaskCreate(title=f"T{i}", start_date=date(2026, 12, 7), duration_workdays=2)
        ).id
        for i in (2, 3)
    ]
    world.settle("conn-b")
    remote = {t: world.link(t, "conn-b")["remote_task_id"] for t in ids}
    for t in ids:  # a title conflict on BOTH members
        _edit(world, t, title=f"{t[:4]} SKH")
        fake.remote_edit(remote[t], fields={"summary": f"{t[:4]} remote"})
    world.settle("conn-b")
    group = _gantt(world, [(ids[0], date(2026, 12, 21)), (ids[1], date(2026, 12, 21))], "gantt-apply-n1")
    world.settle("conn-b")
    return ids[0], ids[1], group, remote


def test_n1_dismissing_an_unrelated_conflict_never_sends_a_held_members_group_change(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, _b_with_plan())
    t2, t3, group, remote = _gantt_pair_with_conflicts(world, fake)
    before = fake.state["tasks"][remote[t2]]["fields"]["planned_start"]
    [c2] = [c for c in world.conflicts() if c["task_id"] == t2]
    asyncio.run(_admin(world, "conn-b").resolve_conflict(P, c2["id"], ResolveRequest(action="dismiss")))
    world.settle("conn-b")
    assert fake.state["tasks"][remote[t2]]["fields"]["planned_start"] == before  # T3 still fails: zero writes
    states = {
        r["task_id"]: (r["state"], r["last_error_code"])
        for r in rows(world.svc, "SELECT * FROM work_sync_outbox WHERE group_key = ?", group)
    }
    assert states == {t2: ("blocked", "group_preflight_failed"), t3: ("blocked", "group_preflight_failed")}


def test_n2_a_dismissed_persistent_refusal_stays_dismissed(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = world.svc.create_task(P, world.project, TaskCreate(title="A")).id
    world.settle("conn-a")
    fake.faults.inject("update_fields", errors.RemoteValidationError("never accepted"), times=99)
    _edit(world, task_id, title="Б")
    world.settle("conn-a")
    [conflict] = world.conflicts()
    asyncio.run(_admin(world, "conn-a").resolve_conflict(P, conflict["id"], ResolveRequest(action="dismiss")))
    attempts = fake.calls["update_fields"]
    for _ in range(3):
        world.settle("conn-a")
    assert fake.calls["update_fields"] == attempts and world.conflicts() == []  # «как есть» holds


def test_n3_a_refused_member_holds_the_rest_even_when_they_are_edited(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    _, ids = _plan(world, ["Один", "Два", "Три"])
    original = fake.create_task
    calls = {"n": 0}

    async def refuse_second(command: Any, key: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:
            raise errors.RemoteValidationError("refused by the tracker")
        return await original(command, key)

    fake.create_task = refuse_second  # type: ignore[method-assign]
    world.tick("conn-a")
    _edit(world, ids[2], title="Три, исправлено")
    world.clock.advance(3600)
    world.settle("conn-a")
    assert fake.task_count() == 1 and [c["kind"] for c in world.conflicts()] == ["validation_error"]


def test_n4_n5_a_local_edit_racing_the_decision_is_not_overwritten(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = world.svc.create_task(P, world.project, TaskCreate(title="Base")).id
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    _edit(world, task_id, title="L1")
    fake.remote_edit(remote_id, fields={"name": "R1"})
    world.settle("conn-a")
    [conflict] = world.conflicts()
    admin = _admin(world, "conn-a")
    fake.remote_edit(remote_id, fields={"name": "R2"})
    with pytest.raises(ApiError):
        asyncio.run(admin.resolve_conflict(P, conflict["id"], ResolveRequest(action="keep_remote")))
    [shown] = admin.conflicts(P, None, "open")
    assert (
        shown["values"][0]["remote"] == shown["values"][0]["remote_as_local"] == "R2"
    )  # N5: consistent values
    original = admin._ensure_fresh

    async def racing(*args: Any, **kwargs: Any) -> Any:
        result = await original(*args, **kwargs)
        _edit(world, task_id, title="L2")  # a person saves right after the freshness check
        return result

    admin._ensure_fresh = racing  # type: ignore[method-assign]
    with pytest.raises(ApiError) as stale:
        asyncio.run(admin.resolve_conflict(P, conflict["id"], ResolveRequest(action="keep_remote")))
    assert stale.value.code == "stale_conflict"
    world.settle("conn-a")
    assert world.task(task_id).title == "L2"


# --- audit round 3 ---------------------------------------------------------------------------------------------------
def test_m1_dismissing_one_item_leaves_another_refusal_and_its_retry_sends(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = world.svc.create_task(P, world.project, TaskCreate(title="A")).id
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    _edit(world, task_id, priority="low")
    fake.remote_edit(remote_id, fields={"priority": "H"})
    world.settle("conn-a")  # a field conflict on priority (held)
    fake.faults.inject("update_fields", errors.RemoteValidationError("rule on titles"))
    _edit(world, task_id, title="B")
    world.settle("conn-a")  # the tracker refuses the title
    by_kind = {c["kind"]: c for c in world.conflicts()}
    assert set(by_kind) == {"field_conflict", "validation_error"}
    admin = _admin(world, "conn-a")
    asyncio.run(admin.resolve_conflict(P, by_kind["field_conflict"]["id"], ResolveRequest(action="dismiss")))
    world.settle("conn-a")
    assert [c["kind"] for c in world.conflicts()] == ["validation_error"]  # the other item is untouched
    asyncio.run(admin.resolve_conflict(P, by_kind["validation_error"]["id"], ResolveRequest(action="retry")))
    world.settle("conn-a")
    assert fake.state["tasks"][remote_id]["fields"]["name"] == world.task(task_id).title == "B"


def test_m2_a_dismissed_new_member_is_exported_once_it_is_fixed(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    _, ids = _plan(world, ["Первая", "Я" * 111, "Третья"])
    world.settle("conn-b")
    [conflict] = world.conflicts()
    asyncio.run(_admin(world, "conn-b").resolve_conflict(P, conflict["id"], ResolveRequest(action="dismiss")))
    world.settle("conn-b")
    assert fake.task_count() == 2  # excluded from the group, the others went out
    _edit(world, ids[1], title="Исправленное короткое название")
    world.settle("conn-b")
    assert fake.task_count() == 3 and world.link(ids[1], "conn-b")["sync_state"] == "linked"


def test_m3_an_edited_refused_member_does_not_go_out_alone(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, _b_with_plan())
    ids = [
        world.svc.create_task(
            P, world.project, TaskCreate(title=f"T{i}", start_date=date(2026, 12, 7), duration_workdays=2)
        ).id
        for i in (1, 2, 3)
    ]
    world.settle("conn-b")
    remote = {t: world.link(t, "conn-b")["remote_task_id"] for t in ids}
    fake.faults.inject("update_fields", errors.RemoteValidationError("refused"))  # the first member's write
    _gantt(world, [(t, date(2026, 12, 21)) for t in ids], "gantt-apply-m3")
    world.settle("conn-b")
    starts = {t: fake.state["tasks"][remote[t]]["fields"]["planned_start"] for t in ids}
    _edit(world, ids[0], title="T1 правка")  # the refused member is edited
    world.settle("conn-b")
    assert {t: fake.state["tasks"][remote[t]]["fields"]["planned_start"] for t in ids} == starts
    assert fake.state["tasks"][remote[ids[0]]]["fields"]["summary"] == "T1"  # nothing of it went out alone


# --- audit round 4 ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("definite", [False, True], ids=["retryable", "definite"])
def test_p1_a_failed_status_step_after_a_create_is_retried_or_flagged_never_lost(
    tmp_path: Path, definite: bool
) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    error = (
        errors.RemoteValidationError("no")
        if definite
        else errors.TemporarilyUnavailable("503", applied=False)
    )
    fake.faults.inject("transition", error)
    task_id = world.svc.create_task(
        P, world.project, TaskCreate(title="Сразу в работе", status="in_progress")
    ).id
    for _ in range(4):
        report = world.tick("conn-a")
        assert report.stopped is None  # the tick never crashes
        world.clock.advance(3600)
    remote = fake.state["tasks"][world.link(task_id, "conn-a")["remote_task_id"]]
    if definite:
        assert remote["state"] == "QUEUED" and [c["kind"] for c in world.conflicts()] == ["validation_error"]
    else:
        assert remote["state"] == "ACTIVE" and world.conflicts() == []


@pytest.mark.parametrize("recorded_ids", [True, False], ids=["current", "old_item_without_outbox_ids"])
def test_p2_p3_dismissing_a_dead_letter_of_a_linked_member_releases_the_unit(
    tmp_path: Path, recorded_ids: bool
) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, _b_with_plan())
    ids = [
        world.svc.create_task(
            P, world.project, TaskCreate(title=f"T{i}", start_date=date(2026, 12, 7), duration_workdays=2)
        ).id
        for i in (1, 2, 3)
    ]
    world.settle("conn-b")
    remote = {t: world.link(t, "conn-b")["remote_task_id"] for t in ids}
    world.engine("worker-1", max_attempts=2)
    fake.faults.inject("update_fields", errors.TemporarilyUnavailable("503", applied=False), times=99)
    _gantt(world, [(t, date(2026, 12, 21)) for t in ids], "gantt-apply-p2")
    for _ in range(4):
        world.tick("conn-b")
        world.clock.advance(3600)
    [dead] = [c for c in world.conflicts() if c["kind"] == "dead_letter"]
    if not recorded_ids:  # P3: an item opened before its outbox ids were stored in the detail
        with world.svc.db.write() as conn:
            detail = json.loads(dead["detail_json"])
            detail.pop("outbox_ids", None)
            conn.execute(
                "UPDATE tracker_conflicts SET detail_json = ? WHERE id = ?", (json.dumps(detail), dead["id"])
            )
    fake.faults.clear()
    asyncio.run(_admin(world, "conn-b").resolve_conflict(P, dead["id"], ResolveRequest(action="dismiss")))
    world.settle("conn-b")
    moved = {t for t in ids if fake.state["tasks"][remote[t]]["fields"]["planned_start"] == "2026-12-21"}
    assert (
        len(moved) == 2 and dead["task_id"] not in moved
    )  # the rest went out, the dismissed member stays as is


def test_p4_a_group_preflight_item_closes_itself_once_the_member_passes(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    _, ids = _plan(world, ["Первая", "Я" * 111, "Третья"])
    world.settle("conn-b")
    assert len(world.conflicts()) == 1
    _edit(world, ids[1], title="Короткое")
    world.settle("conn-b")
    assert fake.task_count() == 3 and world.conflicts() == []
    assert world.conflicts("resolved")[0]["resolved_by"] == "system:tracker-sync"


# --- audit round 5 ---------------------------------------------------------------------------------------------------
def test_r1_a_unit_passing_on_one_connection_never_closes_another_connections_preflight_item(
    tmp_path: Path,
) -> None:
    world = World(tmp_path)
    a, b = FakeTrackerA(), FakeTrackerB()
    world.connect("conn-a", a, FAKE_A_PROFILE)
    world.connect("conn-b", b, FAKE_B_PROFILE)
    _, ids = _plan(world, ["Первая", "Я" * 111])  # tracker A takes 180 characters, tracker B only 110
    world.tick("conn-b")
    world.clock.advance(1)
    world.settle("conn-a")
    world.settle("conn-b")
    assert a.task_count() == 2 and b.task_count() == 0
    [item] = world.conflicts()  # B's actionable item stays open: the pass on A says nothing about B
    assert item["connection_id"] == "conn-b" and item["task_id"] == ids[1]


def _preflight_read_dead_unit(tmp_path: Path) -> tuple[World, FakeTrackerB, list[str], dict[str, str]]:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, _b_with_plan())
    ids = [
        world.svc.create_task(
            P, world.project, TaskCreate(title=f"T{i}", start_date=date(2026, 12, 7), duration_workdays=2)
        ).id
        for i in (1, 2, 3)
    ]
    world.settle("conn-b")
    remote = {t: world.link(t, "conn-b")["remote_task_id"] for t in ids}
    world.engine("worker-1", max_attempts=2)
    _gantt(world, [(t, date(2026, 12, 21)) for t in ids], "gantt-apply-r2")
    fake.faults.inject(
        "get_task", errors.TemporarilyUnavailable("503", applied=False), times=99
    )  # the preflight read
    for _ in range(4):
        world.tick("conn-b")
        world.clock.advance(3600)
    fake.faults.clear()
    return world, fake, ids, remote


def test_r2_a_preflight_read_dead_letter_is_one_item_per_member_and_retrying_them_sends_the_unit(
    tmp_path: Path,
) -> None:
    world, fake, ids, remote = _preflight_read_dead_unit(tmp_path)
    dead = [c for c in world.conflicts() if c["kind"] == "dead_letter"]
    assert sorted(c["task_id"] for c in dead) == sorted(ids) and all(c["link_id"] for c in dead)
    for item in dead:
        asyncio.run(_admin(world, "conn-b").resolve_conflict(P, item["id"], ResolveRequest(action="retry")))
    world.settle("conn-b")
    assert {fake.state["tasks"][remote[t]]["fields"]["planned_start"] for t in ids} == {"2026-12-21"}
    assert world.conflicts() == []


def test_r2_dismissing_one_member_of_a_preflight_dead_letter_lets_the_rest_and_later_edits_go_out(
    tmp_path: Path,
) -> None:
    world, fake, ids, remote = _preflight_read_dead_unit(tmp_path)
    dead = {c["task_id"]: c for c in world.conflicts() if c["kind"] == "dead_letter"}
    admin = _admin(world, "conn-b")
    asyncio.run(admin.resolve_conflict(P, dead[ids[0]]["id"], ResolveRequest(action="dismiss")))
    for t in ids[1:]:
        asyncio.run(admin.resolve_conflict(P, dead[t]["id"], ResolveRequest(action="retry")))
    world.settle("conn-b")
    moved = {t for t in ids if fake.state["tasks"][remote[t]]["fields"]["planned_start"] == "2026-12-21"}
    assert moved == set(ids[1:]) and world.conflicts() == []  # the dismissed member stays as is
    _edit(world, ids[0], title="T1 правка")
    world.settle("conn-b")
    assert fake.state["tasks"][remote[ids[0]]]["fields"]["summary"] == "T1 правка"
