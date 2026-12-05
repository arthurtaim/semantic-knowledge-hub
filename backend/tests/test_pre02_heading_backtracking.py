"""PRE-02 (M12 re-audit #3, RA3-01 / RA3-02): every place that recognised a Markdown ATX heading used
`^(#{1,6})\\s+(.+?)\\s*#*\\s*$`. On a line such as `# a` + N blanks + `b` that expression backtracks cubically inside
ONE C call that holds the GIL (N = 2000 → ~6 s): the whole backend stops — the entity graph (`_section_of`), relationship
discovery (`_heading_sections`), the impact preview and «Проверка качества». `app.domain.headings` gives exactly the
regex's answer for one line in linear time; a body is read line by line. Synthetic text only."""

from __future__ import annotations

import itertools
import random
import re
import time
from pathlib import Path

import pytest

from tests.conftest import PROJECT_ROOT

REFERENCE = re.compile(
    r"^(#{1,6})\s+(.+?)\s*#*\s*$"
)  # the old expression: the semantics, never run on long blanks
REFERENCE_BODY = re.compile(REFERENCE.pattern, re.MULTILINE)
SLOW = 1500  # blanks: the old expression needs seconds here (cubic), a linear scan microseconds
LIMIT = 0.5  # seconds — generous for a slow machine, far below the old cost


def _pathological(blanks: int = SLOW) -> str:
    return "Вводный абзац.\n\n# a" + " " * blanks + "b\n\nТекст раздела с [[SEM-ARCH-001]].\n"


# --- the slow paths of main: they are linear now ------------------------------------------------------------------------


def test_pre02_entity_graph_section_of_is_linear() -> None:
    from app.services.entity_graph import _section_of

    body = _pathological()
    started = time.perf_counter()
    section = _section_of(body, len(body) - 3)
    assert time.perf_counter() - started < LIMIT
    assert section == "a" + " " * SLOW + "b"  # the same section as before, only fast


def test_pre02_relationship_discovery_heading_sections_are_linear() -> None:
    from app.services.relationship_discovery.extract import _heading_sections

    body = _pathological()
    started = time.perf_counter()
    chunks = _heading_sections(body)
    assert time.perf_counter() - started < LIMIT
    assert any(c.heading == "a" + " " * SLOW + "b" for c in chunks), chunks


def test_pre02_many_pathological_lines_stay_linear() -> None:
    from app.services.entity_graph import _section_of

    body = "".join(f"## h{i}" + " " * 300 + "x\nтекст\n" for i in range(300))  # ~92 KB of heading lines
    started = time.perf_counter()
    assert _section_of(body, len(body)) == "h299" + " " * 300 + "x"
    assert time.perf_counter() - started < LIMIT


# --- one line: exactly the old expression -------------------------------------------------------------------------------


def _reference(line: str) -> tuple[int, str] | None:
    match = REFERENCE.match(line)
    return (len(match.group(1)), match.group(2)) if match else None


def _new(line: str) -> tuple[int, str] | None:
    from app.domain.headings import atx_heading

    heading = atx_heading(line)
    return (heading.level, heading.raw) if heading else None


def test_pre02_one_line_equals_the_old_expression_exhaustively() -> None:
    alphabet = ["#", " ", "a", "\t", "\xa0"]
    checked = 0
    for size in range(8):
        for chars in itertools.product(alphabet, repeat=size):
            line = "".join(chars)
            assert _new(line) == _reference(line), repr(line)
            checked += 1
    assert checked == sum(5**n for n in range(8))


def test_pre02_one_line_equals_the_old_expression_on_random_lines() -> None:
    rng = random.Random(20261205)  # noqa: S311 — reproducible test data, not secrets
    alphabet = ["#", "#", " ", " ", "a", "Б", "\t", "\xa0", "\x0b", "\x0c", "\r", "\x1c", " ", "　", ".", "-"]
    for _ in range(20000):
        line = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24)))
        assert _new(line) == _reference(line), repr(line)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("# Заголовок", (1, "Заголовок")),
        ("###### Шесть", (6, "Шесть")),
        ("####### Семь", None),
        ("#Без пробела", None),
        ("#", None),
        ("# ", None),
        ("#  ", (1, " ")),  # the lazy group takes the last blank: an empty heading
        ("## Раздел ##", (2, "Раздел")),
        ("## Раздел ## ", (2, "Раздел")),
        ("# a#", (1, "a")),  # a closing «#» needs no blank before it
        ("# #", (1, "#")),
        ("# a  # b", (1, "a  # b")),
        ("  # Отступ", None),
        ("# Заголовок\r", (1, "Заголовок")),
    ],
)
def test_pre02_one_line_examples(line: str, expected: tuple[int, str] | None) -> None:
    assert _reference(line) == expected  # the examples are the old expression's answers
    assert _new(line) == expected


# --- a body: the same headings as the old MULTILINE scan on every real document -----------------------------------------


def _reference_body(body: str) -> list[tuple[int, int, str]]:
    return [(m.start(), len(m.group(1)), m.group(2).strip()) for m in REFERENCE_BODY.finditer(body)]


def _new_body(body: str) -> list[tuple[int, int, str]]:
    from app.domain.headings import atx_headings

    return [(offset, heading.level, heading.text) for offset, heading in atx_headings(body)]


def _markdown_files() -> list[Path]:
    return sorted(p for p in (PROJECT_ROOT / "fixtures").rglob("*.md") if p.is_file())


def test_pre02_every_fixture_document_has_the_same_headings() -> None:
    files = _markdown_files()
    assert len(files) > 80
    for path in files:
        body = path.read_text(encoding="utf-8")
        assert _new_body(body) == _reference_body(body), path.relative_to(PROJECT_ROOT)


def test_pre02_random_bodies_have_the_same_headings_as_the_old_scan() -> None:
    """Without lines made only of «#» and blanks — the one documented difference below — the body scan is the old
    MULTILINE scan exactly: offsets, levels, texts."""
    rng = random.Random(5)  # noqa: S311 — reproducible test data, not secrets
    pieces = [
        "# Раздел",
        "## Подраздел ##",
        "###### h",
        "####### не заголовок",
        "#без пробела",
        "текст",
        "",
        "  # с отступом",
        "- пункт",
        "# a" + " " * 40 + "b",
        "## x #",
        "```",
        "# Заголовок\r",
        "\t",
        "   ",
    ]
    for _ in range(3000):
        body = "\n".join(rng.choice(pieces) for _ in range(rng.randint(0, 12)))
        if rng.random() < 0.5:
            body += "\n"
        assert _new_body(body) == _reference_body(body), repr(body)


@pytest.mark.parametrize(
    ("body", "old", "new"),
    [
        ("#\nтекст", [(0, 1, "текст")], []),  # a bare «#» line used to take the NEXT line as its heading text
        ("##   \n\nтекст", [(0, 2, "текст")], [(0, 2, "")]),  # alone, «##» + blanks is an empty heading
        (
            "# A\n#  \nтекст",
            [(0, 1, "A")],
            [(0, 1, "A"), (4, 1, "")],
        ),  # an empty heading is no longer swallowed
    ],
)
def test_pre02_documented_difference_hash_only_lines_never_join_the_next_line(
    body: str, old: list[tuple[int, int, str]], new: list[tuple[int, int, str]]
) -> None:
    """The old MULTILINE scan let `\\s` cross a line end: a line of only «#» (and blanks) borrowed the next line's text
    as a heading. Markdown never does that; each line is judged alone now (docs/ENTITY_GRAPH.md)."""
    assert _reference_body(body) == old
    assert _new_body(body) == new
