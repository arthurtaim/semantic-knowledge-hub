"""Initial synchronisation (T18, T22, owner req. 7): a binding copies NOTHING until a person confirms a fresh
preview, and then only the explicitly selected rows; demo tasks are never pre-selected; a title match never links."""

from __future__ import annotations

from pathlib import Path

import pytest
from skh_tracker_sync.service import ApplyRequest, LinkPair, PreviewRequest
from skh_tracker_sync.testing import START, Admin, P, World, count, rows

from app.errors import ApiError
from app.work.models import TaskCreate
from app.work.seed import seed_demo


def _world(tmp_path: Path) -> tuple[World, Admin]:
    world = World(tmp_path, key="LOC")
    seed_demo(world.svc.db, now=START, timezone="Europe/Moscow")
    world.project = world.svc.get_project(P, "ARIS").id  # the demo project: 32 seed tasks
    return world, Admin(world)


def test_t18_nothing_moves_before_the_confirmed_preview_and_then_only_the_selection(tmp_path: Path) -> None:
    world, admin = _world(tmp_path)
    own = world.svc.create_task(P, world.project, TaskCreate(title="Анализ требований интеграции")).id
    connection_id, binding_id = admin.connect("fake_a")
    fake = world.fakes[connection_id]
    same = fake.remote_create({"name": "Анализ требований интеграции"})  # same title as a local task
    other = fake.remote_create({"name": "Только в трекере"})
    third = fake.remote_create({"name": "Ещё одна внешняя"})
    world.svc.create_task(P, world.project, TaskCreate(title="Создана пока привязка — черновик"))
    world.settle(connection_id)
    assert (
        fake.calls["create_task"] == 0 and count(world.svc, "work_sync_outbox") == 0
    )  # T18: draft = nothing

    preview = admin.run(admin.service.preview_initial_sync(P, binding_id, PreviewRequest()))
    by_remote = {r["remote_task_id"]: r for r in preview["rows"] if r["side"] == "remote"}
    assert by_remote[same.remote_task_id]["action"] == "create_local"  # T22: never auto-linked by title
    assert by_remote[same.remote_task_id]["same_title_as"].startswith("ARIS-")
    demo_rows = [r for r in preview["rows"] if r["side"] == "local" and r["demo"]]
    demo_total = rows(
        world.svc,
        "SELECT COUNT(*) FROM work_tasks WHERE project_id = ? AND is_demo = 1 AND archived_at IS NULL",
        world.project,
    )[0][0]
    assert demo_total > 0 and len(demo_rows) == demo_total
    exportable = [r for r in demo_rows if r["action"] == "create_remote"]
    assert all(r["reason"] == "demo_task" for r in exportable)  # flagged, offered only for an explicit choice
    assert all(
        r["action"] == "mapping_required" for r in demo_rows if r not in exportable
    )  # e.g. Markdown → plain
    assert (
        preview["counts"]["create_remote"] == len(exportable) + 2 and preview["counts"]["create_local"] == 3
    )
    assert "selected" not in str(preview["rows"])  # nothing is pre-selected

    result = admin.run(
        admin.service.apply_initial_sync(
            P,
            binding_id,
            ApplyRequest(
                preview_id=preview["preview_id"],
                fingerprint=preview["fingerprint"],
                create_remote=[own],
                create_local=[other.remote_task_id],
            ),
        )
    )
    assert result == {
        "binding_id": binding_id,
        "state": "active",
        "create_remote": 1,
        "create_local": 1,
        "link_existing": 0,
        "ignored_remote": 2,
    }
    world.settle(connection_id)
    assert fake.task_count() == 4 and fake.calls["create_task"] == 1  # only the selected local task went out
    imported = rows(world.svc, "SELECT * FROM tracker_task_links WHERE origin = 'remote_import'")
    assert [r["remote_task_id"] for r in imported] == [
        other.remote_task_id
    ]  # only the selected remote task came in
    assert not rows(
        world.svc,
        "SELECT 1 FROM tracker_task_links WHERE remote_task_id IN (?, ?)",
        same.remote_task_id,
        third.remote_task_id,
    )
    demo_exported = rows(
        world.svc,
        "SELECT COUNT(*) FROM tracker_task_links l JOIN work_tasks t ON t.id = l.task_id WHERE t.is_demo = 1",
    )[0][0]
    assert demo_exported == 0

    # after activation the ongoing sync works for NEW work on both sides
    fresh_remote = fake.remote_create({"name": "Появилась после включения"})
    fresh_local = world.svc.create_task(P, world.project, TaskCreate(title="Создана после включения")).id
    world.settle(connection_id)
    assert rows(
        world.svc, "SELECT 1 FROM tracker_task_links WHERE remote_task_id = ?", fresh_remote.remote_task_id
    )
    assert rows(world.svc, "SELECT 1 FROM tracker_task_links WHERE task_id = ?", fresh_local)


def test_an_explicit_pair_links_existing_records_and_differences_become_conflicts(tmp_path: Path) -> None:
    world = World(tmp_path)
    admin = Admin(world)
    task = world.svc.create_task(
        P, world.project, TaskCreate(title="Одна и та же работа", priority="high")
    ).id
    connection_id, binding_id = admin.connect("fake_a")
    remote = world.fakes[connection_id].remote_create({"name": "Одна и та же работа", "priority": "L"})
    pair = LinkPair(task_id=task, remote_task_id=remote.remote_task_id)
    preview = admin.run(admin.service.preview_initial_sync(P, binding_id, PreviewRequest(link_pairs=[pair])))
    [link_row] = [r for r in preview["rows"] if r["side"] == "link"]
    assert link_row["action"] == "link_existing" and link_row["differing_fields"] == ["priority"]
    admin.run(
        admin.service.apply_initial_sync(
            P,
            binding_id,
            ApplyRequest(preview_id=preview["preview_id"], fingerprint=preview["fingerprint"], link=[pair]),
        )
    )
    world.settle(connection_id)
    assert world.fakes[connection_id].task_count() == 1  # linked, not duplicated
    [conflict] = world.conflicts()
    assert (conflict["kind"], conflict["field"]) == ("field_conflict", "priority")
    assert world.task(task).priority == "high"  # neither side won by default


def test_a_stale_or_foreign_or_widened_confirmation_is_refused(tmp_path: Path) -> None:
    world = World(tmp_path)
    admin = Admin(world)
    task = world.svc.create_task(P, world.project, TaskCreate(title="Локальная")).id
    connection_id, binding_id = admin.connect("fake_a")
    fake = world.fakes[connection_id]
    remote = fake.remote_create({"name": "Внешняя"})
    preview = admin.run(admin.service.preview_initial_sync(P, binding_id, PreviewRequest()))
    with pytest.raises(ApiError) as widened:  # a row that was not offered for this action
        admin.run(
            admin.service.apply_initial_sync(
                P,
                binding_id,
                ApplyRequest(
                    preview_id=preview["preview_id"], fingerprint=preview["fingerprint"], create_local=[task]
                ),
            )
        )
    assert widened.value.code == "invalid_selection"
    with pytest.raises(ApiError) as forged:
        admin.run(
            admin.service.apply_initial_sync(
                P,
                binding_id,
                ApplyRequest(preview_id=preview["preview_id"], fingerprint="0" * 32, create_remote=[task]),
            )
        )
    assert forged.value.code == "stale_preview"
    fake.remote_edit(remote.remote_task_id, fields={"name": "Изменилась после предпросмотра"})
    with pytest.raises(ApiError) as stale:
        admin.run(
            admin.service.apply_initial_sync(
                P,
                binding_id,
                ApplyRequest(
                    preview_id=preview["preview_id"], fingerprint=preview["fingerprint"], create_remote=[task]
                ),
            )
        )
    assert (stale.value.code, stale.value.details["reason"]) == ("stale_preview", "changed")
    assert rows(world.svc, "SELECT state FROM tracker_project_bindings")[0][0] == "draft"
    assert count(world.svc, "work_sync_outbox") == 0
