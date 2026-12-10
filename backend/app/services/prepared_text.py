"""The prepared text of a document revision, built once and shared (M14.1 PF-03, an extension of PRE-13).

A section is prepared for quoting exactly as before — masked, citation markers neutralised, instruction-like sentences
redacted (`assistant.prepare_passage_text`) — and split into the quotable sentences the specialists and the validator
work with. Before M14.1 every pass re-did that work: the graph specialist re-prepared a 500 KB document up to 24 times
per answer, the validator once per quote, research re-tokenized every sentence for every score; all of it ran in the
event loop, so a neighbour request waited seconds.

Now the work is done once per document revision (an LRU bounded by the characters it holds, keyed by id and revision
and checked against the text itself, so a record never gets another's sentences) and the first preparation of a
revision runs in a worker thread (`prepare`), a bounded number at a time. Derived data — the stems of a sentence, the
first sentence naming an identifier, the normalized text the validator searches — is computed on first use and kept
with the revision. The results are those of the code before M14.1 (an oracle test compares them over the whole
synthetic base).
"""

from __future__ import annotations

import asyncio
import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from app.domain.markdown import section_blocks
from app.domain.models import DocumentRecord
from app.domain.text import stem, tokenize
from app.services import assistant
from app.services.offload import READ_SLOTS

SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+|\n+")
REDACTED = "[фрагмент скрыт"
# a maximal run of word characters and hyphens: an identifier is «named» by a sentence exactly when one of its runs
# equals it (the graph specialist's old boundary regex `(?<![\w-])ID(?![\w-])`)
_RUN = re.compile(r"[\w-]+")
MENTION_POSITIONS = 16  # sentences kept per identifier and revision for `mentioning` (M14.1 GR-08)

MAX_QUOTE_CHARS = 600  # the length of an evidence statement (`EvidenceItem.statement`)
CACHE_CHARS = 24_000_000  # source characters held (≈ 4× in memory): ~48 documents at the 512 KiB maximum

_lock = threading.Lock()
_slots = READ_SLOTS  # the read lane (offload.py): first preparations share its bound with the other reader-side builds
_cache: OrderedDict[tuple[str, str], PreparedDocument] = OrderedDict()
_held = 0


def quotable_sentences(prepared: str) -> list[str]:
    """The sentences of prepared text that may be quoted: long enough, not redacted, not a table row. A «sentence»
    longer than `MAX_QUOTE_CHARS` (a line without a sentence end) is quoted in windows cut at spaces (M14.1 PF-07:
    a one-line 512 KB document gave a 316 KB quote and a 1.6–3.1 MB answer)."""
    out = []
    for raw in SENTENCE_SPLIT.split(prepared):
        sentence = " ".join(raw.split()).strip(" |")
        if (
            len(sentence) >= assistant.MIN_QUOTE_CHARS
            and REDACTED not in sentence
            and not sentence.startswith("|")
        ):
            out.extend(_windows(sentence))
    return out


def _windows(sentence: str) -> list[str]:
    """Consecutive pieces of at most `MAX_QUOTE_CHARS`, cut at a space (an identifier is never split); each piece is
    verbatim text of the sentence."""
    if len(sentence) <= MAX_QUOTE_CHARS:
        return [sentence]
    pieces: list[str] = []
    start = 0
    while start < len(sentence):
        end = start + MAX_QUOTE_CHARS
        if end >= len(sentence):
            pieces.append(sentence[start:])
            break
        cut = sentence.rfind(" ", start, end + 1)
        if cut <= start:
            cut = end  # one «word» longer than a window: cut inside it
        pieces.append(sentence[start:cut])
        start = cut + 1 if sentence[cut : cut + 1] == " " else cut
    return [p.strip() for p in pieces if len(p.strip()) >= assistant.MIN_QUOTE_CHARS]


def term_stems(text: str) -> frozenset[str]:
    """The terms of a text as research scores them: stems, plus hyphenated tokens as they are (identifiers)."""
    tokens = tokenize(text)
    return frozenset({stem(t) for t in tokens} | {t for t in tokens if "-" in t})


def _normalize(text: str) -> str:
    return " ".join(text.split()).casefold()


@dataclass
class PreparedSection:
    heading: str
    text: str
    prepared: str
    sentences: tuple[str, ...]
    _heading_stems: frozenset[str] | None = None
    _stems: list[frozenset[str]] | None = None
    _norm_prepared: str | None = None
    _norm_text: str | None = None

    @property
    def heading_stems(self) -> frozenset[str]:
        if self._heading_stems is None:
            self._heading_stems = term_stems(self.heading)
        return self._heading_stems

    @property
    def stems(self) -> list[frozenset[str]]:
        if self._stems is None:
            self._stems = [term_stems(s) for s in self.sentences]
        return self._stems

    def holds(self, quote: str) -> bool:
        """`assistant.quote_is_verbatim` against the prepared text or the source text, on normalized copies kept."""
        if not self.text:
            return False
        if self._norm_prepared is None:
            self._norm_prepared = _normalize(self.prepared)
            self._norm_text = _normalize(self.text)
        parts = [p.strip().rstrip("…").strip() for p in quote.split(" … ")]
        parts = [_normalize(p) for p in parts if p]
        if not parts:
            return False
        return all(p in self._norm_prepared for p in parts) or all(
            p in (self._norm_text or "") for p in parts
        )


@dataclass
class PreparedDocument:
    document_id: str
    revision: str
    texts: tuple[str, ...]
    sections: tuple[PreparedSection, ...]
    _runs: dict[str, list[tuple[int, int]]] | None = None
    _claims: dict[tuple[int, int], tuple[Any, ...]] = field(default_factory=dict)

    @property
    def size(self) -> int:
        return sum(len(t) for t in self.texts)

    def mentioning(self, identifier: str, accept: Callable[[str], bool] | None = None) -> str | None:
        """The first quotable sentence that names `identifier` as a whole token (document order) and that `accept`
        takes (M14.1 GR-08: a caller refuses a sentence that negates or conditions what it would support). Only the
        first MENTION_POSITIONS sentences naming an identifier are kept per revision: the index stays bounded."""
        if _RUN.fullmatch(identifier) is None:
            wanted = re.compile(rf"(?<![\w-]){re.escape(identifier)}(?![\w-])")
            for section in self.sections:
                for sentence in section.sentences:
                    if wanted.search(sentence) and (accept is None or accept(sentence)):
                        return sentence
            return None
        if self._runs is None:
            runs: dict[str, list[tuple[int, int]]] = {}
            for si, section in enumerate(self.sections):
                for k, sentence in enumerate(section.sentences):
                    for run in dict.fromkeys(_RUN.findall(sentence)):
                        at = runs.setdefault(run, [])
                        if len(at) < MENTION_POSITIONS:
                            at.append((si, k))
            self._runs = runs
        for si, k in self._runs.get(identifier, []):
            sentence = self.sections[si].sentences[k]
            if accept is None or accept(sentence):
                return sentence
        return None

    def section_of(self, quote: str) -> int | None:
        """The index of the first section that holds the quote verbatim (prepared or source text)."""
        for index, section in enumerate(self.sections):
            if section.holds(quote):
                return index
        return None

    def claims(self, si: int, k: int, claims_of: Callable[[str], Iterable[Any]]) -> tuple[Any, ...]:
        """`claims_of` of a sentence, computed once per revision (the typed claims depend on the sentence only)."""
        key = (si, k)
        if key not in self._claims:
            self._claims[key] = tuple(claims_of(self.sections[si].sentences[k]))
        return self._claims[key]


class Stopped(Exception):
    """The caller that started a preparation went away (its deadline, a disconnected client): nothing is kept."""


def _build(
    doc: DocumentRecord, texts: tuple[str, ...], stop: threading.Event | None = None
) -> PreparedDocument:
    sections = []
    for section, text in zip(doc.sections, texts, strict=True):
        if stop is not None and stop.is_set():
            raise Stopped  # a cooperative stop between sections (M14.1 PF-04 / PF-05)
        prepared = assistant.prepare_passage_text(text)[0] if text else ""
        sections.append(PreparedSection(section.heading, text, prepared, tuple(quotable_sentences(prepared))))
    return PreparedDocument(doc.id, doc.revision, texts, tuple(sections))


def _cached(doc: DocumentRecord, texts: tuple[str, ...]) -> PreparedDocument | None:
    with _lock:
        hit = _cache.get((doc.id, doc.revision))
        if hit is not None and hit.texts == texts:
            _cache.move_to_end((doc.id, doc.revision))
            return hit
    return None


def _store(prepared: PreparedDocument) -> None:
    global _held
    key = (prepared.document_id, prepared.revision)
    with _lock:
        old = _cache.pop(key, None)
        if old is not None:
            _held -= old.size
        _cache[key] = prepared
        _held += prepared.size
        while _held > CACHE_CHARS and len(_cache) > 1:
            _, evicted = _cache.popitem(last=False)
            _held -= evicted.size


def prepared(doc: DocumentRecord, stop: threading.Event | None = None) -> PreparedDocument:
    """The prepared text of the record's revision (built here, synchronously, when it is not held yet)."""
    texts = tuple(s.text for s in doc.sections)
    hit = _cached(doc, texts)
    if hit is not None:
        return hit
    built = _build(doc, texts, stop)
    _store(built)
    return built


def is_prepared(doc: DocumentRecord) -> bool:
    return _cached(doc, tuple(s.text for s in doc.sections)) is not None


async def prepare(docs: Iterable[DocumentRecord | None], *, scoring: bool = False) -> None:
    """Prepare in a worker thread the records not held yet, at most `READ_WORKERS` at once (the read lane): the event loop only
    waits. `scoring`: also the term stems `research.best_quotes` scores with. A cancelled caller (its deadline, a
    disconnected client) stops the worker at the next section; nothing half-built is kept (M14.1 PF-04 / PF-05)."""
    unique = {(d.id, d.revision): d for d in docs if d is not None}
    cold = [d for d in unique.values() if not is_prepared(d) or (scoring and not _scored(d))]
    if not cold:
        return
    stop = threading.Event()

    def work() -> None:
        for doc in cold:
            with _slots:
                if stop.is_set():
                    return
                prep = prepared(doc, stop)
                if scoring:
                    for section in prep.sections:
                        if stop.is_set():
                            return
                        _ = section.heading_stems, section.stems

    try:
        await asyncio.to_thread(work)
    except Stopped:  # pragma: no cover - only after a cancellation, which re-raises below
        pass
    except BaseException:
        stop.set()
        raise


def _scored(doc: DocumentRecord) -> bool:
    hit = _cached(doc, tuple(s.text for s in doc.sections))
    return hit is not None and all(s._stems is not None or not s.sentences for s in hit.sections)


async def lay_out(bodies: Iterable[str | None], *, within: float | None = None) -> set[str]:
    """The Markdown layout of the bodies a citation will show (`markdown.section_blocks`, cached by body), built in a
    worker thread: a 500 KB document took ~1.3 s to parse in the event loop for one excerpt (M14.1 PF-03). Returns
    the bodies laid out within `within` seconds (M14.1 PF-04: the deadline bounds it; a citation of a body not laid
    out in time keeps its plain excerpt — the layout is a display aid only)."""
    cold = list(dict.fromkeys(b for b in bodies if b))
    done: set[str] = set()
    if not cold:
        return done
    stop = threading.Event()

    def work() -> None:
        for body in cold:
            with _slots:
                if stop.is_set():
                    return
                section_blocks(body)
                done.add(body)

    try:
        async with asyncio.timeout(within):
            await asyncio.to_thread(work)
    except TimeoutError:
        stop.set()
    except BaseException:
        stop.set()
        raise
    return set(done)


def clear() -> None:
    """Tests: forget every prepared revision."""
    global _held
    with _lock:
        _cache.clear()
        _held = 0
