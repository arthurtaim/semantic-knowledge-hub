"""Evidence focus (M13.1 R4 / QUALITY-01): which VERIFIED quotes an M13 answer shows, and which sections the model gets.

The specialists collect candidate sentences generously (word overlap, the subject of a claim, the links of a document)
and the validator keeps every one that is verbatim in the reader's snapshot. Verified is not the same as relevant: a
reference list («SYN-INT-001 и SYN-DATA-001.»), a sentence that only names the id of the question, or a heading that
shares a generic word («Правила») supports no conclusion about the question. This module is deterministic — no model,
no score threshold tuned on the gold cases — and only LEAVES QUOTES OUT; it never edits a quote, a claim, a conflict or
a link, and never adds anything.

A quote stays when
1. a conclusion about the question uses it: a conflict about the question (real, possible or insufficient — both sides
   stay), a gap about the question, a graph link when the question is about links, an outline section, or the premise
   of an inference about the question (one of its premises is about it, or a side of a conflict that is shown);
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
too. The same holds for what a model plan adds next to the question (R4 live run):
- links are the answer of a question about links — the skill is about links (its first step is graph_analysis) or the
  question asks about them («связаны», «ссылается», «зависит», «граф», depends, links …); otherwise a link stays only
  when its quote is directly about the question («See also: SYN-DEC-001 and SYN-MAP-001» proves a reference, nothing
  about a rename);
- a conflict is about the question when one of its quotes is, a document of it is named or chosen, its subject is a
  name of the question, or it compares the asked predicate of the question's subject. A conflict that is not is left
  out WHOLE — both sides and its gap together, never one side (principle 5 holds for every conflict that is shown).
Claims follow their quotes. The count of quotes left out is reported (`WorkflowResult.unfocused_evidence`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.text import stem, tokenize
from app.domain.workflow import QUOTE_KINDS, ConflictItem, EvidenceItem, LinkInfo, WorkflowResult
from app.orchestration.claims import claims_of
from app.orchestration.specialists.research import DOC_ID_RE, FREQUENCY_CUES, question_terms

# an identifier-like name in the question: has «-», «_» or a digit, or is an acronym (SYN-CAT, payload_text, SLA)
_NAME_RE = re.compile(r"(?<![\w-])[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*(?![\w-])")
_NAME_STOP = frozenset({"id", "ids"})
# a question may be 2000 characters long: the focus reads at most this many of its names (each is searched in every
# quoted document's text, on the event loop)
MAX_FOCUS_NAMES = 16
# what is left of a reference list once its ids are gone: «См.», «и», «and», punctuation
_REFERENCE_WORDS = frozenset({"см", "и", "and", "also", "see", "также", "ссылки"})
PREDICATE_CUES: dict[str, frozenset[str]] = {"frequency": FREQUENCY_CUES}
# a question about links: stems that start so («связаны», «ссылается», «зависит», «граф», depends_on, links, references)
_LINK_CUE_PREFIXES = (
    "связ",
    "ссыл",
    "завис",
    "граф",
    "упомина",
    "link",
    "refer",
    "depend",
    "relat",
    "backlink",
)
_LINK_CUE_STEMS = frozenset({"пут"})  # «путь между документами»
# gaps derived from a conflict carry both sides of it — they stay exactly when their conflict stays
_CONFLICT_GAPS = frozenset({"conflicting", "ambiguous"})


@dataclass(frozen=True)
class QuestionFocus:
    names: tuple[str, ...]  # identifier-like names of the question, as written
    topics: frozenset[str]  # stems of the question's other content words
    predicates: frozenset[str]  # typed predicates the question asks about
    named: frozenset[str]  # ids (casefolded) of documents the question names or the reader chose
    links: bool = False  # the question (or the skill) is about links: a link is a conclusion of the answer
    # M14 final RC-2: a sentence that states the asked predicate (or sits under its heading) in a document about the
    # question's subject is about the question, though the sentence itself does not repeat the subject's name
    subject_documents: bool = False


def _is_name(token: str) -> bool:
    if token.casefold() in _NAME_STOP:
        return False
    return any(ch in "-_" or ch.isdigit() for ch in token) or (len(token) >= 2 and token.isupper())


def _asks_links(topics: frozenset[str]) -> bool:
    return any(t in _LINK_CUE_STEMS or t.startswith(_LINK_CUE_PREFIXES) for t in topics)


def question_focus(
    question: str,
    snapshot: KnowledgeSnapshot,
    chosen: Iterable[str] = (),
    *,
    links: bool = False,
    subject_documents: bool = False,
) -> QuestionFocus:
    """`links`: the skill itself is about links (explain_graph) — its links are the answer whatever the wording."""
    names = tuple(dict.fromkeys(m.group(0) for m in _NAME_RE.finditer(question) if _is_name(m.group(0))))
    names = names[:MAX_FOCUS_NAMES]
    rest = question
    for name in names:
        rest = re.sub(rf"(?<![\w-]){re.escape(name)}(?![\w-])", " ", rest)
    topics = frozenset(question_terms(rest))
    predicates = frozenset(p for p, cues in PREDICATE_CUES.items() if topics & cues)
    named = {d.casefold() for d in DOC_ID_RE.findall(question) if snapshot.get(d) is not None}
    named |= {d.casefold() for d in chosen}
    return QuestionFocus(
        names=names,
        topics=topics,
        predicates=predicates,
        named=frozenset(named),
        links=links or _asks_links(topics),
        subject_documents=subject_documents,
    )


def reference_only(quote: str) -> bool:
    """True when the quote only lists document ids («SYN-INT-001.», «См. [[A]] и [[B]].»)."""
    rest = DOC_ID_RE.sub(" ", quote.replace("[[", " ").replace("]]", " "))
    words = [w for w in re.findall(r"[^\W\d_]{2,}", rest) if w.casefold() not in _REFERENCE_WORDS]
    return not words and rest != quote


def _stems(*texts: str) -> set[str]:
    return {stem(t) for text in texts for t in tokenize(text)}


def _mentions(name: str, text: str) -> bool:
    """The text names `name` as a whole identifier. A hyphen followed by a Cyrillic letter continues a Russian
    compound, not the identifier («DQ-проверки» mentions DQ); a hyphen followed by Latin or a digit continues the
    identifier («SYN-CAT» does not mention SYN)."""
    return re.search(rf"(?i)(?<![\w-]){re.escape(name)}(?!\w|-[A-Za-z0-9_])", text) is not None


class _Selector:
    def __init__(self, result: WorkflowResult, focus: QuestionFocus, snapshot: KnowledgeSnapshot) -> None:
        self.focus = focus
        self.quotes = [e for e in result.evidence if e.kind in QUOTE_KINDS and e.quote]
        self.words = {e.id: _stems(e.quote or "", e.section or "") for e in self.quotes}
        texts: dict[str, str] = {}
        self.titles: dict[str, set[str]] = {}
        for e in self.quotes:
            doc = snapshot.get(e.document_id or "")
            if doc is not None and e.document_id not in texts:
                texts[e.document_id or ""] = f"{doc.title}\n{doc.body}"
                self.titles[e.document_id or ""] = _stems(doc.title)
        # documents about a name of the question: they mention it (a named document is about itself)
        self.about = {
            d
            for d, text in texts.items()
            if d.casefold() in focus.named or any(_mentions(n, text) for n in focus.names)
        }
        pool = [e for e in self.quotes if not focus.names or e.document_id in self.about]
        self.topics = focus.topics & set().union(*(self.words[e.id] for e in pool)) if pool else frozenset()
        self.subjects = self._subjects()
        # documents that name a subject of the question (M14 final RC-2: document-level aboutness of a predicate)
        self.subject_docs = (
            {d for d, text in texts.items() if any(_mentions(s, text) for s in self.subjects)}
            if focus.subject_documents
            else set()
        )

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
                # M14 final RC-2: the typed claims read a few forms of a period only («ежедневно», not «каждые 6
                # часов»); in a document about the subject a sentence sharing a word of the question that is not a
                # word of the document's own title («запускается», not «витрина» of «Витрина продаж») stays
                shared = (words & self.focus.topics) - self.titles.get(e.document_id or "", set())
                return e.document_id in self.subject_docs and bool(shared)
            return (
                not self.subjects
                or any(_mentions(s, quote) for s in self.subjects)
                or self._named(e)
                or e.document_id in self.subject_docs
            )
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

    def conflict_about(self, conflict: ConflictItem, relevant: set[str]) -> bool:
        """A conflict the answer shows: one of its quotes is about the question, a document of it is named, its
        subject is a name of the question, or it compares the asked predicate of the question's subject."""
        if any(i in relevant for i in conflict.evidence_ids):
            return True
        docs = {(e.document_id or "").casefold() for e in self.quotes if e.id in conflict.evidence_ids}
        if docs & self.focus.named:
            return True
        subject = conflict.subject.casefold()
        if subject in {n.casefold() for n in self.focus.names}:
            return True
        return conflict.predicate in self.focus.predicates and (not self.subjects or subject in self.subjects)

    def link_about(self, link: LinkInfo, relevant: set[str]) -> bool:
        return self.focus.links or (link.evidence_id is not None and link.evidence_id in relevant)


def apply_focus(result: WorkflowResult, focus: QuestionFocus, snapshot: KnowledgeSnapshot) -> int:
    """Leaves out the quotes that support no conclusion about the question; returns how many."""
    selector = _Selector(result, focus, snapshot)
    relevant = {e.id for e in selector.quotes if selector.relevant(e)}
    keep: set[str] = set(relevant)
    conflicts = [c for c in result.conflicts if selector.conflict_about(c, relevant)]
    sides = {i for c in conflicts for i in c.evidence_ids}
    keep |= sides  # both sides of every conflict that is shown
    about = {id(link) for link in result.links if selector.link_about(link, relevant)}
    # a path is one unit (M14.1 GR-03): when one of its edges is about the question, all of them stay
    whole = {link.path_id for link in result.links if link.path_id and id(link) in about}
    links = [link for link in result.links if id(link) in about or (link.path_id and link.path_id in whole)]
    for link in links:
        if link.evidence_id:
            keep.add(link.evidence_id)
    if result.outline is not None:
        for section in result.outline.sections:
            keep |= set(section.evidence_ids)
    # an inference is a conclusion about the question when a premise is about it or is a side of a conflict that is
    # shown; the inference of a conflict left out goes with it (its premises are not kept for it)
    inferences = {
        e.id
        for e in result.evidence
        if e.kind == "inference" and any(i in relevant or i in sides for i in e.premises)
    }
    for item in result.evidence:
        if item.id in inferences:
            keep |= set(item.premises)
    gaps = []
    for gap in result.gaps:
        on_topic = (
            (gap.category in _CONFLICT_GAPS and any(i in sides for i in gap.evidence_ids))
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
    result.conflicts = conflicts
    result.links = links
    left_out = {e.id for e in selector.quotes if e.id not in keep}
    dropped = left_out | {e.id for e in result.evidence if e.kind == "inference" and e.id not in inferences}
    if dropped:
        result.evidence = [e for e in result.evidence if e.id not in dropped]
        result.claims = [c for c in result.claims if c.evidence_id not in left_out]
    result.unfocused_evidence = len(left_out)
    return len(left_out)
