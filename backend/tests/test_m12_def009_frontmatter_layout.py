"""DEF-M12-009: the line writer finds the key by the YAML parser — a quoted key is the key, the words `reviewed_at:`
inside a multi-line quoted title are not — and changes only the key's own lines; a layout it cannot edit that way is
refused (422), never re-serialised (comments, quotes and list styles would be lost). Synthetic documents only."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.frontmatter_edit import FrontmatterLayoutError, set_frontmatter_value
from app.domain.importance import set_importance
from app.domain.schema import load_frontmatter, split_frontmatter
from tests.conftest import TEST_TODAY

NEW = TEST_TODAY.isoformat()
REASON = "Перечитал документ целиком, расхождений нет."
RICH = (
    "---\n"
    "# комментарий в начале YAML\n"
    "id: TEST-DEF009\n"
    'title: "Документ: с двоеточием"\n'
    "type: process\n"
    "status: approved\n"
    "owner: test-team   # владелец\n"
    "tags: [demo, 'b-tag']\n"
    "x_nested:\n"
    "  reviewed_at: 2001-01-01\n"
    "summary: |\n"
    "  reviewed_at: 2002-02-02\n"
    "  Краткое описание документа.\n"
    "reviewed_at: 2026-08-26\n"
    "importance: t2\n"
    "related_ids:\n"
    "- SEM-ARCH-001\n"
    "# комментарий в конце YAML\n"
    "synthetic: true\n"
    "---\n"
    "\n"
    "# Заголовок\n"
    "\n"
    "reviewed_at: 2003-03-03 в теле документа\n"
)
MULTILINE_TITLE = RICH.replace(
    'title: "Документ: с двоеточием"\n',
    'title: "Документ про\nreviewed_at: 2026-01-01 и\nstatus: draft прочее"\n',
)


def _meta(text: str) -> dict[str, Any]:
    return load_frontmatter(split_frontmatter(text)[0])


@pytest.mark.parametrize("quoted", ['"reviewed_at"', "'reviewed_at'"])
def test_a_quoted_key_is_replaced_on_its_own_line(quoted: str) -> None:
    text = RICH.replace("reviewed_at: 2026-08-26\n", f"{quoted}: 2026-08-26\n")
    result = set_frontmatter_value(text, "reviewed_at", TEST_TODAY)
    assert result == text.replace(f"{quoted}: 2026-08-26\n", f"reviewed_at: {NEW}\n")


def test_a_quoted_importance_key_is_replaced_on_its_own_line() -> None:
    text = RICH.replace("importance: t2\n", '"importance": t2\n')
    assert set_importance(text, "t3") == text.replace('"importance": t2\n', "importance: t3\n")
    assert set_importance(text, None) == text.replace('"importance": t2\n', "")


def test_text_inside_a_multiline_title_is_not_the_key() -> None:
    result = set_frontmatter_value(MULTILINE_TITLE, "reviewed_at", TEST_TODAY)
    assert result == MULTILINE_TITLE.replace("\nreviewed_at: 2026-08-26\n", f"\nreviewed_at: {NEW}\n")
    assert _meta(result) == {**_meta(MULTILINE_TITLE), "reviewed_at": TEST_TODAY}


def test_a_missing_key_goes_after_the_real_anchor_not_after_text_in_a_title() -> None:
    text = MULTILINE_TITLE.replace("reviewed_at: 2026-08-26\n", "")
    result = set_frontmatter_value(text, "reviewed_at", TEST_TODAY, after=("status",))
    assert result == text.replace("status: approved\n", f"status: approved\nreviewed_at: {NEW}\n")
    assert _meta(result) == {**_meta(text), "reviewed_at": TEST_TODAY}


def test_block_values_and_comments_around_the_key() -> None:
    block = RICH.replace("reviewed_at: 2026-08-26\n", "reviewed_at:\n  2026-08-26\n# после даты\n")
    assert set_frontmatter_value(block, "reviewed_at", TEST_TODAY) == block.replace(
        "reviewed_at:\n  2026-08-26\n", f"reviewed_at: {NEW}\n"
    )
    listed = RICH.replace("importance: t2\n", "importance:\n  - t1\n  - t2\n# комментарий\n")
    assert set_importance(listed, "t3") == listed.replace("importance:\n  - t1\n  - t2\n", "importance: t3\n")


@pytest.mark.parametrize(
    "front",
    [
        "{id: TEST-DEF009, title: T, type: process, status: approved, owner: o, reviewed_at: 2026-08-26}",
        "  id: TEST-DEF009\n  title: T\n  type: process\n  status: approved\n  reviewed_at: 2026-08-26",
        "? reviewed_at\n: 2026-08-26\nid: TEST-DEF009",
    ],
)
def test_a_layout_that_cannot_be_edited_line_by_line_is_refused_not_rewritten(front: str) -> None:
    text = f"---\n{front}\n---\n\n# Заголовок\n"
    assert _meta(text)["reviewed_at"] == date(2026, 8, 26)
    with pytest.raises(FrontmatterLayoutError) as caught:
        set_frontmatter_value(text, "reviewed_at", TEST_TODAY)
    assert caught.value.code == "frontmatter_layout_unsupported" and "reviewed_at" in caught.value.message


def test_inserting_into_a_flow_mapping_is_refused() -> None:
    text = "---\n{id: TEST-DEF009, title: T, type: process, status: approved, owner: o}\n---\n\n# Заголовок\n"
    with pytest.raises(FrontmatterLayoutError):
        set_importance(text, "t1")


# --- API ---------------------------------------------------------------------------------------------------------
def _confirm(client: TestClient) -> Any:
    doc = client.get("/api/documents/TEST-DEF009").json()
    return client.post(
        "/api/documents/TEST-DEF009/freshness/confirm",
        json={
            "base_revision": doc["revision"],
            "policy_version": doc["freshness"]["policy_version"],
            "reviewed_at": NEW,
            "reason": REASON,
        },
    )


def _rows(client: TestClient) -> list[Any]:
    store = client.app.state.container.proposals._store  # type: ignore[attr-defined]
    return list(store.list_rows(None, None, exclude_author=None, open_only=False))


def test_api_quoted_key_and_multiline_title_change_one_line(client_factory: Any, workspace: Any) -> None:
    for text, old in (
        (
            RICH.replace("reviewed_at: 2026-08-26\n", '"reviewed_at": 2026-08-26\n'),
            '\n"reviewed_at": 2026-08-26\n',
        ),
        (MULTILINE_TITLE, "\nreviewed_at: 2026-08-26\n"),
    ):
        (workspace / "TEST-DEF009.md").write_bytes(text.encode("utf-8"))
        client = client_factory()
        response = _confirm(client)
        assert response.status_code == 201, response.text
        proposal = response.json()
        assert proposal["proposed_content"] == text.replace(old, f"\nreviewed_at: {NEW}\n")
        assert (proposal["additions"], proposal["deletions"]) == (1, 1)


def test_api_refuses_an_unsupported_layout_with_422_and_creates_nothing(
    client_factory: Any, workspace: Any
) -> None:
    text = (
        "---\n{id: TEST-DEF009, title: Т, type: process, status: approved, owner: test-team, tags: [demo], importance: t1, "
        "reviewed_at: 2026-08-26, synthetic: true}\n---\n\n# Заголовок\n\nСинтетический текст.\n"
    )
    (workspace / "TEST-DEF009.md").write_bytes(text.encode("utf-8"))
    client = client_factory()
    response = _confirm(client)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "freshness_layout_unsupported"
    assert "reviewed_at" in response.json()["message"]
    doc = client.get("/api/documents/TEST-DEF009").json()
    importance = client.post(
        "/api/documents/TEST-DEF009/importance",
        json={"importance": "t3", "reason": "Синтетическая смена уровня.", "base_revision": doc["revision"]},
    )
    assert importance.status_code == 422, importance.text
    assert importance.json()["code"] == "importance_layout_unsupported"
    assert _rows(client) == []
    assert (workspace / "TEST-DEF009.md").read_bytes() == text.encode("utf-8")


def test_ai_suggestion_in_an_unsupported_layout_says_the_level_was_not_put_back(
    client_factory: Any, workspace: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The writer no longer re-serialises: when the person's level cannot be put back line by line, the suggestion says
    so (and the proposal stays refused by `ai_cannot_change_importance`) instead of claiming it was restored."""
    text = (
        "---\n{id: TEST-DEF009, title: Т, type: process, status: approved, owner: test-team, tags: [demo], "
        "importance: t3, reviewed_at: 2026-08-26, synthetic: true}\n---\n\n# Заголовок\n\nСинтетический текст.\n"
    )
    (workspace / "TEST-DEF009.md").write_bytes(text.encode("utf-8"))
    client = client_factory()
    proposals = client.app.state.container.proposals  # type: ignore[attr-defined]

    async def rewrite(instruction: str, document_markdown: str) -> str:
        return document_markdown.replace("importance: t3", "importance: t1")

    monkeypatch.setattr(proposals._ai, "suggest_edit", rewrite)
    doc = client.get("/api/documents/TEST-DEF009").json()
    response = client.post(
        "/api/drafts/suggest",
        json={"document_id": doc["id"], "base_revision": doc["revision"], "instruction": "Сделай опорным"},
    )
    assert response.status_code == 200, response.text
    suggestion = response.json()
    assert suggestion["proposed_content"] == text.replace("importance: t3", "importance: t1")  # not rewritten
    assert any("вернуть прежний уровень не удалось" in w for w in suggestion["warnings"]), suggestion[
        "warnings"
    ]
