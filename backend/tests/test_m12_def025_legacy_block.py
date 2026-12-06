"""DEF-M12-025 (M12 audit): a document written before M12-G4 may hold an ordinary code block with the language
`skh-table` (an example, not a table). Validation runs with any flag, so with STRUCTURED_TABLES_ENABLED off every
edit of such a document — even «Изменить важность» — could not be marked ready (422), although the block is shown as
code and nothing about it changes.

Rule (docs/ADR_M12_STRUCTURED_TABLES.md §10): with the flag OFF, an invalid ```skh-table block that a CHANGE proposal
leaves byte for byte as it is in the base document is a warning (same code, `structured_table_invalid`), not an
error. A new or edited invalid block is still an error; with the flag ON every invalid block is an error; a new
document has no base, so nothing is tolerated. Synthetic data only."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from .conftest import make_doc, write_doc

DOC_ID = "DEMO-DEF025-LEG"
LEGACY = "```skh-table\nэто был просто пример кода с языком skh-table до M12\n```\n"
BROKEN = (
    '```skh-table\n{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"a","r":0,"c":0,"rowspan":0,'
    '"colspan":1,"text":"x"}]}\n```\n'
)


def _seed(workspace: Path, block: str = LEGACY) -> None:
    write_doc(
        workspace,
        f"{DOC_ID}.md",
        make_doc(DOC_ID, body=f"# Наследный\n\nТекст наследного документа.\n\n{block}\nПосле блока.\n"),
    )


def _draft(client: TestClient, content: str) -> dict[str, Any]:
    revision = client.get(f"/api/documents/{DOC_ID}").json()["revision"]
    response = client.post(
        "/api/drafts",
        json={
            "document_id": DOC_ID,
            "base_revision": revision,
            "proposed_content": content,
            "reason": "Синтетическая правка DEF-M12-025",
        },
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


def _raw(client: TestClient) -> str:
    return str(client.get(f"/api/documents/{DOC_ID}").json()["raw"])


def _table_issues(draft: dict[str, Any]) -> list[dict[str, Any]]:
    return [i for i in draft["validation"] if i["code"] == "structured_table_invalid"]


def test_flag_off_an_unchanged_legacy_block_does_not_block_an_edit_elsewhere(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _seed(workspace)
    client = client_factory()  # flag OFF (default)
    created = _draft(client, _raw(client) + "\nНовая строка, не про таблицу.\n")
    [issue] = _table_issues(created)
    assert issue["severity"] == "warning" and "не изменён" in issue["message"], issue
    assert created["can_mark_ready"] is True
    assert client.post(f"/api/drafts/{created['id']}/mark-ready").status_code == 200


def test_flag_off_the_importance_edit_of_a_legacy_document_can_be_marked_ready(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _seed(workspace)
    client = client_factory()
    revision = client.get(f"/api/documents/{DOC_ID}").json()["revision"]
    response = client.post(
        f"/api/documents/{DOC_ID}/importance",
        json={"importance": "t3", "reason": "Синтетическая важность", "base_revision": revision},
    )
    assert response.status_code == 201, response.text
    assert client.post(f"/api/drafts/{response.json()['id']}/mark-ready").status_code == 200


def test_flag_off_an_edited_or_a_new_invalid_block_is_still_an_error(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _seed(workspace)
    client = client_factory()
    raw = _raw(client)
    edited = _draft(client, raw.replace("пример кода", "пример другого кода"))
    assert [i["severity"] for i in _table_issues(edited)] == ["error"]
    assert edited["can_mark_ready"] is False
    added = _draft(client, raw + "\n" + BROKEN)
    assert sorted(i["severity"] for i in _table_issues(added)) == ["error", "warning"]
    assert added["can_mark_ready"] is False
    # the same legacy text pasted a SECOND time is new: only one copy existed in the base
    twice = _draft(client, raw + "\n" + LEGACY)
    assert sorted(i["severity"] for i in _table_issues(twice)) == ["error", "warning"]


def test_flag_on_an_unchanged_invalid_block_still_blocks(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _seed(workspace)
    client = client_factory(structured_tables_enabled=True)
    created = _draft(client, _raw(client) + "\nНовая строка.\n")
    assert [i["severity"] for i in _table_issues(created)] == ["error"]
    assert created["can_mark_ready"] is False
    assert client.post(f"/api/drafts/{created['id']}/mark-ready").status_code == 422


def test_flag_off_a_new_document_with_an_invalid_block_is_an_error(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    check = client.post(
        "/api/authoring/check",
        json={"metadata": {"title": "Синтетика"}, "body": f"# Т\n\nТекст.\n\n{LEGACY}", "origin": "manual"},
    ).json()
    assert [i["severity"] for i in check["validation"] if i["code"] == "structured_table_invalid"] == [
        "error"
    ]


def test_flag_off_the_document_page_and_issue_list_are_unchanged(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    """The load issue (snapshot) is unchanged: the block is still reported, as an error, on the document."""
    _seed(workspace)
    client = client_factory()
    issues = [i for i in client.get("/api/knowledge/issues").json() if i["document_id"] == DOC_ID]
    assert [i["code"] for i in issues] == ["structured_table_invalid"]
    html = client.get(f"/api/documents/{DOC_ID}").json()["content_html"]
    assert '<code class="language-skh-table">' in html and "md-table-error" not in html
