"""«Подтвердить актуальность» through the GitLab TEST DOUBLE (in-process, no network): the confirmation reaches GitLab
as an ordinary Draft MR whose diff is exactly the `reviewed_at` line; the catalog shows the new review date only after
the human merge and the sync; nothing is ever written to the protected branch (the `gitlab` fixture asserts it).
Nothing here proves real-GitLab behaviour."""

from __future__ import annotations

import difflib
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import TEST_TODAY
from tests.support.gitlab_env import BASE_URL, DOC, DOC_PATH, Env


def _main_file(env: Env) -> str:
    return env.state.commits[env.state.branches["main"]].files[DOC_PATH]


def _changed_lines(before: str, after: str) -> list[str]:
    return [
        line
        for line in difflib.unified_diff(before.split("\n"), after.split("\n"), lineterm="", n=0)
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]


def _confirm(env: Env, reviewed_at: str) -> dict[str, Any]:
    doc = env.doc()
    response = env.client.post(
        f"/api/documents/{DOC}/freshness/confirm",
        json={
            "base_revision": doc["revision"],
            "policy_version": doc["freshness"]["policy_version"],
            "reviewed_at": reviewed_at,
            "reason": "Перечитал архитектуру целиком, расхождений нет.",
        },
    )
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


def test_confirmation_is_a_one_line_mr_and_counts_only_after_merge_and_sync(gitlab: Env) -> None:
    before_file = _main_file(gitlab)
    before = gitlab.doc()
    new_date = TEST_TODAY.isoformat()
    assert before["reviewed_at"] != new_date
    proposal = _confirm(gitlab, new_date)

    gitlab.ready(proposal["id"])
    submitted = gitlab.submit(proposal["id"]).json()
    assert submitted["status"] == "submitted_to_gitlab"
    mr = gitlab.state.mrs[0]
    assert (
        mr["title"].startswith("Подтверждение актуальности")
        or "Подтверждение актуальности" in mr["description"]
    )
    on_branch = gitlab.state.commits[gitlab.state.branches[submitted["branch_name"]]].files[DOC_PATH]
    assert _changed_lines(before_file, on_branch) == [
        f"-reviewed_at: {before['reviewed_at']}",
        f"+reviewed_at: {new_date}",
    ]
    # not knowledge before the human merge
    assert gitlab.doc()["reviewed_at"] == before["reviewed_at"]
    assert _main_file(gitlab) == before_file

    merged_iid = int(submitted["merge_request"]["iid"])
    response = TestClient(gitlab.mock, base_url=BASE_URL).post(f"/__mock__/merge-requests/{merged_iid}/merge")
    assert response.status_code == 200, response.text
    merged = gitlab.client.post(f"/api/drafts/{proposal['id']}/refresh-status").json()
    assert merged["status"] == "merged" and merged["merged_revision"]

    after = gitlab.doc()
    assert after["reviewed_at"] == new_date and after["revision"] == merged["merged_revision"]
    assert after["freshness"]["reviewed_at"] == new_date
    assert after["freshness"]["source_revision"] == after["revision"]
    # the status and the importance are what the document states — the confirmation changed neither
    assert (after["status"], after["importance"]) == (before["status"], before["importance"])


def test_a_confirmation_on_an_outdated_revision_is_refused_after_another_merge(gitlab: Env) -> None:
    stale_base = gitlab.doc()["revision"]
    other = gitlab.new_proposal()
    gitlab.ready(other["id"])
    submitted = gitlab.submit(other["id"]).json()
    TestClient(gitlab.mock, base_url=BASE_URL).post(
        f"/__mock__/merge-requests/{int(submitted['merge_request']['iid'])}/merge"
    )
    gitlab.client.post(f"/api/drafts/{other['id']}/refresh-status")
    response = gitlab.client.post(
        f"/api/documents/{DOC}/freshness/confirm",
        json={
            "base_revision": stale_base,
            "policy_version": "freshness_policy/1",
            "reviewed_at": TEST_TODAY.isoformat(),
            "reason": "Проверено по старой ревизии.",
        },
    )
    assert response.status_code == 409 and response.json()["code"] == "revision_conflict"
