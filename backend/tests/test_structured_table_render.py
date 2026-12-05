"""M12-G4 structured tables in the server renderer, the section text (FTS, assistant, quotes), the excerpt display and
the document validator (docs/ADR_M12_STRUCTURED_TABLES.md). Synthetic data only.

- with the flag OFF (`render_html(..., structured_tables=False)`, the default) a ```skh-table block is an ordinary code
  block, exactly as before M12-G4;
- with the flag ON a VALID block is a <table> whose rowspan/colspan come only from validated integers and whose cell
  text is inline Markdown rendered as escaped text; an INVALID block is an explicit notice + the code, never a half
  table;
- the section text (what FTS indexes, what a quote is verified against) holds the cell texts, never the JSON keys,
  positions or `merged_from` — regardless of the flag, so a flag change never leaves a stale index.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient

from app.domain.excerpts import citation_excerpt_parts
from app.domain.markdown import TableBlock, TextBlock, parse_markdown, render_html, section_blocks
from app.domain.schema import parse_document

V1 = (
    '{"schema":"skh-table/1","rows":3,"columns":3,"cells":[\n'
    '{"id":"h1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Параметр"},\n'
    '{"id":"h2","r":0,"c":2,"rowspan":1,"colspan":1,"header":true,"align":"right","text":"Значение"},\n'
    '{"id":"a","r":1,"c":0,"rowspan":2,"colspan":1,"text":"Модуль **A**"},\n'
    '{"id":"b","r":1,"c":1,"rowspan":1,"colspan":1,"text":"Частота"},\n'
    '{"id":"c","r":1,"c":2,"rowspan":1,"colspan":1,"align":"right","text":"Ежедневно"},\n'
    '{"id":"d","r":2,"c":1,"rowspan":1,"colspan":1,"text":"Идентификатор"},\n'
    '{"id":"e","r":2,"c":2,"rowspan":1,"colspan":1,"align":"right","text":"`process_id`"}\n'
    "]}"
)
MERGED = (
    '{"schema":"skh-table/1","rows":2,"columns":2,"cells":[\n'
    '{"id":"m1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Сводный заголовок",'
    '"merged_from":[{"id":"x","r":0,"c":0,"rowspan":1,"colspan":1,"header":true,"text":"скрытыйоригинал"},'
    '{"id":"y","r":0,"c":1,"rowspan":1,"colspan":1,"header":true,"text":"второйоригинал"}]},\n'
    '{"id":"c","r":1,"c":0,"rowspan":1,"colspan":1,"text":"Поле"},\n'
    '{"id":"d","r":1,"c":1,"rowspan":1,"colspan":1,"text":"Значение"}\n'
    "]}"
)
GFM = "| Поле | Описание |\n| :--- | ---: |\n| id | Ключ **записи** |\n"


def body(block: str, *, before: str = "", after: str = "") -> str:
    return f"# Таблицы\n\n{before}Вступление раздела.\n\n```skh-table\n{block}\n```\n\n{after}Текст после таблицы.\n"


def tags(html: str) -> list[tuple[str, str, str]]:
    return re.findall(r"<(/?)(\w+)([^>]*)>", html)


# --- M12-G4-02 + M12-G4-12: the flag decides the presentation only -------------------------------------------------
def test_flag_off_keeps_the_block_an_ordinary_code_block() -> None:
    source = body(V1)
    html = render_html(source)
    assert html == render_html(source, structured_tables=False)
    assert '<pre><code class="language-skh-table">' in html and "<table" not in html
    assert '"rowspan":2' in html  # the JSON is shown as code, as before M12-G4


def test_flag_on_renders_a_table_with_validated_spans() -> None:
    html = render_html(body(V1), structured_tables=True)
    assert "language-skh-table" not in html
    table = html[html.index("<table>") : html.index("</table>") + len("</table>")]
    assert table.count("<tr>") == 3
    assert '<th colspan="2">Параметр</th>' in table
    assert '<th class="md-align-right">Значение</th>' in table
    assert '<td rowspan="2">Модуль <strong>A</strong></td>' in table
    assert '<td class="md-align-right"><code>process_id</code></td>' in table
    assert table.count("<td") == 5  # covered positions have no cell of their own
    # nothing but the table structure, two span attributes and the fixed alignment class
    attrs = {a.strip() for _, _, a in tags(table) if a.strip()}
    assert attrs == {'colspan="2"', 'rowspan="2"', 'class="md-align-right"'}


def test_merged_from_is_restoration_data_never_shown() -> None:
    html = render_html(body(MERGED), structured_tables=True)
    assert '<th colspan="2">Сводный заголовок</th>' in html
    assert "скрытыйоригинал" not in html and "второйоригинал" not in html


def test_a_structured_fence_only_counts_with_the_exact_info_word() -> None:
    for info in ("SKH-TABLE", "skh-tables", "json", ""):
        html = render_html(f"# Т\n\n```{info}\n{V1}\n```\n", structured_tables=True)
        assert "<table" not in html, info
    indented = "# Т\n\n    " + V1.replace("\n", "\n    ") + "\n"  # indented code is never a structured table
    assert "<table" not in render_html(indented, structured_tables=True)
    tilde = render_html(f"# Т\n\n~~~skh-table extra words\n{V1}\n~~~\n", structured_tables=True)
    assert '<td rowspan="2">' in tilde


def test_gfm_tables_render_the_same_with_the_flag_on() -> None:
    """M12-G4-01 (server): GFM tables are not touched by the feature."""
    source = f"# Т\n\n{GFM}\nАбзац.\n"
    assert render_html(source, structured_tables=True) == render_html(source)


# --- M12-G4-03 / M12-G4-04: an invalid block is never a half table --------------------------------------------------
def test_an_invalid_block_is_an_explicit_notice_and_the_code() -> None:
    overlap = V1.replace('"id":"b","r":1,"c":1', '"id":"b","r":1,"c":0')
    html = render_html(body(overlap), structured_tables=True)
    assert "<table" not in html
    assert '<span class="md-table-error">' in html
    assert "Таблица skh-table № 1 не показана" in html and "перекрываются" in html
    assert '<pre><code class="language-skh-table">' in html


def test_span_zero_and_over_twenty_are_notices() -> None:
    for bad in ('"rowspan":0', '"rowspan":21'):
        html = render_html(body(V1.replace('"rowspan":2', bad)), structured_tables=True)
        assert "<table" not in html and "от 1 до 20" in html


def test_numbering_counts_structured_blocks_in_document_order() -> None:
    source = f"# Т\n\n```skh-table\n{V1}\n```\n\n```skh-table\n{{broken\n```\n"
    html = render_html(source, structured_tables=True)
    assert html.count("<table>") == 1 and "Таблица skh-table № 2 не показана" in html


# --- M12-G4-09: XSS --------------------------------------------------------------------------------------------------
def _xss_table(*texts: str) -> str:
    cells = [
        {"id": f"x{i}", "r": 0, "c": i, "rowspan": 1, "colspan": 1, "text": text}
        for i, text in enumerate(texts)
    ]
    return json.dumps(
        {"schema": "skh-table/1", "rows": 1, "columns": len(texts), "cells": cells}, ensure_ascii=False
    )


def test_cell_text_cannot_inject_html_event_handlers_or_script_urls() -> None:
    block = _xss_table(
        "<script>alert(1)</script>",
        '<img src=x onerror="alert(1)">',
        "[жми](javascript:alert(1))",
        "[data](data:text/html;base64,PHNjcmlwdD4=)",
        '<td rowspan="3" onclick="alert(1)">',
        "![картинка](https://example.invalid/x.png)",
        "[[SEM-ARCH-001]]",
        "[ok](https://example.invalid/page)",
    )
    html = render_html(body(block), structured_tables=True)
    real = tags(html)
    names = {name for _, name, _ in real}
    assert names <= {"h1", "p", "table", "tbody", "tr", "td", "span", "a"}
    assert "script" not in names and "img" not in names
    for _, _, attrs in real:
        assert "on" not in re.findall(r"\s(\w+)=", attrs) and not re.search(r"\son\w+=", attrs)
        assert "javascript:" not in attrs and "data:" not in attrs
    assert "&lt;script&gt;" in html and "&lt;img" in html
    # the only link is the http(s) one; a script URL stays text
    hrefs = re.findall(r'href="([^"]*)"', html)
    assert hrefs == ["https://example.invalid/page"]
    assert "[[SEM-ARCH-001]]" in html  # WikiLinks inside a structured cell stay text (no hidden edges)
    assert "[Изображение: картинка]" in html


def test_attribute_values_cannot_come_from_cell_text() -> None:
    block = _xss_table('" rowspan="99', "x' colspan='7")
    html = render_html(body(block), structured_tables=True)
    assert 'rowspan="99"' not in html and "colspan='7'" not in html and 'colspan="7"' not in html


# --- M12-G4-08: the section text holds cell texts only ---------------------------------------------------------------
def test_section_text_is_the_cell_texts_in_reading_order() -> None:
    parsed = parse_markdown(body(V1))
    text = parsed.sections[0].text
    lines = text.split("\n")
    assert lines == [
        "Вступление раздела.",
        "Параметр",
        "Значение",
        "Модуль A",
        "Частота",
        "Ежедневно",
        "Идентификатор",
        "process_id",
        "Текст после таблицы.",
    ]
    for noise in ("schema", "skh-table", "rowspan", "colspan", '"r"', "merged_from", "{", "h1"):
        assert noise not in text


def test_section_text_leaves_out_merged_from_originals() -> None:
    text = parse_markdown(body(MERGED)).sections[0].text
    assert "Сводный заголовок" in text and "скрытыйоригинал" not in text


def test_an_invalid_block_stays_code_in_the_section_text() -> None:
    parsed = parse_markdown(body("{broken"))
    assert "{broken" in parsed.sections[0].text
    assert parsed.table_problems and parsed.table_problems[0][0] == 1


def test_section_blocks_show_the_table_as_a_grid_with_empty_covered_positions() -> None:
    sections = section_blocks(body(V1))
    blocks = sections[0][1]
    assert isinstance(blocks[0], TextBlock)
    table = blocks[1]
    assert isinstance(table, TableBlock)
    assert table.headers == ("Параметр", "", "Значение")
    assert table.rows == (("Модуль A", "Частота", "Ежедневно"), ("", "Идентификатор", "process_id"))


def test_a_quote_from_cells_traces_back_to_the_right_rows() -> None:
    source = body(V1)
    parts = citation_excerpt_parts(source, "таблицы", "Идентификатор process_id")
    assert parts is not None
    table = next(p for p in parts if p.kind == "table")
    assert table.headers == ["Параметр", "", "Значение"]
    assert table.rows == [["", "Идентификатор", "process_id"]]


# --- the document validator ------------------------------------------------------------------------------------------
DOC = """---
id: DEMO-TBL-001
title: Синтетическая структурированная таблица
type: guide
status: draft
owner: demo-team
tags: [demo]
synthetic: true
---
{body}"""


def test_an_invalid_block_is_a_validation_error_of_the_document_but_load_tolerated() -> None:
    parsed = parse_document(DOC.format(body=body(V1.replace('"colspan":2', '"colspan":0'))))
    errors = [i for i in parsed.errors if i.code == "structured_table_invalid"]
    assert len(errors) == 1
    assert errors[0].field == "body"
    assert errors[0].message.startswith("Таблица skh-table № 1: ")
    assert "colspan" in errors[0].message and "от 1 до 20" in errors[0].message
    # an approved document from GitLab stays readable: the broken block is a load issue, not a hidden document
    assert parsed.fatal_errors == []


def test_a_valid_block_is_no_issue() -> None:
    parsed = parse_document(DOC.format(body=body(V1)))
    assert [i.code for i in parsed.issues if "table" in i.code] == []


# --- FTS end to end (M12-G4-08) --------------------------------------------------------------------------------------
def test_search_finds_cell_text_and_never_the_json_keys(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    knowledge = tmp_path / "knowledge"
    knowledge.mkdir()
    doc = DOC.format(body=body(V1)).replace("status: draft", "status: approved")
    (knowledge / "DEMO-TBL-001.md").write_text(doc, encoding="utf-8")
    client = client_factory(local_knowledge_dir=knowledge)

    def hits(query: str) -> list[str]:
        response = client.get("/api/search", params={"q": query})
        assert response.status_code == 200, response.text
        return [r["id"] for r in response.json()["items"]]

    assert "DEMO-TBL-001" in hits("Идентификатор")
    assert "DEMO-TBL-001" in hits("process_id")
    for noise in ("rowspan", "colspan", "merged_from", "schema"):
        assert "DEMO-TBL-001" not in hits(noise), noise
