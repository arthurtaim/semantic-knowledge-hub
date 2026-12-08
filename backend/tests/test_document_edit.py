"""The unified document editor (docs/UNIFIED_DOCUMENT_EDITOR.md): the form of an EXISTING document → a change draft.

Only what the person changed is rewritten — each changed key on its own lines, the body after the front matter — so the
ID, type, status, template, typed relations, entity declarations, provenance, unknown keys, comments, line endings and
the BOM stay byte for byte; the draft is an ordinary `update` proposal linked to its base revision."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.document_edit import DocumentEditFields, apply_document_edit, edit_view
from app.domain.frontmatter_edit import FrontmatterLayoutError

DOC_ID = "SEM-EDIT-001"
RAW = """---
id: SEM-EDIT-001
title: Витрина клиентов
type: architecture
status: approved
owner: demo-team
synthetic: true
# a comment a person wrote: kept
tags: [semantic-layer, demo]
related_ids: [SEM-ARCH-001]
relations:
  depends_on: [SEM-ARCH-001]
entities:
  - key: DATASET-CLIENTS
    kind: dataset
    name: "Клиенты: витрина"
template: architecture
template_version: 1
x_team_custom: {keep: "as is"}
reviewed_at: 2026-11-20
updated_at: 2026-11-20
---

# Витрина клиентов

Синтетический документ для проверки единого редактора.

## Раздел
Текст раздела со ссылкой [[SEM-ARCH-001]].
"""


def _fields(**patch: Any) -> DocumentEditFields:
    view = edit_view(RAW)
    meta = view.metadata
    base: dict[str, Any] = {
        "title": meta["title"],
        "owner": meta.get("owner", ""),
        "tags": list(meta.get("tags", [])),
        "related_ids": list(meta.get("related_ids", [])),
        "source_refs": list(meta.get("source_refs", [])),
        "summary": meta.get("summary"),
        "importance": meta.get("importance"),
    }
    return DocumentEditFields(**{**base, **patch})


def _changed_lines(before: str, after: str) -> tuple[list[str], list[str]]:
    old, new = before.splitlines(), after.splitlines()
    return [line for line in old if line not in new], [line for line in new if line not in old]


# --- the pure composition ------------------------------------------------------------------------------------------


def test_an_unchanged_form_gives_the_same_bytes() -> None:
    view = edit_view(RAW)
    assert apply_document_edit(RAW, _fields(), view.body) == RAW
    # with a BOM and CRLF line endings too
    crlf = "﻿" + RAW.replace("\n", "\r\n")
    assert apply_document_edit(crlf, _fields(), edit_view(crlf).body) == crlf


def test_a_changed_title_and_tags_rewrite_only_their_own_lines() -> None:
    view = edit_view(RAW)
    after = apply_document_edit(
        RAW, _fields(title="Витрина клиентов v2", tags=["semantic-layer", "demo", "clients"]), view.body
    )
    removed, added = _changed_lines(RAW, after)
    assert removed == ["title: Витрина клиентов", "tags: [semantic-layer, demo]"]
    assert added == ["title: Витрина клиентов v2", "tags:", "- semantic-layer", "- demo", "- clients"]
    # everything a person did not touch is still there, as written
    for kept in (
        "# a comment a person wrote: kept",
        "relations:",
        "  depends_on: [SEM-ARCH-001]",
        'name: "Клиенты: витрина"',
        "template_version: 1",
        'x_team_custom: {keep: "as is"}',
        "reviewed_at: 2026-11-20",
    ):
        assert kept in after


def test_a_changed_body_keeps_the_front_matter_and_the_line_endings() -> None:
    crlf = RAW.replace("\n", "\r\n")
    body = edit_view(crlf).body.replace("Текст раздела", "Новый текст раздела")
    after = apply_document_edit(crlf, _fields(), body)
    assert after.split("\r\n---\r\n", 1)[0] == crlf.split("\r\n---\r\n", 1)[0]
    assert "Новый текст раздела со ссылкой [[SEM-ARCH-001]]." in after
    assert "\n" not in after.replace("\r\n", "")  # no bare LF slipped in


def test_cleared_and_new_values() -> None:
    view = edit_view(RAW)
    after = apply_document_edit(
        RAW, _fields(owner="", summary="Кратко о витрине.", importance="t2"), view.body
    )
    removed, added = _changed_lines(RAW, after)
    assert removed == ["owner: demo-team"]
    assert sorted(added) == sorted(["owner: unassigned", "summary: Кратко о витрине.", "importance: t2"])
    lines = after.splitlines()
    assert lines.index("importance: t2") == lines.index("status: approved") + 1
    # an empty list for a key the file does not have adds nothing
    assert "source_refs" not in apply_document_edit(RAW, _fields(source_refs=[]), view.body)
    # a cleared summary removes the key
    with_summary = apply_document_edit(RAW, _fields(summary="Кратко."), view.body)
    assert "summary:" not in apply_document_edit(with_summary, _fields(summary="  "), view.body)


def test_a_layout_that_cannot_be_edited_line_by_line_is_refused() -> None:
    flow = "---\n{id: SEM-EDIT-001, title: Витрина, type: guide, status: draft, owner: x}\n---\n\nТекст.\n"
    with pytest.raises(FrontmatterLayoutError):
        apply_document_edit(flow, DocumentEditFields(title="Другое", owner="x"), "Текст.\n")


# Values the form can show only lossily (a comma inside a source, duplicates, a YAML 1.1 boolean, an invalid level, a
# list owner, a null list, a block-style summary, untrimmed text): untouched, they must reach the diff never (review B-1).
ODD = """---
id: SEM-EDIT-002
title: Витрина рисков
type: architecture
status: approved
owner: [team-a, team-b]
synthetic: true
tags: [yes, retail, retail]
related_ids:
source_refs: ["Confluence DEMO, раздел 3"]
summary: >
  Сводка в несколько
  строк.
importance: T2
x_note: ' как есть '
---

# Витрина рисков

Текст.
"""


def test_only_the_fields_the_person_sent_are_written() -> None:
    body = edit_view(ODD).body
    # nothing sent: the same bytes, whatever the form would have shown
    assert apply_document_edit(ODD, DocumentEditFields(), body) == ODD
    # only the title sent: only the title line changes
    after = apply_document_edit(ODD, DocumentEditFields(title="Витрина рисков v2"), body)
    assert _changed_lines(ODD, after) == (["title: Витрина рисков"], ["title: Витрина рисков v2"])
    # a body-only edit leaves the whole front matter as written
    edited = apply_document_edit(ODD, DocumentEditFields(), body.replace("Текст.", "Новый текст."))
    assert edited.split("\n---\n", 1)[0] == ODD.split("\n---\n", 1)[0]


def test_a_sent_null_for_a_required_field_is_refused() -> None:
    from pydantic import ValidationError

    for key in ("title", "owner", "tags", "related_ids", "source_refs"):
        with pytest.raises(ValidationError):
            DocumentEditFields.model_validate({key: None})
    # null summary / importance: «remove the key»
    assert DocumentEditFields.model_validate({"summary": None, "importance": None}).model_fields_set == {
        "summary",
        "importance",
    }


def test_an_indented_comment_after_a_changed_key_is_kept() -> None:
    raw = RAW.replace("tags: [semantic-layer, demo]\n", "tags:\n  - semantic-layer\n  # the team's note\n")
    after = apply_document_edit(
        raw, DocumentEditFields(tags=["semantic-layer", "clients"]), edit_view(raw).body
    )
    assert "  # the team's note" in after
    assert "- clients" in after


# --- the API -------------------------------------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path: Path, client_factory: Callable[..., TestClient]) -> TestClient:
    from .conftest import PROJECT_ROOT

    knowledge = tmp_path / "kb"
    knowledge.mkdir()
    (knowledge / "SEM-ARCH-001.md").write_bytes(
        (PROJECT_ROOT / "fixtures" / "knowledge" / "SEM-ARCH-001.md").read_bytes()
    )
    (knowledge / f"{DOC_ID}.md").write_text(RAW, encoding="utf-8")
    return client_factory(local_knowledge_dir=knowledge)


def _view(client: TestClient) -> dict[str, Any]:
    response = client.get(f"/api/documents/{DOC_ID}/edit-view")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _payload(view: dict[str, Any], **patch: Any) -> dict[str, Any]:
    meta = view["metadata"]
    fields = {
        "title": meta["title"],
        "owner": meta.get("owner", ""),
        "tags": meta.get("tags", []),
        "related_ids": meta.get("related_ids", []),
        "source_refs": meta.get("source_refs", []),
        "summary": meta.get("summary"),
        "importance": meta.get("importance"),
    }
    fields.update(patch.pop("fields", {}))
    return {"fields": fields, "body": patch.pop("body", view["body"]), **patch}


def test_the_edit_view_is_the_form_of_the_current_revision(client: TestClient) -> None:
    view = _view(client)
    doc = client.get(f"/api/documents/{DOC_ID}").json()
    assert (
        view["document_id"] == DOC_ID and view["revision"] == doc["revision"] and view["path"] == doc["path"]
    )
    assert view["metadata"]["title"] == "Витрина клиентов" and view["metadata"]["template"] == "architecture"
    assert view["body"].startswith("# Витрина клиентов\n")
    assert client.get("/api/documents/NOPE-404/edit-view").status_code == 404


def test_a_change_draft_from_the_form_changes_only_what_was_edited(client: TestClient) -> None:
    view = _view(client)
    created = client.post(
        "/api/drafts",
        json={
            "document_id": DOC_ID,
            "base_revision": view["revision"],
            "reason": "Уточнить название",
            **_payload(view, fields={"title": "Витрина клиентов v2"}),
        },
    )
    assert created.status_code == 201, created.text
    draft = created.json()
    assert draft["operation"] == "update" and draft["base_revision"] == view["revision"]
    assert [
        (line["kind"], line["text"]) for line in draft["diff"]["lines"] if line["kind"] in ("add", "remove")
    ] == [
        ("remove", "title: Витрина клиентов"),
        ("add", "title: Витрина клиентов v2"),
    ]
    assert draft["document_fields"]["metadata"]["title"] == "Витрина клиентов v2"
    assert draft["document_fields"]["body"] == view["body"]


def test_a_body_only_edit_through_the_api_leaves_the_front_matter(client: TestClient) -> None:
    view = _view(client)
    created = client.post(
        "/api/drafts",
        json={
            "document_id": DOC_ID,
            "base_revision": view["revision"],
            "reason": "Только текст",
            "fields": {},
            "body": view["body"].replace("Текст раздела", "Новый текст раздела"),
        },
    )
    assert created.status_code == 201, created.text
    changed = [line["text"] for line in created.json()["diff"]["lines"] if line["kind"] in ("add", "remove")]
    assert changed == [
        "Текст раздела со ссылкой [[SEM-ARCH-001]].",
        "Новый текст раздела со ссылкой [[SEM-ARCH-001]].",
    ]


def test_saving_the_form_keeps_a_change_made_in_the_raw_editor(client: TestClient) -> None:
    view = _view(client)
    doc = client.get(f"/api/documents/{DOC_ID}").json()
    raw_edit = doc["raw"].replace('x_team_custom: {keep: "as is"}', 'x_team_custom: {keep: "changed in raw"}')
    created = client.post(
        "/api/drafts",
        json={
            "document_id": DOC_ID,
            "base_revision": view["revision"],
            "proposed_content": raw_edit,
            "reason": "Сырой текст",
        },
    ).json()
    saved = client.put(
        f"/api/drafts/{created['id']}",
        json={
            "expected_version": created["edit_version"],
            "reason": "Сырой текст и форма",
            **_payload(
                {
                    "metadata": created["document_fields"]["metadata"],
                    "body": created["document_fields"]["body"],
                },
                fields={"summary": "Кратко."},
            ),
        },
    )
    assert saved.status_code == 200, saved.text
    content = saved.json()["proposed_content"]
    assert 'x_team_custom: {keep: "changed in raw"}' in content and "summary: Кратко." in content
    # a stale version is refused, nothing is overwritten
    stale = client.put(
        f"/api/drafts/{created['id']}",
        json={"expected_version": created["edit_version"], **_payload(view, fields={"title": "Иначе"})},
    )
    assert stale.status_code == 409 and stale.json()["code"] == "draft_modified"


def test_the_check_previews_and_validates_without_storing(client: TestClient) -> None:
    view = _view(client)
    before = client.get("/api/drafts", params={"document_id": DOC_ID}).json()["total"]
    response = client.post(
        "/api/drafts/check-edit",
        json={
            "document_id": DOC_ID,
            "base_revision": view["revision"],
            **_payload(view, body=view["body"] + "\nЕщё абзац.\n"),
        },
    )
    assert response.status_code == 200, response.text
    check = response.json()
    assert "Ещё абзац." in check["content"] and "Ещё абзац." in check["preview_html"]
    assert check["path"] == view["path"] and check["error_count"] == 0
    assert client.get("/api/drafts", params={"document_id": DOC_ID}).json()["total"] == before
    # the document moved on: a conflict, never a check of another revision
    stale = client.post(
        "/api/drafts/check-edit",
        json={"document_id": DOC_ID, "base_revision": "sha256:old", **_payload(view)},
    )
    assert stale.status_code == 409 and stale.json()["code"] == "revision_conflict"


def test_either_the_raw_text_or_the_form(client: TestClient) -> None:
    view = _view(client)
    doc = client.get(f"/api/documents/{DOC_ID}").json()
    both = client.post(
        "/api/drafts",
        json={
            "document_id": DOC_ID,
            "base_revision": view["revision"],
            "proposed_content": doc["raw"],
            "reason": "Оба",
            **_payload(view),
        },
    )
    neither = client.post(
        "/api/drafts", json={"document_id": DOC_ID, "base_revision": view["revision"], "reason": "Ничего"}
    )
    assert both.status_code == 422 and neither.status_code == 422
