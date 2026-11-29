"""Independent verification of 0193ffc (F1, P2): a TRANSIENT GitLab failure during the post-merge sync must not
finalise a normal merge as `changed_after_merge`. The reproductions come from the independent verifier's tests
(`~/skh-final-iv-results/tests_iv/test_iv_g3b.py`), adapted; GitLab TEST DOUBLE only, synthetic data."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.support.gitlab_env import BASE_URL, DOC, GITLAB_SETTINGS, Env, patch_gitlab_transport
from tests.support.gitlab_mock import GitLabMock, MockState

DOC_FILE = "repository/files/docs/SEM-ARCH-001.md"


def _merge(env: Env, iid: int) -> None:
    response = TestClient(env.mock, base_url=BASE_URL).post(f"/__mock__/merge-requests/{iid}/merge")
    assert response.status_code == 200, response.text


def _refresh(env: Env, draft_id: str) -> dict[str, Any]:
    response = env.client.post(f"/api/drafts/{draft_id}/refresh-status")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def _submitted_update(env: Env, marker: str) -> dict[str, Any]:
    draft = env.new_proposal(DOC, marker=marker)
    env.ready(draft["id"])
    response = env.submit(draft["id"])
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


@pytest.fixture
def gitlab_prod(client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    """The GitLab double with the PRODUCTION snapshot TTL (gitlab_refresh_seconds=60, the config default)."""
    mock = GitLabMock(MockState(base_url=BASE_URL))
    patch_gitlab_transport(monkeypatch, mock)
    client = client_factory(**{**GITLAB_SETTINGS, "gitlab_refresh_seconds": 60})
    yield Env(client, mock)
    assert mock.state.protected_write_attempts == 0


def test_branch_head_unavailable_during_the_sync_is_retried_and_then_attributed(gitlab: Env) -> None:
    sub = _submitted_update(gitlab, "Голова ветки недоступна.")
    _merge(gitlab, 1)
    gitlab.fault("GET", "/repository/branches/main", status=503, times=10)
    first = _refresh(gitlab, sub["id"])
    assert first["source_document_state"] == "merged_pending_sync" and first["can_refresh_status"] is True
    gitlab.state.faults.clear()
    second = _refresh(gitlab, sub["id"])
    doc = gitlab.doc(DOC)
    assert doc["raw"] == second["proposed_content"]
    assert second["merged_revision"] == doc["revision"]
    assert second["source_document_state"] == "updated_by_this_proposal"


def test_prod_ttl_two_failed_branch_reads_are_retried_and_then_attributed(gitlab_prod: Env) -> None:
    env = gitlab_prod
    sub = _submitted_update(env, "TTL 60 с.")
    _merge(env, 1)
    env.fault("GET", "/repository/branches/main", status=503, times=6)
    _refresh(env, sub["id"])
    env.state.faults.clear()
    second = _refresh(env, sub["id"])
    assert env.client.post("/api/index/sync").status_code == 200
    doc = env.doc(DOC)
    assert doc["raw"] == second["proposed_content"]
    assert second["merged_revision"] == doc["revision"]


def test_prod_ttl_transient_file_read_failure_is_retried_and_then_attributed(gitlab_prod: Env) -> None:
    env = gitlab_prod
    sub = _submitted_update(env, "Частичная синхронизация.")
    _merge(env, 1)
    env.fault("GET", DOC_FILE, status=503, times=3)  # the post-merge refresh: all 3 attempts fail
    env.fault(
        "GET", DOC_FILE, status=503, times=3, skip=1
    )  # current_file_revision passes, the re-sync read fails
    _refresh(env, sub["id"])
    env.state.faults.clear()
    second = _refresh(env, sub["id"])
    assert env.client.post("/api/index/sync").status_code == 200
    doc = env.doc(DOC)
    assert doc["raw"] == second["proposed_content"]
    assert second["merged_revision"] == doc["revision"]
