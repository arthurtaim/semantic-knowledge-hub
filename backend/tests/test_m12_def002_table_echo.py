"""DEF-M12-002 / DEF-M12-021 (M12 audit): the `skh-table/1` validator never echoes a raw lone surrogate nor an
unbounded value into its messages. A `\\ud800` escape in the block's JSON decodes to a lone UTF-16 surrogate that
UTF-8 cannot encode: echoed raw into a `ValidationIssue` / `LoadIssue` it broke the pydantic JSON response, nh3 and
SQLite (500 on the global issue list, the document page, drafts, the authoring check and a whole M8 batch) — with the
display flag OFF too, because validation always runs. Every echoed value is now JSON-escaped (a lone surrogate reads
`\\ud800`, as the frontend's `JSON.stringify` writes it) and cut to `ECHO_CHARS` code points; the error classes bound
the whole message. Synthetic data only."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.structured_table import (
    ECHO_CHARS,
    MAX_MESSAGE_CHARS,
    StructuredTableError,
    TableOperationError,
    parse_table,
)

from .conftest import make_doc, write_doc

FLAGS = [False, True]


def _cell(**overrides: Any) -> dict[str, Any]:
    return {"id": "a", "r": 0, "c": 0, "rowspan": 1, "colspan": 1, "text": "x", **overrides}


def _table(cells: list[dict[str, Any]] | None = None, **top: Any) -> dict[str, Any]:
    return {"schema": "skh-table/1", "rows": 1, "columns": 1, "cells": cells or [_cell()], **top}


def _src(value: Any) -> str:
    """ASCII JSON: a lone surrogate is written as the `\\udXXX` escape, exactly as in an attacker's block."""
    return json.dumps(value, ensure_ascii=True)


# (name, block source, the stable code, an escaped echo the message must contain or None)
SURROGATE_CASES: list[tuple[str, str, str, str | None]] = [
    ("schema", _src(_table(schema="\ud800")), "schema", '"\\ud800"'),
    ("unknown_top_key", _src({"\udfff": 1, **_table()}), "unknown_field", "\\udfff"),
    ("duplicate_key", '{"\\ud800":1,"\\ud800":2}', "json", "\\ud800"),
    ("cell_id", _src(_table([_cell(id="\ud800")])), "id", '"\\ud800"'),
    ("cell_align", _src(_table([_cell(align="\ud800")])), "align", '"\\ud800"'),
    ("cell_unknown_key", _src(_table([{**_cell(), "\udbff": 1}])), "unknown_field", "\\udbff"),
    ("cell_text", _src(_table([_cell(text="x\ud800y")])), "text", None),
    (
        "original_unknown_key",
        _src(_table([_cell(colspan=1, merged_from=[{**_cell(), "\udc00": 1}, _cell()])])),
        "unknown_field",
        "\\udc00",
    ),
    ("rows_as_string", _src(_table(rows="\ud800")), "size", '"\\ud800"'),
    ("span_as_string", _src(_table([_cell(rowspan="\ud800")])), "span", '"\\ud800"'),
    ("position_as_list", _src(_table([_cell(r=["\ud800"])])), "position", '["\\ud800"]'),
]


def _error(source: str) -> StructuredTableError:
    with pytest.raises(StructuredTableError) as caught:
        parse_table(source)
    return caught.value


def _encodable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


@pytest.mark.parametrize(
    ("name", "source", "code", "echo"), SURROGATE_CASES, ids=[c[0] for c in SURROGATE_CASES]
)
def test_a_lone_surrogate_anywhere_is_a_stable_error_echoed_escaped(
    name: str, source: str, code: str, echo: str | None
) -> None:
    error = _error(source)
    assert error.code == code, (name, error.code, error.message)
    assert _encodable(error.message) and _encodable(str(error)), ascii(error.message)
    if echo is not None:
        assert echo in error.message, (name, error.message)


def test_a_lone_surrogate_never_makes_a_valid_table() -> None:
    """Every key is from a fixed ASCII list and every string value is an ASCII id / schema / align or a checked text:
    a lone surrogate anywhere in keys or values is therefore always a validation error, never stored data."""
    for name, source, _, _ in SURROGATE_CASES:
        with pytest.raises(StructuredTableError):
            parse_table(source)
        assert name


@pytest.mark.parametrize(
    "source",
    [
        '{"' + "k" * 60_000 + '":1}',
        '{"' + "d" * 30_000 + '":1,"' + "d" * 30_000 + '":2}',
        _src(_table(schema="s" * 50_000)),
        _src(_table([{**_cell(), "z" * 50_000: 1}])),
        _src(_table([_cell(id="\ud800" * 10_000)])),
        _src(_table([_cell(align="я" * 5_000)])),
    ],
    ids=[
        "unknown_key_60k",
        "duplicate_key_30k",
        "schema_50k",
        "cell_key_50k",
        "id_10k_surrogates",
        "align_5k",
    ],
)
def test_every_echo_is_bounded(source: str) -> None:
    error = _error(source)
    assert len(error.message) <= MAX_MESSAGE_CHARS, len(error.message)
    assert _encodable(error.message)
    assert "…" in error.message  # a cut value says so


def test_an_echo_is_cut_on_code_points_and_marked() -> None:
    error = _error(_src(_table(schema="😀" * 100)))
    assert error.code == "schema"
    shown = error.message.split("(сейчас ", 1)[1].rsplit(")", 1)[0]
    assert shown == '"' + "😀" * (ECHO_CHARS - 2) + "…" and len(shown) == ECHO_CHARS


def test_short_values_are_echoed_as_before() -> None:
    error = _error(_src(_table(schema="skh-table/2")))
    assert error.message == 'поле «schema» должно быть «skh-table/1» (сейчас "skh-table/2").'
    error = _error(_src({**_table(), "extra": 1}))
    assert error.message == "неизвестное поле «extra» — допустимы schema, rows, columns, cells."


def test_the_error_classes_guard_every_message() -> None:
    """A future echo that forgets the helper still cannot carry a raw surrogate or an unbounded text."""
    for cls in (StructuredTableError, TableOperationError):
        error = cls("code", "x\ud800" + "y" * 10_000)
        assert _encodable(error.message) and _encodable(str(error))
        assert error.message.startswith("x\\ud800") and len(error.message) <= MAX_MESSAGE_CHARS


# --- through the API: no 500, one bad document / file never breaks the others -----------------------------------------
SURROGATE_BLOCK = '```skh-table\n{"schema":"\\ud800","rows":1,"columns":1,"cells":[]}\n```\n'
ID_BLOCK = (
    '```skh-table\n{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"\\ud800","r":0,"c":0,'
    '"rowspan":1,"colspan":1,"text":"x"}]}\n```\n'
)
KEY_BLOCK = '```skh-table\n{"' + "k" * 60_000 + '":1}\n```\n'


def _bad_doc(doc_id: str, block: str, status: str = "approved") -> str:
    return make_doc(
        doc_id, status=status, body=f"# Таблица\n\nСинтетический абзац.\n\n{block}\nПосле блока.\n"
    )


@pytest.mark.parametrize("flag", FLAGS)
def test_the_global_issue_list_and_the_pages_answer_with_surrogate_blocks(
    client_factory: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    write_doc(workspace, "DEMO-DEF002-SCHEMA.md", _bad_doc("DEMO-DEF002-SCHEMA", SURROGATE_BLOCK))
    write_doc(workspace, "DEMO-DEF002-ID.md", _bad_doc("DEMO-DEF002-ID", ID_BLOCK))
    write_doc(workspace, "DEMO-DEF002-KEY.md", _bad_doc("DEMO-DEF002-KEY", KEY_BLOCK))
    client = client_factory(structured_tables_enabled=flag)
    issues = client.get("/api/knowledge/issues")
    assert issues.status_code == 200, issues.text[:300]
    table = {i["document_id"]: i["message"] for i in issues.json() if i["code"] == "structured_table_invalid"}
    assert set(table) == {"DEMO-DEF002-SCHEMA", "DEMO-DEF002-ID", "DEMO-DEF002-KEY"}, table
    assert '"\\ud800"' in table["DEMO-DEF002-SCHEMA"] and '"\\ud800"' in table["DEMO-DEF002-ID"]
    assert all(len(m) < 1024 for m in table.values()), {k: len(m) for k, m in table.items()}
    for doc_id in ("DEMO-DEF002-SCHEMA", "DEMO-DEF002-ID", "DEMO-DEF002-KEY", "SEM-ARCH-001"):
        page = client.get(f"/api/documents/{doc_id}")
        assert page.status_code == 200, (doc_id, page.text[:300])
    assert client.get("/api/documents").status_code == 200
    html = client.get("/api/documents/DEMO-DEF002-ID").json()["content_html"]
    if flag:  # the notice says why, escaped; the block itself is shown as code
        assert "md-table-error" in html and "\\ud800" in html
    else:
        assert "md-table-error" not in html and '<code class="language-skh-table">' in html


@pytest.mark.parametrize("flag", FLAGS)
def test_a_draft_and_the_authoring_check_answer_with_a_surrogate_block(
    client_factory: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    write_doc(workspace, "DEMO-DEF002-B.md", make_doc("DEMO-DEF002-B"))
    client = client_factory(structured_tables_enabled=flag)
    detail = client.get("/api/documents/DEMO-DEF002-B").json()
    created = client.post(
        "/api/drafts",
        json={
            "document_id": "DEMO-DEF002-B",
            "base_revision": detail["revision"],
            "proposed_content": detail["raw"] + "\n" + SURROGATE_BLOCK,
            "reason": "Синтетика DEF-M12-002",
        },
    )
    assert created.status_code == 201, created.text[:300]
    body = created.json()
    issue = next(i for i in body["validation"] if i["code"] == "structured_table_invalid")
    assert issue["severity"] == "error" and '"\\ud800"' in issue["message"]
    assert body["can_mark_ready"] is False
    assert client.get(f"/api/drafts/{body['id']}").status_code == 200
    check = client.post(
        "/api/authoring/check",
        json={"metadata": {"title": "Синтетика"}, "body": "# T\n\nТекст.\n\n" + ID_BLOCK, "origin": "manual"},
    )
    assert check.status_code == 200, check.text[:300]
    assert check.json()["error_count"] >= 1


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buf.getvalue()


@pytest.mark.parametrize("flag", FLAGS)
def test_one_surrogate_file_never_breaks_an_m8_batch(
    client_factory: Callable[..., TestClient], flag: bool
) -> None:
    client = client_factory(structured_tables_enabled=flag)
    files = {
        "t/DEMO-DEF002-GOOD.md": make_doc("DEMO-DEF002-GOOD", status="draft", extra="synthetic: true\n"),
        "t/DEMO-DEF002-BAD.md": _bad_doc("DEMO-DEF002-BAD", SURROGATE_BLOCK, status="draft"),
        "t/DEMO-DEF002-KEY.md": _bad_doc("DEMO-DEF002-KEY", KEY_BLOCK, status="draft"),
    }
    response = client.post(
        "/api/onboarding/batches",
        files=[("files", ("batch.zip", _zip(files), "application/zip"))],
        data={"source_kind": "zip"},
    )
    assert response.status_code == 201, response.text[:300]
    batch = response.json()
    diagnostics: dict[str, list[dict[str, Any]]] = {}
    for item in batch["items"]:
        detail = client.get(f"/api/onboarding/batches/{batch['batch_id']}/items/{item['item_id']}")
        assert detail.status_code == 200, detail.text[:300]
        diagnostics[item["path"]] = [d for d in detail.json()["diagnostics"] if d["severity"] == "error"]
    assert set(diagnostics) == set(files)
    assert not [d for d in diagnostics["t/DEMO-DEF002-GOOD.md"] if d["code"] == "structured_table_invalid"]
    bad = [d for d in diagnostics["t/DEMO-DEF002-BAD.md"] if d["code"] == "structured_table_invalid"]
    assert len(bad) == 1 and '"\\ud800"' in bad[0]["message"], bad
    key = [d for d in diagnostics["t/DEMO-DEF002-KEY.md"] if d["code"] == "structured_table_invalid"]
    assert len(key) == 1 and len(key[0]["message"]) < 1024, key
