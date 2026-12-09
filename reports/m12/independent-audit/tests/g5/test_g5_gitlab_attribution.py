"""A-G5-01..04 on the in-process GitLab TEST DOUBLE: revision <-> MR attribution of «История решений».
Tests assert the CORRECT behaviour (a failing test = a defect), unless named test_repro_*."""

from __future__ import annotations

from audit_fx import act_as, as_reader, doc
from g5_helpers import (
    NOT_VERIFIED,
    close_mr,
    dump,
    hist,
    merge_mr,
    mr_commit_shas,
    mr_of,
    propose,
    put_file,
    refresh,
    seed,
    submit,
)
from tests.support.gitlab_env import Env

BASE = "# Документ\n\nСинтетический текст аудитора.\n"


def _text(doc_id: str, marker: str) -> str:
    return doc(doc_id, BASE + f"\n{marker}\n")


# --- A-G5-01: the positive path --------------------------------------------------------------------------------------


def test_a01_exact_merge_is_attributed_with_proposer_and_no_approver(gitlab: Env) -> None:
    seed(gitlab, "AUD-G5-A01", BASE)
    d = propose(gitlab, "AUD-G5-A01", _text("AUD-G5-A01", "Правка через MR."))
    submit(gitlab, d["id"])
    mr = mr_of(gitlab, d["id"])
    merge_mr(gitlab, mr["iid"])
    det = refresh(gitlab, d["id"])
    assert det["status"] == "merged" and det["merged_revision"]
    h = hist(gitlab.client, "AUD-G5-A01")
    cur = h["current_revision"]
    assert cur["state"] == "verified_merge_request", cur
    assert cur["revision"] == det["merged_revision"] == h["revision"]
    assert cur["revision"] in mr_commit_shas(gitlab, mr["iid"])  # GitLab's own evidence agrees
    assert cur["merge_request_url"] == mr["url"]
    assert cur["proposal_id"] == d["id"]
    assert cur["proposed_by"] == d["author"]
    assert cur["approved_by"] is None
    assert cur["revision_date"] is not None
    assert h["source"] == "gitlab" and h["mode"] == "read_only"


def test_a01_reader_who_cannot_see_the_document_gets_404_and_no_mr(gitlab: Env) -> None:
    seed(gitlab, "AUD-G5-A01B", BASE)
    d = propose(gitlab, "AUD-G5-A01B", _text("AUD-G5-A01B", "Скрытая правка."))
    submit(gitlab, d["id"])
    merge_mr(gitlab, mr_of(gitlab, d["id"])["iid"])
    refresh(gitlab, d["id"])
    ident = as_reader(gitlab.client, "aud-bob", {"AUD-G5-A01B"})
    r_hidden = gitlab.client.get("/api/documents/AUD-G5-A01B/decisions")
    r_missing = gitlab.client.get("/api/documents/AUD-G5-NEVER/decisions")
    assert r_hidden.status_code == r_missing.status_code == 404
    jh, jm = r_hidden.json(), r_missing.json()
    jh.pop("request_id", None), jm.pop("request_id", None)
    # body identical up to the id in the message
    assert dump(jh).replace("AUD-G5-A01B", "X") == dump(jm).replace("AUD-G5-NEVER", "X")
    # the service seam: no approval for a reader whose snapshot lacks the document
    container = gitlab.client.app.state.container
    rev = gitlab.state.last_commit_for(gitlab.state.branches["main"], "docs/AUD-G5-A01B.md")
    got = gitlab.client.portal.call(container.proposals.merged_approvals, ident.current, [("AUD-G5-A01B", rev)])
    assert got == {}
    act_as(ident, "aud-carol")  # another reader who sees it: the merged UPDATE draft is readable (DEF-36 policy)
    assert hist(gitlab.client, "AUD-G5-A01B")["current_revision"]["state"] == "verified_merge_request"


# --- A-G5-02: lookalikes, closed MRs, direct commits ---------------------------------------------------------------


def test_a02_closed_mr_is_no_claim(gitlab: Env) -> None:
    seed(gitlab, "AUD-G5-C1", BASE)
    d = propose(gitlab, "AUD-G5-C1", _text("AUD-G5-C1", "Закрытый MR."))
    submit(gitlab, d["id"])
    iid = mr_of(gitlab, d["id"])["iid"]
    close_mr(gitlab, iid)
    det = refresh(gitlab, d["id"])
    assert det["status"] == "rejected"
    h = hist(gitlab.client, "AUD-G5-C1")
    assert h["current_revision"]["state"] == "not_verified"
    assert h["current_revision"]["note"] == NOT_VERIFIED
    assert f"merge_requests/{iid}" not in dump(h)


def test_a02_direct_commit_with_the_text_of_a_closed_mr_is_no_claim(gitlab: Env) -> None:
    seed(gitlab, "AUD-G5-C2", BASE)
    text = _text("AUD-G5-C2", "Текст закрытого MR.")
    d = propose(gitlab, "AUD-G5-C2", text)
    submit(gitlab, d["id"])
    iid = mr_of(gitlab, d["id"])["iid"]
    put_file(gitlab, "docs/AUD-G5-C2.md", text, message="same text pushed directly")
    close_mr(gitlab, iid)
    refresh(gitlab, d["id"])
    h = hist(gitlab.client, "AUD-G5-C2")
    assert h["current_revision"]["state"] == "not_verified", h["current_revision"]
    assert f"merge_requests/{iid}" not in dump(h)


def test_a02_direct_commit_after_merge_does_not_inherit_the_mr(gitlab: Env) -> None:
    seed(gitlab, "AUD-G5-C3", BASE)
    text = _text("AUD-G5-C3", "Слито через MR.")
    d = propose(gitlab, "AUD-G5-C3", text)
    submit(gitlab, d["id"])
    merge_mr(gitlab, mr_of(gitlab, d["id"])["iid"])
    refresh(gitlab, d["id"])
    assert hist(gitlab.client, "AUD-G5-C3")["current_revision"]["state"] == "verified_merge_request"
    put_file(gitlab, "docs/AUD-G5-C3.md", text + "\nПрямая правка.\n")
    h = hist(gitlab.client, "AUD-G5-C3")
    assert h["current_revision"]["state"] == "not_verified" and h["current_revision"]["merge_request_url"] is None
    # ...and reverting the direct change by another direct commit (same text as the MR) is a NEW revision: no MR
    put_file(gitlab, "docs/AUD-G5-C3.md", text, message="direct revert")
    h = hist(gitlab.client, "AUD-G5-C3")
    assert h["current_revision"]["state"] == "not_verified", h["current_revision"]


def test_a02_lookalike_mr_same_reason_different_text_never_attributed(gitlab: Env) -> None:
    seed(gitlab, "AUD-G5-C4", BASE)
    text1 = _text("AUD-G5-C4", "Первая правка.")
    d1 = propose(gitlab, "AUD-G5-C4", text1, reason="Одинаковая причина и заголовок MR")
    submit(gitlab, d1["id"])
    iid1 = mr_of(gitlab, d1["id"])["iid"]
    merge_mr(gitlab, iid1)
    refresh(gitlab, d1["id"])
    # a lookalike: same reason (MR title), different text, merged; then a direct commit restores text1
    d2 = propose(gitlab, "AUD-G5-C4", _text("AUD-G5-C4", "Вторая правка."), reason="Одинаковая причина и заголовок MR")
    submit(gitlab, d2["id"])
    iid2 = mr_of(gitlab, d2["id"])["iid"]
    merge_mr(gitlab, iid2)
    refresh(gitlab, d2["id"])
    cur = hist(gitlab.client, "AUD-G5-C4")["current_revision"]
    assert cur["state"] == "verified_merge_request" and cur["proposal_id"] == d2["id"]
    put_file(gitlab, "docs/AUD-G5-C4.md", text1, message="direct restore of the first text")
    h = hist(gitlab.client, "AUD-G5-C4")
    assert h["current_revision"]["state"] == "not_verified", h["current_revision"]


def test_a02_gitlab_side_edit_in_the_mr_is_not_attributed(gitlab: Env) -> None:
    seed(gitlab, "AUD-G5-C5", BASE)
    text = _text("AUD-G5-C5", "Предложенный текст.")
    d = propose(gitlab, "AUD-G5-C5", text)
    submit(gitlab, d["id"])
    mr = mr_of(gitlab, d["id"])
    # the reviewer edits the file in the MR (a commit on the source branch) before merging
    put_file(gitlab, "docs/AUD-G5-C5.md", text + "\nПравка ревьюера в MR.\n", branch=mr["source_branch"])
    merge_mr(gitlab, mr["iid"])
    det = refresh(gitlab, d["id"])
    assert det["status"] == "merged"
    h = hist(gitlab.client, "AUD-G5-C5")
    assert h["current_revision"]["state"] == "not_verified", h["current_revision"]


def test_a02_direct_commit_with_the_text_of_an_open_mr_then_mr_merged_is_not_that_mr(gitlab: Env) -> None:
    """The open MR's text is pushed DIRECTLY to main; later the (now no-op) MR is merged. The current revision is the
    direct commit (GitLab: the MR does not contain it) — it must not be shown as «Слита через» this MR."""
    seed(gitlab, "AUD-G5-C6", BASE)
    text = _text("AUD-G5-C6", "Текст открытого MR.")
    d = propose(gitlab, "AUD-G5-C6", text)
    submit(gitlab, d["id"])
    iid = mr_of(gitlab, d["id"])["iid"]
    direct = put_file(gitlab, "docs/AUD-G5-C6.md", text, message="same text pushed directly while MR is open")
    merge_mr(gitlab, iid)
    det = refresh(gitlab, d["id"])
    h = hist(gitlab.client, "AUD-G5-C6")
    cur = h["current_revision"]
    assert cur["revision"] == direct  # the document's revision IS the direct commit
    assert direct not in mr_commit_shas(gitlab, iid)  # GitLab's own evidence: the MR does not contain it
    assert cur["state"] == "not_verified", cur
    assert det["merged_revision"] != direct, "the direct commit was recorded as the MR's merged revision"


def test_a02_direct_changes_between_merge_and_refresh_ending_in_the_same_text(gitlab: Env) -> None:
    """MR merged (commit c1). Before SKH refreshes, two direct commits change and restore the text (c3). The refresh
    must not record c3 (a direct commit) as the MR's merged revision."""
    seed(gitlab, "AUD-G5-C7", BASE)
    text = _text("AUD-G5-C7", "Текст MR.")
    d = propose(gitlab, "AUD-G5-C7", text)
    submit(gitlab, d["id"])
    iid = mr_of(gitlab, d["id"])["iid"]
    merge_mr(gitlab, iid)
    put_file(gitlab, "docs/AUD-G5-C7.md", text + "\nВременная правка.\n", message="direct change")
    c3 = put_file(gitlab, "docs/AUD-G5-C7.md", text, message="direct revert")
    det = refresh(gitlab, d["id"])
    cur = hist(gitlab.client, "AUD-G5-C7")["current_revision"]
    assert cur["revision"] == c3 and c3 not in mr_commit_shas(gitlab, iid)
    assert cur["state"] == "not_verified", cur
    assert det["merged_revision"] != c3, "a direct commit was recorded as the MR's merged revision"


def test_a02_rename_between_merge_and_refresh_is_not_the_mr(gitlab: Env) -> None:
    """Spec §3: a rename on GitLab is a new commit/revision and the old MR is no longer attributed. Here the rename
    (direct commits) lands between the MR merge and SKH's status refresh."""
    seed(gitlab, "AUD-G5-C8", BASE)
    text = _text("AUD-G5-C8", "Текст MR до переименования.")
    d = propose(gitlab, "AUD-G5-C8", text)
    submit(gitlab, d["id"])
    iid = mr_of(gitlab, d["id"])["iid"]
    merge_mr(gitlab, iid)
    created = put_file(gitlab, "docs/renamed/AUD-G5-C8-new.md", text, message="rename: add new path")
    put_file(gitlab, "docs/AUD-G5-C8.md", None, message="rename: drop old path")
    det = refresh(gitlab, d["id"])
    h = hist(gitlab.client, "AUD-G5-C8")
    assert gitlab.doc("AUD-G5-C8")["path"].endswith("AUD-G5-C8-new.md")
    assert h["current_revision"]["revision"] == created and created not in mr_commit_shas(gitlab, iid)
    assert h["current_revision"]["state"] == "not_verified", h["current_revision"]
    assert det["merged_revision"] != created


def test_a02_rename_after_sync_drops_the_mr_but_keeps_history_by_id(gitlab: Env) -> None:
    seed(gitlab, "AUD-G5-C9", BASE, extra="relations:\n  supersedes: [SEM-ARCH-001]\n")
    text = doc("AUD-G5-C9", BASE + "\nПравка.\n", extra="relations:\n  supersedes: [SEM-ARCH-001]\n")
    d = propose(gitlab, "AUD-G5-C9", text)
    submit(gitlab, d["id"])
    merge_mr(gitlab, mr_of(gitlab, d["id"])["iid"])
    refresh(gitlab, d["id"])
    before = hist(gitlab.client, "AUD-G5-C9")
    assert before["current_revision"]["state"] == "verified_merge_request"
    put_file(gitlab, "docs/moved/AUD-G5-C9.md", text)
    put_file(gitlab, "docs/AUD-G5-C9.md", None)
    after = hist(gitlab.client, "AUD-G5-C9")
    assert after["document_id"] == "AUD-G5-C9"
    assert [e["kind"] for e in after["events"]] == [e["kind"] for e in before["events"]] == ["supersedes"]
    assert after["current_revision"]["state"] == "not_verified"


# --- A-G5-03: two merged proposals with the same text --------------------------------------------------------------


def _two_identical(gitlab: Env, doc_id: str) -> tuple[dict, dict, str, str, str]:
    seed(gitlab, doc_id, BASE)
    text = _text(doc_id, "Одинаковый текст двух предложений.")
    a = propose(gitlab, doc_id, text, reason="Пользователь A")
    submit(gitlab, a["id"])
    b = propose(gitlab, doc_id, text, reason="Пользователь B")
    submit(gitlab, b["id"])
    ia, ib = mr_of(gitlab, a["id"])["iid"], mr_of(gitlab, b["id"])["iid"]
    merge_mr(gitlab, ia)
    merge_mr(gitlab, ib)
    return a, b, ia, ib, text


def test_a03_two_identical_merged_proposals_both_refreshed_are_unknown(gitlab: Env) -> None:
    a, b, ia, ib, _ = _two_identical(gitlab, "AUD-G5-D1")
    refresh(gitlab, a["id"])
    refresh(gitlab, b["id"])
    cur = hist(gitlab.client, "AUD-G5-D1")["current_revision"]
    assert cur["state"] == "not_verified", cur


def test_a03_two_identical_merged_proposals_only_the_later_refreshed_is_not_chosen(gitlab: Env) -> None:
    """MR A merged first (its commit is the file's revision); MR B (same text, no-op) merged second. Only B's status is
    refreshed (refresh is a manual action). The revision belongs to MR A — it must not be shown as merged through B."""
    a, b, ia, ib, _ = _two_identical(gitlab, "AUD-G5-D2")
    det_b = refresh(gitlab, b["id"])
    cur = hist(gitlab.client, "AUD-G5-D2")["current_revision"]
    assert cur["revision"] in mr_commit_shas(gitlab, ia)
    assert cur["revision"] not in mr_commit_shas(gitlab, ib)
    assert cur["state"] == "not_verified" or cur["proposal_id"] == a["id"], cur
    assert det_b["merged_revision"] != cur["revision"], "MR B recorded MR A's commit as its merged revision"


def test_a03_revert_and_reapply_attributes_the_latest_mr_only(gitlab: Env) -> None:
    seed(gitlab, "AUD-G5-D3", BASE)
    t1, t2 = _text("AUD-G5-D3", "Версия 1."), _text("AUD-G5-D3", "Версия 2.")
    ids = []
    for text in (t1, t2, t1):  # apply, change, re-apply the first text through three MRs
        d = propose(gitlab, "AUD-G5-D3", text)
        submit(gitlab, d["id"])
        merge_mr(gitlab, mr_of(gitlab, d["id"])["iid"])
        refresh(gitlab, d["id"])
        ids.append(d["id"])
    cur = hist(gitlab.client, "AUD-G5-D3")["current_revision"]
    assert cur["state"] == "verified_merge_request" and cur["proposal_id"] == ids[2], cur


# --- A-G5-04: the approver is never fabricated --------------------------------------------------------------------


def test_a04_approved_by_is_never_filled_from_gitlab_or_the_author(gitlab: Env) -> None:
    seed(gitlab, "AUD-G5-E1", BASE)
    d = propose(gitlab, "AUD-G5-E1", _text("AUD-G5-E1", "Правка."))
    submit(gitlab, d["id"])
    iid = mr_of(gitlab, d["id"])["iid"]
    # GitLab reports who merged and who authored (the double's MR json carries every extra key)
    mr = next(m for m in gitlab.state.mrs if str(m["iid"]) == str(iid))
    mr["merged_by"] = {"username": "aud-gl-merger", "name": "AUD GitLab Merger"}
    mr["author"] = {"username": "aud-gl-author", "name": "AUD GitLab Author"}
    merge_mr(gitlab, iid)
    refresh(gitlab, d["id"])
    h = hist(gitlab.client, "AUD-G5-E1")
    cur = h["current_revision"]
    assert cur["state"] == "verified_merge_request"
    assert cur["approved_by"] is None
    text = dump(h)
    assert "aud-gl-merger" not in text and "AUD GitLab Merger" not in text and "aud-gl-author" not in text
    assert cur["proposed_by"] == d["author"]
    assert set(cur) == {
        "revision", "revision_date", "state", "merge_request_url", "proposal_id", "proposed_by", "approved_by",
        "merge_synced_at", "note",
    }


# --- source unavailable: stale is said, a revoked token fails closed ------------------------------------------------


def test_gitlab_unreachable_is_stale_and_revoked_access_fails_closed(gitlab: Env) -> None:
    seed(gitlab, "AUD-G5-U1", BASE)
    d = propose(gitlab, "AUD-G5-U1", _text("AUD-G5-U1", "Правка."))
    submit(gitlab, d["id"])
    merge_mr(gitlab, mr_of(gitlab, d["id"])["iid"])
    refresh(gitlab, d["id"])
    assert hist(gitlab.client, "AUD-G5-U1")["source_stale"] is False
    gitlab.fault("GET", "/repository/branches/main", status=503, times=50)
    r = gitlab.client.get("/api/documents/AUD-G5-U1/decisions")
    assert r.status_code == 200, r.text
    h = r.json()
    assert h["source_stale"] is True and h["warnings"], h
    gitlab.state.faults.clear()
    gitlab.fault("GET", "/repository/branches/main", status=403, times=50)
    r = gitlab.client.get("/api/documents/AUD-G5-U1/decisions")
    print("REVOKED", r.status_code, r.text[:300])
    assert r.status_code in (403, 404, 502, 503), r.text
    assert "merge_requests" not in r.text
    gitlab.state.faults.clear()


def test_a02_reviewer_amended_mr_then_direct_push_of_the_unamended_text_is_not_that_mr(gitlab: Env) -> None:
    """The reviewer amends the proposal in GitLab (T -> T') and merges: the MR merged T', never T. Before SKH refreshes,
    someone pushes the ORIGINAL proposal text T directly to main. T was not merged through this MR at all."""
    seed(gitlab, "AUD-G5-C10", BASE)
    t = _text("AUD-G5-C10", "Исходный текст предложения (ревьюер его исправил).")
    d = propose(gitlab, "AUD-G5-C10", t)
    submit(gitlab, d["id"])
    mr = mr_of(gitlab, d["id"])
    put_file(gitlab, "docs/AUD-G5-C10.md", _text("AUD-G5-C10", "Исправлено ревьюером в MR."), branch=mr["source_branch"])
    merge_mr(gitlab, mr["iid"])
    main_after_merge = gitlab.state.commits[gitlab.state.branches["main"]].files["docs/AUD-G5-C10.md"]
    assert "Исправлено ревьюером" in main_after_merge  # the MR merged T', not T
    direct = put_file(gitlab, "docs/AUD-G5-C10.md", t, message="direct push of the unamended proposal text")
    det = refresh(gitlab, d["id"])
    cur = hist(gitlab.client, "AUD-G5-C10")["current_revision"]
    assert cur["revision"] == direct and direct not in mr_commit_shas(gitlab, mr["iid"])
    assert cur["state"] == "not_verified", cur
    assert det["merged_revision"] != direct
