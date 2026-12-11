"""Evidence validator: a candidate quote becomes evidence only if, in the reader's snapshot,

1. the document exists for this reader (a hidden document is an absent one) and its status is eligible;
2. the quote (≥ 12 characters) is verbatim in one of its sections, as the model would have seen the text;
3. the document still has the SAME revision in the reader's CURRENT snapshot (a sync during the workflow makes the
   quote stale: it is dropped, never shown as a fact of the new revision).

A quote of an approved document is a `verified_fact`. A quote of a draft / in_review / deprecated document — eligible
only because the reader allowed it — is an `unapproved_quote`: verbatim, but not approved knowledge (DEF-M13-001).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.models import DocStatus, DocumentRecord, Section
from app.domain.workflow import EvidenceItem
from app.orchestration.specialists import Candidate
from app.services.assistant import MIN_QUOTE_CHARS
from app.services.prepared_text import prepared


@dataclass
class Verified:
    items: list[EvidenceItem] = field(default_factory=list)
    by_key: dict[str, str] = field(default_factory=dict)  # candidate key -> evidence id
    dropped: int = 0
    stale: int = 0


def _section_of(doc: DocumentRecord, quote: str) -> Section | None:
    """The first section holding the quote verbatim as the model saw it (prepared) or as written — over the revision's
    prepared text, built once (M14.1 PF-03: was a re-preparation of every section for every quote)."""
    index = prepared(doc).section_of(quote)
    return doc.sections[index] if index is not None else None


def verify(
    candidates: list[tuple[str, Candidate]],
    pinned: KnowledgeSnapshot,
    current: KnowledgeSnapshot,
    allowed: frozenset[DocStatus],
    *,
    first_id: int = 1,
) -> Verified:
    """`candidates`: (step id, candidate) in step order. Duplicates of the same quote map to one evidence item."""
    out = Verified()
    seen: dict[tuple[str, str], str] = {}
    for step_id, c in candidates:
        quote = " ".join(c.quote.split())
        key = (c.document_id, quote)
        if key in seen:
            out.by_key[c.key] = seen[key]
            continue
        doc = pinned.get(c.document_id)
        if doc is None or doc.status not in allowed or len(quote) < MIN_QUOTE_CHARS:
            out.dropped += 1
            continue
        section = _section_of(doc, quote)
        if section is None:
            out.dropped += 1
            continue
        now = current.get(c.document_id)
        if now is None or now.revision != doc.revision or now.status not in allowed:
            out.dropped += 1
            out.stale += 1
            continue
        evidence_id = f"E{first_id + len(out.items)}"
        out.items.append(
            EvidenceItem(
                id=evidence_id,
                kind="verified_fact" if doc.status == DocStatus.approved else "unapproved_quote",
                step_id=step_id,
                statement=quote[:600],
                document_id=doc.id,
                title=doc.title,
                status=doc.status.value,
                importance=doc.importance,
                revision=doc.revision,
                section=section.heading,
                section_anchor=section.anchor,
                quote=quote,
            )
        )
        seen[key] = evidence_id
        out.by_key[c.key] = evidence_id
    return out
