"""DEF-M12-017 (M12 audit, G3 × G4): «Проверка качества» reads the cells of a valid ```skh-table block as document text —
the same plain cell text full-text search indexes — and never its JSON. A «Требует уточнения» left in a cell is reported
like one in a GFM table, a model quote of a cell's text is verifiable, a quote of the JSON (keys, ids, spans) is not, and
an invalid block stays a code block (docs/DOCUMENT_QUALITY_REVIEW.md, docs/ADR_M12_STRUCTURED_TABLES.md). Synthetic
fixtures only (fixtures/m12_governance)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.schema import parse_document
from app.domain.sentences import SentenceIndex, table_blocks
from tests.conftest import PROJECT_ROOT

M12 = PROJECT_ROOT / "fixtures" / "m12_governance"
CELL = "Набор DATASET-DEMO обновляется по графику Б"
TABLE = (
    "```skh-table\n"
    '{"schema":"skh-table/1","rows":2,"columns":2,"cells":[\n'
    '{"id":"m1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Сводка выгрузки","merged_from":['
    '{"id":"h1","r":0,"c":0,"rowspan":1,"colspan":1,"header":true,"text":"Сводка"},'
    '{"id":"h2","r":0,"c":1,"rowspan":1,"colspan":1,"header":true,"text":"выгрузки"}]},\n'
    f'{{"id":"a","r":1,"c":0,"rowspan":1,"colspan":1,"text":"{CELL}"}},\n'
    '{"id":"b","r":1,"c":1,"rowspan":1,"colspan":1,"text":"Требует уточнения"}\n'
    "]}\n```\n"
)
INVALID = TABLE.replace('"schema":"skh-table/1"', '"schema":"skh-table/9"')
JSON_KEYS = ("merged_from", "rowspan", "colspan", '"schema"', "skh-table/1", '"id"', '"text"')


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "def017" / "knowledge"
    root.mkdir(parents=True)
    for path in sorted((M12 / "docs").glob("*.md")):
        shutil.copyfile(path, root / path.name)
    return root


def with_table(kb: Path, block: str) -> None:
    path = kb / "SEM-INT-002.md"
    text = path.read_text(encoding="utf-8")
    anchor = "## Обработка ошибок"
    assert anchor in text
    path.write_text(text.replace(anchor, f"## Сводка\n\n{block}\n{anchor}"), encoding="utf-8")


class _Model:
    supports_quality_review = True
    model = "scripted-quality"

    def __init__(self, reply: str) -> None:
        self.reply = reply

    async def review_quality(self, request: Any) -> str:
        return self.reply


def review(client: TestClient, doc_id: str, **body: Any) -> dict[str, Any]:
    revision = client.get(f"/api/documents/{doc_id}").json()["revision"]
    response = client.post(
        f"/api/documents/{doc_id}/quality-review", json={"base_revision": revision, **body}
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def placeholders(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [f for f in result["findings"] if f.get("code") == "unresolved_placeholder"]


def model_review(client_factory: Callable[..., TestClient], kb: Path, *quotes: str) -> dict[str, Any]:
    client = client_factory(local_knowledge_dir=kb, work_seed_demo=False, quality_review_model_enabled=True)
    findings = [
        {
            "category": "unclear_definition",
            "statement": "Уточните, что означает «график Б».",
            "quotes": [{"document_id": "SEM-INT-002", "quote": quote}],
        }
        for quote in quotes
    ]
    service = client.app.state.container.quality_review  # type: ignore[attr-defined]
    service.provider = _Model(json.dumps({"findings": findings}, ensure_ascii=False))
    return review(client, "SEM-INT-002", mode="ai")


# --- the rules ----------------------------------------------------------------------------------------------------------


def test_def017_a_placeholder_in_a_table_cell_is_reported_with_the_cell_text(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    with_table(kb, TABLE)
    client = client_factory(local_knowledge_dir=kb, work_seed_demo=False)
    found = placeholders(review(client, "SEM-INT-002"))
    assert len(found) == 1, found
    evidence = found[0]["evidence"][0]
    assert evidence["quote"] == "Требует уточнения"
    assert evidence["section"] == "Сводка"
    body_lines = parse_document((kb / "SEM-INT-002.md").read_text(encoding="utf-8")).body.splitlines()
    assert (
        '"text":"Требует уточнения"' in body_lines[evidence["line"] - 1]
    )  # the line of that cell, as in a GFM table


def test_def017_rule_quotes_never_contain_the_table_json(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    with_table(kb, TABLE + "\n[[SEM-NOPE-917]] ссылка.\n")
    client = client_factory(local_knowledge_dir=kb, work_seed_demo=False)
    result = review(client, "SEM-INT-002")
    assert any(f.get("code") == "unresolved_placeholder" for f in result["findings"])
    for finding in result["findings"]:
        for evidence in finding["evidence"]:
            quote = evidence.get("quote") or ""
            assert not any(key in quote for key in JSON_KEYS), (finding["category"], quote)


def test_def017_an_invalid_block_stays_code_for_the_rules(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    with_table(kb, INVALID)
    client = client_factory(local_knowledge_dir=kb, work_seed_demo=False)
    assert placeholders(review(client, "SEM-INT-002")) == []


# --- the model: a quote of a cell is verifiable, a quote of the JSON is not -----------------------------------------------


def test_def017_a_model_quote_of_a_cell_is_verified(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    with_table(kb, TABLE)
    result = model_review(client_factory, kb, CELL)
    ai = [f for f in result["findings"] if f["origin"] == "ai"]
    assert len(ai) == 1, (result["findings"], result["model_rejected"])
    evidence = ai[0]["evidence"][0]
    assert evidence["quote"] == CELL and evidence["verified_quote"] is True
    assert result["model_rejected"] == {}


@pytest.mark.parametrize(
    "quote",
    [
        '"rowspan":1,"colspan":1,"text"',
        '{"id":"a","r":1,"c":0',
        "Сводка выгрузки Набор DATASET-DEMO",  # two cells are two units: a quote never spans them
    ],
)
def test_def017_a_model_quote_of_the_json_or_across_cells_is_rejected(
    client_factory: Callable[..., TestClient], kb: Path, quote: str
) -> None:
    with_table(kb, TABLE)
    result = model_review(client_factory, kb, quote)
    assert [f for f in result["findings"] if f["origin"] == "ai"] == []
    assert result["model_rejected"] == {"quote_not_found": 1}


def test_def017_a_model_quote_inside_an_invalid_block_is_not_found(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    with_table(kb, INVALID)
    result = model_review(client_factory, kb, CELL)
    assert result["model_rejected"] == {"quote_not_found": 1}


# --- the segmenter ------------------------------------------------------------------------------------------------------


def test_def017_the_segmenter_gives_one_unit_per_top_level_cell() -> None:
    body = "## Сводка\n\n" + TABLE + "\nТекст после таблицы.\n"
    tables = table_blocks(body)
    assert list(tables) == [3]  # keyed by the 1-based line of the opening fence
    table = tables[3]
    assert [text for _, text in table.cells] == [
        "Сводка выгрузки",
        CELL,
        "Требует уточнения",
    ]  # no merged_from
    lines = body.splitlines()
    for line, text in table.cells:
        assert json.dumps(text, ensure_ascii=False) in lines[line - 1]
    units = [(s.text, s.kind) for s in SentenceIndex(body).sentences()]
    assert (CELL, "table_row") in units and ("Требует уточнения", "table_row") in units
    assert ("Текст после таблицы.", "paragraph") in units
    assert not any(key in text for text, _ in units for key in JSON_KEYS)


def test_def017_an_invalid_block_has_no_cells_and_no_units() -> None:
    body = "## Сводка\n\n" + INVALID + "\nТекст после таблицы.\n"
    assert table_blocks(body) == {}
    assert [s.text for s in SentenceIndex(body).sentences()] == ["## Сводка", "Текст после таблицы."]
