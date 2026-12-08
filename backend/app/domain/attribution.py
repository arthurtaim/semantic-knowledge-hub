r"""Relation words that make a name a MENTION, not the subject or an endpoint of a statement (M13.1-CLAIM-ATTRIBUTION).

ONE definition for the typed claims of the assistant (`app/orchestration/claims.py`), M12 frequency_mismatch
(`app/services/quality_review.py`) and the M10 relation rules (`app/services/relationship_discovery/extract.py`): in
«A обновляется ежечасно вместо B», «C writes into D instead of E», «Unlike Q, R writes …», «… и тем самым противоречит
описанию H», «Согласно регламенту X, …» the sentence names B, E, Q, H and X but states nothing about them — the value or
the relation belongs to another name.

The role of a name depends on the word before it (audit remediation AUD-02):
- an OBJECT word — comparison, substitution, contradiction, an explicit reference («вместо», «в отличие от»,
  «противоречит», «заменяет» (the verb only), «см.», «ссылается на», «instead of», «unlike», «replaces», «cf.» …) —
  governs the FIRST name after it in the same span (at most `MAX_GOVERN_WORDS` words between: «противоречит
  утверждённому расписанию H»), and the names joined to that one by a conjunction («вместо B и C»);
- a SOURCE word — the origin of the information («согласно», «по данным», «according to», «как описано в», «see» in
  the reference position …) — governs a name only as its direct complement («согласно X», «по данным [[X]]»), as the
  name of a document noun («согласно регламенту X», «according to the runbook X») or when the source phrase is set
  off («По данным мониторинга X, …», «… согласно расписанию X.»). Otherwise («По данным мониторинга X обновляется …»)
  the name is PENDING: `roles` makes it a mention only when another name of the clause can be the subject;
- the noun or adjective of replacing («замена», «заменённый», «replacement») governs nothing.
A name is never governed across a comma, a semicolon or a closing parenthesis («Согласно X, набор A …» — A is the
subject; «A (see below) writes into B»). A WikiLink is only syntax: `[[B]]` and `B` are the same name.

Cost (audit remediation AUD-01): linear in the text. Every pattern is unambiguous (no two quantifiers can share the
same characters, PRE-02) and a run of whitespace is taken possessively (`\s*+`, Python ≥ 3.11), so a failed match does
not give it back character by character. The stretch before a name that a relation word may govern it across (`_Reach`)
is read ONCE per name, however many relation words precede the name — even inside one long token («вместо/вместо/…»);
each relation word is then checked in O(log n). Every coordinated chain is walked once; de-duplication uses sets.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import deque
from collections.abc import Sequence
from itertools import pairwise

_OBJECT_WORDS = (
    r"вместо|взамен|в\s+отличие\s+от|противореч\w*|расход\w*\s+с|отлича\w*\s+от|"
    # the VERB of replacing: «A заменяет B», «A заменил B», «A, заменивший B», «A заменяется B», «A заменён на B»
    r"замен(?:я(?:ет|ют|ть|л[аио]?|я|ющ\w*|вш\w*)|и(?:т|ть|л[аио]?|в|вш\w*)|ят)(?:ся|сь)?|замен[её]н[аоы]?\s+на|"
    r"см\.|ссыла\w*\s+на|ссылк\w*\s+на|"
    r"instead\s+of|rather\s+than|unlike|as\s+opposed\s+to|contradict\w*|conflicts?\s+with|differs?\s+from|"
    r"replac(?:es|ing)|replaced\s+by|supersed(?:es|ing)|superseded\s+by|cf\."
)
_SOURCE_WORDS = (
    r"согласно|по\s+данным|according\s+to|as\s+(?:stated|described|defined)\s+in|"
    r"(?:указан|описан|зафиксирован|определ[её]н)\w*\s+в|как\s+(?:и\s+)?в|смотр(?:и|ите)(?:\s+также)?|"
    # «see» only where a reference stands — the start, after a bracket or punctuation — not «operators see X»
    r"(?:^|(?<=[(\[;:,.!?])|(?<=[(\[;:,.!?]\s))see(?:\s+also)?"
)
# `(?=\w)`: every relation word starts with a letter — a position in a run of spaces or punctuation fails at once
RELATION_WORD_RE = re.compile(
    rf"(?i)(?<![\w-])(?=\w)(?:(?P<object>{_OBJECT_WORDS})|(?P<source>{_SOURCE_WORDS}))(?![\w-])"
)
MAX_GOVERN_WORDS = 3
# a word of the gap between a relation word and the name it governs: no whitespace, comma or semicolon; a bracket only
# as a balanced pair with none of them inside («(SYN)»). The two alternatives start with different characters.
_TOKEN_RE = re.compile(r"(?:[^\s,;()]|\([^\s,;()]*\))+")
_BRACKET_RE = re.compile(r"[()]")
_JOIN_RE = re.compile(r"(?i)\s*+(?:,\s*+)?(?:и|или|and|or)\s++")
_WORD_RE = re.compile(r"\w+")
# a document noun whose name a source word governs: «согласно регламенту X», «описано в документе X», «the runbook X»
_DOCUMENT_NOUN_RE = re.compile(
    r"(?i)(?:документ|регламент|спецификаци|решени|инструкци|описани|отч[её]т|страниц|политик|стандарт|справочник|"
    r"глоссари|заметк|раздел|положени|методик|требовани|соглашени|приказ|схем|карт[аеуы])\w*|"
    r"(?:document|doc|spec|specification|decision|adr|runbook|page|policy|standard|report|note|regulation|guide|"
    r"guideline|section|glossary|map|record)s?"
)
_CLOSERS_RE = re.compile(r"[\s\])»\"'”]*+")
_SET_OFF = frozenset(",;.:!?")


def _chain(text: str, names: Sequence[tuple[int, int]], i: int, ends: dict[int, int]) -> int:
    """The index of the last name joined to names[i] by a conjunction («B и C или D»). Heads come in text order, so a
    head is either inside a chain walked before (memoised in `ends`) or after it: every gap is read once."""
    if i in ends:
        return ends[i]
    j = i
    while j + 1 < len(names) and _JOIN_RE.fullmatch(text, names[j][1], names[j + 1][0]):
        j += 1
    for k in range(i, j + 1):
        ends[k] = j
    return j


class _Reach:
    """The stretch before one name across which a relation word governs it: at most MAX_GOVERN_WORDS words and the
    whitespace around them, no comma, semicolon or unbalanced bracket. Read once per name (O(the stretch from the name
    before)); a relation word ending at `p` then governs the name iff `reaches(p)` — in O(log n)."""

    def __init__(self, text: str, start: int, head: int) -> None:
        last = deque(_TOKEN_RE.finditer(text, start, head), maxlen=MAX_GOVERN_WORDS + 1)
        pos, k = head, len(last)
        while True:
            prev = last[k - 1].end() if k else start
            between = text[prev:pos]
            if between.strip():  # a comma, a semicolon or an unbalanced bracket: the gap must start after it
                self.low = prev + len(between.rstrip())
                break
            if not k or len(last) - k == MAX_GOVERN_WORDS:
                self.low = (
                    prev  # the gap may start inside or after the word before (at most MAX words follow)
                )
                break
            k -= 1
            pos = last[k].start()
        # inside the stretch every bracket belongs to a balanced pair of its word: a gap starting between such a pair
        # starts with «…)», which no word can
        self.brackets = [(m.start(), m.group()) for m in _BRACKET_RE.finditer(text, self.low, head)]
        self.at = [b for b, _ in self.brackets]
        tail = deque(_WORD_RE.finditer(text, self.low, head), maxlen=1)
        self.last_word: re.Match[str] | None = tail[0] if tail else None

    def reaches(self, p: int) -> bool:
        """The gap from `p` (the end of a relation word) to the name is at most MAX_GOVERN_WORDS words, nothing else."""
        if p < self.low:
            return False
        i = bisect_left(self.at, p)
        return not i or self.brackets[i - 1][1] != "("

    def direct_or_document(self, p: int) -> bool:
        """The source word's complement is the name itself (no word between) or a document noun right before it."""
        word = self.last_word
        return word is None or word.start() < p or _DOCUMENT_NOUN_RE.fullmatch(word.group(0)) is not None


def _set_off(text: str, end: int) -> bool:
    """The name (or its chain) ends the source phrase: a comma, a clause end or the end of the text follows."""
    after = _CLOSERS_RE.match(text, end).end()  # type: ignore[union-attr]  # matches the empty string at least
    return after == len(text) or text[after] in _SET_OFF


def governance(text: str, names: Sequence[tuple[int, int]]) -> tuple[set[int], set[int]]:
    """(start offsets of the names a relation word governs, start offsets of the PENDING names — after a source word,
    neither its complement, nor a document's name, nor set off). `names`: spans in `text`, sorted, not overlapping."""
    definite: set[int] = set()
    pending: set[int] = set()
    starts = [a for a, _ in names]
    ends: dict[int, int] = {}
    heads: dict[int, list[re.Match[str]]] = {}  # the index of the next name → the relation words before it
    for word in RELATION_WORD_RE.finditer(text):
        i = bisect_left(starts, word.end())
        if i >= len(names):
            break
        heads.setdefault(i, []).append(word)
    for i, words in heads.items():  # in text order
        if names[i][0] in definite:
            continue  # governed already, with its chain
        reach = _Reach(text, names[i - 1][1] if i else 0, names[i][0])
        words = [w for w in words if reach.reaches(w.end())]
        if not words:
            continue  # a comma, a bracket or more than MAX_GOVERN_WORDS words before the name
        j = _chain(text, names, i, ends)
        chain = {names[k][0] for k in range(i, j + 1)}
        if (
            any(w.group("object") is not None for w in words)
            or any(reach.direct_or_document(w.end()) for w in words)
            or _set_off(text, names[j][1])
        ):
            definite |= chain
        else:
            pending |= chain
    return definite, pending - definite


def governed(text: str, names: Sequence[tuple[int, int]]) -> set[int]:
    """Start offsets of the names (`names`: their spans in `text`, sorted, not overlapping) that a relation word governs.
    A pending name (see `governance`) is not governed: in a relation sentence it is an endpoint as before M13.1."""
    return governance(text, names)[0]


# --- clauses and the roles of the names in one clause (M13 claims and, since M13.1 R6.1, M12 frequency_mismatch/1) ---

# A clause boundary: «;», or a comma before a contrastive / relative conjunction («, а также» and «, но и» coordinate).
# The whitespace before «;» is matched only from the start of its run: from inside a run `\s*;` would rescan the rest of
# the run at every position (quadratic, AUD-01).
_CLAUSE_BREAK_RE = re.compile(
    r"(?i)(?:(?<!\s)\s++)?;\s*|,\s*(?=(?:а(?!\s+также)|но(?!\s+и(?![\w-]))|однако|тогда\s+как|в\s+то\s+время\s+как|где|"
    r"котор\w+|whereas|while|but|which|where)(?![\w-]))"
)
_COORDINATION_RE = re.compile(r"(?i)\s*+(?:,\s*+)?(?:(?:и|and|&)\s++)?")


def clauses(text: str) -> list[str]:
    """The clauses of one sentence: a value stated in one clause belongs to that clause's subject."""
    return [c for c in _CLAUSE_BREAK_RE.split(text) if c.strip()]


def coordinated(clause: str, keys: Sequence[re.Match[str]]) -> bool:
    """The names are a coordinated list («A и B», «A, B and C»): they share what the clause states."""
    return all(_COORDINATION_RE.fullmatch(clause[a.end() : b.start()]) for a, b in pairwise(keys))


def _unique(names: Sequence[re.Match[str]]) -> list[re.Match[str]]:
    seen: set[str] = set()
    out: list[re.Match[str]] = []
    for name in names:
        if name.group(0) not in seen:
            seen.add(name.group(0))
            out.append(name)
    return out


def roles(clause: str, name_re: re.Pattern[str]) -> tuple[list[re.Match[str]], tuple[str, ...]]:
    """(the FREE names of the clause — each once, in order —, the names a relation word governs: mentions).

    The clause's subject is its only free name, or several free names when they are `coordinated`; any other set of
    free names is an ambiguous subject — the caller must not pick one. A PENDING name (after a source word, see
    `governance`) is a mention when the other free names are a subject without it («По данным мониторинга SYN-MON-001
    набор SYN-A …»), and the subject when it is the only free name («По данным мониторинга SYN-A обновляется …»)."""
    found = list(name_re.finditer(clause))
    definite, pending = governance(clause, [m.span() for m in found])
    loose = [m for m in found if m.start() not in definite]
    free = _unique(loose)
    demoted: set[int] = set()
    if pending and len(free) > 1 and not coordinated(clause, free):
        rest = _unique([m for m in loose if m.start() not in pending])
        if rest and (len(rest) == 1 or coordinated(clause, rest)):
            kept = {m.group(0) for m in rest}
            demoted = {m.start() for m in loose if m.group(0) not in kept}
            free = rest
    mentions = tuple(
        dict.fromkeys(m.group(0) for m in found if m.start() in definite or m.start() in demoted)
    )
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
