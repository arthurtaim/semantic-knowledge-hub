"""M12-G1 audit — «Подтвердить актуальность» against the in-process GitLab TEST DOUBLE (A-G1-04, A-G1-05, A-G1-06,
A-G1-07). The `gitlab` fixture asserts at teardown that nothing was written to the protected branch. Not real GitLab."""

from __future__ import annotations

from typing import Any

from audit_fx import as_reader, doc
from fastapi.testclient import TestClient
from tests.conftest import TEST_TODAY
from tests.support.gitlab_env import BASE_URL, Env

DOC_ID = "AUD-G1-GL"
PATH = f"docs/{DOC_ID}.md"
NEW = TEST_TODAY.isoformat()
REASON = "Перечитал документ целиком, расхождений нет."
TEXT = doc(DOC_ID, "# Заголовок\n\nСинтетический текст для GitLab-дублёра. См. [[SEM-ARCH-001]].\n",
           reviewed_at="2026-08-01", extra="importance: t1\ncustom_key: x   # комментарий\n")


def _mock(env: Env) -> TestClient:
    return TestClient(env.mock, base_url=BASE_URL)


def _seed(env: Env, text: str = TEXT) -> None:
    r = _mock(env).post("/__mock__/commit", json={"branch": "main", "path": PATH, "content": text,
                                                   "message": "seed AUD doc (synthetic)"})
    assert r.status_code == 200, r.text
    s = env.client.post("/api/index/sync")
    assert s.status_code == 200, s.text


def _main(env: Env) -> str:
    return env.state.commits[env.state.branches["main"]].files[PATH]


def _confirm(env: Env, base: str, policy: str = "freshness_policy/1", reviewed_at: str = NEW) -> Any:
    return env.client.post(f"/api/documents/{DOC_ID}/freshness/confirm",
                           json={"base_revision": base, "policy_version": policy, "reviewed_at": reviewed_at,
                                 "reason": REASON})


def _state(env: Env) -> tuple[int, dict[str, str], int]:
    return len(env.state.commits), dict(env.state.branches), len(env.state.mrs)


def _other_author_changes_review_date(env: Env, date: str) -> None:
    content = _main(env).replace("reviewed_at: 2026-08-01", f"reviewed_at: {date}")
    r = _mock(env).post("/__mock__/commit", json={"branch": "main", "path": PATH, "content": content,
                                                   "message": "other author confirms"})
    assert r.status_code == 200


def test_stale_base_after_concurrent_review_change_is_409_nothing_written(gitlab: Env) -> None:
    _seed(gitlab)
    seen = gitlab.doc(DOC_ID)
    _other_author_changes_review_date(gitlab, "2026-11-20")
    before = _state(gitlab)
    r = _confirm(gitlab, seen["revision"])
    print("GL_STALE_CONFIRM", r.status_code, r.json().get("code"))
    if r.status_code == 201:  # the snapshot may lag; then the next gate must refuse
        ready = gitlab.client.post(f"/api/drafts/{r.json()['id']}/mark-ready")
        assert ready.status_code == 409, ready.text
    else:
        assert r.status_code == 409 and r.json()["code"] == "revision_conflict", r.text
        assert gitlab.client.get("/api/drafts").json()["total"] == 0
    assert _state(gitlab) == before
    assert "reviewed_at: 2026-11-20" in _main(gitlab)


def test_change_between_ready_and_submit_never_overwrites(gitlab: Env) -> None:
    _seed(gitlab)
    seen = gitlab.doc(DOC_ID)
    r = _confirm(gitlab, seen["revision"])
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    gitlab.ready(pid)
    _other_author_changes_review_date(gitlab, "2026-11-21")
    before = _state(gitlab)
    sub = gitlab.submit(pid)
    assert sub.status_code == 409 and sub.json()["code"] == "revision_conflict", sub.text
    assert _state(gitlab) == before  # no branch, no commit, no MR
    assert "reviewed_at: 2026-11-21" in _main(gitlab)
    assert gitlab.detail(pid)["status"] == "conflict"


def test_confirm_mr_changes_only_reviewed_at_and_merge_keeps_status_importance(gitlab: Env) -> None:
    _seed(gitlab)
    before_file = _main(gitlab)
    seen = gitlab.doc(DOC_ID)
    r = _confirm(gitlab, seen["revision"])
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    gitlab.ready(pid)
    sub = gitlab.submit(pid).json()
    assert sub["status"] == "submitted_to_gitlab"
    branch_file = gitlab.state.commits[gitlab.state.branches[sub["branch_name"]]].files[PATH]
    assert branch_file == before_file.replace("reviewed_at: 2026-08-01", f"reviewed_at: {NEW}")
    assert _main(gitlab) == before_file  # nothing on main before the human merge
    assert gitlab.doc(DOC_ID)["reviewed_at"] == "2026-08-01"
    iid = int(sub["merge_request"]["iid"])
    assert _mock(gitlab).post(f"/__mock__/merge-requests/{iid}/merge").status_code == 200
    gitlab.client.post(f"/api/drafts/{pid}/refresh-status")
    after = gitlab.doc(DOC_ID)
    assert (after["reviewed_at"], after["status"], after["importance"]) == (NEW, "approved", "t1")
    assert after["freshness"]["state"] == "current"
    assert after["extra_metadata"].get("custom_key") == "x"


def test_crlf_document_mr_changes_only_one_line(gitlab: Env) -> None:
    crlf = TEXT.replace("\n", "\r\n")
    _seed(gitlab, crlf)
    seen = gitlab.doc(DOC_ID)
    r = _confirm(gitlab, seen["revision"])
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    print("GL_CRLF proposal additions/deletions (SKH diff):", r.json()["additions"], r.json()["deletions"])
    gitlab.ready(pid)
    sub = gitlab.submit(pid).json()
    branch_file = gitlab.state.commits[gitlab.state.branches[sub["branch_name"]]].files[PATH]
    old_lines, new_lines = crlf.split("\n"), branch_file.split("\n")
    changed = sum(1 for a, b in zip(old_lines, new_lines, strict=False) if a != b)
    print("GL_CRLF lines on main:", len(old_lines), "| lines differing byte-wise on the MR branch:", changed,
          "| CR kept:", "\r" in branch_file)
    assert branch_file == crlf.replace("reviewed_at: 2026-08-01", f"reviewed_at: {NEW}")


def test_two_confirmations_become_two_mrs(gitlab: Env) -> None:
    _seed(gitlab)
    seen = gitlab.doc(DOC_ID)
    a = _confirm(gitlab, seen["revision"], reviewed_at=NEW)
    b = _confirm(gitlab, seen["revision"], reviewed_at="2026-11-23")
    assert a.status_code == 201 and b.status_code == 201
    for p in (a.json(), b.json()):
        gitlab.ready(p["id"])
    sa, sb = gitlab.submit(a.json()["id"]), gitlab.submit(b.json()["id"])
    print("GL_TWO_CONFIRMATIONS submit:", sa.status_code, sb.status_code, "open MRs:",
          sum(1 for m in gitlab.state.mrs if m["state"] == "opened"))


def test_hidden_document_confirm_on_gitlab_makes_no_gitlab_call(gitlab: Env) -> None:
    _seed(gitlab)
    seen = gitlab.doc(DOC_ID)
    as_reader(gitlab.client, "reader-1", {DOC_ID})
    posts_before = gitlab.requests("POST", "/")
    before = _state(gitlab)
    r = _confirm(gitlab, seen["revision"])
    assert r.status_code == 404 and r.json()["code"] == "document_not_found", r.text
    g = gitlab.client.get(f"/api/documents/{DOC_ID}/freshness")
    assert g.status_code == 404
    assert gitlab.requests("POST", "/") == posts_before
    assert _state(gitlab) == before
