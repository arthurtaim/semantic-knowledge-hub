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

import asyncio
import functools
import hashlib
import json
import logging
import re
import sqlite3
import threading
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.adapters.ai.base import QualityReviewDocument, QualityReviewRequest
from app.adapters.ai.quality_protocol import PROMPT_VERSION, ReplyFinding, parse_reply
from app.adapters.knowledge.base import KnowledgeSnapshot
from app.adapters.knowledge.records import build_record
from app.domain.attribution import clauses, elliptical, relative, roles, subjects
from app.domain.headings import atx_heading
from app.domain.models import DocStatus, DocumentRecord, LoadIssue, RelationType, SourceType, UserContext
from app.domain.sentences import FENCE_RE, PROSE_KINDS, SentenceIndex, normalize, table_blocks
from app.domain.template_registry import TemplateRegistry
from app.domain.templates import PLACEHOLDER, missing_sections
from app.errors import ApiError
from app.services.impact import ImpactPreview
from app.services.knowledge import KnowledgeService
from app.services.links import unresolved_links
from app.services.proposals import ProposalService, withheld_draft_error
from app.services.relationship_discovery.extract import NEGATION_RE

logger = logging.getLogger(__name__)

# The rules and the quote verification are pure CPU over immutable records. They run on these bounded workers — never
# on the default pool the knowledge repository reads through — so many large reviews at once queue here instead of
# stalling document reads for everyone (re-audit #2, R2-01; the same pattern as the impact preview, DEF-M12-005).
QUALITY_WORKERS = 2
_WORKER = ThreadPoolExecutor(max_workers=QUALITY_WORKERS, thread_name_prefix="skh-quality")


async def _off_loop[**P, T](fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """`fn(*args, **kwargs)` on the quality-review workers; the caller's event loop stays free while it runs."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_WORKER, functools.partial(fn, *args, **kwargs))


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
# the same block syntax as the sentence segmenter, so a section and a sentence agree on what is a heading or code
_FENCE_RE = FENCE_RE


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
    # every document besides the reviewed one this finding drew on — a successor named in its text, every document
    # the model read; the finding is omitted as soon as any of them is no longer visible to the reader
    sources: list[str] = []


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
    model_context: list[str] = []  # the linked documents the model read next to the reviewed one
    notes: list[str] = []
    note_sources: dict[
        str, list[str]
    ] = {}  # a note that counts other documents → their ids (withdrawn if hidden)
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
    (quotes of documents the reader could read) and who decided what.

    The two tables are created at startup only while the feature is on (`create_schema`; QUALITY_REVIEW_ENABLED=false
    writes nothing, not even the schema — DEF-M12-016). Otherwise they appear on first use (`CREATE TABLE IF NOT
    EXISTS`): a switched-off stand never uses the store, its routes answer 503 before reaching it."""

    def __init__(self, path: Path | str, *, create_schema: bool = True) -> None:
        self._lock = threading.Lock()
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._schema_ready = False
        if create_schema:
            with self._lock:
                self._ready()

    def _ready(self) -> None:
        """Create the tables once (the caller holds the lock); existing tables are never changed."""
        if self._schema_ready:
            return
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
        self._schema_ready = True

    def save(self, actor: str, review: QualityReview) -> None:
        with self._lock:
            self._ready()
            self._save(actor, review)

    def _save(self, actor: str, review: QualityReview) -> None:
        """Insert and prune in one transaction (the caller holds the lock)."""
        with self._conn:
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
            self._ready()
            row = self._conn.execute(
                "SELECT review_json FROM quality_reviews WHERE actor = ? AND target_kind = ? AND target_id = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (actor, target, target_id),
            ).fetchone()
        return self._load(row[0]) if row else None

    def get(self, actor: str, review_id: str) -> QualityReview | None:
        with self._lock:
            self._ready()
            row = self._conn.execute(
                "SELECT review_json FROM quality_reviews WHERE review_id = ? AND actor = ?",
                (review_id, actor),
            ).fetchone()
        return self._load(row[0]) if row else None

    def _load(self, data: str) -> QualityReview | None:
        """A stored review, or None when it does not fit this version's shape (a row written by a newer version, kept
        through a rollback): it is skipped, never a 500."""
        try:
            review = QualityReview.model_validate_json(data)
        except ValidationError:
            logger.warning("quality review row skipped: it does not fit this version")
            return None
        return self._with_decisions(review)

    def decide(self, actor: str, review_id: str, finding_id: str, decision: Decision, at: datetime) -> bool:
        """Record a decision only while the reader's review still exists (pruning runs under the same lock): False if
        it was pruned meanwhile — no orphaned decision row."""
        with self._lock:
            self._ready()
            with self._conn:
                cursor = self._conn.execute(
                    "INSERT OR REPLACE INTO quality_finding_decisions (review_id, finding_id, actor, decision, "
                    "decided_at) SELECT ?, ?, ?, ?, ? WHERE EXISTS "
                    "(SELECT 1 FROM quality_reviews WHERE review_id = ? AND actor = ?)",
                    (review_id, finding_id, actor, decision, at.isoformat(), review_id, actor),
                )
            return cursor.rowcount > 0

    def _with_decisions(self, review: QualityReview) -> QualityReview:
        with self._lock:
            self._ready()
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
    """Every body line with the heading it stands under; lines inside code fences carry no prose. A valid ```skh-table
    block contributes its cells' plain text on the lines where they are written, never its JSON (DEF-M12-017)."""
    out: list[_Line] = []
    section: str | None = None
    fenced = False
    tables = table_blocks(body)
    cell_text: dict[int, str] = {}
    table_end = 0
    for number, text in enumerate(body.splitlines(), start=1):
        if number <= table_end:
            out.append(_Line(number, cell_text.get(number, ""), section))
            continue
        if not fenced and (table := tables.get(number)) is not None:
            table_end = table.end
            cell_text = {}
            for line, cell in table.cells:
                cell_text[line] = f"{cell_text[line]} | {cell}" if line in cell_text else cell
            out.append(_Line(number, "", section))
            continue
        if _FENCE_RE.match(text):
            fenced = not fenced
            out.append(_Line(number, "", section))
            continue
        if not fenced and (heading := atx_heading(text)):  # linear (RA3-01)
            section = heading.text
        out.append(_Line(number, "" if fenced else text, section))
    return out


def _evidence(doc: DocumentRecord, **values: object) -> FindingEvidence:
    return FindingEvidence(
        document_id=doc.id,
        title=doc.title,
        status=doc.status,
        revision=doc.revision,
        **values,
    )


def _section_map(doc: DocumentRecord) -> dict[int, str | None]:
    """Body line → the heading it stands under, built once per document (a lookup per link would be quadratic)."""
    return {line.number: line.section for line in _lines(doc.body)}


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
            raw = doc.body.splitlines()  # a code block counts as content: `_lines` blanks fenced lines
            for index, line in enumerate(lines):
                heading = atx_heading(line.text)
                if not heading or heading.text.casefold() not in required:
                    continue
                level = heading.level
                rest: list[str] = []
                for after in lines[index + 1 :]:
                    sub = atx_heading(after.text)
                    if sub and sub.level <= level:
                        break  # the next section; a deeper heading is part of this one
                    rest.append(raw[after.number - 1])
                if not any(text.strip() for text in rest):
                    name = heading.text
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
        if PLACEHOLDER in line.text and len(found) <= MAX_PER_RULE:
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
    return found[: MAX_PER_RULE + 1]


_UNRESOLVED_TEXT = {
    "missing": "Ссылка [[{raw}]] ведёт на документ, который " + NOT_FOUND + ".",
    "title_link": "Ссылка [[{raw}]] указывает название, а не ID документа: замените её ссылкой по ID.",
    "ambiguous_title": "Ссылка [[{raw}]] указывает название, подходящее нескольким документам: укажите ID.",
    "self": "Ссылка [[{raw}]] указывает на сам документ.",
}


def _broken(snapshot: KnowledgeSnapshot, doc: DocumentRecord) -> list[QualityFinding]:
    """Up to MAX_PER_RULE + 1 findings (one past the cap, so the cut is said)."""
    found: list[QualityFinding] = []
    sections = _section_map(doc)
    for link in unresolved_links(snapshot, doc, limit=MAX_PER_RULE + 1):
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
                        section=sections.get(link.line) if link.line is not None else None,
                        verified_quote=True,
                    )
                ],
            )
        )
    seen: set[tuple[str, str]] = set()
    for rel in doc.relations:
        if len(found) > MAX_PER_RULE:
            break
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
    return found[: MAX_PER_RULE + 1]


def _deprecated_targets(snapshot: KnowledgeSnapshot, doc: DocumentRecord) -> list[QualityFinding]:
    if doc.status == DocStatus.deprecated:
        return []  # a deprecated document pointing at another deprecated one is history, not a defect
    first: dict[str, FindingEvidence] = {}
    targets: dict[str, DocumentRecord] = {}
    sections = _section_map(doc)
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
                section=sections.get(rel.line) if rel.line is not None else None,
                verified_quote=excerpt is not None,
            )
        else:
            first[key] = _evidence(doc, field=rel.field)
    found: list[QualityFinding] = []
    for key, target in sorted(targets.items())[: MAX_PER_RULE + 1]:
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
                sources=[target.id, *([successors[0].id] if successors else [])],
            )
        )
    return found


@dataclass(frozen=True)
class _Claim:
    subject: str
    frequency: str
    sentence: str  # what the person sees: the whole sentence (≤ MAX_QUOTE_CHARS)
    line: int  # the body line where the sentence starts
    section: str | None
    negated: bool
    conditional: bool


def _claims(doc: DocumentRecord) -> list[_Claim]:
    """One claim per SUBJECT of a prose clause naming exactly one frequency. The sentence is the Markdown sentence
    of `app.domain.sentences` — a soft wrap or a list item's continuation line does not cut it, an abbreviation's period
    does not end it (DEF-M12-003/004) — so a negation or a condition anywhere in it governs the claim.

    Attribution (M13.1 R6.1, `app/domain/attribution.py` — the same rule as the assistant's claims and M10): an
    identifier is not a subject just because the sentence names it. A value belongs to the clause that states it
    («SYN-A … ежечасно, а SYN-B — ежедневно»); an identifier governed by a relation word («вместо», «в отличие от»,
    «согласно», «instead of» …) is a mention; the clause's subject is its one free identifier, or several coordinated
    ones («SYN-A и SYN-B»). Several free identifiers that are not coordinated are an ambiguous subject: no claim, so no
    finding. A sentence with ONE free identifier and one frequency keeps it as the subject, wherever the value stands
    (as before: «SYN-A хранит историю, а обновляется ежечасно»)."""
    claims: list[_Claim] = []
    sections = _section_map(doc)
    for sentence in SentenceIndex(doc.body).sentences(PROSE_KINDS):
        text = sentence.text
        if _KEY_RE.search(text) is None:
            continue
        stated = _frequencies(text)
        if not stated:
            continue
        negated = NEGATION_RE.search(text) is not None
        conditional = CONDITIONAL_RE.search(text) is not None
        parts = [(clause, _frequencies(clause), *roles(clause, _KEY_RE)) for clause in clauses(text)]
        priors = [[], *(free for _c, _f, free, _m in parts[:-1])]
        naming = [
            (bool(found), bool(free or mentions or (prior and relative(clause))))
            for (clause, found, free, mentions), prior in zip(parts, priors, strict=True)
        ]
        if elliptical(naming):
            continue  # an unnamed value may be any subject's: no claim (as before R6.1 for two frequencies)
        sole = {k.group(0) for _clause, _stated, free, _mentions in parts for k in free}
        for (clause, frequencies, free, mentions), prior in zip(parts, priors, strict=True):
            if len(frequencies) != 1:
                continue  # none, or several in one clause: no single claim to compare
            if free and prior and relative(clause):
                continue  # the relative clause is about the name before it, its own name is an object: ambiguous
            if free:
                named = subjects(clause, free)
            elif mentions:
                named = []  # a value next to a mention only is about something else («Согласно B, данные …»)
            else:
                named = list(sole) if len(sole) == 1 and len(stated) == 1 else []
            for subject in sorted(set(named)):
                claims.append(
                    _Claim(
                        subject=subject,
                        frequency=next(iter(frequencies)),
                        sentence=text[:MAX_QUOTE_CHARS],
                        line=sentence.line,
                        section=sections.get(sentence.line),
                        negated=negated,
                        conditional=conditional,
                    )
                )
    return claims


def _frequencies(text: str) -> set[str]:
    return {canon for canon, _, pattern in _FREQUENCY_RE if pattern.search(text)}


class _ClaimIndex:
    """The reviewed text's claims by subject (case-folded), in document order, with — per frequency — the first claim
    WITHOUT a negation that names another frequency. Built in O(claims × frequencies)."""

    def __init__(self, claims: list[_Claim]) -> None:
        by_subject: dict[str, list[_Claim]] = {}
        for claim in claims:
            by_subject.setdefault(claim.subject.casefold(), []).append(claim)
        self._frequencies = {s: {c.frequency for c in group} for s, group in by_subject.items()}
        self._first_plain: dict[str, dict[str, _Claim | None]] = {
            s: {
                f: next((c for c in group if not c.negated and c.frequency != f), None) for f in _FREQUENCY_RU
            }
            for s, group in by_subject.items()
        }

    def __bool__(self) -> bool:
        return bool(self._frequencies)

    def differs(self, subject: str, frequency: str) -> bool:
        """Some claim about `subject` names another frequency (negated or not)."""
        return bool(self._frequencies.get(subject, set()) - {frequency})

    def first_plain_other(self, subject: str, frequency: str) -> _Claim | None:
        return self._first_plain.get(subject, {}).get(frequency)


def _linked(snapshot: KnowledgeSnapshot, doc: DocumentRecord) -> list[DocumentRecord]:
    """Visible documents explicitly linked to `doc` in either direction (WikiLink, related_ids, typed relation)."""
    ids = {rel.target.lower() for rel in doc.relations}
    for other in snapshot.documents.values():
        if any(rel.target.lower() == doc.id.lower() for rel in other.relations):
            ids.add(other.id.lower())
    ids.discard(doc.id.lower())
    linked = [d for key in ids if (d := snapshot.get(key)) is not None]
    return sorted(linked, key=lambda d: d.id)[:MAX_LINKED]


def _frequency(
    snapshot: KnowledgeSnapshot, doc: DocumentRecord
) -> tuple[list[QualityFinding], list[tuple[str, str]]]:
    """frequency_mismatch/1: the reviewed document and an explicitly linked APPROVED document each state a single
    frequency about the same key in one sentence, and the frequencies differ. Two exact quotes; a negation in either
    sentence is no contradiction (counted, not shown); a conditional one is a hypothesis.

    For each claim of a linked document (in order) the finding is the FIRST claim of the reviewed text about the same
    subject with another frequency and no negation — the same pair a pairwise loop over both lists finds, answered from
    an index by subject in constant time (DEF-M12-018: many identifiers per sentence made the pairwise loop quadratic).
    """
    mine = _ClaimIndex(_claims(doc))
    if not mine:
        return [], []
    found: list[QualityFinding] = []
    suppressed: set[tuple[str, str]] = set()  # (other document, subject) pairs with only negated mismatches
    seen: set[tuple[str, str]] = set()  # pairs already reported
    for other in _linked(snapshot, doc):
        if other.status not in EVIDENCE_STATUSES:
            continue
        for theirs in _claims(other):
            subject = theirs.subject.casefold()
            key = (other.id, subject)
            if key in seen or not mine.differs(subject, theirs.frequency):
                continue
            claim = None if theirs.negated else mine.first_plain_other(subject, theirs.frequency)
            if claim is None:
                suppressed.add(key)  # only negated mismatches so far; a later plain one is still reported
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
                            section=claim.section,
                            line=claim.line,
                            verified_quote=True,
                        ),
                        _evidence(
                            other,
                            quote=theirs.sentence,
                            section=theirs.section,
                            line=theirs.line,
                            verified_quote=True,
                        ),
                    ],
                )
            )
    return found[: MAX_PER_RULE + 1], sorted(suppressed - seen)


# --- the model layer -------------------------------------------------------------------------------------------------


def _verify(
    replies: list[ReplyFinding], reviewed: DocumentRecord, context: list[DocumentRecord]
) -> tuple[list[QualityFinding], Counter[str]]:
    """Every quote is located verbatim in the document it names (one of those the model was given), inside one block of
    its body; what cannot be grounded is dropped and counted. The sentence around a quote comes from the same segmenter
    as the rules' (`app.domain.sentences`, DEF-M12-003/004). Nothing the model says is a fact."""
    by_id = {d.id.lower(): d for d in context}
    indexes: dict[str, tuple[SentenceIndex, dict[int, str | None]]] = {}  # built once per document
    read = [d.id for d in context if d.id.lower() != reviewed.id.lower()]
    rejected: Counter[str] = Counter()
    found: list[QualityFinding] = []
    for reply in replies:
        if reply.category not in _AI_CATEGORIES:
            rejected["category_not_allowed"] += 1
            continue
        evidence: list[FindingEvidence] = []
        sentences: list[
            str
        ] = []  # the whole sentence each quote was cut from: negation and condition live there
        reasons: set[str] = set()
        for quote in reply.quotes:
            doc = by_id.get(quote.document_id.lower())
            if doc is None:
                reasons.add("unknown_source")
                continue
            if doc.id not in indexes:
                indexes[doc.id] = (SentenceIndex(doc.body), _section_map(doc))
            index, sections = indexes[doc.id]
            place = index.locate(quote.quote) if len(normalize(quote.quote)) >= MIN_QUOTE_CHARS else None
            if place is None or len(place.quote) < MIN_QUOTE_CHARS:
                reasons.add("quote_not_found")
                continue
            sentence = place.sentence.text
            # the person sees the whole sentence (from the same revision) unless it is too long to show
            text = sentence if len(sentence) <= MAX_QUOTE_CHARS else place.quote[:MAX_QUOTE_CHARS]
            if any(e.document_id == doc.id and e.quote == text for e in evidence):
                continue
            line = place.sentence.line
            evidence.append(
                _evidence(doc, quote=text, section=sections.get(line), line=line, verified_quote=True)
            )
            sentences.append(sentence)
        if reply.category == "unclear_definition":
            kept = [(e, t) for e, t in zip(evidence, sentences, strict=True) if e.document_id == reviewed.id]
            evidence, sentences = [e for e, _ in kept], [t for _, t in kept]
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
        hypothesis = reply.conditional or any(CONDITIONAL_RE.search(t) for t in sentences)
        statement = reply.statement
        if reply.category == "possible_contradiction":
            documents = {e.document_id for e in evidence}
            if reviewed.id not in documents or len(documents) < 2:
                state = "insufficient_evidence"
                statement += " — недостаточно доказательств: нет двух проверенных цитат из разных документов."
            elif any(NEGATION_RE.search(t) for t in sentences):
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
                sources=read,  # the model's own words may draw on any document it read
            )
        )
    return found, rejected


def _capped(found: list[QualityFinding], rule: str, notes: list[str]) -> list[QualityFinding]:
    if len(found) > MAX_PER_RULE:
        notes.append(f"Показаны первые {MAX_PER_RULE} замечаний правила {rule}: остальные не показаны.")
    return found[:MAX_PER_RULE]


def _rules(
    snapshot: KnowledgeSnapshot,
    subject: _Subject,
    scope: Scope,
    templates: TemplateRegistry,
    notes: list[str],
) -> tuple[list[QualityFinding], list[tuple[str, str]]]:
    """Every deterministic rule over the subject; each rule's cut is said in the notes."""
    record = subject.record
    if record is None:
        notes.append("Текст не разобран как документ — остальные проверки не выполнялись.")
        return _load_issues(subject.path, subject.load_issues, subject.document_id, subject.revision), []
    findings = _schema(record)
    findings += _capped(_sections(record, templates, notes), "template_sections/1", notes)
    findings += _capped(_broken(snapshot, record), "links/1", notes)
    findings += _capped(_deprecated_targets(snapshot, record), "deprecated_target/1", notes)
    suppressed: list[tuple[str, str]] = []
    if scope == "linked":
        contradictions, suppressed = _frequency(snapshot, record)
        findings += _capped(contradictions, "frequency_mismatch/1", notes)
    else:
        notes.append("Глубина «Только документ»: связанные документы не сравнивались.")
    return findings, suppressed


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
    # the document as it stands in the reader's snapshot (for a proposal: the one it changes; None for a new one)
    base: DocumentRecord | None = None
    creates: bool = False  # a proposal of a NEW document


def _parse_draft(
    content: str, *, path: str, source: SourceType, source_uri_for: str, is_demo: bool
) -> tuple[str, DocumentRecord | None, list[LoadIssue]]:
    """The revision, record and load issues of a draft's text. Parsing up to 512 Ki characters (YAML, Markdown,
    WikiLinks) is pure CPU: it runs on the quality workers like the rules, never on the event loop — a 480 KB draft
    once held every request of the process for 3.8 s per review (re-audit #4, RA4-03)."""
    data = content.encode("utf-8")
    revision = "sha256:" + hashlib.sha256(data).hexdigest()
    issues: list[LoadIssue] = []
    record = build_record(
        data,
        path=path,
        source=source,
        source_uri_for=source_uri_for,
        revision=revision,
        updated_at=None,
        is_demo=is_demo,
        issues=issues,
    )
    return revision, record, issues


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

    def model_state(self, subject: _Subject) -> tuple[ModelAvailability, Degradation | None]:
        """The model only when switched on, the provider has the capability, and EVERY real text it would read is
        synthetic: the reviewed text AND, for a proposal, the document it changes — a proposal cannot make a real
        document synthetic by adding the flag to its own text (DEF-06)."""
        record = subject.record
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
        if record is None:
            return ModelAvailability(
                available=False,
                reason="Текст предложения не разобран как документ — доступна только проверка по правилам.",
            ), "model_unavailable"
        base_real = subject.base is not None and not subject.base.synthetic
        base_unknown = (
            subject.base is None and not subject.creates
        )  # the changed document is not visible: fail closed
        if subject.kind == "draft" and (base_real or base_unknown):
            return ModelAvailability(
                available=False,
                reason="Расширенная проверка доступна только для синтетических документов: документ, который меняет "
                "это предложение, не помечен synthetic: true — реальные материалы в модель не отправляются (DEF-06).",
            ), "not_synthetic"
        if not record.synthetic:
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
        return snapshot, _Subject(
            "document", doc.id, doc.id, doc.title, doc.revision, doc, [], doc.path, base=doc
        )

    async def _draft(self, user: UserContext, draft_id: str) -> tuple[KnowledgeSnapshot, _Subject]:
        detail = await self._proposals.get(user, draft_id)  # 404 for a proposal the reader may not read
        if (
            detail.withheld
        ):  # PRE-05: its base is no longer visible — no review of it, no stored review served
            raise withheld_draft_error()
        snapshot = await self._knowledge.snapshot(user)
        base = snapshot.get(detail.document_id)
        revision, record, issues = await _off_loop(
            _parse_draft,
            detail.proposed_content,
            path=detail.document_path,
            source=detail.source,
            source_uri_for=base.source_uri if base is not None else f"{detail.source}://{{id}}",
            is_demo=base.is_demo if base is not None else False,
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
            "draft",
            detail.id,
            detail.document_id,
            title,
            revision,
            record,
            issues,
            detail.document_path,
            base=base,
            creates=detail.operation == "create",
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
        model, _ = self.model_state(subject)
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
        notes: list[str] = []
        note_sources: dict[str, list[str]] = {}
        warnings: list[str] = []
        record = subject.record
        # the rules are pure CPU over an immutable snapshot: off the event loop (as the parse, `_parse_draft`), so a
        # large text blocks no one
        findings, suppressed = await _off_loop(
            _rules, snapshot, subject, request.scope, self._templates, notes
        )
        if suppressed:
            note = (
                f"Не считаются противоречием ({len(suppressed)}): в одной из цитат есть отрицание — правила не "
                "могут подтвердить смысл."
            )
            notes.append(note)
            note_sources[note] = sorted({other for other, _ in suppressed})
        if record is not None and request.scope == "linked" and target == "draft" and impact is not None:
            findings += await self._impact(impact, subject.target_id, notes)
        if (
            record is not None
            and target == "document"
            and record.id.lower() in self._knowledge.stale_ids(snapshot)
        ):
            warnings.append(
                "Индекс этого документа не обновлялся после последней синхронизации: проверена последняя "
                "прочитанная ревизия."
            )

        mode: Mode = "rules_only"
        degradation: Degradation | None = None
        model_id: str | None = None
        model_context: list[str] = []
        rejected: Counter[str] = Counter()
        if request.mode == "ai":
            availability, why = self.model_state(subject)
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
                    # locating quotes is pure CPU over immutable records: off the event loop, like the rules
                    ai_findings, rejected = await _off_loop(_verify, parsed, record, context)
                    known = {
                        (f.category, tuple((e.document_id, e.quote) for e in f.evidence)) for f in findings
                    }
                    findings += [
                        f
                        for f in ai_findings
                        if (f.category, tuple((e.document_id, e.quote) for e in f.evidence)) not in known
                    ]
                    mode = "rules_and_ai"
                    model_context = [d.id for d in context[1:]]
                    name = getattr(self.provider, "model", None) or getattr(self.provider, "_model", None)
                    model_id = str(name) if name else type(self.provider).__name__

        findings = sorted(
            {f.id: f for f in findings}.values(),
            key=lambda f: (_SEVERITY_ORDER[f.severity], _CATEGORY_ORDER[f.category], f.origin, f.id),
        )
        if len(findings) > MAX_FINDINGS:
            notes.append(f"Показаны первые {MAX_FINDINGS} замечаний из {len(findings)} (по серьёзности).")
            findings = findings[:MAX_FINDINGS]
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
            model_context=model_context,
            notes=notes,
            note_sources=note_sources,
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
        recorded = self.store.decide(user.user_id, review_id, finding_id, decision, self._clock())
        updated = self.store.get(user.user_id, review_id) if recorded else None
        if updated is None:  # pruned by a newer review meanwhile
            raise ApiError(404, "quality_review_not_found", "Проверка качества не найдена.")
        return self._visible(updated, snapshot, subject)

    # --- helpers ---------------------------------------------------------------------------------------------------

    @staticmethod
    def _visible(review: QualityReview, snapshot: KnowledgeSnapshot, subject: _Subject) -> QualityReview:
        """A stored review as the reader may see it NOW: findings whose evidence names a document the reader can no
        longer see are omitted (no id, no title, no count); `stale` when the subject moved since the review."""
        own = subject.document_id.lower()

        def visible(document_id: str) -> bool:
            return document_id.lower() == own or snapshot.get(document_id) is not None

        findings = [
            f
            for f in review.findings
            if all(visible(e.document_id) for e in f.evidence) and all(visible(d) for d in f.sources)
        ]
        # a count that relied on a document now hidden is withdrawn, never recomputed into a hint
        model_hidden = not all(visible(d) for d in review.model_context)
        notes = [n for n in review.notes if all(visible(d) for d in review.note_sources.get(n, []))]
        return review.model_copy(
            update={
                "findings": findings,
                "summary": _summary(findings),
                "status": "completed_with_findings" if findings else "completed_no_findings",
                "stale": review.reviewed_revision != subject.revision,
                "model_context": [d for d in review.model_context if visible(d)],
                "model_rejected": {} if model_hidden else review.model_rejected,
                "notes": notes,
                "note_sources": {n: ids for n, ids in review.note_sources.items() if n in notes},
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
        except Exception as exc:  # the G2 preview failing never fails the review: the rules stand
            logger.warning("quality review impact failed error=%s", type(exc).__name__)
            notes.append("Влияние изменений не посчитано: техническая ошибка расчёта.")
            return []
        if preview.summary.may_require_review <= 0:
            return []
        count = preview.summary.may_require_review
        flagged = [i for i in preview.potentially_affected if i.label == "may_require_review"]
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
                # the count stands only while every document behind it is visible
                sources=sorted(
                    {
                        *(i.id for i in flagged if i.kind == "document"),
                        *(e.source_document_id for i in flagged for e in i.evidence),
                    }
                ),
            )
        ]
