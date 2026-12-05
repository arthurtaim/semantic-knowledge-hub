"""Sentences of a Markdown body for M12-G3 «Проверка качества» (DEF-M12-003/004, docs/DOCUMENT_QUALITY_REVIEW.md §1).

ONE deterministic segmenter serves both the frequency rule (`frequency_mismatch/1`) and the server's verification of
model quotes, so a negation or a condition is judged on the same sentence the person is shown:

1. Blocks. Consecutive lines of a paragraph join into one text (a soft wrap is a space), and so do the continuation lines
   of a list item (indented or «lazy»). A block never crosses a blank line, an ATX heading, the start of another list
   item, a table row (`|…`), an HTML comment line, a thematic break or a code fence (the fenced lines are no text at
   all). Consecutive blockquote lines (`> …`) form their own blocks, segmented the same way without the markers.
   Whitespace is normalised (one space), list and blockquote markers are dropped — this is the text the person sees.
2. Sentences. Inside a paragraph, a list item or a blockquote a sentence ends at `.`, `!`, `?` or `…` (closing quotes or
   brackets stay with it) followed by a space and a capital letter or a digit (an opening quote, bracket, `*`, `_` or
   `` ` `` may stand between). The period of a known abbreviation never ends it («см.», «т.е.», «напр.», «п.», «ст.»,
   «e.g.», «i.e.», «cf.», «Dr.», …); the abbreviations that can also close a sentence («и т.д.», «и т.п.», «и др.»,
   «г.», «тыс.», «etc.», …) end it only before an ordinary capitalised word — never before an identifier written in
   capitals (`DATASET-DEMO`) or a number. A heading, a table row or an HTML comment line is one unit.

3. Structured tables (DEF-M12-017). A valid ```skh-table block is not code for the review: each of its cells is one
   unit of kind `table_row` holding the cell's plain text — the same projection full-text search indexes
   (`app.domain.markdown.cell_plain`, top-level cells in reading order, `merged_from` originals left out) — on the body
   line where the cell's text is written. Its JSON (keys, ids, positions) is never text. An invalid block stays code.

`app.domain.text.split_sentences` (search answers, safety, the G2 preview) is NOT this segmenter and is left unchanged.
Everything here is linear in the length of the body.
"""

from __future__ import annotations

import bisect
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal

from app.domain.headings import atx_heading
from app.domain.markdown import cell_plain, structured_blocks

BlockKind = Literal["paragraph", "list_item", "quote", "heading", "table_row", "html"]
# what can carry a claim of the rules; what is split into sentences (a heading, a row, a comment line is one unit)
PROSE_KINDS: frozenset[BlockKind] = frozenset({"paragraph", "list_item"})
_SPLIT_KINDS: frozenset[BlockKind] = frozenset({"paragraph", "list_item", "quote"})

FENCE_RE = re.compile(r"^\s*(```|~~~)")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|(\d{1,9})[.)])(?:[ \t]+|$)")
_BREAK_RE = re.compile(r"^ {0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,}|=+[ \t]*)$")
_QUOTE_MARKERS_RE = re.compile(r"^\s*(?:>[ \t]?)+")
_QUOTE_LEADING_MARKER_RE = re.compile(r"^(?:(?:>\s?)+|(?:[-*+]|\d{1,9}[.)])\s+)")

# a sentence end: terminal punctuation, then the closing quotes / brackets that belong to it
_END_RE = re.compile(r"[.!?…]+[»\"”’')\]]*")
_OPENERS = frozenset("\"«„“‘'([*_`")
_MAX_OPENERS = 4

# Abbreviations, matched on the text up to and including their final period; never preceded by a letter. Case matters:
# «п.», «ч.», «p.» are lower-case only, so «модуль B.» or «шаг P.» still end a sentence.
_NEVER_END = (
    r"[сС]м|[сС]р|[нН]апр|[пП]рим|[рР]ис|[тТ]абл|[сС]тр|[гГ]л|[рР]азд|[пП]рил|пп?|ст|ч|[пП]роф|[дД]оц|[аА]кад|"
    r"[тТ]\.\s?[екнчо]|"  # т.е., т.к., т.н., т.ч. (в т.ч.), т.о.
    # languages and common short forms of documents and organisations (re-audit NEW-3: «англ.», «ок.», «отд.»)
    r"[аА]нгл|[нН]ем|[фФ]р|[фФ]ранц|[лЛ]ат|[гГ]реч|[иИ]сп|[иИ]тал|[яЯ]п|[оО]к|[оО]тд|[уУ]пр|[дД]еп|[пП]одр|"
    r"[уУ]л|[оО]бл|[рР]есп|[мМ]ин|[мМ]акс|[вВ]кл|[иИ]скл|[сС]окр|[уУ]сл|[оО]бщ|[пП]ер|[вВ]ып|[вВ]ер|[рР]ед|[иИ]зд|"
    # one lower-case letter: «с.», «р.», «м.», «ж.» are abbreviations, never a sentence's last word («г.» and the «д» of
    # «т. д.» may end a sentence — they are in _MAY_END below; «я» is a word that ends sentences, re-audit #2 R2-03)
    r"(?<!\.)[абвеж-юё]|"
    r"[eE]\.\s?g|[iI]\.\s?e|[cC]f|vs|[vV]iz|[aA]pprox|[iI]ncl|[eE]xcl|[fF]igs?|[sS]ecs?|[cC]h|pp?|[vV]ol|"
    r"Mrs?|Ms|Dr|Prof|No|Nos|[dD]ept|[eE]st|[eE]q|[rR]ef|[sS]t|[aA]ve"
)
_MAY_END = r"[тТ]\.\s?[дп]|др|пр|гг?|тыс|млн|млрд|руб|кв|[eE]tc|et\s+al"
_NEVER_END_RE = re.compile(rf"(?<![^\W\d_])(?:{_NEVER_END})\.$")
_MAY_END_RE = re.compile(rf"(?<![^\W\d_])(?:{_MAY_END})\.$")
_ABBREVIATION_WINDOW = 12  # the longest abbreviation above, with its spaces, fits


def normalize(text: str) -> str:
    """One space between words, nothing at the ends: how a block's text and a quote are compared."""
    return " ".join(text.split())


@dataclass(frozen=True)
class Sentence:
    text: str  # normalised, without list / blockquote markers — what the person sees
    line: int  # the 1-based body line where the sentence starts
    kind: BlockKind


@dataclass(frozen=True)
class Located:
    sentence: Sentence  # the whole sentence(s) the quote was cut from
    quote: str  # the quote as found (normalised; a leading list / blockquote marker dropped)


@dataclass
class _Block:
    kind: BlockKind
    text: str
    starts: list[int]  # offset in `text` where each joined line begins
    lines: list[int]  # the body line of each of those offsets
    _spans: list[tuple[int, int]] | None = field(default=None, repr=False)

    def line_at(self, offset: int) -> int:
        return self.lines[max(0, bisect.bisect_right(self.starts, offset) - 1)]

    def spans(self) -> list[tuple[int, int]]:
        if self._spans is None:
            self._spans = _sentence_spans(self.text) if self.kind in _SPLIT_KINDS else [(0, len(self.text))]
        return self._spans


class _Builder:
    def __init__(self, kind: BlockKind, item: bool = False) -> None:
        self.kind: BlockKind = kind
        self.item = item  # a list item (also inside a blockquote), not a paragraph
        self.parts: list[tuple[int, str]] = []

    def add(self, number: int, text: str) -> None:
        self.parts.append((number, text))

    def build(self) -> _Block | None:
        text, starts, lines = "", [], []
        for number, part in self.parts:
            words = normalize(part)
            if not words:
                continue
            if text:
                text += " "
            starts.append(len(text))
            lines.append(number)
            text += words
        return _Block(self.kind, text, starts, lines) if text else None


def _blocks(
    lines: list[tuple[int, str]], quoted: bool, out: list[_Block], tables: dict[int, TableBlock] | None = None
) -> None:
    current: _Builder | None = None
    fenced = False

    def flush() -> None:
        nonlocal current
        if current is not None and (block := current.build()) is not None:
            out.append(block)
        current = None

    def single(kind: BlockKind, number: int, text: str) -> None:
        flush()
        builder = _Builder("quote" if quoted else kind)
        builder.add(number, text)
        if (block := builder.build()) is not None:
            out.append(block)

    i = 0
    while i < len(lines):
        number, text = lines[i]
        i += 1
        if fenced:
            fenced = not FENCE_RE.match(text)
            continue
        if FENCE_RE.match(text):
            flush()
            if tables and (table := tables.get(number)) is not None:
                for line, cell in table.cells:  # each cell is one unit; the JSON is never text (DEF-M12-017)
                    single("table_row", line, cell)
                while i < len(lines) and lines[i][0] <= table.end:
                    i += 1
                continue
            fenced = True
            continue
        stripped = text.strip()
        if not stripped or _BREAK_RE.match(text):
            flush()
            continue
        if atx_heading(text) is not None:  # linear: the old expression was cubic on a blank run (RA3-01)
            single("heading", number, text)
            continue
        if stripped.startswith("|"):
            single("table_row", number, text)
            continue
        if stripped.startswith("<!--"):
            single("html", number, text)
            continue
        if stripped.startswith(">"):
            flush()
            inner = [(number, _QUOTE_MARKERS_RE.sub("", text, count=1))]
            while i < len(lines) and lines[i][1].lstrip().startswith(">"):
                inner.append((lines[i][0], _QUOTE_MARKERS_RE.sub("", lines[i][1], count=1)))
                i += 1
            _blocks(inner, True, out)  # every marker of a line is stripped at once: no deeper recursion
            continue
        item = _LIST_ITEM_RE.match(text)
        # an ordered item other than «1.» does not interrupt a paragraph (CommonMark): «…в\n2024. году…» is one sentence
        if item and not (current is not None and not current.item and item.group(1) not in (None, "1")):
            flush()
            current = _Builder("quote" if quoted else "list_item", item=True)
            current.add(number, text[item.end() :])
            continue
        if current is None:
            current = _Builder("quote" if quoted else "paragraph")
        current.add(number, text)  # a soft wrap or a list item's continuation line
    flush()


def _starts_sentence(text: str, at: int) -> bool:
    for _ in range(_MAX_OPENERS):
        if at < len(text) and text[at] in _OPENERS:
            at += 1
    return at < len(text) and (text[at].isupper() or text[at].isdigit())


def _ordinary_word(text: str, at: int) -> bool:
    """A capitalised word such as «Набор» or «The» — not an identifier in capitals (`DATASET-DEMO`), a letter or a number."""
    for _ in range(_MAX_OPENERS):
        if at < len(text) and text[at] in _OPENERS:
            at += 1
    return at + 1 < len(text) and text[at].isupper() and text[at + 1].islower()


_BRACKET_RE = re.compile(r"[()]")
_MAX_BRACKET_NOTE = (
    200  # characters from «(» to its «)»: a longer bracket is no aside, its periods end sentences
)


class _Brackets:
    """Where a period sits inside a round bracket that CLOSES within `_MAX_BRACKET_NOTE` characters: such a period
    belongs to the bracketed note («(англ. Data Mart)», «(см. с. 5)»), not to the sentence (re-audit NEW-3). An
    unclosed «(» or a very long bracket keeps nothing together (re-audit #2 R2-02). The pairs are found in ONE pass
    over the text, so a paragraph with a stray «(» stays linear (R2-01: rescanning per period was O(n²))."""

    def __init__(self, text: str) -> None:
        pairs: list[tuple[int, int]] = []
        opened: list[int] = []
        if "(" in text:
            for match in _BRACKET_RE.finditer(text):
                if match.group() == "(":
                    opened.append(match.start())
                elif opened:
                    start = opened.pop()
                    if match.start() - start <= _MAX_BRACKET_NOTE:
                        pairs.append((start, match.start()))
        pairs.sort()
        self._starts: list[int] = []
        self._ends: list[int] = []
        for start, end in pairs:  # merged: a pair nested in another adds nothing
            if self._ends and start < self._ends[-1]:
                self._ends[-1] = max(self._ends[-1], end)
            else:
                self._starts.append(start)
                self._ends.append(end)

    def inside(self, at: int) -> bool:
        index = bisect.bisect_right(self._starts, at) - 1
        return index >= 0 and self._starts[index] < at < self._ends[index]


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = 0
    brackets = _Brackets(text)
    for end in _END_RE.finditer(text):
        after = end.end()
        if after >= len(text) or text[after] != " " or not _starts_sentence(text, after + 1):
            continue
        if text[end.start()] == ".":
            head = text[max(0, end.start() - _ABBREVIATION_WINDOW) : end.start() + 1]
            if _NEVER_END_RE.search(head):
                continue
            if brackets.inside(end.start()):  # «(англ. Data Mart)»: a period inside a closed bracket
                continue
            if _MAY_END_RE.search(head) and not _ordinary_word(text, after + 1):
                continue
        spans.append((start, after))
        start = after + 1
    if start < len(text):
        spans.append((start, len(text)))
    return spans


@dataclass(frozen=True)
class TableBlock:
    """The cells of one valid ```skh-table block: fence lines `start`..`end` (1-based, both fences included)."""

    start: int
    end: int
    cells: tuple[tuple[int, str], ...]  # (body line, plain cell text) in reading order


def table_blocks(body: str) -> dict[int, TableBlock]:
    """Valid structured tables of a body keyed by the 1-based line of their opening fence."""
    out: dict[int, TableBlock] = {}
    if "skh-table" not in body:
        return out
    lines = body.split("\n")
    for block in structured_blocks(body):
        if block.table is None or block.end <= block.start:
            continue
        first, last = block.start + 1, block.end  # 1-based fence lines
        inner = range(first + 1, last)  # 1-based JSON lines
        cells: list[tuple[int, str]] = []
        for cell in block.table.cells:
            text = cell_plain(cell.text)
            if not text:
                continue
            raw = json.dumps(cell.text, ensure_ascii=False)
            where = next((n for n in inner if n - 1 < len(lines) and raw in lines[n - 1]), first + 1)
            cells.append((where, text))
        out[first] = TableBlock(first, last, tuple(cells))
    return out


class SentenceIndex:
    """The blocks and sentences of one body, built once; quotes are located in it without crossing a block."""

    def __init__(self, body: str) -> None:
        self._blocks: list[_Block] = []
        _blocks(list(enumerate(body.splitlines(), start=1)), False, self._blocks, table_blocks(body))
        # block texts are normalised (no newline), so a match in the joined text never spans two blocks
        self._joined = "\n".join(b.text for b in self._blocks)
        self._offsets: list[int] = []
        offset = 0
        for block in self._blocks:
            self._offsets.append(offset)
            offset += len(block.text) + 1

    def sentences(self, kinds: frozenset[BlockKind] | None = None) -> Iterator[Sentence]:
        for block in self._blocks:
            if kinds is not None and block.kind not in kinds:
                continue
            for start, end in block.spans():
                yield Sentence(block.text[start:end], block.line_at(start), block.kind)

    def locate(self, quote: str) -> Located | None:
        """The first place a quote stands verbatim (whitespace-normalised) inside ONE block, with the whole sentence(s)
        it was cut from. A quote that starts with a list or blockquote marker is also looked for without it."""
        wanted = normalize(quote)
        candidates = [wanted]
        if (marker := _QUOTE_LEADING_MARKER_RE.match(wanted)) and marker.end() < len(wanted):
            candidates.append(wanted[marker.end() :])
        for candidate in candidates:
            if not candidate:
                continue
            at = self._joined.find(candidate)
            if at < 0:
                continue
            index = bisect.bisect_right(self._offsets, at) - 1
            block = self._blocks[index]
            begin = at - self._offsets[index]
            finish = begin + len(candidate)
            spans = block.spans()
            first = next(s for s in spans if s[1] > begin)
            last = next(s for s in spans if s[1] >= finish)
            text = block.text[first[0] : last[1]]
            return Located(Sentence(text, block.line_at(first[0]), block.kind), candidate)
        return None
