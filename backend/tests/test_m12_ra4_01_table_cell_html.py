"""RA4-01 (P3 part, M12 G4): the skh-table cell check of the Confluence storage renderer calls PRE-02's linear
`_has_raw_html` (the old `_RAW_HTML_RE` is gone). A tag in a cell still warns; a plain comparison does not. A cell is
at most 1000 characters (`structured_table.MAX_TEXT_CHARS`), so this site never had a long input of its own."""

from __future__ import annotations

import json

from tests.test_structured_table_confluence import storage

WARNING = "HTML-разметка опубликована как текст."


def _block(text: str) -> str:
    cell = {"id": "a", "r": 0, "c": 0, "rowspan": 1, "colspan": 1, "text": text}
    return json.dumps({"schema": "skh-table/1", "rows": 1, "columns": 1, "cells": [cell]}, ensure_ascii=False)


def test_ra4_01_a_raw_tag_in_a_table_cell_still_warns() -> None:
    _, errors, messages = storage(_block("Текст <b class=x>жирный</b>"), structured_tables=True)
    assert errors == [] and WARNING in messages


def test_ra4_01_a_comparison_in_a_table_cell_is_no_tag() -> None:
    _, errors, messages = storage(_block("1 < 2 > 0, a<b"), structured_tables=True)
    assert errors == [] and WARNING not in messages
