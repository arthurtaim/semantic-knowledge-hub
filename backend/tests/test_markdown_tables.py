"""GFM tables in the server renderer (preview and document view): column alignment from the delimiter row is shown
as one of three fixed classes on th/td — never as a style attribute — and the table structure and cell text survive
sanitizing. Raw HTML in a cell stays text (docs/DOCUMENT_TABLES.md)."""

from __future__ import annotations

import re

from app.domain.markdown import render_html

TABLE = """| Приоритет | Реакция | Решение |
| :--- | :---: | ---: |
| P1 | 15 минут | 4 часа |
| P2 | 1 час | 1 рабочий день |
"""


def test_alignment_of_each_column_is_a_class_on_its_cells() -> None:
    html = render_html(TABLE)
    assert html.count('<th class="md-align-left">') == 1
    assert html.count('<th class="md-align-center">') == 1
    assert html.count('<th class="md-align-right">') == 1
    assert html.count('<td class="md-align-center">') == 2 and html.count('<td class="md-align-right">') == 2
    assert "style=" not in html
    assert re.findall(r"<t[hd][^>]*>([^<]*)</t[hd]>", html) == [
        "Приоритет",
        "Реакция",
        "Решение",
        "P1",
        "15 минут",
        "4 часа",
        "P2",
        "1 час",
        "1 рабочий день",
    ]


def test_a_table_without_alignment_renders_plain_cells() -> None:
    html = render_html("| a | b |\n| --- | --- |\n| 1 | 2 |\n")
    assert "<th>a</th>" in html and "<td>2</td>" in html and "class=" not in html


def test_cell_markup_cannot_smuggle_attributes_or_html() -> None:
    html = render_html(
        '| x |\n| :-: |\n| <td rowspan="2" class="evil" onclick="alert(1)">y</td> |\n| <script>alert(1)</script> |\n'
    )
    real_tags = re.findall(r"<(/?)(\w+)([^>]*)>", html)  # escaped text (&lt;…&gt;) is not a tag
    assert {name for _, name, _ in real_tags} == {"table", "thead", "tbody", "tr", "th", "td"}
    assert {attrs for _, _, attrs in real_tags if attrs} == {' class="md-align-center"'}
    assert "&lt;script&gt;" in html and "&lt;td rowspan" in html  # raw HTML in a cell is shown as text
