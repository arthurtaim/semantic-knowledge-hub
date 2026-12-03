"""Importance levels through the GitLab TEST DOUBLE (in-process, no network): a new document with a level and a level
change of an existing document reach GitLab as an ordinary Draft MR whose diff is exactly the metadata change, and the
value is in the catalog only after the confirmed merge and sync. Nothing here proves real-GitLab behaviour."""

from __future__ import annotations

import difflib
from typing import Any

from fastapi.testclient import TestClient

from tests.support.gitlab_env import BASE_URL, DOC, DOC_PATH, Env


def merge(env: Env, iid: int) -> None:
    response = TestClient(env.mock, base_url=BASE_URL).post(f"/__mock__/merge-requests/{iid}/merge")
    assert response.status_code == 200, response.text


def branch_file(env: Env, branch: str, path: str) -> str:
    return env.state.commits[env.state.branches[branch]].files[path]


def main_file(env: Env, path: str) -> str:
    return env.state.commits[env.state.branches["main"]].files[path]


def change_level(env: Env, importance: str | None, doc_id: str = DOC) -> dict[str, Any]:
    doc = env.doc(doc_id)
    response = env.client.post(
        f"/api/documents/{doc_id}/importance",
        json={
            "importance": importance,
            "reason": "Опорный документ команды",
            "base_revision": doc["revision"],
        },
    )
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


def submit(env: Env, proposal_id: str) -> dict[str, Any]:
    env.ready(proposal_id)
    response = env.submit(proposal_id)
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def test_mr_diff_is_exactly_the_importance_line_and_survives_merge_and_sync(gitlab: Env) -> None:
    before = main_file(gitlab, DOC_PATH)
    proposal = change_level(gitlab, "t2")
    submitted = submit(gitlab, proposal["id"])
    assert submitted["status"] == "submitted_to_gitlab"
    mr = gitlab.state.mrs[0]
    assert (
        "Важность: Не определён → T2 — Значимый" in mr["title"]
        and "Опорный документ команды" in mr["description"]
    )
    on_branch = branch_file(gitlab, submitted["branch_name"], DOC_PATH)
    diff = [
        line
        for line in difflib.unified_diff(before.split("\n"), on_branch.split("\n"), lineterm="", n=0)
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]
    assert diff == ["+importance: t2"]
    # not knowledge before the merge
    assert gitlab.doc()["importance"] is None
    merge(gitlab, int(submitted["merge_request"]["iid"]))
    merged = gitlab.client.post(f"/api/drafts/{proposal['id']}/refresh-status").json()
    assert merged["status"] == "merged" and merged["merged_revision"]
    doc = gitlab.doc()
    assert doc["importance"] == "t2" and doc["revision"] == merged["merged_revision"]
    assert gitlab.client.get("/api/documents/tree").json()["documents"][DOC]["importance"] == "t2"
    listed = gitlab.client.get("/api/documents", params={"importance": "t2"}).json()["items"]
    assert [d["id"] for d in listed] == [DOC]

    # T2 → T1: the MR replaces exactly one line
    second = submit(gitlab, change_level(gitlab, "t1")["id"])
    upgraded = branch_file(gitlab, second["branch_name"], DOC_PATH)
    assert [
        line
        for line in difflib.unified_diff(
            main_file(gitlab, DOC_PATH).split("\n"), upgraded.split("\n"), lineterm="", n=0
        )
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ] == ["-importance: t2", "+importance: t1"]
    merge(gitlab, int(second["merge_request"]["iid"]))
    gitlab.client.post(f"/api/drafts/{second['id']}/refresh-status")
    assert gitlab.doc()["importance"] == "t1"


def test_new_document_with_a_level_reaches_the_catalog_after_merge(gitlab: Env) -> None:
    created = gitlab.client.post(
        "/api/authoring/drafts",
        json={
            "metadata": {"id": "SEM-IMP-900", "title": "Новый документ с уровнем", "owner": "semantic-team"},
            "body": "# Новый документ с уровнем\n\nСинтетический текст нового документа достаточной длины.\n",
            "reason": "Новый документ для проверки уровня важности",
        },
    )
    assert created.status_code == 201, created.text
    draft = created.json()
    refused = gitlab.client.post(f"/api/drafts/{draft['id']}/mark-ready")
    assert refused.status_code == 422 and refused.json()["code"] == "importance_required"
    saved = gitlab.client.put(
        f"/api/drafts/{draft['id']}",
        json={
            "expected_version": draft["edit_version"],
            "metadata": {
                **{
                    k: v
                    for k, v in draft["new_document"]["metadata"].items()
                    if k in ("id", "title", "owner")
                },
                "importance": "t2",
            },
            "body": draft["new_document"]["body"],
        },
    )
    assert saved.status_code == 200, saved.text
    submitted = submit(gitlab, draft["id"])
    file = branch_file(gitlab, submitted["branch_name"], "docs/SEM-IMP-900.md")
    assert "\nimportance: t2\n" in file and "importance: null" not in file
    merge(gitlab, int(submitted["merge_request"]["iid"]))
    gitlab.client.post(f"/api/drafts/{draft['id']}/refresh-status")
    assert gitlab.doc("SEM-IMP-900")["importance"] == "t2"


def test_a_legacy_ready_new_document_without_a_level_is_not_submitted(gitlab: Env) -> None:
    created = gitlab.client.post(
        "/api/authoring/drafts",
        json={
            "metadata": {
                "id": "SEM-IMP-901",
                "title": "Старый черновик без уровня",
                "owner": "semantic-team",
            },
            "body": "# Старый черновик без уровня\n\nСинтетический текст нового документа достаточной длины.\n",
            "reason": "Черновик до появления уровней важности",
        },
    ).json()
    store = gitlab.client.app.state.container.proposals._store  # type: ignore[attr-defined]
    assert store.transition(
        created["id"], {"draft"}, "ready_for_review"
    )  # as if marked ready before the feature
    refused = gitlab.submit(created["id"])
    assert refused.status_code == 422 and refused.json()["code"] == "importance_required"
    assert gitlab.state.mrs == []
