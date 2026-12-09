"""M12-G1 audit — one document with an impossible calendar `reviewed_at` (A-G1-01 «invalid»). Synthetic only."""

from __future__ import annotations

from typing import Any

from audit_fx import doc
from fastapi.testclient import TestClient
from tests.conftest import write_doc
from tests.support.gitlab_env import BASE_URL

BAD = doc("AUD-G1-BAD", "# Тест\n\nСинтетический текст плохая дата.\n", reviewed_at="2026-02-30")


def test_impossible_review_date_added_after_start_local(make_client, workspace) -> None:
    c = make_client()
    assert c.get("/api/documents?size=5").status_code == 200
    write_doc(workspace, "AUD-G1-BAD.md", BAD)
    r = c.get("/api/documents?size=100")
    print("LOCAL_AFTER_START", r.status_code, r.text[:160])
    assert r.status_code == 200, r.text[:300]
    assert c.get("/api/documents/SEM-ARCH-001").status_code == 200


def test_impossible_review_date_in_gitlab_source(gitlab: Any) -> None:
    c = gitlab.client
    assert c.get("/api/documents?size=5").status_code == 200
    mock = TestClient(gitlab.mock, base_url=BASE_URL)
    r = mock.post("/__mock__/commit", json={"branch": "main", "path": "docs/AUD-G1-BAD.md", "content": BAD,
                                             "message": "bad date"})
    assert r.status_code == 200, r.text
    # the app's own client re-raises server exceptions; catch so the observed status is reported
    try:
        resp = c.post("/api/index/sync")
        status = resp.status_code
        print("GITLAB_SYNC", status, resp.text[:200])
    except Exception as exc:  # noqa: BLE001
        print("GITLAB_SYNC_RAISED", type(exc).__name__, exc)
        status = 500
    try:
        lst = c.get("/api/documents?size=100")
        lst_status = lst.status_code
        print("GITLAB_LIST", lst_status, lst.text[:160])
    except Exception as exc:  # noqa: BLE001
        print("GITLAB_LIST_RAISED", type(exc).__name__, exc)
        lst_status = 500
    assert lst_status == 200
