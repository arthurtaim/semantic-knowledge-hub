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
from itertools import pairwise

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


# --- clauses and the roles of the names in one clause (M13 claims and, since M13.1 R6.1, M12 frequency_mismatch/1) ---

# A clause boundary: «;», or a comma before a contrastive / relative conjunction («, а также» and «, но и» coordinate).
_CLAUSE_BREAK_RE = re.compile(
    r"(?i)\s*;\s*|,\s*(?=(?:а(?!\s+также)|но(?!\s+и(?![\w-]))|однако|тогда\s+как|в\s+то\s+время\s+как|где|"
    r"котор\w+|whereas|while|but|which|where)(?![\w-]))"
)
_COORDINATION_RE = re.compile(r"(?i)\s*(?:,\s*)?(?:(?:и|and|&)\s+)?")


def clauses(text: str) -> list[str]:
    """The clauses of one sentence: a value stated in one clause belongs to that clause's subject."""
    return [c for c in _CLAUSE_BREAK_RE.split(text) if c.strip()]


def coordinated(clause: str, keys: Sequence[re.Match[str]]) -> bool:
    """The names are a coordinated list («A и B», «A, B and C»): they share what the clause states."""
    return all(_COORDINATION_RE.fullmatch(clause[a.end() : b.start()]) for a, b in pairwise(keys))


def roles(clause: str, name_re: re.Pattern[str]) -> tuple[list[re.Match[str]], tuple[str, ...]]:
    """(the FREE names of the clause — each once, in order —, the names a relation word governs: mentions).

    The clause's subject is its only free name, or several free names when they are `coordinated`; any other set of
    free names is an ambiguous subject — the caller must not pick one."""
    found = list(name_re.finditer(clause))
    governed_at = governed(clause, [m.span() for m in found])
    free: list[re.Match[str]] = []
    for name in found:
        if name.start() not in governed_at and all(k.group(0) != name.group(0) for k in free):
            free.append(name)
    mentions = tuple(dict.fromkeys(m.group(0) for m in found if m.start() in governed_at))
    return free, mentions


_RELATIVE_RE = re.compile(r"(?i)\s*(?:где|котор\w+|which|where)(?![\w-])")


def relative(clause: str) -> bool:
    """A relative clause («…, который …», «…, где …», «…, which …») is about a name of the clause before it (the
    antecedent): an identifier of its own is then not safely its subject — «SYN-A, который обновляется ежечасно,
    передаёт данные в SYN-B» states nothing about SYN-B's frequency."""
    return _RELATIVE_RE.match(clause) is not None


def elliptical(parts: Sequence[tuple[bool, bool]]) -> bool:
    """(states a value, names something) per clause of a sentence → True when a value is stated with no name at all
    while another clause states a value too: the unnamed value may belong to any subject of the sentence («SYN-A …
    ежечасно в будни, а ежедневно — в выходные»), so no value of the sentence has a safe subject. A relative clause
    names its antecedent (the caller counts it as naming when the clause before it has a free name)."""
    stating = [names for value, names in parts if value]
    return len(stating) > 1 and not all(stating)


def subjects(clause: str, free: Sequence[re.Match[str]]) -> list[str]:
    """The subject names of a clause with these free names; empty when there is none or it is ambiguous."""
    if len(free) == 1 or (free and coordinated(clause, free)):
        return [k.group(0) for k in free]
    return []
