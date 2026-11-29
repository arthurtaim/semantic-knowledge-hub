"""GitLab adapters against a fake GitLab REST API (AC-13, AC-16, AC-17). No real network."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.adapters.gitlab.client import GitLabClient, GitLabError, validate_gitlab_config
from app.adapters.gitlab.publisher import GitLabMRPublisher, branch_name, summary_line
from app.adapters.gitlab.repository import GitLabKnowledgeRepository
from app.adapters.knowledge.base import RepositoryUnavailableError
from app.adapters.publishers.base import ProposalForPublication, PublicationError, PublisherDisabledError
from app.domain.models import UserContext
from tests.conftest import FIXTURES_DIR, make_doc

USER = UserContext(user_id="u", display_name="u")
TOKEN = "glpat-test-token-0123456789abcdef"
PROJECT = "/api/v4/projects/42"


class FakeGitLab:
    """In-memory GitLab subset: tree (paginated), files, branches, commits, merge requests."""

    def __init__(self, files: dict[str, str], *, keyset: bool = True) -> None:
        self.keyset = keyset  # older instances ignore `pagination=keyset` and only page by offset
        self.files = {
            path: {"content": text, "commit": f"c0ffee{i:034d}"}
            for i, (path, text) in enumerate(files.items())
        }
        self.branches = {"main"}
        self.commits: list[dict[str, Any]] = []
        self.mrs: list[dict[str, Any]] = []
        self.requests: list[httpx.Request] = []
        self.fail: dict[str, list[int]] = {}
        self.project_numeric_id: int | None = 42
        self.reject_all: int | None = None  # e.g. 401: every request refused (invalid / revoked token)

    def _maybe_fail(self, key: str) -> httpx.Response | None:
        queue = self.fail.get(key)
        if queue:
            return httpx.Response(queue.pop(0), json={"message": "simulated"}, headers={"Retry-After": "0"})
        return None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["PRIVATE-TOKEN"] == TOKEN
        if self.reject_all:
            return httpx.Response(self.reject_all, json={"message": f"{self.reject_all} Unauthorized"})
        path = request.url.path
        params = request.url.params
        if path == PROJECT:
            body = {} if self.project_numeric_id is None else {"id": self.project_numeric_id}
            return self._maybe_fail("project") or httpx.Response(200, json=body)
        if path == f"{PROJECT}/repository/tree":
            failure = self._maybe_fail("tree")
            if failure:
                return failure
            wanted = params.get("path")
            if wanted and not any(p.startswith(f"{wanted}/") for p in self.files):
                return httpx.Response(404, json={"message": "404 invalid revision or path Not Found"})
            items = [
                {"type": "blob", "path": p, "id": f"blob-{p}-{len(v['content'])}"}
                for p, v in sorted(self.files.items())
            ]
            items.append({"type": "tree", "path": "docs"})
            size = 2  # tiny pages to exercise pagination
            if self.keyset and params.get("pagination") == "keyset":
                start = int(params.get("page_token", "0"))
                chunk = items[start : start + size]
                headers = {}
                if start + size < len(items):
                    # Documented keyset style: next page in the Link header. The host is deliberately
                    # foreign to prove that only the opaque token is reused, never the URL.
                    headers["Link"] = (
                        f"<https://elsewhere.example{PROJECT}/repository/tree?page_token={start + size}"
                        '&pagination=keyset&per_page=100>; rel="next"'
                    )
                return httpx.Response(200, json=chunk, headers=headers)
            page = int(params.get("page", "1"))
            chunk = items[(page - 1) * size : page * size]
            headers = {"X-Next-Page": str(page + 1)} if page * size < len(items) else {}
            return httpx.Response(200, json=chunk, headers=headers)
        if path.startswith(f"{PROJECT}/repository/files/"):
            raw_path = request.url.raw_path.decode().split("?", 1)[0]
            encoded = raw_path.split("/repository/files/", 1)[1]
            assert "/" not in encoded, "file path must be URL-encoded as one segment (%2F)"
            file_path = unquote(encoded)
            entry = self.files.get(file_path)
            if entry is None:
                return httpx.Response(404, json={"message": "404 File Not Found"})
            data = entry["content"].encode()
            return httpx.Response(
                200,
                json={
                    "file_path": file_path,
                    "size": len(data),
                    "encoding": "base64",
                    "content": base64.b64encode(data).decode(),
                    "last_commit_id": entry["commit"],
                },
            )
        if path.startswith(f"{PROJECT}/repository/branches/") and request.method == "GET":
            name = unquote(request.url.raw_path.decode().split("/repository/branches/", 1)[1].split("?")[0])
            if name in self.branches:
                return httpx.Response(200, json={"name": name})
            return httpx.Response(404, json={"message": "404 Branch Not Found"})
        if path == f"{PROJECT}/repository/branches" and request.method == "POST":
            name = params["branch"]
            if name in self.branches:
                return httpx.Response(400, json={"message": "undocumented wording"})
            self.branches.add(name)
            return httpx.Response(201, json={"name": name})
        if path == f"{PROJECT}/repository/commits" and request.method == "GET":
            return httpx.Response(200, json=[c for c in self.commits if c["branch"] == params["ref_name"]])
        if path == f"{PROJECT}/repository/commits" and request.method == "POST":
            body = json.loads(request.content)
            assert body["branch"] != "main", "never commit to the default branch"
            action = body["actions"][0]
            if self.files[action["file_path"]]["commit"] != action["last_commit_id"]:
                return httpx.Response(
                    400, json={"message": "You are attempting to update a file that has changed"}
                )
            self.commits.append({"branch": body["branch"], "message": body["commit_message"]})
            return httpx.Response(201, json={"id": "new-commit"})
        if path == f"{PROJECT}/repository/compare" and request.method == "GET":
            # commits reachable from `to` but not from `from` (proposal branches fork from main)
            return httpx.Response(
                200, json={"commits": [c for c in self.commits if c["branch"] == params["to"]]}
            )
        if path == f"{PROJECT}/merge_requests" and request.method == "GET":
            state = params.get("state", "all")
            found = [m for m in self.mrs if m["source_branch"] == params["source_branch"]]
            return httpx.Response(200, json=[m for m in found if state == "all" or m["state"] == state])
        if path == f"{PROJECT}/merge_requests" and request.method == "POST":
            body = json.loads(request.content)
            assert body["target_branch"] == "main"
            mr = {
                "iid": len(self.mrs) + 1,
                "web_url": f"https://gitlab.internal.example/kb/-/merge_requests/{len(self.mrs) + 1}",
                "source_branch": body["source_branch"],
                "state": "opened",
                "title": body["title"],
            }
            self.mrs.append(mr)
            return httpx.Response(201, json=mr)
        return httpx.Response(404, json={"message": "unexpected"})


def make_repo(fake: FakeGitLab, **kwargs: Any) -> GitLabKnowledgeRepository:
    async def no_sleep(_: float) -> None:
        return None

    client = GitLabClient(
        base_url="https://gitlab.internal.example",
        project_id="42",
        token=SecretStr(TOKEN),
        transport=httpx.MockTransport(fake.handler),
        sleep=no_sleep,
    )
    return GitLabKnowledgeRepository(client, project_id="42", branch="main", refresh_seconds=0, **kwargs)


def fixture_files() -> dict[str, str]:
    return {f"docs/{p.name}": p.read_text(encoding="utf-8") for p in sorted(FIXTURES_DIR.glob("*.md"))[:3]}


def test_reads_documents_with_commit_revisions() -> None:
    fake = FakeGitLab({**fixture_files(), "README.txt": "not markdown"})
    repo = make_repo(fake)
    snapshot = asyncio.run(repo.snapshot(USER))
    assert len(snapshot.documents) == 3
    doc = next(iter(snapshot.documents.values()))
    assert doc.source == "gitlab"
    assert doc.revision.startswith("c0ffee")
    assert doc.source_uri == f"gitlab://42/{doc.path}@main"
    assert not doc.is_demo or "demo" in doc.tags
    # pagination walked every page (keyset tokens)
    tokens = [r.url.params.get("page_token") for r in fake.requests if r.url.path.endswith("/tree")]
    assert tokens == [None, "2", "4"]  # 3 docs + README.txt + a tree entry, 2 per page


def test_unchanged_tree_is_not_refetched() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    asyncio.run(repo.snapshot(USER))
    reads = sum(1 for r in fake.requests if "/repository/files/" in r.url.path)
    asyncio.run(repo.snapshot(USER))
    assert sum(1 for r in fake.requests if "/repository/files/" in r.url.path) == reads


def test_invalid_and_duplicate_documents_are_reported() -> None:
    files = {"a.md": make_doc("DUP-1"), "b.md": make_doc("dup-1"), "bad.md": "---\nid: [x\n---\n"}
    snapshot = asyncio.run(make_repo(FakeGitLab(files)).snapshot(USER))
    assert snapshot.documents == {}
    assert {i.code for i in snapshot.issues} == {"duplicate_id", "frontmatter_invalid_yaml"}


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "gitlab_auth_failed"),
        (403, "gitlab_forbidden"),
        (404, "gitlab_not_found"),
        (429, "gitlab_rate_limited"),
        (503, "gitlab_unavailable"),
    ],
)
def test_http_errors_are_mapped_without_leaking_token(
    status: int, code: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    fake = FakeGitLab(fixture_files())
    fake.fail["tree"] = [status] * 5
    with pytest.raises(RepositoryUnavailableError) as exc:
        asyncio.run(make_repo(fake).snapshot(USER))
    assert exc.value.code == code
    assert TOKEN not in exc.value.message
    assert TOKEN not in caplog.text


def test_transient_errors_are_retried_with_bound() -> None:
    fake = FakeGitLab(fixture_files())
    fake.fail["tree"] = [503, 429]
    snapshot = asyncio.run(make_repo(fake).snapshot(USER))
    assert len(snapshot.documents) == 3
    fake.fail["project"] = [503, 503, 503, 503]
    fake.requests.clear()
    status = asyncio.run(make_repo(fake).status())
    assert status.state == "error"
    assert sum(1 for r in fake.requests if r.url.path == PROJECT) == 3  # 1 try + 2 retries, then give up


def test_status_probe_reports_connected_only_after_check() -> None:
    fake = FakeGitLab(fixture_files())
    status = asyncio.run(make_repo(fake).status())
    assert status.state == "connected"
    assert any(r.url.path == PROJECT for r in fake.requests)


@pytest.mark.parametrize(
    ("url", "project", "token", "fragment"),
    [
        ("", "1", "t", "GITLAB_URL"),
        ("http://gitlab.example", "1", "t", "http"),
        ("https://user:pw@gitlab.example", "1", "t", "учётные"),
        ("https://gitlab.example", "", "t", "PROJECT"),
        ("https://gitlab.example", "1", "", "Токен"),
    ],
)
def test_config_validation(url: str, project: str, token: str, fragment: str) -> None:
    problem = validate_gitlab_config(url, project, SecretStr(token), allow_insecure_http=False)
    assert problem is not None and fragment in problem


# --- merge request publisher ---------------------------------------------------------------------


def proposal_for(repo: GitLabKnowledgeRepository, **overrides: Any) -> ProposalForPublication:
    doc = next(iter(asyncio.run(repo.snapshot(USER)).documents.values()))
    values: dict[str, Any] = {
        "proposal_id": "f" * 32,
        "document_id": doc.id,
        "document_path": doc.path,
        "base_revision": doc.revision,
        "proposed_content": doc.raw + "\nНовая строка.\n",
        "reason": "Уточнение",
    }
    values.update(overrides)
    return ProposalForPublication(**values)


def test_publisher_creates_branch_commit_and_mr_idempotently() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    publisher = GitLabMRPublisher(repo)
    proposal = proposal_for(repo)
    first = asyncio.run(publisher.publish_proposal(proposal, USER))
    assert first.state == "created"
    assert first.merge_request and first.merge_request.url
    assert first.merge_request.url.startswith("https://")
    assert branch_name(proposal.proposal_id, proposal.document_id) in fake.branches
    assert len(fake.commits) == 1 and "Proposal-Id: " + "f" * 32 in fake.commits[0]["message"]
    again = asyncio.run(publisher.publish_proposal(proposal, USER))
    assert again.state == "existing"
    assert len(fake.mrs) == 1 and len(fake.commits) == 1


def test_publisher_refuses_stale_base_revision() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    proposal = proposal_for(repo)
    fake.files[proposal.document_path]["commit"] = "changed-upstream"
    result = asyncio.run(GitLabMRPublisher(repo).publish_proposal(proposal, USER))
    assert result.state == "conflict"
    assert fake.commits == [] and fake.mrs == []


def test_end_to_end_open_mr_through_api(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeGitLab(fixture_files())
    original = GitLabClient.__init__

    def patched(self: GitLabClient, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(fake.handler)
        original(self, **kwargs)

    monkeypatch.setattr(GitLabClient, "__init__", patched)
    client = client_factory(
        integration_profile="live_write_staging",
        knowledge_backend="gitlab",
        gitlab_url="https://gitlab.internal.example",
        gitlab_project_id="42",
        gitlab_token=TOKEN,
        gitlab_proposals_enabled=True,
        gitlab_write_allowed_project_ids="42",
        gitlab_refresh_seconds=0,
    )
    items = client.get("/api/documents").json()["items"]
    assert items and all(i["source"] == "gitlab" for i in items)
    doc = client.get(f"/api/documents/{items[0]['id']}").json()
    draft = client.post(
        "/api/drafts",
        json={
            "document_id": doc["id"],
            "base_revision": doc["revision"],
            "proposed_content": doc["raw"] + "\nX\n",
            "reason": "MR test",
        },
    ).json()
    assert client.post(f"/api/drafts/{draft['id']}/open-mr").status_code == 409  # must be ready first
    client.post(f"/api/drafts/{draft['id']}/mark-ready")
    opened = client.post(f"/api/drafts/{draft['id']}/open-mr")
    assert opened.status_code == 200, opened.text
    body = opened.json()
    assert body["publication"]["state"] == "submitted"
    assert body["publication"]["external_url"].startswith("https://gitlab.internal.example/")
    assert [e["action"] for e in body["history"]][-1] == "merge_request_opened"
    assert body["status"] == "submitted_to_gitlab"
    assert body["can_reject"] is False
    rejected = client.post(f"/api/drafts/{draft['id']}/reject")
    assert rejected.status_code == 409 and "GitLab" in rejected.json()["message"]
    assert client.post(f"/api/drafts/{draft['id']}/open-mr").status_code == 409  # no second MR
    statuses = {i["name"]: i["state"] for i in client.get("/api/integrations/status").json()["items"]}
    assert statuses["gitlab_knowledge"] == "connected"
    assert statuses["gitlab_proposals"] == "connected"
    assert TOKEN not in client.get("/api/integrations/status").text


def test_gitlab_outage_returns_503(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeGitLab(fixture_files())
    fake.fail["tree"] = [401] * 10
    original = GitLabClient.__init__

    def patched(self: GitLabClient, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(fake.handler)
        original(self, **kwargs)

    monkeypatch.setattr(GitLabClient, "__init__", patched)
    client = client_factory(
        integration_profile="live_read_only",
        knowledge_backend="gitlab",
        gitlab_url="https://gitlab.internal.example",
        gitlab_project_id="42",
        gitlab_token=TOKEN,
    )
    response = client.get("/api/documents")
    assert response.status_code == 503
    assert response.json()["code"] == "gitlab_auth_failed"
    assert TOKEN not in response.text


def test_gitlab_error_type() -> None:
    err = GitLabError("gitlab_timeout", "msg")
    assert err.code == "gitlab_timeout"


def test_closed_mr_is_not_recreated() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    publisher = GitLabMRPublisher(repo)
    proposal = proposal_for(repo)
    asyncio.run(publisher.publish_proposal(proposal, USER))
    fake.mrs[0]["state"] = "closed"  # reviewers closed it in GitLab
    again = asyncio.run(publisher.publish_proposal(proposal, USER))
    assert again.state == "existing"
    assert len(fake.mrs) == 1


def test_post_requests_are_not_retried() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    proposal = proposal_for(repo)
    calls: list[str] = []

    def flaky(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/merge_requests"):
            calls.append("mr-post")
            return httpx.Response(503, json={"message": "simulated"})
        return fake.handler(request)

    repo.client._transport = httpx.MockTransport(flaky)  # type: ignore[attr-defined]
    with pytest.raises(PublisherDisabledError) as exc:
        asyncio.run(GitLabMRPublisher(repo).publish_proposal(proposal, USER))
    # A 5xx answer to a write is an unknown outcome: GitLab is inspected, never re-posted.
    assert exc.value.code == "gitlab_write_uncertain" and exc.value.uncertain
    assert calls == ["mr-post"]  # a POST is sent exactly once, never retried


def test_keyset_pagination_reuses_only_the_token() -> None:
    fake = FakeGitLab(fixture_files())
    snapshot = asyncio.run(make_repo(fake).snapshot(USER))
    assert len(snapshot.documents) == 3
    tree_calls = [r for r in fake.requests if r.url.path.endswith("/repository/tree")]
    assert all(r.url.params.get("pagination") == "keyset" for r in tree_calls)
    assert [r.url.params.get("page_token") for r in tree_calls] == [None, "2"]
    assert all(r.url.host == "gitlab.internal.example" for r in fake.requests)  # Link host never followed


def test_offset_pagination_fallback() -> None:
    fake = FakeGitLab(fixture_files(), keyset=False)
    snapshot = asyncio.run(make_repo(fake).snapshot(USER))
    assert len(snapshot.documents) == 3
    pages = [r.url.params.get("page") for r in fake.requests if r.url.path.endswith("/repository/tree")]
    assert pages == [None, "2"]


def test_status_requires_readable_default_branch() -> None:
    fake = FakeGitLab(fixture_files())
    fake.branches.discard("main")
    status = asyncio.run(make_repo(fake).status())
    assert status.state == "error"


def test_existing_branch_is_detected_by_state_not_message() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    proposal = proposal_for(repo)
    fake.branches.add(
        branch_name(proposal.proposal_id, proposal.document_id)
    )  # e.g. left over from an interrupted run
    result = asyncio.run(GitLabMRPublisher(repo).publish_proposal(proposal, USER))
    assert result.state == "created"


def test_commit_rejected_without_file_change_is_an_error_not_a_conflict() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    proposal = proposal_for(repo)
    original = fake.handler

    def reject_commits(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/repository/commits"):
            return httpx.Response(400, json={"message": "something else"})
        return original(request)

    repo.client._transport = httpx.MockTransport(reject_commits)  # type: ignore[attr-defined]
    with pytest.raises(PublisherDisabledError) as exc:
        asyncio.run(GitLabMRPublisher(repo).publish_proposal(proposal, USER))
    assert exc.value.code == "gitlab_commit_rejected"


@pytest.mark.parametrize("status", [400, 409, 422])
def test_mr_creation_failure_resolved_by_lookup(status: int) -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    proposal = proposal_for(repo)
    original = fake.handler
    state = {"posted": False}

    def duplicate(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/merge_requests"):
            if not state["posted"]:
                state["posted"] = True
                original(request)  # GitLab created it, but answered with an error
            return httpx.Response(status, json={"message": "undocumented"})
        return original(request)

    repo.client._transport = httpx.MockTransport(duplicate)  # type: ignore[attr-defined]
    result = asyncio.run(GitLabMRPublisher(repo).publish_proposal(proposal, USER))
    assert result.state == "existing" and result.merge_request and result.merge_request.url


def test_mr_creation_failure_without_mr_is_an_error() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    proposal = proposal_for(repo)
    original = fake.handler

    def refuse(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/merge_requests"):
            return httpx.Response(422, json={"message": "nope"})
        return original(request)

    repo.client._transport = httpx.MockTransport(refuse)  # type: ignore[attr-defined]
    with pytest.raises(PublisherDisabledError) as exc:
        asyncio.run(GitLabMRPublisher(repo).publish_proposal(proposal, USER))
    assert exc.value.code == "gitlab_mr_rejected" and not exc.value.uncertain


def _writes(fake: FakeGitLab) -> list[httpx.Request]:
    return [r for r in fake.requests if r.method not in ("GET", "HEAD")]


def test_publisher_refuses_a_project_outside_the_write_allowlist() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    publisher = GitLabMRPublisher(repo, allowed_project_ids=frozenset({"7"}))
    with pytest.raises(PublicationError) as info:
        asyncio.run(publisher.publish_proposal(proposal_for(repo), USER))
    assert info.value.code == "gitlab_write_target_not_allowed"
    assert info.value.retryable is False
    assert _writes(fake) == [] and fake.branches == {"main"} and fake.mrs == []


def test_publisher_writes_only_after_resolving_an_allowlisted_project() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    result = asyncio.run(
        GitLabMRPublisher(repo, allowed_project_ids=frozenset({"42"})).publish_proposal(
            proposal_for(repo), USER
        )
    )
    assert result.state == "created" and len(fake.mrs) == 1
    first_write = next(i for i, r in enumerate(fake.requests) if r.method not in ("GET", "HEAD"))
    assert any(r.url.path == PROJECT for r in fake.requests[:first_write]), "target resolved before writing"


@pytest.mark.parametrize("numeric_id", [None, 99])
def test_publisher_fails_closed_when_the_target_is_unknown_or_different(numeric_id: int | None) -> None:
    fake = FakeGitLab(fixture_files())
    fake.project_numeric_id = numeric_id  # no id in the answer / the path resolves to another project
    repo = make_repo(fake)
    with pytest.raises(PublicationError) as info:
        asyncio.run(
            GitLabMRPublisher(repo, allowed_project_ids=frozenset({"42"})).publish_proposal(
                proposal_for(repo), USER
            )
        )
    assert info.value.code == "gitlab_write_target_not_allowed"
    assert _writes(fake) == []


def test_publisher_fails_closed_when_the_project_cannot_be_read() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    proposal = proposal_for(repo)  # reads the snapshot first; the project lookup fails only afterwards
    fake.fail["project"] = [404]
    with pytest.raises(PublicationError):
        asyncio.run(
            GitLabMRPublisher(repo, allowed_project_ids=frozenset({"42"})).publish_proposal(proposal, USER)
        )
    assert _writes(fake) == []


def test_empty_allowlist_refuses_every_write() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    with pytest.raises(PublicationError) as info:
        asyncio.run(
            GitLabMRPublisher(repo, allowed_project_ids=frozenset()).publish_proposal(
                proposal_for(repo), USER
            )
        )
    assert info.value.code == "gitlab_write_target_not_allowed" and _writes(fake) == []


def test_publisher_status_shows_the_write_target_check() -> None:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    allowed = asyncio.run(GitLabMRPublisher(repo, allowed_project_ids=frozenset({"42"})).status())
    assert allowed.state == "connected" and allowed.details["write_allowed_project_ids"] == "42"
    refused = asyncio.run(GitLabMRPublisher(repo, allowed_project_ids=frozenset({"7"})).status())
    assert refused.state == "error" and "42" in refused.human_readable_message


def test_api_submit_to_a_foreign_project_is_refused_with_403(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeGitLab(fixture_files())
    original = GitLabClient.__init__

    def patched(self: GitLabClient, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(fake.handler)
        original(self, **kwargs)

    monkeypatch.setattr(GitLabClient, "__init__", patched)
    client = client_factory(
        integration_profile="live_write_staging",
        knowledge_backend="gitlab",
        gitlab_url="https://gitlab.internal.example",
        gitlab_project_id="42",
        gitlab_token=TOKEN,
        gitlab_proposals_enabled=True,
        gitlab_write_allowed_project_ids="42",
        gitlab_refresh_seconds=0,
    )
    doc = client.get(f"/api/documents/{client.get('/api/documents').json()['items'][0]['id']}").json()
    draft = client.post(
        "/api/drafts",
        json={
            "document_id": doc["id"],
            "base_revision": doc["revision"],
            "proposed_content": doc["raw"] + "\nX\n",
            "reason": "guard test",
        },
    ).json()
    client.post(f"/api/drafts/{draft['id']}/mark-ready")
    fake.project_numeric_id = 99  # GitLab now resolves the configured project to a different one
    refused = client.post(f"/api/drafts/{draft['id']}/submit")
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "gitlab_write_target_not_allowed"
    assert _writes(fake) == []
    assert client.get(f"/api/drafts/{draft['id']}").json()["status"] == "submission_failed"


@pytest.mark.parametrize("project_id", ["group%2Fknowledge", "group/knowledge", "GROUP%2fknowledge"])
def test_project_path_is_encoded_exactly_once(project_id: str) -> None:
    """Found on a real GitLab CE: a documented pre-encoded path (`group%2Fknowledge`) was sent as
    `group%252Fknowledge` → 404. Both the raw and the pre-encoded form address the same project."""
    client = GitLabClient(
        base_url="https://gitlab.internal.example", project_id=project_id, token=SecretStr(TOKEN)
    )
    expected = (
        "/api/v4/projects/GROUP%2Fknowledge"
        if project_id.startswith("GROUP")
        else "/api/v4/projects/group%2Fknowledge"
    )
    assert client.project_path() == expected
    assert client.project_path("/repository/tree").endswith("%2Fknowledge/repository/tree")


def test_numeric_project_id_is_unchanged() -> None:
    client = GitLabClient(base_url="https://gitlab.internal.example", project_id="42", token=SecretStr(TOKEN))
    assert client.project_path() == PROJECT


# --- D5: titles and commit subjects are shortened at a phrase boundary, never mid-phrase -------------------
M10_REASON = (
    "Обнаружение связей: 1 связ. из документа «Документ E2E 1128164310» — принято на ревью кандидатов."
)
LONG_DOC_TITLE = (
    "Очень длинное название документа о потоках данных, атрибутах, ограничениях качества витрины, "
    "правилах обновления, источниках, владельцах и всех согласованиях команды семантического слоя"
)


def _title_and_subject(reason: str) -> tuple[str, str]:
    fake = FakeGitLab(fixture_files())
    repo = make_repo(fake)
    asyncio.run(GitLabMRPublisher(repo).publish_proposal(proposal_for(repo, reason=reason), USER))
    return fake.mrs[0]["title"], fake.commits[0]["message"].splitlines()[0]


def _assert_cut_at_boundary(shortened: str, full: str) -> None:
    assert shortened.endswith("…"), shortened
    kept = shortened[:-1]
    assert full.startswith(kept) and kept.count("«") == kept.count("»"), kept
    assert full[len(kept) :].startswith((" — ", ", ", "; ", ": ", ". ", " ")), f"cut mid-word: {kept!r}"


def test_m10_merge_request_title_keeps_the_whole_reason() -> None:
    """Found on a real GitLab (MR !11): `reason[:80]` cut the M10 reason to «… — принято на»."""
    title, subject = _title_and_subject(M10_REASON)
    assert title.endswith("— принято на ревью кандидатов."), title
    assert subject.endswith("— принято на ревью кандидатов."), subject


def test_a_long_reason_is_shortened_at_a_phrase_boundary_outside_quotes() -> None:
    reason = f"Обнаружение связей: 3 связ. из документа «{LONG_DOC_TITLE}» — принято на ревью кандидатов."
    title, subject = _title_and_subject(reason)
    assert len(title) <= 255
    _assert_cut_at_boundary(title.split(" — ", 1)[1], reason)
    _assert_cut_at_boundary(subject.split(": ", 1)[1], reason)


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [
        ("Короткая причина", 80, "Короткая причина"),
        ("Первая строка\nвторая строка", 80, "Первая строка"),
        ("  лишние   пробелы  ", 80, "лишние пробелы"),
        ("", 80, ""),
        ("Уточнение правил, добавлены примеры и ограничения качества", 30, "Уточнение правил…"),
        ("слово " * 20, 25, "слово слово слово слово…"),
        ("Сверхдлинноесловобезпробеловкотороенельзяразрезатькрасиво", 20, "Сверхдлинноесловобе…"),
    ],
)
def test_summary_line(text: str, limit: int, expected: str) -> None:
    assert summary_line(text, limit) == expected
    assert len(summary_line(text, limit)) <= limit


# --- D2: the Integrations page stays usable and says what to fix ----------------------------------------
def _gitlab_client(
    client_factory: Callable[..., TestClient],
    monkeypatch: pytest.MonkeyPatch,
    fake: FakeGitLab,
    **settings: Any,
) -> TestClient:
    original = GitLabClient.__init__

    def patched(self: GitLabClient, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(fake.handler)
        original(self, **kwargs)

    monkeypatch.setattr(GitLabClient, "__init__", patched)
    base: dict[str, Any] = {
        "integration_profile": "live_read_only",
        "knowledge_backend": "gitlab",
        "gitlab_url": "https://gitlab.internal.example:8443",
        "gitlab_project_id": "42",
        "gitlab_token": TOKEN,
        "gitlab_knowledge_path": "docs",
        "gitlab_refresh_seconds": 0,
    }
    return client_factory(**{**base, **settings})


def test_integrations_status_stays_usable_with_an_invalid_token(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeGitLab(fixture_files())
    fake.reject_all = 401
    client = _gitlab_client(client_factory, monkeypatch, fake)
    response = client.get("/api/integrations/status")
    assert response.status_code == 200, response.text
    items = {i["name"]: i for i in response.json()["items"]}
    gitlab = items["gitlab_knowledge"]
    assert gitlab["state"] == "error" and gitlab["details"]["error_code"] == "gitlab_auth_failed"
    assert (
        "GITLAB_TOKEN_FILE" in gitlab["details"]["action"]
        and "Что сделать" in gitlab["human_readable_message"]
    )
    assert {"search_index", "ai_provider", "task_system"} <= set(items)  # the rest of the page still renders
    assert TOKEN not in response.text
    assert client.get("/api/documents").status_code == 503  # knowledge itself stays fail-closed


def test_integrations_status_names_a_missing_knowledge_path(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeGitLab(fixture_files())
    client = _gitlab_client(client_factory, monkeypatch, fake, gitlab_knowledge_path="no-such-dir")
    response = client.get("/api/integrations/status")
    assert response.status_code == 200, response.text
    gitlab = {i["name"]: i for i in response.json()["items"]}["gitlab_knowledge"]
    assert gitlab["state"] == "error"
    assert gitlab["details"]["error_code"] == "gitlab_knowledge_path_not_found"
    assert (
        "no-such-dir" in gitlab["human_readable_message"]
        and "GITLAB_KNOWLEDGE_PATH" in gitlab["details"]["action"]
    )
    index = client.get("/api/index/status").json()
    assert index["state"] == "error" and "no-such-dir" in index["message"]
    documents = client.get("/api/documents")
    assert documents.status_code == 503 and documents.json()["code"] == "gitlab_knowledge_path_not_found"


def test_write_status_reports_the_repository_failure_not_the_allowlist(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeGitLab(fixture_files())
    fake.reject_all = 401
    client = _gitlab_client(
        client_factory,
        monkeypatch,
        fake,
        integration_profile="live_write_staging",
        gitlab_proposals_enabled=True,
        gitlab_write_allowed_project_ids="42",
    )
    proposals = {i["name"]: i for i in client.get("/api/integrations/status").json()["items"]}[
        "gitlab_proposals"
    ]
    assert proposals["state"] == "error"
    assert "GITLAB_WRITE_ALLOWED_PROJECT_IDS" not in proposals["human_readable_message"]
    assert "401" in proposals["human_readable_message"] or "токен" in proposals["human_readable_message"]
