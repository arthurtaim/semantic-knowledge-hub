"""M12-G4 independent audit — XSS in the app renderer and in Confluence storage output, and span parity between them
(A-G4-10, A-G4-12). Synthetic data only; Confluence through the in-process TEST DOUBLE."""

from __future__ import annotations

import json
import random
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from app.domain.confluence_storage import render_storage
from app.domain.markdown import render_html
from app.domain.structured_table import StructuredTableError, parse_table, serialize
from tests.conftest import write_doc
from tests.test_publications import PubEnv
from tests.test_publications import pub as _pub  # noqa: F401 — registers the fixture

HOSTILE_TEXTS = [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    '<a href="javascript:alert(1)">x</a>',
    "[x](javascript:alert(1))",
    "[x](JaVaScRiPt:alert(1))",
    "[x](&#106;avascript:alert(1))",
    "[x](&#x6A;avascript&#58;alert(1))",
    "[x](%6Aavascript:alert(1))",
    "[x](data:text/html,<script>alert(1)</script>)",
    "[x](data:image/png;base64,iVBORw0KGgo=)",
    "[x](vbscript:msgbox(1))",
    "[x](file:///etc/passwd)",
    "<javascript:alert(1)>",
    "<data:text/html,alert(1)>",
    "![x](javascript:alert(1))",
    "![x](data:image/png;base64,iVBORw0KGgo=)",
    '[x](https://ok.example "t\\" onmouseover=\\"alert(1)")',
    "</td></tr></table><script>alert(1)</script>",
    "</code></pre><script>alert(1)</script>",
    "]]><ac:structured-macro ac:name=\"html\"><ac:plain-text-body><![CDATA[<script>x</script>]]>",
    "[[AUD-X|<b onmouseover=alert(1)>t</b>]]",
    "`<script>alert(1)</script>`",
    "<!-- c --><style>*{}</style>",
    "&lt;script&gt; &amp; &#60;img&#62;",
    "<svg/onload=alert(1)>",
    "<iframe srcdoc='<script>alert(1)</script>'>",
    "**<b>жирный</b>** _<i>x</i>_ ~~<s>y</s>~~",
    '" onmouseover="alert(1)',
    "' rowspan='5' onclick='x",
    "[x](https://ok.example/\" onclick=\"alert(1))",
]
ALLOWED_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "blockquote", "ul", "ol", "li", "strong", "em",
                "s", "del", "code", "pre", "a", "table", "thead", "tbody", "tr", "th", "td", "span"}


class Collect(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, list[tuple[str, str | None]]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, attrs))


def table_block(texts: list[str], columns: int = 3) -> str:
    rows = (len(texts) + columns - 1) // columns
    cells = []
    for i in range(rows * columns):
        r, c = divmod(i, columns)
        cells.append({"id": f"x{i}", "r": r, "c": c, "rowspan": 1, "colspan": 1,
                      "text": texts[i] if i < len(texts) else ""})
    return json.dumps({"schema": "skh-table/1", "rows": rows, "columns": columns, "cells": cells}, ensure_ascii=False)


def _assert_safe_html(html: str) -> None:
    p = Collect()
    p.feed(html)
    for tag, attrs in p.tags:
        assert tag in ALLOWED_TAGS, (tag, attrs)
        for name, value in attrs:
            assert not name.startswith("on"), (tag, name, value)
            assert name not in ("style", "src", "srcdoc", "srcset", "formaction"), (tag, name)
            if name == "href":  # an absolute URL only with a safe scheme; a scheme-less value is a relative URL
                v = value or ""
                assert re.match(r"^(https?:|mailto:|/documents/|#)", v) or not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", v), (tag, v)
            if name in ("rowspan", "colspan"):
                assert re.fullmatch(r"[0-9]{1,2}", value or "") and 2 <= int(value or 0) <= 20, (tag, name, value)
            if name == "class" and tag in ("th", "td"):
                assert value in ("md-align-left", "md-align-center", "md-align-right"), value


@pytest.mark.parametrize("flag", [False, True])
def test_app_renderer_hostile_cells(flag: bool) -> None:
    body = "# Т\n\nАбзац.\n\n```skh-table\n" + table_block(HOSTILE_TEXTS) + "\n```\n"
    html = render_html(body, lambda t: ("AUD-X", '<b onmouseover="x">Т</b>') if t == "AUD-X" else None,
                       structured_tables=flag)
    _assert_safe_html(html)
    assert "<script" not in html.lower() and "<img" not in html.lower() and "<svg" not in html.lower()
    assert "javascript:" not in re.sub(r">[^<]*<", "><", html).lower()  # only in text nodes, never in markup
    if flag:
        assert html.count("<td") == 30 and "language-skh-table" not in html


def test_app_renderer_hostile_cells_via_api(make_client: Any, workspace: Path) -> None:
    body = "# Т\n\nАбзац.\n\n```skh-table\n" + table_block(HOSTILE_TEXTS) + "\n```\n"
    write_doc(workspace, "AUD-X.md",
              "---\nid: AUD-X\ntitle: <b onmouseover=x>Т</b>\ntype: process\nstatus: approved\nowner: aud\n"
              "tags: [demo]\nreviewed_at: 2026-11-02\nsynthetic: true\n---\n\n" + body)
    for flag in (False, True):
        c = make_client(structured_tables_enabled=flag)
        r = c.get("/api/documents/AUD-X")
        assert r.status_code == 200
        _assert_safe_html(r.json()["content_html"])


# --- Confluence storage --------------------------------------------------------------------------------------------
class StorageCells(HTMLParser):
    """(tag, rowspan, colspan, text) of every th/td of the FIRST <table>."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cells: list[list[Any]] = []
        self.depth = 0
        self.cur: list[Any] | None = None
        self.done = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.done:
            return
        if tag in ("th", "td"):
            a = dict(attrs)
            self.cur = [tag, a.get("rowspan", "1"), a.get("colspan", "1"), ""]
            self.cells.append(self.cur)

    def handle_endtag(self, tag: str) -> None:
        if tag == "table":
            self.done = True
        if tag in ("th", "td"):
            self.cur = None

    def handle_data(self, data: str) -> None:
        if self.cur is not None and not self.done:
            self.cur[3] += data


def _cells(markup: str) -> list[list[Any]]:
    p = StorageCells()
    p.feed(markup)
    return p.cells


def test_confluence_hostile_cells_are_escaped() -> None:
    body = "# Т\n\nАбзац.\n\n```skh-table\n" + table_block(HOSTILE_TEXTS) + "\n```\n"
    res = render_storage(body, title="Т", document_id="AUD-X", status="approved", owner="aud", structured_tables=True)
    page = res.storage
    # only the info panel macro may be real ac: markup (cell text is escaped)
    real = re.findall(r"<(/?[A-Za-z][\w:-]*)([^>]*)>", page)
    assert {t for t, _ in real if t.startswith("ac:") or t.startswith("/ac:")} <= {
        "ac:structured-macro", "/ac:structured-macro", "ac:rich-text-body", "/ac:rich-text-body"}
    assert page.count("<ac:structured-macro") == 1
    for tag, attrs in real:
        assert not re.search(r"\son\w+\s*=", attrs), (tag, attrs)
        assert tag.lstrip("/") in ALLOWED_TAGS | {"ac:structured-macro", "ac:rich-text-body"}, tag
        for href in re.findall(r'href="([^"]*)"', attrs):
            assert re.match(r"^(https?:|mailto:)", href), href
    assert "<script" not in page and "<img" not in page and "<svg" not in page and "<iframe" not in page


def test_confluence_escaped_javascript_link_is_flagged_like_plain() -> None:
    """The ADR (§7) says a `javascript:` link in a cell is `unsafe_link` «как везде» (publication blocked). A JSON
    escape of the same text (`\\u006a`) must be judged on the DECODED cell text, not the raw body."""
    plain = '{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"a","r":0,"c":0,"rowspan":1,"colspan":1,"text":"[x](javascript:alert(1))"}]}'
    escaped = plain.replace("javascript", "\\u006aavascript")
    assert parse_table(plain) == parse_table(escaped)
    codes = []
    for block in (plain, escaped):
        res = render_storage("# Т\n\nАбзац.\n\n```skh-table\n" + block + "\n```\n", title="Т", document_id="AUD-X",
                             status="approved", owner="aud", structured_tables=True)
        codes.append(sorted(i.code for i in res.errors))
        assert 'href="javascript' not in res.storage.lower()
    assert codes[0] == codes[1], codes


def _random_valid_table(rng: random.Random) -> str:
    rows, cols = rng.randint(1, 6), rng.randint(1, 6)
    owner = [[None] * cols for _ in range(rows)]
    cells = []
    n = 0
    for r in range(rows):
        for c in range(cols):
            if owner[r][c] is not None:
                continue
            maxw = 1
            while c + maxw < cols and owner[r][c + maxw] is None and maxw < 3:
                maxw += 1
            w = rng.randint(1, maxw)
            h = rng.randint(1, min(3, rows - r))
            if any(owner[rr][cc] is not None for rr in range(r, r + h) for cc in range(c, c + w)):
                h, w = 1, 1
            for rr in range(r, r + h):
                for cc in range(c, c + w):
                    owner[rr][cc] = n
            cell: dict[str, Any] = {"id": f"c{n}", "r": r, "c": c, "rowspan": h, "colspan": w,
                                    "text": rng.choice(["Альфа", "**жирн**", "`код`", "a < b & c", "", "[l](https://e.example)"])}
            if rng.random() < 0.3:
                cell["header"] = True
            if rng.random() < 0.3:
                cell["align"] = rng.choice(["left", "center", "right"])
            cells.append(cell)
            n += 1
    return json.dumps({"schema": "skh-table/1", "rows": rows, "columns": cols, "cells": cells}, ensure_ascii=False)


def test_confluence_and_app_have_identical_grids_on_random_tables() -> None:
    """A-G4-12: for 300 random valid tables, the app HTML and the Confluence storage have the same th/td sequence with
    the same rowspan/colspan and text."""
    rng = random.Random(4242)
    for _ in range(300):
        block = _random_valid_table(rng)
        parse_table(block)
        body = "# Т\n\nАбзац.\n\n```skh-table\n" + block + "\n```\n"
        app = _cells(render_html(body, structured_tables=True))
        conf = _cells(render_storage(body, title="Т", document_id="AUD-X", status="approved", owner="aud",
                                     structured_tables=True).storage)
        assert app == conf, (block, app, conf)
        assert app, block


def test_confluence_flag_off_is_code_macro_and_invalid_is_error() -> None:
    body = "# Т\n\nАбзац.\n\n```skh-table\n" + table_block(["a", "b", "c"]) + "\n```\n"
    off = render_storage(body, title="Т", document_id="AUD-X", status="approved", owner="aud")
    assert "<table>" not in off.storage and 'ac:name="code"' in off.storage and not off.errors
    bad = body.replace('"rowspan": 1', '"rowspan": 0', 1)
    res = render_storage(bad, title="Т", document_id="AUD-X", status="approved", owner="aud", structured_tables=True)
    assert [i.code for i in res.errors] == ["structured_table_invalid"] and "<table>" not in res.storage


def test_confluence_publication_through_test_double(request: pytest.FixtureRequest) -> None:
    pub: PubEnv = request.getfixturevalue("_pub")
    pub.restart(structured_tables_enabled=True)
    block = table_block(HOSTILE_TEXTS[:9] + ["Обычный"], columns=2)
    block = json.loads(block)
    block["cells"][0]["colspan"] = 2
    del block["cells"][1]
    block = json.dumps(block, ensure_ascii=False)
    parse_table(block)
    pub.merged_document(body_extra=f"\n\n```skh-table\n{block}\n```")
    job = pub.latest_job()
    storage = job["plan"]["storage"]
    assert '<th colspan="2">' in storage or '<td colspan="2">' in storage
    real_attrs = " ".join(a for _, a in re.findall(r"<(/?[A-Za-z][\w:-]*)([^>]*)>", storage))
    assert "<script" not in storage and "javascript" not in real_attrs.lower(), real_attrs
    codes = sorted({p["code"] for p in job["plan"]["problems"]})
    assert codes == ["unsafe_link"], codes  # the raw `](javascript:` in the block


# --- frontend path: DOMPurify with SafeHtml's config (tree's own dompurify + jsdom, run by node) -------------------
def test_dompurify_safehtml_config_on_backend_output() -> None:
    import subprocess

    src = (Path("/Users/arturtaim/skh-m12-independent-audit/tip/frontend/src/components/SafeHtml.tsx")).read_text()
    for line in ('ALLOWED_URI_REGEXP: /^(?:https?:|mailto:|\\/(?!\\/)|#)/i,', 'ADD_URI_SAFE_ATTR: ["rowspan", "colspan"],',
                 'FORBID_ATTR: ["style", "srcset"],', "USE_PROFILES: { html: true },"):
        assert line in src, line  # the harness mirrors the audited config
    body = "# Т\n\nАбзац.\n\n```skh-table\n" + table_block(HOSTILE_TEXTS) + "\n```\n"
    merged = ('```skh-table\n{"schema":"skh-table/1","rows":2,"columns":2,"cells":[{"id":"a","r":0,"c":0,"rowspan":2,'
              '"colspan":2,"text":"x"}]}\n```\n')
    inputs = [
        render_html(body, structured_tables=True),
        render_html("# Т\n\n" + merged, structured_tables=True),
        # a compromised / buggy backend: defence in depth
        '<table><tr><td rowspan="javascript:alert(1)" colspan="2" onclick="x" style="x">a</td>'
        '<th rowspan="2"><a href="javascript:alert(1)">l</a><img src=x onerror=alert(1)></th></tr></table>',
    ]
    path = Path(__file__).parent / "node" / "purify_in.json"
    path.write_text(json.dumps(inputs), encoding="utf-8")
    proc = subprocess.run(["node", str(Path(__file__).parent / "node" / "purify.cjs"), str(path)],
                          capture_output=True, text=True, timeout=120, check=False)
    assert proc.returncode == 0, proc.stderr[-1500:]
    out = json.loads(proc.stdout)
    for html in out:
        p = Collect()
        p.feed(html)
        for tag, attrs in p.tags:
            assert tag not in ("script", "img", "svg", "iframe", "style"), tag
            for name, value in attrs:
                assert not name.startswith("on") and name != "style", (tag, name)
                if name == "href":
                    assert not (value or "").lower().startswith("javascript"), value
    assert 'rowspan="2"' in out[1] and 'colspan="2"' in out[1]
    print("PURIFIED_COMPROMISED", out[2])
