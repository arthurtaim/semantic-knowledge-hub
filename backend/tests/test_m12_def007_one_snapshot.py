"""DEF-M12-007 (P2): one «История решений» request reads exactly ONE reader-scoped knowledge snapshot; the document,
its links (`supersedes`, ADR links), the MR match of every revision and the generation label are all computed from it.
A sync landing in the middle of the request therefore cannot «confirm» a replacement that no single snapshot holds.
Local backend, synthetic documents."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.models import UserContext

from .conftest import make_doc, write_doc

BODY = "# Документ\n\nСинтетический текст документа для проверки одного снимка истории решений.\n"
OLD = make_doc("DEF7-OLD", title="Старый регламент", status="deprecated", body=BODY)
NEW_APPROVED = make_doc("DEF7-NEW", title="Новый регламент", body=BODY)
NEW_DRAFT_SUPERSEDES = make_doc(
    "DEF7-NEW",
    title="Новый регламент",
    status="draft",
    body=BODY,
    extra="relations:\n  supersedes: [DEF7-OLD]\n",
)


def _count_snapshots(client: TestClient, on_read: Callable[[int], None] | None = None) -> list[int]:
    """Wrap the knowledge repository's snapshot read; every service of the request goes through it."""
    repository = client.app.state.container.repository  # type: ignore[attr-defined]
    original = repository.snapshot
    calls: list[int] = []

    async def counted(user: UserContext) -> KnowledgeSnapshot:
        snapshot: KnowledgeSnapshot = await original(user)
        calls.append(1)
        if on_read is not None:
            on_read(len(calls))
        return snapshot

    repository.snapshot = counted
    return calls


def _history(client: TestClient, doc_id: str) -> dict[str, Any]:
    response = client.get(f"/api/documents/{doc_id}/decisions")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def test_def007_a_sync_after_the_first_read_never_mixes_into_the_answer(
    workspace: Path, client_factory: Callable[..., TestClient]
) -> None:
    write_doc(workspace, "DEF7-OLD.md", OLD)
    write_doc(workspace, "DEF7-NEW.md", NEW_APPROVED)
    client = client_factory()
    _history(client, "DEF7-OLD")  # warm-up: the index of this generation exists

    def land_snapshot_two(reads: int) -> None:
        # right after the request's first snapshot read, B becomes a DRAFT declaring supersedes
        if reads == 1:
            write_doc(workspace, "DEF7-NEW.md", NEW_DRAFT_SUPERSEDES)

    calls = _count_snapshots(client, land_snapshot_two)
    first = _history(client, "DEF7-OLD")
    assert len(calls) == 1, f"one request read {len(calls)} snapshots"
    # snapshot 1: B approved, no supersedes — so nothing replaces A in this answer
    assert [e for e in first["events"] if e["kind"] == "superseded_by"] == []
    assert first["summary"]["superseded_by"] == 0
    # the next request reads snapshot 2: B is a draft, its claim is shown and never confirmed
    second = _history(client, "DEF7-OLD")
    claims = [e for e in second["events"] if e["kind"] == "superseded_by"]
    assert [e["document"]["id"] for e in claims] == ["DEF7-NEW"]
    assert claims[0]["supersedes_confirmed"] is False and claims[0]["evidence_eligible"] is False
    assert second["summary"]["superseded_by"] == 0


def test_def007_the_mr_match_uses_the_same_snapshot_as_the_document(
    workspace: Path, client_factory: Callable[..., TestClient]
) -> None:
    write_doc(workspace, "DEF7-NEW.md", NEW_APPROVED)
    client = client_factory()
    doc = client.get("/api/documents/DEF7-NEW").json()
    proposed = doc["raw"].rstrip("\n") + "\n\nУточнение из предложения.\n"
    draft = client.post(
        "/api/drafts",
        json={
            "document_id": "DEF7-NEW",
            "base_revision": doc["revision"],
            "proposed_content": proposed,
            "reason": "Синтетическая правка DEF-M12-007",
        },
    ).json()
    write_doc(workspace, "DEF7-NEW.md", proposed)  # the merge reached the knowledge base
    revision = client.get("/api/documents/DEF7-NEW").json()["revision"]
    store = client.app.state.container.proposals._store  # type: ignore[attr-defined]
    assert store.transition(
        draft["id"],
        {"draft"},
        "merged",
        external_url="https://gitlab.mock.example/semantic/knowledge/-/merge_requests/7",
        merged_revision=revision,
        merged_revision_proof="merge_commit",
        synced_at=datetime(2026, 12, 4, 10, 0, tzinfo=UTC).isoformat(),
    )

    def change_after_first_read(reads: int) -> None:
        if reads == 1:  # another author changes the file right after the request read its snapshot
            write_doc(workspace, "DEF7-NEW.md", proposed + "\nПравка другого автора.\n")

    calls = _count_snapshots(client, change_after_first_read)
    data = _history(client, "DEF7-NEW")
    assert len(calls) == 1
    current = data["current_revision"]
    # the answer is the first snapshot's — its revision, its MR — never a revision mixed with another snapshot
    assert data["revision"] == current["revision"] == revision
    assert current["state"] == "verified_merge_request" and current["proposal_id"] == draft["id"]
    assert data["generation"].startswith("g")
    after = _history(client, "DEF7-NEW")["current_revision"]
    assert after["revision"] != revision and after["state"] == "not_verified"
