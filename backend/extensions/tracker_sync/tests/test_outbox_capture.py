"""The M11 seam of WorkService: the transactional outbox (T16 at the service level, T20), atomic rollback and no
recursion (owner req. 6), the narrow integration principal (owner req. 4) and no echo / A → SKH → B relay (owner
req. 1) — all on a real work.sqlite3 through the real WorkService."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from skh_tracker_sync import store as tstore
from skh_tracker_sync.models import RemoteTaskSnapshot
from skh_tracker_sync.observer import InboundContext
from skh_tracker_sync.testing import (
    START,
    Clock,
    P,
    add_binding,
    add_connection,
    add_link,
    count,
    integration,
    lease,
    make_service,
    outbox,
    rows,
)

from app.authz import Action
from app.errors import ApiError
from app.work.models import (
    DependencyCreate,
    ProjectCreate,
    ScheduleApplyRequest,
    SchedulePreviewRequest,
    TaskCreate,
    TaskDateChange,
    TaskUpdate,
)
from app.work.permissions import WorkAccessGate, WorkAccessMode
from app.work.seed import seed_demo

TRACKER_TABLES = (
    "work_sync_outbox",
    "tracker_task_links",
    "tracker_inbox",
    "tracker_conflicts",
    "tracker_sync_events",
)


def _project(svc, key: str = "TRK") -> str:  # type: ignore[no-untyped-def]
    return svc.create_project(P, ProjectCreate(key=key, title="Проект синхронизации")).id


def test_every_local_write_path_captures_exactly_one_outbox_row(
    tmp_path: Path,
) -> None:  # T16 (service level)
    clock = Clock()
    svc = make_service(tmp_path, clock)
    project = _project(svc)
    add_connection(svc)
    binding = add_binding(svc, project)
    t1 = svc.create_task(
        P, project, TaskCreate(title="Новая задача", start_date=date(2026, 12, 1), duration_workdays=2)
    )
    [created] = outbox(svc)
    assert (created["operation"], created["task_id"], created["source"]) == ("create", t1.id, "SKH")
    assert json.loads(created["fields_json"]) == [
        "title",
        "description",
        "status",
        "priority",
        "due_date",
        "plan",
    ]
    payload = json.loads(created["payload_json"])
    assert payload["title"] == "Новая задача" and "document_links" not in payload and "parent" not in payload
    add_link(svc, t1.id, binding, "501")

    t1 = svc.update_task(
        P, t1.id, TaskUpdate(expected_version=t1.version, status="in_progress")
    )  # Kanban/PATCH
    assert [json.loads(r["fields_json"]) for r in outbox(svc)][-1] == ["status"]
    t1 = svc.update_task(P, t1.id, TaskUpdate(expected_version=t1.version, sort_order=7))  # local-only change
    assert len(outbox(svc)) == 2

    t2 = svc.create_task(
        P, project, TaskCreate(title="Следующая", start_date=date(2026, 12, 3), duration_workdays=1)
    )
    add_link(svc, t2.id, binding, "502")
    svc.add_dependency(P, t2.id, DependencyCreate(predecessor_task_id=t1.id))  # FS: never published
    assert len(outbox(svc)) == 3  # t2 create only
    preview = svc.preview(
        P,
        project,
        SchedulePreviewRequest(
            changes=[TaskDateChange(task_id=t1.id, start_date=date(2026, 12, 7), duration_workdays=3)]
        ),
    )
    svc.apply(
        P,
        project,
        ScheduleApplyRequest(
            preview_id=preview.preview_id,
            expected_plan_revision=preview.base_plan_revision,
            client_request_id="gantt-apply-1",
        ),
    )
    gantt = [r for r in outbox(svc) if r["correlation_id"] == preview.preview_id]
    assert sorted(r["task_id"] for r in gantt) == sorted(
        [t1.id, t2.id]
    )  # the moved task AND its shifted successor
    assert all(json.loads(r["fields_json"]) == ["plan"] for r in gantt)

    current = svc.get_task(P, t1.id)
    svc.archive_task(P, t1.id, current.version, cascade=False)
    restored = svc.restore_task(P, t1.id, svc.get_task(P, t1.id).version)
    assert [r["operation"] for r in outbox(svc)][-2:] == ["archive", "restore"]
    assert restored.status == "in_progress"
    # one outbox row per audited task event that changed a published field — never two
    task_events = rows(svc, "SELECT * FROM work_audit_events WHERE entity_type = 'task'")
    assert len(outbox(svc)) == len(task_events) - 1  # minus the sort_order-only update


def test_pre_existing_and_demo_tasks_are_never_exported_implicitly(
    tmp_path: Path,
) -> None:  # owner req. 7, T18
    clock = Clock()
    svc = make_service(tmp_path, clock)
    seed_demo(svc.db, now=START, timezone="Europe/Moscow")
    demo = svc.get_project(P, "ARIS")
    old = svc.create_task(P, demo.id, TaskCreate(title="Создана до подключения"))
    add_connection(svc)
    add_binding(svc, demo.id)
    demo_task = svc.list_tasks(P, demo.id).items[0]
    svc.update_task(
        P, demo_task.id, TaskUpdate(expected_version=demo_task.version, title="Правка демо-задачи")
    )
    svc.update_task(P, old.id, TaskUpdate(expected_version=old.version, title="Правка старой задачи"))
    assert outbox(svc) == []
    new = svc.create_task(P, demo.id, TaskCreate(title="Создана после подключения"))
    assert [(r["operation"], r["task_id"]) for r in outbox(svc)] == [("create", new.id)]


def test_without_tracker_sync_nothing_is_written_to_m11_tables(tmp_path: Path) -> None:  # T20
    clock = Clock()
    svc = make_service(tmp_path, clock, observer=False)
    project = _project(svc)
    add_connection(svc)
    add_binding(svc, project)  # even a stale binding row changes nothing while the observer is off
    task = svc.create_task(P, project, TaskCreate(title="Задача"))
    svc.update_task(P, task.id, TaskUpdate(expected_version=task.version, status="done"))
    assert all(count(svc, t) == 0 for t in TRACKER_TABLES if t != "tracker_task_links")


def test_an_outbox_failure_rolls_the_task_change_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # req 6
    clock = Clock()
    svc = make_service(tmp_path, clock)
    project = _project(svc)
    add_connection(svc)
    add_binding(svc, project)
    before = (count(svc, "work_tasks"), count(svc, "work_audit_events"))

    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(tstore, "insert_outbox", broken)
    with pytest.raises(RuntimeError, match="disk full"):
        svc.create_task(P, project, TaskCreate(title="Не должна появиться"))
    assert (count(svc, "work_tasks"), count(svc, "work_audit_events")) == before
    assert count(svc, "work_sync_outbox") == 0


def test_the_integration_principal_is_narrow(tmp_path: Path) -> None:  # owner req. 4
    clock = Clock()
    svc = make_service(tmp_path, clock)
    bound, other = _project(svc, "TRK"), _project(svc, "OTH")
    add_connection(svc)
    add_binding(svc, bound)
    snapshot = RemoteTaskSnapshot("901", "ALPHA-901", "sp-alpha", "Task", "Q", "rev-1", None, {"name": "t"})
    token = lease(svc)
    ctx = InboundContext("conn-a", "b", "sync:conn-a", token, "create", snapshot, "p", "Task", {}, ())
    robot = integration("conn-a", ctx)
    with pytest.raises(ApiError) as hidden:
        svc.create_task(robot, other, TaskCreate(title="В чужой проект"))
    assert hidden.value.status_code == 404  # an unbound project is invisible, not «forbidden»
    for body in (
        TaskCreate(title="t", parent_task_id="x"),
        TaskCreate(title="t", date_locked=False),
        TaskCreate(title="t", is_milestone=False),
        TaskCreate(title="t", estimate_workdays=1),
    ):
        with pytest.raises(ApiError) as widened:
            svc.create_task(robot, bound, body)
        assert widened.value.details["reason"] == "integration_field_not_allowed"
    task = svc.create_task(P, bound, TaskCreate(title="Задача"))
    for call in (
        lambda: svc.archive_task(robot, task.id, task.version, cascade=False),
        lambda: svc.restore_task(robot, task.id, task.version),
        lambda: svc.create_project(robot, ProjectCreate(key="NEW", title="x")),
        lambda: svc.preview(
            robot,
            bound,
            SchedulePreviewRequest(
                changes=[TaskDateChange(task_id=task.id, start_date=date(2026, 12, 7), duration_workdays=1)]
            ),
        ),
    ):
        with pytest.raises(ApiError) as refused:
            call()
        assert refused.value.status_code in (403, 404)
    with pytest.raises(
        RuntimeError, match="sync context"
    ):  # a principal without the engine's context is refused
        svc.create_task(integration("conn-a", None), bound, TaskCreate(title="Без контекста"))
    assert count(svc, "work_tasks") == 1


@pytest.mark.parametrize(
    ("mode", "allowed"),
    [
        (WorkAccessMode.local_operator, True),
        (WorkAccessMode.membership, True),
        (WorkAccessMode.read_only, False),
        (WorkAccessMode.shared_login, False),  # the public demo stand never gets the machine principal
        (WorkAccessMode.disabled, False),
    ],
)
def test_the_gate_admits_the_integration_principal_only_in_safe_modes(
    mode: WorkAccessMode, allowed: bool
) -> None:
    robot = integration("conn-a", None)
    gate = WorkAccessGate(mode)
    assert gate.allows(robot, Action.create_task, None) is allowed
    assert gate.allows(robot, Action.edit_task, None) is allowed
    for action in (
        Action.manage_project,
        Action.schedule_task,
        Action.apply_work_proposal,
        Action.view_work_audit,
    ):
        assert gate.allows(robot, action, None) is False


def test_an_inbound_write_is_audited_once_never_echoes_and_relays_to_the_other_tracker(
    tmp_path: Path,
) -> None:
    clock = Clock()  # owner req. 1 and 6
    svc = make_service(tmp_path, clock)
    project = _project(svc)
    add_connection(svc, "conn-a", "fake_a")
    add_connection(svc, "conn-b", "fake_b")
    binding_a = add_binding(svc, project, connection_id="conn-a")
    binding_b = add_binding(svc, project, connection_id="conn-b", space="qa-space-01", unit="ChangeRequest")
    task = svc.create_task(P, project, TaskCreate(title="Общая задача"))
    link_a = add_link(svc, task.id, binding_a, "777", "conn-a")
    add_link(svc, task.id, binding_b, "unit-1", "conn-b")
    queued_before, audit_before = count(svc, "work_sync_outbox"), count(svc, "work_audit_events")

    token = lease(svc, "conn-a")
    snapshot = RemoteTaskSnapshot(
        "777", "ALPHA-777", "sp-alpha", "Task", "Q", "rev-9", None, {"name": "С трекера A"}
    )
    ctx = InboundContext(
        "conn-a",
        binding_a,
        "sync:conn-a",
        token,
        "update",
        snapshot,
        "p",
        "Task",
        {"title": "С трекера A"},
        ("title",),
        link_id=link_a,
    )
    svc.update_task(
        integration("conn-a", ctx), task.id, TaskUpdate(expected_version=task.version, title="С трекера A")
    )

    assert count(svc, "work_audit_events") == audit_before + 1  # exactly one audit event, no recursion
    [event] = rows(svc, "SELECT * FROM work_audit_events ORDER BY seq DESC LIMIT 1")
    assert event["actor_id"] == "tracker:conn-a"
    new = outbox(svc)[queued_before:]
    assert [(r["connection_id"], r["relay_from"], json.loads(r["fields_json"])) for r in new] == [
        ("conn-b", "conn-a", ["title"])
    ]  # relayed to B, NOT echoed to A
    [link] = rows(svc, "SELECT * FROM tracker_task_links WHERE id = ?", link_a)
    assert json.loads(link["last_common_local_json"])["title"] == "С трекера A"
    assert json.loads(link["last_common_remote_json"])["title"] == "С трекера A"
    assert [r["operation"] for r in rows(svc, "SELECT * FROM tracker_sync_events")] == ["inbound_update"]

    clock.advance(120)  # the lease expired: a stale worker's inbound write is fenced off and rolls back
    stale = svc.get_task(P, task.id)
    with pytest.raises(tstore.LeaseLost):
        svc.update_task(
            integration("conn-a", ctx), task.id, TaskUpdate(expected_version=stale.version, title="Поздно")
        )
    assert svc.get_task(P, task.id).title == "С трекера A"
