"""DEF-M12-001, re-audit NEW-1 (P1): a proposals store written by an EARLIER build (main ad390be and before) holds
`merged_revision` values recorded by text equality alone — e.g. a reviewer amended the MR, then the original text was
pushed directly and «Проверить статус» recorded that direct commit as the draft's merge. Such a value carries no GitLab
proof, so after the upgrade it is never trusted:
- «История решений» never names that MR or the author for it (`not_verified`), `merged_approvals` returns nothing;
- the proposal detail does not show it as the draft's revision (`merged_revision` null, `merged_pending_sync`) and
  offers «Проверить статус в GitLab», which re-checks THAT revision against GitLab: proven → kept with its proof;
  not proven → it becomes an unproven claim (`changed_after_merge`, never attributed); GitLab silent → unchanged, retry;
- the store gains the proof column additively; old rows keep their data.
GitLab TEST DOUBLE only (tests/support/gitlab_mock.py), synthetic documents."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from app.services.proposals import ProposalStore
from tests.support.gitlab_env import Env
from tests.test_m12_def001_mr_attribution import (
    DOC_ID,
    NOT_VERIFIED,
    PATH,
    _approvals,
    _commit,
    _current,
    _gitlab_shas,
    _iid,
    _merge,
    _proposal,
    _refresh,
    _text,
)


def _as_written_by_an_earlier_build(env: Env, draft_id: str, revision: str) -> None:
    """What main ad390be stored after «Проверить статус» when the text matched: status `merged`, `merged_revision` =
    the document's revision, `synced_at` set — and nothing else (no proof, no unproven claim)."""
    store: Any = env.client.app.state.container.proposals._store  # type: ignore[attr-defined]
    with store._lock, store._conn:
        columns = {row[1] for row in store._conn.execute("PRAGMA table_info(proposals)")}
        assignments = [
            "status = 'merged'",
            "mr_state = 'merged'",
            "merged_revision = ?",
            "synced_at = COALESCE(synced_at, '2026-12-01T10:00:00+00:00')",
        ]
        assignments += [
            f"{name} = NULL" for name in ("unproven_revision", "merged_revision_proof") if name in columns
        ]
        # column names come from the fixed tuple above (the columns this build may lack), never from input
        sql = f"UPDATE proposals SET {', '.join(assignments)} WHERE id = ?"  # noqa: S608
        store._conn.execute(sql, (revision, draft_id))


def _row(env: Env, draft_id: str) -> Any:
    return env.client.app.state.container.proposals._store.get(draft_id)  # type: ignore[attr-defined]


def _actions(detail: dict[str, Any]) -> list[str]:
    return [event["action"] for event in detail["history"]]


def _legacy_pending(env: Env, draft_id: str, revision: str) -> None:
    """Fail closed until the re-check: never shown as GitLab-verified, never as the draft's revision."""
    current = _current(env)
    assert current["revision"] == revision
    assert current["state"] == "not_verified" and current["note"] == NOT_VERIFIED
    assert current["merge_request_url"] is None and current["proposed_by"] is None
    assert _approvals(env, revision) == {}
    detail = env.detail(draft_id)
    assert detail["status"] == "merged" and detail["merged_revision"] is None
    assert detail["source_document_state"] == "merged_pending_sync"
    assert detail["can_refresh_status"] is True


def _reviewer_amended_then_direct_restore(env: Env) -> tuple[dict[str, Any], str]:
    """The re-auditor's scenario: the reviewer amends the MR, the MR merges the reviewer's text, the proposal's text is
    then pushed directly. An earlier build recorded that direct commit as the draft's merge."""
    text = _text(env, "Текст предложения (старое хранилище).")
    draft = _proposal(env, text)
    iid = _iid(env, draft["id"])
    source = env.detail(draft["id"])["merge_request"]["source_branch"]
    _commit(env, PATH, text.replace("Текст предложения", "Текст ревьюера"), branch=source)
    _merge(env, iid)
    direct = _commit(env, PATH, text)
    assert direct not in _gitlab_shas(env, iid)
    _refresh(env, draft["id"])  # this build: nothing attributed
    _as_written_by_an_earlier_build(env, draft["id"], direct)
    return draft, direct


def test_new1_a_legacy_text_equality_row_is_never_shown_as_gitlab_verified(gitlab: Env) -> None:
    draft, direct = _reviewer_amended_then_direct_restore(gitlab)
    _legacy_pending(gitlab, draft["id"], direct)


def test_new1_the_status_check_re_checks_a_legacy_row_and_demotes_it_without_proof(gitlab: Env) -> None:
    draft, direct = _reviewer_amended_then_direct_restore(gitlab)
    detail = _refresh(gitlab, draft["id"])
    assert detail["merged_revision"] is None and detail["synced_at"]
    assert detail["source_document_state"] == "changed_after_merge"
    assert detail["can_refresh_status"] is False
    assert _actions(detail)[-1] == "merged_revision_not_confirmed"
    row = _row(gitlab, draft["id"])
    assert row["merged_revision"] is None and row["unproven_revision"] == direct
    current = _current(gitlab)
    assert current["state"] == "not_verified" and current["merge_request_url"] is None
    assert _approvals(gitlab, direct) == {}
    again = _refresh(gitlab, draft["id"])  # decided once: nothing is re-attributed later
    assert again["merged_revision"] is None and again["source_document_state"] == "changed_after_merge"


def _proven_merge_as_legacy(env: Env) -> tuple[dict[str, Any], str]:
    draft = _proposal(env, _text(env, "Слито merge-коммитом (старое хранилище)."))
    iid = _iid(env, draft["id"])
    _merge(env, iid)
    revision = str(env.doc(DOC_ID)["revision"])
    assert revision in _gitlab_shas(env, iid)
    _as_written_by_an_earlier_build(env, draft["id"], revision)  # as main stored it, before any refresh here
    return draft, revision


def test_new1_a_legacy_row_gitlab_does_prove_is_kept_after_the_re_check(gitlab: Env) -> None:
    draft, revision = _proven_merge_as_legacy(gitlab)
    _legacy_pending(gitlab, draft["id"], revision)
    detail = _refresh(gitlab, draft["id"])
    assert detail["merged_revision"] == revision
    assert detail["source_document_state"] == "updated_by_this_proposal"
    assert detail["can_refresh_status"] is False
    assert _actions(detail)[-1] == "merged_revision_confirmed"
    assert _row(gitlab, draft["id"])["merged_revision_proof"] == "merge_request_commit"
    current = _current(gitlab)
    assert current["state"] == "verified_merge_request" and current["proposal_id"] == draft["id"]
    assert current["proposed_by"] == draft["author"]


def test_new1_gitlab_failing_the_re_check_keeps_the_legacy_row_unverified(gitlab: Env) -> None:
    draft, revision = _proven_merge_as_legacy(gitlab)
    gitlab.fault("GET", f"/repository/commits/{revision}/merge_requests", status=503, times=50)
    detail = _refresh(gitlab, draft["id"])
    assert detail["merged_revision"] is None and detail["source_document_state"] == "merged_pending_sync"
    assert detail["can_refresh_status"] is True
    assert _row(gitlab, draft["id"])["merged_revision"] == revision  # not a verdict: kept for the next check
    assert _current(gitlab)["state"] == "not_verified"
    gitlab.state.faults.clear()
    assert _refresh(gitlab, draft["id"])["source_document_state"] == "updated_by_this_proposal"
    assert _current(gitlab)["state"] == "verified_merge_request"


def test_new1_a_fresh_attribution_records_its_proof(gitlab: Env) -> None:
    draft = _proposal(gitlab, _text(gitlab, "Слито со squash (новое хранилище)."))
    iid = _iid(gitlab, draft["id"])
    _merge(gitlab, iid, squash=True)
    detail = _refresh(gitlab, draft["id"])
    assert detail["source_document_state"] == "updated_by_this_proposal"
    assert _row(gitlab, draft["id"])["merged_revision_proof"] == "squash_commit"


# Columns of `proposals` in a store written by main ad390be (CREATE TABLE + its additive columns).
_MAIN_AD390BE_COLUMNS = (
    "external_url TEXT, branch_name TEXT, mr_iid TEXT, mr_state TEXT, mr_source_branch TEXT, mr_target_branch TEXT, "
    "mr_checked_at TEXT, submit_attempts INTEGER NOT NULL DEFAULT 0, last_attempt_at TEXT, error_code TEXT, "
    "error_message TEXT, uncertain INTEGER NOT NULL DEFAULT 0, operation TEXT NOT NULL DEFAULT 'update', "
    "template_id TEXT, template_version INTEGER, edit_version INTEGER NOT NULL DEFAULT 1, merged_revision TEXT, "
    "synced_at TEXT, client_request_id TEXT"
)


def test_new1_a_store_from_main_gains_the_proof_column_and_keeps_its_rows(tmp_path: Path) -> None:
    path = tmp_path / "app_state.sqlite3"
    conn = sqlite3.connect(path)
    with conn:
        conn.execute(
            "CREATE TABLE proposals (id TEXT PRIMARY KEY, document_id TEXT NOT NULL, document_title TEXT NOT NULL, "
            "document_path TEXT NOT NULL, source TEXT NOT NULL, base_revision TEXT NOT NULL, base_content TEXT NOT NULL, "
            "proposed_content TEXT NOT NULL, reason TEXT NOT NULL, origin TEXT NOT NULL, author TEXT NOT NULL, "
            "status TEXT NOT NULL, validation_json TEXT NOT NULL, additions INTEGER NOT NULL, deletions INTEGER NOT NULL, "
            f"review_comment TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, {_MAIN_AD390BE_COLUMNS})"
        )
        conn.execute(
            "INSERT INTO proposals (id, document_id, document_title, document_path, source, base_revision, base_content, "
            "proposed_content, reason, origin, author, status, validation_json, additions, deletions, created_at, "
            "updated_at, external_url, merged_revision, synced_at) VALUES ('p-legacy', 'SEM-X-001', 'X', 'x.md', "
            "'gitlab', 'r0', 'a', 'b', 'причина', 'manual', 'demo', 'merged', '[]', 1, 1, '2026-12-01T09:00:00+00:00', "
            "'2026-12-01T10:00:00+00:00', 'https://gitlab.mock.example/mr/1', 'r1', '2026-12-01T10:00:00+00:00')"
        )
    conn.close()
    store = ProposalStore(path)
    try:
        row = store.get("p-legacy")
        assert row is not None
        assert row["merged_revision"] == "r1" and row["merged_revision_proof"] is None
        assert row["unproven_revision"] is None and row["synced_at"]
        assert [r["id"] for r in store.merged_rows()] == [
            "p-legacy"
        ]  # still a claim on r1: nobody else is named
    finally:
        store.close()
