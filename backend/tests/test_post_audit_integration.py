"""Post-audit integration (master): gaps the post-audit subagents left outside their own files."""

from __future__ import annotations

from fastapi.testclient import TestClient


def _manual_draft(client: TestClient) -> dict[str, object]:
    doc = client.get("/api/documents/SEM-ARCH-001").json()
    content = doc["raw"].rstrip("\n") + "\n\nНовый абзац.\n"
    created = client.post(
        "/api/drafts",
        json={
            "document_id": "SEM-ARCH-001",
            "base_revision": doc["revision"],
            "proposed_content": content,
            "reason": "Уточнение раздела",
        },
    )
    assert created.status_code == 201, created.text
    detail: dict[str, object] = created.json()
    detail["_content"] = content + "Ещё строка.\n"
    return detail


def _assert_reason_refused(response: object) -> None:
    status = getattr(response, "status_code")
    text = getattr(response, "text")
    assert status == 422, text
    assert "reason" in text, text


def test_a_typed_draft_keeps_the_typed_reason_bound_on_save(client: TestClient) -> None:
    """The import bound (64 000) is for drafts the bulk import created; a typed draft saved without `origin` keeps
    the 2000-character bound of a reason a person types."""
    detail = _manual_draft(client)
    saved = client.put(
        f"/api/drafts/{detail['id']}",
        json={
            "expected_version": detail["edit_version"],
            "reason": "т" * 2001,
            "proposed_content": detail["_content"],
        },
    )
    _assert_reason_refused(saved)


def test_a_typed_draft_cannot_claim_the_import_bound_through_the_request(client: TestClient) -> None:
    """The STORED origin decides the bound: a request saying `origin: import` does not lift it for a typed draft."""
    detail = _manual_draft(client)
    saved = client.put(
        f"/api/drafts/{detail['id']}",
        json={
            "expected_version": detail["edit_version"],
            "reason": "т" * 2001,
            "origin": "import",
            "proposed_content": detail["_content"],
        },
    )
    _assert_reason_refused(saved)
