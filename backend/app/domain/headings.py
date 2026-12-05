"""Markdown headings («# Раздел», «## Раздел ##») recognised in linear time.

Every reader of headings used to run a regular expression of the family `^(#{a,b})\\s+(.+?)\\s*$` — the ATX form adds
`#*\\s*` for closing hashes. On a line such as `# a` + N blanks + `b` the lazy group stops at every blank and the tail
rescans the blank run: O(N²), and O(N³) for the ATX form, inside one C call that holds the GIL. N = 2000 stopped the
whole backend for seconds (PRE-02, M12 re-audit #3); a 512 KB document makes it minutes. `atx_heading` and
`line_heading` return exactly those expressions' answers for one line, computed with a few `str` scans; the body
readers go line by line (only "\\n" ends a line, as `^`/`$` did).

One documented difference from the old MULTILINE scans of a body: `\\s` could cross a line end, so a line made only of
«#» and blanks borrowed the NEXT line as its heading text, and (ATX) an empty heading after another heading was
swallowed. Each line is judged alone now, as Markdown does (docs/ENTITY_GRAPH.md).
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
from dataclasses import dataclass

ATX_LEVELS = range(1, 7)


@dataclass(frozen=True, slots=True)
class Heading:
    level: int  # the number of leading «#»
    # exactly the old expression's heading group: from the first non-blank after the hashes, before the trailing blanks
    # (and, ATX, the closing «#»); not stripped — a line of only hashes and blanks gives its last blank
    raw: str
    end: int  # where `raw` ends in the line

    @property
    def text(self) -> str:
        return self.raw.strip()


def _heading(line: str, levels: Collection[int], closing: bool) -> Heading | None:
    level = len(line) - len(line.lstrip("#"))
    if level not in levels or level == len(line) or not line[level].isspace():
        return None  # fewer hashes never help: the character after them is «#», not a blank
    start = len(line) - len(line[level:].lstrip())  # the first non-blank after the hashes and their blanks
    if start == len(line):
        # only blanks after the hashes: `\s+` gives the last one back to the lazy group — an empty heading
        return Heading(level, line[-1], len(line)) if len(line) - level >= 2 else None
    # the lazy group ends where only blanks (ATX: blanks, closing «#», blanks) remain — one character at least.
    # `\s` of `re` is `str.isspace`, the set `str.strip` removes.
    tail = line.rstrip()
    end = max(start + 1, len(tail.rstrip("#").rstrip()) if closing else len(tail))
    return Heading(level, line[start:end], end)


def atx_heading(line: str) -> Heading | None:
    """`^(#{1,6})\\s+(.+?)\\s*#*\\s*$` on one line (no line break inside): the heading, or None."""
    return _heading(line, ATX_LEVELS, closing=True)


def line_heading(line: str, levels: Collection[int]) -> Heading | None:
    """`^(#{a,b})\\s+(.+?)\\s*$` on one line (no line break inside), `levels` = {a..b}: no closing-«#» rule."""
    return _heading(line, levels, closing=False)


def _scan(body: str, levels: Collection[int], closing: bool) -> Iterator[tuple[int, Heading]]:
    offset = 0
    for line in body.split("\n"):
        if line.startswith("#") and (heading := _heading(line, levels, closing)) is not None:
            yield offset, heading
        offset += len(line) + 1


def atx_headings(body: str) -> Iterator[tuple[int, Heading]]:
    """(offset of the line in `body`, heading) for every ATX heading line, in order."""
    return _scan(body, ATX_LEVELS, closing=True)


def line_headings(body: str, levels: Collection[int]) -> Iterator[tuple[int, Heading]]:
    """(offset of the line in `body`, heading) for every `^#{a,b}\\s+(.+?)\\s*$` line, in order."""
    return _scan(body, levels, closing=False)
