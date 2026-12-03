"""Document importance tiers, the READ side (docs/DOCUMENT_SCHEMA.md «importance»): the typed value and its one place
of labels, reading t1…t4 into every projection (detail, list, tree, search, links), an absent level as «Не определён»,
an invalid value as a load issue that keeps the document visible, the line-level writer of the field, and the catalog
filter / sort / counts over the reader's visible documents. Importance never changes search ranking. Synthetic
documents only: every test writes its own files into the temporary workspace."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.importance import (
    IMPORTANCE_LEVELS,
    IMPORTANCE_VALUES,
    frontmatter_importance,
    importance_label,
    importance_rank,
    parse_importance,
    set_importance,
)
from app.domain.schema import parse_document
from app.domain.template_apply import apply_template_to_content
from app.domain.templates import load_templates
from tests.conftest import make_doc, write_doc

LEVEL_DOCS = {f"SEM-IMP-00{n}": f"t{n}" for n in range(1, 5)}


def seed_levels(workspace: Path) -> None:
    for doc_id, level in LEVEL_DOCS.items():
        write_doc(
            workspace,
            f"{doc_id}.md",
            make_doc(doc_id, title=f"Документ уровня {level}", extra=f"importance: {level}\n"),
        )


def refresh(client: TestClient) -> None:
    response = client.post("/api/index/sync")
    assert response.status_code == 200, response.text


# --- the typed value and its one place of labels -----------------------------------------------------------------
def test_levels_are_four_lower_case_codes_with_russian_names() -> None:
    assert IMPORTANCE_VALUES == ("t1", "t2", "t3", "t4")
    assert [IMPORTANCE_LEVELS[v].label for v in IMPORTANCE_VALUES] == [
        "T1 — Опорный",
        "T2 — Значимый",
        "T3 — Рабочий",
        "T4 — Справочный",
    ]
    assert all(IMPORTANCE_LEVELS[v].meaning for v in IMPORTANCE_VALUES)
    assert importance_label(None) == "Не определён" and importance_label("t2") == "T2 — Значимый"
    # T1 → T2 → T3 → T4 → «Не определён»
    assert sorted([None, "t3", "t1", "t4", "t2"], key=importance_rank) == ["t1", "t2", "t3", "t4", None]


@pytest.mark.parametrize("raw", ["T2", "high", 2, True, "t5", "", "t1 ", ["t1"], {"level": "t1"}])
def test_only_the_exact_lower_case_values_are_valid(raw: Any) -> None:
    assert parse_importance(raw) == (None, True)


def test_absent_or_null_is_undefined_and_not_an_error() -> None:
    assert parse_importance(None) == (None, False)
    for value in IMPORTANCE_VALUES:
        assert parse_importance(value) == (value, False)


# --- backend 1-3: reading -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("level", IMPORTANCE_VALUES)
def test_parse_reads_every_level(level: str) -> None:
    parsed = parse_document(make_doc("SEM-IMP-010", extra=f"importance: {level}\n"))
    assert parsed.is_valid and parsed.metadata["importance"] == level


def test_all_four_levels_are_read_into_every_projection(client: TestClient, workspace: Path) -> None:
    seed_levels(workspace)
    refresh(client)
    for doc_id, level in LEVEL_DOCS.items():
        detail = client.get(f"/api/documents/{doc_id}").json()
        assert detail["importance"] == level, doc_id
    tree = client.get("/api/documents/tree").json()["documents"]
    assert {i: tree[i]["importance"] for i in LEVEL_DOCS} == LEVEL_DOCS
    listed = {
        d["id"]: d["importance"] for d in client.get("/api/documents", params={"size": 100}).json()["items"]
    }
    assert {i: listed[i] for i in LEVEL_DOCS} == LEVEL_DOCS
    hits = client.get("/api/search", params={"q": "Документ уровня t2"}).json()["items"]
    assert next(h for h in hits if h["id"] == "SEM-IMP-002")["importance"] == "t2"


def test_document_without_importance_is_undefined_everywhere(client: TestClient) -> None:
    detail = client.get("/api/documents/SEM-ARCH-001").json()
    assert detail["importance"] is None and "importance" not in detail["raw"]
    assert client.get("/api/documents/tree").json()["documents"]["SEM-ARCH-001"]["importance"] is None
    # never a default level, never a load issue
    assert not [i for i in client.get("/api/knowledge/issues").json() if i["code"] == "invalid_importance"]


@pytest.mark.parametrize("raw", ["T2", "high", "2", "true"])
def test_invalid_value_is_an_error_and_the_document_stays_visible(
    client: TestClient, workspace: Path, raw: str
) -> None:
    parsed = parse_document(make_doc("SEM-IMP-020", extra=f"importance: {raw}\n"))
    error = next(i for i in parsed.errors if i.code == "invalid_importance")
    assert error.field == "importance" and all(v in error.message for v in IMPORTANCE_VALUES)
    assert parsed.metadata["importance"] is None
    write_doc(workspace, "SEM-IMP-020.md", make_doc("SEM-IMP-020", extra=f"importance: {raw}\n"))
    refresh(client)
    detail = client.get("/api/documents/SEM-IMP-020")
    assert detail.status_code == 200  # visible, the value treated as undefined
    assert detail.json()["importance"] is None
    assert any(w["code"] == "invalid_importance" for w in detail.json()["warnings"])
    issues = [i for i in client.get("/api/knowledge/issues").json() if i["code"] == "invalid_importance"]
    assert [i["document_id"] for i in issues] == ["SEM-IMP-020"]


# --- the line-level writer -----------------------------------------------------------------------------------------
UNUSUAL = """---
id: SEM-IMP-040
title: "Документ: с двоеточием"
type: process
status: approved
owner: test-team
tags: [test]
# a comment the author wrote
custom_field: {nested: value}
relations:
  depends_on: [SEM-ARCH-001]
reviewed_at: 2026-11-01
---

# Заголовок

Тело документа: importance: t9 в тексте не меняется.
"""


def test_set_importance_edits_one_line_and_keeps_every_other_byte() -> None:
    inserted = set_importance(UNUSUAL, "t2")
    assert inserted == UNUSUAL.replace("status: approved\n", "status: approved\nimportance: t2\n")
    replaced = set_importance(inserted, "t4")
    assert replaced == inserted.replace("importance: t2", "importance: t4")
    assert set_importance(replaced, None) == UNUSUAL
    assert set_importance(UNUSUAL, None) == UNUSUAL
    assert frontmatter_importance(replaced) == "t4" and frontmatter_importance(UNUSUAL) is None


def test_set_importance_without_status_appends_and_keeps_unknown_fields() -> None:
    text = "---\nid: X-1\ntitle: T\nunknown_key: 1\n---\n\n# T\n\nТекст.\n"
    assert (
        set_importance(text, "t1")
        == "---\nid: X-1\ntitle: T\nunknown_key: 1\nimportance: t1\n---\n\n# T\n\nТекст.\n"
    )


def test_set_importance_replaces_a_block_value_as_a_whole() -> None:
    text = "---\nid: X-1\nimportance:\n  - t1\n  - t2\nstatus: draft\n---\n\n# T\n"
    assert set_importance(text, "t3") == "---\nid: X-1\nimportance: t3\nstatus: draft\n---\n\n# T\n"


# --- backend 10: templates ----------------------------------------------------------------------------------------
def test_applying_a_template_keeps_the_importance() -> None:
    from app.domain.templates import DEFAULT_TEMPLATES_DIR

    template = load_templates(DEFAULT_TEMPLATES_DIR)["architecture"]
    content = make_doc("SEM-IMP-050", extra="importance: t2\nunknown_key: kept\n")
    applied = apply_template_to_content(content, template)
    assert frontmatter_importance(applied.content) == "t2"
    assert "importance: t2\n" in applied.content and "unknown_key: kept\n" in applied.content
    assert "default_importance" not in template.body


def test_importance_is_not_a_retrieval_signal(client: TestClient, workspace: Path) -> None:
    """Search ranks the same with and without levels: importance is never in the relevance formula."""
    write_doc(workspace, "SEM-IMP-061.md", make_doc("SEM-IMP-061", title="Каталог витрин ранжирование"))
    write_doc(
        workspace,
        "SEM-IMP-062.md",
        make_doc("SEM-IMP-062", title="Каталог витрин ранжирование", extra="importance: t1\n"),
    )
    refresh(client)
    items = client.get("/api/search", params={"q": "Каталог витрин ранжирование"}).json()["items"]
    scores = {i["id"]: i["score"] for i in items if i["id"] in ("SEM-IMP-061", "SEM-IMP-062")}
    assert len(scores) == 2 and scores["SEM-IMP-061"] == scores["SEM-IMP-062"]


# --- backend 14: catalog filter and sort -------------------------------------------------------------------------
def test_filter_by_level_and_undefined(client: TestClient, workspace: Path) -> None:
    seed_levels(workspace)
    refresh(client)
    only_t1 = client.get("/api/documents", params={"importance": "t1", "size": 100}).json()
    assert [d["id"] for d in only_t1["items"]] == ["SEM-IMP-001"] and only_t1["total"] == 1
    mixed = client.get("/api/documents", params={"importance": "t2,none", "size": 100}).json()
    ids = {d["id"] for d in mixed["items"]}
    assert "SEM-IMP-002" in ids and "SEM-ARCH-001" in ids and "SEM-IMP-001" not in ids
    assert all(d["importance"] in ("t2", None) for d in mixed["items"])
    with_query = client.get("/api/documents", params={"query": "Документ уровня", "importance": "t4"}).json()
    assert [d["id"] for d in with_query["items"]] == ["SEM-IMP-004"]
    bad = client.get("/api/documents", params={"importance": "T1"})
    assert bad.status_code == 400 and bad.json()["code"] == "invalid_filter"


def test_sort_by_importance_puts_undefined_last(client: TestClient, workspace: Path) -> None:
    seed_levels(workspace)
    refresh(client)
    items = client.get("/api/documents", params={"sort": "importance", "size": 100}).json()["items"]
    levels = [d["importance"] for d in items]
    assert levels[:4] == ["t1", "t2", "t3", "t4"] and all(v is None for v in levels[4:])
    ranks = [importance_rank(v) for v in levels]
    assert ranks == sorted(ranks)
    # ties: by title, then ID
    undefined = [d for d in items if d["importance"] is None]
    assert [d["title"].lower() for d in undefined] == sorted(d["title"].lower() for d in undefined)
    # the default order (section, then title) is unchanged by the new field
    default = client.get("/api/documents", params={"size": 100}).json()["items"]
    assert [d["id"] for d in default] == [
        d["id"] for d in sorted(default, key=lambda d: (d["type"], d["title"].lower(), d["id"]))
    ]


def test_facet_counts_cover_the_readers_visible_documents(client: TestClient, workspace: Path) -> None:
    seed_levels(workspace)
    refresh(client)
    facets = client.get("/api/knowledge/facets").json()
    counts = {f["value"]: f["count"] for f in facets["importance"]}
    assert counts == {"t1": 1, "t2": 1, "t3": 1, "t4": 1, "none": facets["total"] - 4}
    assert sum(counts.values()) == facets["total"]


def test_related_documents_carry_the_level(client: TestClient, workspace: Path) -> None:
    seed_levels(workspace)
    write_doc(
        workspace,
        "SEM-IMP-070.md",
        make_doc(
            "SEM-IMP-070",
            extra="related_ids: [SEM-IMP-001]\n",
            body="# T\n\nСм. [[SEM-IMP-002]] — текст достаточной длины.\n",
        ),
    )
    refresh(client)
    detail = client.get("/api/documents/SEM-IMP-070").json()
    assert detail["related"][0]["importance"] == "t1"
    links = client.get("/api/documents/SEM-IMP-070/links").json()
    targets = {o["target"]["document_id"]: o["target"]["importance"] for o in links["outgoing"]}
    assert targets == {"SEM-IMP-001": "t1", "SEM-IMP-002": "t2"}
