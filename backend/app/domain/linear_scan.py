"""Linear `finditer` / `search` / `sub` for a pattern whose failed attempts can be skipped (PRE-02, round 5).

`re` retries a pattern at every position. For a pattern such as `\\bsk-(?=[0-9A-Za-z_-]*\\d)[0-9A-Za-z_-]{20,}` an
attempt reads the whole run after the start, so `sk-sk-sk-…` costs O(n²) and holds the GIL — the whole backend waits.
Such a pattern has a property that makes most of those attempts useless: an attempt that FAILS at `s` decides every
start before `reach(text, s)` too — all of them fail the same way (for `sk-`: their run is a tail of the same run).

`SkipScan` therefore tries the pattern only where `start` finds a possible beginning, and after a failure jumps to
`reach`. It returns exactly the matches of `pattern.finditer` (the same `re.Match` objects, from `pattern.match` at the
same positions) as long as `start` finds every position where a match may begin and `reach` is sound. Each user of
`SkipScan` states why both hold for its pattern; the differential tests compare it with the plain pattern.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from typing import Protocol


class Scanner(Protocol):
    """What the text checks need from a pattern: `re.Pattern[str]` and `SkipScan` both are one."""

    def search(self, string: str, /) -> re.Match[str] | None: ...

    def finditer(self, string: str, /) -> Iterator[re.Match[str]]: ...

    def sub(self, repl: Callable[[re.Match[str]], str], string: str, /) -> str: ...


class SkipScan:
    """`pattern`, tried only at the positions `start` finds; after a failure at `s` no start before `reach(text, s)`."""

    def __init__(
        self, pattern: re.Pattern[str], *, start: re.Pattern[str], reach: Callable[[str, int], int]
    ) -> None:
        self.pattern = pattern
        self._start = start
        self._reach = reach

    def finditer(self, string: str, /) -> Iterator[re.Match[str]]:
        pos = 0
        while (candidate := self._start.search(string, pos)) is not None:
            at = candidate.start()
            match = self.pattern.match(string, at)
            if match is not None:
                yield match
                pos = match.end() if match.end() > at else at + 1
            else:
                pos = max(at + 1, self._reach(string, at))

    def search(self, string: str, /) -> re.Match[str] | None:
        return next(self.finditer(string), None)

    def sub(self, repl: Callable[[re.Match[str]], str], string: str, /) -> str:
        pieces: list[str] = []
        last = 0
        for match in self.finditer(string):
            pieces += [string[last : match.start()], repl(match)]
            last = match.end()
        return "".join(pieces) + string[last:] if pieces else string


def run_end(run: re.Pattern[str], offset: int) -> Callable[[str, int], int]:
    """`reach` for a pattern that reads one maximal run of `run` (a `[…]*` pattern) from `offset` after its start."""

    def reach(text: str, at: int) -> int:
        found = run.match(text, min(len(text), at + offset))
        return found.end() if found else at + 1

    return reach
