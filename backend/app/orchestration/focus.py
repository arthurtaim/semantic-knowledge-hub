"""Evidence focus (M13.1 R4 / QUALITY-01): which VERIFIED quotes an M13 answer shows and gives to the model.

The specialists collect candidate sentences generously (word overlap, the subject of a claim, the links of a document)
and the validator keeps every one that is verbatim in the reader's snapshot. Verified is not the same as relevant: a
reference list («SYN-INT-001 и SYN-DATA-001.»), a sentence that only names the id of the question, or a heading that
shares a generic word («Правила») supports no conclusion about the question. This module is deterministic — no model,
no score threshold tuned on the gold cases — and only LEAVES QUOTES OUT; it never edits a quote, a claim, a conflict or
a link, and never adds anything.

A quote stays when
1. a conclusion uses it: a conflict (real, possible or insufficient — both sides stay), a gap about the question, a
   graph link, an outline section, or the premise of a server inference;
2. it is directly about the question:
   - the question asks a typed predicate the server reads (today: frequency) — the quote states that predicate
     (a typed claim, negated or conditional included — the marks stay) or names it, about the question's subject when
     the question has one;
   - otherwise the question names a thing (an identifier: SYN-CAT, payload_text, SYN-INT-001) — the quote's document
     mentions it and the quote shares a content word of the question that the documents about that thing use; when
     no such word exists, the question is about the thing itself: the quote names it (or, for a named document, the
     document's own best quote stays — rule 3);
   - otherwise the quote shares a content word of the question (when any quote does);
3. its document is named by the question or chosen by the reader and nothing else of that document stays: the first
   (best ranked) quote of that document keeps it represented.
A quote that only lists ids is never «directly about the question» (a link shows a reference better).
Gaps found from a generic word on a document the question does not name, whose quotes are all left out, are left out
too. Claims follow their quotes. The count of quotes left out is reported (`WorkflowResult.unfocused_evidence`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.text import stem, tokenize
from app.domain.workflow import QUOTE_KINDS, EvidenceItem, WorkflowResult
from app.orchestration.claims import claims_of
from app.orchestration.specialists.research import DOC_ID_RE, FREQUENCY_CUES, question_terms

# an identifier-like name in the question: has «-», «_» or a digit, or is an acronym (SYN-CAT, payload_text, SLA)
_NAME_RE = re.compile(r"(?<![\w-])[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*(?![\w-])")
_NAME_STOP = frozenset({"id", "ids"})
# what is left of a reference list once its ids are gone: «См.», «и», «and», punctuation
_REFERENCE_WORDS = frozenset({"см", "и", "and", "also", "see", "также", "ссылки"})
PREDICATE_CUES: dict[str, frozenset[str]] = {"frequency": FREQUENCY_CUES}
# gaps derived from a conflict carry both sides of it — they are never left out
_CONFLICT_GAPS = frozenset({"conflicting", "ambiguous"})


@dataclass(frozen=True)
class QuestionFocus:
    names: tuple[str, ...]  # identifier-like names of the question, as written
    topics: frozenset[str]  # stems of the question's other content words
    predicates: frozenset[str]  # typed predicates the question asks about
    named: frozenset[str]  # ids (casefolded) of documents the question names or the reader chose


def _is_name(token: str) -> bool:
    if token.casefold() in _NAME_STOP:
        return False
    return any(ch in "-_" or ch.isdigit() for ch in token) or (len(token) >= 2 and token.isupper())


def question_focus(question: str, snapshot: KnowledgeSnapshot, chosen: Iterable[str] = ()) -> QuestionFocus:
    names = tuple(dict.fromkeys(m.group(0) for m in _NAME_RE.finditer(question) if _is_name(m.group(0))))
    rest = question
    for name in names:
        rest = re.sub(rf"(?<![\w-]){re.escape(name)}(?![\w-])", " ", rest)
    topics = frozenset(question_terms(rest))
    predicates = frozenset(p for p, cues in PREDICATE_CUES.items() if topics & cues)
    named = {d.casefold() for d in DOC_ID_RE.findall(question) if snapshot.get(d) is not None}
    named |= {d.casefold() for d in chosen}
    return QuestionFocus(names=names, topics=topics, predicates=predicates, named=frozenset(named))


def reference_only(quote: str) -> bool:
    """True when the quote only lists document ids («SYN-INT-001.», «См. [[A]] и [[B]].»)."""
    rest = DOC_ID_RE.sub(" ", quote.replace("[[", " ").replace("]]", " "))
    words = [w for w in re.findall(r"[^\W\d_]{2,}", rest) if w.casefold() not in _REFERENCE_WORDS]
    return not words and rest != quote


def _stems(*texts: str) -> set[str]:
    return {stem(t) for text in texts for t in tokenize(text)}


def _mentions(name: str, text: str) -> bool:
    return re.search(rf"(?i)(?<![\w-]){re.escape(name)}(?![\w-])", text) is not None


class _Selector:
    def __init__(self, result: WorkflowResult, focus: QuestionFocus, snapshot: KnowledgeSnapshot) -> None:
        self.focus = focus
        self.quotes = [e for e in result.evidence if e.kind in QUOTE_KINDS and e.quote]
        self.words = {e.id: _stems(e.quote or "", e.section or "") for e in self.quotes}
        texts: dict[str, str] = {}
        for e in self.quotes:
            doc = snapshot.get(e.document_id or "")
            if doc is not None and e.document_id not in texts:
                texts[e.document_id or ""] = f"{doc.title}\n{doc.body}"
        # documents about a name of the question: they mention it (a named document is about itself)
        self.about = {
            d
            for d, text in texts.items()
            if d.casefold() in focus.named or any(_mentions(n, text) for n in focus.names)
        }
        pool = [e for e in self.quotes if not focus.names or e.document_id in self.about]
        self.topics = focus.topics & set().union(*(self.words[e.id] for e in pool)) if pool else frozenset()
        self.subjects = self._subjects()

    def _subjects(self) -> set[str]:
        """The subjects a predicate question is about: its own non-document names, and what the named documents
        state the predicate about. Empty: any subject."""
        subjects = {n.casefold() for n in self.focus.names if n.casefold() not in self.focus.named}
        for e in self.quotes:
            if (e.document_id or "").casefold() in self.focus.named:
                subjects |= {
                    c.subject.casefold()
                    for c in claims_of(e.quote or "")
                    if c.subject and c.predicate in self.focus.predicates
                }
        return subjects

    def relevant(self, e: EvidenceItem) -> bool:
        quote = e.quote or ""
        if reference_only(quote):
            return False
        words = self.words[e.id]
        if self.focus.predicates:
            for claim in claims_of(quote):
                if claim.predicate not in self.focus.predicates:
                    continue
                about = {x.casefold() for x in (claim.subject, *claim.candidates, *claim.mentions) if x}
                if not self.subjects or about & self.subjects:
                    return True
            cues = set().union(*(PREDICATE_CUES[p] for p in self.focus.predicates))
            if not words & cues:
                return False
            return not self.subjects or any(_mentions(s, quote) for s in self.subjects) or self._named(e)
        if self.focus.names:
            if e.document_id not in self.about:
                return False
            if self.topics:
                return bool(words & self.topics)
            if self.focus.named:
                return False  # the named document's own best quote stays (rule 3)
            return any(_mentions(n, quote) for n in self.focus.names)
        if self.topics:
            return bool(words & self.topics)
        return True

    def _named(self, e: EvidenceItem) -> bool:
        return (e.document_id or "").casefold() in self.focus.named


def apply_focus(result: WorkflowResult, focus: QuestionFocus, snapshot: KnowledgeSnapshot) -> int:
    """Leaves out the quotes that support no conclusion about the question; returns how many."""
    selector = _Selector(result, focus, snapshot)
    if not selector.quotes:
        return 0
    relevant = {e.id for e in selector.quotes if selector.relevant(e)}
    keep: set[str] = set(relevant)
    for conflict in result.conflicts:
        keep |= set(conflict.evidence_ids)
    for link in result.links:
        if link.evidence_id:
            keep.add(link.evidence_id)
    if result.outline is not None:
        for section in result.outline.sections:
            keep |= set(section.evidence_ids)
    for item in result.evidence:
        if item.kind == "inference":
            keep |= set(item.premises)
    gaps = []
    for gap in result.gaps:
        on_topic = (
            gap.category in _CONFLICT_GAPS
            or not gap.evidence_ids
            or (gap.document_id or "").casefold() in focus.named
            or any(i in relevant for i in gap.evidence_ids)
        )
        if on_topic:
            gaps.append(gap)
            keep |= set(gap.evidence_ids)
    represented = {e.document_id for e in selector.quotes if e.id in keep}
    for e in selector.quotes:  # rule 3: a document the question names stays represented by its best quote
        if (e.document_id or "").casefold() in focus.named and e.document_id not in represented:
            keep.add(e.id)
            represented.add(e.document_id)
    result.gaps = gaps
    left_out = {e.id for e in selector.quotes if e.id not in keep}
    if left_out:
        result.evidence = [e for e in result.evidence if e.id not in left_out]
        result.claims = [c for c in result.claims if c.evidence_id not in left_out]
    result.unfocused_evidence = len(left_out)
    return len(left_out)
