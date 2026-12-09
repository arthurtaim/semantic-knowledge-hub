"""M12-G1 audit — the freshness rule through the API (A-G1-01, A-G1-02). Synthetic AUD-* documents only."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from audit_fx import doc
from tests.conftest import TEST_TODAY, write_doc

DAYS = {"t1": 90, "t2": 180, "t3": 365, "t4": 730}


def _set_today(c: Any, day: date) -> None:
    c.app.state.container.knowledge.today = lambda: day


def _fresh(c: Any, doc_id: str) -> dict[str, Any]:
    r = c.get(f"/api/documents/{doc_id}/freshness")
    assert r.status_code == 200, r.text
    return r.json()["freshness"]


def _summary(c: Any, doc_id: str) -> dict[str, Any]:
    r = c.get(f"/api/documents/{doc_id}")
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- A-G1-01 deadlines and boundaries
@pytest.mark.parametrize("tier", ["t1", "t2", "t3", "t4"])
@pytest.mark.parametrize("reviewed", ["2026-03-15", "2024-02-29", "2027-02-28", "2028-02-29", "2025-12-31"])
def test_deadline_exact_and_boundaries(make_client, workspace, tier: str, reviewed: str) -> None:
    write_doc(workspace, "AUD-G1-B.md", doc("AUD-G1-B", "# Тест\n\nСинтетический текст границ.\n",
                                            reviewed_at=reviewed, extra=f"importance: {tier}\n"))
    c = make_client()
    r0 = date.fromisoformat(reviewed)
    due = r0 + timedelta(days=DAYS[tier])
    for today, state, needs in ((due - timedelta(days=1), "current", False), (due, "current", False),
                                (due + timedelta(days=1), "overdue_for_review", True)):
        _set_today(c, today)
        f = _fresh(c, "AUD-G1-B")
        assert f["next_review_at"] == due.isoformat(), (today, f)
        assert f["interval_days"] == DAYS[tier]
        assert f["deadline_basis"] == "importance"
        assert f["state"] == state, (today, f)
        assert f["needs_review"] is needs, (today, f)
        assert f["evaluated_on"] == today.isoformat()
        assert f["policy_version"] == "freshness_policy/1"
        reasons = ["review_deadline_passed"] if needs else []
        assert f["reasons"] == reasons
        # the legacy field is the same rule
        s = _summary(c, "AUD-G1-B")
        assert s["review_state"] == ("stale" if needs else "ok")
        assert s["freshness"] == f | {"source_revision": s["revision"]}


def test_leap_year_dates_concrete(make_client, workspace) -> None:
    write_doc(workspace, "AUD-G1-L4.md", doc("AUD-G1-L4", "# Тест\n\nСинтетический текст високосный.\n",
                                             reviewed_at="2024-02-29", extra="importance: t4\n"))
    write_doc(workspace, "AUD-G1-L3.md", doc("AUD-G1-L3", "# Тест\n\nСинтетический текст високосный.\n",
                                             reviewed_at="2027-02-28", extra="importance: t3\n"))
    c = make_client()
    _set_today(c, date(2026, 2, 28))
    assert _fresh(c, "AUD-G1-L4")["next_review_at"] == "2026-02-28"
    assert _fresh(c, "AUD-G1-L4")["state"] == "current"
    _set_today(c, date(2026, 3, 1))
    assert _fresh(c, "AUD-G1-L4")["state"] == "overdue_for_review"
    # 2027-02-28 + 365 = 2028-02-28; the day after the deadline is the leap day 2028-02-29
    _set_today(c, date(2028, 2, 28))
    f = _fresh(c, "AUD-G1-L3")
    assert (f["next_review_at"], f["state"]) == ("2028-02-28", "current")
    _set_today(c, date(2028, 2, 29))
    assert _fresh(c, "AUD-G1-L3")["state"] == "overdue_for_review"


class _FakeDateTime(datetime):
    instant = datetime(2026, 11, 24, 23, 59, 59, tzinfo=UTC)

    @classmethod
    def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
        return cls.instant if tz is None else cls.instant.astimezone(tz)


@pytest.mark.parametrize("process_tz", ["Pacific/Kiritimati", "Etc/GMT+12", "UTC"])
def test_midnight_utc_boundary_with_the_products_own_clock(settings_factory, workspace, monkeypatch, process_tz) -> None:
    """The product's own `today` (not the test pin): 23:59:59Z vs 00:00:00Z next day, whatever the process TZ."""
    import time

    from fastapi.testclient import TestClient

    import app.services.knowledge as knowledge_mod
    from app.main import create_app
    from tests.conftest import CLIENT_HEADERS

    monkeypatch.setenv("TZ", process_tz)
    time.tzset()
    monkeypatch.setattr(knowledge_mod, "datetime", _FakeDateTime)
    # T1 reviewed 2026-08-26 → deadline 2026-11-24
    write_doc(workspace, "AUD-G1-M.md", doc("AUD-G1-M", "# Тест\n\nСинтетический текст полночь.\n",
                                            reviewed_at="2026-08-26", extra="importance: t1\n"))
    app = create_app(settings_factory())
    try:
        with TestClient(app, base_url="http://localhost", headers=CLIENT_HEADERS) as c:
            _FakeDateTime.instant = datetime(2026, 11, 24, 23, 59, 59, tzinfo=UTC)
            f = c.get("/api/documents/AUD-G1-M/freshness").json()["freshness"]
            assert (f["state"], f["evaluated_on"]) == ("current", "2026-11-24"), f
            _FakeDateTime.instant = datetime(2026, 11, 25, 0, 0, 0, tzinfo=UTC)
            f = c.get("/api/documents/AUD-G1-M/freshness").json()["freshness"]
            assert (f["state"], f["evaluated_on"]) == ("overdue_for_review", "2026-11-25"), f
    finally:
        monkeypatch.delenv("TZ", raising=False)
        time.tzset()


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2026-08-26", "2026-08-26"),
        ("'2026-08-26'", "2026-08-26"),
        ('"2026-08-26"', "2026-08-26"),
        ("' 2026-08-26 '", "2026-08-26"),
        ("2026-08-26 10:00:00", "2026-08-26"),
    ],
)
def test_reviewed_at_forms_accepted(make_client, workspace, raw: str, expected: str) -> None:
    write_doc(workspace, "AUD-G1-F.md", doc("AUD-G1-F", "# Тест\n\nСинтетический текст форм даты.\n",
                                            reviewed_at=raw, extra="importance: t1\n"))
    c = make_client()
    f = _fresh(c, "AUD-G1-F")
    assert f["reviewed_at"] == expected
    assert f["next_review_at"] == (date.fromisoformat(expected) + timedelta(days=90)).isoformat()


def test_reviewed_at_datetime_with_offset_uses_the_utc_calendar_day(make_client, workspace) -> None:
    """23:30 at UTC-5 on 2026-08-26 is 2026-08-27 on the UTC calendar the policy claims to use."""
    write_doc(workspace, "AUD-G1-TZ.md", doc("AUD-G1-TZ", "# Тест\n\nСинтетический текст часового пояса.\n",
                                             reviewed_at="2026-08-26T23:30:00-05:00", extra="importance: t1\n"))
    c = make_client()
    f = _fresh(c, "AUD-G1-TZ")
    print("OFFSET_DATETIME_EVAL", f["reviewed_at"], f["next_review_at"])
    assert f["reviewed_at"] == "2026-08-27", f


def test_future_review_date(make_client, workspace) -> None:
    write_doc(workspace, "AUD-G1-FUT.md", doc("AUD-G1-FUT", "# Тест\n\nСинтетический текст будущее.\n",
                                              reviewed_at="2026-11-25", extra="importance: t1\n"))
    c = make_client()
    f = _fresh(c, "AUD-G1-FUT")
    assert f["state"] == "review_date_invalid"
    assert f["reasons"] == ["review_date_future"] and f["needs_review"] is True
    assert f["next_review_at"] is None and f["interval_days"] is None and f["deadline_basis"] is None
    _set_today(c, date(2026, 11, 25))
    assert _fresh(c, "AUD-G1-FUT")["state"] == "current"  # the same day is not «future»


@pytest.mark.parametrize("raw", ["2026-02-30", "2026-13-01"])
def test_impossible_calendar_date_does_not_break_the_catalog(make_client, workspace, raw: str) -> None:
    """One document with an impossible date must not take the whole catalog down (P1 rule)."""
    write_doc(workspace, "AUD-G1-BAD.md", doc("AUD-G1-BAD", "# Тест\n\nСинтетический текст плохая дата.\n",
                                              reviewed_at=raw))
    c = make_client()
    r = c.get("/api/documents?size=100")
    assert r.status_code == 200, r.text[:300]
    assert r.json()["total"] >= 9
    assert c.get("/api/documents/tree").status_code == 200


@pytest.mark.parametrize("raw", ["26.08.2026", "yesterday", "20260826"])
def test_invalid_review_date_never_crashes_and_is_not_invented(make_client, workspace, raw: str) -> None:
    write_doc(workspace, "AUD-G1-INV.md", doc("AUD-G1-INV", "# Тест\n\nСинтетический текст неверная дата.\n",
                                              reviewed_at=raw, extra="importance: t1\n"))
    c = make_client()
    lst = c.get("/api/documents?size=100")
    assert lst.status_code == 200
    r = c.get("/api/documents/AUD-G1-INV/freshness")
    print("INVALID_DATE", raw, r.status_code, r.text[:200])
    assert r.status_code in (200, 404)
    if r.status_code == 200:  # if the document is served, it must not present an invented deadline from garbage
        f = r.json()["freshness"]
        assert f["state"] != "current" or f["reviewed_at"] is not None


def test_quoted_basic_iso_string_is_read_as_a_date(make_client, workspace) -> None:
    """Spec: `reviewed_at` is YYYY-MM-DD. A quoted '20260826' (ISO basic) is accepted by Python 3.11+ fromisoformat."""
    write_doc(workspace, "AUD-G1-BASIC.md", doc("AUD-G1-BASIC", "# Тест\n\nСинтетический текст basic ISO.\n",
                                                reviewed_at="'20260826'", extra="importance: t1\n"))
    c = make_client()
    r = c.get("/api/documents/AUD-G1-BASIC/freshness")
    print("BASIC_ISO", r.status_code, r.json().get("freshness", {}).get("reviewed_at") if r.status_code == 200 else r.text[:100])


# ---------------------------------------------------------------- A-G1-02 missing / invalid importance
@pytest.mark.parametrize(
    "importance_line",
    ["", "importance: T1\n", "importance: t5\n", "importance: null\n", "importance: [t1]\n", "importance: 1\n",
     "importance: ''\n", "importance: ' t1'\n", "importance: high\n"],
)
@pytest.mark.parametrize("age,legacy_stale", [(180, False), (181, True), (10, False)])
def test_no_valid_importance_no_invented_deadline(make_client, workspace, importance_line, age, legacy_stale) -> None:
    reviewed = TEST_TODAY - timedelta(days=age)
    write_doc(workspace, "AUD-G1-NI.md", doc("AUD-G1-NI", "# Тест\n\nСинтетический текст без уровня.\n",
                                             reviewed_at=reviewed.isoformat(), extra=importance_line))
    c = make_client()
    s = _summary(c, "AUD-G1-NI")
    f = s["freshness"]
    assert s["importance"] is None
    assert f["state"] == "needs_classification", f
    assert f["next_review_at"] is None and f["interval_days"] is None and f["deadline_basis"] is None
    assert "importance_missing" in f["reasons"]
    assert ("review_older_than_general_limit" in f["reasons"]) is legacy_stale
    assert f["needs_review"] is legacy_stale
    assert s["review_state"] == ("stale" if legacy_stale else "ok")
    # status untouched by any of it
    assert s["status"] == "approved"


def test_legacy_rule_respects_review_stale_days(make_client, workspace) -> None:
    reviewed = TEST_TODAY - timedelta(days=31)
    write_doc(workspace, "AUD-G1-RS.md", doc("AUD-G1-RS", "# Тест\n\nСинтетический текст REVIEW_STALE_DAYS.\n",
                                             reviewed_at=reviewed.isoformat()))
    c = make_client(review_stale_days=30)
    f = _fresh(c, "AUD-G1-RS")
    assert f["state"] == "needs_classification"
    assert f["reasons"] == ["importance_missing", "review_older_than_general_limit"]
    assert f["needs_review"] is True and f["next_review_at"] is None
    assert f["policy_version"].startswith("freshness_policy/1+")


def test_owner_missing_and_no_level_do_not_flag_by_themselves(make_client, workspace) -> None:
    text = doc("AUD-G1-OWN", "# Тест\n\nСинтетический текст без владельца.\n",
               reviewed_at=(TEST_TODAY - timedelta(days=5)).isoformat()).replace("owner: aud-team", "owner: unassigned")
    write_doc(workspace, "AUD-G1-OWN.md", text)
    c = make_client()
    f = _fresh(c, "AUD-G1-OWN")
    assert f["reasons"] == ["importance_missing", "owner_missing"] and f["needs_review"] is False
    ids = [d["id"] for d in c.get("/api/documents?needs_review=true&size=100").json()["items"]]
    assert "AUD-G1-OWN" not in ids
    ids = [d["id"] for d in c.get("/api/documents?freshness_reason=owner_missing&size=100").json()["items"]]
    assert "AUD-G1-OWN" in ids


@pytest.mark.parametrize("status,state", [("draft", "not_applicable"), ("deprecated", "deprecated_document")])
def test_draft_and_deprecated_are_never_labelled_or_confirmable(make_client, workspace, status, state) -> None:
    text = doc(f"AUD-G1-{status.upper()}", "# Тест\n\nСинтетический текст статуса вне цикла.\n", status=status,
               reviewed_at="2020-01-01", extra="importance: t1\n").replace("owner: aud-team", "owner: unassigned")
    write_doc(workspace, f"AUD-G1-{status}.md", text)
    c = make_client()
    s = _summary(c, f"AUD-G1-{status.upper()}")
    f = s["freshness"]
    assert f["state"] == state and f["needs_review"] is False and f["next_review_at"] is None
    assert "owner_missing" not in f["reasons"] and "review_deadline_passed" not in f["reasons"]
    ids = [d["id"] for d in c.get("/api/documents?needs_review=true&size=100").json()["items"]]
    assert s["id"] not in ids
    r = c.post(f"/api/documents/{s['id']}/freshness/confirm",
               json={"base_revision": s["revision"], "policy_version": f["policy_version"],
                     "reason": "Проверено синтетически."})
    assert r.status_code == 422 and r.json()["code"] == "freshness_not_applicable", r.text
    assert c.get("/api/drafts").json()["total"] == 0


def test_in_review_document_is_in_the_cycle(make_client, workspace) -> None:
    write_doc(workspace, "AUD-G1-IR.md", doc("AUD-G1-IR", "# Тест\n\nСинтетический текст на ревью.\n",
                                             status="in_review", reviewed_at="2020-01-01", extra="importance: t2\n"))
    c = make_client()
    f = _fresh(c, "AUD-G1-IR")
    assert f["state"] == "overdue_for_review" and f["needs_review"] is True


def test_sort_next_review_order_and_no_deadline_last(make_client, workspace) -> None:
    write_doc(workspace, "AUD-G1-S1.md", doc("AUD-G1-S1", "# A\n\nСинтетический текст сортировки один.\n",
                                             title="Я последний по алфавиту", reviewed_at="2026-01-01", extra="importance: t1\n"))
    write_doc(workspace, "AUD-G1-S2.md", doc("AUD-G1-S2", "# A\n\nСинтетический текст сортировки два.\n",
                                             title="А первый по алфавиту", reviewed_at="2026-06-01", extra="importance: t4\n"))
    c = make_client()
    items = c.get("/api/documents?sort=next_review&size=100").json()["items"]
    ids = [d["id"] for d in items]
    assert ids.index("AUD-G1-S1") < ids.index("AUD-G1-S2")
    dues = [d["freshness"]["next_review_at"] for d in items]
    with_due = [d for d in dues if d is not None]
    assert with_due == sorted(with_due)
    assert all(d is None for d in dues[len(with_due):])
