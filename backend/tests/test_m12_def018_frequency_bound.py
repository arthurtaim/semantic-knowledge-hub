"""DEF-M12-018 (M12 audit, P3): the frequency rule `frequency_mismatch/1` compared every claim of the reviewed text with
every claim of each linked approved document — a proposal with many identifiers per sentence made the review take
seconds. The rule now indexes the reviewed text's claims by subject and answers each claim of a linked document in
constant time, with EXACTLY the findings, their order and the suppressed (negated) pairs of the pairwise loop — checked
here against that loop, kept as the reference. Synthetic documents only."""

from __future__ import annotations

import hashlib
import time

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.adapters.knowledge.records import build_record
from app.domain.models import DocumentRecord
from app.services import quality_review as qr
from tests.conftest import make_doc


def _record(doc_id: str, body: str, *, status: str = "approved", extra: str = "") -> DocumentRecord:
    built = build_record(
        make_doc(
            doc_id, title=f"Документ {doc_id}", status=status, body=f"# {doc_id}\n\n{body}\n", extra=extra
        ).encode(),
        path=f"docs/{doc_id}.md",
        source="local",
        source_uri_for="local://kb/{id}",
        revision=hashlib.sha256(body.encode()).hexdigest(),
        updated_at=None,
        is_demo=True,
        issues=[],
    )
    assert built is not None
    return built


def _snapshot(*records: DocumentRecord) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(version="v1", documents={r.id.lower(): r for r in records})


def _pairwise(
    snapshot: KnowledgeSnapshot, doc: DocumentRecord
) -> tuple[list[tuple[object, ...]], list[tuple[str, str]]]:
    """The rule's ORIGINAL pairwise loop (before DEF-M12-018), reduced to what a finding says."""
    mine = qr._claims(doc)
    found: list[tuple[object, ...]] = []
    suppressed: set[tuple[str, str]] = set()
    seen: set[tuple[str, str]] = set()
    if not mine:
        return [], []
    for other in qr._linked(snapshot, doc):
        if other.status not in qr.EVIDENCE_STATUSES:
            continue
        for theirs in qr._claims(other):
            for claim in mine:
                if (
                    claim.subject.casefold() != theirs.subject.casefold()
                    or claim.frequency == theirs.frequency
                ):
                    continue
                key = (other.id, claim.subject.casefold())
                if key in seen:
                    continue
                if claim.negated or theirs.negated:
                    suppressed.add(key)
                    continue
                seen.add(key)
                found.append(
                    (
                        other.id,
                        claim.subject,
                        claim.sentence,
                        claim.line,
                        theirs.sentence,
                        theirs.line,
                        claim.conditional or theirs.conditional,
                    )
                )
    return found[: qr.MAX_PER_RULE + 1], sorted(suppressed - seen)


def _indexed(
    snapshot: KnowledgeSnapshot, doc: DocumentRecord
) -> tuple[list[tuple[object, ...]], list[tuple[str, str]]]:
    findings, suppressed = qr._frequency(snapshot, doc)
    out = []
    for f in findings:
        mine, theirs = f.evidence
        subject = f.statement.split("Периодичность для ", 1)[1].split(" расходится", 1)[0]
        out.append(
            (theirs.document_id, subject, mine.quote, mine.line, theirs.quote, theirs.line, f.hypothesis)
        )
    return out, suppressed


def test_def018_the_indexed_rule_gives_exactly_the_pairwise_findings_and_suppressed_pairs() -> None:
    reviewed = _record(
        "SEM-QR-100",
        "\n\n".join(
            [
                "Набор DATASET-A обновляется ежедневно.",  # plain mismatch with 101 and 102
                "Набор DATASET-B не обновляется ежедневно. Набор DATASET-B обновляется ежемесячно.",  # negated first
                "Набор DATASET-C не обновляется ежедневно.",  # negated only
                "Если источник доступен, набор DATASET-D обновляется ежечасно.",  # conditional
                "Набор DATASET-E обновляется еженедельно.",  # same frequency as 101: no finding
                "Наборы DATASET-F и dataset-f обновляются ежегодно.",  # one subject key, case differs
                "- Ряд K-1 K-2 K-3\n  обновляется ежедневно.",  # several subjects, wrapped list item
                "Набор DATASET-G обновляется ежедневно. Набор DATASET-G обновляется ежеквартально.",
            ]
        ),
        extra="related_ids: [SEM-QR-101, SEM-QR-102, SEM-QR-103]\n",
    )
    linked_1 = _record(
        "SEM-QR-101",
        "Набор DATASET-A обновляется еженедельно. Набор DATASET-B обновляется еженедельно. "
        "Набор DATASET-C обновляется еженедельно. Набор DATASET-D обновляется ежедневно. "
        "Набор DATASET-E обновляется еженедельно. Набор DATASET-F обновляется ежемесячно. "
        "Ряд K-2 не обновляется еженедельно. Ряд K-2 обновляется ежемесячно. Ряд K-3 не обновляется ежегодно. "
        "Набор DATASET-G обновляется ежедневно. Набор DATASET-G обновляется еженедельно.",
    )
    linked_2 = _record(
        "SEM-QR-102",
        "Возможно, набор DATASET-A обновляется ежемесячно. Набор DATASET-A обновляется ежегодно. "
        "Набор DATASET-C обновляется ежечасно. K-1 обновляется ежечасно.",
        extra="related_ids: [SEM-QR-100]\n",
    )
    draft = _record("SEM-QR-103", "Набор DATASET-A обновляется ежечасно.", status="draft")  # not evidence
    snapshot = _snapshot(reviewed, linked_1, linked_2, draft)
    expected = _pairwise(snapshot, reviewed)
    assert expected[0] and expected[1]  # the corpus exercises both findings and suppressed pairs
    assert _indexed(snapshot, reviewed) == expected


def test_def018_many_subjects_against_many_claims_is_bounded() -> None:
    """The auditor's shape, heavier: 20 000 claims of the reviewed text × 5 000 claims of a linked document that name
    the SAME subjects (the pairwise loop did 10⁸ comparisons here)."""
    keys = " ".join(f"K-{j}" for j in range(40))
    reviewed = _record(
        "SEM-QR-200",
        "\n".join(f"Ряд {i}: {keys} обновляются ежедневно." for i in range(500)),
        extra="related_ids: [SEM-QR-201]\n",
    )
    linked = _record("SEM-QR-201", "\n".join(f"Ряд K-{i % 40} обновляется еженедельно." for i in range(5000)))
    snapshot = _snapshot(reviewed, linked)
    started = time.perf_counter()
    findings, suppressed = qr._frequency(snapshot, reviewed)
    elapsed = time.perf_counter() - started
    assert len(findings) == 40 and suppressed == []
    assert elapsed < 2.0, elapsed
