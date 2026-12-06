"""M12-G1 freshness (docs/DOCUMENT_FRESHNESS.md): one evaluation of a document's human review cycle. The policy
`freshness_policy/1` maps the MANUAL importance level to a review interval and applies it to `reviewed_at` — the
documented human review date — never to the commit time. The legacy `review_state` is a projection of the same
evaluation, so there are never two diverging «overdue» rules."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from app.domain.freshness import (
    DEFAULT_POLICY,
    FRESHNESS_POLICY_VERSION,
    FreshnessPolicy,
    evaluate_freshness,
    legacy_policy,
    parse_policy_days,
    policy_for,
    review_state_of,
    utc_today,
)
from app.domain.schema import parse_document

from .conftest import PROJECT_ROOT

TODAY = date(2026, 12, 4)
M12_DIR = PROJECT_ROOT / "fixtures" / "m12_governance"


def _eval(
    *,
    status: str = "approved",
    importance: str | None = "t2",
    reviewed_at: date | None = date(2026, 10, 1),
    owner_missing: bool = False,
    index_stale: bool = False,
    today: date = TODAY,
    policy: FreshnessPolicy = DEFAULT_POLICY,
):  # type: ignore[no-untyped-def]
    return evaluate_freshness(
        status=status,
        importance=importance,  # type: ignore[arg-type]
        reviewed_at=reviewed_at,
        owner_missing=owner_missing,
        revision="rev-1",
        index_stale=index_stale,
        today=today,
        policy=policy,
    )


def test_the_default_policy_is_the_proposed_intervals() -> None:
    assert DEFAULT_POLICY.version == FRESHNESS_POLICY_VERSION == "freshness_policy/1"
    assert dict(DEFAULT_POLICY.days) == {"t1": 90, "t2": 180, "t3": 365, "t4": 730}
    assert DEFAULT_POLICY.general_limit_days == 180


def test_t1_overdue_from_reviewed_at_and_the_policy_only() -> None:
    f = _eval(importance="t1", reviewed_at=date(2026, 3, 1))
    assert f.state == "overdue_for_review"
    assert f.reasons == ["review_deadline_passed"]
    assert f.next_review_at == date(2026, 5, 30)
    assert f.interval_days == 90 and f.deadline_basis == "importance"
    assert f.needs_review is True
    assert f.policy_version == "freshness_policy/1" and f.source_revision == "rev-1"
    assert f.evaluated_on == TODAY


@pytest.mark.parametrize(("level", "days"), [("t1", 90), ("t2", 180), ("t3", 365), ("t4", 730)])
def test_the_due_day_itself_is_still_current_and_the_next_day_is_overdue(level: str, days: int) -> None:
    reviewed = date(2024, 12, 4)
    due = reviewed + timedelta(days=days)
    on_due = _eval(importance=level, reviewed_at=reviewed, today=due)
    after = _eval(importance=level, reviewed_at=reviewed, today=due + timedelta(days=1))
    assert (on_due.state, on_due.next_review_at, on_due.needs_review) == ("current", due, False)
    assert (after.state, after.reasons) == ("overdue_for_review", ["review_deadline_passed"])


def test_t4_long_interval() -> None:
    f = _eval(importance="t4", reviewed_at=date(2025, 1, 10))
    assert (f.state, f.next_review_at) == ("current", date(2027, 1, 10))


def test_never_reviewed_is_not_up_to_date_and_owner_missing_is_its_own_reason() -> None:
    f = _eval(importance="t4", reviewed_at=None, owner_missing=True)
    assert f.state == "never_reviewed"
    assert f.reasons == ["review_date_missing", "owner_missing"]
    assert f.next_review_at is None and f.needs_review is True


def test_missing_importance_needs_classification_without_an_invented_deadline() -> None:
    f = _eval(importance=None, reviewed_at=date(2026, 11, 1))
    assert f.state == "needs_classification"
    assert f.reasons == ["importance_missing"]
    assert f.next_review_at is None and f.interval_days is None and f.deadline_basis is None
    # a missing level is a reason of its own, not «Требует проверки»: the document was reviewed a month ago
    assert f.needs_review is False


def test_an_unclassified_review_older_than_the_general_limit_says_so_without_a_level_deadline() -> None:
    f = _eval(importance=None, reviewed_at=date(2026, 1, 1))
    assert f.state == "needs_classification"
    assert f.reasons == ["importance_missing", "review_older_than_general_limit"]
    assert f.next_review_at is None and f.needs_review is True


def test_deprecated_is_the_lifecycle_not_overdue() -> None:
    f = _eval(status="deprecated", importance="t3", reviewed_at=date(2025, 1, 20))
    assert f.state == "deprecated_document"
    assert f.reasons == ["status_deprecated"]
    assert f.next_review_at is None and f.needs_review is False


def test_a_draft_is_outside_the_review_cycle() -> None:
    f = _eval(status="draft", importance=None, reviewed_at=None, owner_missing=True)
    assert (f.state, f.reasons, f.needs_review) == ("not_applicable", [], False)


def test_in_review_without_a_review_date_is_never_reviewed() -> None:
    assert _eval(status="in_review", reviewed_at=None).state == "never_reviewed"


def test_a_future_review_date_is_a_warning_not_reviewed_today() -> None:
    f = _eval(importance="t1", reviewed_at=date(2026, 12, 10))
    assert f.state == "review_date_invalid"
    assert f.reasons == ["review_date_future"]
    assert f.next_review_at is None and f.needs_review is True


def test_a_stale_index_shows_uncertainty_and_keeps_the_underlying_reasons() -> None:
    f = _eval(importance="t1", reviewed_at=date(2026, 3, 1), index_stale=True)
    assert f.state == "source_stale"
    assert f.reasons == ["source_stale", "review_deadline_passed"]
    assert f.needs_review is True


def test_owner_missing_alone_is_a_reason_but_not_a_review_need() -> None:
    f = _eval(importance="t2", reviewed_at=date(2026, 10, 1), owner_missing=True)
    assert (f.state, f.reasons, f.needs_review) == ("current", ["owner_missing"], False)


def test_a_stale_index_alone_is_uncertainty_not_a_review_need() -> None:
    f = _eval(importance="t2", reviewed_at=date(2026, 10, 1), index_stale=True)
    assert (f.state, f.reasons, f.needs_review) == ("source_stale", ["source_stale"], False)


@pytest.mark.parametrize(
    ("status", "importance", "reviewed_at"),
    [
        ("approved", "t1", date(2026, 3, 1)),
        ("approved", "t4", date(2025, 3, 1)),
        ("approved", None, date(2026, 1, 1)),
        ("approved", None, date(2026, 11, 1)),
        ("approved", "t2", None),
        ("in_review", None, None),
        ("approved", "t1", date(2026, 12, 10)),
        ("draft", None, None),
    ],
)
def test_needs_review_is_the_legacy_review_flag_inside_the_review_cycle(
    status: str, importance: str | None, reviewed_at: date | None
) -> None:
    f = _eval(status=status, importance=importance, reviewed_at=reviewed_at)
    legacy = review_state_of(
        status=status,
        importance=importance,  # type: ignore[arg-type]
        reviewed_at=reviewed_at,
        today=TODAY,
        policy=DEFAULT_POLICY,
    )
    assert f.needs_review == (legacy in {"stale", "never_reviewed"})


# --- the legacy review_state is a projection of the same evaluation ------------------------------------------------


@pytest.mark.parametrize(
    ("status", "importance", "reviewed_at", "expected"),
    [
        ("approved", "t1", date(2026, 3, 1), "stale"),
        ("approved", "t4", date(2025, 3, 1), "ok"),  # 730 days: still inside the T4 interval
        ("approved", None, date(2026, 1, 1), "stale"),  # unclassified: the general limit, as before M12
        ("approved", None, date(2026, 11, 1), "ok"),
        ("approved", "t2", None, "never_reviewed"),
        ("in_review", None, None, "never_reviewed"),
        ("draft", None, None, "not_required"),
        ("deprecated", None, None, "not_required"),
        ("deprecated", "t3", date(2025, 1, 20), "stale"),  # the stated review is old, whatever the lifecycle
        ("approved", "t1", date(2026, 12, 10), "stale"),  # a future date is never «ok»
    ],
)
def test_review_state_is_the_projection_of_the_evaluation(
    status: str, importance: str | None, reviewed_at: date | None, expected: str
) -> None:
    assert (
        review_state_of(
            status=status,
            importance=importance,  # type: ignore[arg-type]
            reviewed_at=reviewed_at,
            today=TODAY,
            policy=DEFAULT_POLICY,
        )
        == expected
    )


def test_the_legacy_policy_is_the_pre_m12_rule_for_every_level() -> None:
    policy = legacy_policy(180)
    assert dict(policy.days) == {}
    reviewed = TODAY - timedelta(days=100)  # T1 would be overdue under freshness_policy/1
    assert (
        review_state_of(status="approved", importance="t1", reviewed_at=reviewed, today=TODAY, policy=policy)
        == "ok"
    )
    assert (
        review_state_of(
            status="approved",
            importance="t1",
            reviewed_at=TODAY - timedelta(days=181),
            today=TODAY,
            policy=policy,
        )
        == "stale"
    )


@pytest.mark.parametrize("status", ["approved", "in_review", "draft", "deprecated"])
def test_the_legacy_policy_keeps_a_future_review_date_ok_as_before_m12(status: str) -> None:
    # pre-M12: `today - reviewed_at > REVIEW_STALE_DAYS` is false for a date in the future, so the state was «ok»
    future = TODAY + timedelta(days=6)
    assert (
        review_state_of(
            status=status, importance="t1", reviewed_at=future, today=TODAY, policy=legacy_policy(180)
        )
        == "ok"
    )


@pytest.mark.parametrize("status", ["draft", "deprecated"])
def test_outside_the_review_cycle_the_legacy_review_state_keeps_the_pre_m12_rule(status: str) -> None:
    # `freshness` says not_applicable / deprecated_document; the legacy field must not turn them amber either
    assert (
        review_state_of(
            status=status,
            importance="t1",
            reviewed_at=TODAY + timedelta(days=6),
            today=TODAY,
            policy=DEFAULT_POLICY,
        )
        == "ok"
    )
    # a T1 interval (90) does not apply outside the cycle: 100 days is inside the general 180 as before M12
    assert (
        review_state_of(
            status=status,
            importance="t1",
            reviewed_at=TODAY - timedelta(days=100),
            today=TODAY,
            policy=DEFAULT_POLICY,
        )
        == "ok"
    )
    assert (
        review_state_of(
            status=status,
            importance="t1",
            reviewed_at=TODAY - timedelta(days=181),
            today=TODAY,
            policy=DEFAULT_POLICY,
        )
        == "stale"
    )


def test_the_policy_version_identifies_its_intervals() -> None:
    default = policy_for(parse_policy_days("t1=90,t2=180,t3=365,t4=730"), 180)
    assert default.version == "freshness_policy/1"  # the proposed intervals keep the published name
    shorter = policy_for(parse_policy_days("t1=30,t2=180,t3=365,t4=730"), 180)
    general = policy_for(parse_policy_days("t1=90,t2=180,t3=365,t4=730"), 90)
    assert len({default.version, shorter.version, general.version}) == 3
    assert all(
        v.startswith("freshness_policy/1+") and len(v) <= 64 for v in (shorter.version, general.version)
    )
    # the same intervals always give the same version (a restart does not invalidate open dialogs)
    assert policy_for(parse_policy_days("t4=730,t3=365,t2=180,t1=30"), 180).version == shorter.version


# --- policy configuration and the calendar ---------------------------------------------------------------------------


def test_policy_days_parse_from_the_setting() -> None:
    assert parse_policy_days("t1=30, t2=60,t3=90,t4=120") == {"t1": 30, "t2": 60, "t3": 90, "t4": 120}


@pytest.mark.parametrize(
    "raw", ["", "t1=90", "t1=90,t2=180,t3=365,t5=730", "t1=0,t2=1,t3=1,t4=1", "t1=x,t2=1,t3=1,t4=1"]
)
def test_an_incomplete_or_invalid_policy_is_refused(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_policy_days(raw)


def test_today_is_the_utc_calendar_day_whatever_the_local_zone() -> None:
    late_evening_west = datetime(2026, 12, 4, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    early_morning_east = datetime(2026, 12, 5, 2, 30, tzinfo=timezone(timedelta(hours=+3)))
    assert utc_today(late_evening_west) == date(2026, 12, 5)
    assert utc_today(early_morning_east) == date(2026, 12, 4)
    assert utc_today(datetime(2026, 12, 4, 0, 0, tzinfo=UTC)) == date(2026, 12, 4)


# --- the pack's contract example ---------------------------------------------------------------------------------------


def test_the_pack_example_matches_for_its_four_documents() -> None:
    expected = json.loads((M12_DIR / "api" / "freshness_expected.json").read_text(encoding="utf-8"))
    assert expected["policy_version"] == DEFAULT_POLICY.version
    assert expected["policy_days"] == dict(DEFAULT_POLICY.days)
    today = date.fromisoformat(expected["evaluated_on"])
    for item in expected["items"]:
        meta = parse_document(
            (M12_DIR / "docs" / f"{item['document_id']}.md").read_text(encoding="utf-8")
        ).metadata
        f = evaluate_freshness(
            status=meta["status"],
            importance=meta["importance"],
            reviewed_at=meta["reviewed_at"],
            owner_missing=meta["owner"] == "unassigned",
            revision="r",
            index_stale=False,
            today=today,
            policy=DEFAULT_POLICY,
        )
        got = {
            "state": f.state,
            "reasons": f.reasons,
            "next_review_at": f.next_review_at.isoformat() if f.next_review_at else None,
        }
        assert got == {k: item[k] for k in ("state", "reasons", "next_review_at")}, item["document_id"]
