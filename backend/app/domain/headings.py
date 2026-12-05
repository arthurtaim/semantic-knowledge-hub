"""Markdown ATX headings («# Раздел») recognised in linear time.

Every reader of headings used to run `^(#{1,6})\\s+(.+?)\\s*#*\\s*$`. On a line such as `# a` + N blanks + `b` that
expression backtracks cubically inside one C call that holds the GIL — N = 2000 stopped the whole backend for seconds
(PRE-02, M12 re-audit #3). `atx_heading` returns exactly that expression's answer for one line, computed with a few
`str` scans; `atx_headings` reads a body line by line (only "\\n" ends a line, as `^`/`$` did).

One documented difference from the old MULTILINE scan of a body: its `\\s` could cross a line end, so a line made only
of «#» and blanks borrowed the NEXT line as its heading text, and an empty heading after another heading was swallowed.
Each line is judged alone now, as Markdown does (docs/ENTITY_GRAPH.md).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

MAX_LEVEL = 6


@dataclass(frozen=True, slots=True)
class Heading:
    level: int  # the number of leading «#», 1..6
    # exactly group 2 of the old expression: the text before the closing «#» and blanks, not stripped
    raw: str

    @property
    def text(self) -> str:
        return self.raw.strip()


def atx_heading(line: str) -> Heading | None:
    """The heading on one line (no line break inside), or None. `\\s` of `re` is `str.isspace`, as in `str.strip`."""
    level = len(line) - len(line.lstrip("#"))
    if not 1 <= level <= MAX_LEVEL or level == len(line) or not line[level].isspace():
        return None
    start = len(line) - len(line[level:].lstrip())  # the first non-blank after the hashes and their blanks
    if start == len(line):
        # only blanks after the hashes: `\s+` gives the last one back to the lazy group — an empty heading
        return Heading(level, line[-1]) if len(line) - level >= 2 else None
    # the lazy group ends where the rest is only blanks, closing «#» and blanks — but it takes one character at least
    end = max(start + 1, len(line.rstrip().rstrip("#").rstrip()))
    return Heading(level, line[start:end])


def atx_headings(body: str) -> Iterator[tuple[int, Heading]]:
    """(offset of the line in `body`, heading) for every heading line, in order."""
    offset = 0
    for line in body.split("\n"):
        if line.startswith("#") and (heading := atx_heading(line)) is not None:
            yield offset, heading
        offset += len(line) + 1
