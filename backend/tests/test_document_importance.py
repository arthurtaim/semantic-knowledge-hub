"""Document importance tiers, the WRITE side (docs/DOCUMENT_SCHEMA.md «importance»): written to the YAML only when set,
kept on every re-save, the review gate of NEW documents (a draft saves without a level), the change of an existing
document through an ordinary change proposal that touches only the `importance` line, templates that keep the level,
and the guarantee that no AI path sets or changes it. Synthetic documents only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from app.domain.importance import IMPORTANCE_VALUES, frontmatter_importance
from app.domain.schema import split_frontmatter
from tests.conftest import make_doc, write_doc
from tests.test_document_importance_read import refresh, seed_levels


def new_draft(client: TestClient, **metadata: Any) -> dict[str, Any]:
    response = client.post(
        "/api/authoring/drafts",
        json={
            "template_id": None,
            "metadata": {"title": "Новый документ о важности", "owner": "semantic-team", **metadata},
            "body": "# Новый документ о важности\n\nСинтетический текст нового документа достаточной длины.\n",
            "reason": "Проверка уровня важности",
        },
    )
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


def save(client: TestClient, draft: dict[str, Any], **metadata: Any) -> Any:
    meta = {k: v for k, v in draft["new_document"]["metadata"].items() if k in ALLOWED_META}
    meta.update(metadata)
    return client.put(
        f"/api/drafts/{draft['id']}",
        json={
            "expected_version": draft["edit_version"],
            "metadata": meta,
            "body": draft["new_document"]["body"],
        },
    )


ALLOWED_META = {"id", "title", "owner", "tags", "related_ids", "source_refs", "summary", "importance", "type"}


# --- backend 4-6: authoring of a new document ---------------------------------------------------------------------
def test_written_to_yaml_only_when_set(client: TestClient) -> None:
    with_level = new_draft(client, importance="t2")
    meta = yaml.safe_load(split_frontmatter(with_level["proposed_content"])[0])
    assert meta["importance"] == "t2" and "importance: t2\n" in with_level["proposed_content"]
    assert with_level["importance"] == "t2" and with_level["new_document"]["metadata"]["importance"] == "t2"
    without = new_draft(client, title="Документ без уровня")
    assert "importance" not in without["proposed_content"]  # never `importance: null`
    assert without["importance"] is None


def test_invalid_value_in_the_form_is_a_clear_blocking_error(client: TestClient) -> None:
    response = client.post(
        "/api/authoring/drafts",
        json={
            "metadata": {"title": "Неверный уровень", "importance": "T2"},
            "body": "# Неверный уровень\n\nСинтетический текст нового документа достаточной длины.\n",
            "reason": "Проверка ошибки",
        },
    )
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "invalid_importance" and all(v in body["message"] for v in IMPORTANCE_VALUES)


def test_kept_in_the_draft_restored_changed_and_cleared(client: TestClient) -> None:
    draft = new_draft(client, importance="t2")
    reopened = client.get(f"/api/drafts/{draft['id']}").json()
    assert reopened["new_document"]["metadata"]["importance"] == "t2"
    # a save that does not touch the field keeps it
    kept = save(client, reopened, title="Новое название документа")
    assert kept.status_code == 200, kept.text
    assert kept.json()["importance"] == "t2" and "importance: t2" in kept.json()["proposed_content"]
    changed = save(client, kept.json(), importance="t3").json()
    assert changed["importance"] == "t3"
    cleared = save(client, changed, importance=None).json()
    assert cleared["importance"] is None and "importance" not in cleared["proposed_content"]


def test_new_document_cannot_go_to_review_without_a_level(client: TestClient) -> None:
    draft = new_draft(client)
    assert draft["importance_required"] is True and draft["error_count"] == 0
    refused = client.post(f"/api/drafts/{draft['id']}/mark-ready")
    assert refused.status_code == 422 and refused.json()["code"] == "importance_required"
    assert "T1 — Опорный" in refused.json()["message"]
    assert client.get(f"/api/drafts/{draft['id']}").json()["status"] == "draft"  # saving stays allowed
    chosen = save(client, draft, importance="t4").json()
    assert chosen["importance_required"] is False
    ready = client.post(f"/api/drafts/{draft['id']}/mark-ready")
    assert ready.status_code == 200 and ready.json()["status"] == "ready_for_review"


def test_edits_of_existing_documents_without_a_level_are_not_blocked(client: TestClient) -> None:
    doc = client.get("/api/documents/SEM-STD-001").json()
    created = client.post(
        "/api/drafts",
        json={
            "document_id": doc["id"],
            "base_revision": doc["revision"],
            "proposed_content": doc["raw"].rstrip("\n") + "\n\nУточнение без уровня важности.\n",
            "reason": "Правка без уровня",
        },
    ).json()
    assert created["importance"] is None and created["importance_required"] is False
    ready = client.post(f"/api/drafts/{created['id']}/mark-ready")
    assert ready.status_code == 200, ready.text


# --- backend 7: changing the level of an existing document --------------------------------------------------------
def change(client: TestClient, doc_id: str, importance: str | None, **extra: Any) -> Any:
    doc = client.get(f"/api/documents/{doc_id}").json()
    payload = {
        "importance": importance,
        "reason": "Документ стал опорным для команды",
        "base_revision": doc["revision"],
        **extra,
    }
    return client.post(f"/api/documents/{doc_id}/importance", json=payload)


def test_change_of_an_existing_document_is_an_ordinary_change_proposal(
    client: TestClient, workspace: Path
) -> None:
    source = workspace / "SEM-ARCH-001.md"
    before = source.read_text(encoding="utf-8")
    response = change(client, "SEM-ARCH-001", "t1")
    assert response.status_code == 201, response.text
    proposal = response.json()
    assert proposal["operation"] == "update" and proposal["status"] == "draft"
    assert proposal["origin"] == "manual" and proposal["importance"] == "t1"
    assert "Документ стал опорным для команды" in proposal["reason"]
    assert "Не определён" in proposal["reason"] and "T1 — Опорный" in proposal["reason"]
    # ONLY the importance line is added: the ID, every other metadata line and the body are kept byte for byte
    assert proposal["additions"] == 1 and proposal["deletions"] == 0
    added = [line["text"] for line in proposal["diff"]["lines"] if line["kind"] == "add"]
    assert added == ["importance: t1"]
    assert proposal["proposed_content"].replace("importance: t1\n", "") == before
    assert source.read_text(encoding="utf-8") == before  # the document itself never changes here
    assert client.get("/api/documents/SEM-ARCH-001").json()["importance"] is None


def test_change_replaces_and_clears_an_existing_line(client: TestClient, workspace: Path) -> None:
    seed_levels(workspace)
    refresh(client)
    replaced = change(client, "SEM-IMP-003", "t1").json()
    assert [
        (line["kind"], line["text"])
        for line in replaced["diff"]["lines"]
        if line["kind"] in ("add", "remove")
    ] == [
        ("remove", "importance: t3"),
        ("add", "importance: t1"),
    ]
    cleared = change(client, "SEM-IMP-002", None).json()
    assert [
        (line["kind"], line["text"]) for line in cleared["diff"]["lines"] if line["kind"] in ("add", "remove")
    ] == [("remove", "importance: t2")]
    assert "T2 — Значимый" in cleared["reason"] and "Не определён" in cleared["reason"]


def test_change_checks_the_base_revision_and_refuses_a_no_op(client: TestClient, workspace: Path) -> None:
    stale = change(client, "SEM-ARCH-001", "t1", base_revision="0" * 40)
    assert stale.status_code == 409 and stale.json()["code"] == "revision_conflict"
    same = change(client, "SEM-ARCH-001", None)
    assert same.status_code == 422 and same.json()["code"] == "importance_unchanged"
    invalid = change(client, "SEM-ARCH-001", "T1")
    assert invalid.status_code == 422 and invalid.json()["code"] == "invalid_importance"
    short = change(client, "SEM-ARCH-001", "t2", reason="no")
    assert short.status_code == 422
    missing = client.post(
        "/api/documents/NO-SUCH-DOC/importance",
        json={"importance": "t1", "reason": "Причина изменения", "base_revision": "abc"},
    )
    assert missing.status_code == 404


def test_an_invalid_value_in_a_file_can_be_fixed_through_the_change(
    client: TestClient, workspace: Path
) -> None:
    write_doc(workspace, "SEM-IMP-030.md", make_doc("SEM-IMP-030", extra="importance: High\n"))
    refresh(client)
    proposal = change(client, "SEM-IMP-030", "t2").json()
    assert [
        (line["kind"], line["text"])
        for line in proposal["diff"]["lines"]
        if line["kind"] in ("add", "remove")
    ] == [
        ("remove", "importance: High"),
        ("add", "importance: t2"),
    ]
    assert proposal["error_count"] == 0


def test_a_proposal_whose_file_keeps_an_invalid_value_is_blocked(client: TestClient) -> None:
    doc = client.get("/api/documents/SEM-STD-001").json()
    created = client.post(
        "/api/drafts",
        json={
            "document_id": doc["id"],
            "base_revision": doc["revision"],
            "proposed_content": doc["raw"].replace("status:", "importance: T2\nstatus:", 1),
            "reason": "Неверный уровень",
        },
    ).json()
    assert "invalid_importance" in {i["code"] for i in created["validation"] if i["severity"] == "error"}
    assert client.post(f"/api/drafts/{created['id']}/mark-ready").status_code == 422


# --- backend 10: templates (the domain rule is in test_document_importance_read.py) ---------------------
def test_applying_a_template_to_a_draft_keeps_its_level(client: TestClient) -> None:
    draft = new_draft(client, importance="t3")
    preview = client.post(f"/api/drafts/{draft['id']}/apply-template/preview", json={"template_id": "adr"})
    assert preview.status_code == 200, preview.text
    applied = client.post(
        f"/api/drafts/{draft['id']}/apply-template",
        json={
            "template_id": "adr",
            "template_version": preview.json()["template_version"],
            "expected_version": draft["edit_version"],
        },
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["importance"] == "t3" and applied.json()["template_id"] == "adr"


def test_applying_a_template_to_a_document_keeps_its_level(client: TestClient, workspace: Path) -> None:
    seed_levels(workspace)
    refresh(client)
    doc = client.get("/api/documents/SEM-IMP-001").json()
    preview = client.post(
        "/api/documents/SEM-IMP-001/apply-template/preview", json={"template_id": "adr"}
    ).json()
    created = client.post(
        "/api/documents/SEM-IMP-001/apply-template",
        json={
            "template_id": "adr",
            "template_version": preview["template_version"],
            "base_revision": doc["revision"],
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["importance"] == "t1"
    assert "importance" not in {
        line["text"].split(":")[0] for line in created.json()["diff"]["lines"] if line["kind"] != "context"
    }


def test_templates_have_no_default_importance(client: TestClient) -> None:
    for template in client.get("/api/authoring/templates").json():
        assert "importance" not in template and "default_importance" not in template


# --- backend 13: no automatic assignment by AI ---------------------------------------------------------------------
def test_ai_created_drafts_never_get_a_level(client: TestClient) -> None:
    proposal = client.post(
        "/api/ai/proposals",
        json={
            "kind": "draft_from_prompt",
            "prompt": "Нужен регламент выгрузки справочника",
            "title": "Выгрузка",
        },
    ).json()
    accepted = client.post(f"/api/ai/proposals/{proposal['id']}/accept", json={"item_ids": ["draft"]}).json()
    draft = client.get(f"/api/drafts/{accepted['result_draft_id']}").json()
    assert draft["origin"] == "ai_suggestion" and draft["importance"] is None
    assert "importance" not in draft["proposed_content"] and draft["importance_required"] is True
    # the person sets the level of an AI-created draft by hand (the stored origin stays ai_suggestion)
    chosen = save(client, draft, importance="t3")
    assert chosen.status_code == 200 and chosen.json()["importance"] == "t3"


def test_ai_metadata_suggestions_never_offer_importance(client: TestClient) -> None:
    draft = new_draft(client, importance="t2")
    proposal = client.post(
        "/api/ai/proposals", json={"kind": "suggest_metadata", "draft_id": draft["id"]}
    ).json()
    assert all(item.get("field") != "importance" for item in proposal["items"])
    applicable = [i["id"] for i in proposal["items"] if i["applicable"]]
    if applicable:
        accepted = client.post(f"/api/ai/proposals/{proposal['id']}/accept", json={"item_ids": applicable})
        assert accepted.status_code == 200, accepted.text
        assert client.get(f"/api/drafts/{draft['id']}").json()["importance"] == "t2"


def test_ai_edit_suggestion_that_changes_the_level_is_refused_with_a_note(
    client: TestClient, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_levels(workspace)
    refresh(client)
    proposals = client.app.state.container.proposals  # type: ignore[attr-defined]

    async def rewrite(instruction: str, document_markdown: str) -> str:
        return document_markdown.replace("importance: t3", "importance: t1") + "\nИИ дописал абзац.\n"

    monkeypatch.setattr(proposals._ai, "suggest_edit", rewrite)
    doc = client.get("/api/documents/SEM-IMP-003").json()
    response = client.post(
        "/api/drafts/suggest",
        json={
            "document_id": doc["id"],
            "base_revision": doc["revision"],
            "instruction": "Сделай документ опорным",
        },
    )
    assert response.status_code == 200, response.text
    suggestion = response.json()
    assert frontmatter_importance(suggestion["proposed_content"]) == "t3"  # not silently applied
    assert "ИИ дописал абзац." in suggestion["proposed_content"]
    assert any("важност" in w.lower() for w in suggestion["warnings"])


def test_ai_originated_proposal_cannot_change_the_level(client: TestClient, workspace: Path) -> None:
    seed_levels(workspace)
    refresh(client)
    doc = client.get("/api/documents/SEM-IMP-004").json()
    created = client.post(
        "/api/drafts",
        json={
            "document_id": doc["id"],
            "base_revision": doc["revision"],
            "proposed_content": doc["raw"].replace("importance: t4", "importance: t1"),
            "reason": "Предложение ИИ",
            "origin": "ai_suggestion",
        },
    ).json()
    errors = [i for i in created["validation"] if i["severity"] == "error"]
    assert [i["code"] for i in errors] == ["ai_cannot_change_importance"]
    assert client.post(f"/api/drafts/{created['id']}/mark-ready").status_code == 422
    # an AI proposal that leaves the level alone is fine
    kept = client.post(
        "/api/drafts",
        json={
            "document_id": doc["id"],
            "base_revision": doc["revision"],
            "proposed_content": doc["raw"].rstrip("\n") + "\n\nДобавлено ИИ.\n",
            "reason": "Предложение ИИ без уровня",
            "origin": "ai_suggestion",
        },
    ).json()
    assert not [i for i in kept["validation"] if i["severity"] == "error"]
