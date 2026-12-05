"""M12-G4-10: a structured table in the Confluence storage converter (docs/ADR_M12_STRUCTURED_TABLES.md). With the flag
ON a valid block is published as a storage-format table with the same rowspan/colspan, every text escaped; an invalid
block is an explicit ERROR (publication blocked), never a silently wrong table. With the flag OFF the block is the code
macro it always was. Synthetic data only."""

from __future__ import annotations

import json
import re

import pytest

from app.domain.confluence_storage import render_storage
from tests.test_publications import PubEnv
from tests.test_publications import pub as _pub  # noqa: F401 — registers the `pub` fixture (both test doubles)

V1 = (
    '{"schema":"skh-table/1","rows":3,"columns":3,"cells":[\n'
    '{"id":"h1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Параметр"},\n'
    '{"id":"h2","r":0,"c":2,"rowspan":1,"colspan":1,"header":true,"text":"Значение"},\n'
    '{"id":"a","r":1,"c":0,"rowspan":2,"colspan":1,"text":"Модуль **A**"},\n'
    '{"id":"b","r":1,"c":1,"rowspan":1,"colspan":1,"text":"Частота"},\n'
    '{"id":"c","r":1,"c":2,"rowspan":1,"colspan":1,"align":"right","text":"Ежедневно"},\n'
    '{"id":"d","r":2,"c":1,"rowspan":1,"colspan":1,"text":"Идентификатор"},\n'
    '{"id":"e","r":2,"c":2,"rowspan":1,"colspan":1,"text":"`process_id`"}\n'
    "]}"
)


def storage(block: str, *, structured_tables: bool) -> tuple[str, list[str], list[str]]:
    body = f"# Синтетическая таблица\n\nАбзац.\n\n```skh-table\n{block}\n```\n"
    result = render_storage(
        body,
        title="Синтетическая таблица",
        document_id="DEMO-TBL-001",
        status="approved",
        owner="demo-team",
        structured_tables=structured_tables,
    )
    return result.storage, [i.code for i in result.errors], [i.message for i in result.issues]


def test_flag_off_publishes_the_block_as_the_code_macro_it_always_was() -> None:
    page, errors, _ = storage(V1, structured_tables=False)
    assert (
        '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">skh-table</ac:parameter>'
        in page
    )
    assert "<table>" not in page and errors == []
    body = f"# Синтетическая таблица\n\nАбзац.\n\n```skh-table\n{V1}\n```\n"
    default = render_storage(
        body, title="Синтетическая таблица", document_id="DEMO-TBL-001", status="approved", owner="o"
    )
    assert "<table>" not in default.storage  # off is the default


def test_flag_on_publishes_the_same_spans_as_the_app() -> None:
    page, errors, _ = storage(V1, structured_tables=True)
    assert errors == []
    table = page[page.index("<table>") : page.index("</table>") + len("</table>")]
    assert table.count("<tr>") == 3
    assert '<th colspan="2">Параметр</th>' in table
    assert '<td rowspan="2">Модуль <strong>A</strong></td>' in table
    assert "<td><code>process_id</code></td>" in table
    assert table.count("<td") == 5
    assert 'ac:name="code"' not in page


def test_cell_text_is_escaped_and_unsafe_links_are_not_links() -> None:
    cells = [
        {"id": "x0", "r": 0, "c": 0, "rowspan": 1, "colspan": 1, "text": "<script>alert(1)</script> & ]]>"},
        {"id": "x1", "r": 0, "c": 1, "rowspan": 1, "colspan": 1, "text": '<img src=x onerror="alert(1)">'},
        {"id": "x2", "r": 0, "c": 2, "rowspan": 1, "colspan": 1, "text": "[ok](https://example.invalid/p)"},
    ]
    block = json.dumps({"schema": "skh-table/1", "rows": 1, "columns": 3, "cells": cells}, ensure_ascii=False)
    page, errors, messages = storage(block, structured_tables=True)
    assert errors == []
    assert "<script" not in page and "<img" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; ]]&gt;" in page
    assert '<a href="https://example.invalid/p">ok</a>' in page
    real_tag_attrs = [
        attrs for _, attrs in re.findall(r"<(/?[\w:-]+)([^>]*)>", page)
    ]  # escaped text is no tag
    assert not any(re.search(r"\son\w+=", attrs) for attrs in real_tag_attrs)
    assert '&lt;img src=x onerror="alert(1)"&gt;' in page  # the markup is visible text
    assert any("HTML-разметка опубликована как текст" in m for m in messages)


def test_an_invalid_block_blocks_publication_with_an_explicit_error() -> None:
    overlap = V1.replace('"id":"b","r":1,"c":1', '"id":"b","r":1,"c":0')
    page, errors, messages = storage(overlap, structured_tables=True)
    assert errors == ["structured_table_invalid"]
    assert any("Таблица skh-table № 1" in m and "перекрываются" in m and "запрещена" in m for m in messages)
    assert "<table>" not in page  # never a half table, even in the (blocked) storage


def test_a_script_link_in_a_cell_blocks_publication_like_anywhere_else() -> None:
    cells = [{"id": "x", "r": 0, "c": 0, "rowspan": 1, "colspan": 1, "text": "[жми](javascript:alert(1))"}]
    block = json.dumps({"schema": "skh-table/1", "rows": 1, "columns": 1, "cells": cells}, ensure_ascii=False)
    page, errors, _ = storage(block, structured_tables=True)
    assert "unsafe_link" in errors  # the same rule as for a link anywhere in the document
    assert 'href="javascript' not in page and "<a " not in page
    assert "[жми](javascript:alert(1))" in page  # shown as text


# --- through the publication workflow (GitLab + Confluence DC TEST DOUBLES, in-process, no network) ------------------
def test_a_merged_document_publishes_its_structured_table(request: pytest.FixtureRequest) -> None:
    pub: PubEnv = request.getfixturevalue("_pub")
    pub.restart(structured_tables_enabled=True)
    pub.merged_document(body_extra=f"\n\n```skh-table\n{V1}\n```")
    job = pub.latest_job()
    assert job["plan"]["problems"] == [] and job["can_publish"]
    assert '<td rowspan="2">Модуль <strong>A</strong></td>' in job["plan"]["storage"]
    published = pub.publish(job["id"]).json()
    assert published["state"] == "published"
    page = pub.pages[published["page_id"]]
    stored = json.dumps(page, ensure_ascii=False)
    assert '<th colspan=\\"2\\">Параметр</th>' in stored
