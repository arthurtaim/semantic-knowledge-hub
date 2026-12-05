"""DEF-M12-010: a `reviewed_at` datetime with an offset is the UTC calendar day of that moment (the policy counts UTC
days). DEF-M12-012: one response evaluates every document on ONE day, even when the clock crosses UTC midnight while
it is built. Synthetic documents only."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from app.domain.schema import parse_document
from tests.conftest import make_doc, write_doc


@pytest.mark.parametrize(
    ("raw", "day"),
    [
        ("2026-08-26T23:30:00-05:00", date(2026, 8, 27)),
        ("2026-08-27T01:30:00+03:00", date(2026, 8, 26)),
        ("2026-08-26T23:30:00Z", date(2026, 8, 26)),
        ("2026-08-26 23:30:00", date(2026, 8, 26)),  # no offset: the day as written
        ("2026-08-26", date(2026, 8, 26)),
    ],
)
def test_reviewed_at_is_the_utc_calendar_day(raw: str, day: date) -> None:
    text = make_doc("TEST-DEF010").replace("reviewed_at: 2026-11-01", f"reviewed_at: {raw}")
    parsed = parse_document(text, expected_id="TEST-DEF010")
    assert parsed.metadata["reviewed_at"] == day


def _ticking(days: list[date]) -> Any:
    calls = {"n": 0}

    def today() -> date:
        calls["n"] += 1
        return days[0] if calls["n"] == 1 else days[1]

    return today


def test_a_list_response_uses_one_evaluation_day(client_factory: Any, workspace: Any) -> None:
    """T1 reviewed 2026-08-26 → due 2026-11-24: current on the 24th, overdue on the 25th."""
    write_doc(
        workspace,
        "TEST-DEF012.md",
        make_doc("TEST-DEF012", extra="importance: t1\n").replace("2026-11-01", "2026-08-26"),
    )
    client = client_factory()
    knowledge = client.app.state.container.knowledge  # type: ignore[attr-defined]
    knowledge.today = _ticking([date(2026, 11, 24), date(2026, 11, 25)])
    items = {
        d["id"]: d
        for d in client.get("/api/documents", params={"needs_review": "false", "size": 100}).json()["items"]
    }
    shown = items["TEST-DEF012"]
    assert shown["freshness"]["evaluated_on"] == "2026-11-24"
    assert shown["freshness"]["needs_review"] is False and shown["review_state"] == "ok"


def test_a_document_detail_uses_one_evaluation_day(client_factory: Any, workspace: Any) -> None:
    write_doc(
        workspace,
        "TEST-DEF012.md",
        make_doc("TEST-DEF012", extra="importance: t1\n").replace("2026-11-01", "2026-08-26"),
    )
    client = client_factory()
    knowledge = client.app.state.container.knowledge  # type: ignore[attr-defined]
    knowledge.today = _ticking([date(2026, 11, 24), date(2026, 11, 25)])
    detail = client.get("/api/documents/TEST-DEF012").json()
    assert detail["freshness"]["evaluated_on"] == "2026-11-24"
    assert detail["freshness"]["needs_review"] is False and detail["review_state"] == "ok"
