"""DEF-M12-015 (M12 independent audit, P3): small truths of the «Влияние изменений» preview — a WikiLink excerpt shows
the link even on a long line; a link of the document to itself is not «не найден среди доступных»; an id written in
another case is said (a field change), the document keeps its stored id. Synthetic documents only (DEF15-*)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.domain.wikilinks import extract_wikilinks
from app.services.impact import HIDDEN_OR_MISSING
from tests.conftest import write_doc

TARGET = "DEF15-TGT-001"
LONG_PREFIX = "Очень длинное вступление без ссылок " * 8  # ~290 characters before the link


def _doc(doc_id: str, body: str, extra: str = "", status: str = "approved") -> str:
    return (
        f"---\nid: {doc_id}\ntitle: Документ {doc_id}\ntype: process\nstatus: {status}\nowner: demo-team\n"
        f"tags: [demo]\nreviewed_at: 2026-11-02\n{extra}synthetic: true\n---\n\n{body}"
    )


def _world(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    root = tmp_path / "def15" / "knowledge"
    root.mkdir(parents=True)
    write_doc(root, f"{TARGET}.md", _doc(TARGET, "# Цель\n\nСверка ежедневно.\n"))
    write_doc(
        root,
        "DEF15-LONG-002.md",
        _doc("DEF15-LONG-002", f"# Длинная строка\n\n{LONG_PREFIX}и [[{TARGET}]].\n"),
    )
    return client_factory(local_knowledge_dir=root, work_seed_demo=False)


def _preview(client: TestClient, content: str) -> dict[str, Any]:
    base = client.get(f"/api/documents/{TARGET}").json()["revision"]
    response = client.post(
        f"/api/documents/{TARGET}/impact", json={"base_revision": base, "proposed_content": content}
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def test_def015_a_wikilink_excerpt_contains_the_link_on_a_long_line(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = _world(client_factory, tmp_path)
    result = _preview(client, _doc(TARGET, "# Цель\n\nСверка еженедельно.\n"))
    [item] = [i for i in result["potentially_affected"] if i["id"] == "DEF15-LONG-002"]
    excerpt = item["evidence"][0]["excerpt"]
    assert f"[[{TARGET}]]" in excerpt and len(excerpt) <= 200
    # the same excerpt in the document's own «Связи» (one parser for both)
    links = client.get(f"/api/documents/{TARGET}/links").json()
    assert any(f"[[{TARGET}]]" in e for b in links["backlinks"] for e in b["excerpts"])


def test_def015_excerpts_of_short_lines_and_early_links_are_unchanged() -> None:
    short = extract_wikilinks("Короткая строка с [[DEF15-A-001]] и [[DEF15-B-002|меткой]].\n")
    assert [w.excerpt for w in short] == ["Короткая строка с [[DEF15-A-001]] и [[DEF15-B-002|меткой]]."] * 2
    early = extract_wikilinks("Начало [[DEF15-A-001]] " + "слово " * 100 + "[[DEF15-B-002]]\n")
    line = " ".join(("Начало [[DEF15-A-001]] " + "слово " * 100 + "[[DEF15-B-002]]").split())
    assert early[0].excerpt == line[:200]
    assert early[1].excerpt.endswith("[[DEF15-B-002]]") and early[1].excerpt in line
    # many links on one line: each excerpt shows its own link
    many = extract_wikilinks(" ".join(f"[[DEF15-X-{i:04d}]]" for i in range(2000)) + "\n")
    assert len(many) == 2000 and all(w.raw in w.excerpt and len(w.excerpt) <= 200 for w in many)
    # the same link twice on one long line: each excerpt shows its own occurrence
    twice = extract_wikilinks(f"[[DEF15-A-001]] {LONG_PREFIX} [[DEF15-A-001]] {LONG_PREFIX}\n")
    assert twice[0].excerpt.startswith("[[DEF15-A-001]]") and "[[DEF15-A-001]]" in twice[1].excerpt
    assert twice[0].excerpt != twice[1].excerpt


def test_def015_a_link_of_the_document_to_itself_is_not_hidden_or_missing(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = _world(client_factory, tmp_path)
    result = _preview(client, _doc(TARGET, "# Цель\n\nСверка ежедневно.\n", f"related_ids: [{TARGET}]\n"))
    [added] = [c for c in result["changes"] if c["kind"] == "link_added"]
    assert added["target_id"] == TARGET and added["target_found"] is True
    assert added["note"] != HIDDEN_OR_MISSING and added["target_title"] == f"Документ {TARGET}"


def test_def015_an_id_written_in_another_case_is_said_and_the_stored_id_is_kept(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = _world(client_factory, tmp_path)
    result = _preview(client, _doc(TARGET.lower(), "# Цель\n\nСверка еженедельно.\n"))
    assert result["document_id"] == TARGET
    [row] = [c for c in result["changes"] if c["kind"] == "field_changed" and c["field"] == "id"]
    assert (row["before"], row["after"]) == (TARGET, TARGET.lower())
