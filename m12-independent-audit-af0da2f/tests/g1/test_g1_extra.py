"""M12-G1 audit — extra probes: one list response evaluated on two different days (midnight UTC), policy validation
with the feature off. Synthetic only."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from audit_fx import doc
from tests.conftest import write_doc


def test_one_list_response_uses_one_evaluation_day(make_client, workspace) -> None:
    """The clock crosses UTC midnight during ONE request (simulated): the filter and the shown `freshness` of the
    same response must agree. T1 reviewed 2026-08-26 → deadline 2026-11-24 (current on the 24th, overdue on the 25th)."""
    write_doc(workspace, "AUD-G1-MN.md", doc("AUD-G1-MN", "# Тест\n\nСинтетический текст полуночи.\n",
                                             reviewed_at="2026-08-26", extra="importance: t1\n"))
    c = make_client()
    c.get("/api/documents")
    calls = {"n": 0}

    def ticking() -> date:
        calls["n"] += 1
        return date(2026, 11, 24) if calls["n"] == 1 else date(2026, 11, 25)

    c.app.state.container.knowledge.today = ticking
    r = c.get("/api/documents?needs_review=false&size=100")
    items = {d["id"]: d for d in r.json()["items"]}
    print("MIDNIGHT today() calls in one request:", calls["n"])
    assert "AUD-G1-MN" in items  # kept by the filter as «not needing review» (evaluated on the 24th)
    shown = items["AUD-G1-MN"]["freshness"]
    print("MIDNIGHT shown:", shown["evaluated_on"], shown["state"], shown["needs_review"], items["AUD-G1-MN"]["review_state"])
    assert shown["needs_review"] is False, "a row the needs_review=false filter kept is shown as needing review"


def test_invalid_policy_with_feature_off(settings_factory) -> None:
    try:
        settings_factory(freshness_enabled=False, freshness_policy_days="bogus")
        outcome = "starts"
    except Exception as exc:  # noqa: BLE001
        outcome = f"refuses: {type(exc).__name__}"
    print("POLICY_INVALID_FEATURE_OFF", outcome)


@pytest.mark.parametrize("value,code", [("maybe", 422), ("yes", 200)])
def test_needs_review_param_parsing(make_client, value: str, code: int) -> None:
    c = make_client()
    assert c.get(f"/api/documents?needs_review={value}").status_code == code
    r = c.get("/api/documents?freshness_reason=bogus")
    assert r.status_code == 400 and r.json()["code"] == "invalid_filter"


def test_confirm_case_insensitive_id_uses_canonical_id(make_client, workspace) -> None:
    write_doc(workspace, "AUD-G1-CI.md", doc("AUD-G1-CI", "# Тест\n\nСинтетический текст регистра.\n", extra="importance: t1\n"))
    c = make_client()
    d: dict[str, Any] = c.get("/api/documents/AUD-G1-CI").json()
    r = c.post("/api/documents/aud-g1-ci/freshness/confirm",
               json={"base_revision": d["revision"], "policy_version": d["freshness"]["policy_version"],
                     "reason": "Синтетическая проверка регистра."})
    print("CASE_INSENSITIVE", r.status_code, r.json().get("document_id"))
    assert r.status_code in (201, 404)
    if r.status_code == 201:
        assert r.json()["document_id"] == "AUD-G1-CI"
