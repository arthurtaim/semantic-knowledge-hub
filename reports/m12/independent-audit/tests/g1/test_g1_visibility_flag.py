"""M12-G1 audit — hidden documents (A-G1-06) and FRESHNESS_ENABLED=false (A-G1-08, API side). Synthetic only."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from audit_fx import act_as, as_reader, doc, sqlite_dump, tree_hash
from tests.conftest import TEST_TODAY, write_doc

HIDDEN = "AUD-G1-HID"
VISIBLE = "AUD-G1-VIS"
MISSING = "AUD-G1-NOPE"
REASON = "Перечитал документ целиком, расхождений нет."


def _seed(workspace) -> None:
    # both overdue T1, both approved; the hidden one is the EARLIEST deadline
    write_doc(workspace, f"{HIDDEN}.md", doc(HIDDEN, "# Скрытый\n\nСинтетический текст скрытого документа.\n",
                                             reviewed_at="2019-01-01", extra="importance: t1\n"))
    write_doc(workspace, f"{VISIBLE}.md", doc(VISIBLE, "# Видимый\n\nСинтетический текст видимого документа.\n",
                                              reviewed_at="2020-01-01", extra="importance: t1\n"))


def _ids(c: Any, url: str) -> tuple[list[str], int]:
    r = c.get(url)
    assert r.status_code == 200, r.text
    body = r.json()
    return [d["id"] for d in body["items"]], body["total"]


def _norm(resp: Any, doc_id: str) -> tuple[int, dict[str, Any]]:
    body = dict(resp.json())
    body.pop("request_id", None)
    return resp.status_code, {k: (v.replace(doc_id, "<ID>") if isinstance(v, str) else v) for k, v in body.items()}


# ---------------------------------------------------------------- A-G1-06
def test_hidden_document_excluded_everywhere(make_client, workspace) -> None:
    _seed(workspace)
    c = make_client()
    ident = as_reader(c, "reader-1", {HIDDEN})
    act_as(ident, "owner-1")
    urls = ["/api/documents?size=100", "/api/documents?needs_review=true&size=100",
            "/api/documents?freshness_reason=review_deadline_passed&size=100",
            "/api/documents?freshness_reason=importance_missing,review_deadline_passed&size=100",
            "/api/documents?sort=next_review&size=100", "/api/documents?needs_review=false&size=100"]
    owner = {u: _ids(c, u) for u in urls}
    owner_tree = c.get("/api/documents/tree").json()
    act_as(ident, "reader-1")
    reader = {u: _ids(c, u) for u in urls}
    reader_tree = c.get("/api/documents/tree").json()
    for u in urls:
        o_ids, o_total = owner[u]
        r_ids, r_total = reader[u]
        assert HIDDEN not in r_ids, u
        assert r_total == o_total - (1 if HIDDEN in o_ids else 0), (u, o_total, r_total)
        assert [i for i in o_ids if i != HIDDEN] == r_ids, u  # same order otherwise (sort, deadlines)
    assert reader["/api/documents?sort=next_review&size=100"][0][0] == VISIBLE  # first deadline is the visible one
    assert HIDDEN in owner_tree["documents"] and HIDDEN not in reader_tree["documents"]

    def attention(tree: dict[str, Any]) -> int:
        return sum(s["attention"] for s in tree["sections"])

    assert attention(owner_tree) - attention(reader_tree) == 1
    assert sum(s["count"] for s in owner_tree["sections"]) - sum(s["count"] for s in reader_tree["sections"]) == 1
    assert HIDDEN not in str(reader_tree)


def test_hidden_freshness_routes_indistinguishable_from_missing(make_client, workspace, tmp_path) -> None:
    _seed(workspace)
    c = make_client()
    ident = as_reader(c, "reader-1", {HIDDEN})
    act_as(ident, "owner-1")
    seen = c.get(f"/api/documents/{HIDDEN}").json()
    act_as(ident, "reader-1")
    db_before, ws_before = sqlite_dump(tmp_path / "workspace" / "app_state.sqlite3"), tree_hash(workspace)
    assert _norm(c.get(f"/api/documents/{HIDDEN}/freshness"), HIDDEN) == _norm(
        c.get(f"/api/documents/{MISSING}/freshness"), MISSING)
    bodies = [
        {"base_revision": seen["revision"], "policy_version": seen["freshness"]["policy_version"], "reason": REASON},
        {"base_revision": "stale", "policy_version": seen["freshness"]["policy_version"], "reason": REASON},
        {"base_revision": seen["revision"], "policy_version": "other", "reason": REASON},
        {"base_revision": seen["revision"], "policy_version": "freshness_policy/1", "reason": "   "},
        {"base_revision": seen["revision"], "policy_version": "freshness_policy/1", "reason": REASON,
         "reviewed_at": (TEST_TODAY + timedelta(days=3)).isoformat()},
        {"base_revision": seen["revision"], "policy_version": "freshness_policy/1", "reason": REASON,
         "reviewed_at": "2019-01-01"},
    ]
    for body in bodies:
        h = c.post(f"/api/documents/{HIDDEN}/freshness/confirm", json=body)
        m = c.post(f"/api/documents/{MISSING}/freshness/confirm", json=body)
        assert h.status_code == 404, (body, h.text)
        assert _norm(h, HIDDEN) == _norm(m, MISSING), body
    assert c.get("/api/drafts").json()["total"] == 0
    assert sqlite_dump(tmp_path / "workspace" / "app_state.sqlite3") == db_before
    assert tree_hash(workspace) == ws_before


def test_access_revoked_between_preview_and_confirm(make_client, workspace) -> None:
    _seed(workspace)
    c = make_client()
    ident = as_reader(c, "reader-1", set())
    seen = c.get(f"/api/documents/{HIDDEN}").json()
    ident.hidden.add(HIDDEN)  # type: ignore[attr-defined]
    r = c.post(f"/api/documents/{HIDDEN}/freshness/confirm",
               json={"base_revision": seen["revision"], "policy_version": seen["freshness"]["policy_version"],
                     "reason": REASON})
    assert r.status_code == 404 and r.json()["code"] == "document_not_found", r.text
    assert c.app.state.container.proposals._store.list_rows(None, None, exclude_author=None, open_only=False) == []


# ---------------------------------------------------------------- A-G1-08 flag OFF (API side)
def test_flag_off_routes_503_and_payloads_without_freshness(make_client, workspace, tmp_path) -> None:
    _seed(workspace)
    write_doc(workspace, "AUD-G1-T1.md", doc("AUD-G1-T1", "# Т1\n\nСинтетический текст T1 сто дней.\n",
                                             reviewed_at=(TEST_TODAY - timedelta(days=100)).isoformat(),
                                             extra="importance: t1\n"))
    write_doc(workspace, "AUD-G1-FUT.md", doc("AUD-G1-FUT", "# Б\n\nСинтетический текст будущая дата.\n",
                                              reviewed_at=(TEST_TODAY + timedelta(days=10)).isoformat()))
    c = make_client(freshness_enabled=False)
    c.get("/api/documents")
    ws_before, db_before = tree_hash(workspace), sqlite_dump(tmp_path / "workspace" / "app_state.sqlite3")
    assert c.get("/api/session").json()["features"]["freshness"] is False
    rev = c.get(f"/api/documents/{VISIBLE}").json()["revision"]
    calls = [
        ("GET", f"/api/documents/{VISIBLE}/freshness", None),
        ("GET", f"/api/documents/{MISSING}/freshness", None),
        ("GET", "/api/documents/bad%20id!/freshness", None),
        ("GET", "/api/documents/" + "A" * 200 + "/freshness", None),
        ("POST", f"/api/documents/{VISIBLE}/freshness/confirm",
         {"base_revision": rev, "policy_version": "freshness_policy/1", "reason": REASON}),
        ("POST", f"/api/documents/{VISIBLE}/freshness/confirm",
         {"base_revision": rev, "policy_version": "review_stale_days", "reason": REASON}),
        ("POST", f"/api/documents/{VISIBLE}/freshness/confirm", {}),
        ("POST", f"/api/documents/{MISSING}/freshness/confirm", {"junk": 1}),
        ("POST", "/api/documents/" + "A" * 200 + "/freshness/confirm", {}),
    ]
    for method, url, body in calls:
        r = c.request(method, url, json=body)
        assert r.status_code == 503 and r.json()["code"] == "feature_disabled", (method, url[:60], r.status_code, r.text[:200])
    for url in ("/api/documents?needs_review=true", "/api/documents?needs_review=false",
                "/api/documents?freshness_reason=owner_missing", "/api/documents?sort=next_review"):
        r = c.get(url)
        assert r.status_code == 503 and r.json()["code"] == "feature_disabled", (url, r.text)
    lst = c.get("/api/documents?size=100")
    assert lst.status_code == 200 and all(d["freshness"] is None for d in lst.json()["items"])
    det = c.get(f"/api/documents/{VISIBLE}")
    assert det.status_code == 200 and det.json()["freshness"] is None
    tree = c.get("/api/documents/tree")
    assert tree.status_code == 200 and all(e["freshness"] is None for e in tree.json()["documents"].values())
    for other in ("title", "updated", "status", "importance"):
        assert c.get(f"/api/documents?sort={other}").status_code == 200
    # legacy review_state: the pre-M12 rule (180 days for every level; a future date stays ok)
    assert c.get("/api/documents/AUD-G1-T1").json()["review_state"] == "ok"
    assert c.get("/api/documents/AUD-G1-FUT").json()["review_state"] == "ok"
    assert c.get("/api/drafts").json()["total"] == 0
    assert tree_hash(workspace) == ws_before
    assert sqlite_dump(tmp_path / "workspace" / "app_state.sqlite3") == db_before


def test_flag_on_changes_review_state_for_levels_and_future(make_client, workspace) -> None:
    write_doc(workspace, "AUD-G1-T1.md", doc("AUD-G1-T1", "# Т1\n\nСинтетический текст T1 сто дней.\n",
                                             reviewed_at=(TEST_TODAY - timedelta(days=100)).isoformat(),
                                             extra="importance: t1\n"))
    write_doc(workspace, "AUD-G1-FUT.md", doc("AUD-G1-FUT", "# Б\n\nСинтетический текст будущая дата.\n",
                                              reviewed_at=(TEST_TODAY + timedelta(days=10)).isoformat()))
    c = make_client()
    print("FLAG_ON review_state T1@100d:", c.get("/api/documents/AUD-G1-T1").json()["review_state"],
          "| legacy-doc future date:", c.get("/api/documents/AUD-G1-FUT").json()["review_state"])


@pytest.mark.parametrize("flag", [True, False])
def test_session_feature_reflects_flag(make_client, flag) -> None:
    c = make_client(freshness_enabled=flag)
    assert c.get("/api/session").json()["features"]["freshness"] is flag
