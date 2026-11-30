"""M10 release remediation, phase 1 (independent audit M8–M10 at b86da94): DEF-25 (one draft per decision, also under
concurrency) and DEF-33 (a submit is exactly the reviewed preview). Synthetic documents only."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.domain.models import UserContext
from app.domain.proposals import DraftCreate
from app.services.proposals import ProposalStore
from tests.conftest import CLIENT_HEADERS
from tests.test_relationship_discovery import (  # noqa: F401 — `kb` is a fixture
    API,
    candidates,
    kb,
    preview_fingerprint,
    review,
    run,
)

USER = UserContext(user_id="local-demo-user", display_name="Demo")


def _accepted(client: TestClient, predicate: str) -> dict[str, Any]:
    cand = next(
        c for c in candidates(client) if c["predicate"] == predicate and c["source_doc_id"] == "DEMO-RD-A"
    )
    accepted = review(client, cand, "accept")
    assert accepted.status_code == 200, accepted.text
    return accepted.json()  # type: ignore[no-any-return]


def _drafts_for(client: TestClient, doc_id: str) -> list[dict[str, Any]]:
    return [d for d in client.get("/api/drafts").json()["items"] if d["document_id"] == doc_id]


# --- DEF-25 -----------------------------------------------------------------------------------------------------------
@pytest.mark.usefixtures("kb")
def test_def25_concurrent_http_submits_of_one_decision_create_one_draft(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    run(client, mode="rules")
    cand = _accepted(client, "writes_to")
    fingerprint = preview_fingerprint(client, [cand["id"]])  # one preview, six clicks (DEF-33)
    app = client.app

    async def burst() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost", headers=CLIENT_HEADERS
        ) as ac:
            return await asyncio.gather(
                *[
                    ac.post(
                        f"{API}/candidates/submit",
                        json={
                            "candidate_ids": [cand["id"]],
                            "client_request_id": f"rem-burst-{n:04d}",
                            "preview_fingerprint": fingerprint,
                        },
                    )
                    for n in range(6)
                ]
            )

    responses = client.portal.call(burst)  # type: ignore[union-attr]
    assert {r.status_code for r in responses} == {200}
    proposal_ids = {r.json()["proposals"][0]["id"] for r in responses}
    assert len(proposal_ids) == 1 and len(_drafts_for(client, "DEMO-RD-A")) == 1
    events = client.get(f"{API}/candidates/{cand['id']}").json()["events"]
    assert [e["action"] for e in events] == ["accept", "submit"]


@pytest.mark.usefixtures("kb")
def test_def25_one_draft_per_client_request_id_even_without_the_submit_lock(
    client_factory: Callable[..., TestClient],
) -> None:
    """The proposal store itself refuses a second draft for the same (author, client_request_id)."""
    client = client_factory()
    proposals = client.app.state.container.proposals  # type: ignore[attr-defined]
    doc = client.get("/api/documents/DEMO-RD-A").json()
    payload = DraftCreate(
        document_id="DEMO-RD-A",
        base_revision=doc["revision"],
        proposed_content=doc["raw"] + "\nСинтетическая правка.\n",
        reason="Проверка идемпотентности",
        client_request_id="rem-same-request-0001",
    )

    async def burst() -> list[Any]:
        return await asyncio.gather(*[proposals.create(USER, payload) for _ in range(5)])

    created = client.portal.call(burst)  # type: ignore[union-attr]
    assert len({d.id for d in created}) == 1 and len(_drafts_for(client, "DEMO-RD-A")) == 1


def test_def25_a_store_with_old_duplicates_still_opens(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite3"
    ProposalStore(path).close()
    conn = sqlite3.connect(path)
    conn.execute("DROP INDEX proposals_client_request")
    for n in (1, 2):
        conn.execute(
            "INSERT INTO proposals (id, document_id, document_title, document_path, source, base_revision, "
            "base_content, proposed_content, reason, origin, author, status, validation_json, additions, deletions, "
            "created_at, updated_at, client_request_id) VALUES (?, 'D', 'T', 'p.md', 'local', 'r', '', 'x', 'why', "
            "'human', 'u', 'draft', '[]', 0, 0, 'now', 'now', 'dup-request-0001')",
            (f"p{n}",),
        )
    conn.commit()
    conn.close()
    store = ProposalStore(path)  # duplicates from before the index: no crash, in-process check only
    assert store.client_request_unique is False
    store.close()
    assert ProposalStore(tmp_path / "fresh.sqlite3").client_request_unique is True


# --- DEF-33 -----------------------------------------------------------------------------------------------------------
@pytest.mark.usefixtures("kb")
def test_def33_a_submit_must_be_the_previewed_selection(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory()
    run(client, mode="rules")
    a = _accepted(client, "writes_to")
    b = _accepted(client, "applies_to")
    preview = client.post(f"{API}/candidates/preview-promotion", json={"candidate_ids": [a["id"]]})
    assert preview.status_code == 200, preview.text
    fingerprint = preview.json()["fingerprint"]
    widened = client.post(
        f"{API}/candidates/submit",
        json={
            "candidate_ids": [a["id"], b["id"]],
            "client_request_id": "rem-wide-0001",
            "preview_fingerprint": fingerprint,
        },
    )
    assert widened.status_code == 409 and widened.json()["code"] == "preview_mismatch"
    assert _drafts_for(client, "DEMO-RD-A") == []  # nothing was created for an unseen diff
    exact = client.post(
        f"{API}/candidates/submit",
        json={
            "candidate_ids": [a["id"]],
            "client_request_id": "rem-exact-0001",
            "preview_fingerprint": fingerprint,
        },
    )
    assert exact.status_code == 200, exact.text
    replay = client.post(
        f"{API}/candidates/submit",
        json={
            "candidate_ids": [a["id"]],
            "client_request_id": "rem-exact-0001",
            "preview_fingerprint": fingerprint,
        },
    )
    assert (
        replay.status_code == 200
        and replay.json()["proposals"][0]["id"] == exact.json()["proposals"][0]["id"]
    )


@pytest.mark.usefixtures("kb")
def test_def33_an_edit_after_the_preview_invalidates_it(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory()
    run(client, mode="rules")
    a = _accepted(client, "writes_to")
    fingerprint = client.post(
        f"{API}/candidates/preview-promotion", json={"candidate_ids": [a["id"]]}
    ).json()["fingerprint"]
    edited = review(client, a, "edit", edit={"predicate": "reads_from"}, reason="Поток читает, а не пишет")
    assert edited.status_code == 200, edited.text
    # DEF-30: DEMO-RD-B still says the flow WRITES into the dataset — an opposite direction needs a reason
    accepted = review(client, edited.json(), "accept", reason="DEMO-RD-B устарел: поток только читает")
    assert accepted.status_code == 200, accepted.text
    stale = client.post(
        f"{API}/candidates/submit",
        json={
            "candidate_ids": [a["id"]],
            "client_request_id": "rem-stale-0001",
            "preview_fingerprint": fingerprint,
        },
    )
    assert stale.status_code == 409 and stale.json()["code"] == "preview_mismatch"
