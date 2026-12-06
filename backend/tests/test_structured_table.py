"""M12-G4 structured tables `skh-table/1` (docs/ADR_M12_STRUCTURED_TABLES.md): the strict validator, the canonical
serialization and the pure merge / unmerge operations. The cross-language vectors in
fixtures/m12_governance/tables/vectors.json are shared with the frontend model (src/lib/structuredTable.ts): both
implementations must give exactly these results. Synthetic data only."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.domain.structured_table import (
    MAX_BLOCK_BYTES,
    MAX_COLUMNS,
    MAX_GRID_CELLS,
    MAX_NESTING,
    MAX_ROWS,
    MAX_SPAN,
    MAX_TEXT_CHARS,
    StructuredTable,
    StructuredTableError,
    TableOperationError,
    cell_by_id,
    fence_block,
    merge,
    merged_text_edited,
    parse_table,
    serialize,
    unmerge,
    with_text,
)

from .conftest import PROJECT_ROOT

TABLES = PROJECT_ROOT / "fixtures" / "m12_governance" / "tables"
VECTORS: dict[str, Any] = json.loads((TABLES / "vectors.json").read_text(encoding="utf-8"))


def _fixture_block(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    start = text.index("```skh-table\n") + len("```skh-table\n")
    return text[start : text.index("\n```", start)]


def test_limits_are_the_ones_the_frontend_mirrors() -> None:
    assert VECTORS["limits"] == {
        "max_span": MAX_SPAN,
        "max_rows": MAX_ROWS,
        "max_columns": MAX_COLUMNS,
        "max_grid_cells": MAX_GRID_CELLS,
        "max_text_chars": MAX_TEXT_CHARS,
        "max_block_bytes": MAX_BLOCK_BYTES,
        "max_nesting": MAX_NESTING,
    }


def test_a_deeply_nested_block_is_refused_not_a_crash() -> None:
    """G4 review F1: 20 000 nested brackets (40 KB, under the block limit) used to raise RecursionError."""
    with pytest.raises(StructuredTableError) as caught:
        parse_table("[" * 20000 + "]" * 20000)
    assert caught.value.code == "json" and "вложен" in caught.value.message


@pytest.mark.parametrize("case", VECTORS["valid"], ids=lambda c: str(c["name"]))
def test_valid_vectors_serialize_to_their_canonical_form(case: dict[str, Any]) -> None:
    table = parse_table(case["source"])
    assert serialize(table) == case["canonical"]
    # canonical form is a fixed point: parse → serialize changes nothing, byte for byte
    assert serialize(parse_table(case["canonical"])) == case["canonical"]


@pytest.mark.parametrize("case", VECTORS["invalid"], ids=lambda c: str(c["name"]))
def test_invalid_vectors_are_rejected_with_their_code_and_a_russian_message(case: dict[str, Any]) -> None:
    with pytest.raises(StructuredTableError) as caught:
        parse_table(case["source"])
    assert caught.value.code == case["code"]
    assert any("а" <= ch <= "я" for ch in caught.value.message.lower())  # a message for people, in Russian
    # DEF-M12-002/021: an echoed value is escaped and cut the same way in both languages
    if "message" in case:
        assert caught.value.message == case["message"]


def _apply(table: StructuredTable, step: dict[str, Any]) -> StructuredTable:
    if step["op"] == "merge":
        return merge(table, step["ids"])
    if step["op"] == "unmerge":
        return unmerge(table, step["id"], keep_text=bool(step.get("keep_text", False)))
    assert step["op"] == "set_text"
    return with_text(table, step["id"], step["text"])


@pytest.mark.parametrize("case", VECTORS["operations"], ids=lambda c: str(c["name"]))
def test_operation_vectors(case: dict[str, Any]) -> None:
    table = parse_table(case["source"])
    if "error" in case:
        with pytest.raises(TableOperationError) as caught:
            for step in case["steps"]:
                table = _apply(table, step)
        assert caught.value.code == case["error"]
        assert caught.value.message
        return
    for step in case["steps"]:
        table = _apply(table, step)
    assert serialize(table) == case["result"]
    parse_table(serialize(table))  # every result is itself a valid block


def test_the_fixture_block_is_valid_and_in_one_line_form() -> None:
    source = _fixture_block(TABLES / "structured_table_v1.md")
    table = parse_table(source)
    assert (table.rows, table.columns, len(table.cells)) == (3, 3, 7)
    assert serialize(parse_table(json.dumps(json.loads(source), ensure_ascii=False))) == serialize(table)


def test_the_pack_merge_example_is_refused_for_its_unknown_note_and_valid_without_it() -> None:
    data = json.loads((TABLES / "structured_table_merge_example.json").read_text(encoding="utf-8"))
    with pytest.raises(StructuredTableError) as caught:
        parse_table(json.dumps(data, ensure_ascii=False))
    assert caught.value.code == "unknown_field" and "_fixture_note" in caught.value.message
    del data["_fixture_note"]
    table = parse_table(json.dumps(data, ensure_ascii=False))
    merged = cell_by_id(table, "merged-1")
    assert merged is not None and [o.text for o in merged.merged_from] == ["A", "B"]
    # «A | B» is not the join of the originals: the text was edited after the merge — unmerge says so
    assert merged_text_edited(merged)
    restored = unmerge(table, "merged-1")
    assert [(c.id, c.text) for c in restored.cells] == [("a", "A"), ("b", "B"), ("c", "C"), ("d", "D")]


# --- M12-G4-04: span 0 / > 20 with a descriptive message ---------------------------------------------------------
@pytest.mark.parametrize(("rowspan", "colspan"), [(0, 1), (1, 0), (21, 1), (1, 21)])
def test_span_out_of_1_to_20_names_the_cell_and_the_bounds(rowspan: int, colspan: int) -> None:
    source = json.dumps(
        {
            "schema": "skh-table/1",
            "rows": 1,
            "columns": 1,
            "cells": [{"id": "x1", "r": 0, "c": 0, "rowspan": rowspan, "colspan": colspan, "text": "т"}],
        }
    )
    with pytest.raises(StructuredTableError) as caught:
        parse_table(source)
    assert caught.value.code == "span"
    assert "x1" in caught.value.message and "от 1 до 20" in caught.value.message


# --- M12-G4-03: overlap names both cells and the position ---------------------------------------------------------
def test_overlap_names_both_cells_and_the_position() -> None:
    case = next(c for c in VECTORS["invalid"] if c["name"] == "overlap")
    with pytest.raises(StructuredTableError) as caught:
        parse_table(case["source"])
    message = caught.value.message
    assert "«a»" in message and "«b»" in message and "строка 1, столбец 2" in message


def test_a_hole_names_the_uncovered_position() -> None:
    case = next(c for c in VECTORS["invalid"] if c["name"] == "hole")
    with pytest.raises(StructuredTableError) as caught:
        parse_table(case["source"])
    assert "строка 2, столбец 2" in caught.value.message


def test_a_block_over_the_byte_limit_is_refused_before_parsing() -> None:
    source = '{"schema":"skh-table/1","rows":1,"columns":1,"cells":[' + " " * MAX_BLOCK_BYTES + "]}"
    with pytest.raises(StructuredTableError) as caught:
        parse_table(source)
    assert caught.value.code == "too_large"


def test_merge_refuses_a_span_over_the_limit() -> None:
    cells = [{"id": f"r{r}", "r": r, "c": 0, "rowspan": 1, "colspan": 1, "text": str(r)} for r in range(21)]
    table = parse_table(json.dumps({"schema": "skh-table/1", "rows": 21, "columns": 1, "cells": cells}))
    with pytest.raises(TableOperationError) as caught:
        merge(table, [f"r{r}" for r in range(21)])
    assert caught.value.code == "span_limit"
    assert len(merge(table, [f"r{r}" for r in range(20)]).cells) == 2


# --- M12-G4-05: merge / unmerge keep every text and coordinate -----------------------------------------------------
def test_merge_never_loses_text_and_unmerge_restores_text_and_coordinates() -> None:
    source = next(c for c in VECTORS["valid"] if c["name"] == "fixture_one_line")["canonical"]
    table = parse_table(source)
    merged = merge(table, ["b", "c", "d", "e"])
    cell = cell_by_id(merged, "m1")
    assert cell is not None
    assert (cell.r, cell.c, cell.rowspan, cell.colspan) == (1, 1, 2, 2)
    assert cell.text == "Частота Ежедневно Идентификатор process_id"
    assert [(o.id, o.r, o.c, o.text) for o in cell.merged_from] == [
        ("b", 1, 1, "Частота"),
        ("c", 1, 2, "Ежедневно"),
        ("d", 2, 1, "Идентификатор"),
        ("e", 2, 2, "process_id"),
    ]
    assert not merged_text_edited(cell)
    assert serialize(unmerge(merged, "m1")) == source
    assert serialize(parse_table(serialize(merged))) == serialize(merged)  # the merged block round-trips


def test_operations_are_pure() -> None:
    source = next(c for c in VECTORS["valid"] if c["name"] == "fixture_one_line")["canonical"]
    table = parse_table(source)
    merge(table, ["b", "d"])
    unmerge(table, "a")
    with_text(table, "b", "другое")
    assert serialize(table) == source


def test_fence_block_wraps_the_canonical_json() -> None:
    source = next(c for c in VECTORS["valid"] if c["name"] == "fixture_one_line")["canonical"]
    assert fence_block(parse_table(source)) == f"```skh-table\n{source}\n```"


def test_a_merge_that_would_push_the_block_past_64_kb_is_refused_like_the_editor() -> None:
    """G4 review F2 parity: the editor refuses this merge; the server operation gives the same code."""

    def table_of(n: int) -> StructuredTable | None:
        """n rows × 10 columns of 40-character texts, or None when its canonical block is over 64 KB."""
        cells = [
            {"id": f"r{r}c{c}", "r": r, "c": c, "rowspan": 1, "colspan": 1, "text": f"{r}-{c}".ljust(40, "x")}
            for r in range(n)
            for c in range(10)
        ]
        compact = json.dumps(
            {"schema": "skh-table/1", "rows": n, "columns": 10, "cells": cells},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        try:
            table = parse_table(compact)
        except StructuredTableError:
            return None
        return table if len(serialize(table).encode()) <= MAX_BLOCK_BYTES else None

    n = 1
    while table_of(n + 1) is not None:
        n += 1
    table = table_of(n)
    assert table is not None
    # three rows of 10 texts merged: the merged text (~1.2 K characters) is added, the originals are kept
    ids = [cell.id for cell in table.cells if 1 <= cell.r <= 3]
    with pytest.raises(TableOperationError) as caught:
        merge(table, ids)
    assert caught.value.code == "too_large" and "64 КБ" in caught.value.message
