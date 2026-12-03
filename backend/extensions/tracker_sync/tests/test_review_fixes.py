"""Defects found by the independent review of M11-A (2026-11-30), each pinned by the CORRECT behaviour: silent
divergence, a second remote CREATE, initial-sync bypasses, cross-binding actions, lease nesting, privacy leaks."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from skh_tracker_sync import errors
from skh_tracker_sync import store as tstore
from skh_tracker_sync.adapters import FakeTrackerA, FakeTrackerB
from skh_tracker_sync.adapters.profiles import FAKE_A_PROFILE, FAKE_B_PROFILE
from skh_tracker_sync.engine import SyncEngine
from skh_tracker_sync.models import RemoteCreateCommand, RemoteTaskSnapshot
from skh_tracker_sync.richtext import html_to_markdown, markdown_to_html
from skh_tracker_sync.service import (
    ApplyRequest,
    FakeRegistry,
    LinkPair,
    PreviewRequest,
    ResolveRequest,
    TrackerAdminService,
)
from skh_tracker_sync.testing import (
    Admin,
    Clock,
    P,
    World,
    add_binding,
    add_connection,
    count,
    make_service,
    rows,
)

from app.domain.models import UserContext
from app.errors import ApiError
from app.work import store as work_store
from app.work.models import ProjectCreate, TaskCreate, TaskUpdate
from app.work.permissions import WorkAccessMode, WorkPrincipal


def _create(world: World, title: str = "Задача", **fields: object) -> str:
    return world.svc.create_task(P, world.project, TaskCreate(title=title, **fields)).id  # type: ignore[arg-type]


def _edit(world: World, task_id: str, **fields: object) -> None:
    task = world.task(task_id)
    world.svc.update_task(P, task_id, TaskUpdate(expected_version=task.version, **fields))  # type: ignore[arg-type]


def _fp(fake: Any, space: str, unit: str = "Task") -> tuple[str, str]:
    return asyncio.run(fake.schema(space, unit)).fingerprint, asyncio.run(
        fake.workflow(space, unit)
    ).fingerprint


def _activate(admin: Admin, binding_id: str, **selection: Any) -> dict[str, Any]:
    preview = admin.run(admin.service.preview_initial_sync(P, binding_id, PreviewRequest()))
    return dict(
        admin.run(
            admin.service.apply_initial_sync(
                P,
                binding_id,
                ApplyRequest(
                    preview_id=preview["preview_id"], fingerprint=preview["fingerprint"], **selection
                ),
            )
        )
    )


# --- silent divergence -----------------------------------------------------------------------------------------------
def test_a_task_created_in_a_later_status_gets_its_transition(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = _create(world, title="Уже в работе", status="in_progress")
    world.settle("conn-a")
    remote = fake.state["tasks"][world.link(task_id, "conn-a")["remote_task_id"]]
    assert remote["state"] == "ACTIVE" and fake.calls["transition"] == 1 and world.conflicts() == []


def test_a_status_the_workflow_cannot_reach_at_create_is_flagged(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    _create(world, title="Сразу готово", status="done")
    world.settle("conn-b")
    assert [c["kind"] for c in world.conflicts()] == ["workflow_blocked"]


def test_returning_to_an_already_sent_value_is_sent_again(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = _create(world, title="Туда и обратно")
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    _edit(world, task_id, title="Новое имя")
    world.settle("conn-a")
    fake.remote_edit(remote_id, state="ACTIVE")
    world.settle("conn-a")
    assert world.task(task_id).status == "in_progress"
    _edit(world, task_id, status="todo")
    world.settle("conn-a")
    assert world.task(task_id).status == "todo" and fake.state["tasks"][remote_id]["state"] == "QUEUED"


def test_relay_a_b_a_converges(tmp_path: Path) -> None:
    world = World(tmp_path)
    a, b = FakeTrackerA(), FakeTrackerB()
    world.connect("conn-a", a, FAKE_A_PROFILE)
    world.connect("conn-b", b, FAKE_B_PROFILE)
    ra = a.remote_create({"name": "T0"})
    world.settle("conn-a", "conn-b")
    [rb] = list(b.state["tasks"])
    for edit in (
        lambda: a.remote_edit(ra.remote_task_id, fields={"name": "X"}),
        lambda: b.remote_edit(rb, fields={"summary": "Y"}),
        lambda: a.remote_edit(ra.remote_task_id, fields={"name": "X"}),
    ):
        edit()
        world.settle("conn-a", "conn-b")
    [task] = world.svc.list_tasks(P, world.project).items
    assert (
        task.title
        == a.state["tasks"][ra.remote_task_id]["fields"]["name"]
        == b.state["tasks"][rb]["fields"]["summary"]
        == "X"
    )


def test_a_tracker_without_revisions_may_return_to_an_earlier_state(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    task_id = _create(world, title="X")
    world.settle("conn-b")
    remote_id = world.link(task_id, "conn-b")["remote_task_id"]
    _edit(world, task_id, title="Y")
    world.settle("conn-b")
    fake.remote_edit(remote_id, fields={"summary": "X"})
    world.settle("conn-b")
    assert world.task(task_id).title == "X" and world.conflicts() == []
    before = count(world.svc, "tracker_inbox")
    world.settle("conn-b")  # the same state re-observed by the next scans is still a duplicate
    assert count(world.svc, "tracker_inbox") == before


def test_a_field_added_by_a_new_profile_version_is_compared_not_skipped(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    v1 = FAKE_A_PROFILE.model_copy(
        update={"fields": {k: v for k, v in FAKE_A_PROFILE.fields.items() if k != "due_date"}}
    )
    binding = world.connect("conn-a", fake, v1)
    task_id = _create(world, title="До смены профиля")
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    with world.svc.db.write() as conn:
        [old] = [p for p in tstore.profiles_for_binding(conn, binding) if p["state"] == "approved"]
        conn.execute("UPDATE tracker_mapping_profiles SET state = 'superseded' WHERE id = ?", (old["id"],))
        tstore.insert_profile(
            conn,
            {
                **dict(old),
                "id": work_store.new_id(),
                "version": 2,
                "state": "approved",
                "profile_json": FAKE_A_PROFILE.canonical_json(),
                "profile_hash": FAKE_A_PROFILE.hash,
            },
        )
    fake.remote_edit(remote_id, fields={"deadline": "2027-05-05"})
    world.settle("conn-a")
    assert ("field_conflict", "due_date") in {(c["kind"], c["field"]) for c in world.conflicts()}


# --- second remote CREATE / duplicates -------------------------------------------------------------------------------
def test_an_operation_key_match_in_another_space_is_never_recreated(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA(find_by_operation_key=True)
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    fake.faults.inject("create_task", errors.RemoteCreateUncertain("timeout"), after_write=True)
    task_id = _create(world)
    world.tick("conn-a")
    [created] = list(fake.state["tasks"].values())
    fake.remote_move(created["id"], "sp-alpha-2")
    world.clock.advance(10)
    world.settle("conn-a")
    assert fake.task_count() == 1 and fake.calls["create_task"] == 1
    assert world.link(task_id, "conn-a")["sync_state"] == "remote_moved"


def test_a_move_seen_in_a_change_feed_is_flagged(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = _create(world, title="Перенесут")
    world.settle("conn-a")
    fake.remote_move(world.link(task_id, "conn-a")["remote_task_id"], "sp-alpha-2")
    world.settle("conn-a")
    assert world.link(task_id, "conn-a")["sync_state"] == "remote_moved"
    assert [c["kind"] for c in world.conflicts()] == ["remote_moved"]


def test_a_task_moved_into_another_bound_space_is_not_imported_twice(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    second = world.svc.create_project(P, ProjectCreate(key="TWO", title="Второй")).id
    schema, workflow = _fp(fake, "sp-alpha-2")
    other = add_binding(
        world.svc,
        second,
        connection_id="conn-a",
        space="sp-alpha-2",
        profile=FAKE_A_PROFILE,
        schema_fp=schema,
        workflow_fp=workflow,
    )
    task_id = _create(world, title="Из проекта 1")
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    fake.remote_move(remote_id, "sp-alpha-2")
    world.settle("conn-a")
    links = rows(world.svc, "SELECT * FROM tracker_task_links WHERE remote_task_id = ?", remote_id)
    assert len(links) == 1 and links[0]["sync_state"] == "remote_moved"
    assert all(c["binding_id"] != other for c in world.conflicts())  # flagged on the link's OWN binding


def test_a_conflict_of_one_binding_cannot_act_on_a_link_of_another(tmp_path: Path) -> None:
    world = World(tmp_path)
    admin = Admin(world)
    cid, first = admin.connect("fake_a")
    _activate(admin, first)
    second_project = world.svc.create_project(P, ProjectCreate(key="TWO", title="Второй")).id
    world.project, keep = second_project, world.project
    _, second = admin.connect("fake_a")
    world.project = keep
    task_id = _create(world, title="Задача первого проекта")
    world.settle(cid)
    link = world.link(task_id, cid)
    with world.svc.db.write() as conn:  # a forged / stray item: binding of project 2, link of project 1
        tstore.open_conflict(
            conn,
            {
                "connection_id": cid,
                "binding_id": second,
                "link_id": link["id"],
                "task_id": task_id,
                "kind": "external_missing",
                "created_at": "2026-11-30",
            },
        )
    [stray] = [c for c in world.conflicts() if c["binding_id"] == second]
    with pytest.raises(ApiError):
        admin.run(admin.service.resolve_conflict(P, stray["id"], ResolveRequest(action="detach")))
    assert world.link(task_id, cid)["sync_state"] == "linked"


def test_link_remote_recomputes_the_baseline(tmp_path: Path) -> None:
    world = World(tmp_path)
    admin = Admin(world)
    cid, bid = admin.connect("fake_a")
    fake = world.fakes[cid]
    foreign = fake.remote_create(
        {"name": "Чужая задача трекера", "priority": "BLOCKER", "deadline": "2030-01-01"}
    )
    _activate(admin, bid)
    fake.faults.inject("create_task", errors.RemoteCreateUncertain("lost"), after_write=True)
    task_id = _create(world, title="Моя задача", priority="low")
    world.tick(cid)
    [uncertain] = [c for c in world.conflicts() if c["kind"] == "remote_create_uncertain"]
    admin.run(
        admin.service.resolve_conflict(
            P, uncertain["id"], ResolveRequest(action="link_remote", remote_task_id=foreign.remote_task_id)
        )
    )
    world.settle(cid)
    fake.remote_edit(foreign.remote_task_id, fields={"details": "любая правка в трекере"})
    world.settle(cid)
    task = world.task(task_id)
    assert (task.title, task.priority) == ("Моя задача", "low")  # never overwritten silently
    assert {"title", "priority"} <= {c["field"] for c in world.conflicts() if c["kind"] == "field_conflict"}


# --- initial-sync bypasses ----------------------------------------------------------------------------------------
def test_a_draft_binding_cannot_be_activated_around_the_preview(tmp_path: Path) -> None:
    world = World(tmp_path)
    admin = Admin(world)
    cid, bid = admin.connect("fake_a")
    for i in range(3):
        world.fakes[cid].remote_create({"name": f"Существующая {i}"})
    for state in ("paused", "active"):
        with pytest.raises(ApiError) as refused:
            admin.service.set_binding_state(P, bid, state)
        assert refused.value.status_code == 409
    world.settle(cid)
    assert count(world.svc, "work_tasks") == 0


def test_a_preview_that_would_be_truncated_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import skh_tracker_sync.service as service_module

    monkeypatch.setattr(service_module, "MAX_PREVIEW_ROWS", 3)
    world = World(tmp_path)
    admin = Admin(world)
    cid, bid = admin.connect("fake_a")
    for i in range(7):
        world.fakes[cid].remote_create({"name": f"Существующая {i}"})
    with pytest.raises(ApiError) as refused:
        admin.run(admin.service.preview_initial_sync(P, bid, PreviewRequest()))
    assert refused.value.code == "scope_too_large"


def test_a_selected_import_survives_auto_import_off(tmp_path: Path) -> None:
    world = World(tmp_path)
    admin = Admin(world)
    cid, bid = admin.connect("fake_a", auto_import_new=False)
    remote = world.fakes[cid].remote_create({"name": "Выбрана оператором"})
    _activate(admin, bid, create_local=[remote.remote_task_id])
    world.settle(cid)
    assert count(world.svc, "work_tasks") == 1


def test_ignored_tasks_of_an_unmapped_type_raise_no_conflicts(tmp_path: Path) -> None:
    world = World(tmp_path)
    admin = Admin(world)
    cid, bid = admin.connect("fake_b")
    for i in range(3):
        world.fakes[cid].remote_create(
            {"summary": f"Инцидент {i}", "severity": "S1"}, unit_type_id="Incident"
        )
    result = _activate(admin, bid)
    world.settle(cid)
    assert result["ignored_remote"] == 3 and world.conflicts() == []


def test_disabled_is_terminal_and_duplicate_pairs_are_a_client_error(tmp_path: Path) -> None:
    world = World(tmp_path)
    admin = Admin(world)
    cid, bid = admin.connect("fake_a")
    task_id = _create(world, title="Пара")
    remote = world.fakes[cid].remote_create({"name": "Пара"})
    pair = LinkPair(task_id=task_id, remote_task_id=remote.remote_task_id)
    preview = admin.run(admin.service.preview_initial_sync(P, bid, PreviewRequest(link_pairs=[pair])))
    with pytest.raises(ApiError) as duplicate:
        admin.run(
            admin.service.apply_initial_sync(
                P,
                bid,
                ApplyRequest(
                    preview_id=preview["preview_id"], fingerprint=preview["fingerprint"], link=[pair, pair]
                ),
            )
        )
    assert duplicate.value.status_code == 422
    _activate(admin, bid)
    admin.service.set_binding_state(P, bid, "disabled")
    with pytest.raises(ApiError):
        admin.service.set_binding_state(P, bid, "active")
    admin.service.set_connection_state(P, cid, "disabled")
    with pytest.raises(ApiError):
        admin.service.set_connection_state(P, cid, "active")


# --- leases ------------------------------------------------------------------------------------------------------------
class Hook(FakeTrackerA):
    during: Any = None

    async def create_task(
        self, command: RemoteCreateCommand, operation_key: str | None
    ) -> RemoteTaskSnapshot:
        snapshot = await super().create_task(command, operation_key)
        if self.during is not None:
            hook, self.during = self.during, None
            await hook()
        return snapshot


def test_overlapping_ticks_of_the_same_worker_do_not_break_each_other(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = Hook()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = _create(world, title="Две синхронизации")
    engine = world.engine()
    inner: list[Any] = []

    async def second() -> None:
        inner.append(await engine.tick("conn-a"))

    fake.during = second
    outer = asyncio.run(engine.tick("conn-a"))
    assert inner[0].acquired is False and outer.stopped is None
    assert world.link(task_id, "conn-a")["sync_state"] == "linked" and fake.task_count() == 1


class Slow(FakeTrackerA):
    clock: Any = None

    async def get_task(self, remote_task_id: str) -> RemoteTaskSnapshot:
        self.clock.advance(20)  # every read takes 20 s: a long tick
        return await super().get_task(remote_task_id)


def test_a_long_tick_renews_its_lease(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = Slow()
    fake.clock = world.clock
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    world.engine("worker-1", lease_ttl=30)
    ids = [_create(world, title=f"Задача {i}") for i in range(4)]
    world.settle("conn-a")
    assert all(world.link(t, "conn-a")["sync_state"] == "linked" for t in ids)
    assert fake.calls["create_task"] == 4 and world.conflicts() == []


def test_a_stale_worker_is_fenced_before_its_remote_write(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    task_id = _create(world, title="v0")
    world.settle("conn-b")
    _edit(world, task_id, title="X")
    second = SyncEngine(world.svc, lambda row: fake, now=world.clock, owner="worker-2", base_backoff=1.0)

    class Stalling:
        fired = False

        def __getattr__(self, name: str) -> Any:
            return getattr(fake, name)

        async def get_task(self, remote_id: str) -> Any:  # stalls on the read BEFORE its write
            if not Stalling.fired:
                Stalling.fired = True
                world.clock.advance(120)
                _edit(world, task_id, title="Y")
                await second.tick("conn-b")
            return await fake.get_task(remote_id)

    first = SyncEngine(world.svc, lambda row: Stalling(), now=world.clock, owner="worker-1", base_backoff=1.0)
    assert asyncio.run(first.tick("conn-b")).stopped == "lease_lost"
    remote_id = world.link(task_id, "conn-b")["remote_task_id"]
    assert fake.state["tasks"][remote_id]["fields"]["summary"] == world.task(task_id).title == "Y"


# --- privacy ----------------------------------------------------------------------------------------------------------
def test_viewers_and_strangers_see_no_raw_fields_or_foreign_bindings(tmp_path: Path) -> None:
    clock = Clock()
    svc = make_service(tmp_path, clock, mode=WorkAccessMode.membership)
    anna = WorkPrincipal(
        user=UserContext(user_id="anna", display_name="Анна", is_demo=False), request_id="r1"
    )
    vera = WorkPrincipal(
        user=UserContext(user_id="vera", display_name="Вера", is_demo=False), request_id="r2"
    )
    olga = WorkPrincipal(
        user=UserContext(user_id="olga", display_name="Ольга", is_demo=False), request_id="r3"
    )
    project = svc.create_project(anna, ProjectCreate(key="SEC", title="Закрытый проект")).id
    with svc.db.write() as conn:
        conn.execute(
            "INSERT INTO work_project_members (project_id, user_id, role, added_by, added_at) "
            "VALUES (?, 'vera', 'viewer', 'anna', ?)",
            (project, clock().isoformat()),
        )
    fake = FakeTrackerA()
    add_connection(svc, "conn-a")
    schema, workflow = _fp(fake, "sp-alpha")
    add_binding(svc, project, profile=FAKE_A_PROFILE, schema_fp=schema, workflow_fp=workflow)
    engine = SyncEngine(svc, lambda row: fake, now=clock, owner="w")
    fake.remote_create({"name": "Импорт", "details": "описание", "owner": "u.alpha.zoe"})
    asyncio.run(engine.tick("conn-a"))
    [task] = rows(svc, "SELECT id FROM work_tasks")
    registry = FakeRegistry(None)
    registry._instances["conn-a"] = fake
    admin = TrackerAdminService(svc, registry, engine, now=clock)
    [badge] = admin.task_badges(vera, task["id"])
    assert "remote_fields" not in badge and "open_conflicts" not in badge
    assert admin.task_badges(anna, task["id"])[0]["remote_fields"]  # the project admin sees them
    status = admin.status(olga)
    assert status["can_manage"] is False and status["connections"] == []
    stored = [
        json.loads(r[0])
        for r in rows(svc, "SELECT snapshot_json FROM tracker_inbox WHERE snapshot_json IS NOT NULL")
    ]
    assert stored and all(
        "owner" not in s["fields"] for s in stored
    )  # an unmapped remote field is never stored


def test_old_processed_rows_are_purged(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    _create(world, title="Старая")
    world.settle("conn-a")
    world.clock.advance(8 * 24 * 3600)
    world.settle("conn-a")
    assert rows(world.svc, "SELECT COUNT(*) FROM work_sync_outbox WHERE state = 'done'")[0][0] == 0
    assert (
        rows(
            world.svc,
            "SELECT COUNT(*) FROM tracker_inbox WHERE snapshot_json IS NOT NULL "
            "AND state IN ('applied', 'no_change')",
        )[0][0]
        == 0
    )


# --- smaller ones -------------------------------------------------------------------------------------------------------
def test_html_text_that_looks_like_markdown_survives_the_round_trip() -> None:
    html = "<p>литерал **x** и &lt;img src=x&gt; и a_b_c</p>"
    markdown = html_to_markdown(html)
    assert markdown is not None and "<img" not in markdown.replace("\\<img", "")
    assert markdown_to_html(markdown) == html


def test_a_remote_unit_type_change_is_staged(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    task_id = _create(world, title="Сменят тип")
    world.settle("conn-b")
    remote_id = world.link(task_id, "conn-b")["remote_task_id"]
    record = fake.state["tasks"][remote_id]
    record["unit_type_id"] = "Incident"
    fake.remote_edit(remote_id, fields={"summary": "Теперь инцидент"})
    world.settle("conn-b")
    assert world.task(task_id).title == "Сменят тип"
    assert ("mapping_required", "unit_type_changed") in {
        (c["kind"], json.loads(c["detail_json"]).get("code")) for c in world.conflicts()
    }


def test_an_edit_while_the_create_is_still_queued_is_not_lost(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = _create(world, title="Первое имя")
    _edit(world, task_id, title="Второе имя")
    assert [
        r["operation"] for r in rows(world.svc, "SELECT operation FROM work_sync_outbox ORDER BY seq")
    ] == ["create", "update"]
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    assert fake.state["tasks"][remote_id]["fields"]["name"] == "Второе имя"


_ = (date, datetime, timedelta, UTC)
