"""Synthetic mapping profiles for the two test trackers (FAKE_ONLY). SKH-side configuration examples for tests and
the local demo — NOT recommendations of real SberTrack names, statuses or values. Remote defaults are marked as
approved by the synthetic owner, since in M11-A only the synthetic trackers exist."""

from __future__ import annotations

from skh_tracker_sync.profile import ApprovedDefault, FieldPolicy, FieldRule, MappingProfile

_APPROVED = {"approved_by": "synthetic-owner", "approved_at": "2026-11-30T00:00:00+00:00"}
BI = FieldPolicy.bidirectional

FAKE_A_PROFILE = MappingProfile(
    adapter_kind="FAKE_ONLY",
    unit_type_id="Task",
    fields={
        "title": FieldRule(policy=BI, remote="name"),
        "description": FieldRule(policy=BI, remote="details", format="plain_text"),
        "status": FieldRule(
            policy=BI,
            from_remote={
                "QUEUED": "todo",
                "BACKLOG": "todo",
                "ACTIVE": "in_progress",
                "QA": "review",
                "CLOSED": "done",
            },
            to_remote={"todo": "QUEUED", "in_progress": "ACTIVE", "review": "QA", "done": "CLOSED"},
        ),
        "priority": FieldRule(
            policy=BI,
            remote="priority",
            from_remote={"TRIVIAL": "low", "L": "low", "M": "medium", "H": "high", "BLOCKER": "critical"},
            to_remote={"low": "L", "medium": "M", "high": "H", "critical": "BLOCKER"},
        ),
        "due_date": FieldRule(policy=BI, remote="deadline"),
    },
)

FAKE_B_PROFILE = MappingProfile(
    adapter_kind="FAKE_ONLY",
    unit_type_id="ChangeRequest",
    fields={
        "title": FieldRule(policy=BI, remote="summary"),
        "description": FieldRule(policy=BI, remote="details", format="rich_text_subset_v1"),
        "status": FieldRule(
            policy=BI,
            from_remote={
                "CREATED": "todo",
                "EXECUTING": "in_progress",
                "ACCEPTANCE": "review",
                "FINISHED": "done",
            },
            to_remote={
                "todo": "CREATED",
                "in_progress": "EXECUTING",
                "review": "ACCEPTANCE",
                "done": "FINISHED",
            },
        ),
        "priority": FieldRule(
            policy=BI,
            remote="priority",
            from_remote={"L": "low", "M": "medium", "H": "high", "BLOCKER": "critical"},
            to_remote={"low": "L", "medium": "M", "high": "H", "critical": "BLOCKER"},
        ),
        "due_date": FieldRule(policy=BI, remote="deadline", datetime_policy="project_local_date"),
        "plan": FieldRule(
            policy=FieldPolicy.remote_to_skh, remote="planned_start", remote_finish="planned_finish"
        ),
        "assignee": FieldRule(policy=BI, remote="assignee", identity_map={"usr-41a": "demo-analyst-1"}),
    },
    remote_defaults={
        "unitType": ApprovedDefault(value="ChangeRequest", **_APPROVED),
        "service_component": ApprovedDefault(value="DEMO-COMPONENT", **_APPROVED),
    },
)

FAKE_PROFILES: dict[str, MappingProfile] = {"fake_a": FAKE_A_PROFILE, "fake_b": FAKE_B_PROFILE}
