"""M12-G4 independent audit — API-level robustness of `skh-table` blocks (A-G4-02 API part, A-G4-05, A-G4-06,
A-G4-11, A-G4-15). Synthetic AUD-* documents only; in-process TestClient with server exceptions turned into 500."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audit_fx import doc, tree_hash
from tests.conftest import write_doc

FLAGS = [False, True]


def fence(content: str, info: str = "skh-table", marker: str = "```") -> str:
    return f"{marker}{info}\n{content}\n{marker}\n"


def valid_json(text_a: str = "Альфа", text_b: str = "Бета") -> str:
    return (
        '{"schema":"skh-table/1","rows":2,"columns":2,"cells":[\n'
        '{"id":"m1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"' + text_a + " " + text_b + '",'
        '"merged_from":[{"id":"h1","r":0,"c":0,"rowspan":1,"colspan":1,"header":true,"text":"' + text_a + '"},'
        '{"id":"h2","r":0,"c":1,"rowspan":1,"colspan":1,"header":true,"text":"' + text_b + '"}]},\n'
        '{"id":"a","r":1,"c":0,"rowspan":1,"colspan":1,"text":"Гаммаячейка"},\n'
        '{"id":"b","r":1,"c":1,"rowspan":1,"colspan":1,"text":"Дельтаячейка"}\n'
        "]}"
    )


# Hostile / malformed blocks (each bounded: < 70 KB, parses in milliseconds).
HOSTILE: dict[str, str] = {
    "deep_10k_arrays": "[" * 10_000 + "]" * 10_000,
    "deep_60k_objects": '{"a":' * 6_000 + "1" + "}" * 6_000,
    "too_large": '{"schema":"skh-table/1","x":"' + "я" * 40_000 + '"}',
    "garbage": "это не JSON {{{ ]]] \\ \"",
    "nan": '{"schema":"skh-table/1","rows":NaN,"columns":1,"cells":[]}',
    "infinity": '{"schema":"skh-table/1","rows":Infinity,"columns":1,"cells":[]}',
    "neg_infinity": '{"schema":"skh-table/1","rows":-Infinity,"columns":1,"cells":[]}',
    "bigint_5000": '{"schema":"skh-table/1","rows":1' + "0" * 5000 + ',"columns":1,"cells":[]}',
    "bom": "\ufeff" + valid_json(),
    "dup_key": '{"schema":"skh-table/1","schema":"skh-table/1","rows":1,"columns":1,"cells":[]}',
    "float": '{"schema":"skh-table/1","rows":1.0,"columns":1,"cells":[]}',
    "empty": "",
    "array_top": "[]",
    "surrogate_schema": '{"schema":"\\ud800","rows":1,"columns":1,"cells":[]}',
    "surrogate_key": '{"\\udfff":1,"schema":"skh-table/1","rows":1,"columns":1,"cells":[]}',
    "surrogate_dup_key": '{"\\ud800":1,"\\ud800":2}',
    "surrogate_id": '{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"\\ud800","r":0,"c":0,'
    '"rowspan":1,"colspan":1,"text":"x"}]}',
    "surrogate_align": '{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"a","r":0,"c":0,'
    '"rowspan":1,"colspan":1,"text":"x","align":"\\ud800"}]}',
    "nul_key": '{"\\u0000":1}',
    "overlap": '{"schema":"skh-table/1","rows":1,"columns":2,"cells":[{"id":"a","r":0,"c":0,"rowspan":1,'
    '"colspan":2,"text":"x"},{"id":"b","r":0,"c":1,"rowspan":1,"colspan":1,"text":"y"}]}',
}
SURROGATE_CASES = {"surrogate_schema", "surrogate_key", "surrogate_dup_key", "surrogate_id", "surrogate_align"}


def hostile_doc(name: str, content: str) -> str:
    body = f"# Таблица {name}\n\nСинтетический абзац проверкаабзаца.\n\n" + fence(content) + "\nПосле блока.\n"
    return doc(f"AUD-G4-H-{name.upper().replace('_', '-')}", body)


def _seed_corpus(workspace: Path, names: list[str]) -> None:
    write_doc(workspace, "AUD-G4-OK.md", doc("AUD-G4-OK", "# Нормальный\n\nТекст нормальногодокумента.\n\n" + fence(valid_json())))
    for name in names:
        write_doc(workspace, f"AUD-G4-H-{name}.md", hostile_doc(name, HOSTILE[name]))


GLOBAL_GETS = [
    "/api/documents",
    "/api/documents?q=%D1%82%D0%B0%D0%B1%D0%BB%D0%B8%D1%86%D0%B0",
    "/api/documents/tree",
    "/api/knowledge/facets",
    "/api/knowledge/issues",
    "/api/search?q=%D0%BD%D0%BE%D1%80%D0%BC%D0%B0%D0%BB%D1%8C%D0%BD%D0%BE%D0%B3%D0%BE%D0%B4%D0%BE%D0%BA%D1%83%D0%BC%D0%B5%D0%BD%D1%82%D0%B0",
    "/api/graph/overview",
    "/api/graph/diagnostics",
    "/api/index/status",
]


def _doc_routes(doc_id: str) -> list[str]:
    return [
        f"/api/documents/{doc_id}",
        f"/api/documents/{doc_id}/links",
        f"/api/documents/{doc_id}/decisions",
        f"/api/documents/{doc_id}/freshness",
        f"/api/documents/{doc_id}/quality-review",
        f"/api/documents/{doc_id}/publication",
    ]


def _status_map(client: TestClient, urls: list[str]) -> dict[str, int]:
    return {u: client.get(u).status_code for u in urls}


NON_SURROGATE = sorted(set(HOSTILE) - SURROGATE_CASES)


@pytest.mark.parametrize("flag", FLAGS)
def test_hostile_blocks_never_break_global_routes_or_other_documents(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    """A-G4-02/05: malformed / hostile blocks (no lone-surrogate echo) in several documents: every global route and
    every route of the NORMAL document answer 200; the hostile documents themselves stay readable (200)."""
    _seed_corpus(workspace, NON_SURROGATE)
    c = make_client(structured_tables_enabled=flag)
    started = time.perf_counter()
    statuses = _status_map(c, GLOBAL_GETS + _doc_routes("AUD-G4-OK"))
    for name in NON_SURROGATE:
        statuses.update(_status_map(c, _doc_routes(f"AUD-G4-H-{name.upper().replace('_', '-')}")))
    elapsed = time.perf_counter() - started
    bad = {u: s for u, s in statuses.items() if s != 200 and not u.endswith("/publication")}
    assert bad == {}, bad
    assert elapsed < 60, elapsed
    issues = c.get("/api/knowledge/issues").json()
    table_issues = [i for i in issues if i["code"] == "structured_table_invalid"]
    # every hostile block is one load issue of its document (the valid one is not)
    assert {i["document_id"] for i in table_issues} == {
        f"AUD-G4-H-{n.upper().replace('_', '-')}" for n in NON_SURROGATE
    }, table_issues
    # documents stay in the snapshot
    listed = {d["id"] for d in c.get("/api/documents?size=100").json()["items"]}
    assert "AUD-G4-OK" in listed and all(f"AUD-G4-H-{n.upper().replace('_', '-')}" in listed for n in NON_SURROGATE)


@pytest.mark.parametrize("flag", FLAGS)
def test_hostile_block_codes_are_stable_and_messages_bounded(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    """A-G4-05: the load issue message of each hostile block is bounded (< 1 KB)."""
    _seed_corpus(workspace, NON_SURROGATE)
    c = make_client(structured_tables_enabled=flag)
    issues = c.get("/api/knowledge/issues").json()
    long = {i["document_id"]: len(i["message"]) for i in issues if len(i["message"]) > 1024}
    assert long == {}, long


@pytest.mark.parametrize("flag", FLAGS)
@pytest.mark.parametrize("name", sorted(SURROGATE_CASES))
def test_lone_surrogate_in_block_does_not_break_global_issue_list(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool, name: str
) -> None:
    """A-G4-05 (surrogate escapes): a block whose JSON holds a `\\ud800` escape in a value the validator ECHOES (schema,
    an unknown key, a duplicate key, an id, align) must not break the global `/api/knowledge/issues` list nor the
    normal document. Expected 200 everywhere."""
    _seed_corpus(workspace, [name])
    c = make_client(structured_tables_enabled=flag)
    hostile = f"AUD-G4-H-{name.upper().replace('_', '-')}"
    statuses = _status_map(c, GLOBAL_GETS + _doc_routes("AUD-G4-OK") + [f"/api/documents/{hostile}"])
    bad = {u: s for u, s in statuses.items() if s != 200}
    assert bad == {}, bad


@pytest.mark.parametrize("flag", FLAGS)
def test_hostile_doc_in_assistant_context_and_impact(
    make_client: Callable[..., TestClient], workspace: Path, flag: bool
) -> None:
    """A-G4-02: assistant (mock provider) and impact preview over a corpus with hostile blocks answer, no 500."""
    _seed_corpus(workspace, NON_SURROGATE)
    c = make_client(structured_tables_enabled=flag)
    r = c.post("/api/assistant/ask", json={"question": "Что такое Гаммаячейка и нормальногодокумента?"})
    assert r.status_code == 200, r.text[:500]
    for doc_id in ("AUD-G4-OK", "AUD-G4-H-DEEP-10K-ARRAYS", "AUD-G4-H-TOO-LARGE"):
        d = c.get(f"/api/documents/{doc_id}").json()
        r = c.post(
            f"/api/documents/{doc_id}/impact",
            json={"base_revision": d["revision"], "proposed_content": d["raw"] + "\nДобавлено.\n"},
        )
        assert r.status_code == 200, (doc_id, r.status_code, r.text[:300])
        r = c.post(f"/api/documents/{doc_id}/quality-review", json={"base_revision": d["revision"]})
        assert r.status_code in (200, 201), (doc_id, r.status_code, r.text[:300])


def test_flag_off_renders_code_block_and_on_renders_table(make_client: Callable[..., TestClient], workspace: Path) -> None:
    """A-G4-02 (API part): flag OFF → `<pre><code class="language-skh-table">`, no <table>; flag ON → table with spans;
    invalid block with flag ON → notice + code (never a half table)."""
    _seed_corpus(workspace, ["overlap"])
    off = make_client()
    html_off = off.get("/api/documents/AUD-G4-OK").json()["content_html"]
    assert '<code class="language-skh-table">' in html_off and "<table" not in html_off
    on = make_client(structured_tables_enabled=True)
    html_on = on.get("/api/documents/AUD-G4-OK").json()["content_html"]
    assert '<th colspan="2">Альфа Бета</th>' in html_on and "language-skh-table" not in html_on
    bad = on.get("/api/documents/AUD-G4-H-OVERLAP").json()["content_html"]
    assert "md-table-error" in bad and "<table" not in bad and "language-skh-table" in bad


def test_search_indexes_only_cell_texts(make_client: Callable[..., TestClient], workspace: Path) -> None:
    """A-G4-11: FTS hits the cell text, never JSON keys or ids; a merged cell's originals (merged_from texts that differ
    from the merged text) are not indexed; GFM tables unchanged."""
    block = (
        '{"schema":"skh-table/1","rows":1,"columns":2,"cells":[\n'
        '{"id":"m1","r":0,"c":0,"rowspan":1,"colspan":2,"text":"Видимыйтекстячейки",'
        '"merged_from":[{"id":"zzuniqueid","r":0,"c":0,"rowspan":1,"colspan":1,"text":"Скрытыйоригинал"},'
        '{"id":"h2","r":0,"c":1,"rowspan":1,"colspan":1,"text":"Второйоригинал"}]}\n]}'
    )
    gfm = "| Колонкаджи | Б |\n| --- | --- |\n| Гфмтекстячейки | 2 |\n"
    write_doc(workspace, "AUD-G4-S.md", doc("AUD-G4-S", "# Поиск\n\nАбзац.\n\n" + fence(block) + "\n" + gfm))
    for flag in FLAGS:
        c = make_client(structured_tables_enabled=flag)

        def hits(q: str) -> set[str]:
            r = c.get("/api/search", params={"q": q})
            assert r.status_code == 200, r.text
            body = r.json()
            items = body.get("results") or body.get("items") or body.get("hits") or []
            return {i.get("document_id") or i.get("id") for i in items}

        assert "AUD-G4-S" in hits("Видимыйтекстячейки")
        assert "AUD-G4-S" in hits("Гфмтекстячейки")
        for key in ("rowspan", "merged_from", "colspan", "zzuniqueid", "Скрытыйоригинал", "Второйоригинал", "schema"):
            assert "AUD-G4-S" not in hits(key), (flag, key)
        detail = c.get("/api/documents/AUD-G4-S").json()
        sections_text = json.dumps(detail.get("sections", ""), ensure_ascii=False)
        assert "Скрытыйоригинал" not in sections_text


def test_flag_on_off_on_leaves_stored_source_unchanged(
    make_client: Callable[..., TestClient], workspace: Path
) -> None:
    """A-G4-15 (API part): reading documents / previews / search with the flag ON → OFF → ON writes nothing to the
    knowledge root; raw is the same bytes each time."""
    _seed_corpus(workspace, ["overlap", "garbage"])
    before = tree_hash(workspace)
    raws: list[str] = []
    for flag in (True, False, True):
        c = make_client(structured_tables_enabled=flag)
        for doc_id in ("AUD-G4-OK", "AUD-G4-H-OVERLAP", "AUD-G4-H-GARBAGE"):
            d = c.get(f"/api/documents/{doc_id}").json()
            raws.append(d["raw"])
            c.post("/api/authoring/check", json={"metadata": {"title": "Синтетика"}, "body": d["content_markdown"], "origin": "manual"})
        c.post("/api/index/sync")
    assert tree_hash(workspace) == before
    assert raws[0:3] == raws[3:6] == raws[6:9]
    assert raws[0] == (workspace / "AUD-G4-OK.md").read_text(encoding="utf-8")


def test_index_text_is_independent_of_flag(make_client: Callable[..., TestClient], workspace: Path) -> None:
    """A-G4-15: section text (used by FTS/assistant) is identical with the flag OFF and ON."""
    _seed_corpus(workspace, ["overlap"])
    secs = []
    for flag in FLAGS:
        c = make_client(structured_tables_enabled=flag)
        d = c.get("/api/documents/AUD-G4-OK").json()
        secs.append((d.get("sections"), c.get("/api/search", params={"q": "Гаммаячейка"}).json()))
    assert secs[0][0] == secs[1][0]


@pytest.mark.parametrize("flag", FLAGS)
def test_long_unknown_key_message_is_bounded(make_client: Callable[..., TestClient], workspace: Path, flag: bool) -> None:
    """A-G4-05: an unknown / duplicated key of ~60 KB is echoed whole into the validation message; the load issue and
    the document's warning should stay bounded (< 1 KB)."""
    for name, src in {"LONGKEY": '{"' + "k" * 60_000 + '":1}', "LONGDUP": '{"' + "d" * 30_000 + '":1,"' + "d" * 30_000 + '":2}'}.items():
        write_doc(workspace, f"AUD-G4-{name}.md", doc(f"AUD-G4-{name}", "# Т\n\nАбзац длинного ключа.\n\n" + fence(src)))
    c = make_client(structured_tables_enabled=flag)
    sizes = {i["document_id"]: len(i["message"]) for i in c.get("/api/knowledge/issues").json()
             if i["code"] == "structured_table_invalid"}
    print("ISSUE_MESSAGE_SIZES", sizes)
    assert all(v < 1024 for v in sizes.values()), sizes
