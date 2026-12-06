"""Typed claims of VERIFIED quotes and their comparison (M13-A2), plus the honest «not found» for named terms.

The detectors are M12's (ADR R8): the frequency patterns, the identifier pattern and the conditional wording of
`quality_review` (rule frequency_mismatch/1) and the negation of `relationship_discovery.extract`. One sentence that
names exactly one frequency is one claim per identifier it names. Claims are read only from verified quotes, so every
side of a comparison is a verbatim citation of the reader's snapshot.

Classes (ADR §2.4):
- real — plain claims (no negation, no condition) about the same subject and predicate with different values, every
  side from an approved document;
- possible — a conditional claim, or a side from a non-approved document (only when the reader included drafts), whose
  value differs from a plain approved one;
- insufficient_evidence — set by the engine when a side of a «real» conflict was not verified.
A negated sentence is never a side: it denies a value, it does not state one (as in M12: counted, not shown).
Importance (T1–T4) never decides which side is true.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.models import DocumentRecord
from app.domain.workflow import QUOTE_KINDS, ClaimInfo, ConflictItem, EvidenceItem
from app.services.quality_review import _FREQUENCY_RE, _FREQUENCY_RU, _KEY_RE, CONDITIONAL_RE
from app.services.relationship_discovery.extract import NEGATION_RE

PREDICATE_LABEL = {"frequency": "частота"}
FREQUENCY_LABEL = dict(_FREQUENCY_RU)
# a named thing of the question: a Latin word, an acronym or an identifier (SLA, payload_text, SYN-CAT)
_SALIENT_RE = re.compile(r"(?<![\w-])[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*(?![\w-])")
_URL_RE = re.compile(r"(?i)\b(?:[a-z][a-z0-9+.-]*://|www\.)\S+")  # a URL is never echoed or looked up
_SALIENT_STOP = frozenset({"a", "an", "and", "id", "ids", "in", "is", "of", "on", "or", "the", "to"})
MAX_SALIENT = 3


@dataclass(frozen=True)
class TypedClaim:
    subject: str
    predicate: str
    value: str
    negated: bool
    conditional: bool


def claims_of(text: str) -> list[TypedClaim]:
    values = {canon for canon, _label, pattern in _FREQUENCY_RE if pattern.search(text)}
    if len(values) != 1:
        return []  # none, or several in one sentence: no single claim
    subjects = sorted({m.group(0) for m in _KEY_RE.finditer(text)})
    negated = NEGATION_RE.search(text) is not None
    conditional = CONDITIONAL_RE.search(text) is not None
    value = next(iter(values))
    return [TypedClaim(s, "frequency", value, negated, conditional) for s in subjects]


def value_label(predicate: str, value: str | None) -> str:
    if predicate == "frequency" and value:
        return FREQUENCY_LABEL.get(value, value)
    return value or "—"


def _sides(claims: list[ClaimInfo]) -> str:
    return ", ".join(f"«{value_label(c.predicate, c.value)}» ({c.document_id})" for c in claims)


def analyse(
    items: list[EvidenceItem],
) -> tuple[list[ClaimInfo], list[ConflictItem], list[tuple[str, list[str]]]]:
    """Claims of the verified facts, the conflicts between them and the inferences (statement, premise ids)."""
    claims: list[ClaimInfo] = []
    groups: dict[tuple[str, str], list[tuple[ClaimInfo, str]]] = {}
    for item in items:
        if item.kind not in QUOTE_KINDS or not item.quote or not item.document_id:
            continue
        for claim in claims_of(item.quote):
            info = ClaimInfo(
                subject=claim.subject,
                predicate=claim.predicate,
                value=claim.value,
                negated=claim.negated,
                conditional=claim.conditional,
                evidence_id=item.id,
                document_id=item.document_id,
            )
            claims.append(info)
            groups.setdefault((claim.subject.casefold(), claim.predicate), []).append(
                (info, item.status or "")
            )
    conflicts: list[ConflictItem] = []
    inferences: list[tuple[str, list[str]]] = []
    for (_subject, predicate), group in groups.items():
        subject = group[0][0].subject
        label = PREDICATE_LABEL.get(predicate, predicate)
        stated: dict[str, ClaimInfo] = {}  # value -> first plain approved claim
        for info, status in group:
            if not info.negated and not info.conditional and status == "approved":
                stated.setdefault(info.value or "", info)
        if len(stated) >= 2:
            ids = [c.evidence_id for c in stated.values()]
            conflicts.append(
                ConflictItem(
                    classification="real",
                    subject=subject,
                    predicate=predicate,
                    evidence_ids=ids,
                    explanation=f"{subject} — {label}: {_sides(list(stated.values()))}.",
                )
            )
            values = ", ".join(f"«{value_label(predicate, v)}»" for v in stated)
            inferences.append(
                (f"Значения «{label}» для {subject} в утверждённых документах расходятся: {values}.", ids)
            )
        if not stated:
            continue
        for other, status in group:
            if other.negated or (other.value or "") in stated:
                continue
            if other.conditional:
                why = "только при условии (гипотеза, не установленный факт)"
            elif status != "approved":
                why = f"источник в статусе {status or 'неизвестно'} — не подтверждение"
            else:
                continue
            conflicts.append(
                ConflictItem(
                    classification="possible",
                    subject=subject,
                    predicate=predicate,
                    evidence_ids=[*(c.evidence_id for c in stated.values()), other.evidence_id],
                    explanation=(
                        f"{subject} — {label}: «{value_label(predicate, other.value)}» ({other.document_id}) — {why}; "
                        f"утверждено: {_sides(list(stated.values()))}."
                    ),
                )
            )
    return claims, conflicts, inferences


def salient_terms(question: str) -> list[str]:
    out: list[str] = []
    for match in _SALIENT_RE.finditer(_URL_RE.sub(" ", question)):
        term = match.group(0)
        if len(term) < 2 or term.casefold() in _SALIENT_STOP or term in out:
            continue
        out.append(term)
    return out[:MAX_SALIENT]


def _mentions(term: str, text: str) -> bool:
    return re.search(rf"(?i)(?<![\w-]){re.escape(term)}(?![\w-])", text) is not None


def uncovered(
    question: str, items: list[EvidenceItem], documents: list[DocumentRecord], snapshot: KnowledgeSnapshot
) -> list[str]:
    """The named terms of the question that no verified quote and no line of the documents read states WITHOUT a
    negation — said out loud instead of being answered from a nearby sentence. A document ID is not checked here
    (research names it or says it is absent from the reader's catalogue)."""
    out: list[str] = []
    quotes = [i.quote for i in items if i.kind in QUOTE_KINDS and i.quote]
    lines = [
        line for doc in documents for section in doc.sections for line in section.text.split("\n") if line
    ]
    for term in salient_terms(question):
        if snapshot.get(term) is not None:
            continue
        texts = [t for t in (*quotes, *lines) if _mentions(term, t)]
        if any(NEGATION_RE.search(t) is None for t in texts):
            continue
        if texts:
            out.append(
                f"Утверждений о «{term}» в найденных документах не найдено: о нём сказано только с отрицанием."
            )
        else:
            out.append(f"Сведений о «{term}» в найденных документах не найдено.")
    return out
