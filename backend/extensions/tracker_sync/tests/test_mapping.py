"""M11 MappingEngine: pure functions only (no I/O, no fake trackers). T03, T04, T06, T08–T11 at the mapping level."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from skh_tracker_sync import mapping as m
from skh_tracker_sync.models import (
    RemoteField,
    RemoteSchema,
    RemoteTaskSnapshot,
    WorkflowAction,
    WorkflowDescriptor,
)
from skh_tracker_sync.profile import (
    SYNC_FIELDS,
    ApprovedDefault,
    FieldPolicy,
    FieldRule,
    MappingProfile,
    validate_profile,
)

TZ = "Europe/Moscow"
OK = ApprovedDefault(value="DEMO-COMPONENT", approved_by="owner", approved_at="2026-11-30T00:00:00+00:00")

SCHEMA_A = RemoteSchema(
    space_id="S1",
    unit_type_id="Task",
    version="1",
    fields=(
        RemoteField("name", "string", required_on_create=True, max_length=180),
        RemoteField("details", "plain_text"),
        RemoteField("priority", "enum", values=("TRIVIAL", "L", "M", "H", "BLOCKER")),
        RemoteField("deadline", "date"),
        RemoteField("owner", "user"),
    ),
)
WORKFLOW_A = WorkflowDescriptor(
    space_id="S1",
    unit_type_id="Task",
    version="1",
    states=("QUEUED", "BACKLOG", "ACTIVE", "QA", "CLOSED"),
    initial="QUEUED",
    actions=tuple(
        WorkflowAction(f"set:{t}", s, t)
        for s in ("QUEUED", "BACKLOG", "ACTIVE", "QA", "CLOSED")
        for t in ("QUEUED", "BACKLOG", "ACTIVE", "QA", "CLOSED")
        if s != t
    ),
)
PROFILE_A = MappingProfile(
    adapter_kind="FAKE_ONLY",
    unit_type_id="Task",
    fields={
        "title": FieldRule(policy=FieldPolicy.bidirectional, remote="name"),
        "description": FieldRule(policy=FieldPolicy.bidirectional, remote="details", format="plain_text"),
        "status": FieldRule(
            policy=FieldPolicy.bidirectional,
            from_remote={
                "QUEUED": "todo",
                "BACKLOG": "todo",
                "ACTIVE": "in_progress",
                "QA": "review",
                "CLOSED": "done",
            },
            to_remote={"in_progress": "ACTIVE", "review": "QA", "done": "CLOSED"},
        ),
        "priority": FieldRule(
            policy=FieldPolicy.bidirectional,
            remote="priority",
            from_remote={"TRIVIAL": "low", "L": "low", "M": "medium", "H": "high", "BLOCKER": "critical"},
            to_remote={"low": "L", "medium": "M", "high": "H", "critical": "BLOCKER"},
        ),
        "due_date": FieldRule(policy=FieldPolicy.bidirectional, remote="deadline"),
        "assignee": FieldRule(
            policy=FieldPolicy.bidirectional, remote="owner", identity_map={"u.alpha.anna": "demo-analyst"}
        ),
    },
)

SCHEMA_B = RemoteSchema(
    space_id="S2",
    unit_type_id="ChangeRequest",
    version="7",
    fields=(
        RemoteField("summary", "string", required_on_create=True, max_length=110),
        RemoteField("details", "rich_text"),
        RemoteField("unitType", "enum", required_on_create=True, values=("ChangeRequest",)),
        RemoteField(
            "service_component", "enum", required_on_create=True, values=("DEMO-COMPONENT", "DEMO-BACKEND")
        ),
        RemoteField("deadline", "datetime"),
        RemoteField("planned_start", "date"),
        RemoteField("planned_finish", "date"),
        RemoteField("resolution_code", "enum", values=("ACCEPTED", "REJECTED")),
        RemoteField("decomposition_parent", "opaque"),
    ),
)
WORKFLOW_B = WorkflowDescriptor(
    space_id="S2",
    unit_type_id="ChangeRequest",
    version="7",
    states=("CREATED", "EXECUTING", "ACCEPTANCE", "FINISHED", "CANCELLED"),
    initial="CREATED",
    actions=(
        WorkflowAction("start_work", "CREATED", "EXECUTING"),
        WorkflowAction("send_to_acceptance", "EXECUTING", "ACCEPTANCE"),
        WorkflowAction("approve", "ACCEPTANCE", "FINISHED", required_fields=("resolution_code",)),
        WorkflowAction("return_to_work", "ACCEPTANCE", "EXECUTING"),
    ),
)
STATUS_B = FieldRule(
    policy=FieldPolicy.bidirectional,
    from_remote={"CREATED": "todo", "EXECUTING": "in_progress", "ACCEPTANCE": "review", "FINISHED": "done"},
    to_remote={"todo": "CREATED", "in_progress": "EXECUTING", "review": "ACCEPTANCE", "done": "FINISHED"},
)


def profile_b(**overrides: object) -> MappingProfile:
    data: dict[str, object] = {
        "adapter_kind": "FAKE_ONLY",
        "unit_type_id": "ChangeRequest",
        "fields": {
            "title": FieldRule(policy=FieldPolicy.bidirectional, remote="summary"),
            "description": FieldRule(
                policy=FieldPolicy.bidirectional, remote="details", format="rich_text_subset_v1"
            ),
            "status": STATUS_B,
            "due_date": FieldRule(
                policy=FieldPolicy.bidirectional, remote="deadline", datetime_policy="project_local_date"
            ),
            "plan": FieldRule(
                policy=FieldPolicy.remote_to_skh, remote="planned_start", remote_finish="planned_finish"
            ),
        },
        "remote_defaults": {
            "unitType": ApprovedDefault(value="ChangeRequest", approved_by="owner", approved_at="2026-11-30"),
            "service_component": OK,
        },
    }
    data.update(overrides)
    return MappingProfile.model_validate(data)


def others(*keep: str) -> list[str]:
    """Fields outside a scenario are held, so a test looks only at the fields it is about."""
    return [name for name in SYNC_FIELDS if name not in keep]


def task(**fields: object) -> dict[str, object]:
    row: dict[str, object] = {
        "title": "Синтетическая задача",
        "description": "Без банковских данных",
        "status": "todo",
        "priority": "medium",
        "due_date": None,
        "assignee_id": None,
        "start_date": None,
        "end_exclusive": None,
        "archived_at": None,
    }
    row.update(fields)
    return row


def snap(state: str, unit: str = "Task", **fields: object) -> RemoteTaskSnapshot:
    return RemoteTaskSnapshot(
        remote_task_id="r-1",
        remote_code="X-1",
        space_id="S1" if unit == "Task" else "S2",
        unit_type_id=unit,
        state=state,
        revision="1",
        updated_at=None,
        fields=dict(fields),
    )


# --- profile validation --------------------------------------------------------------------------------------------
def test_profile_report_names_many_to_one_and_ambiguous_reverse_without_blocking() -> None:  # T08
    report = validate_profile(PROFILE_A, SCHEMA_A, WORKFLOW_A)
    assert report.ok, report.errors
    assert any("status" in item and "BACKLOG" in item and "QUEUED" in item for item in report.lossiness)
    assert any("priority" in item and "TRIVIAL" in item for item in report.lossiness)
    assert any("todo" in w for w in report.warnings)  # no explicit remote target for todo


def test_required_on_create_must_be_covered_and_defaults_only_for_required_fields() -> None:  # T03
    missing = profile_b(remote_defaults={"unitType": OK.model_copy(update={"value": "ChangeRequest"})})
    report = validate_profile(missing, SCHEMA_B, WORKFLOW_B)
    assert not report.ok and any("service_component" in e for e in report.errors)
    extra = profile_b(remote_defaults={**profile_b().remote_defaults, "resolution_code": OK})
    assert any("resolution_code" in e for e in validate_profile(extra, SCHEMA_B, WORKFLOW_B).errors)
    assert validate_profile(profile_b(), SCHEMA_B, WORKFLOW_B).ok


def test_a_datetime_deadline_needs_an_explicit_date_policy() -> None:  # T10
    rules = dict(profile_b().fields)
    rules["due_date"] = FieldRule(policy=FieldPolicy.bidirectional, remote="deadline")
    report = validate_profile(profile_b(fields=rules), SCHEMA_B, WORKFLOW_B)
    assert any("deadline" in e and "datetime" in e for e in report.errors)


def test_a_profile_cannot_map_hierarchy_or_unknown_fields() -> None:  # T11
    with pytest.raises(ValidationError):
        profile_b(
            fields={
                "parent_task_id": FieldRule(policy=FieldPolicy.bidirectional, remote="decomposition_parent")
            }
        )


# --- outbound ------------------------------------------------------------------------------------------------------
def test_create_is_blocked_until_every_required_field_has_a_value() -> None:  # T03
    missing = profile_b(remote_defaults={"unitType": OK.model_copy(update={"value": "ChangeRequest"})})
    plan = m.plan_create(task(), missing, SCHEMA_B, WORKFLOW_B, TZ)
    assert plan.blocked and {i.code for i in plan.issues} == {"required_missing"}
    ok = m.plan_create(task(), profile_b(), SCHEMA_B, WORKFLOW_B, TZ)
    assert not ok.blocked
    assert ok.fields["service_component"] == "DEMO-COMPONENT" and ok.fields["unitType"] == "ChangeRequest"
    assert ok.fields["summary"] == "Синтетическая задача"
    assert "planned_start" not in ok.fields  # plan is remote_to_skh: never sent


def test_a_title_over_the_remote_limit_blocks_and_is_never_truncated() -> None:  # T09
    plan = m.plan_create(task(title="Я" * 111), profile_b(), SCHEMA_B, WORKFLOW_B, TZ)
    assert plan.blocked and plan.issues[0].code == "title_too_long" and plan.issues[0].field == "title"
    assert plan.fields == {}


def test_markdown_that_the_remote_format_cannot_hold_needs_a_decision() -> None:  # T09
    table = "| a | b |\n|---|---|\n| 1 | 2 |"
    plan = m.plan_create(task(description=table), profile_b(), SCHEMA_B, WORKFLOW_B, TZ)
    assert plan.blocked and plan.issues[0].code == "loss_requires_decision"
    rich = "Первый абзац с **важным** словом.\n\n- пункт один\n- пункт два"
    html = m.plan_create(task(description=rich), profile_b(), SCHEMA_B, WORKFLOW_B, TZ).fields["details"]
    assert (
        html
        == "<p>Первый абзац с <strong>важным</strong> словом.</p><ul><li>пункт один</li><li>пункт два</li></ul>"
    )
    back = m.project_inbound(snap("CREATED", "ChangeRequest", summary="t", details=html), profile_b(), TZ)
    assert back.values["description"] == rich and not back.issues


def test_plain_text_target_refuses_markdown_markup() -> None:  # T09
    plan = m.plan_create(task(description="**жирный**"), PROFILE_A, SCHEMA_A, WORKFLOW_A, TZ)
    assert plan.blocked and plan.issues[0].code == "loss_requires_decision"


def test_many_to_one_status_reverse_is_a_noop_inside_the_preimage_and_ambiguous_outside() -> None:  # T08
    lc_local = {"status": "in_progress"}
    lc_remote = {"status": "ACTIVE"}
    inside = m.plan_update(
        task(status="todo"),
        lc_local,
        {"status": "BACKLOG"},
        snap("BACKLOG"),
        PROFILE_A,
        SCHEMA_A,
        WORKFLOW_A,
        TZ,
    )
    assert inside.target_state is None and not inside.issues
    outside = m.plan_update(
        task(status="todo"), lc_local, lc_remote, snap("ACTIVE"), PROFILE_A, SCHEMA_A, WORKFLOW_A, TZ
    )
    assert outside.target_state is None
    assert [(i.code, i.field) for i in outside.issues] == [("ambiguous_mapping", "status")]


def test_no_direct_transition_is_workflow_blocked_with_a_route_and_no_chain() -> None:  # T06
    assert m.plan_transition(WORKFLOW_B, "CREATED", "FINISHED") is None
    assert m.transition_route(WORKFLOW_B, "CREATED", "FINISHED") == [
        "start_work",
        "send_to_acceptance",
        "approve",
    ]
    plan = m.plan_update(
        task(status="done"),
        {"status": "todo"},
        {"status": "CREATED"},
        snap("CREATED", "ChangeRequest"),
        profile_b(),
        SCHEMA_B,
        WORKFLOW_B,
        TZ,
    )
    assert plan.action is None
    issue = next(i for i in plan.issues if i.code == "workflow_blocked")
    assert issue.detail["route"] == ["start_work", "send_to_acceptance", "approve"]


def test_a_transition_with_required_fields_uses_only_approved_defaults() -> None:  # T06/T07
    accept = m.plan_update(
        task(status="done"),
        {"status": "review"},
        {"status": "ACCEPTANCE"},
        snap("ACCEPTANCE", "ChangeRequest"),
        profile_b(),
        SCHEMA_B,
        WORKFLOW_B,
        TZ,
    )
    assert accept.action is None
    assert next(i for i in accept.issues if i.code == "workflow_blocked").detail["missing_fields"] == [
        "resolution_code"
    ]
    approved = profile_b(
        transition_defaults={"approve": {"resolution_code": OK.model_copy(update={"value": "ACCEPTED"})}}
    )
    plan = m.plan_update(
        task(status="done"),
        {"status": "review"},
        {"status": "ACCEPTANCE"},
        snap("ACCEPTANCE", "ChangeRequest"),
        approved,
        SCHEMA_B,
        WORKFLOW_B,
        TZ,
    )
    assert plan.action is not None and plan.action.code == "approve"
    assert plan.action_arguments == {"resolution_code": "ACCEPTED"}


def test_same_field_changed_on_both_sides_is_a_conflict_with_all_three_values() -> None:  # T12
    plan = m.plan_update(
        task(title="B"),
        {"title": "A"},
        {"title": "A"},
        snap("ACTIVE", name="C"),
        PROFILE_A,
        SCHEMA_A,
        WORKFLOW_A,
        TZ,
        held=others("title"),
    )
    assert plan.patch == {}
    [conflict] = plan.conflicts
    assert (conflict.field, conflict.last_common, conflict.local, conflict.remote) == ("title", "A", "B", "C")


def test_both_sides_reaching_the_same_value_converge_without_a_conflict() -> None:
    plan = m.plan_update(
        task(title="B"),
        {"title": "A"},
        {"title": "A"},
        snap("ACTIVE", name="B"),
        PROFILE_A,
        SCHEMA_A,
        WORKFLOW_A,
        TZ,
        held=others("title"),
    )
    assert plan.conflicts == [] and plan.patch == {} and plan.converged == ["title"]


def test_different_fields_merge_local_out_remote_in() -> None:  # T13
    plan = m.plan_update(
        task(priority="high"),
        {"priority": "medium", "due_date": None},
        {"priority": "M", "due_date": None},
        snap("ACTIVE", priority="M", deadline="2027-01-20"),
        PROFILE_A,
        SCHEMA_A,
        WORKFLOW_A,
        TZ,
        held=others("priority", "due_date"),
    )
    assert plan.patch == {"priority": "H"} and plan.remote_changed == ["due_date"] and not plan.conflicts


# --- inbound -------------------------------------------------------------------------------------------------------
def test_unknown_state_enum_and_user_are_issues_never_a_guess() -> None:  # T04
    result = m.project_inbound(snap("CANCELLED", "ChangeRequest", summary="t"), profile_b(), TZ)
    assert ("unknown_value", "status") in {(i.code, i.field) for i in result.issues}
    assert "status" not in result.values
    a = m.project_inbound(snap("ACTIVE", name="t", priority="URGENT", owner="u.alpha.zoe"), PROFILE_A, TZ)
    assert {("unknown_value", "priority"), ("unknown_user", "assignee")} <= {
        (i.code, i.field) for i in a.issues
    }
    known = m.project_inbound(snap("ACTIVE", name="t", owner="u.alpha.anna"), PROFILE_A, TZ)
    assert known.values["assignee"] == "demo-analyst" and known.values["status"] == "in_progress"


def test_a_remote_title_longer_than_skh_allows_is_staged() -> None:
    result = m.project_inbound(snap("ACTIVE", name="Я" * 201), PROFILE_A, TZ)
    assert ("title_too_long", "title") in {(i.code, i.field) for i in result.issues}


def test_deadline_datetime_maps_to_the_project_local_date_without_a_shift() -> None:  # T10
    end_of_day = m.project_inbound(
        snap("CREATED", "ChangeRequest", summary="t", deadline="2027-02-04T23:59:59+03:00"), profile_b(), TZ
    )
    assert end_of_day.values["due_date"] == "2027-02-04"
    utc_late = m.project_inbound(
        snap("CREATED", "ChangeRequest", summary="t", deadline="2027-02-04T22:30:00+00:00"), profile_b(), TZ
    )
    assert utc_late.values["due_date"] == "2027-02-05"  # 01:30 on the 5th in Moscow: the real local date
    out = m.plan_create(task(due_date="2027-02-04"), profile_b(), SCHEMA_B, WORKFLOW_B, TZ)
    assert out.fields["deadline"] == "2027-02-04T23:59:59+03:00"


def test_inclusive_remote_finish_becomes_the_exclusive_end_and_back() -> None:  # T10
    week = m.project_inbound(
        snap(
            "CREATED", "ChangeRequest", summary="t", planned_start="2027-02-01", planned_finish="2027-02-05"
        ),
        profile_b(),
        TZ,
    )
    assert (
        week.values["plan"] == ["2027-02-01", "2027-02-06"] and week.values["due_date"] is None
    )  # plan ≠ deadline
    weekend = m.project_inbound(
        snap(
            "CREATED", "ChangeRequest", summary="t", planned_start="2027-02-01", planned_finish="2027-02-06"
        ),
        profile_b(),
        TZ,
    )
    assert ("plan_not_on_workdays", "plan") in {(i.code, i.field) for i in weekend.issues}
    assert m.remote_plan(["2027-02-01", "2027-02-06"]) == ("2027-02-01", "2027-02-05")


def test_remote_decomposition_never_reaches_a_local_field() -> None:  # T11
    result = m.project_inbound(
        snap("CREATED", "ChangeRequest", summary="t", decomposition_parent="unit-1"), profile_b(), TZ
    )
    assert set(result.values) <= {"title", "description", "status", "due_date", "plan"}


def test_diff3_classifies_each_field() -> None:
    changes = m.diff3(
        {"a": 1, "b": 1, "c": 1, "d": 1},
        {"a": "x", "b": "x", "c": "x", "d": "x"},
        {"a": 1, "b": 2, "c": 1, "d": 2},
        {"a": "x", "b": "x", "c": "y", "d": "y"},
        ["a", "b", "c", "d", "e"],
    )
    assert changes == {"a": "unchanged", "b": "local", "c": "remote", "d": "both", "e": "both"}
