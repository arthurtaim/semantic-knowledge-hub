"""PRE-02, the whole class: every heading expression of the family `^(#{a,b})\\s+(.+?)\\s*$` and the ID-candidate scan
`[A-Za-z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)+` were quadratic on one long line (a blank run, a run of letters) while
holding the GIL — `missing_sections` (draft validation and «Проверка качества»), template recommendation, Template
Studio, the import title, AI section edits and related-document suggestions. Each is replaced by a linear scan that
gives the old answer; the old expressions are the reference here. Synthetic text only."""

from __future__ import annotations

import contextlib
import itertools
import random
import re
import time

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tests.conftest import PROJECT_ROOT

LIMIT = 0.5  # seconds — the old expressions need seconds on these inputs
LONG = 60_000  # a blank run of one heading line: `missing_sections` took ~8 s on it before PRE-02

OLD_SECTION = re.compile(
    r"^##\s+(.+?)\s*$", re.MULTILINE
)  # templates._HEADING_RE, template_apply, template_studio
OLD_MATCH = re.compile(r"^#{2,3}\s+(.+?)\s*$", re.MULTILINE)  # template_match._HEADING_RE
OLD_TITLE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)  # metadata._title_from
OLD_AI_SECTION = re.compile(r"^(#{2,3})\s+(.+?)\s*$", re.MULTILINE)  # ai_workflows._SECTION_RE
OLD_ID = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)+")  # retrieval.ID_CANDIDATE_RE

LINE_FAMILY = [
    (re.compile(r"^##\s+(.+?)\s*$"), (2,)),
    (re.compile(r"^#\s+(.+?)\s*$"), (1,)),
    (re.compile(r"^#{2,3}\s+(.+?)\s*$"), (2, 3)),
]


def _rng(seed: int) -> random.Random:
    return random.Random(seed)  # noqa: S311 — reproducible test data, not secrets


# --- one line: the same group as the old expressions ---------------------------------------------------------------------


@pytest.mark.parametrize(("pattern", "levels"), LINE_FAMILY, ids=["##", "#", "##-###"])
def test_pre02_line_heading_equals_the_old_expression_exhaustively(
    pattern: re.Pattern[str], levels: tuple[int, ...]
) -> None:
    from app.domain.headings import line_heading

    for size in range(9):
        for chars in itertools.product(["#", " ", "a", "\t"], repeat=size):
            line = "".join(chars)
            match = pattern.match(line)
            heading = line_heading(line, levels)
            got = (heading.raw, heading.end) if heading else None
            assert got == ((match.group(1), match.end(1)) if match else None), repr(line)


@pytest.mark.parametrize(("pattern", "levels"), LINE_FAMILY, ids=["##", "#", "##-###"])
def test_pre02_line_heading_equals_the_old_expression_on_random_lines(
    pattern: re.Pattern[str], levels: tuple[int, ...]
) -> None:
    from app.domain.headings import line_heading

    rng = _rng(7)
    alphabet = ["#", "#", " ", " ", "a", "Б", "\t", "\xa0", "\x0b", "\x0c", "\r", "\x1c", " ", "　", "."]
    for _ in range(20000):
        line = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 20)))
        match = pattern.match(line)
        heading = line_heading(line, levels)
        assert (heading.raw if heading else None) == (match.group(1) if match else None), repr(line)


def test_pre02_atx_heading_end_is_the_old_group_end() -> None:
    from app.domain.headings import atx_heading

    old = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
    for size in range(8):
        for chars in itertools.product(["#", " ", "a", "\t"], repeat=size):
            line = "".join(chars)
            match, heading = old.match(line), atx_heading(line)
            assert (heading.end if heading else None) == (match.end(2) if match else None), repr(line)


# --- bodies: templates, recommendations, the import title, AI section edits ---------------------------------------------


def _bodies(seed: int, count: int) -> list[str]:
    """Random bodies WITHOUT lines made only of «#» and blanks (the documented difference, test_pre02_heading_…)."""
    rng = _rng(seed)
    pieces = [
        "# Заголовок",
        "## Раздел",
        "## Раздел  ",
        "### Подраздел",
        "#### Глубже",
        "##Без пробела",
        "текст",
        "",
        "  ## с отступом",
        "- пункт",
        "## a" + " " * 30 + "b",
        "## x #",
        "## Раздел\r",
        "\t",
        "   ",
        "## Суть",
        "## Подробности",
        "### Суть ###",
        "# Другой заголовок  ",
    ]
    out = []
    for _ in range(count):
        body = "\n".join(rng.choice(pieces) for _ in range(rng.randint(0, 12)))
        out.append(body + ("\n" if rng.random() < 0.5 else ""))
    return out


def _corpus() -> list[str]:
    roots = [PROJECT_ROOT / "fixtures", PROJECT_ROOT / "backend" / "app" / "document_templates"]
    files = sorted(p for root in roots for p in root.rglob("*.md") if p.is_file())
    assert len(files) > 90
    return [p.read_text(encoding="utf-8") for p in files]


def test_pre02_template_sections_and_recommendation_headings_are_the_old_ones() -> None:
    from app.domain.headings import line_headings

    for body in _corpus() + _bodies(11, 3000):
        assert [(o, h.raw) for o, h in line_headings(body, (2,))] == [
            (m.start(), m.group(1)) for m in OLD_SECTION.finditer(body)
        ], repr(body[:200])
        assert [h.text for _, h in line_headings(body, (2, 3))] == [
            h.strip() for h in OLD_MATCH.findall(body)
        ]


def test_pre02_every_template_file_has_the_same_sections() -> None:
    from app.domain.schema import split_frontmatter
    from app.domain.templates import parse_template_text

    files = sorted((PROJECT_ROOT / "backend" / "app" / "document_templates").rglob("*.md"))
    assert len(files) >= 15
    for path in files:
        text = path.read_text(encoding="utf-8")
        old = tuple(m.group(1) for m in OLD_SECTION.finditer(split_frontmatter(text)[1]))
        template = parse_template_text(text)
        assert template.sections == tuple(h for h in old if h not in template.optional_sections), path.name
        assert set(template.optional_sections) <= set(old), path.name


def test_pre02_the_import_title_is_the_old_first_level_one_heading() -> None:
    from app.services.metadata import _title_from

    for body in _corpus() + _bodies(12, 3000):
        match = OLD_TITLE.search(body)
        expected = match.group(1).strip()[:300] if match else None
        if expected is not None:
            assert _title_from(body, None) == expected, repr(body[:200])


def _old_section_text(body: str, heading: str) -> str | None:
    matches = list(OLD_AI_SECTION.finditer(body))
    for i, m in enumerate(matches):
        if m.group(2).strip().casefold() == heading.strip().casefold():
            end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
            return body[m.end() : end].strip("\n")
    return None


def _old_replace_section(body: str, heading: str, new_text: str) -> str:
    matches = list(OLD_AI_SECTION.finditer(body))
    for i, m in enumerate(matches):
        if m.group(2).strip().casefold() == heading.strip().casefold():
            end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
            return body[: m.end()] + "\n" + new_text.strip("\n") + "\n\n" + body[end:].lstrip("\n")
    return body.rstrip("\n") + f"\n\n## {heading}\n{new_text.strip()}\n"


def test_pre02_ai_section_edits_keep_the_exact_old_spacing() -> None:
    """`replace_section` used the old match END (after the trailing blanks and blank lines, before the last break):
    the linear scan reproduces it, so an AI edit of a section produces the same text as before."""
    from app.services.ai_workflows import replace_section, section_text

    rng = _rng(13)
    extra = ["", "\n", "  \n", "\n\n  \n", "\t\n\n"]
    bodies = _corpus() + [
        b.replace("## Суть\n", "## Суть" + rng.choice(["", "  ", "\t"]) + "\n" + rng.choice(extra))
        for b in _bodies(14, 3000)
    ]
    for body in bodies:
        for heading in ("Суть", "Подробности", "Подраздел", "Раздел", "нет такого"):
            assert section_text(body, heading) == _old_section_text(body, heading), (
                repr(body[:200]),
                heading,
            )
            assert replace_section(body, heading, "Новый текст.") == _old_replace_section(
                body, heading, "Новый текст."
            )


# --- ID candidates ------------------------------------------------------------------------------------------------------


def test_pre02_id_candidates_equal_the_old_scan_exhaustively() -> None:
    from app.services.retrieval import id_candidates

    for size in range(7):
        for chars in itertools.product(["a", "Z", "1", "-", ".", "_", "!"], repeat=size):
            text = "".join(chars)
            assert list(id_candidates(text)) == [m.group(0) for m in OLD_ID.finditer(text)], repr(text)


def test_pre02_id_candidates_equal_the_old_scan_on_random_text() -> None:
    from app.services.retrieval import id_candidates

    rng = _rng(17)
    alphabet = [*"aZ19-._ !Яй\n", "SEM", "ARCH", "001", "DEMO-INT-"]
    for _ in range(30000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 30)))
        assert list(id_candidates(text)) == [m.group(0) for m in OLD_ID.finditer(text)], repr(text)
    for body in _corpus():
        assert list(id_candidates(body)) == [m.group(0) for m in OLD_ID.finditer(body)]


# --- the slow inputs are fast now -----------------------------------------------------------------------------------------


def _timed(fn: object, *args: object) -> float:
    started = time.perf_counter()
    # Template Studio refuses a section title over 200 characters (pydantic) — after reading the line, which is timed
    with contextlib.suppress(ValidationError):
        fn(*args)  # type: ignore[operator]
    return time.perf_counter() - started


def test_pre02_missing_sections_is_linear_on_a_long_heading_line() -> None:
    from app.domain.templates import DEFAULT_TEMPLATES_DIR, load_templates, missing_sections

    template = next(iter(load_templates(DEFAULT_TEMPLATES_DIR).values()))
    body = "## a" + " " * LONG + "b\n\nТекст.\n"
    assert _timed(missing_sections, template, body) < LIMIT


def test_pre02_template_tools_are_linear_on_a_long_heading_line() -> None:
    from app.domain.template_apply import split_sections
    from app.domain.template_match import recommend_templates
    from app.domain.template_studio import parse_body
    from app.domain.templates import DEFAULT_TEMPLATES_DIR, load_templates
    from app.services.ai_workflows import replace_section, section_text
    from app.services.metadata import _title_from

    body = "# a" + " " * LONG + "b\n\n## a" + " " * LONG + "b\n\nТекст.\n"
    templates = load_templates(DEFAULT_TEMPLATES_DIR)
    for fn, args in [
        (split_sections, (body,)),
        (recommend_templates, (body, templates)),
        (parse_body, (body,)),
        (section_text, (body, "Суть")),
        (replace_section, (body, "Суть", "Новый текст.")),
        (_title_from, (body, None)),
    ]:
        assert _timed(fn, *args) < LIMIT, fn


def test_pre02_id_candidates_are_linear_on_a_long_run_of_letters() -> None:
    from app.services.retrieval import id_candidates

    for text in ("a" * 300_000 + "!", "a1" * 150_000, "1a" * 150_000 + "-", "SEM-" * 75_000):
        started = time.perf_counter()
        list(id_candidates(text))
        assert time.perf_counter() - started < LIMIT, text[:8]


def test_pre02_checking_a_new_document_with_a_long_heading_line_is_fast(client: TestClient) -> None:
    """Through the API: «Проверить» of a new document runs `missing_sections` on the body (any author)."""
    template = next(t for t in client.get("/api/authoring/templates").json() if t["id"] == "architecture")
    payload = {
        "template_id": "architecture",
        "metadata": {
            "id": template["suggested_id"],
            "title": "Синтетика PRE-02",
            "owner": "semantic-team",
            "tags": ["demo"],
        },
        "body": "# Синтетика PRE-02\n\n## a" + " " * LONG + "b\n\n" + template["skeleton"],
    }
    started = time.perf_counter()
    response = client.post("/api/authoring/check", json=payload)
    elapsed = time.perf_counter() - started
    assert response.status_code == 200, response.text
    assert elapsed < 2.0, elapsed
