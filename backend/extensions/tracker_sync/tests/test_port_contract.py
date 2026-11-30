"""One TrackerPort contract, two INDEPENDENT synthetic trackers (FAKE_ONLY): different spaces, ids, field names,
workflows, required fields, paging and capabilities (T05), plus their fault injection (T21 at the port level)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from skh_tracker_sync import errors
from skh_tracker_sync.adapters import FakeTrackerA, FakeTrackerB
from skh_tracker_sync.adapters.common import FakeTracker
from skh_tracker_sync.models import CapabilityState, RemoteCreateCommand, RemoteScope


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def _a() -> FakeTracker:
    return FakeTrackerA()


def _b() -> FakeTracker:
    return FakeTrackerB()


def _create_command(fake: FakeTracker, title: str = "Синтетическая задача") -> RemoteCreateCommand:
    space = run(fake.list_spaces())[0]
    unit = run(fake.list_unit_types(space.id))[0]
    schema = run(fake.schema(space.id, unit.id))
    fields: dict[str, Any] = {}
    for f in schema.fields:
        if f.required_on_create:
            fields[f.name] = title if f.type == "string" else f.values[0]
    return RemoteCreateCommand(space.id, unit.id, fields)


FAKES: list[Callable[[], FakeTracker]] = [_a, _b]


@pytest.mark.parametrize("make", FAKES)
def test_capabilities_are_explicit_and_fake_only(make: Callable[[], FakeTracker]) -> None:
    caps = run(make().capabilities())
    assert caps.fake_only is True
    for name in ("create", "get_task", "scan_scope", "transition", "update_fields"):
        assert caps.supports(name)
    assert caps.state("webhooks") != CapabilityState.supported  # never claimed
    assert caps.state("some_future_capability") == CapabilityState.unknown


def test_the_two_fakes_really_differ() -> None:  # T05
    a, b = FakeTrackerA(), FakeTrackerB()
    sa, sb = run(a.list_spaces())[0], run(b.list_spaces())[0]
    assert sa.id != sb.id
    ta = run(a.schema(sa.id, run(a.list_unit_types(sa.id))[0].id))
    tb = run(b.schema(sb.id, run(b.list_unit_types(sb.id))[0].id))
    assert {f.name for f in ta.fields if f.required_on_create} == {"name"}
    assert {f.name for f in tb.fields if f.required_on_create} == {"summary", "unitType", "service_component"}
    ca, cb = run(a.capabilities()), run(b.capabilities())
    assert ca.supports("list_changes") and ca.supports("cas")
    assert not cb.supports("list_changes") and not cb.supports("cas")
    ra = run(a.create_task(_create_command(a), None))
    rb = run(b.create_task(_create_command(b), None))
    assert ra.remote_task_id.isdigit() and not rb.remote_task_id.isdigit()
    assert ra.remote_code is not None and rb.remote_code is not None
    assert ra.remote_code.split("-")[0] != rb.remote_code.split("-")[0]


@pytest.mark.parametrize("make", FAKES)
def test_create_get_and_validation(make: Callable[[], FakeTracker]) -> None:
    fake = make()
    created = run(fake.create_task(_create_command(fake), None))
    assert run(fake.get_task(created.remote_task_id)) == created
    with pytest.raises(errors.RemoteNotFound):
        run(fake.get_task("no-such-task"))
    with pytest.raises(errors.RemoteValidationError):
        run(fake.update_fields(created.remote_task_id, {"no_such_field": "x"}, None))
    bad = _create_command(fake)
    with pytest.raises(errors.RemoteValidationError):
        run(fake.create_task(RemoteCreateCommand(bad.space_id, bad.unit_type_id, {}), None))
    assert fake.task_count() == 1


@pytest.mark.parametrize("make", FAKES)
def test_scan_pages_cover_every_task_exactly_once(make: Callable[[], FakeTracker]) -> None:
    fake = make()
    ids = {run(fake.create_task(_create_command(fake, f"Задача {i}"), None)).remote_task_id for i in range(5)}
    space = run(fake.list_spaces())[0]
    scope = RemoteScope(space.id, tuple(u.id for u in run(fake.list_unit_types(space.id))))
    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        page = run(fake.scan_scope(scope, cursor))
        pages += 1
        seen.extend(s.remote_task_id for s in page.items)
        cursor = page.cursor
        if cursor is None:
            break
    assert sorted(seen) == sorted(ids)
    assert pages >= 2 or isinstance(fake, FakeTrackerA)  # B pages by 2


@pytest.mark.parametrize("make", FAKES)
def test_a_transition_is_an_action_from_the_current_state(make: Callable[[], FakeTracker]) -> None:
    fake = make()
    created = run(fake.create_task(_create_command(fake), None))
    workflow = run(fake.workflow(created.space_id, created.unit_type_id))
    assert created.state == workflow.initial
    with pytest.raises(errors.WorkflowBlocked):
        run(fake.transition(created.remote_task_id, "no_such_action", {}, None))
    action = workflow.actions_from(created.state)[0]
    moved = run(fake.transition(created.remote_task_id, action.code, {}, None))
    assert moved.state == action.target


def test_fake_b_refuses_a_skipped_step_and_runs_post_functions() -> None:  # T06/T07 at the port
    fake = FakeTrackerB()
    created = run(fake.create_task(_create_command(fake), None))
    with pytest.raises(errors.WorkflowBlocked):
        run(fake.transition(created.remote_task_id, "approve", {"resolution_code": "ACCEPTED"}, None))
    run(fake.transition(created.remote_task_id, "start_work", {}, None))
    run(fake.transition(created.remote_task_id, "send_to_acceptance", {}, None))
    with pytest.raises(errors.RemoteValidationError):
        run(fake.transition(created.remote_task_id, "approve", {}, None))  # required resolution_code
    done = run(fake.transition(created.remote_task_id, "approve", {"resolution_code": "ACCEPTED"}, None))
    assert done.state == "FINISHED" and done.fields["closed_at"] and done.fields["priority"] == "M"


def test_fake_a_cas_and_change_feed() -> None:
    fake = FakeTrackerA()
    created = run(fake.create_task(_create_command(fake), None))
    with pytest.raises(errors.VersionConflict):
        run(fake.update_fields(created.remote_task_id, {"name": "x"}, "rev-999"))
    updated = run(fake.update_fields(created.remote_task_id, {"name": "x"}, created.revision))
    assert updated.revision != created.revision
    space = run(fake.list_spaces())[0]
    page = run(fake.list_changes(RemoteScope(space.id, ("Task",)), None))
    assert [c.remote_task_id for c in page.changes] == [created.remote_task_id]  # latest state once
    again = run(fake.list_changes(RemoteScope(space.id, ("Task",)), page.checkpoint))
    assert again.changes == ()


def test_fake_b_has_no_change_feed() -> None:
    fake = FakeTrackerB()
    space = run(fake.list_spaces())[0]
    with pytest.raises(errors.Unsupported):
        run(fake.list_changes(RemoteScope(space.id, ("ChangeRequest",)), None))


@pytest.mark.parametrize("make", FAKES)
def test_faults_before_and_after_the_write(make: Callable[[], FakeTracker]) -> None:  # T21, T14
    fake = make()
    fake.faults.inject("create_task", errors.TemporarilyUnavailable("503", applied=False))
    with pytest.raises(errors.TemporarilyUnavailable):
        run(fake.create_task(_create_command(fake), None))
    assert fake.task_count() == 0
    fake.faults.inject("create_task", errors.RemoteCreateUncertain("timeout"), after_write=True)
    with pytest.raises(errors.RemoteCreateUncertain):
        run(fake.create_task(_create_command(fake), None))
    assert fake.task_count() == 1  # the write happened, the answer was lost
    for error in (errors.AuthDenied(), errors.PermissionDenied(), errors.RateLimited(retry_after=7)):
        fake.faults.inject("get_task", error)
        with pytest.raises(type(error)):
            run(fake.get_task("x"))
    assert fake.calls["create_task"] == 2


@pytest.mark.parametrize("make", FAKES)
def test_operation_key_lookup_only_when_enabled(make: Callable[[], FakeTracker]) -> None:
    fake = make()
    assert not run(fake.capabilities()).supports("find_by_operation_key")
    with pytest.raises(errors.Unsupported):
        run(fake.find_by_operation_key("k"))
    enabled = type(fake)(find_by_operation_key=True)
    created = run(enabled.create_task(_create_command(enabled), "op-1"))
    assert run(enabled.capabilities()).supports("find_by_operation_key")
    assert run(enabled.find_by_operation_key("op-1")) == created
    assert run(enabled.find_by_operation_key("op-2")) is None


@pytest.mark.parametrize("make", FAKES)
def test_a_schema_bump_changes_the_fingerprints(make: Callable[[], FakeTracker]) -> None:  # T19 at the port
    fake = make()
    space = run(fake.list_spaces())[0]
    unit = run(fake.list_unit_types(space.id))[0]
    before = run(fake.schema(space.id, unit.id)).fingerprint
    fake.bump_schema()
    after = run(fake.schema(space.id, unit.id))
    assert after.fingerprint != before and any(
        f.required_on_create for f in after.fields if f.name == "risk_class"
    )


@pytest.mark.parametrize("make", FAKES)
def test_state_survives_a_restart_when_persisted(make: Callable[[], FakeTracker], tmp_path: Any) -> None:
    path = tmp_path / "fake.json"
    fake = type(make())(state_path=path)
    created = run(fake.create_task(_create_command(fake), None))
    again = type(make())(state_path=path)
    assert run(again.get_task(created.remote_task_id)) == created
