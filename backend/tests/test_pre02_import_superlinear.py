"""PRE-02, re-audit #4 (RA4-01, RA4-02): two more author-reachable super-linear paths over imported text, both in main.

RA4-01 — M8 «Массовый импорт» looks for risky markup (`onboarding.analysis.risky_markup`) in the WHOLE text of a file.
Three of its expressions backtracked quadratically: `](` / `href=` followed by a blank run and no scheme (two `\\s*`
around an optional `<` / quote), and many `<a` with no closing `>` (a lazy `[^>]*?` scan to the end of the text from
every `<letter`). `re` holds the GIL for a whole match, so the M8 worker threads did not help: `[x](` + 64 000 blanks
froze the whole backend for 50 s. The same shapes in `confluence_storage` (`_UNSAFE_LINK_RE`, `_RAW_HTML_RE`,
publication preparation, P3) are fixed with them.

RA4-02 — the import preview and the AI «Найти связанные» rank similar documents by the first 40 words of the text, and
one «word» can be tens of thousands of characters (`A-A-A-…`, `a.a.a.…`): it became one FTS5 term of thousands of
parts, run on the event loop — 32 000 characters held the loop for 10 s, 64 000 for 47–71 s. A search term is at most
`MAX_TERM_CHARS` characters now; a document id (≤ 128) always fits.

Equality: the new detectors answer exactly what the old expressions answered — exhaustive and random differential
tests over token alphabets that build every keyword of the old expressions. Synthetic texts only."""

from __future__ import annotations

import itertools
import random
import re
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import PROJECT_ROOT, write_doc
from tests.test_onboarding import upload, zip_bytes

LIMIT = 0.5  # seconds for one detector call; the old expressions needed seconds on these inputs
API_LIMIT = 2.0  # seconds for one request
N = 32_000  # characters: the old `risky_markup` needed ~9 s on `[x](` + N blanks, the preview ~7 s on `A-` × N/2
AT_THE_LIMIT = 480_000  # close to the 512 Ki character limit of a staged text

# The reference: the expressions of main (ad390be), verbatim.
OLD_RISKY: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("теги <script>", re.compile(r"<\s*script\b", re.IGNORECASE)),
    ("теги <style>", re.compile(r"<\s*style\b", re.IGNORECASE)),
    (
        "встроенные фреймы и объекты (<iframe>, <object>, <embed>)",
        re.compile(r"<\s*(?:iframe|frame|frameset|object|embed|applet)\b", re.IGNORECASE),
    ),
    ("формы (<form>)", re.compile(r"<\s*form\b", re.IGNORECASE)),
    (
        "атрибуты-обработчики событий (onerror=, onclick=…)",
        re.compile(r"<[a-z][^>]*?[\s/\"']on[a-z]+\s*=", re.IGNORECASE),
    ),
    (
        "ссылки javascript: / vbscript:",
        re.compile(
            r"(?:\]\(\s*<?|\b(?:href|src|action|formaction|xlink:href)\s*=\s*[\"']?|<)\s*(?:javascript|vbscript)\s*:",
            re.IGNORECASE,
        ),
    ),
    (
        "ссылки data:text/html",
        re.compile(
            r"(?:\]\(\s*<?|\b(?:href|src|action|formaction|xlink:href)\s*=\s*[\"']?|<)\s*data\s*:\s*text/html",
            re.IGNORECASE,
        ),
    ),
    ("<meta http-equiv> (перенаправление)", re.compile(r"<\s*meta\b[^>]*http-equiv", re.IGNORECASE)),
)
OLD_UNSAFE_LINK = re.compile(r"\]\(\s*<?\s*(javascript|vbscript|data|file):", re.IGNORECASE)
OLD_RAW_HTML = re.compile(r"<\s*/?\s*[A-Za-z][A-Za-z0-9-]*(\s[^>]*)?>")

RISKY_TOKENS = (
    "<", ">", "a", "O", "n", " ", "\t", "\xa0", "\n", "](", "]", "(", '"', "'", "=", "/", ":", "javascript",
    "VBScript", "data", "text/html", "href", "xlink:href", "SRC", "meta", "http-equiv", "on", "onerror", "script",
    "style", "IFRAME", "form", "x", "\u212a",  # KELVIN SIGN: `[a-z]` with IGNORECASE matches it
    "href=", "data:", "data:text/html", "<meta", " onclick=", "javascript:", "](<",  # whole pieces, more matches
)  # fmt: skip
STORAGE_TOKENS = (
    "<", ">", "/", " ", "\t", "\xa0", "\n", "a", "Z", "9", "-", "](", "javascript", "DATA", "file", "vbscript", ":",
    "x", "`", "b",
)  # fmt: skip


def _old_risky(text: str) -> list[str]:
    return [label for label, pattern in OLD_RISKY if pattern.search(text)]


def _texts(tokens: tuple[str, ...], exhaustive: int, samples: int, longest: int, seed: int) -> Iterator[str]:
    for size in range(exhaustive + 1):
        for combo in itertools.product(tokens, repeat=size):
            yield "".join(combo)
    rng = random.Random(seed)  # noqa: S311 — a reproducible test corpus, not cryptography
    for _ in range(samples):
        yield "".join(rng.choice(tokens) for _ in range(rng.randint(2, longest)))


def _timed(call: Callable[[], object]) -> float:
    started = time.perf_counter()
    call()
    return time.perf_counter() - started


# --- RA4-01: risky markup ------------------------------------------------------------------------------------------

HOSTILE = {
    "link_then_blanks": "[x](" + " " * N + "x",
    "link_then_blanks_then_scheme_word": "](" + " " * N + "javascript",
    "link_angle_then_blanks": "[x](<" + " " * N + "x",
    "href_then_blanks": "<a href=" + " " * N + "x",
    "href_quote_blanks": "<a href=" + "\t" * N + '"' + "\t" * 4 + "x",
    "many_tags_without_close": "<a" * (N // 2),
    "many_tags_with_blanks": "<a " * (N // 3),
    "many_metas_without_close": "<meta " * (N // 6),
    "blanks_between_scheme_and_colon": "](javascript" + " " * N + "x",
}


@pytest.mark.parametrize("shape", sorted(HOSTILE))
def test_ra4_01_risky_markup_is_linear_on_hostile_shapes(shape: str) -> None:
    from app.services.onboarding.analysis import risky_markup

    text = HOSTILE[shape]
    assert _timed(lambda: risky_markup(text)) < LIMIT


@pytest.mark.parametrize("shape", ["link_then_blanks", "many_tags_without_close", "href_then_blanks"])
def test_ra4_01_risky_markup_at_the_limit(shape: str) -> None:
    from app.services.onboarding.analysis import risky_markup

    pattern = HOSTILE[shape]
    text = (pattern * (AT_THE_LIMIT // len(pattern) + 1))[:AT_THE_LIMIT]
    assert _timed(lambda: risky_markup(text)) < LIMIT


def test_ra4_01_risky_markup_still_finds_what_it_found() -> None:
    from app.services.onboarding.analysis import risky_markup

    positives = {
        '<img src=x onerror="alert(1)">': "атрибуты-обработчики событий (onerror=, onclick=…)",
        "[x](  <  JavaScript :alert(1))": "ссылки javascript: / vbscript:",
        '<a href = " vbscript:x">': "ссылки javascript: / vbscript:",
        "[x]( data : text/html,<b>)": "ссылки data:text/html",
        '<META content="0" HTTP-EQUIV="refresh">': "<meta http-equiv> (перенаправление)",
    }
    for text, label in positives.items():
        assert label in risky_markup(text), text
        assert label in risky_markup(" " * N + text + "<a" * 1000), text  # behind a long run, before a tail
    assert risky_markup("<a\n" + "x" * N + " onclick=1>") == _old_risky("<a\n" + "x" * N + " onclick=1>")
    assert risky_markup("<a>" + " onclick=1") == []  # the handler stands outside the tag


def test_ra4_01_risky_markup_equals_the_old_expressions() -> None:
    from app.services.onboarding.analysis import risky_markup

    seen: dict[str, set[bool]] = {label: set() for label, _ in OLD_RISKY}
    for text in _texts(RISKY_TOKENS, exhaustive=3, samples=40_000, longest=14, seed=4101):
        expected = _old_risky(text)
        assert risky_markup(text) == expected, repr(text)
        for label, _ in OLD_RISKY:
            seen[label].add(label in expected)
    # every label was found in some texts and missed in others: the corpus exercises each expression
    assert all(outcomes == {True, False} for outcomes in seen.values()), seen


def test_ra4_01_a_staged_file_with_a_blank_run_after_a_link_is_analysed_fast(client: TestClient) -> None:
    for name, text in {
        "ra4-link.md": "# Заметка\n\n[x](" + " " * N + "x\n",
        "ra4-tags.md": "# Заметка\n\n" + "<a" * N + "\n",
    }.items():
        started = time.perf_counter()
        response = upload(client, zip_bytes({name: text}))
        elapsed = time.perf_counter() - started
        assert response.status_code == 201, response.text
        assert elapsed < API_LIMIT, (name, elapsed)


# --- RA4-01 (P3 part): Confluence storage rendering -----------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "](" + " " * N + "x",
        "](<" + "\xa0" * N + "x",
        "<" + " " * N + "/" + " " * N + "x",
        "<a " * (N // 3),
        "<b\t" * (N // 3),
    ],
    ids=["link_blanks", "link_angle_blanks", "tag_blanks", "tags_with_blank", "tags_with_tab"],
)
def test_ra4_01_storage_detectors_are_linear(text: str) -> None:
    from app.domain.confluence_storage import _UNSAFE_LINK_RE, _has_raw_html

    assert _timed(lambda: (_UNSAFE_LINK_RE.search(text), _has_raw_html(text))) < LIMIT


def test_ra4_01_storage_detectors_equal_the_old_expressions() -> None:
    from app.domain.confluence_storage import _UNSAFE_LINK_RE, _has_raw_html

    seen_link: set[bool] = set()
    seen_html: set[bool] = set()
    for text in _texts(STORAGE_TOKENS, exhaustive=4, samples=40_000, longest=14, seed=4102):
        link = OLD_UNSAFE_LINK.search(text) is not None
        html = OLD_RAW_HTML.search(text) is not None
        assert (_UNSAFE_LINK_RE.search(text) is not None) == link, repr(text)
        assert _has_raw_html(text) == html, repr(text)
        seen_link.add(link)
        seen_html.add(html)
    assert seen_link == {True, False} and seen_html == {True, False}


def test_ra4_01_rendering_still_warns_and_refuses() -> None:
    from app.domain.confluence_storage import render_storage

    meta = {"title": "T", "document_id": "SYN-1", "status": "approved", "owner": "team"}
    unsafe = render_storage("Текст [x](  <javascript:alert(1)>)", **meta)
    assert any(i.code == "unsafe_link" for i in unsafe.errors)
    raw = render_storage("Текст <b class=x>жирный</b>", **meta)
    assert any(i.code == "raw_html_as_text" for i in raw.warnings)
    clean = render_storage("Текст `<b>` в коде и 1 < 2 > 0", **meta)
    assert not any(i.code == "raw_html_as_text" for i in clean.warnings)


# --- RA4-02: one giant «word» in a ranked text ----------------------------------------------------------------------

GIANT_WORDS = {"hyphens": "A-" * (N // 2), "dots": "a." * (N // 2), "letters_and_hyphens": "ab-" * (N // 3)}


@pytest.mark.parametrize("shape", sorted(GIANT_WORDS))
def test_ra4_02_import_preview_with_one_giant_word_is_fast(client: TestClient, shape: str) -> None:
    content = GIANT_WORDS[shape] + "\n"
    started = time.perf_counter()
    response = client.post("/api/documents/import/preview", json={"content": content, "filename": "ra4.md"})
    elapsed = time.perf_counter() - started
    assert response.status_code == 200, response.text
    assert elapsed < API_LIMIT, elapsed


def test_ra4_02_find_related_on_a_draft_with_one_giant_word_is_fast(
    workspace: Path, client_factory: Callable[..., TestClient]
) -> None:
    source = PROJECT_ROOT / "fixtures" / "knowledge" / "integrations" / "DEMO-INT-001.md"
    raw = source.read_text(encoding="utf-8")
    write_doc(workspace, "DEMO-INT-001.md", raw)
    client = client_factory()
    revision = client.get("/api/documents/DEMO-INT-001").json()["revision"]
    head, separator, body = raw.partition("\n---\n")
    draft = client.post(
        "/api/drafts",
        json={
            "document_id": "DEMO-INT-001",
            "base_revision": revision,
            "proposed_content": head + separator + "\n" + GIANT_WORDS["hyphens"] + "\n" + body,
            "reason": "Синтетическая правка RA4-02",
        },
    )
    assert draft.status_code == 201, draft.text
    started = time.perf_counter()
    response = client.post("/api/ai/proposals", json={"kind": "find_related", "draft_id": draft.json()["id"]})
    elapsed = time.perf_counter() - started
    assert response.status_code == 201, response.text
    assert elapsed < API_LIMIT, elapsed


def test_ra4_02_a_giant_word_is_not_a_search_term_but_a_document_id_is() -> None:
    from app.domain.text import MAX_TERM_CHARS, analyze_query, fts_query

    assert MAX_TERM_CHARS >= 128  # the longest document id (`schema.ID_RE`)
    for word in GIANT_WORDS.values():
        terms = analyze_query("регламент " + word + " загрузки")
        assert [t.token for t in terms] == ["регламент", "загрузки"]
        assert len(fts_query(terms)) < 200
    longest_id = "DEMO-" + "A" * 123
    assert len(longest_id) == 128
    (term,) = analyze_query(longest_id)
    assert term.identifier and term.original == longest_id
    assert analyze_query(longest_id + "B") == []
    word = "д" * MAX_TERM_CHARS
    assert [t.token for t in analyze_query(word)] == [word]
    assert analyze_query(word + "д") == []


def test_ra4_02_every_gold_query_keeps_its_terms() -> None:
    """No query of the evaluation sets has a word longer than the limit: the cap changes no measured case."""
    from app.domain.text import MAX_TERM_CHARS

    words = re.compile(r"\S+")
    longest = 0
    for path in (PROJECT_ROOT / "fixtures" / "eval").rglob("*.y*ml"):
        for match in words.finditer(path.read_text(encoding="utf-8")):
            longest = max(longest, len(match.group(0)))
    assert 0 < longest < MAX_TERM_CHARS
