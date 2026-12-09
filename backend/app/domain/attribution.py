"""Relation words that make a name a MENTION, not the subject or an endpoint of a statement (M13.1-CLAIM-ATTRIBUTION).

ONE definition for the typed claims of the assistant (`app/orchestration/claims.py`) and the M10 relation rules
(`app/services/relationship_discovery/extract.py`): in «A обновляется ежечасно вместо B», «C writes into D instead of
E», «Unlike Q, R writes …», «… и тем самым противоречит описанию H», «Согласно регламенту X, …» the sentence names B, E,
Q, H and X but states nothing about them — the value or the relation belongs to another name.

A relation word governs the FIRST name after it in the same comma-free span (at most `MAX_GOVERN_WORDS` words between:
«противоречит утверждённому расписанию H»), and the names joined to that one by a conjunction («вместо B и C»). A name
is never governed across a comma: «Согласно X, набор A …» — A is the subject. A WikiLink is only syntax: `[[B]]` and `B`
are the same name. Patterns are linear (no nested quantifiers; PRE-02).
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Sequence

RELATION_WORD_RE = re.compile(
    r"(?i)(?<![\w-])(?:вместо|взамен|в\s+отличие\s+от|противореч\w*|расход\w*\s+с|отлича\w*\s+от|замен\w*|"
    r"согласно|по\s+данным|см\.|смотр\w*|ссыла\w*\s+на|ссылк\w*\s+на|как\s+(?:и\s+)?в|"
    r"(?:указан|описан|зафиксирован|определ[её]н)\w*\s+в|instead\s+of|rather\s+than|unlike|as\s+opposed\s+to|"
    r"contradict\w*|conflicts?\s+with|differs?\s+from|replac\w*|supersed\w*|according\s+to|see|cf\.|"
    r"as\s+(?:stated|described|defined)\s+in)(?![\w-])"
)
MAX_GOVERN_WORDS = 3
_GAP_RE = re.compile(r"[^,;]*")
_JOIN_RE = re.compile(r"(?i)\s*,?\s*(?:и|или|and|or)\s+")


def governed(text: str, names: Sequence[tuple[int, int]]) -> set[int]:
    """Start offsets of the names (`names`: their spans in `text`, sorted, not overlapping) that a relation word governs."""
    out: set[int] = set()
    starts = [a for a, _ in names]
    for word in RELATION_WORD_RE.finditer(text):
        i = bisect_left(starts, word.end())
        if i >= len(names):
            break
        gap = text[word.end() : names[i][0]]
        if not _GAP_RE.fullmatch(gap) or len(gap.split()) > MAX_GOVERN_WORDS:
            continue
        out.add(names[i][0])
        while i + 1 < len(names) and _JOIN_RE.fullmatch(text, names[i][1], names[i + 1][0]):
            i += 1
            out.add(names[i][0])
    return out
