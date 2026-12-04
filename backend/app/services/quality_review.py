"""«Проверка качества» (M12-G3, docs/DOCUMENT_QUALITY_REVIEW.md): a reviewer that PROPOSES findings and never approves.

Two layers over the READER's snapshot:

1. Deterministic rules (`origin: rules`): the existing validator's issues (`schema_error`), the sections of the template
   version PINNED in the document (`incomplete_section`), WikiLinks and front-matter links that do not resolve
   (`broken_reference`), links to deprecated documents (`stale_evidence`), a strict frequency mismatch about the same
   key between explicitly linked approved documents (`possible_contradiction`, two exact quotes; a negated quote is no
   contradiction, a conditional one is a hypothesis) and, for a change proposal, a reference to the G2 impact preview
   (`possible_impact`, not evidence of its own).
2. An OPTIONAL model (`origin: ai`) for wording, terminology and possible contradictions — only when switched on, when
   the AIProvider has the capability and when every document it would read is SYNTHETIC (DEF-06). The model never
   creates a source: each quote must be located verbatim by the server in the exact document and revision it names;
   otherwise the finding is rejected (counted in `model_rejected`) or kept as `insufficient_evidence`. A failing model
   falls back to the rules and says so.

A review is bound to the document (or proposal), the revision it read, the policy version, the model and the reader;
a person decides each finding (confirmed / rejected / needs clarification). A review of an older revision is `stale`
and deciding on it is `409 quality_review_stale`. Nothing here writes a document, a proposal or GitLab: a fix is an
ordinary draft and an ordinary MR. Documents the reader cannot see do not exist here — a link to one reads exactly like
a link to a missing document, and a stored finding whose source became hidden is omitted.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.adapters.ai.base import QualityReviewDocument, QualityReviewRequest
from app.adapters.ai.quality_protocol import PROMPT_VERSION, ReplyFinding, parse_reply
from app.adapters.knowledge.base import KnowledgeSnapshot
from app.adapters.knowledge.records import build_record
from app.domain.models import DocStatus, DocumentRecord, LoadIssue, RelationType, UserContext
from app.domain.template_registry import TemplateRegistry
from app.domain.templates import PLACEHOLDER, missing_sections
from app.domain.text import split_sentences
from app.errors import ApiError
from app.services.impact import ImpactPreview
from app.services.knowledge import KnowledgeService
from app.services.links import unresolved_links
from app.services.proposals import ProposalService
from app.services.relationship_discovery.extract import NEGATION_RE

logger = logging.getLogger(__name__)

POLICY_VERSION = "quality_review/1"
KEEP_REVIEWS = 20  # stored reviews per reader and document / proposal; older ones are pruned
MAX_FINDINGS = 200
MAX_PER_RULE = 50
MAX_LINKED = 50  # explicitly linked documents compared by the frequency rule
MAX_MODEL_LINKED = 4  # linked SYNTHETIC documents the model may read next to the reviewed one
MIN_QUOTE_CHARS = 12  # a shorter «quote» proves nothing
MAX_QUOTE_CHARS = 500

Category = Literal[
    "schema_error",
    "incomplete_section",
    "broken_reference",
    "stale_evidence",
    "possible_contradiction",
    "unclear_definition",
    "possible_impact",
]
Severity = Literal["error", "warning", "suggestion"]
Origin = Literal["rules", "ai"]
FindingStatus = Literal["pending_human_review", "confirmed", "rejected", "needs_clarification"]
Decision = Literal["confirmed", "rejected", "needs_clarification"]
EvidenceState = Literal["verified", "insufficient_evidence"]
Mode = Literal["rules_only", "rules_and_ai"]
RequestedMode = Literal["rules", "ai"]
Scope = Literal["document", "linked"]
Target = Literal["document", "draft"]
Degradation = Literal["model_unavailable", "not_synthetic", "model_failed"]

_SEVERITY_ORDER = {"error": 0, "warning": 1, "suggestion": 2}
_CATEGORY_ORDER = {
    "schema_error": 0,
    "incomplete_section": 1,
    "broken_reference": 2,
    "stale_evidence": 3,
    "possible_contradiction": 4,
    "unclear_definition": 5,
    "possible_impact": 6,
}
_AI_CATEGORIES = frozenset({"unclear_definition", "possible_contradiction"})
EVIDENCE_STATUSES = frozenset(
    {DocStatus.approved}
)  # what another document must be to support a contradiction
_STATUS_RU = {"draft": "Черновик", "in_review": "На ревью", "approved": "Утверждён", "deprecated": "Устарел"}
NOT_FOUND = "не найден среди доступных вам документов"

# --- the frequency rule (frequency_mismatch/1) ----------------------------------------------------------------------
_FREQUENCIES: tuple[tuple[str, str, str], ...] = (
    ("hourly", "ежечасно", r"ежечасн\w*|каждый\s+час|раз\s+в\s+час|hourly|every\s+hour"),
    (
        "daily",
        "ежедневно",
        r"ежедневн\w*|ежесуточн\w*|каждый\s+день|раз\s+в\s+(?:сутки|день)|daily|every\s+day|once\s+a\s+day",
    ),
    ("weekly", "еженедельно", r"еженедельн\w*|кажд(?:ую|ая)\s+недел\w*|раз\s+в\s+неделю|weekly|every\s+week"),
    ("monthly", "ежемесячно", r"ежемесячн\w*|каждый\s+месяц|раз\s+в\s+месяц|monthly|every\s+month"),
    ("quarterly", "ежеквартально", r"ежеквартальн\w*|раз\s+в\s+квартал|quarterly"),
    ("yearly", "ежегодно", r"ежегодн\w*|раз\s+в\s+год|yearly|annually"),
)
_FREQUENCY_RE = [
    (canon, label, re.compile(rf"(?i)(?<![\w-])(?:{pattern})(?![\w-])"))
    for canon, label, pattern in _FREQUENCIES
]
_FREQUENCY_RU = {canon: label for canon, label, _ in _FREQUENCIES}
# a shared subject: an identifier such as DATASET-DEMO or SEM-INT-002 named in both sentences
_KEY_RE = re.compile(r"(?<![\w-])[A-Z][A-Z0-9]*(?:[-_][A-Z0-9]+)+(?![\w-])")
# conditional / hypothetical wording: the finding is a hypothesis, never a fact (a design word such as «проектный» is
# not a condition — unlike M10's HEDGE_RE)
CONDITIONAL_RE = re.compile(
    r"(?i)(?<![\w-])(если|при\s+условии|в\s+случае|может|могут|могло|возможно|предположительно|планиру\w*|"
    r"предлага\w*|бы|ли|may|might|could|if|unless|whether|planned|proposed)(?![\w-])"
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


# --- the API models --------------------------------------------------------------------------------------------------


class FindingEvidence(BaseModel):
    document_id: str
    title: str
    status: DocStatus | None = None
    revision: str
    quote: str | None = None
    section: str | None = None
    line: int | None = None  # 1-based line of the Markdown body
    field: str | None = None  # a front-matter field (`related_ids`, `relations.<type>`, `updated_at`, …)
    verified_quote: bool = False  # the quote was located verbatim in exactly this revision


class TemplateRef(BaseModel):
    id: str
    version: int
    pinned: bool  # the document names this version (`template_version`); false: the current one was used


class ImpactRef(BaseModel):
    """A reference to the G2 preview of the same proposal (`GET /api/drafts/{id}/impact?depth=1`) — not evidence."""

    draft_id: str
    may_require_review: int
    snapshot_fingerprint: str


class QualityFinding(BaseModel):
    id: str
    category: Category
    severity: Severity
    origin: Origin
    rule: str
    code: str | None = None
    status: FindingStatus = "pending_human_review"
    evidence_state: EvidenceState = "verified"
    hypothesis: bool = False  # conditional wording: a hypothesis, not a verified fact
    statement: str
    evidence: list[FindingEvidence] = []
    template: TemplateRef | None = None
    impact: ImpactRef | None = None
    confidence: float | None = None  # the model's own estimate (origin ai), never a fact
    decided_by: str | None = None
    decided_at: datetime | None = None
    automatically_applied: Literal[False] = False


class ReviewSummary(BaseModel):
    total: int
    errors: int
    warnings: int
    suggestions: int
    decided: int


class QualityReview(BaseModel):
    review_id: str
    policy_version: str = POLICY_VERSION
    target: Target
    target_id: str  # the document id, or the proposal id
    document_id: str
    document_title: str
    reviewed_revision: str  # the document revision, or `sha256:` of the proposal's text
    generation: str
    scope: Scope
    requested_mode: RequestedMode
    mode: Mode
    degraded: bool
    degradation: Degradation | None = None
    model_id: str | None = None
    prompt_version: str | None = None
    status: Literal["completed_with_findings", "completed_no_findings"]
    stale: bool = False  # the document / proposal changed after this review
    created_at: datetime
    created_by: str
    findings: list[QualityFinding]
    summary: ReviewSummary
    model_rejected: dict[str, int] = {}  # model findings dropped, by reason (no text, no ids)
    notes: list[str] = []
    warnings: list[str] = []
    changes_written: Literal[0] = 0
    approved_documents_modified: Literal[0] = 0


class ModelAvailability(BaseModel):
    available: bool
    reason: str | None = None


class QualityReviewState(BaseModel):
    target: Target
    target_id: str
    document_id: str
    current_revision: str
    model: ModelAvailability
    modes: list[RequestedMode]
    latest: QualityReview | None


class QualityReviewRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_revision: str | None = Field(default=None, max_length=200)  # required for a document
    mode: RequestedMode = "rules"
    scope: Scope = "linked"


class FindingDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision


ImpactRunner = Callable[[str], Awaitable[ImpactPreview]]


# --- the store -------------------------------------------------------------------------------------------------------


class QualityReviewStore:
    """Reviews and human decisions in app_state.sqlite3. No prompt and no model reply is stored — only the findings
    (quotes of documents the reader could read) and who decided what."""

    def __init__(self, path: Path | str) -> None:
        self._lock = threading.Lock()
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        with self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS quality_reviews (review_id TEXT PRIMARY KEY, actor TEXT NOT NULL, "
                "target_kind TEXT NOT NULL, target_id TEXT NOT NULL, document_id TEXT NOT NULL, "
                "reviewed_revision TEXT NOT NULL, policy_version TEXT NOT NULL, model_id TEXT, "
                "created_at TEXT NOT NULL, review_json TEXT NOT NULL)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS quality_reviews_by_target "
                "ON quality_reviews (actor, target_kind, target_id, created_at)"
            )
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS quality_finding_decisions (review_id TEXT NOT NULL, finding_id TEXT NOT "
                "NULL, actor TEXT NOT NULL, decision TEXT NOT NULL, decided_at TEXT NOT NULL, "
                "PRIMARY KEY (review_id, finding_id))"
            )

    def save(self, actor: str, review: QualityReview) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO quality_reviews (review_id, actor, target_kind, target_id, document_id, "
                "reviewed_revision, policy_version, model_id, created_at, review_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    review.review_id,
                    actor,
                    review.target,
                    review.target_id,
                    review.document_id,
                    review.reviewed_revision,
                    review.policy_version,
                    review.model_id,
                    review.created_at.isoformat(),
                    review.model_dump_json(),
                ),
            )
            old = [
                row[0]
                for row in self._conn.execute(
                    "SELECT review_id FROM quality_reviews WHERE actor = ? AND target_kind = ? AND target_id = ? "
                    "ORDER BY created_at DESC, rowid DESC LIMIT -1 OFFSET ?",
                    (actor, review.target, review.target_id, KEEP_REVIEWS),
                )
            ]
            for review_id in old:
                self._conn.execute("DELETE FROM quality_finding_decisions WHERE review_id = ?", (review_id,))
                self._conn.execute("DELETE FROM quality_reviews WHERE review_id = ?", (review_id,))

    def latest(self, actor: str, target: str, target_id: str) -> QualityReview | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT review_json FROM quality_reviews WHERE actor = ? AND target_kind = ? AND target_id = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (actor, target, target_id),
            ).fetchone()
        return self._with_decisions(QualityReview.model_validate_json(row[0])) if row else None

    def get(self, actor: str, review_id: str) -> QualityReview | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT review_json FROM quality_reviews WHERE review_id = ? AND actor = ?",
                (review_id, actor),
            ).fetchone()
        return self._with_decisions(QualityReview.model_validate_json(row[0])) if row else None

    def decide(self, actor: str, review_id: str, finding_id: str, decision: Decision, at: datetime) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO quality_finding_decisions (review_id, finding_id, actor, decision, decided_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (review_id, finding_id, actor, decision, at.isoformat()),
            )

    def _with_decisions(self, review: QualityReview) -> QualityReview:
        with self._lock:
            rows = self._conn.execute(
                "SELECT finding_id, actor, decision, decided_at FROM quality_finding_decisions WHERE review_id = ?",
                (review.review_id,),
            ).fetchall()
        decided = {r[0]: r for r in rows}
        findings = [
            f.model_copy(
                update={
                    "status": decided[f.id][2],
                    "decided_by": decided[f.id][1],
                    "decided_at": datetime.fromisoformat(decided[f.id][3]),
                }
            )
            if f.id in decided
            else f
            for f in review.findings
        ]
        return review.model_copy(update={"findings": findings, "summary": _summary(findings)})

    def close(self) -> None:
        with self._lock:
            self._conn.close()


# --- helpers ---------------------------------------------------------------------------------------------------------


def _summary(findings: list[QualityFinding]) -> ReviewSummary:
    by = Counter(f.severity for f in findings)
    return ReviewSummary(
        total=len(findings),
        errors=by["error"],
        warnings=by["warning"],
        suggestions=by["suggestion"],
        decided=sum(1 for f in findings if f.status != "pending_human_review"),
    )


def _finding_id(finding: QualityFinding) -> str:
    key = json.dumps(
        [
            finding.category,
            finding.origin,
            finding.rule,
            finding.code,
            finding.statement,
            [(e.document_id, e.quote, e.field, e.section, e.line) for e in finding.evidence],
        ],
        ensure_ascii=False,
    )
    return "QF-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def _finding(**values: object) -> QualityFinding:
    finding = QualityFinding(id="QF-pending", **values)
    return finding.model_copy(update={"id": _finding_id(finding)})


@dataclass(frozen=True)
class _Line:
    number: int  # 1-based body line
    text: str
    section: str | None


def _lines(body: str) -> list[_Line]:
    """Every body line with the heading it stands under; lines inside code fences carry no prose."""
    out: list[_Line] = []
    section: str | None = None
    fenced = False
    for number, text in enumerate(body.splitlines(), start=1):
        if _FENCE_RE.match(text):
            fenced = not fenced
            out.append(_Line(number, "", section))
            continue
        if not fenced and (heading := _HEADING_RE.match(text)):
            section = heading.group(2).strip()
        out.append(_Line(number, "" if fenced else text, section))
    return out


def _prose(body: str) -> Iterator[_Line]:
    """Lines that can carry a claim: not headings, tables, quotes of the template («> …») or code."""
    for line in _lines(body):
        stripped = line.text.strip()
        if not stripped or stripped.startswith(("#", "|", ">", "<!--")):
            continue
        yield line


def _norm(text: str) -> str:
    return " ".join(text.split())


def _locate(body: str, quote: str) -> _Line | None:
    """Where a quote stands verbatim (whitespace-normalised) in this body; None if it does not."""
    wanted = _norm(quote)
    if len(wanted) < MIN_QUOTE_CHARS:
        return None
    lines = _lines(body)
    for line in lines:
        if wanted in _norm(line.text):
            return line
    joined, starts = "", []  # a quote across lines
    for line in lines:
        starts.append((len(joined), line))
        joined += _norm(line.text) + " "
    at = joined.find(wanted)
    if at < 0:
        return None
    found = starts[0][1]
    for offset, line in starts:
        if offset > at:
            break
        found = line
    return found


def _evidence(doc: DocumentRecord, **values: object) -> FindingEvidence:
    return FindingEvidence(
        document_id=doc.id,
        title=doc.title,
        status=doc.status,
        revision=doc.revision,
        **values,
    )


def _section_of(doc: DocumentRecord, number: int | None) -> str | None:
    if number is None:
        return None
    for line in _lines(doc.body):
        if line.number == number:
            return line.section
    return None


# --- the rules -------------------------------------------------------------------------------------------------------


def _schema(doc: DocumentRecord) -> list[QualityFinding]:
    return [
        _finding(
            category="schema_error",
            severity=issue.severity,
            origin="rules",
            rule="validator",
            code=issue.code,
            statement=issue.message,
            evidence=[_evidence(doc, field=issue.field)],
        )
        for issue in doc.warnings
    ][:MAX_PER_RULE]


def _load_issues(path: str, issues: list[LoadIssue], document_id: str, revision: str) -> list[QualityFinding]:
    return [
        _finding(
            category="schema_error",
            severity="error",
            origin="rules",
            rule="validator",
            code=issue.code,
            statement=issue.message,
            evidence=[FindingEvidence(document_id=document_id, title=document_id, revision=revision)],
        )
        for issue in issues
    ][:MAX_PER_RULE] or [
        _finding(
            category="schema_error",
            severity="error",
            origin="rules",
            rule="validator",
            code="unparsed",
            statement=f"Текст {path} не разобран как документ.",
            evidence=[FindingEvidence(document_id=document_id, title=document_id, revision=revision)],
        )
    ]


def _sections(doc: DocumentRecord, templates: TemplateRegistry, notes: list[str]) -> list[QualityFinding]:
    found: list[QualityFinding] = []
    if not doc.template_id:
        notes.append("Документ не привязан к шаблону (поле template) — полнота разделов не проверялась.")
    else:
        pinned = doc.template_version is not None
        template = templates.get(doc.template_id, doc.template_version)
        if template is None:
            version = f" v{doc.template_version}" if pinned else ""
            notes.append(
                f"Шаблон «{doc.template_id}»{version} не найден в реестре — полнота разделов не проверена."
            )
        else:
            ref = TemplateRef(id=template.id, version=template.version, pinned=pinned)
            unpinned = "" if pinned else " (версия не закреплена в документе — проверено по текущей)"
            for name in missing_sections(template, doc.body):
                found.append(
                    _finding(
                        category="incomplete_section",
                        severity="warning",
                        origin="rules",
                        rule="template_sections/1",
                        code="template_section_missing",
                        statement=(
                            f"Нет обязательного раздела «{name}» шаблона «{template.title}» v{template.version}"
                            f"{unpinned}."
                        ),
                        evidence=[_evidence(doc, section=name)],
                        template=ref,
                    )
                )
            required = {s.casefold() for s in template.sections}
            lines = _lines(doc.body)
            for index, line in enumerate(lines):
                heading = _HEADING_RE.match(line.text)
                if not heading or heading.group(2).strip().casefold() not in required:
                    continue
                rest: list[str] = []
                for after in lines[index + 1 :]:
                    if _HEADING_RE.match(after.text):
                        break
                    rest.append(after.text)
                if not any(text.strip() for text in rest):
                    name = heading.group(2).strip()
                    found.append(
                        _finding(
                            category="incomplete_section",
                            severity="warning",
                            origin="rules",
                            rule="template_sections/1",
                            code="empty_section",
                            statement=f"Раздел «{name}» шаблона «{template.title}» v{template.version} пуст.",
                            evidence=[
                                _evidence(
                                    doc,
                                    quote=line.text.strip(),
                                    section=name,
                                    line=line.number,
                                    verified_quote=True,
                                )
                            ],
                            template=ref,
                        )
                    )
    for line in _lines(doc.body):
        if PLACEHOLDER in line.text and len(found) < MAX_PER_RULE:
            found.append(
                _finding(
                    category="incomplete_section",
                    severity="warning",
                    origin="rules",
                    rule="template_sections/1",
                    code="unresolved_placeholder",
                    statement=f"Осталась пометка «{PLACEHOLDER}»: место не заполнено.",
                    evidence=[
                        _evidence(
                            doc,
                            quote=line.text.strip()[:MAX_QUOTE_CHARS],
                            section=line.section,
                            line=line.number,
                            verified_quote=True,
                        )
                    ],
                )
            )
    return found[:MAX_PER_RULE]


_UNRESOLVED_TEXT = {
    "missing": "Ссылка [[{raw}]] ведёт на документ, который " + NOT_FOUND + ".",
    "title_link": "Ссылка [[{raw}]] указывает название, а не ID документа: замените её ссылкой по ID.",
    "ambiguous_title": "Ссылка [[{raw}]] указывает название, подходящее нескольким документам: укажите ID.",
    "self": "Ссылка [[{raw}]] указывает на сам документ.",
}


def _broken(snapshot: KnowledgeSnapshot, doc: DocumentRecord) -> list[QualityFinding]:
    found: list[QualityFinding] = []
    for link in unresolved_links(snapshot, doc):
        found.append(
            _finding(
                category="broken_reference",
                severity="suggestion" if link.reason == "self" else "warning",
                origin="rules",
                rule="links/1",
                code=f"wikilink_{link.reason}",
                statement=_UNRESOLVED_TEXT[link.reason].format(raw=link.raw_target),
                evidence=[
                    _evidence(
                        doc,
                        quote=link.excerpt[:MAX_QUOTE_CHARS],
                        line=link.line,
                        section=_section_of(doc, link.line),
                        verified_quote=True,
                    )
                ],
            )
        )
    seen: set[tuple[str, str]] = set()
    for rel in doc.relations:
        if (
            rel.field == "body"
            or rel.target.lower() == doc.id.lower()
            or snapshot.get(rel.target) is not None
        ):
            continue
        key = (rel.field, rel.target.lower())
        if key in seen:
            continue
        seen.add(key)
        found.append(
            _finding(
                category="broken_reference",
                severity="warning",
                origin="rules",
                rule="links/1",
                code="declared_link_missing",
                statement=f"Связь {rel.field} указывает на {rel.target} — документ {NOT_FOUND}.",
                evidence=[_evidence(doc, field=rel.field)],
            )
        )
    return found[:MAX_PER_RULE]


def _deprecated_targets(snapshot: KnowledgeSnapshot, doc: DocumentRecord) -> list[QualityFinding]:
    if doc.status == DocStatus.deprecated:
        return []  # a deprecated document pointing at another deprecated one is history, not a defect
    first: dict[str, FindingEvidence] = {}
    targets: dict[str, DocumentRecord] = {}
    for rel in doc.relations:
        target = snapshot.get(rel.target)
        if target is None or target.id == doc.id or target.status != DocStatus.deprecated:
            continue
        key = target.id.lower()
        if key in first:
            continue
        targets[key] = target
        if rel.field == "body":
            excerpt = next((w.excerpt for w in doc.wikilinks if w.line == rel.line), None)
            first[key] = _evidence(
                doc,
                quote=excerpt[:MAX_QUOTE_CHARS] if excerpt else None,
                line=rel.line,
                section=_section_of(doc, rel.line),
                verified_quote=excerpt is not None,
            )
        else:
            first[key] = _evidence(doc, field=rel.field)
    found: list[QualityFinding] = []
    for key, target in sorted(targets.items()):
        successors = sorted(
            (
                d
                for d in snapshot.documents.values()
                if d.status in (DocStatus.approved, DocStatus.deprecated)
                and any(r.type == RelationType.supersedes and r.target.lower() == key for r in d.relations)
            ),
            key=lambda d: d.id,
        )
        replaced = (
            f" Замена объявлена: {successors[0].id} «{successors[0].title}»."
            if successors
            else " Замена не объявлена."
        )
        found.append(
            _finding(
                category="stale_evidence",
                severity="warning",
                origin="rules",
                rule="deprecated_target/1",
                code="link_to_deprecated",
                statement=f"Ссылается на документ {target.id} «{target.title}» в статусе «Устарел».{replaced}",
                evidence=[first[key], _evidence(target)],
            )
        )
    return found[:MAX_PER_RULE]


@dataclass(frozen=True)
class _Claim:
    subject: str
    frequency: str
    sentence: str
    line: _Line
    negated: bool
    conditional: bool


def _claims(doc: DocumentRecord) -> list[_Claim]:
    claims: list[_Claim] = []
    for line in _prose(doc.body):
        for sentence in split_sentences(line.text):
            frequencies = {canon for canon, _, pattern in _FREQUENCY_RE if pattern.search(sentence)}
            if len(frequencies) != 1:
                continue  # none, or several in one sentence: no single claim to compare
            subjects = {m.group(0) for m in _KEY_RE.finditer(sentence)}
            for subject in sorted(subjects):
                claims.append(
                    _Claim(
                        subject=subject,
                        frequency=next(iter(frequencies)),
                        sentence=sentence[:MAX_QUOTE_CHARS],
                        line=line,
                        negated=NEGATION_RE.search(sentence) is not None,
                        conditional=CONDITIONAL_RE.search(sentence) is not None,
                    )
                )
    return claims


def _linked(snapshot: KnowledgeSnapshot, doc: DocumentRecord) -> list[DocumentRecord]:
    """Visible documents explicitly linked to `doc` in either direction (WikiLink, related_ids, typed relation)."""
    ids = {rel.target.lower() for rel in doc.relations}
    for other in snapshot.documents.values():
        if any(rel.target.lower() == doc.id.lower() for rel in other.relations):
            ids.add(other.id.lower())
    ids.discard(doc.id.lower())
    linked = [d for key in ids if (d := snapshot.get(key)) is not None]
    return sorted(linked, key=lambda d: d.id)[:MAX_LINKED]


def _frequency(snapshot: KnowledgeSnapshot, doc: DocumentRecord) -> tuple[list[QualityFinding], int]:
    """frequency_mismatch/1: the reviewed document and an explicitly linked APPROVED document each state a single
    frequency about the same key in one sentence, and the frequencies differ. Two exact quotes; a negation in either
    sentence is no contradiction (counted, not shown); a conditional one is a hypothesis."""
    mine = _claims(doc)
    if not mine:
        return [], 0
    found: list[QualityFinding] = []
    suppressed = 0
    seen: set[tuple[str, str]] = set()
    for other in _linked(snapshot, doc):
        if other.status not in EVIDENCE_STATUSES:
            continue
        for theirs in _claims(other):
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
                    suppressed += 1
                    seen.add(key)
                    continue
                seen.add(key)
                hypothesis = claim.conditional or theirs.conditional
                statement = (
                    f"Периодичность для {claim.subject} расходится: здесь — «{_FREQUENCY_RU[claim.frequency]}», "
                    f"в документе {other.id} «{other.title}» — «{_FREQUENCY_RU[theirs.frequency]}»."
                )
                if hypothesis:
                    statement = "Гипотеза (условная формулировка, не установленный факт). " + statement
                found.append(
                    _finding(
                        category="possible_contradiction",
                        severity="suggestion" if hypothesis else "warning",
                        origin="rules",
                        rule="frequency_mismatch/1",
                        code="frequency_mismatch",
                        hypothesis=hypothesis,
                        statement=statement,
                        evidence=[
                            _evidence(
                                doc,
                                quote=claim.sentence,
                                section=claim.line.section,
                                line=claim.line.number,
                                verified_quote=True,
                            ),
                            _evidence(
                                other,
                                quote=theirs.sentence,
                                section=theirs.line.section,
                                line=theirs.line.number,
                                verified_quote=True,
                            ),
                        ],
                    )
                )
    return found[:MAX_PER_RULE], suppressed


# --- the model layer -------------------------------------------------------------------------------------------------


def _verify(
    replies: list[ReplyFinding], reviewed: DocumentRecord, context: list[DocumentRecord]
) -> tuple[list[QualityFinding], Counter[str]]:
    """Every quote is located verbatim in the document it names (one of those the model was given); what cannot be
    grounded is dropped and counted. Nothing the model says is a fact."""
    by_id = {d.id.lower(): d for d in context}
    rejected: Counter[str] = Counter()
    found: list[QualityFinding] = []
    for reply in replies:
        if reply.category not in _AI_CATEGORIES:
            rejected["category_not_allowed"] += 1
            continue
        evidence: list[FindingEvidence] = []
        reasons: set[str] = set()
        for quote in reply.quotes:
            doc = by_id.get(quote.document_id.lower())
            if doc is None:
                reasons.add("unknown_source")
                continue
            place = _locate(doc.body, quote.quote)
            if place is None:
                reasons.add("quote_not_found")
                continue
            text = _norm(quote.quote)[:MAX_QUOTE_CHARS]
            if any(e.document_id == doc.id and e.quote == text for e in evidence):
                continue
            evidence.append(
                _evidence(doc, quote=text, section=place.section, line=place.number, verified_quote=True)
            )
        if reply.category == "unclear_definition":
            evidence = [e for e in evidence if e.document_id == reviewed.id]
        if not evidence:
            reason = (
                "unknown_source"
                if "unknown_source" in reasons
                else "quote_not_found"
                if "quote_not_found" in reasons
                else "no_quote"
            )
            rejected[reason] += 1
            continue
        state: EvidenceState = "verified"
        hypothesis = reply.conditional or any(CONDITIONAL_RE.search(e.quote or "") for e in evidence)
        statement = reply.statement
        if reply.category == "possible_contradiction":
            documents = {e.document_id for e in evidence}
            if reviewed.id not in documents or len(documents) < 2:
                state = "insufficient_evidence"
                statement += " — недостаточно доказательств: нет двух проверенных цитат из разных документов."
            elif any(NEGATION_RE.search(e.quote or "") for e in evidence):
                state = "insufficient_evidence"
                statement += " — в цитате есть отрицание: расхождение не подтверждено."
        severity: Severity = (
            "warning"
            if reply.category == "possible_contradiction" and state == "verified" and not hypothesis
            else "suggestion"
        )
        found.append(
            _finding(
                category=reply.category,
                severity=severity,
                origin="ai",
                rule="model",
                evidence_state=state,
                hypothesis=hypothesis,
                statement=statement,
                evidence=evidence,
                confidence=reply.confidence,
            )
        )
    return found, rejected


# --- the service -----------------------------------------------------------------------------------------------------


@dataclass
class _Subject:
    kind: Target
    target_id: str
    document_id: str
    title: str
    revision: str
    record: DocumentRecord | None  # None: the proposal's text does not parse
    load_issues: list[LoadIssue]
    path: str


class QualityReviewService:
    def __init__(
        self,
        store: QualityReviewStore,
        *,
        knowledge: KnowledgeService,
        proposals: ProposalService,
        templates: TemplateRegistry,
        provider: object,
        model_enabled: bool,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store = store
        self.provider = provider  # an AIProvider; the review uses its optional `review_quality` capability
        self._knowledge = knowledge
        self._proposals = proposals
        self._templates = templates
        self._model_enabled = model_enabled
        self._clock = clock

    # --- availability ----------------------------------------------------------------------------------------------

    def model_state(self, record: DocumentRecord | None) -> tuple[ModelAvailability, Degradation | None]:
        if not self._model_enabled:
            return ModelAvailability(
                available=False,
                reason="Расширенная проверка выключена настройкой QUALITY_REVIEW_MODEL_ENABLED=false — доступна "
                "проверка по правилам.",
            ), "model_unavailable"
        if not getattr(self.provider, "supports_quality_review", False):
            mode = getattr(self.provider, "mode", "mock")
            return ModelAvailability(
                available=False,
                reason=f"Языковая модель не подключена (режим {mode}) — доступна только проверка по правилам.",
            ), "model_unavailable"
        if record is None or not record.synthetic:
            return ModelAvailability(
                available=False,
                reason="Расширенная проверка доступна только для синтетических документов (synthetic: true): "
                "реальные материалы в модель не отправляются (DEF-06).",
            ), "not_synthetic"
        return ModelAvailability(available=True), None

    # --- the subject: a document of the reader's snapshot, or the text of a proposal ---------------------------------

    async def _document(self, user: UserContext, document_id: str) -> tuple[KnowledgeSnapshot, _Subject]:
        snapshot = await self._knowledge.snapshot(user)
        doc = snapshot.get(document_id)
        if doc is None or document_id.lower() in snapshot.duplicates:
            raise ApiError(404, "document_not_found", f"Документ {document_id} не найден.")
        return snapshot, _Subject("document", doc.id, doc.id, doc.title, doc.revision, doc, [], doc.path)

    async def _draft(self, user: UserContext, draft_id: str) -> tuple[KnowledgeSnapshot, _Subject]:
        detail = await self._proposals.get(user, draft_id)  # 404 for a proposal the reader may not read
        snapshot = await self._knowledge.snapshot(user)
        data = detail.proposed_content.encode("utf-8")
        revision = "sha256:" + hashlib.sha256(data).hexdigest()
        base = snapshot.get(detail.document_id)
        issues: list[LoadIssue] = []
        record = build_record(
            data,
            path=detail.document_path,
            source=detail.source,
            source_uri_for=base.source_uri if base is not None else f"{detail.source}://{{id}}",
            revision=revision,
            updated_at=None,
            is_demo=base.is_demo if base is not None else False,
            issues=issues,
        )
        if record is not None and record.id.lower() != detail.document_id.lower():
            issues.append(
                LoadIssue(
                    path=detail.document_path,
                    code="document_id_changed",
                    message=f"Идентификатор документа не меняется: {detail.document_id}, а в тексте — {record.id}.",
                )
            )
            record = None
        title = record.title if record is not None else detail.document_id
        return snapshot, _Subject(
            "draft", detail.id, detail.document_id, title, revision, record, issues, detail.document_path
        )

    async def _subject(
        self, user: UserContext, target: Target, target_id: str
    ) -> tuple[KnowledgeSnapshot, _Subject]:
        return await (
            self._document(user, target_id) if target == "document" else self._draft(user, target_id)
        )

    # --- entry points ----------------------------------------------------------------------------------------------

    async def state(self, user: UserContext, target: Target, target_id: str) -> QualityReviewState:
        snapshot, subject = await self._subject(user, target, target_id)
        model, _ = self.model_state(subject.record)
        latest = self.store.latest(user.user_id, target, subject.target_id)
        return QualityReviewState(
            target=target,
            target_id=subject.target_id,
            document_id=subject.document_id,
            current_revision=subject.revision,
            model=model,
            modes=["rules", "ai"] if model.available else ["rules"],
            latest=self._visible(latest, snapshot, subject) if latest else None,
        )

    async def run(
        self,
        user: UserContext,
        target: Target,
        target_id: str,
        request: QualityReviewRun,
        impact: ImpactRunner | None = None,
    ) -> QualityReview:
        snapshot, subject = await self._subject(user, target, target_id)
        if target == "document" and request.base_revision != subject.revision:
            raise ApiError(
                409,
                "quality_review_stale_revision",
                "Документ изменился после того, как вы открыли его. Обновите документ и запустите проверку снова.",
                {"current_revision": subject.revision, "base_revision": request.base_revision or ""},
            )
        findings: list[QualityFinding] = []
        notes: list[str] = []
        warnings: list[str] = []
        record = subject.record
        if record is None:
            findings += _load_issues(subject.path, subject.load_issues, subject.document_id, subject.revision)
            notes.append("Текст не разобран как документ — остальные проверки не выполнялись.")
        else:
            findings += _schema(record)
            findings += _sections(record, self._templates, notes)
            findings += _broken(snapshot, record)
            findings += _deprecated_targets(snapshot, record)
            if request.scope == "linked":
                contradictions, suppressed = _frequency(snapshot, record)
                findings += contradictions
                if suppressed:
                    notes.append(
                        f"Не считаются противоречием ({suppressed}): в одной из цитат есть отрицание — правила не "
                        "могут подтвердить смысл."
                    )
                if target == "draft" and impact is not None:
                    findings += await self._impact(impact, subject.target_id, notes)
            else:
                notes.append("Глубина «Только документ»: связанные документы не сравнивались.")
            if target == "document" and record.id.lower() in self._knowledge.stale_ids(snapshot):
                warnings.append(
                    "Индекс этого документа не обновлялся после последней синхронизации: проверена последняя "
                    "прочитанная ревизия."
                )

        mode: Mode = "rules_only"
        degradation: Degradation | None = None
        model_id: str | None = None
        rejected: Counter[str] = Counter()
        if request.mode == "ai":
            availability, why = self.model_state(record)
            if not availability.available or record is None:
                degradation = why
                warnings.append(
                    f"Модель не использовалась: {availability.reason} Показана проверка по правилам."
                )
            else:
                context = [record, *self._model_context(snapshot, record, request.scope)]
                try:
                    reply = await self.provider.review_quality(  # type: ignore[attr-defined]
                        QualityReviewRequest(
                            documents=tuple(
                                QualityReviewDocument(d.id, d.title, d.revision, d.body) for d in context
                            )
                        )
                    )
                    parsed = parse_reply(reply)
                except Exception as exc:  # any adapter failure: the rules stand, the degradation is said
                    logger.warning(
                        "quality review model failed target=%s error=%s", target, type(exc).__name__
                    )
                    degradation = "model_failed"
                    warnings.append(
                        "Модель не ответила или ответила не по формату — показана проверка по правилам."
                    )
                else:
                    ai_findings, rejected = _verify(parsed, record, context)
                    known = {
                        (f.category, tuple((e.document_id, e.quote) for e in f.evidence)) for f in findings
                    }
                    findings += [
                        f
                        for f in ai_findings
                        if (f.category, tuple((e.document_id, e.quote) for e in f.evidence)) not in known
                    ]
                    mode = "rules_and_ai"
                    name = getattr(self.provider, "model", None) or getattr(self.provider, "_model", None)
                    model_id = str(name) if name else type(self.provider).__name__

        findings = sorted(
            {f.id: f for f in findings}.values(),
            key=lambda f: (_SEVERITY_ORDER[f.severity], _CATEGORY_ORDER[f.category], f.origin, f.id),
        )[:MAX_FINDINGS]
        result = QualityReview(
            review_id=uuid.uuid4().hex,
            target=target,
            target_id=subject.target_id,
            document_id=subject.document_id,
            document_title=subject.title,
            reviewed_revision=subject.revision,
            generation=self._knowledge.generation_label(snapshot),
            scope=request.scope,
            requested_mode=request.mode,
            mode=mode,
            degraded=degradation is not None,
            degradation=degradation,
            model_id=model_id,
            prompt_version=PROMPT_VERSION if mode == "rules_and_ai" else None,
            status="completed_with_findings" if findings else "completed_no_findings",
            created_at=self._clock(),
            created_by=user.user_id,
            findings=findings,
            summary=_summary(findings),
            model_rejected=dict(sorted(rejected.items())),
            notes=notes,
            warnings=warnings,
        )
        self.store.save(user.user_id, result)
        logger.info(
            "quality review target=%s mode=%s findings=%d model_rejected=%d degradation=%s",
            target,
            mode,
            len(findings),
            sum(rejected.values()),
            degradation,
        )
        return result

    async def decide(
        self, user: UserContext, review_id: str, finding_id: str, decision: Decision
    ) -> QualityReview:
        stored = self.store.get(user.user_id, review_id)
        if stored is None:  # another reader's review is not found either
            raise ApiError(404, "quality_review_not_found", "Проверка качества не найдена.")
        snapshot, subject = await self._subject(user, stored.target, stored.target_id)
        visible = self._visible(stored, snapshot, subject)
        if not any(f.id == finding_id for f in visible.findings):
            raise ApiError(404, "finding_not_found", "Замечание не найдено в этой проверке.")
        if visible.stale:
            raise ApiError(
                409,
                "quality_review_stale",
                "Документ изменился после проверки: решение по замечанию не сохраняется. Запустите проверку заново.",
                {"current_revision": subject.revision, "reviewed_revision": stored.reviewed_revision},
            )
        self.store.decide(user.user_id, review_id, finding_id, decision, self._clock())
        updated = self.store.get(user.user_id, review_id)
        assert updated is not None
        return self._visible(updated, snapshot, subject)

    # --- helpers ---------------------------------------------------------------------------------------------------

    @staticmethod
    def _visible(review: QualityReview, snapshot: KnowledgeSnapshot, subject: _Subject) -> QualityReview:
        """A stored review as the reader may see it NOW: findings whose evidence names a document the reader can no
        longer see are omitted (no id, no title, no count); `stale` when the subject moved since the review."""
        own = subject.document_id.lower()
        findings = [
            f
            for f in review.findings
            if all(
                e.document_id.lower() == own or snapshot.get(e.document_id) is not None for e in f.evidence
            )
        ]
        return review.model_copy(
            update={
                "findings": findings,
                "summary": _summary(findings),
                "status": "completed_with_findings" if findings else "completed_no_findings",
                "stale": review.reviewed_revision != subject.revision,
            }
        )

    @staticmethod
    def _model_context(
        snapshot: KnowledgeSnapshot, doc: DocumentRecord, scope: Scope
    ) -> list[DocumentRecord]:
        """Linked APPROVED SYNTHETIC documents only (DEF-06): nothing else is ever put in front of a model."""
        if scope != "linked":
            return []
        return [d for d in _linked(snapshot, doc) if d.synthetic and d.status == DocStatus.approved][
            :MAX_MODEL_LINKED
        ]

    @staticmethod
    async def _impact(impact: ImpactRunner, draft_id: str, notes: list[str]) -> list[QualityFinding]:
        try:
            preview = await impact(draft_id)
        except ApiError as exc:
            notes.append(f"Влияние изменений не посчитано: {exc.message}")
            return []
        if preview.summary.may_require_review <= 0:
            return []
        count = preview.summary.may_require_review
        return [
            _finding(
                category="possible_impact",
                severity="suggestion",
                origin="rules",
                rule="impact_preview/1",
                code="may_require_review",
                statement=(
                    f"Изменение может потребовать проверки связанных объектов: {count}. Подробности — в разделе "
                    "«Влияние изменений»; это ссылка на его результат, а не отдельное доказательство."
                ),
                impact=ImpactRef(
                    draft_id=draft_id,
                    may_require_review=count,
                    snapshot_fingerprint=preview.snapshot_fingerprint,
                ),
            )
        ]
