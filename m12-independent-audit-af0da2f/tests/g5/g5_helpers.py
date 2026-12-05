"""G5 audit helpers (auditor's own code). Synthetic AUD- documents on the in-process GitLab TEST DOUBLE."""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient

from audit_fx import doc
from tests.support.gitlab_env import BASE_URL, Env

NOT_VERIFIED = "Для этой ревизии не удалось подтвердить связь с MR."


def mock(env: Env) -> TestClient:
    return TestClient(env.mock, base_url=BASE_URL)


def put_file(env: Env, path: str, content: str | None, *, branch: str = "main", message: str = "direct") -> str:
    """Direct commit on `branch` through the mock control endpoint (NOT through an MR). Returns the commit sha."""
    body: dict[str, Any] = {"branch": branch, "path": path, "message": message}
    if content is None:
        body["delete"] = True
    else:
        body["content"] = content
    r = mock(env).post("/__mock__/commit", json=body)
    assert r.status_code == 200, r.text
    return str(r.json()["id"])


def seed(env: Env, doc_id: str, body: str = "# Документ\n\nСинтетический текст.\n", **kw: Any) -> str:
    path = f"docs/{doc_id}.md"
    put_file(env, path, doc(doc_id, body, **kw), message=f"seed {doc_id}")
    return path


def hist(client: TestClient, doc_id: str) -> dict[str, Any]:
    r = client.get(f"/api/documents/{doc_id}/decisions")
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()
    return data


def propose(env: Env, doc_id: str, content: str, reason: str = "Синтетическая правка аудитора") -> dict[str, Any]:
    d = env.doc(doc_id)
    r = env.client.post(
        "/api/drafts",
        json={"document_id": doc_id, "base_revision": d["revision"], "proposed_content": content, "reason": reason},
    )
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()
    return data


def submit(env: Env, draft_id: str) -> dict[str, Any]:
    env.ready(draft_id)
    r = env.submit(draft_id)
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()
    return data


def mr_of(env: Env, draft_id: str) -> dict[str, Any]:
    detail = env.detail(draft_id)
    mr = detail["merge_request"]
    assert mr and mr["iid"], detail
    return dict(mr)


def merge_mr(env: Env, iid: str | int) -> None:
    r = mock(env).post(f"/__mock__/merge-requests/{iid}/merge")
    assert r.status_code == 200, r.text


def close_mr(env: Env, iid: str | int) -> None:
    r = mock(env).post(f"/__mock__/merge-requests/{iid}/close")
    assert r.status_code == 200, r.text


def refresh(env: Env, draft_id: str) -> dict[str, Any]:
    r = env.client.post(f"/api/drafts/{draft_id}/refresh-status")
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()
    return data


def mr_commit_shas(env: Env, iid: str | int) -> set[str]:
    """Commits GitLab (the double) attributes to the MR: its source commits plus its merge commit."""
    mr = next(m for m in env.state.mrs if str(m["iid"]) == str(iid))
    shas = set(mr.get("commit_shas", []))
    if mr.get("merge_commit_sha"):
        shas.add(mr["merge_commit_sha"])
    return shas


def dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True)
