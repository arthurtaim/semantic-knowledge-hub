"""M12-G5 «История решений» (docs/DECISION_HISTORY.md): the decisions a document is tied to, what it replaces and
what replaced it, and the merge request that approved its current revision — from evidence only, read-only.

Evidence, and nothing else:
- the merge request of a revision: the strict R-7 match `ProposalService.merged_approvals` (exactly one merged draft
  has a claim on exactly this revision and it is that draft's merged revision — a commit GitLab itself showed as part
  of its MR, DEF-M12-001 —, the text at that revision is exactly the draft's text, the reader may read the draft). No
  similar commit, no equal text alone, no title, no second guess; GitLab's merger is not stored and is never named;
- a replacement: an explicit typed relations: supersedes declared by a person in a document — never `related_ids`,
  a WikiLink or a title (they are `references`). Two reviewed documents declaring it on EACH OTHER contradict each
  other: neither replacement is confirmed and a note says so (DEF-M12-019);
- a decision: a visible document of type `decision` linked to this one by a declared link (either direction).

Everything is computed per request from ONE READER's snapshot, read once (DEF-M12-007): the document, its links
(`LinkService.links_in` drops what the reader cannot see), the MR matches and the generation label all come from that
same snapshot, so a sync landing mid-request can never mix two snapshots into one answer. Keyed by the stable document
id, so a renamed file keeps its history. Nothing is stored or written.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.domain.models import DocStatus, DocType, DocumentRecord, UserContext
from app.errors import ApiError
from app.services.knowledge import KnowledgeService
from app.services.links import LinkService, LinkVia
from app.services.proposals import MergedApproval, ProposalService, SnapshotRevisions

DECISION_ALGORITHM = "decision_history/1"
NOT_VERIFIED = "Для этой ревизии не удалось подтвердить связь с MR."
VERIFIED = (
    "GitLab подтверждает, что эта ревизия получена через этот MR, и её текст в точности совпадает с текстом "
    "предложения. Это не значит, что каждую строку документа написал автор предложения."
)
NOTE_LINK_IS_NOT_SUPERSEDES = (
    "Ссылка (WikiLink, related_ids) не доказывает, что одно решение заменяет другое: замена — только явное "
    "relations: supersedes в документе."
)
NOTE_DEPRECATED_WITHOUT_SUCCESSOR = (
    "Документ устарел, но замена не объявлена: ни один доступный вам документ не указывает relations: supersedes "
    "на него."
)
WARNING_STALE = (
    "Индекс этого документа не обновлялся после последней синхронизации: история показана по последней прочитанной "
    "ревизии и может быть неполной."
)


def _note_reciprocal(other_ids: list[str]) -> str:
    return (
        f"Этот документ и {', '.join(other_ids)} объявляют замену друг друга (relations: supersedes в обе стороны). "
        "Это противоречие: ни одна из этих замен не подтверждена и не учитывается в итогах, пока объявление не "
        "исправят в одном из документов."
    )


WHY_RECIPROCAL = (
    "Документы объявляют замену друг друга (relations: supersedes в обе стороны) — противоречие: замена не "
    "подтверждена."
)
NOTE_UNAPPROVED = (
    "Документы в статусе «Черновик» или «На ревью» показаны для сведения: пока их не утвердят, они не подтверждают "
    "ни замену, ни решение и не учитываются в итогах."
)
# A declaration is evidence only in a document that passed review: approved, or deprecated (approved once, kept for
# history). A draft or a document in review may say anything — it is shown, marked, and never confirms (AGENTS.md:
# «status is eligibility»).
EVIDENCE_STATUSES = frozenset({DocStatus.approved, DocStatus.deprecated})
_STATUS_RU = {"draft": "Черновик", "in_review": "На ревью", "approved": "Утверждён", "deprecated": "Устарел"}


def _warning_stale_linked(doc_id: str) -> str:
    return (
        f"Индекс документа {doc_id} не обновлялся после последней синхронизации: MR его текущей ревизии не "
        "показывается."
    )


EventKind = Literal["document_declared", "supersedes", "superseded_by", "related_decision"]
Direction = Literal["self", "outgoing", "incoming", "both"]


class DecisionDocument(BaseModel):
    id: str
    title: str
    status: DocStatus
    type: DocType
    revision: str
    app_path: str
    # its index did not refresh after the last sync: its «current» revision is not claimed
    stale: bool = False


class EventLink(BaseModel):
    """One declared link between the document and the event's document, as the snapshot holds it."""

    direction: Literal["outgoing", "incoming"]
    relation: str  # references | supersedes | depends_on | …
    via: list[LinkVia]  # inline WikiLink / related_ids / typed relation
    lines: list[int] = []  # body lines of WikiLinks in the document that declares the link
    excerpts: list[str] = []  # the linking lines of the OTHER (visible) document's text (incoming only)


class DecisionEvent(BaseModel):
    kind: EventKind
    document: DecisionDocument
    direction: Direction
    links: list[EventLink] = []
    # only an explicit typed `supersedes` in an approved / deprecated document
    supersedes_confirmed: bool = False
    # the document that declares the event (this one for `supersedes` / `document_declared`, the other one otherwise) is
    # approved or deprecated; false: shown for information, never counted or treated as confirmed
    evidence_eligible: bool = True
    merge_request_url: str | None = (
        None  # the MR of the event document's CURRENT revision (strict match) or null
    )
    proposed_by: str | None = None
    why: str


class RevisionAttribution(BaseModel):
    revision: str
    revision_date: (
        datetime | None
    )  # the commit date the source reports (GitLab); null when the source has none
    state: Literal["verified_merge_request", "not_verified"]
    merge_request_url: str | None = None
    proposal_id: str | None = None
    proposed_by: str | None = None  # the SKH user who proposed exactly this text
    approved_by: None = None  # who merged in GitLab is not known to SKH — never guessed («неизвестно»)
    merge_synced_at: datetime | None = None  # when SKH recorded the merged revision (not GitLab's merge time)
    note: str


class DecisionSummary(BaseModel):
    decisions: int
    supersedes: int
    superseded_by: int


class DecisionHistory(BaseModel):
    mode: Literal["read_only"] = "read_only"
    algorithm: str = DECISION_ALGORITHM
    document_id: str
    document_title: str
    document_status: DocStatus
    document_type: DocType
    source: str
    revision: str
    generation: str
    source_stale: bool
    current_revision: RevisionAttribution
    events: list[DecisionEvent]
    summary: DecisionSummary
    notes: list[str]
    warnings: list[str]


def _ref(doc: DocumentRecord, *, stale: bool = False) -> DecisionDocument:
    return DecisionDocument(
        id=doc.id,
        title=doc.title,
        status=doc.status,
        type=doc.type,
        revision=doc.revision,
        app_path=f"/documents/{doc.id}",
        stale=stale,
    )


def _why_unapproved(declaring: DocumentRecord) -> str:
    status = _STATUS_RU.get(declaring.status.value, declaring.status.value)
    return f"Объявлено в документе со статусом «{status}»: пока он не утверждён, это не подтверждение."


def _attribution(doc: DocumentRecord, approval: MergedApproval | None) -> RevisionAttribution:
    # only a source that keeps commits reports the date of a revision; a local file's mtime is not a revision date
    revision_date = doc.updated_at if doc.source == "gitlab" else None
    if approval is None:
        return RevisionAttribution(
            revision=doc.revision, revision_date=revision_date, state="not_verified", note=NOT_VERIFIED
        )
    return RevisionAttribution(
        revision=doc.revision,
        revision_date=revision_date,
        state="verified_merge_request",
        merge_request_url=approval.merge_request_url,
        proposal_id=approval.proposal_id,
        proposed_by=approval.author,
        merge_synced_at=approval.synced_at,
        note=VERIFIED,
    )


_WHY: dict[EventKind, str] = {
    "document_declared": "Документ — решение (ADR); его текст и статус — из утверждённого Markdown.",
    "supersedes": "Этот документ явно объявляет замену (relations: supersedes).",
    "superseded_by": "Этот документ явно объявлен заменённым (relations: supersedes в документе-преемнике).",
    "related_decision": "Решение (ADR) связано с этим документом объявленной ссылкой.",
}

_ORDER: dict[EventKind, int] = {
    "document_declared": 0,
    "supersedes": 1,
    "superseded_by": 2,
    "related_decision": 3,
}


class DecisionHistoryService:
    def __init__(self, knowledge: KnowledgeService, links: LinkService, proposals: ProposalService) -> None:
        self._knowledge = knowledge
        self._links = links
        self._proposals = proposals

    async def history(self, user: UserContext, document_id: str) -> DecisionHistory:
        # ONE snapshot for the whole answer (DEF-M12-007): its generation label and the stale set are taken right
        # after the read, before any other await; links and MR matches are computed from this snapshot only.
        snapshot = await self._knowledge.snapshot(user)
        generation = self._knowledge.generation_label(snapshot)
        stale_ids = self._knowledge.stale_ids(snapshot)
        doc = snapshot.get(document_id)
        links = None if doc is None else self._links.links_in(snapshot, document_id, generation=generation)
        if doc is None or links is None:  # hidden and missing are the same answer
            raise ApiError(404, "document_not_found", f"Документ {document_id} не найден.")

        # every other visible document linked to this one, with the declared links in both directions
        by_other: dict[str, list[EventLink]] = {}
        for out in links.outgoing:
            by_other.setdefault(out.target.document_id, []).append(
                EventLink(
                    direction="outgoing", relation=out.relation, via=list(out.via), lines=sorted(out.lines)
                )
            )
        for back in links.backlinks:
            by_other.setdefault(back.source.document_id, []).append(
                EventLink(
                    direction="incoming",
                    relation=back.relation,
                    via=list(back.via),
                    lines=list(back.lines),
                    excerpts=list(back.excerpts),
                )
            )

        # (kind, event document, direction, links, the document whose declaration this is)
        drafted: list[tuple[EventKind, DocumentRecord, Direction, list[EventLink], DocumentRecord]] = []
        # reviewed documents that declare supersedes on this one AND are declared superseded by it (DEF-M12-019)
        reciprocal: set[str] = set()
        if doc.type == DocType.decision:
            drafted.append(("document_declared", doc, "self", [], doc))
        for other_id in sorted(by_other):
            other = snapshot.get(other_id)
            if other is None or other.id == doc.id:
                continue
            pair = sorted(by_other[other_id], key=lambda link: (link.direction, link.relation))
            replaces = any(x.relation == "supersedes" and x.direction == "outgoing" for x in pair)
            replaced = any(x.relation == "supersedes" and x.direction == "incoming" for x in pair)
            if replaces and replaced and {doc.status, other.status} <= EVIDENCE_STATUSES:
                reciprocal.add(other.id)
            if replaces:
                drafted.append(("supersedes", other, "outgoing", pair, doc))
            if replaced:
                drafted.append(("superseded_by", other, "incoming", pair, other))
            if not replaces and not replaced and other.type == DocType.decision:
                directions = {x.direction for x in pair}
                direction: Direction = "both" if len(directions) > 1 else next(iter(directions))
                drafted.append(("related_decision", other, direction, pair, other))

        approvals = await self._proposals.merged_approvals(
            user,
            SnapshotRevisions(
                snapshot, ((doc.id, doc.revision), *((d.id, d.revision) for _, d, *_ in drafted))
            ),
        )
        events: list[DecisionEvent] = []
        warnings: list[str] = []
        for kind, target, direction, pair, declaring in drafted:
            # that the document IS an ADR is its type, whatever its status (shown next to it)
            eligible = kind == "document_declared" or declaring.status in EVIDENCE_STATUSES
            conflict = kind in ("supersedes", "superseded_by") and target.id in reciprocal
            stale = target.id != doc.id and target.id.lower() in stale_ids
            # a stale event document: its «current» revision is not known, so no MR is claimed for it
            approval = None if stale else approvals.get((target.id, target.revision))
            if stale:
                warnings.append(_warning_stale_linked(target.id))
            confirmed = eligible and kind in ("supersedes", "superseded_by") and not conflict
            why = WHY_RECIPROCAL if conflict else (_WHY[kind] if eligible else _why_unapproved(declaring))
            events.append(
                DecisionEvent(
                    kind=kind,
                    document=_ref(target, stale=stale),
                    direction=direction,
                    links=pair,
                    supersedes_confirmed=confirmed,
                    evidence_eligible=eligible,
                    merge_request_url=approval.merge_request_url if approval else None,
                    proposed_by=approval.author if approval else None,
                    why=why,
                )
            )
        events.sort(key=lambda e: (_ORDER[e.kind], e.document.id))

        counted = [e for e in events if e.evidence_eligible]
        summary = DecisionSummary(
            decisions=sum(1 for e in counted if e.kind == "related_decision"),
            supersedes=sum(1 for e in counted if e.kind == "supersedes" and e.supersedes_confirmed),
            superseded_by=sum(1 for e in counted if e.kind == "superseded_by" and e.supersedes_confirmed),
        )
        notes: list[str] = []
        if summary.decisions:
            notes.append(NOTE_LINK_IS_NOT_SUPERSEDES)
        if reciprocal:
            notes.append(_note_reciprocal(sorted(reciprocal)))
        if doc.status == DocStatus.deprecated and not summary.superseded_by and not reciprocal:
            notes.append(NOTE_DEPRECATED_WITHOUT_SUCCESSOR)
        if len(counted) < len(events):
            notes.append(NOTE_UNAPPROVED)
        source_stale = doc.id.lower() in stale_ids
        return DecisionHistory(
            document_id=doc.id,
            document_title=doc.title,
            document_status=doc.status,
            document_type=doc.type,
            source=doc.source,
            revision=doc.revision,
            generation=generation,
            source_stale=source_stale,
            current_revision=_attribution(doc, approvals.get((doc.id, doc.revision))),
            events=events,
            summary=summary,
            notes=notes,
            warnings=([WARNING_STALE] if source_stale else []) + warnings,
        )
