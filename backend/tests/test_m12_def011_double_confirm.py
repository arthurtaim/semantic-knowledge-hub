"""DEF-M12-011: one open «Подтверждение актуальности» per document revision. A repeated confirmation (a double click,
a retried request) returns the open one; a different one while it is open is 409 with a pointer to it. Another open
proposal of the same document does not block a confirmation (docs/DOCUMENT_FRESHNESS.md §4.1). Synthetic documents
only; GitLab is the in-process TEST DOUBLE."""

from __future__ import annotations

import threading
from typing import Any

from fastapi.testclient import TestClient

from app.domain.models import UserContext
from tests.conftest import TEST_TODAY, make_doc, write_doc
from tests.support.gitlab_env import Env
from tests.support.work_identity import ServerSideTestIdentity

DOC_ID = "TEST-DEF011"
NEW = TEST_TODAY.isoformat()
REASON = "Перечитал документ целиком, расхождений нет."


def _client(client_factory: Any, workspace: Any) -> TestClient:
    write_doc(workspace, f"{DOC_ID}.md", make_doc(DOC_ID, extra="importance: t1\n"))
    client: TestClient = client_factory()
    return client


def _confirm(client: TestClient, reviewed_at: str = NEW, doc_id: str = DOC_ID) -> Any:
    doc = client.get(f"/api/documents/{doc_id}").json()
    return client.post(
        f"/api/documents/{doc_id}/freshness/confirm",
        json={
            "base_revision": doc["revision"],
            "policy_version": doc["freshness"]["policy_version"],
            "reviewed_at": reviewed_at,
            "reason": REASON,
        },
    )


def _open(client: TestClient) -> list[str]:
    response = client.get("/api/drafts", params={"open_only": "true"})
    assert response.status_code == 200, response.text
    return [p["id"] for p in response.json()["items"] if p["document_id"] == DOC_ID]


def test_a_repeated_confirmation_returns_the_open_one(client_factory: Any, workspace: Any) -> None:
    client = _client(client_factory, workspace)
    first = _confirm(client)
    assert first.status_code == 201, first.text
    second = _confirm(client)
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert _open(client) == [first.json()["id"]]


def test_another_date_while_one_is_open_is_409_with_a_pointer(client_factory: Any, workspace: Any) -> None:
    client = _client(client_factory, workspace)
    first = _confirm(client).json()
    other = _confirm(client, reviewed_at="2026-11-23")
    assert other.status_code == 409, other.text
    body = other.json()
    assert body["code"] == "freshness_confirmation_open"
    assert body["details"]["proposal_id"] == first["id"]
    assert body["details"]["reviewed_at"] == NEW and body["details"]["status"] == "draft"
    assert _open(client) == [first["id"]]


def test_another_person_gets_409_with_a_pointer_not_the_authors_draft(
    client_factory: Any, workspace: Any
) -> None:
    client = _client(client_factory, workspace)
    identity = ServerSideTestIdentity()
    identity.current = UserContext(user_id="alice", display_name="alice", roles=[], is_demo=True)
    client.app.state.container.identity = identity  # type: ignore[attr-defined]
    first = _confirm(client).json()
    identity.current = UserContext(user_id="bob", display_name="bob", roles=[], is_demo=True)
    again = _confirm(client)
    assert again.status_code == 409, again.text
    assert again.json()["details"]["proposal_id"] == first["id"]


def test_a_closed_confirmation_no_longer_blocks(client_factory: Any, workspace: Any) -> None:
    client = _client(client_factory, workspace)
    first = _confirm(client).json()
    assert client.delete(f"/api/drafts/{first['id']}").status_code == 204
    second = _confirm(client)
    assert second.status_code == 201, second.text
    rejected = client.post(
        f"/api/drafts/{second.json()['id']}/reject", json={"comment": "Синтетический отказ"}
    )
    assert rejected.status_code == 200, rejected.text
    third = _confirm(client)
    assert third.status_code == 201, third.text
    assert _open(client) == [third.json()["id"]]


def test_an_edited_confirmation_is_an_ordinary_proposal_and_does_not_block(
    client_factory: Any, workspace: Any
) -> None:
    client = _client(client_factory, workspace)
    first = _confirm(client).json()
    edited = first["proposed_content"].replace("Содержимое", "Изменённое содержимое")
    saved = client.put(
        f"/api/drafts/{first['id']}",
        json={"expected_version": first["edit_version"], "proposed_content": edited},
    )
    assert saved.status_code == 200, saved.text
    assert _confirm(client).status_code == 201


def test_a_confirmation_of_an_older_revision_does_not_block_the_current_one(
    client_factory: Any, workspace: Any
) -> None:
    client = _client(client_factory, workspace)
    old = _confirm(client).json()
    path = workspace / f"{DOC_ID}.md"
    path.write_text(
        path.read_text(encoding="utf-8").replace("Содержимое", "Новое содержимое"), encoding="utf-8"
    )
    current = _confirm(client)
    assert current.status_code == 201, current.text
    assert current.json()["id"] != old["id"]


def test_another_open_proposal_does_not_block_the_confirmation(client_factory: Any, workspace: Any) -> None:
    """The product decision (docs/DOCUMENT_FRESHNESS.md §4.1): a draft is not knowledge; whichever merges first wins
    and the other one stops at its next step on the changed base revision — nothing is overwritten."""
    client = _client(client_factory, workspace)
    doc = client.get(f"/api/documents/{DOC_ID}").json()
    other = client.post(
        "/api/drafts",
        json={
            "document_id": DOC_ID,
            "base_revision": doc["revision"],
            "proposed_content": doc["raw"] + "\nЕщё абзац синтетического текста.\n",
            "reason": "Синтетическая правка текста",
        },
    )
    assert other.status_code == 201, other.text
    confirmation = _confirm(client)
    assert confirmation.status_code == 201, confirmation.text
    assert sorted(_open(client)) == sorted([other.json()["id"], confirmation.json()["id"]])


def test_two_concurrent_confirmations_make_one_proposal(client_factory: Any, workspace: Any) -> None:
    client = _client(client_factory, workspace)
    proposals = client.app.state.container.proposals  # type: ignore[attr-defined]
    real_create = proposals.create
    entered = threading.Barrier(2, timeout=10)

    async def slow_create(user: Any, payload: Any) -> Any:
        import asyncio

        # Without the guard both requests are past their checks before either inserts.
        await asyncio.sleep(0.2)
        return await real_create(user, payload)

    proposals.create = slow_create
    doc = client.get(f"/api/documents/{DOC_ID}").json()
    body = {
        "base_revision": doc["revision"],
        "policy_version": doc["freshness"]["policy_version"],
        "reviewed_at": NEW,
        "reason": REASON,
    }
    results: list[Any] = []

    def run() -> None:
        entered.wait()
        results.append(client.post(f"/api/documents/{DOC_ID}/freshness/confirm", json=body))

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(r.status_code for r in results) == [200, 201], [r.text for r in results]
    assert len({r.json()["id"] for r in results}) == 1
    assert len(_open(client)) == 1


def test_gitlab_a_double_confirmation_is_one_mr(gitlab: Env) -> None:
    first = _confirm(gitlab.client, doc_id="SEM-ARCH-001")
    assert first.status_code == 201, first.text
    gitlab.ready(first.json()["id"])
    submitted = gitlab.submit(first.json()["id"]).json()
    assert submitted["status"] == "submitted_to_gitlab"
    again = _confirm(gitlab.client, doc_id="SEM-ARCH-001")
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"], again.text
    other = _confirm(gitlab.client, reviewed_at="2026-11-23", doc_id="SEM-ARCH-001")
    assert other.status_code == 409 and other.json()["details"]["status"] == "submitted_to_gitlab", other.text
    assert sum(1 for mr in gitlab.state.mrs if mr["state"] == "opened") == 1
