"""M10 candidate lifecycle remediation (independent audit M8–M10 at b86da94, agent D): DEF-44 (a rejection needs a
reason). Synthetic documents only."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from tests.test_relationship_discovery import API, candidates, kb, review, run  # noqa: F401 — `kb` is a fixture


def _one(client: TestClient, doc_id: str, predicate: str | None = None, state: str = "all") -> dict:
    (found,) = [
        c
        for c in candidates(client, state=state)
        if c["source_doc_id"] == doc_id and (predicate is None or c["predicate"] == predicate)
    ]
    return found


def _detail(client: TestClient, cid: str) -> dict:
    response = client.get(f"{API}/candidates/{cid}")
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


# --- DEF-44 -----------------------------------------------------------------------------------------------------------
@pytest.mark.usefixtures("kb")
def test_def44_a_rejection_without_a_reason_is_refused_and_records_nothing(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    run(client, mode="rules")
    cand = _one(client, "DEMO-RD-B")
    for extra in ({}, {"reason": ""}, {"reason": "   \n"}):
        refused = review(client, cand, "reject", **extra)
        assert refused.status_code == 422, (extra, refused.text)
        assert refused.json()["code"] == "rejection_reason_required"
    detail = _detail(client, cand["id"])
    assert detail["review_state"] == "pending_review" and detail["events"] == [] and detail["revision"] == 1
    assert run(client, mode="rules")["suppressed"] == 0  # a refused rejection suppresses nothing
    rejected = review(client, cand, "reject", reason="  Поток B описан в другом документе  ")
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()
    assert body["review_state"] == "rejected"
    assert body["rejection_reason"] == "Поток B описан в другом документе"
    assert [(e["action"], e["reason"]) for e in body["events"]] == [
        ("reject", "Поток B описан в другом документе")
    ]


@pytest.mark.usefixtures("kb")
def test_def44_a_stale_revision_is_still_reported_before_the_missing_reason(
    client_factory: Callable[..., TestClient],
) -> None:
    """The concurrency answer comes first: a reviewer whose page is outdated learns that, not a form error."""
    client = client_factory()
    run(client, mode="rules")
    cand = _one(client, "DEMO-RD-B")
    outdated = review(client, {**cand, "revision": 7}, "reject")
    assert outdated.status_code == 409 and outdated.json()["code"] == "stale_revision"
