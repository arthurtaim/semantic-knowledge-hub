"""DEF-M12-001 (P1): a revision is attributed to a merge request only when GitLab ITSELF shows it is part of that MR —
its merge commit, its squash commit, or one of its own commits (`GET .../commits/:sha/merge_requests`). Equal text is
never such evidence: a direct commit with the proposal's text, another MR's commit with the same text, a rename or a
change-and-revert between the merge and «Проверить статус» stay unattributed (`not_verified`), and the API detail of the
proposal never names such a commit as its `merged_revision`. Merge methods: merge commit, squash, fast-forward.
GitLab TEST DOUBLE only (tests/support/gitlab_mock.py), synthetic documents."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.domain.models import UserContext
from tests.support.gitlab_env import BASE_URL, Env

NOT_VERIFIED = "Для этой ревизии не удалось подтвердить связь с MR."
DOC_ID = "SEM-ARCH-001"
PATH = "docs/SEM-ARCH-001.md"


def _mock(env: Env) -> TestClient:
    return TestClient(env.mock, base_url=BASE_URL)


def _commit(env: Env, path: str, content: str | None, branch: str = "main") -> str:
    body: dict[str, Any] = {"branch": branch, "path": path, "message": "direct commit (not through an MR)"}
    if content is None:
        body["delete"] = True
    else:
        body["content"] = content
    response = _mock(env).post("/__mock__/commit", json=body)
    assert response.status_code == 200, response.text
    return str(response.json()["id"])


def _proposal(env: Env, text: str, reason: str = "Синтетическая правка DEF-M12-001") -> dict[str, Any]:
    doc = env.doc(DOC_ID)
    response = env.client.post(
        "/api/drafts",
        json={
            "document_id": DOC_ID,
            "base_revision": doc["revision"],
            "proposed_content": text,
            "reason": reason,
        },
    )
    assert response.status_code == 201, response.text
    draft: dict[str, Any] = response.json()
    env.ready(draft["id"])
    assert env.submit(draft["id"]).status_code == 200
    return draft


def _iid(env: Env, draft_id: str) -> str:
    return str(env.detail(draft_id)["merge_request"]["iid"])


def _merge(env: Env, iid: str, **strategy: Any) -> None:
    response = _mock(env).post(f"/__mock__/merge-requests/{iid}/merge", json=strategy)
    assert response.status_code == 200, response.text


def _refresh(env: Env, draft_id: str) -> dict[str, Any]:
    response = env.client.post(f"/api/drafts/{draft_id}/refresh-status")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def _current(env: Env) -> dict[str, Any]:
    response = env.client.get(f"/api/documents/{DOC_ID}/decisions")
    assert response.status_code == 200, response.text
    current: dict[str, Any] = response.json()["current_revision"]
    return current


def _gitlab_shas(env: Env, iid: str) -> set[str]:
    """What GitLab (the double) relates to the MR: its own commits, its merge and squash commits."""
    mr = next(m for m in env.state.mrs if str(m["iid"]) == iid)
    proof = {mr["merge_commit_sha"], mr["squash_commit_sha"]} - {None}
    return set(mr.get("commit_shas", [])) | proof


def _text(env: Env, marker: str) -> str:
    return str(env.doc(DOC_ID)["raw"]).rstrip("\n") + f"\n\n{marker}\n"


def _approvals(env: Env, revision: str) -> dict[Any, Any]:
    container = env.client.app.state.container  # type: ignore[attr-defined]
    user = UserContext(user_id="demo", display_name="demo", roles=[], is_demo=True)
    result: dict[Any, Any] = env.client.portal.call(  # type: ignore[union-attr]
        container.proposals.merged_approvals, user, [(DOC_ID, revision)]
    )
    return result


def _not_attributed(env: Env, detail: dict[str, Any], revision: str) -> None:
    assert detail["status"] == "merged"
    assert detail["merged_revision"] is None and detail["synced_at"]
    assert detail["source_document_state"] == "changed_after_merge"
    current = _current(env)
    assert current["revision"] == revision
    assert current["state"] == "not_verified" and current["note"] == NOT_VERIFIED
    assert current["merge_request_url"] is None and current["proposed_by"] is None
    assert _approvals(env, revision) == {}


# --- what must NOT be attributed -------------------------------------------------------------------------------------


def test_def001_direct_commit_with_the_open_mrs_text_then_the_merge_is_not_that_mr(gitlab: Env) -> None:
    text = _text(gitlab, "Текст открытого MR.")
    draft = _proposal(gitlab, text)
    iid = _iid(gitlab, draft["id"])
    direct = _commit(gitlab, PATH, text)  # the same text lands directly while the MR is open
    _merge(gitlab, iid)  # now a no-op for this file
    assert direct not in _gitlab_shas(gitlab, iid)
    _not_attributed(gitlab, _refresh(gitlab, draft["id"]), direct)


def test_def001_reviewer_amends_the_mr_then_the_original_text_is_pushed_directly(gitlab: Env) -> None:
    text = _text(gitlab, "Исходный текст предложения.")
    draft = _proposal(gitlab, text)
    iid = _iid(gitlab, draft["id"])
    source = gitlab.detail(draft["id"])["merge_request"]["source_branch"]
    _commit(gitlab, PATH, text.replace("Исходный текст", "Текст, исправленный ревьюером"), branch=source)
    _merge(gitlab, iid)  # the MR merged the reviewer's text, never the proposal's
    direct = _commit(gitlab, PATH, text)  # someone pushes the unamended proposal text directly
    _not_attributed(gitlab, _refresh(gitlab, draft["id"]), direct)


def test_def001_change_and_revert_between_the_merge_and_the_refresh(gitlab: Env) -> None:
    text = _text(gitlab, "Текст MR.")
    draft = _proposal(gitlab, text)
    _merge(gitlab, _iid(gitlab, draft["id"]))
    _commit(gitlab, PATH, text + "\nВременная правка.\n")
    revert = _commit(gitlab, PATH, text)
    _not_attributed(gitlab, _refresh(gitlab, draft["id"]), revert)


def test_def001_rename_between_the_merge_and_the_refresh(gitlab: Env) -> None:
    text = _text(gitlab, "Текст MR до переименования.")
    draft = _proposal(gitlab, text)
    _merge(gitlab, _iid(gitlab, draft["id"]))
    moved = _commit(gitlab, "docs/moved/SEM-ARCH-001-renamed.md", text)
    _commit(gitlab, PATH, None)
    assert gitlab.doc(DOC_ID)["path"].endswith("SEM-ARCH-001-renamed.md")
    _not_attributed(gitlab, _refresh(gitlab, draft["id"]), moved)


def test_def001_the_amended_mrs_own_commit_with_another_text_is_not_the_proposal(gitlab: Env) -> None:
    text = _text(gitlab, "Предложенный текст.")
    draft = _proposal(gitlab, text)
    iid = _iid(gitlab, draft["id"])
    source = gitlab.detail(draft["id"])["merge_request"]["source_branch"]
    amended = _commit(gitlab, PATH, text + "\nДополнение ревьюера в MR.\n", branch=source)
    _merge(gitlab, iid)
    assert amended in _gitlab_shas(gitlab, iid)  # the MR's own commit — but not the proposed text
    detail = _refresh(gitlab, draft["id"])
    assert detail["merged_revision"] is None
    assert _current(gitlab)["state"] == "not_verified"


def _two_identical(gitlab: Env) -> tuple[dict[str, Any], dict[str, Any], str, str]:
    text = _text(gitlab, "Одинаковый текст двух предложений.")
    first = _proposal(gitlab, text, reason="Первое предложение")
    second = _proposal(gitlab, text, reason="Второе предложение")
    ia, ib = _iid(gitlab, first["id"]), _iid(gitlab, second["id"])
    _merge(gitlab, ia)
    _merge(gitlab, ib)  # a no-op for the file: the revision stays the first MR's commit
    return first, second, ia, ib


def test_def001_the_second_identical_mr_never_takes_the_first_mrs_commit(gitlab: Env) -> None:
    first, second, ia, ib = _two_identical(gitlab)
    revision = gitlab.doc(DOC_ID)["revision"]
    assert revision in _gitlab_shas(gitlab, ia) and revision not in _gitlab_shas(gitlab, ib)
    later = _refresh(gitlab, second["id"])
    assert later["merged_revision"] is None
    # the first MR's sync never ran: nothing is claimed yet
    assert _current(gitlab)["state"] == "not_verified"
    # the first MR proves its own commit — but two merged MRs carry exactly this text: who proposed it is ambiguous
    earlier = _refresh(gitlab, first["id"])
    assert earlier["merged_revision"] == revision
    assert _current(gitlab)["state"] == "not_verified"


def test_def001_only_the_first_identical_mr_refreshed_is_attributed_to_it(gitlab: Env) -> None:
    first, _second, ia, _ib = _two_identical(gitlab)
    detail = _refresh(gitlab, first["id"])
    current = _current(gitlab)
    assert detail["merged_revision"] == current["revision"]
    assert current["revision"] in _gitlab_shas(gitlab, ia)
    assert current["state"] == "verified_merge_request" and current["proposal_id"] == first["id"]


def test_def001_a_commit_gitlab_relates_to_two_merged_mrs_is_attributed_to_neither(gitlab: Env) -> None:
    text = _text(gitlab, "Коммит, который GitLab относит к двум MR.")
    draft = _proposal(gitlab, text)
    iid = _iid(gitlab, draft["id"])
    _merge(gitlab, iid)
    revision = gitlab.doc(DOC_ID)["revision"]
    mine = next(m for m in gitlab.state.mrs if str(m["iid"]) == iid)
    other = {**mine, "iid": 99, "id": 9099, "source_branch": "feature/built-on-top", "merge_commit_sha": None}
    other["commit_shas"] = [revision]  # e.g. another branch built on top of this MR's branch, also merged
    gitlab.state.mrs.append(other)
    detail = _refresh(gitlab, draft["id"])
    assert detail["merged_revision"] is None
    assert _current(gitlab)["state"] == "not_verified"


# --- what MUST still be attributed: the three merge methods ------------------------------------------------------


def _attributed(gitlab: Env, draft: dict[str, Any], iid: str) -> dict[str, Any]:
    detail = _refresh(gitlab, draft["id"])
    current = _current(gitlab)
    assert detail["merged_revision"] == current["revision"] == gitlab.doc(DOC_ID)["revision"]
    assert detail["source_document_state"] == "updated_by_this_proposal"
    assert current["revision"] in _gitlab_shas(gitlab, iid)
    assert current["state"] == "verified_merge_request" and current["proposal_id"] == draft["id"]
    assert current["proposed_by"] == draft["author"] and current["approved_by"] is None
    return current


def test_def001_merge_commit_method_attributes_the_mrs_own_commit(gitlab: Env) -> None:
    draft = _proposal(gitlab, _text(gitlab, "Слито merge-коммитом."))
    iid = _iid(gitlab, draft["id"])
    _merge(gitlab, iid)
    current = _attributed(gitlab, draft, iid)
    mr = next(m for m in gitlab.state.mrs if str(m["iid"]) == iid)
    assert current["revision"] in mr["commit_shas"] and mr["merge_commit_sha"]


def test_def001_squash_merge_attributes_the_squash_commit(gitlab: Env) -> None:
    draft = _proposal(gitlab, _text(gitlab, "Слито со squash."))
    iid = _iid(gitlab, draft["id"])
    _merge(gitlab, iid, squash=True)
    current = _attributed(gitlab, draft, iid)
    mr = next(m for m in gitlab.state.mrs if str(m["iid"]) == iid)
    assert current["revision"] == mr["squash_commit_sha"] and current["revision"] not in mr["commit_shas"]


def test_def001_fast_forward_attributes_the_mrs_commit_without_a_merge_commit(gitlab: Env) -> None:
    draft = _proposal(gitlab, _text(gitlab, "Слито fast-forward."))
    iid = _iid(gitlab, draft["id"])
    _merge(gitlab, iid, method="ff")
    mr = next(m for m in gitlab.state.mrs if str(m["iid"]) == iid)
    assert mr["merge_commit_sha"] is None and mr["squash_commit_sha"] is None
    current = _attributed(gitlab, draft, iid)
    assert current["revision"] in mr["commit_shas"]


def test_def001_fast_forward_with_squash_attributes_the_squash_commit(gitlab: Env) -> None:
    draft = _proposal(gitlab, _text(gitlab, "Слито fast-forward со squash."))
    iid = _iid(gitlab, draft["id"])
    _merge(gitlab, iid, method="ff", squash=True)
    mr = next(m for m in gitlab.state.mrs if str(m["iid"]) == iid)
    assert mr["merge_commit_sha"] is None
    assert _attributed(gitlab, draft, iid)["revision"] == mr["squash_commit_sha"]


def test_def001_without_any_gitlab_evidence_nothing_is_attributed(gitlab: Env) -> None:
    """GitLab answers, but its data names no MR for the commit (e.g. the commit list is not available to it): the
    revision is not attributed — the text alone proves nothing."""
    draft = _proposal(gitlab, _text(gitlab, "Без данных GitLab о коммитах MR."))
    iid = _iid(gitlab, draft["id"])
    _merge(gitlab, iid)
    mr = next(m for m in gitlab.state.mrs if str(m["iid"]) == iid)
    mr["commit_shas"], mr["merge_commit_sha"] = [], None
    detail = _refresh(gitlab, draft["id"])
    assert detail["merged_revision"] is None and detail["source_document_state"] == "changed_after_merge"
    assert _current(gitlab)["state"] == "not_verified"


def test_def001_evidence_lookup_failure_alone_keeps_the_sync_pending(gitlab: Env) -> None:
    draft = _proposal(gitlab, _text(gitlab, "Сбой только при проверке коммита."))
    iid = _iid(gitlab, draft["id"])
    _merge(gitlab, iid)
    mr = next(m for m in gitlab.state.mrs if str(m["iid"]) == iid)
    # GitLab answers the MR state, but not «which MRs contain this commit»: the sync is not decided, nothing guessed
    gitlab.fault("GET", f"/repository/commits/{mr['commit_shas'][0]}/merge_requests", status=503, times=50)
    first = _refresh(gitlab, draft["id"])
    assert first["status"] == "merged" and first["merged_revision"] is None and first["synced_at"] is None
    assert first["source_document_state"] == "merged_pending_sync" and first["can_refresh_status"] is True
    assert _current(gitlab)["state"] == "not_verified"
    gitlab.state.faults.clear()
    _attributed(gitlab, draft, iid)


def test_def001_the_test_double_refuses_a_fast_forward_that_needs_a_rebase(gitlab: Env) -> None:
    draft = _proposal(gitlab, _text(gitlab, "Ветка MR отстала от main."))
    iid = _iid(gitlab, draft["id"])
    _commit(gitlab, "notes/other.md", "# Другой файл вне базы знаний\n")
    response = _mock(gitlab).post(f"/__mock__/merge-requests/{iid}/merge", json={"method": "ff"})
    assert response.status_code == 406
    assert next(m for m in gitlab.state.mrs if str(m["iid"]) == iid)["state"] == "opened"
