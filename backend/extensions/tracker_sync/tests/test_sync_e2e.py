"""M11 end-to-end on the REAL path: WorkService → work.sqlite3 (outbox) → SyncEngine → MappingEngine → synthetic
tracker, and back through the inbox and WorkService (integration principal). No engine mocks, no network.
T01, T02, T04, T06, T07, T08, T12, T13, T15 and the owner's A ↔ SKH ↔ B relay (req. 1)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from skh_tracker_sync.adapters import FakeTrackerA, FakeTrackerB
from skh_tracker_sync.adapters.profiles import FAKE_A_PROFILE, FAKE_B_PROFILE
from skh_tracker_sync.profile import ApprovedDefault
from skh_tracker_sync.testing import P, World, count, rows

from app.work.models import TaskCreate, TaskUpdate

APPROVED = {"approved_by": "synthetic-owner", "approved_at": "2026-11-30"}


def _create(world: World, title: str = "Задача из SKH", **fields: object) -> str:
    return world.svc.create_task(P, world.project, TaskCreate(title=title, **fields)).id  # type: ignore[arg-type]


def _edit(world: World, task_id: str, **fields: object) -> None:
    task = world.task(task_id)
    world.svc.update_task(P, task_id, TaskUpdate(expected_version=task.version, **fields))  # type: ignore[arg-type]


def test_t01_skh_task_is_created_once_in_tracker_a_with_its_own_id(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = _create(world, priority="high", due_date=date(2027, 1, 20))
    world.settle("conn-a")
    assert fake.task_count() == 1 and fake.calls["create_task"] == 1
    link = world.link(task_id, "conn-a")
    remote = fake.state["tasks"][link["remote_task_id"]]
    assert link["sync_state"] == "linked" and link["origin"] == "skh_export"
    assert (
        link["remote_code"] == f"ALPHA-{link['remote_task_id']}" != world.task(task_id).key
    )  # two independent ids
    assert remote["fields"] == {
        "name": "Задача из SKH",
        "details": "",
        "priority": "H",
        "deadline": "2027-01-20",
    }
    assert remote["state"] == "QUEUED"
    world.settle("conn-a")
    assert fake.task_count() == 1 and fake.calls["create_task"] == 1  # no second create, ever


def test_t02_a_remote_task_becomes_a_new_skh_task_once(tmp_path: Path) -> None:
    world = World(tmp_path, key="ARIS")
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    remote = fake.remote_create(
        {"name": "Создано в трекере A", "priority": "BLOCKER", "deadline": "2027-02-01"}
    )
    world.settle("conn-a")
    [link] = rows(world.svc, "SELECT * FROM tracker_task_links")
    task = world.task(link["task_id"])
    assert (task.title, task.priority, str(task.due_date)) == (
        "Создано в трекере A",
        "critical",
        "2027-02-01",
    )
    assert task.key == "ARIS-1" and task.key != remote.remote_code  # SKH numbering, never the remote code
    assert link["origin"] == "remote_import" and link["remote_task_id"] == remote.remote_task_id
    assert (
        rows(world.svc, "SELECT actor_id FROM work_audit_events WHERE task_id = ?", task.id)[0][0]
        == "tracker:conn-a"
    )
    # redelivery: the feed is replayed from the start → duplicates, no second task
    with world.svc.db.write() as conn:
        conn.execute("UPDATE tracker_checkpoints SET cursor = NULL")
    world.settle("conn-a")
    assert count(world.svc, "work_tasks") == 1 and fake.task_count() == 1
    assert fake.calls["create_task"] == 0  # the imported task was not exported back (no echo)


def test_t04_unknown_type_state_and_user_are_staged_without_touching_the_task(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    fake.remote_create({"summary": "Инцидент", "severity": "S1"}, unit_type_id="Incident")
    world.settle("conn-b")
    assert count(world.svc, "work_tasks") == 0
    assert {(c["kind"], json.loads(c["detail_json"])["code"]) for c in world.conflicts()} == {
        ("mapping_required", "unknown_unit_type")
    }
    task_id = _create(world, title="Связанная задача")
    world.settle("conn-b")
    link = world.link(task_id, "conn-b")
    fake.remote_edit(link["remote_task_id"], state="CANCELLED")
    world.settle("conn-b")
    assert world.task(task_id).status == "todo"  # CANCELLED is never turned into done
    fake.remote_edit(link["remote_task_id"], fields={"assignee": "usr-77c"}, state="CREATED")
    world.settle("conn-b")
    assert world.task(task_id).assignee_id is None  # an unconfirmed user is never assigned
    staged = {(c["kind"], c["field"]) for c in world.conflicts()}
    assert {("mapping_required", "status"), ("mapping_required", "assignee")} <= staged
    assert rows(world.svc, "SELECT COUNT(*) FROM tracker_inbox WHERE state = 'needs_mapping'")[0][0] >= 2


def test_t06_no_direct_transition_is_workflow_blocked_without_a_hidden_chain(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    task_id = _create(world)
    world.settle("conn-b")
    _edit(world, task_id, status="done")
    world.settle("conn-b")
    link = world.link(task_id, "conn-b")
    assert fake.state["tasks"][link["remote_task_id"]]["state"] == "CREATED"
    assert fake.calls["transition"] == 0
    [blocked] = [c for c in world.conflicts() if c["kind"] == "workflow_blocked"]
    assert json.loads(blocked["detail_json"])["route"] == ["start_work", "send_to_acceptance", "approve"]
    assert link["sync_state"] == "conflict" and world.task(task_id).status == "done"


def test_t07_a_post_function_is_detected_by_read_after_write_and_not_overwritten(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    profile = FAKE_B_PROFILE.model_copy(
        update={
            "transition_defaults": {
                "approve": {"resolution_code": ApprovedDefault(value="ACCEPTED", **APPROVED)}
            }
        }
    )
    world.connect("conn-b", fake, profile)
    task_id = _create(world, priority="high")
    world.settle("conn-b")
    for status in ("in_progress", "review", "done"):  # one workflow step per person action
        _edit(world, task_id, status=status)
        world.settle("conn-b")
    remote = fake.state["tasks"][world.link(task_id, "conn-b")["remote_task_id"]]
    assert remote["state"] == "FINISHED" and remote["fields"]["closed_at"]
    assert remote["fields"]["priority"] == "M"  # the post-function's value stays remote…
    assert world.task(task_id).priority == "medium"  # …and reaches SKH, not overwritten back to «high»
    writes = fake.calls["update_fields"] + fake.calls["transition"]
    world.settle("conn-b")
    assert fake.calls["update_fields"] + fake.calls["transition"] == writes


def test_t08_many_to_one_status_is_not_guessed(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = _create(world)
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    fake.remote_edit(remote_id, state="BACKLOG")  # also «todo» in SKH
    world.settle("conn-a")
    assert world.task(task_id).status == "todo" and fake.state["tasks"][remote_id]["state"] == "BACKLOG"
    _edit(world, task_id, status="in_progress")
    world.settle("conn-a")
    _edit(world, task_id, status="todo")
    world.settle("conn-a")
    assert fake.state["tasks"][remote_id]["state"] == "QUEUED"  # the explicit target, not the other preimage


def test_t12_parallel_edit_of_one_field_keeps_both_versions(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = _create(world, title="A")
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    _edit(world, task_id, title="B")
    fake.remote_edit(remote_id, fields={"name": "C"})
    world.settle("conn-a")
    assert world.task(task_id).title == "B" and fake.state["tasks"][remote_id]["fields"]["name"] == "C"
    [conflict] = [c for c in world.conflicts() if c["kind"] == "field_conflict"]
    [values] = json.loads(conflict["fields_json"])
    assert (values["field"], values["last_common"], values["local"], values["remote"]) == (
        "title",
        "A",
        "B",
        "C",
    )


def test_t13_different_fields_merge_in_both_directions(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = _create(world, title="Слияние")
    world.settle("conn-a")
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    _edit(world, task_id, priority="critical")
    fake.remote_edit(remote_id, fields={"deadline": "2027-03-01"})
    world.settle("conn-a")
    task = world.task(task_id)
    assert (task.priority, str(task.due_date)) == ("critical", "2027-03-01")
    assert fake.state["tasks"][remote_id]["fields"]["priority"] == "BLOCKER"
    assert world.conflicts() == []


def test_t15_redelivery_restart_and_no_echo_loop(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerA()
    world.connect("conn-a", fake, FAKE_A_PROFILE)
    task_id = _create(world)
    world.settle("conn-a")
    _edit(world, task_id, title="Новое название")
    world.settle("conn-a")
    audit = count(world.svc, "work_audit_events")
    writes = fake.calls["update_fields"] + fake.calls["transition"] + fake.calls["create_task"]
    for _ in range(3):  # quiet: no echo writes in either direction
        world.settle("conn-a")
    assert count(world.svc, "work_audit_events") == audit
    assert fake.calls["update_fields"] + fake.calls["transition"] + fake.calls["create_task"] == writes
    # a worker died after claiming an item: a NEW worker (after the lease expired) recovers and sends it once
    _edit(world, task_id, priority="low")
    with world.svc.db.write() as conn:
        conn.execute(
            "UPDATE work_sync_outbox SET state = 'in_flight', lease_token = 999 WHERE state = 'pending'"
        )
    world.clock.advance(120)
    report = world.tick("conn-a", owner="worker-2")
    assert report.acquired and report.outbound["updated"] == 1
    remote_id = world.link(task_id, "conn-a")["remote_task_id"]
    assert fake.state["tasks"][remote_id]["fields"]["priority"] == "L"
    assert (
        rows(world.svc, "SELECT COUNT(*) FROM work_sync_outbox WHERE state NOT IN ('done', 'skipped')")[0][0]
        == 0
    )


def test_owner_req1_a_skh_b_relay_converges_without_a_loop(tmp_path: Path) -> None:
    world = World(tmp_path)
    a, b = FakeTrackerA(), FakeTrackerB()
    world.connect("conn-a", a, FAKE_A_PROFILE)
    world.connect("conn-b", b, FAKE_B_PROFILE)
    a.remote_create({"name": "Из трекера A", "priority": "H"})
    rounds = world.settle("conn-a", "conn-b")
    [task] = world.svc.list_tasks(P, world.project).items
    assert task.title == "Из трекера A" and task.priority == "high"
    [b_task] = b.state["tasks"].values()
    assert b_task["fields"]["summary"] == "Из трекера A" and b_task["fields"]["priority"] == "H"
    assert a.task_count() == 1 and b.task_count() == 1  # relayed once, never bounced back as a new task
    b.remote_edit(b_task["id"], fields={"summary": "Правка в трекере B"})
    rounds += world.settle("conn-a", "conn-b")
    [a_task] = a.state["tasks"].values()
    assert world.task(task.id).title == a_task["fields"]["name"] == "Правка в трекере B"
    writes = (a.calls["update_fields"], b.calls["update_fields"], count(world.svc, "work_audit_events"))
    world.settle("conn-a", "conn-b")
    assert (
        a.calls["update_fields"],
        b.calls["update_fields"],
        count(world.svc, "work_audit_events"),
    ) == writes
    assert rounds <= 8
    actors = {
        r[0] for r in rows(world.svc, "SELECT actor_id FROM work_audit_events WHERE task_id = ?", task.id)
    }
    assert actors == {"tracker:conn-a", "tracker:conn-b"}  # every inbound change audited with its origin


def test_t09_t10_t11_texts_dates_and_hierarchy_on_the_real_path(tmp_path: Path) -> None:
    world = World(tmp_path)
    fake = FakeTrackerB()
    world.connect("conn-b", fake, FAKE_B_PROFILE)
    too_long = _create(world, title="Я" * 111)  # T09: over the remote limit of 110
    table = _create(world, title="Таблица", description="| a | b |\n|---|---|\n| 1 | 2 |")
    dated = _create(
        world, title="С дедлайном", due_date=date(2027, 2, 4), description="Абзац с **важным** словом."
    )
    world.settle("conn-b")
    assert fake.task_count() == 1  # only the representable task went out; nothing was truncated or dropped
    blocked = {(c["task_id"], json.loads(c["detail_json"])["code"]) for c in world.conflicts()}
    assert {(too_long, "title_too_long"), (table, "loss_requires_decision")} <= blocked
    remote = fake.state["tasks"][world.link(dated, "conn-b")["remote_task_id"]]
    assert (
        remote["fields"]["deadline"] == "2027-02-04T23:59:59+03:00"
    )  # T10: the inclusive local day, no shift
    assert remote["fields"]["details"] == "<p>Абзац с <strong>важным</strong> словом.</p>"
    fake.remote_edit(
        remote["id"],
        fields={
            "planned_start": "2027-02-01",
            "planned_finish": "2027-02-05",
            "decomposition_parent": "unit-999",
        },
    )
    world.settle("conn-b")
    task = world.task(dated)
    assert (str(task.start_date), str(task.end_exclusive), task.last_day.isoformat()) == (
        "2027-02-01",
        "2027-02-06",
        "2027-02-05",
    )  # T10: inclusive remote finish ↔ exclusive SKH end
    assert str(task.due_date) == "2027-02-04"  # the plan never moves the deadline
    assert (
        task.parent_task_id is None and count(world.svc, "work_dependencies") == 0
    )  # T11: no hierarchy/FS import
