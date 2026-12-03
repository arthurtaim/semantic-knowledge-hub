"""Conflicts are resolved by a person, explicitly (owner req. 3): both versions stay until then; «keep SKH»,
«keep tracker», «accept both», reconciliation of an uncertain create, retry after staging, resume after a schema
change through a NEW approved profile version; and only the operator may do any of it (owner req. 4)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from skh_tracker_sync import errors
from skh_tracker_sync.adapters.profiles import FAKE_B_PROFILE
from skh_tracker_sync.profile import ApprovedDefault
from skh_tracker_sync.service import ConnectionCreate, ProfileCreate, ResolveRequest
from skh_tracker_sync.testing import Admin, P, World, count, integration, rows

from app.domain.models import UserContext
from app.errors import ApiError
from app.work.models import TaskCreate, TaskUpdate
from app.work.permissions import WorkPrincipal


def _conflicted(tmp_path: Path) -> tuple[World, Admin, str, str, str]:
    world = World(tmp_path)
    admin = Admin(world)
    connection_id, binding_id = admin.connect("fake_a")
    task = world.svc.create_task(P, world.project, TaskCreate(title="Исходное"))
    world.svc.update_task(P, task.id, TaskUpdate(expected_version=task.version, title="Исходное"))
    from skh_tracker_sync.service import ApplyRequest, PreviewRequest

    preview = admin.run(admin.service.preview_initial_sync(P, binding_id, PreviewRequest()))
    admin.run(
        admin.service.apply_initial_sync(
            P,
            binding_id,
            ApplyRequest(
                preview_id=preview["preview_id"], fingerprint=preview["fingerprint"], create_remote=[task.id]
            ),
        )
    )
    world.settle(connection_id)
    remote_id = world.link(task.id, connection_id)["remote_task_id"]
    current = world.task(task.id)
    world.svc.update_task(P, task.id, TaskUpdate(expected_version=current.version, title="Версия SKH"))
    world.fakes[connection_id].remote_edit(remote_id, fields={"name": "Версия трекера"})
    world.settle(connection_id)
    [conflict] = world.conflicts()
    return world, admin, connection_id, task.id, conflict["id"]


def _remote_title(world: World, connection_id: str, task_id: str) -> str:
    return str(
        world.fakes[connection_id].state["tasks"][world.link(task_id, connection_id)["remote_task_id"]][
            "fields"
        ]["name"]
    )


def test_both_versions_are_kept_and_shown_until_a_person_decides(tmp_path: Path) -> None:
    world, admin, connection_id, task_id, _ = _conflicted(tmp_path)
    [shown] = admin.service.conflicts(P, None, "open")
    assert shown["kind"] == "field_conflict" and shown["actions"] == ["keep_local", "keep_remote", "dismiss"]
    assert (shown["values"][0]["local"], shown["values"][0]["remote"], shown["values"][0]["last_common"]) == (
        "Версия SKH",
        "Версия трекера",
        "Исходное",
    )
    for _ in range(3):
        world.settle(connection_id)
    assert (
        world.task(task_id).title == "Версия SKH"
        and _remote_title(world, connection_id, task_id) == "Версия трекера"
    )


def test_keep_local_sends_the_skh_value(tmp_path: Path) -> None:
    world, admin, connection_id, task_id, conflict_id = _conflicted(tmp_path)
    admin.run(admin.service.resolve_conflict(P, conflict_id, ResolveRequest(action="keep_local")))
    world.settle(connection_id)
    assert _remote_title(world, connection_id, task_id) == world.task(task_id).title == "Версия SKH"
    assert world.conflicts() == [] and world.link(task_id, connection_id)["sync_state"] == "linked"


def test_keep_remote_applies_the_tracker_value_through_workservice(tmp_path: Path) -> None:
    world, admin, connection_id, task_id, conflict_id = _conflicted(tmp_path)
    admin.run(admin.service.resolve_conflict(P, conflict_id, ResolveRequest(action="keep_remote")))
    world.settle(connection_id)
    assert world.task(task_id).title == _remote_title(world, connection_id, task_id) == "Версия трекера"
    [last] = rows(
        world.svc,
        "SELECT actor_id FROM work_audit_events WHERE task_id = ? ORDER BY seq DESC LIMIT 1",
        task_id,
    )
    assert last[0] == f"tracker:{connection_id}"  # applied by the integration principal, audited
    assert world.conflicts() == []


def test_dismiss_accepts_the_divergence_until_one_side_changes_again(tmp_path: Path) -> None:
    world, admin, connection_id, task_id, conflict_id = _conflicted(tmp_path)
    admin.run(admin.service.resolve_conflict(P, conflict_id, ResolveRequest(action="dismiss")))
    world.settle(connection_id)
    assert (
        world.task(task_id).title == "Версия SKH"
        and _remote_title(world, connection_id, task_id) == "Версия трекера"
    )
    assert world.conflicts() == [] and world.conflicts("dismissed")[0]["id"] == conflict_id
    task = world.task(task_id)
    world.svc.update_task(P, task_id, TaskUpdate(expected_version=task.version, title="Новая правка SKH"))
    world.settle(connection_id)
    assert _remote_title(world, connection_id, task_id) == "Новая правка SKH"


def test_an_uncertain_create_is_reconciled_by_the_operator_without_a_duplicate(tmp_path: Path) -> None:
    world = World(tmp_path)
    admin = Admin(world)
    connection_id, binding_id = admin.connect("fake_a", auto_export_new=True)
    from skh_tracker_sync.service import ApplyRequest, PreviewRequest

    preview = admin.run(admin.service.preview_initial_sync(P, binding_id, PreviewRequest()))
    admin.run(
        admin.service.apply_initial_sync(
            P, binding_id, ApplyRequest(preview_id=preview["preview_id"], fingerprint=preview["fingerprint"])
        )
    )
    fake = world.fakes[connection_id]
    fake.faults.inject("create_task", errors.RemoteCreateUncertain("timeout"), after_write=True)
    task = world.svc.create_task(P, world.project, TaskCreate(title="Ответ потерян"))
    world.settle(connection_id)
    [conflict] = world.conflicts()
    assert conflict["kind"] == "remote_create_uncertain"
    [remote_id] = list(fake.state["tasks"])  # the operator finds it in the tracker
    admin.run(
        admin.service.resolve_conflict(
            P, conflict["id"], ResolveRequest(action="link_remote", remote_task_id=remote_id)
        )
    )
    world.settle(connection_id)
    link = world.link(task.id, connection_id)
    assert link["sync_state"] == "linked" and link["remote_task_id"] == remote_id and fake.task_count() == 1


def test_retry_after_staging_reads_the_current_remote_state(tmp_path: Path) -> None:
    world = World(tmp_path)
    admin = Admin(world)
    connection_id, binding_id = admin.connect("fake_b")
    from skh_tracker_sync.service import ApplyRequest, PreviewRequest

    preview = admin.run(admin.service.preview_initial_sync(P, binding_id, PreviewRequest()))
    admin.run(
        admin.service.apply_initial_sync(
            P, binding_id, ApplyRequest(preview_id=preview["preview_id"], fingerprint=preview["fingerprint"])
        )
    )
    task = world.svc.create_task(P, world.project, TaskCreate(title="Будет отменена"))
    world.settle(connection_id)
    fake = world.fakes[connection_id]
    remote_id = world.link(task.id, connection_id)["remote_task_id"]
    fake.remote_edit(remote_id, state="CANCELLED")
    world.settle(connection_id)
    [staged] = world.conflicts()
    assert (staged["kind"], staged["field"]) == ("mapping_required", "status")
    fake.remote_edit(remote_id, state="EXECUTING")  # someone fixed it in the tracker
    admin.run(admin.service.resolve_conflict(P, staged["id"], ResolveRequest(action="retry")))
    world.settle(connection_id)
    assert world.task(task.id).status == "in_progress" and world.conflicts() == []


def test_a_schema_change_resumes_only_through_a_new_approved_profile_version(tmp_path: Path) -> None:
    world = World(tmp_path)
    admin = Admin(world)
    connection_id, binding_id = admin.connect("fake_b")
    from skh_tracker_sync.service import ApplyRequest, PreviewRequest

    preview = admin.run(admin.service.preview_initial_sync(P, binding_id, PreviewRequest()))
    admin.run(
        admin.service.apply_initial_sync(
            P, binding_id, ApplyRequest(preview_id=preview["preview_id"], fingerprint=preview["fingerprint"])
        )
    )
    fake = world.fakes[connection_id]
    fake.bump_schema()  # a new REQUIRED field appears
    task = world.svc.create_task(P, world.project, TaskCreate(title="Ждёт новый профиль"))
    world.settle(connection_id)
    assert rows(world.svc, "SELECT state FROM tracker_project_bindings")[0][0] == "paused_schema_changed"
    assert fake.calls["create_task"] == 0
    old = admin.run(
        admin.service.propose_profile(
            P, binding_id, ProfileCreate(unit_type_id="ChangeRequest", template=True)
        )
    )
    assert not old["report"]["ok"] and any("risk_class" in e for e in old["report"]["errors"])
    with pytest.raises(ApiError) as refused:
        admin.run(admin.service.approve_profile(P, old["id"]))
    assert refused.value.code == "profile_invalid"
    defaults = {
        **FAKE_B_PROFILE.remote_defaults,
        "risk_class": ApprovedDefault(value="LOW", approved_by="owner", approved_at="2026-11-30"),
    }
    profile = FAKE_B_PROFILE.model_copy(update={"remote_defaults": defaults}).model_dump(mode="json")
    new = admin.run(
        admin.service.propose_profile(
            P, binding_id, ProfileCreate(unit_type_id="ChangeRequest", profile=profile)
        )
    )
    approved = admin.run(admin.service.approve_profile(P, new["id"]))
    assert approved["binding_state"] == "active" and new["version"] == 3
    world.settle(connection_id)
    assert fake.task_count() == 1 and world.link(task.id, connection_id)["sync_state"] == "linked"
    versions = rows(world.svc, "SELECT version, state FROM tracker_mapping_profiles ORDER BY version")
    assert [tuple(r) for r in versions] == [(1, "superseded"), (2, "draft"), (3, "approved")]


def test_only_the_operator_manages_the_sync(tmp_path: Path) -> None:  # owner req. 4
    world = World(tmp_path)
    admin = Admin(world)
    exposed = WorkPrincipal(user=P.user, request_id="r", exposed=True, exposure="public")
    stranger = WorkPrincipal(
        user=UserContext(user_id="someone", display_name="x", is_demo=False), request_id="r"
    )
    for principal in (exposed, stranger, integration("conn-x", None)):
        with pytest.raises(ApiError) as denied:
            admin.service.create_connection(principal, ConnectionCreate(adapter_id="fake_a"))
        assert denied.value.status_code == 403
    assert count(world.svc, "tracker_connections") == 0
    status = admin.service.status(exposed)
    assert status["can_manage"] is False and status["real_tracker_connected"] is False
    assert json.dumps(status, ensure_ascii=False).count("SberTrack") == 0
