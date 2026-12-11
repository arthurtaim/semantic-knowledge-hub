"""M14.1 ER-02: the model-written text of an answer is checked against the answer's verified quotes.

1. The server settles what it can, for free: a sentence that restates a cited quote (its content words are all in the
   quote, with the same negation) is supported; a sentence with a typed claim («SYN-X обновляется ежечасно») is
   compared with the typed claims of the verified quotes in the same context — the same value and polarity support
   it, another value or the opposite polarity contradicts it, nothing about that subject leaves it unsupported.
2. The sentences the server could not settle go to ONE structured review call — only when there are such sentences,
   the provider offers the capability and the budget allows it. The model interprets meaning; the server checks only
   the structure: the sentence and quote ids exist, the verdict is one of the codes, a «supported» names evidence.
3. Without a review the sentences stay «unchecked» and the answer says so: «текст модели не проверен по смыслу».

M14.1 F-141-02 (live pilot): the text is checked against ONE verified set — the workflow's quotes and the answer's own
citations (server-verified excerpts of the passages the model saw), the latter only for documents the workflow verified
and the reader did not exclude, so the check never widens what the answer may stand on. Only factual sentences are
claims: a heading («Что известно:»), a table row and a question are listed apart and never judged.

A model check is an interpretation of the quotes, never a proof of truth; nothing here adds evidence or changes access.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal, get_args

from app.domain.models import Citation
from app.domain.text import FUNCTION_WORDS, stem, tokenize
from app.domain.workflow import (
    QUOTE_KINDS,
    ConflictItem,
    EvidenceItem,
    NarrativeCheckInfo,
    NarrativeClaimKind,
    NarrativeContext,
    NarrativeReview,
    NarrativeRisk,
    NarrativeSentenceInfo,
    NarrativeVerdict,
)
from app.orchestration.claims import TypedClaim, claims_of
from app.services.relationship_discovery.extract import NEGATION_RE

MAX_SENTENCES = 12  # sentences of one answer that are checked (and listed)
MAX_REVIEW_SENTENCES = 8  # sentences sent to the review call
MAX_REVIEW_QUOTES = 12
MAX_REVIEW_CONFLICTS = 3
MIN_SENTENCE_CHARS = 12
TEXT_CHARS = 300
_REF_RE = re.compile(
    r"\[(\d{1,3})\](?:\s*\([^)]{1,40}\))?"
)  # a citation marker, with an unapproved-status label
_FACT_REF_RE = re.compile(r"\[F\d{1,3}\]")
_SPACE_BEFORE_RE = re.compile(r"\s+([.,;:!?…])")
_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+(?=[«\"(A-ZА-ЯЁ0-9])|\n+")
_VERDICTS = frozenset({"supported", "partial", "unsupported", "contradicted"})
_KINDS: frozenset[str] = frozenset(get_args(NarrativeClaimKind))
_CONTEXTS: frozenset[str] = frozenset(get_args(NarrativeContext))
_RANK: dict[str, int] = {"supported": 0, "partial": 1, "unchecked": 2, "unsupported": 3, "contradicted": 4}
CITATION_ID_PREFIX = "citation:"  # an answer citation in the verified set: `citation:<marker>`
SentenceKind = Literal["claim", "heading", "question", "structure"]
_TABLE_RE = re.compile(r"^\s*\|.*\|\s*$|^\s*[-|:\s]{3,}$")  # a table row or a rule


@dataclass
class Sentence:
    index: int
    text: str  # without markers
    refs: list[int]  # citation refs ([n]) of the sentence
    kind: SentenceKind = "claim"
    verdict: NarrativeVerdict = "unchecked"
    checked_by: Literal["server", "model", "none"] = "none"
    evidence_ids: list[str] = field(default_factory=list)
    support: Literal["any", "all"] | None = None
    claim_kind: NarrativeClaimKind | None = None
    context: NarrativeContext | None = None

    def info(self) -> NarrativeSentenceInfo:
        return NarrativeSentenceInfo(
            index=self.index,
            text=self.text[:TEXT_CHARS],
            kind=self.kind,
            verdict=self.verdict,
            checked_by=self.checked_by,
            evidence_ids=self.evidence_ids,
            support=self.support,
            claim_kind=self.claim_kind,
            context=self.context,
        )


def _kind(raw: str, text: str) -> SentenceKind:
    """What a segment of the model's text is: a heading (a Markdown heading, a bold-only line, a line that only
    introduces what follows with «:»), a table row, a question — or a claim. Structure, not meaning: a heading states
    nothing the quotes could support, a question asks."""
    line = raw.strip()
    if _TABLE_RE.match(line):
        return "structure"
    if (
        line.startswith("#")
        or text.endswith(":")
        or (line.startswith("**") and line.rstrip(":").endswith("**"))
    ):
        return "heading"
    if text.endswith("?"):
        return "question"
    return "claim"


def sentences_of(answer: str) -> list[Sentence]:
    """The segments of the model's text with their citation refs and kind; short fragments are skipped. At most
    MAX_SENTENCES claims are kept (headings, rows and questions do not use that budget)."""
    out: list[Sentence] = []
    claims = 0
    for raw in _SPLIT_RE.split(answer):
        refs = [int(m.group(1)) for m in _REF_RE.finditer(raw)]
        text = " ".join(_FACT_REF_RE.sub("", _REF_RE.sub("", raw)).split()).strip(" -—•*#")
        text = _SPACE_BEFORE_RE.sub(r"\1", text)  # «ежедневно [1].» → «ежедневно.»
        if sum(ch.isalpha() for ch in text) < MIN_SENTENCE_CHARS:
            continue
        kind = _kind(raw, text)
        if kind == "claim":
            if claims >= MAX_SENTENCES:
                break
            claims += 1
        out.append(Sentence(index=len(out) + 1, text=text, refs=refs, kind=kind))
    return out


def verified_evidence(
    evidence: list[EvidenceItem], citations: list[Citation], excluded: Iterable[str] = ()
) -> list[EvidenceItem]:
    """The one verified set the text is checked against: the workflow's quotes plus each answer citation (a
    server-verified excerpt of a passage built from those quotes' documents) as `citation:<ref>` — only when its
    document is one the workflow verified and the reader did not exclude. Nothing outside the workflow's documents and
    nothing excluded enters: the check never widens the answer's scope."""
    skip = set(excluded)
    quotes = [e for e in evidence if e.kind in QUOTE_KINDS and e.quote and e.document_id not in skip]
    documents = {e.document_id: e for e in quotes if e.document_id}
    out = list(quotes)
    known = {(e.document_id, " ".join((e.quote or "").split())) for e in quotes}
    for citation in citations:
        base = documents.get(citation.document_id)
        excerpt = " ".join(citation.excerpt.split())
        if base is None or not excerpt or (citation.document_id, excerpt) in known:
            continue
        known.add((citation.document_id, excerpt))
        out.append(
            base.model_copy(
                update={
                    "id": f"{CITATION_ID_PREFIX}{citation.ref}",
                    "statement": excerpt,
                    "quote": excerpt,
                    "revision": citation.revision or base.revision,
                }
            )
        )
    return out


def _content(text: str) -> set[str]:
    return {stem(t) for t in tokenize(text) if t not in FUNCTION_WORDS and len(t) > 1}


def _negated(text: str) -> bool:
    return NEGATION_RE.search(text) is not None


def _evidence_of(citation: Citation, quotes: list[EvidenceItem]) -> list[str]:
    """The verified evidence a citation of the model's text shows (same document, one quote inside the other)."""
    excerpt = " ".join(citation.excerpt.split())
    return [
        q.id
        for q in quotes
        if q.document_id == citation.document_id
        and q.quote
        and (" ".join(q.quote.split()) in excerpt or excerpt in " ".join(q.quote.split()))
    ]


def _restates(sentence: Sentence, cited: list[str]) -> bool:
    words = _content(sentence.text)
    if len(words) < 2:
        return False
    return any(words <= _content(text) and _negated(sentence.text) == _negated(text) for text in cited)


def _subject(claim: TypedClaim) -> str | None:
    if claim.subject:
        return claim.subject
    return claim.candidates[0] if len(claim.candidates) == 1 else None


def _typed(sentence: Sentence, quotes: list[EvidenceItem]) -> tuple[NarrativeVerdict, list[str]] | None:
    """The typed claims of the sentence against the typed claims of every verified quote, context by context."""
    claims = [c for c in claims_of(sentence.text) if _subject(c) and not c.conditional and not c.quantified]
    if not claims:
        return None
    pool: list[tuple[str, TypedClaim]] = [
        (q.id, c) for q in quotes if q.quote for c in claims_of(q.quote) if _subject(c) and not c.quantified
    ]
    worst: NarrativeVerdict = "supported"
    used: list[str] = []
    for claim in claims:
        subject = (_subject(claim) or "").casefold()
        same = [
            (qid, c)
            for qid, c in pool
            if (_subject(c) or "").casefold() == subject
            and c.predicate == claim.predicate
            and c.context == claim.context
        ]
        if not same:
            verdict: NarrativeVerdict = "unsupported"
        elif any(
            c.value == claim.value and c.negated == claim.negated and not c.conditional for _q, c in same
        ):
            verdict = "supported"
            used += [qid for qid, c in same if c.value == claim.value and c.negated == claim.negated]
        elif any(
            (c.value == claim.value and c.negated != claim.negated) or (not c.negated and not claim.negated)
            for _q, c in same
            if not c.conditional
        ):
            verdict = "contradicted"
            used += [qid for qid, c in same if not c.conditional]
        else:
            verdict = "unsupported"  # only conditional statements about it: no support for a plain one
        if _RANK[verdict] > _RANK[worst]:
            worst = verdict
    return worst, list(dict.fromkeys(used))


def check(answer: str, citations: list[Citation], evidence: list[EvidenceItem]) -> list[Sentence]:
    """Step 1: what the server can settle. A sentence left «unchecked» may go to the review call."""
    quotes = [e for e in evidence if e.kind in QUOTE_KINDS and e.quote]
    by_ref = {c.ref: c for c in citations}
    out = sentences_of(answer)
    for sentence in out:
        if sentence.kind != "claim":
            continue  # a heading, a table row or a question is listed, never judged
        cited = [by_ref[r] for r in sentence.refs if r in by_ref]
        cited_ids = list(dict.fromkeys(i for c in cited for i in _evidence_of(c, quotes)))
        typed = _typed(sentence, quotes)
        if typed is not None and typed[0] != "supported":
            sentence.verdict, sentence.evidence_ids = (
                typed  # a stated value the quotes deny outranks a restatement
            )
        elif _restates(sentence, [c.excerpt for c in cited]) or typed is not None:
            sentence.verdict = "supported"
            sentence.evidence_ids = list(dict.fromkeys([*cited_ids, *(typed[1] if typed else [])]))
        else:
            continue
        sentence.checked_by = "server"
        sentence.support = "any" if sentence.evidence_ids else None
        if typed is not None:
            sentence.claim_kind = "frequency"  # the only typed predicate of the server (claims.py)
    return out


def review_quotes(
    evidence: list[EvidenceItem], asked: list[Sentence] | None = None
) -> list[tuple[str, str, str, str]]:
    """(Q id, evidence id, document id, quote) of the quotes given to the review call: the citations the asked
    sentences cite first, then the rest, at most MAX_REVIEW_QUOTES."""
    cited = {f"{CITATION_ID_PREFIX}{r}" for s in asked or [] for r in s.refs}
    pool = [e for e in evidence if e.kind in QUOTE_KINDS and e.quote]
    quotes = sorted(pool, key=lambda e: e.id not in cited)[:MAX_REVIEW_QUOTES]
    return [(f"Q{n}", e.id, e.document_id or "", e.quote or "") for n, e in enumerate(quotes, 1)]


def apply_review(
    raw: str,
    sentences: list[Sentence],
    asked: list[Sentence],
    quotes: list[tuple[str, str, str, str]],
    evidence: list[EvidenceItem],
) -> list[ConflictItem] | None:
    """Step 2: the review reply, validated. None when it is not a valid reply (the sentences stay unchecked). Returns
    the conflicts between quotes the model named — «real» only when it says they share the context and both sides are
    approved quotes of different documents; otherwise «possible» (an interpretation a person resolves)."""
    try:
        data = json.loads(_json_object(raw))
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("sentences"), list):
        return None
    sid = {f"S{n}": s for n, s in enumerate(asked, 1)}
    qid = {q: e for q, e, _d, _t in quotes}
    status = {e.id: e for e in evidence}
    for row in data["sentences"]:
        if not isinstance(row, dict) or (sentence := sid.get(str(row.get("id")))) is None:
            continue
        verdict = str(row.get("verdict"))
        listed = [str(q) for q in row.get("evidence") or []]
        ids = [qid[q] for q in listed if q in qid]
        if verdict not in _VERDICTS or (verdict != "unsupported" and not ids):
            continue  # a verdict without the quotes it stands on is no check
        joint = row.get("support") == "all"
        if verdict == "supported" and joint and len(ids) < len(listed):
            verdict = "partial"  # §10.5: jointly necessary quotes, one of them is not a verified quote
        sentence.verdict = verdict  # type: ignore[assignment]
        sentence.checked_by = "model"
        sentence.evidence_ids = list(dict.fromkeys(ids))
        sentence.support = "all" if joint and len(sentence.evidence_ids) > 1 else ("any" if ids else None)
        kind, context = str(row.get("kind")), str(row.get("context"))
        sentence.claim_kind = kind if kind in _KINDS else None  # type: ignore[assignment]
        sentence.context = context if context in _CONTEXTS else None  # type: ignore[assignment]
    conflicts: list[ConflictItem] = []
    for row in (data.get("conflicts") or [])[:MAX_REVIEW_CONFLICTS]:
        if not isinstance(row, dict):
            continue
        ids = list(dict.fromkeys(qid[str(q)] for q in row.get("evidence") or [] if str(q) in qid))
        sides = [status[i] for i in ids if i in status]
        if len(sides) != 2 or sides[0].document_id == sides[1].document_id:
            continue
        real = row.get("same_context") is True and all(s.status == "approved" for s in sides)
        conflicts.append(
            ConflictItem(
                classification="real" if real else "possible",
                subject="—",
                predicate="statement",
                evidence_ids=ids,
                explanation=(
                    f"Цитаты {sides[0].document_id} и {sides[1].document_id} расходятся по смыслу (оценка модели при "
                    "проверке ответа, не доказательство); какое верно, решает человек."
                ),
            )
        )
    return conflicts


def _json_object(raw: str) -> str:
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object")
    return raw[start : end + 1]


_ENUM_RE = re.compile(r"^\s*\d{1,2}[.)]\s")  # «1. …» of a list item
_TOKEN_RE = re.compile(r"[^\s«»\"'()\[\]]+")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")


def _numbers(text: str) -> set[str]:
    """The numbers a text states: digits of tokens without letters (an id «SYN-INT-003», a version «v2» or «24ч»
    is not a stated number), leading zeros dropped («02:00» → 2, 0)."""
    found: set[str] = set()
    for token in _TOKEN_RE.findall(_ENUM_RE.sub(" ", text)):
        if not any(ch.isalpha() for ch in token):
            found |= {n.lstrip("0") or "0" for n in _NUMBER_RE.findall(token)}
    return found


def review_risks(
    sentences: list[Sentence],
    evidence: list[EvidenceItem],
    citations: list[Citation],
    *,
    conflicts: bool,
    conditions: bool,
    time: str,
    environment: str,
) -> list[NarrativeRisk]:
    """M14 final (owner decision: the review runs on a sign of risk). The signs, in this order: a conflict among the
    quotes; a conditional, historical / planned or environment-bound question; an unsettled sentence that states a
    number no verified quote or citation excerpt states. None — the review call is not worth its latency (live series
    b51601c: it ran on 20 of 20 answers, flagged about two useful sentences of 22, and caught neither model-text error
    an independent reading found); the sentences stay «unchecked». Only sentences the server could not settle count."""
    asked = [s for s in sentences if s.kind == "claim" and s.verdict == "unchecked"]
    if not asked:
        return []
    risks: list[NarrativeRisk] = []
    if conflicts:
        risks.append("conflict")
    if conditions:
        risks.append("conditions")
    if time in ("historical", "planned"):
        risks.append("time")
    if environment not in ("any", ""):
        risks.append("environment")
    known = set().union(
        *(_numbers(e.quote or "") for e in evidence if e.kind in QUOTE_KINDS),
        *(_numbers(c.excerpt or "") for c in citations),
    )
    if any(_numbers(s.text) - known for s in asked):
        risks.append("number")
    return risks


def summary(
    sentences: list[Sentence], review: NarrativeReview, risks: Iterable[NarrativeRisk] = ()
) -> NarrativeCheckInfo:
    verdicts = {s.verdict for s in sentences if s.kind == "claim"}
    state: Literal["checked", "issues", "unchecked"] = (
        "issues"
        if verdicts & {"unsupported", "contradicted"}
        else "unchecked"
        if "unchecked" in verdicts
        else "checked"
    )
    return NarrativeCheckInfo(
        state=state, review=review, sentences=[s.info() for s in sentences], risks=list(risks)
    )
