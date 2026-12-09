"""M12-G1 audit — «Подтвердить актуальность» on the local backend (A-G1-03/04/05/07, A-CROSS-07, extras).
Synthetic AUD-* documents only. The app's own workspace is a pytest temp dir."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from audit_fx import doc, sqlite_dump, tree_hash
from tests.conftest import TEST_TODAY, write_doc

from app.domain.schema import load_frontmatter, split_frontmatter

NEW = TEST_TODAY.isoformat()  # 2026-11-24
REASON = "Перечитал документ целиком, расхождений нет."


def _rows(c: Any) -> list[Any]:
    return list(c.app.state.container.proposals._store.list_rows(None, None, exclude_author=None, open_only=False))


def _doc(c: Any, doc_id: str) -> dict[str, Any]:
    r = c.get(f"/api/documents/{doc_id}")
    assert r.status_code == 200, r.text
    return r.json()


def _confirm(c: Any, doc_id: str, *, base: str | None = None, policy: str | None = None,
             reviewed_at: str | None = NEW, reason: str = REASON) -> Any:
    d = _doc(c, doc_id) if base is None or policy is None else None
    body: dict[str, Any] = {
        "base_revision": base if base is not None else d["revision"],  # type: ignore[index]
        "policy_version": policy if policy is not None else d["freshness"]["policy_version"],  # type: ignore[index]
        "reason": reason,
    }
    if reviewed_at is not None:
        body["reviewed_at"] = reviewed_at
    return c.post(f"/api/documents/{doc_id}/freshness/confirm", json=body)


def _write_bytes(root: Path, name: str, data: bytes) -> None:
    (root / name).write_bytes(data)


# ---------------------------------------------------------------- A-G1-05 byte preservation
RICH = (
    "---\n"
    "# комментарий в начале YAML\n"
    "id: AUD-G1-RICH\n"
    "title: \"Документ: с двоеточием\"\n"
    "type: process\n"
    "status: approved\n"
    "owner: aud-team   # владелец\n"
    "tags: [demo, 'b-tag']\n"
    "custom_key: значение   # неизвестный ключ\n"
    "x_nested:\n"
    "  reviewed_at: 2001-01-01\n"
    "  deep: {a: 1}\n"
    "summary: |\n"
    "  reviewed_at: 2002-02-02\n"
    "  Краткое описание документа.\n"
    "reviewed_at: 2026-08-26\n"
    "importance: t2\n"
    "related_ids:\n"
    "- SEM-ARCH-001\n"
    "x_quoted: 'single'   \n"
    "synthetic: true\n"
    "---\n"
    "\n"
    "# Заголовок\n"
    "\n"
    "reviewed_at: 2003-03-03 в теле документа\n"
    "Ссылка [[SEM-ARCH-001]] и [[SEM-ARCH-001#раздел|подпись]].\n"
)


def _expect_only_reviewed_line(original: str, proposed: str, old_line: str, new_line: str) -> None:
    assert original.count(old_line) == 1
    expected = original.replace(old_line, new_line)
    assert proposed == expected, _first_diff(expected, proposed)


def _first_diff(a: str, b: str) -> str:
    for i, (x, y) in enumerate(zip(a, b, strict=False)):
        if x != y:
            return f"first difference at char {i}: expected {a[max(0, i-20):i+20]!r} got {b[max(0, i-20):i+20]!r}"
    return f"length differs: expected {len(a)} got {len(b)}"


def test_rich_frontmatter_only_the_reviewed_at_line_changes(make_client, workspace) -> None:
    _write_bytes(workspace, "AUD-G1-RICH.md", RICH.encode())
    c = make_client()
    r = _confirm(c, "AUD-G1-RICH")
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["base_content"] == RICH
    _expect_only_reviewed_line(RICH, p["proposed_content"], "\nreviewed_at: 2026-08-26\n", f"\nreviewed_at: {NEW}\n")
    assert p["operation"] == "update" and p["status"] == "draft" and p["origin"] == "manual"
    assert (p["additions"], p["deletions"]) == (1, 1)
    assert not [i for i in p["validation"] if i["severity"] == "error"], p["validation"]
    # the workspace (canonical knowledge) is untouched
    assert (workspace / "AUD-G1-RICH.md").read_bytes() == RICH.encode()


def test_missing_reviewed_at_is_one_inserted_line(make_client, workspace) -> None:
    text = RICH.replace("reviewed_at: 2026-08-26\n", "")
    _write_bytes(workspace, "AUD-G1-RICH.md", text.encode())
    c = make_client()
    r = _confirm(c, "AUD-G1-RICH")
    assert r.status_code == 201, r.text
    p = r.json()
    expected = text.replace("owner: aud-team   # владелец\n", f"owner: aud-team   # владелец\nreviewed_at: {NEW}\n")
    assert p["proposed_content"] == expected, _first_diff(expected, p["proposed_content"])
    assert (p["additions"], p["deletions"]) == (1, 0)
    assert "было дата не указана" in p["reason"]


def test_crlf_line_endings_are_preserved(make_client, workspace) -> None:
    crlf = RICH.replace("\n", "\r\n")
    _write_bytes(workspace, "AUD-G1-RICH.md", crlf.encode())
    c = make_client()
    r = _confirm(c, "AUD-G1-RICH")
    assert r.status_code == 201, r.text
    p = r.json()
    print("CRLF base has CR:", "\r" in p["base_content"], "| proposed has CR:", "\r" in p["proposed_content"])
    _expect_only_reviewed_line(crlf, p["proposed_content"], "\r\nreviewed_at: 2026-08-26\r\n",
                               f"\r\nreviewed_at: {NEW}\r\n")


def test_bom_is_preserved(make_client, workspace) -> None:
    bom = "﻿" + RICH
    _write_bytes(workspace, "AUD-G1-RICH.md", bom.encode())
    c = make_client()
    r = _confirm(c, "AUD-G1-RICH")
    assert r.status_code == 201, r.text
    p = r.json()
    print("BOM base:", p["base_content"][:1] == "﻿", "| proposed:", p["proposed_content"][:1] == "﻿")
    _expect_only_reviewed_line(bom, p["proposed_content"], "\nreviewed_at: 2026-08-26\n", f"\nreviewed_at: {NEW}\n")


def test_quoted_reviewed_at_key_changes_only_that_line_or_is_refused(make_client, workspace) -> None:
    text = RICH.replace("reviewed_at: 2026-08-26\n", '"reviewed_at": 2026-08-26\n')
    _write_bytes(workspace, "AUD-G1-RICH.md", text.encode())
    c = make_client()
    r = _confirm(c, "AUD-G1-RICH")
    if r.status_code != 201:
        assert r.status_code in (409, 422), r.text  # a clean refusal is acceptable
        return
    p = r.json()
    print("QUOTED_KEY_PROPOSED_FM:\n" + p["proposed_content"].split("\n---\n")[0])
    # values are never corrupted
    before = load_frontmatter(split_frontmatter(text)[0])
    after = load_frontmatter(split_frontmatter(p["proposed_content"])[0])
    assert after == {**before, "reviewed_at": date.fromisoformat(NEW)}
    _expect_only_reviewed_line(text, p["proposed_content"], '\n"reviewed_at": 2026-08-26\n', f"\nreviewed_at: {NEW}\n")


def test_reviewed_at_with_inline_comment_and_block_form(make_client, workspace) -> None:
    text = RICH.replace("reviewed_at: 2026-08-26\n", "reviewed_at:\n  2026-08-26\n")
    _write_bytes(workspace, "AUD-G1-RICH.md", text.encode())
    c = make_client()
    r = _confirm(c, "AUD-G1-RICH")
    assert r.status_code == 201, r.text
    _expect_only_reviewed_line(text, r.json()["proposed_content"], "\nreviewed_at:\n  2026-08-26\n", f"\nreviewed_at: {NEW}\n")
    text2 = RICH.replace("reviewed_at: 2026-08-26\n", "reviewed_at: 2026-08-26  # проверил синтетический\n")
    _write_bytes(workspace, "AUD-G1-RICH.md", text2.encode())
    r = _confirm(c, "AUD-G1-RICH")
    assert r.status_code == 201, r.text
    _expect_only_reviewed_line(text2, r.json()["proposed_content"],
                               "\nreviewed_at: 2026-08-26  # проверил синтетический\n", f"\nreviewed_at: {NEW}\n")


def test_quoted_and_quoted_string_reviewed_at(make_client, workspace) -> None:
    text = RICH.replace("reviewed_at: 2026-08-26\n", "reviewed_at: '2026-08-26'\n")
    _write_bytes(workspace, "AUD-G1-RICH.md", text.encode())
    c = make_client()
    r = _confirm(c, "AUD-G1-RICH")
    assert r.status_code == 201, r.text
    _expect_only_reviewed_line(text, r.json()["proposed_content"], "\nreviewed_at: '2026-08-26'\n", f"\nreviewed_at: {NEW}\n")


def test_duplicate_reviewed_at_keys_refused_cleanly(make_client, workspace) -> None:
    text = RICH.replace("importance: t2\n", "importance: t2\nreviewed_at: 2026-09-01\n")
    _write_bytes(workspace, "AUD-G1-RICH.md", text.encode())
    c = make_client()
    assert c.get("/api/documents?size=5").status_code == 200  # the rest of the catalog is fine
    r = c.post("/api/documents/AUD-G1-RICH/freshness/confirm",
               json={"base_revision": "x", "policy_version": "freshness_policy/1", "reason": REASON})
    print("DUPLICATE", r.status_code, r.text[:200])
    assert r.status_code in (404, 409, 422)
    assert _rows(c) == []
    assert (workspace / "AUD-G1-RICH.md").read_bytes() == text.encode()


def test_flow_quoted_multiline_title_with_reviewed_at_text_is_not_corrupted(make_client, workspace) -> None:
    """PyYAML lets a double-quoted scalar continue at column 0: the `reviewed_at:` text inside the title is NOT a key."""
    text = RICH.replace('title: "Документ: с двоеточием"\n', 'title: "Документ про\nreviewed_at: 2026-01-01 и прочее"\n')
    _write_bytes(workspace, "AUD-G1-RICH.md", text.encode())
    c = make_client()
    d = c.get("/api/documents/AUD-G1-RICH")
    if d.status_code != 200:
        pytest.skip(f"document not loaded: {d.status_code}")
    r = _confirm(c, "AUD-G1-RICH")
    assert r.status_code in (201, 422), r.text
    if r.status_code == 201:
        before = load_frontmatter(split_frontmatter(text)[0])
        after = load_frontmatter(split_frontmatter(r.json()["proposed_content"])[0])
        assert after == {**before, "reviewed_at": date.fromisoformat(NEW)}  # never a corrupted value
        _expect_only_reviewed_line(text, r.json()["proposed_content"], "\nreviewed_at: 2026-08-26\n",
                                   f"\nreviewed_at: {NEW}\n")


# ---------------------------------------------------------------- A-G1-03 policy version
def test_policy_change_between_preview_and_confirm_is_409(make_client, workspace) -> None:
    write_doc(workspace, "AUD-G1-P.md", doc("AUD-G1-P", "# Тест\n\nСинтетический текст политики.\n",
                                            extra="importance: t1\n"))
    a = make_client()
    seen = _doc(a, "AUD-G1-P")
    assert seen["freshness"]["policy_version"] == "freshness_policy/1"
    for overrides in ({"freshness_policy_days": "t1=30,t2=180,t3=365,t4=730"}, {"review_stale_days": 179}):
        b = make_client(**overrides)
        assert _doc(b, "AUD-G1-P")["freshness"]["policy_version"] != "freshness_policy/1"
        r = _confirm(b, "AUD-G1-P", base=seen["revision"], policy=seen["freshness"]["policy_version"])
        assert r.status_code == 409 and r.json()["code"] == "freshness_policy_changed", r.text
        assert r.json()["details"]["current_policy_version"].startswith("freshness_policy/1+")
    for bogus in ("freshness_policy/1 ", "FRESHNESS_POLICY/1", "review_stale_days", "freshness_policy/2"):
        r = _confirm(a, "AUD-G1-P", base=seen["revision"], policy=bogus)
        assert r.status_code == 409 and r.json()["code"] == "freshness_policy_changed", (bogus, r.text)
    assert _rows(a) == []
    # the same intervals in another order are the same policy
    same = make_client(freshness_policy_days="t4=730,t3=365, t2=180 ,t1=90")
    assert _doc(same, "AUD-G1-P")["freshness"]["policy_version"] == "freshness_policy/1"


def test_policy_digest_differs_for_every_interval(make_client, workspace) -> None:
    from app.domain.freshness import DEFAULT_DAYS, policy_for

    versions = {policy_for(DEFAULT_DAYS, 180).version}
    for level in ("t1", "t2", "t3", "t4"):
        versions.add(policy_for({**DEFAULT_DAYS, level: DEFAULT_DAYS[level] + 1}, 180).version)  # type: ignore[dict-item]
    versions.add(policy_for(DEFAULT_DAYS, 181).version)
    assert len(versions) == 6
    assert all(len(v) <= 64 for v in versions)  # fits FreshnessConfirm.policy_version max_length


@pytest.mark.parametrize("raw", ["t1=90,t2=180,t3=365", "t1=0,t2=180,t3=365,t4=730", "t1=90,t1=90,t2=1,t3=1,t4=1",
                                 "t1=90,t2=180,t3=365,t4=3651", "T1=90,t2=180,t3=365,t4=730", "t1=9x,t2=1,t3=1,t4=1"])
def test_invalid_policy_refuses_to_start(settings_factory, raw) -> None:
    with pytest.raises(Exception):  # noqa: B017,PT011
        settings_factory(freshness_policy_days=raw)


# ---------------------------------------------------------------- A-G1-04 concurrency (local)
def test_stale_base_revision_is_409_and_nothing_created(make_client, workspace) -> None:
    write_doc(workspace, "AUD-G1-C.md", doc("AUD-G1-C", "# Тест\n\nСинтетический текст гонки.\n", extra="importance: t1\n"))
    c = make_client()
    seen = _doc(c, "AUD-G1-C")
    concurrent = (workspace / "AUD-G1-C.md").read_text().replace("reviewed_at: 2026-11-02", "reviewed_at: 2026-11-20")
    write_doc(workspace, "AUD-G1-C.md", concurrent)
    before = tree_hash(workspace)
    r = _confirm(c, "AUD-G1-C", base=seen["revision"], policy=seen["freshness"]["policy_version"])
    assert r.status_code == 409 and r.json()["code"] == "revision_conflict", r.text
    assert _rows(c) == [] and tree_hash(workspace) == before
    assert _doc(c, "AUD-G1-C")["reviewed_at"] == "2026-11-20"


def test_change_after_proposal_blocks_ready(make_client, workspace) -> None:
    write_doc(workspace, "AUD-G1-C2.md", doc("AUD-G1-C2", "# Тест\n\nСинтетический текст гонки два.\n", extra="importance: t1\n"))
    c = make_client()
    r = _confirm(c, "AUD-G1-C2")
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    write_doc(workspace, "AUD-G1-C2.md", (workspace / "AUD-G1-C2.md").read_text().replace("2026-11-02", "2026-11-21"))
    before = tree_hash(workspace)
    ready = c.post(f"/api/drafts/{pid}/mark-ready")
    assert ready.status_code == 409 and ready.json()["code"] == "revision_conflict", ready.text
    assert c.get(f"/api/drafts/{pid}").json()["status"] == "conflict"
    assert tree_hash(workspace) == before


def test_double_confirm_and_confirm_next_to_an_open_proposal(make_client, workspace) -> None:
    write_doc(workspace, "AUD-G1-D.md", doc("AUD-G1-D", "# Тест\n\nСинтетический текст двойного клика.\n", extra="importance: t1\n"))
    c = make_client()
    d = _doc(c, "AUD-G1-D")
    first = _confirm(c, "AUD-G1-D", base=d["revision"], policy=d["freshness"]["policy_version"])
    second = _confirm(c, "AUD-G1-D", base=d["revision"], policy=d["freshness"]["policy_version"])
    print("DOUBLE_CONFIRM", first.status_code, second.status_code,
          "same id" if first.json().get("id") == second.json().get("id") else "two proposals", len(_rows(c)))
    assert first.status_code == 201
    assert second.status_code != 201 or second.json()["id"] == first.json()["id"], "two open confirmations of one revision"


def test_repro_confirm_allowed_while_another_proposal_is_open(make_client, workspace) -> None:
    """Observation (asserts current behaviour): an open ordinary proposal on the same document does not block it."""
    write_doc(workspace, "AUD-G1-E.md", doc("AUD-G1-E", "# Тест\n\nСинтетический текст открытого предложения.\n",
                                            extra="importance: t1\n"))
    c = make_client()
    d = _doc(c, "AUD-G1-E")
    other = c.post("/api/drafts", json={"document_id": "AUD-G1-E", "base_revision": d["revision"],
                                        "proposed_content": d["raw"] + "\nЕщё абзац синтетического текста.\n",
                                        "reason": "Синтетическая правка текста"})
    assert other.status_code == 201, other.text
    r = _confirm(c, "AUD-G1-E", base=d["revision"], policy=d["freshness"]["policy_version"])
    assert r.status_code == 201
    assert len(_rows(c)) == 2


# ---------------------------------------------------------------- refusals, honesty, XSS
def test_refusals_and_recorded_identity(make_client, workspace) -> None:
    write_doc(workspace, "AUD-G1-R.md", doc("AUD-G1-R", "# Тест\n\nСинтетический текст отказов.\n", extra="importance: t1\n"))
    c = make_client()
    d = _doc(c, "AUD-G1-R")
    base, pol = d["revision"], d["freshness"]["policy_version"]
    tomorrow = (TEST_TODAY + timedelta(days=1)).isoformat()
    assert _confirm(c, "AUD-G1-R", base=base, policy=pol, reviewed_at=tomorrow).json()["code"] == "review_date_future"
    assert _confirm(c, "AUD-G1-R", base=base, policy=pol, reviewed_at="2026-11-02").json()["code"] == "review_date_unchanged"
    assert _confirm(c, "AUD-G1-R", base=base, policy=pol, reason="   ").json()["code"] == "invalid_request"
    assert _confirm(c, "AUD-G1-R", base=base, policy=pol, reason="ab").status_code == 422
    assert _confirm(c, "AUD-G1-R", base=base, policy=pol, reason="x" * 1501).status_code == 422
    assert _confirm(c, "AUD-G1-R", base=base, policy=pol, reviewed_at="2026-11-31").status_code == 422
    extra = c.post("/api/documents/AUD-G1-R/freshness/confirm",
                   json={"base_revision": base, "policy_version": pol, "reason": REASON, "author": "someone-else"})
    assert extra.status_code == 422
    content = c.post("/api/documents/AUD-G1-R/freshness/confirm",
                     json={"base_revision": base, "policy_version": pol, "reason": REASON,
                           "proposed_content": "---\nid: X\n---\n"})
    assert content.status_code == 422
    assert _rows(c) == []
    xss = "<img src=x onerror=alert(1)> **жирный** [ссылка](javascript:alert(1))"
    ok = _confirm(c, "AUD-G1-R", base=base, policy=pol, reviewed_at=None, reason=xss)
    assert ok.status_code == 201, ok.text
    p = ok.json()
    session_user = c.get("/api/session").json()["user"]["user_id"]
    assert p["author"] == session_user
    assert p["base_revision"] == base
    assert p["reason"] == f"Подтверждение актуальности: проверено {NEW} (было 2026-11-02). Причина: {xss}"
    print("XSS_REASON_STORED_VERBATIM", p["reason"])


def test_repro_reason_of_one_visible_character_is_accepted(make_client, workspace) -> None:
    """Spec: «что проверено (обязательно, от 3 до 1500 символов)». Asserts the current (lenient) behaviour."""
    write_doc(workspace, "AUD-G1-R1.md", doc("AUD-G1-R1", "# Тест\n\nСинтетический текст причины.\n", extra="importance: t1\n"))
    c = make_client()
    r = _confirm(c, "AUD-G1-R1", reason="  a")
    print("ONE_CHAR_REASON", r.status_code, r.json().get("reason"))
    assert r.status_code == 201


def test_repro_backdating_the_review_date_is_accepted(make_client, workspace) -> None:
    """A «confirmation» that moves the documented review date BACKWARDS (making the document overdue)."""
    write_doc(workspace, "AUD-G1-BK.md", doc("AUD-G1-BK", "# Тест\n\nСинтетический текст даты назад.\n",
                                             reviewed_at="2026-11-20", extra="importance: t1\n"))
    c = make_client()
    r = _confirm(c, "AUD-G1-BK", reviewed_at="2000-01-01")
    print("BACKDATE", r.status_code, r.json().get("reason", r.text)[:120])
    assert r.status_code == 201


# ---------------------------------------------------------------- A-G1-07 never mutates status / importance
def test_reads_write_nothing_and_confirm_keeps_status_and_importance(make_client, workspace, tmp_path) -> None:
    write_doc(workspace, "AUD-G1-S.md", doc("AUD-G1-S", "# Тест\n\nСинтетический текст статуса.\n",
                                            reviewed_at="2020-01-01", extra="importance: t1\n"))
    write_doc(workspace, "AUD-G1-SI.md", doc("AUD-G1-SI", "# Тест\n\nСинтетический текст на ревью.\n", status="in_review",
                                             reviewed_at="2020-01-01", extra="importance: t3\n"))
    c = make_client()
    c.get("/api/documents")  # warm-up (first index build)
    ws_before, db_before = tree_hash(workspace), sqlite_dump(tmp_path / "workspace" / "app_state.sqlite3")
    for url in ("/api/documents?needs_review=true", "/api/documents?sort=next_review",
                "/api/documents?freshness_reason=review_deadline_passed", "/api/documents/tree",
                "/api/documents/AUD-G1-S", "/api/documents/AUD-G1-S/freshness", "/api/documents/AUD-G1-SI/freshness"):
        assert c.get(url).status_code == 200, url
    assert tree_hash(workspace) == ws_before
    assert sqlite_dump(tmp_path / "workspace" / "app_state.sqlite3") == db_before
    for doc_id, status, level in (("AUD-G1-S", "approved", "t1"), ("AUD-G1-SI", "in_review", "t3")):
        d = _doc(c, doc_id)
        assert (d["status"], d["importance"], d["freshness"]["state"]) == (status, level, "overdue_for_review")
        r = _confirm(c, doc_id)
        assert r.status_code == 201, r.text
        after = load_frontmatter(split_frontmatter(r.json()["proposed_content"])[0])
        assert (after["status"], after["importance"]) == (status, level)
        assert r.json()["importance"] == level
        assert _doc(c, doc_id)["reviewed_at"] == "2020-01-01"  # nothing counts before merge + sync
    assert tree_hash(workspace) == ws_before


def test_confirm_on_invalid_importance_keeps_the_value(make_client, workspace) -> None:
    write_doc(workspace, "AUD-G1-IV.md", doc("AUD-G1-IV", "# Тест\n\nСинтетический текст неверного уровня.\n",
                                             extra="importance: T1\n"))
    c = make_client()
    r = _confirm(c, "AUD-G1-IV")
    assert r.status_code == 201, r.text
    p = r.json()
    assert "importance: T1\n" in p["proposed_content"]  # never «fixed» or invented
    errors = [i["code"] for i in p["validation"] if i["severity"] == "error"]
    ready = c.post(f"/api/drafts/{p['id']}/mark-ready")
    print("INVALID_IMPORTANCE_CONFIRM errors=", errors, "can_mark_ready=", p["can_mark_ready"], "ready=", ready.status_code)


# ---------------------------------------------------------------- A-CROSS-07 legacy documents unchanged
def test_legacy_core_documents_read_with_g1(make_client, workspace) -> None:
    c = make_client()
    items = c.get("/api/documents?size=100").json()["items"]
    assert len(items) == 9
    for it in items:
        f = it["freshness"]
        assert it["importance"] is None and f["state"] in ("needs_classification", "never_reviewed", "not_applicable",
                                                            "deprecated_document", "review_date_invalid")
        assert f["next_review_at"] is None
        # legacy review_state is unchanged for legacy documents (no future dates in the core fixtures)
        if f["reviewed_at"] and date.fromisoformat(f["reviewed_at"]) <= TEST_TODAY:
            stale = (TEST_TODAY - date.fromisoformat(f["reviewed_at"])).days > 180
            if it["status"] in ("approved", "in_review"):
                assert it["review_state"] == ("stale" if stale else "ok")
