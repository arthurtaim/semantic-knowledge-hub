"""PRE-01: one document with a YAML value the constructor cannot build (an impossible calendar date) or a deeply
nested block must stay a load issue of that file — never a 500 for the catalog, search or other documents, and
never a failed start. Audit: m12-independent-audit-af0da2f/03_DEFECTS.md («PRE-01»)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.domain.schema import MAX_FRONTMATTER_DEPTH, FrontmatterError, load_frontmatter, parse_document
from tests.conftest import make_doc, write_doc
from tests.support.gitlab_env import BASE_URL, Env

DEEP_FLOW = "[" * 3000 + "]" * 3000  # 6 KB: under the 16 KB frontmatter size bound


def _deep_block(levels: int) -> str:
    lines = []
    for depth in range(levels):
        lines.append("  " * depth + f"k{depth}:")
    lines.append("  " * levels + "leaf")
    return "\n".join(lines) + "\n"


def _bad_date_doc(doc_id: str, raw: str) -> str:
    return make_doc(doc_id).replace("reviewed_at: 2026-11-01", f"reviewed_at: {raw}")


def _deep_doc(doc_id: str) -> str:
    return make_doc(doc_id, extra=f"aud_nested: {DEEP_FLOW}\n")


def _codes(text: str) -> set[str]:
    return {i.code for i in parse_document(text).issues}


# --- schema --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("raw", ["2026-02-30", "2026-13-01", "2025-02-29"])
def test_impossible_calendar_date_is_a_frontmatter_error(raw: str) -> None:
    assert _codes(_bad_date_doc("PRE-DATE-1", raw)) == {"frontmatter_invalid_yaml"}


def test_deep_flow_nesting_is_a_frontmatter_error_not_recursion() -> None:
    with pytest.raises(FrontmatterError) as exc:
        load_frontmatter(f"id: X\nnested: {DEEP_FLOW}\n")
    assert exc.value.code == "frontmatter_invalid_yaml"


def test_deep_block_nesting_is_a_frontmatter_error() -> None:
    assert "frontmatter_invalid_yaml" in _codes(
        make_doc("PRE-DEEP-2", extra=_deep_block(MAX_FRONTMATTER_DEPTH + 5))
    )


def test_ordinary_nesting_still_loads() -> None:
    meta = load_frontmatter("id: X\n" + _deep_block(10))
    assert "k0" in meta


def test_the_depth_counter_is_reset_between_loads() -> None:
    for _ in range(3):
        with pytest.raises(FrontmatterError):
            load_frontmatter(f"id: X\nnested: {DEEP_FLOW}\n")
    assert load_frontmatter("id: X\n" + _deep_block(10))["id"] == "X"


def test_strict_policies_are_kept() -> None:
    assert "frontmatter_invalid_yaml" in _codes(make_doc("PRE-ALIAS", extra="a: &x [1]\nb: *x\n"))
    duplicated = make_doc("PRE-DUP").replace("id: PRE-DUP\n", "id: PRE-DUP\nid: PRE-DUP-2\n")
    assert "frontmatter_invalid_yaml" in _codes(duplicated)


# --- local knowledge root: start, catalog, search, other documents -------------------------------------------------


@pytest.mark.parametrize("bad", ["date", "deep"])
def test_a_bad_file_present_at_start_does_not_stop_the_app(
    client_factory: Callable[..., TestClient], workspace: Path, bad: str
) -> None:
    text = _bad_date_doc("PRE-BAD-1", "2026-02-30") if bad == "date" else _deep_doc("PRE-BAD-1")
    write_doc(workspace, "PRE-BAD-1.md", text)
    client = client_factory()
    listing = client.get("/api/documents?size=100")
    assert listing.status_code == 200
    ids = {item["id"] for item in listing.json()["items"]}
    assert "PRE-BAD-1" not in ids  # an invalid document never answers as knowledge
    assert "SEM-ARCH-001" in ids
    assert client.get("/api/documents/SEM-ARCH-001").status_code == 200
    assert client.get("/api/documents/PRE-BAD-1").status_code == 404
    assert client.get("/api/search", params={"q": "архитектура"}).status_code == 200
    issues = client.get("/api/knowledge/issues")
    assert issues.status_code == 200
    assert ("PRE-BAD-1.md", "frontmatter_invalid_yaml") in {(i["path"], i["code"]) for i in issues.json()}


def test_a_bad_file_added_after_start_is_isolated(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    client = client_factory()
    assert client.get("/api/documents?size=5").status_code == 200
    write_doc(workspace, "PRE-BAD-2.md", _bad_date_doc("PRE-BAD-2", "2026-13-01"))
    write_doc(workspace, "PRE-BAD-3.md", _deep_doc("PRE-BAD-3"))
    assert client.get("/api/documents?size=100").status_code == 200
    assert client.get("/api/documents/SEM-ARCH-001").status_code == 200
    paths = {i["path"] for i in client.get("/api/knowledge/issues").json()}
    assert {"PRE-BAD-2.md", "PRE-BAD-3.md"} <= paths


# --- user writes: the draft keeps the existing contract (saved with an error, review blocked), never a 500 ---------


@pytest.mark.parametrize("bad", ["date", "deep"])
def test_draft_with_a_bad_value_is_a_validation_error_not_a_500(client: TestClient, bad: str) -> None:
    doc_id = "SEM-INT-ARIS-001"
    current = client.get(f"/api/documents/{doc_id}").json()
    raw = current["raw"]
    if bad == "date":
        proposed = raw.replace("---\n", "---\nreviewed_at_check: 2026-02-30\n", 1)
    else:
        proposed = raw.replace("---\n", f"---\naud_nested: {DEEP_FLOW}\n", 1)
    response = client.post(
        "/api/drafts",
        json={
            "document_id": doc_id,
            "base_revision": current["revision"],
            "proposed_content": proposed,
            "reason": "PRE-01",
        },
    )
    assert response.status_code == 201
    draft = response.json()
    assert "frontmatter_invalid_yaml" in {i["code"] for i in draft["validation"] if i["severity"] == "error"}
    assert draft["can_mark_ready"] is False
    blocked = client.post(f"/api/drafts/{draft['id']}/mark-ready")
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "validation_failed"


def test_authoring_check_reports_the_error(client: TestClient) -> None:
    text = _bad_date_doc("PRE-CHECK-1", "2026-02-30")
    response = client.post("/api/authoring/check", json={"content": text})
    assert response.status_code in (200, 422)
    assert response.status_code != 500


# --- GitLab source (test double) -----------------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["date", "deep"])
def test_a_bad_file_in_the_gitlab_source_is_isolated(gitlab: Env, bad: str) -> None:
    client = gitlab.client
    assert client.get("/api/documents?size=5").status_code == 200
    text = _bad_date_doc("PRE-GL-1", "2026-02-30") if bad == "date" else _deep_doc("PRE-GL-1")
    mock = TestClient(gitlab.mock, base_url=BASE_URL)
    committed = mock.post(
        "/__mock__/commit",
        json={"branch": "main", "path": "docs/PRE-GL-1.md", "content": text, "message": "bad"},
    )
    assert committed.status_code == 200
    assert client.post("/api/index/sync").status_code == 200
    assert client.get("/api/documents?size=100").status_code == 200
    assert client.get("/api/documents/PRE-GL-1").status_code == 404
    issues = client.get("/api/knowledge/issues")
    assert issues.status_code == 200
    assert any(
        i["path"].endswith("PRE-GL-1.md") and i["code"] == "frontmatter_invalid_yaml" for i in issues.json()
    )
