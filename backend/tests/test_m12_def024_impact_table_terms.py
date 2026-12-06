"""DEF-M12-024 (M12 audit, G2 × G4): the impact preview's «removed terms» came from the raw removed lines, so removing
or editing a ```skh-table block reported its JSON keys (`header`, `merged_from`, `rowspan`, `schema`…) as words the
change removes, and marked a linking document that merely uses such a word. The JSON of a valid block is not prose: a
touched block contributes its CELL TEXTS (what FTS indexes); an invalid block stays code, as in the index.
Synthetic data only."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from .conftest import make_doc, write_doc

BLOCK = (
    "```skh-table\n"
    '{"schema":"skh-table/1","rows":1,"columns":2,"cells":[\n'
    '{"id":"m1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Подписьячейки Сводкаячейки",'
    '"merged_from":[{"id":"o1","r":0,"c":0,"rowspan":1,"colspan":1,"header":true,"text":"Подписьячейки"},'
    '{"id":"o2","r":0,"c":1,"rowspan":1,"colspan":1,"header":true,"text":"Сводкаячейки"}]}\n'
    "]}\n"
    "```\n"
)
JSON_WORDS = ("header", "merged_from", "rowspan", "colspan", "schema", "skh-table", "columns", "cells")


def _seed(workspace: Path, reader_text: str, block: str = BLOCK) -> None:
    write_doc(
        workspace,
        "DEMO-DEF024-SRC.md",
        make_doc("DEMO-DEF024-SRC", body=f"# Источник\n\nАбзац источника.\n\n{block}\nПосле таблицы.\n"),
    )
    write_doc(
        workspace,
        "DEMO-DEF024-READER.md",
        make_doc("DEMO-DEF024-READER", body=f"# Читатель\n\nСмотри [[DEMO-DEF024-SRC]]. {reader_text}\n"),
    )


def _impact(client: TestClient, proposed: str) -> dict[str, Any]:
    detail = client.get("/api/documents/DEMO-DEF024-SRC").json()
    response = client.post(
        "/api/documents/DEMO-DEF024-SRC/impact",
        json={"base_revision": detail["revision"], "proposed_content": proposed},
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _terms(result: dict[str, Any]) -> set[str]:
    return {
        q["term"]
        for item in result["potentially_affected"]
        if item["id"] == "DEMO-DEF024-READER"
        for q in item.get("quotes", [])
    }


@pytest.mark.parametrize("flag", [False, True])
def test_removing_a_block_never_reports_its_json_keys(
    client_factory: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    _seed(
        workspace,
        "Поле header и merged_from и rowspan и colspan описаны в schema; формат skh-table и columns cells.",
    )
    client = client_factory(structured_tables_enabled=flag)
    raw = client.get("/api/documents/DEMO-DEF024-SRC").json()["raw"]
    terms = _terms(_impact(client, raw.replace(BLOCK, "")))
    assert not terms & set(JSON_WORDS), terms


def test_a_removed_cell_text_is_still_a_removed_term(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _seed(workspace, "Здесь упомянуто Подписьячейки как термин.")
    client = client_factory()
    raw = client.get("/api/documents/DEMO-DEF024-SRC").json()["raw"]
    assert "Подписьячейки" in _terms(_impact(client, raw.replace(BLOCK, "")))


def test_an_unchanged_cell_text_is_kept_when_another_cell_changes(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _seed(workspace, "Здесь упомянуто Подписьячейки и Сводкаячейки.")
    client = client_factory()
    raw = client.get("/api/documents/DEMO-DEF024-SRC").json()["raw"]
    # the merged cell's text loses «Сводкаячейки» (its original keeps it, but originals are not prose)
    edited = raw.replace('"text":"Подписьячейки Сводкаячейки"', '"text":"Подписьячейки"')
    assert edited != raw
    terms = _terms(_impact(client, edited))
    assert "Подписьячейки" not in terms and not terms & set(JSON_WORDS), terms


def test_an_invalid_block_stays_code_like_in_the_index(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    legacy = "```skh-table\nстарыйпример кода\n```\n"
    _seed(workspace, "Слово старыйпример встречается здесь.", block=legacy)
    client = client_factory()
    raw = client.get("/api/documents/DEMO-DEF024-SRC").json()["raw"]
    assert "старыйпример" in _terms(_impact(client, raw.replace(legacy, "")))
