"""«Влияние изменений» (M12-G2, docs/DOCUMENT_IMPACT.md): what a proposed text of a document MAY affect, before review.

A READ-ONLY projection of the reader's snapshot. It compares the document at its base revision with the proposed text
(both parsed by the same `build_record` as the sync) and lists:

- the structural changes: text by section, WikiLinks, `related_ids`, typed relations, front-matter fields and — when
  the M9 entity graph is on — the entities and entity relations the projection gains, loses or re-rates (the graph is
  built for the snapshot as it is and as it would be with the proposed text; every difference is caused by the change);
- the visible documents that EXPLICITLY link to the document (WikiLink, `related_ids`, typed relation) or whose entity
  declarations name an entity the change removes — each with the evidence that put it there (kind, source document,
  its revision, field, line, excerpt). «Может потребовать проверки» only with a reason that can be shown: a quote of a
  term the change removes from the document, a link to a section that disappears, a status change to deprecated or a
  lost entity. Nothing is added by a similar title or text;
- the tasks linked to the document (only from projects the reader may view; supplied by the caller).

Nothing is written: no proposal, task, graph edge or GitLab call. The same inputs give the same result; the
fingerprint binds the document, the base revision, the proposed text, the depth and the reader's snapshot. A base
revision that is no longer the reader's current one is `409 impact_stale_revision`. Documents the reader cannot see do
not exist here: they are neither items nor counts, and a link to one reads exactly like a link to a missing document.
"""

from __future__ import annotations

import asyncio
import difflib
import functools
import hashlib
import json
import logging
import re
import unicodedata
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel, Field

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.adapters.knowledge.records import record_from_parsed
from app.domain.entities import EntityRelationDeclaration
from app.domain.markdown import cell_plain, structured_blocks
from app.domain.models import DocStatus, DocumentRecord, LoadIssue, SourceType, UserContext
from app.domain.proposals import MAX_PROPOSED_CHARS
from app.domain.schema import ParsedDocument, parse_document
from app.domain.structured_table import is_structured_info
from app.domain.text import STOPWORDS, fold, split_sentences, stem
from app.domain.wikilinks import MAX_INNER
from app.errors import ApiError
from app.services.entity_graph import EntityGraph, EvidenceRef
from app.services.graph import reader_scope
from app.services.knowledge import KnowledgeService
from app.services.proposals import ProposalService
from app.work.models import DocumentTaskRef

logger = logging.getLogger(__name__)

IMPACT_ALGORITHM = "impact/1"
MAX_OBJECTS = 200  # documents + entities in one preview (depth 2 included); the rest is cut and said so
MAX_TEXT_CHANGES = 50  # changed text fragments shown; the rest is cut and said so
# added / removed links shown; the rest is cut and said so (field and entity changes are never cut)
MAX_LINK_CHANGES = 200
MAX_DIFF_LINES = 20000  # text lines per side compared line by line; a longer text is one coarse change
MAX_CHANGE_TEXT = 1000
MAX_QUOTES = 3
# The budget of reading the linking documents for quotes of removed words in one preview: characters of their texts
# (one regex pass, ~0.3 s) and distinct words stemmed (~0.7 s if no two documents share a word). It is checked BEFORE a
# document is read; a document that does not fit is not read, and the answer says so (DEF-M12-005).
MAX_QUOTE_SCAN_CHARS = 32_000_000
MAX_QUOTE_SCAN_WORDS = 300_000
# The CPU work of a preview runs on this many dedicated threads, never on the event loop; more previews wait.
IMPACT_WORKERS = 2
MIN_TERM_CHARS = 5  # a removed word shorter than this is too common to suggest a review
MIN_TERM_STEM = 4
HIDDEN_OR_MISSING = "не найден среди доступных"
SELF_LINK = "ссылка документа на самого себя"
UNREAD_NOTE = (
    "Упоминания удалённых из документа слов в нём не проверялись: превышен предел объёма предпросмотра — откройте "
    "документ и проверьте сами."
)
NO_HIDDEN_WARNING = "Только явно видимые связи; скрытые документы не учитываются и не перечисляются."

ImpactLabel = Literal["may_require_review", "related_only"]
EvidenceKind = Literal[
    "wikilink_backlink", "related_ids", "typed_relation", "entity_reference", "entity_declaration"
]
ChangeKind = Literal[
    "text_change",
    "link_added",
    "link_removed",
    "field_changed",
    "entity_added",
    "entity_removed",
    "entity_changed",
    "entity_status_changed",
    "entity_source_removed",
    "entity_relation_added",
    "entity_relation_removed",
    "entity_relation_status_changed",
    "entity_relation_source_removed",
]
LinkVia = Literal["wikilink", "related_ids", "typed_relation"]
EntitiesState = Literal["available", "disabled", "unavailable"]
TasksState = Literal["available", "not_permitted", "disabled", "unavailable"]
Operation = Literal["create", "update"]

# The front-matter fields reported one by one (relations and entities are diffed structurally, the body by section).
_FIELDS: tuple[str, ...] = (
    "title",
    "type",
    "status",
    "owner",
    "importance",
    "reviewed_at",
    "version",
    "summary",
    "tags",
    "aliases",
    "updated_at",
    "template",
    "template_version",
    "source_refs",
    "synthetic",
)
_EVIDENCE_PRIORITY: dict[str, int] = {
    "wikilink_backlink": 0,
    "typed_relation": 1,
    "related_ids": 2,
    "entity_reference": 3,
    "entity_declaration": 4,
}
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
# WikiLink markup as the parser reads it (no brackets or line breaks inside, at most MAX_INNER characters): bounded, so
# an unclosed `[[` repeated over a long line stays linear (DEF-M12-005)
_WIKILINK_RE = re.compile(rf"\[\[[^\[\]\n]{{0,{MAX_INNER}}}\]\]")
_WORD_RE = re.compile(r"[\w][\w-]*", re.UNICODE)
_FENCE_OPEN_RE = re.compile(r"^(?:`{3,}|~{3,})(.*)$")
_STATUS_RU = {"draft": "Черновик", "in_review": "На ревью", "approved": "Утверждён", "deprecated": "Устарел"}
_ENTITY_STATUS_RU = {
    "verified": "Подтверждено",
    "declared": "Объявлено, не утверждено",
    "deprecated": "Устарело",
}
# a lower rank after the change is a loss
_ENTITY_STATUS_RANK = {"verified": 2, "declared": 1, "deprecated": 0}


class ImpactRequest(BaseModel):
    base_revision: str = Field(min_length=1, max_length=128)
    proposed_content: str = Field(
        min_length=1, max_length=MAX_PROPOSED_CHARS
    )  # the bound of a draft's text; bounded again by MAX_DOCUMENT_BYTES
    depth: Literal[1, 2] = 1


class ImpactEvidence(BaseModel):
    kind: EvidenceKind
    source_document_id: str
    source_revision: str
    field: str  # body | related_ids | relations.<type> | entities[i] | entity_relations[i]
    location: str  # the field, and the line of a WikiLink: «body:12»
    relation: str | None = None  # references | depends_on | … | the entity predicate
    line: int | None = None
    excerpt: str | None = None


class ImpactQuote(BaseModel):
    term: str  # the word as the change removes it
    text: str  # the sentence of the affected document, verbatim
    section: str | None = None


class EntityProvenance(BaseModel):
    document_id: str
    revision: str
    status: str
    field: str
    excerpt: str | None = None


class ImpactChange(BaseModel):
    kind: ChangeKind
    # text_change
    section: str | None = None
    before: str | None = None
    after: str | None = None
    # link_added / link_removed
    via: LinkVia | None = None
    relation: str | None = None
    target_id: str | None = None
    target_title: str | None = None  # only when the reader can see the target
    target_found: bool | None = None
    line: int | None = None
    note: str | None = None
    # field_changed
    field: str | None = None
    # entity_* / entity_relation_*
    entity_id: str | None = None
    entity_kind: str | None = None
    name: str | None = None
    relation_id: str | None = None
    subject: str | None = None
    predicate: str | None = None
    object: str | None = None
    status_before: str | None = None
    status_after: str | None = None
    remaining_sources: list[str] = []
    provenance: list[EntityProvenance] = []


class AffectedItem(BaseModel):
    kind: Literal["document", "entity"]
    id: str
    title: str
    status: str
    type: str  # the document type or the entity kind
    revision: str | None = None  # the document's revision in the reader's snapshot
    source_revision: str | None = None  # the revision of the evidence's source (the affected document itself)
    depth: int
    via: str | None = None  # depth 2: the depth-1 document it links to
    evidence_kind: EvidenceKind
    evidence: list[ImpactEvidence]
    label: ImpactLabel
    why: str
    quotes: list[ImpactQuote] = []
    app_path: str


class ImpactSummary(BaseModel):
    documents: int
    entities: int
    tasks: int
    may_require_review: int


class ImpactSideEffects(BaseModel):
    drafts_created: Literal[0] = 0
    tasks_modified: Literal[0] = 0
    gitlab_writes: Literal[0] = 0


class ImpactPreview(BaseModel):
    mode: Literal["read_only_preview"] = "read_only_preview"
    algorithm: str = IMPACT_ALGORITHM
    document_id: str
    document_title: str
    operation: Operation
    base_revision: str | None  # null for a new document
    proposed_revision: str  # sha256 of the proposed text
    depth: int
    generation: str
    snapshot_fingerprint: str
    source_stale: bool
    entities_state: EntitiesState
    tasks_state: TasksState
    truncated: bool
    limit: int = MAX_OBJECTS
    summary: ImpactSummary
    changes: list[ImpactChange]
    potentially_affected: list[AffectedItem]
    visible_task_links: list[DocumentTaskRef]
    warnings: list[str]
    side_effects: ImpactSideEffects = ImpactSideEffects()


# The document's tasks — or, for a document that does not exist yet (None), only the state of the task system — read
# against the preview's own snapshot and its generation label (one snapshot per preview, DEF-M12-014).
TasksProvider = Callable[
    [str | None, KnowledgeSnapshot, str], Awaitable[tuple[TasksState, list[DocumentTaskRef]]]
]
GraphBuilder = Callable[[KnowledgeSnapshot, str], EntityGraph]


@dataclass
class _Candidate:
    doc: DocumentRecord
    depth: int
    via: str | None = None
    via_link: str | None = None  # depth 2: how `via` itself is tied to the changed document, in Russian
    evidence: list[ImpactEvidence] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)  # «may require review» reasons, already in Russian
    quotes: list[ImpactQuote] = field(default_factory=list)
    unread: bool = False  # did not fit the quote-scan budget: not read for quotes, and said so


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().replace("ё", "е").split())


def _clip(text: str) -> str:
    return text if len(text) <= MAX_CHANGE_TEXT else text[: MAX_CHANGE_TEXT - 1] + "…"


def _heading_text(line: str) -> str | None:
    """The text of an ATX heading line, or None — exactly `^(#{1,6})\\s+(.+?)\\s*#*\\s*$` with `group(2).strip()`, in
    linear time: that regex backtracks cubically over a long blank run (DEF-M12-005)."""
    level = len(line) - len(line.lstrip("#"))
    if not 1 <= level <= 6 or level == len(line) or not line[level].isspace():
        return None
    rest = line[level:].lstrip()
    if not rest:  # only blanks after the hashes: the lazy group takes the last one
        return "" if len(line) - level >= 2 else None
    return rest.rstrip().rstrip("#").rstrip() or "#"


def _headings(lines: list[str]) -> list[str | None]:
    """The section (nearest heading at or above) of every line, code fences respected."""
    current: str | None = None
    fenced = False
    out: list[str | None] = []
    for line in lines:
        if _FENCE_RE.match(line):
            fenced = not fenced
        elif not fenced:
            heading = _heading_text(line)
            if heading is not None:
                current = heading
        out.append(current)
    return out


def _via_kind(field_name: str) -> Literal["wikilink_backlink", "related_ids", "typed_relation"]:
    if field_name == "body":
        return "wikilink_backlink"
    return "related_ids" if field_name == "related_ids" else "typed_relation"


def _link_via(field_name: str) -> LinkVia:
    if field_name == "body":
        return "wikilink"
    return "related_ids" if field_name == "related_ids" else "typed_relation"


def _fmt(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, list | tuple):
        return ", ".join(str(_fmt(v)) for v in value) if value else None
    if hasattr(value, "value"):
        return str(value.value)
    return str(value)


def _front_matter(parsed: ParsedDocument) -> dict[str, str | None]:
    """The fields as the document's YAML states them — never a value the catalog derives (a `summary` taken from the
    first paragraph is not a field the author changed)."""
    fields = {name: _fmt(parsed.metadata.get(name)) for name in _FIELDS}
    fields.update(parsed.extra_metadata)
    return fields


def _doc_path(doc_id: str) -> str:
    return f"/documents/{quote(doc_id, safe='')}"


class ImpactService:
    def __init__(
        self,
        knowledge: KnowledgeService,
        proposals: ProposalService,
        *,
        graph_builder: GraphBuilder | None,
        max_document_bytes: int,
    ) -> None:
        self._knowledge = knowledge
        self._proposals = proposals
        self._graph_builder = graph_builder  # None: the M9 entity graph is switched off on this stand
        self._max_bytes = max_document_bytes

    # --- entry points -------------------------------------------------------------------------------------------

    async def for_document(
        self, user: UserContext, document_id: str, req: ImpactRequest, tasks: TasksProvider
    ) -> ImpactPreview:
        snapshot = await self._knowledge.snapshot(user)
        base = snapshot.get(document_id)
        if base is None or document_id.lower() in snapshot.duplicates:
            raise ApiError(404, "document_not_found", f"Документ {document_id} не найден.")
        return await self._preview(
            user,
            snapshot,
            document_id=base.id,
            operation="update",
            base=base,
            base_revision=req.base_revision,
            content=req.proposed_content,
            path=base.path,
            source=base.source,
            depth=req.depth,
            tasks=tasks,
        )

    async def for_proposal(
        self, user: UserContext, draft_id: str, depth: int, tasks: TasksProvider
    ) -> ImpactPreview:
        detail = await self._proposals.get(user, draft_id)  # 404 for a draft the reader may not read
        snapshot = await self._knowledge.snapshot(user)
        creating = detail.operation == "create"
        base = None if creating else snapshot.get(detail.document_id)
        if not creating and base is None:
            raise ApiError(404, "document_not_found", f"Документ {detail.document_id} не найден.")
        return await self._preview(
            user,
            snapshot,
            document_id=detail.document_id,
            operation=detail.operation,
            base=base,
            base_revision=None if creating else detail.base_revision,
            content=detail.proposed_content,
            path=detail.document_path,
            source=detail.source,
            depth=depth,
            tasks=tasks,
        )

    # --- the preview ------------------------------------------------------------------------------------------------

    async def _preview(
        self,
        user: UserContext,
        snapshot: KnowledgeSnapshot,
        *,
        document_id: str,
        operation: Operation,
        base: DocumentRecord | None,
        base_revision: str | None,
        content: str,
        path: str,
        source: SourceType,
        depth: int,
        tasks: TasksProvider,
    ) -> ImpactPreview:
        if base is not None and base_revision != base.revision:
            raise ApiError(
                409,
                "impact_stale_revision",
                "Документ изменился после того, как вы открыли его: влияние посчитано для прежней ревизии. "
                "Обновите документ и посмотрите влияние снова.",
                {"current_revision": base.revision, "base_revision": base_revision or ""},
            )
        if base is None and snapshot.get(document_id) is not None:
            raise ApiError(
                409,
                "impact_stale_revision",
                f"Документ {document_id} уже существует: предложение о новом документе устарело.",
                {"current_revision": "", "base_revision": ""},
            )
        data = content.encode("utf-8")
        if len(data) > self._max_bytes:
            raise ApiError(
                422, "impact_invalid_content", "Предложенный текст больше допустимого размера документа."
            )
        generation = self._knowledge.generation_label(snapshot)
        stale = document_id.lower() in self._knowledge.stale_ids(snapshot)
        # Everything else is CPU work over the immutable snapshot and the proposed text: done once, on the bounded
        # impact workers, never on the event loop — one large preview no longer holds every other request (DEF-M12-005).
        found = await _off_loop(
            _analyse,
            snapshot,
            generation,
            self._graph_builder,
            document_id=document_id,
            base=base,
            content=content,
            data=data,
            path=path,
            source=source,
            depth=depth,
        )
        # the tasks against the SAME snapshot: their states describe the revision this preview reports (DEF-M12-014)
        tasks_state, task_links = await tasks(base.id if base is not None else None, snapshot, generation)
        warnings = [NO_HIDDEN_WARNING]
        if stale:
            warnings.append(
                "Индекс источника временно устарел: влияние посчитано по последней прочитанной ревизии документа."
            )
        if found.objects_cut:
            warnings.append(f"Показаны первые {MAX_OBJECTS} объектов; остальные связи не показаны.")
        if found.text_cut or found.links_cut:
            cut = [f"текст — первые {MAX_TEXT_CHANGES} фрагментов"] if found.text_cut else []
            cut += [f"ссылки — первые {MAX_LINK_CHANGES}"] if found.links_cut else []
            warnings.append(
                f"Показаны не все изменения: {', '.join(cut)}. Изменения полей и сущностей показаны полностью."
            )
        if found.unread:
            warnings.append(
                f"Упоминания удалённых слов не проверены в {found.unread} из {found.linking} ссылающихся документов: "
                f"предел предпросмотра — {MAX_QUOTE_SCAN_CHARS} символов их текста и {MAX_QUOTE_SCAN_WORDS} разных "
                "слов. Документов с меткой «Может потребовать проверки» может быть больше, чем показано."
            )
        if found.coarse:
            warnings.append(
                f"Документ длиннее {MAX_DIFF_LINES} строк: изменённый текст показан одним фрагментом, без "
                "построчного сравнения."
            )
        if found.entities_state == "disabled":
            warnings.append(
                "Предметные сущности выключены на этом стенде: влияние на граф сущностей не считалось."
            )
        elif found.entities_state == "unavailable":
            warnings.append("Граф сущностей сейчас не построен: влияние на сущности не посчитано.")
        if tasks_state == "disabled":
            warnings.append("Задачи на этом стенде выключены.")
        elif tasks_state == "unavailable":
            warnings.append("Связанные задачи сейчас недоступны.")

        fingerprint = hashlib.sha256(
            json.dumps(
                {
                    "algorithm": IMPACT_ALGORITHM,
                    "document_id": document_id.lower(),
                    "operation": operation,
                    "base_revision": base_revision,
                    "proposed": found.sha,
                    "depth": depth,
                    "snapshot": snapshot.version,
                    "generation": generation,
                    "scope": reader_scope(snapshot),
                    "user": user.user_id,
                    "entities": found.entities_state,
                    "tasks": [tasks_state, sorted(t.link_id for t in task_links)],
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()
        return ImpactPreview(
            # the stored id: an id written in another case is a field change, never adopted silently (DEF-M12-015)
            document_id=base.id if base is not None else document_id,
            document_title=found.proposed.title,
            operation=operation,
            base_revision=base_revision if base is not None else None,
            proposed_revision=f"sha256:{found.sha}",
            depth=depth,
            generation=generation,
            snapshot_fingerprint=fingerprint,
            source_stale=stale,
            entities_state=found.entities_state,
            tasks_state=tasks_state,
            truncated=found.objects_cut or found.text_cut or found.links_cut or found.unread > 0,
            summary=ImpactSummary(
                documents=found.summary_documents,
                entities=found.summary_entities,
                tasks=len(task_links),
                may_require_review=found.summary_review,
            ),
            changes=found.changes,
            potentially_affected=found.items,
            visible_task_links=task_links,
            warnings=warnings,
        )


# --- the analysis: CPU work, off the event loop -----------------------------------------------------------------------

_WORKER = ThreadPoolExecutor(max_workers=IMPACT_WORKERS, thread_name_prefix="skh-impact")


async def _off_loop[**P, T](fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """`fn(*args, **kwargs)` on the impact workers; the caller's event loop stays free while it runs."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_WORKER, functools.partial(fn, *args, **kwargs))


@dataclass(frozen=True)
class _Analysis:
    sha: str
    proposed: DocumentRecord
    changes: list[ImpactChange]
    items: list[AffectedItem]  # already cut to MAX_OBJECTS
    summary_documents: int  # counted before the cut
    summary_entities: int
    summary_review: int
    objects_cut: bool
    text_cut: bool
    links_cut: bool
    coarse: bool
    entities_state: EntitiesState
    linking: int  # depth-1 documents that link to the document (read for quotes unless the budget is spent)
    unread: int  # of them, not read for quotes: the quote-scan budget was spent


def _analyse(
    snapshot: KnowledgeSnapshot,
    generation: str,
    graph_builder: GraphBuilder | None,
    *,
    document_id: str,
    base: DocumentRecord | None,
    content: str,
    data: bytes,
    path: str,
    source: SourceType,
    depth: int,
) -> _Analysis:
    sha = hashlib.sha256(data).hexdigest()
    parsed = parse_document(content)  # the ONE parse of the proposed text: the record and its front matter
    issues: list[LoadIssue] = []
    proposed = record_from_parsed(
        parsed,
        content,
        path=path,
        source=source,
        source_uri_for=base.source_uri if base is not None else f"{source}://{{id}}",
        revision=f"sha256:{sha}",
        updated_at=None,
        is_demo=base.is_demo if base is not None else False,
        issues=issues,
    )
    if proposed is None:
        problem = issues[0].message if issues else "Текст не разобран как документ."
        raise ApiError(422, "impact_invalid_content", f"Предложенный текст не является документом: {problem}")
    if proposed.id.lower() != document_id.lower():
        raise ApiError(
            422,
            "impact_document_id_changed",
            f"Идентификатор документа не меняется: {document_id}, а в тексте — {proposed.id}.",
        )
    after = KnowledgeSnapshot(
        version=f"{snapshot.version}+impact:{sha[:16]}",
        documents={**snapshot.documents, document_id.lower(): proposed},
        issues=list(snapshot.issues),
        duplicates=dict(snapshot.duplicates),
        stale_ids=snapshot.stale_ids,
    )

    diff = _line_diff(base, proposed)
    text_changes, text_cut = _text_changes(diff)
    link_changes, links_cut = _link_changes(snapshot, base, proposed, document_id)
    old_fields = _front_matter(parse_document(base.raw)) if base is not None else {}
    changes: list[ImpactChange] = [
        *text_changes,
        *link_changes,
        *_field_changes(base, proposed, old_fields, _front_matter(parsed)),
    ]

    entities_state: EntitiesState = "disabled"
    graph_before: EntityGraph | None = None
    graph_after: EntityGraph | None = None
    if graph_builder is not None:
        try:
            graph_before = graph_builder(snapshot, generation)
            graph_after = graph_builder(after, generation)
            entities_state = "available"
        except Exception as exc:  # a broken projection is said, never guessed around
            logger.warning("impact: entity graph not built (%s)", type(exc).__name__)
            graph_before = graph_after = None
            entities_state = "unavailable"
    entity_items: list[AffectedItem] = []
    reference_candidates: dict[str, _Candidate] = {}
    if graph_before is not None and graph_after is not None:
        entity_changes, entity_items = _entity_changes(graph_before, graph_after, snapshot)
        changes += entity_changes
        reference_candidates = _entity_references(graph_before, graph_after, snapshot, document_id)

    stems = _Stems()
    removed_terms = _removed_terms(diff, base, proposed, stems)
    lost_sections = _lost_sections(base, proposed)
    deprecating = (
        base is not None and base.status != DocStatus.deprecated and proposed.status == DocStatus.deprecated
    )
    reverse = _reverse(snapshot)
    first = _incoming(reverse, snapshot, document_id, depth=1, exclude={document_id.lower()})
    for key, ref in reference_candidates.items():
        slot = first.setdefault(key, _Candidate(doc=ref.doc, depth=1))
        slot.evidence += ref.evidence
        slot.reasons += ref.reasons
    linking = [c for c in first.values() if _links(c)]
    unread = _scan_quotes(linking, removed_terms, stems)  # within its budget, checked before each document
    for cand in first.values():
        _judge(cand, document_id, lost_sections, deprecating)
    candidates = sorted(first.values(), key=lambda c: (not c.reasons, c.doc.id))
    second: list[_Candidate] = []
    if depth >= 2:
        seen = {document_id.lower(), *first}
        for hop in candidates:
            nxt = _incoming(reverse, snapshot, hop.doc.id, depth=2, exclude=seen, via=hop.doc.id)
            for key in sorted(nxt, key=lambda k: nxt[k].doc.id):
                seen.add(key)
                nxt[key].via_link = _hop_link(hop)
                second.append(nxt[key])

    doc_items = [_document_item(c) for c in candidates] + [_document_item(c) for c in second]
    items = sorted(
        [i for i in doc_items if i.depth == 1] + entity_items,
        key=lambda i: (i.label != "may_require_review", i.kind != "document", i.id),
    ) + [i for i in doc_items if i.depth == 2]
    return _Analysis(
        sha=sha,
        proposed=proposed,
        changes=changes,
        items=items[:MAX_OBJECTS],
        summary_documents=sum(1 for i in items if i.kind == "document"),
        summary_entities=sum(1 for i in items if i.kind == "entity"),
        summary_review=sum(1 for i in items if i.label == "may_require_review"),
        objects_cut=len(items) > MAX_OBJECTS,
        text_cut=text_cut,
        links_cut=links_cut,
        coarse=diff is not None and diff.coarse,
        entities_state=entities_state,
        linking=len(linking),
        unread=unread,
    )


# --- the structural diff ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _LineDiff:
    """The body lines of both texts that carry text (blank lines never make a change), their sections and ONE line
    diff — shared by the text changes and the removed terms."""

    old: list[str]
    new: list[str]
    old_sections: list[str | None]
    new_sections: list[str | None]
    opcodes: Sequence[tuple[str, int, int, int, int]]
    coarse: bool  # longer than MAX_DIFF_LINES: the whole text is one change, not a line diff


def _content_lines(body: str) -> tuple[list[str], list[str | None]]:
    lines = body.splitlines()
    sections = _headings(lines)
    kept = [i for i, line in enumerate(lines) if line.strip()]
    return [lines[i] for i in kept], [sections[i] for i in kept]


def _line_diff(base: DocumentRecord | None, proposed: DocumentRecord) -> _LineDiff | None:
    """Blank lines are left out and difflib's own junk heuristic stays on: repeated lines (blank lines, table rules)
    no longer make the diff of a large reworded document quadratic or worse."""
    if base is None:
        return None
    old, old_sections = _content_lines(base.body)
    new, new_sections = _content_lines(proposed.body)
    coarse = max(len(old), len(new)) > MAX_DIFF_LINES
    opcodes: Sequence[tuple[str, int, int, int, int]]
    if coarse:
        opcodes = [] if old == new else [("replace", 0, len(old), 0, len(new))]
    else:
        opcodes = difflib.SequenceMatcher(None, old, new).get_opcodes()
    return _LineDiff(old, new, old_sections, new_sections, opcodes, coarse)


def _text_changes(diff: _LineDiff | None) -> tuple[list[ImpactChange], bool]:
    """The changed fragments, by section; at most MAX_TEXT_CHANGES — `True` when more were cut."""
    if diff is None:
        return [], False
    out: list[ImpactChange] = []
    for tag, i1, i2, j1, j2 in diff.opcodes:
        if tag == "equal":
            continue
        before = "\n".join(line.strip() for line in diff.old[i1:i2])
        after = "\n".join(line.strip() for line in diff.new[j1:j2])
        if len(out) >= MAX_TEXT_CHANGES:
            return out, True
        section = diff.new_sections[j1] if j1 < j2 else (diff.old_sections[i1] if i1 < i2 else None)
        out.append(
            ImpactChange(
                kind="text_change", section=section, before=_clip(before) or None, after=_clip(after) or None
            )
        )
    return out, False


def _relation_keys(doc: DocumentRecord | None) -> dict[tuple[str, str, str], list[int | None]]:
    keys: dict[tuple[str, str, str], list[int | None]] = {}
    for rel in doc.relations if doc is not None else ():
        via = _link_via(rel.field)
        keys.setdefault((via, rel.type.value, rel.target.lower()), []).append(rel.line)
    return keys


def _link_changes(
    snapshot: KnowledgeSnapshot, base: DocumentRecord | None, proposed: DocumentRecord, document_id: str
) -> tuple[list[ImpactChange], bool]:
    """The added and removed links, at most MAX_LINK_CHANGES of them built — `True` when more were cut."""
    before, after = _relation_keys(base), _relation_keys(proposed)
    written: dict[str, str] = {}
    for doc in (base, proposed):
        for rel in doc.relations if doc is not None else ():
            written.setdefault(rel.target.lower(), rel.target)
    out: list[ImpactChange] = []
    for kind, mine, other in (("link_removed", before, after), ("link_added", after, before)):
        for key in sorted(set(mine) - set(other)):
            if len(out) >= MAX_LINK_CHANGES:
                return out, True
            via, relation, target_key = key
            lines = sorted(line for line in mine[key] if line)
            if target_key == document_id.lower():
                # the document itself — never «not found», whoever else may hold the id (DEF-M12-015)
                out.append(
                    ImpactChange(
                        kind=kind,
                        via=via,
                        relation=relation,
                        target_id=base.id if base is not None else document_id,
                        target_title=proposed.title,
                        target_found=True,
                        line=lines[0] if lines else None,
                        note=SELF_LINK,
                    )
                )
                continue
            target = snapshot.get(target_key)
            out.append(
                ImpactChange(
                    kind=kind,
                    via=via,
                    relation=relation,
                    target_id=target.id if target is not None else written[target_key],
                    target_title=target.title if target is not None else None,
                    target_found=target is not None,
                    line=lines[0] if lines else None,
                    note=None if target is not None else HIDDEN_OR_MISSING,
                )
            )
    return out, False


def _field_changes(
    base: DocumentRecord | None,
    proposed: DocumentRecord,
    old: dict[str, str | None],
    new: dict[str, str | None],
) -> list[ImpactChange]:
    """The front-matter fields as written (`old`, `new`: `_front_matter` of both texts)."""
    if base is None:
        return []
    out: list[ImpactChange] = []
    # only the case can differ here (another id is refused): said, never adopted silently
    if base.id != proposed.id:
        out.append(ImpactChange(kind="field_changed", field="id", before=base.id, after=proposed.id))
    for name in [*_FIELDS, *sorted((set(old) | set(new)) - set(_FIELDS))]:
        before, after = old.get(name), new.get(name)
        if before != after:
            out.append(ImpactChange(kind="field_changed", field=name, before=before, after=after))
    return out


# --- removed terms, lost sections ------------------------------------------------------------------------------------


def _cell_texts(doc: DocumentRecord) -> list[str]:
    """The cell texts of the valid ```skh-table blocks of a document — the projection FTS indexes (reading order)."""
    return [
        cell_plain(c.text) for b in structured_blocks(doc.body) if b.table is not None for c in b.table.cells
    ]


def _table_prose(lines: list[str], base: DocumentRecord | None) -> list[str]:
    """Removed lines as prose (M12-G4, DEF-M12-024): the JSON of a valid ```skh-table block is not prose — its keys,
    ids and positions are never «removed terms», nor is the fence's info word; a block the change touches contributes
    its cell texts instead (what FTS indexes). An invalid block stays code, as in the index."""
    blocks = [b for b in structured_blocks(base.body) if b.table is not None] if base is not None else []
    if not blocks:
        return lines
    json_lines = [{line.strip() for line in b.content.splitlines() if line.strip()} for b in blocks]
    touched: set[int] = set()
    out: list[str] = []
    for line in lines:
        key = line.strip()
        fence = _FENCE_OPEN_RE.match(key)
        if fence and is_structured_info(fence.group(1)):
            continue
        owners = {k for k, keys in enumerate(json_lines) if key in keys}
        if owners:
            touched |= owners
            continue
        out.append(line)
    for k in sorted(touched):
        table = blocks[k].table
        out += [cell_plain(c.text) for c in table.cells] if table is not None else []
    return out


class _Stems(dict[str, str]):
    """`stem(fold(word))` once per distinct word of one preview: the documents share their vocabulary, and the stem
    of every word of every linking document was the bulk of a large preview (DEF-M12-005)."""

    def __missing__(self, word: str) -> str:
        root = self[word] = stem(fold(word))
        return root


def _removed_terms(
    diff: _LineDiff | None, base: DocumentRecord | None, proposed: DocumentRecord, stems: _Stems
) -> dict[str, str]:
    """Words the change removes from the document ENTIRELY (stem → the word as written): a linking document that
    still uses one may need a look. WikiLink markup is not prose (link changes are reported structurally), nor is
    the JSON of a structured table (its cell texts are)."""
    if diff is None:
        return {}
    removed_text: list[str] = []
    for tag, i1, i2, _, _ in diff.opcodes:
        if tag in ("replace", "delete"):
            removed_text += diff.old[i1:i2]
    removed_text = _table_prose(removed_text, base)
    kept_text = "\n".join([_WIKILINK_RE.sub(" ", proposed.body), *_cell_texts(proposed)])
    kept = {stems[word] for word in _WORD_RE.findall(kept_text)}
    terms: dict[str, str] = {}
    for line in removed_text:
        for word in _WORD_RE.findall(_WIKILINK_RE.sub(" ", line)):
            token = fold(word)
            if len(token) < MIN_TERM_CHARS or token in STOPWORDS or any(ch.isdigit() for ch in token):
                continue
            root = stems[word]
            if len(root) >= MIN_TERM_STEM and root not in kept:
                terms.setdefault(root, word)
    return terms


def _section_keys(doc: DocumentRecord | None) -> set[str]:
    keys: set[str] = set()
    for section in doc.sections if doc is not None else ():
        keys.add(_norm(section.heading))
        keys.add(_norm(section.anchor))
    return keys


def _lost_sections(base: DocumentRecord | None, proposed: DocumentRecord) -> set[str]:
    return _section_keys(base) - _section_keys(proposed)


def _quotes(doc: DocumentRecord, removed: dict[str, str], stems: _Stems) -> list[ImpactQuote]:
    """At most MAX_QUOTES sentences of `doc` (outside headings) that use a removed word, verbatim, with their section."""
    if not removed:
        return []
    # One pass over the distinct words first: most linking documents use no removed word at all. Exact — sentences
    # and lines are split only at blanks, so their words are words of the whole text. Every distinct word is stemmed
    # (no early exit), so the words budget spent by a document never depends on set order.
    if {stems[word] for word in set(_WORD_RE.findall(doc.body))}.isdisjoint(removed):
        return []
    lines = doc.body.splitlines()
    sections = _headings(lines)
    out: list[ImpactQuote] = []
    for line, section in zip(lines, sections, strict=True):
        if _heading_text(line) is not None:
            continue
        for sentence in split_sentences(line):
            hit = next(
                (
                    removed[root]
                    for root in map(stems.__getitem__, _WORD_RE.findall(sentence))
                    if root in removed
                ),
                None,
            )
            if hit is not None:
                out.append(ImpactQuote(term=hit, text=sentence, section=section))
                if len(out) >= MAX_QUOTES:
                    return out
    return out


def _links(cand: _Candidate) -> list[ImpactEvidence]:
    """The evidence that the document links to the changed one (not only an entity declaration)."""
    return [e for e in cand.evidence if e.kind != "entity_reference"]


def _scan_quotes(linking: Sequence[_Candidate], removed: dict[str, str], stems: _Stems) -> int:
    """The quotes of the removed words in the linking documents, read in id order within MAX_QUOTE_SCAN_CHARS characters
    of their texts and MAX_QUOTE_SCAN_WORDS distinct words newly stemmed. The budget is checked BEFORE a document is
    read: one that does not fit is not read — `unread`, said in its «why» and in a warning, never guessed — and a later,
    smaller one still may be. Returns how many were not read."""
    if not removed:
        return 0
    chars, words_until, unread = MAX_QUOTE_SCAN_CHARS, len(stems) + MAX_QUOTE_SCAN_WORDS, 0
    for cand in sorted(linking, key=lambda c: c.doc.id):
        size = len(cand.doc.body)
        if size > chars or len(stems) >= words_until:
            cand.unread = True
            unread += 1
            continue
        chars -= size
        cand.quotes = _quotes(cand.doc, removed, stems)
    return unread


# --- the documents that link to it -----------------------------------------------------------------------------------


def _reverse(snapshot: KnowledgeSnapshot) -> dict[str, list[tuple[DocumentRecord, int]]]:
    """target id (lower) → (source document, index of the relation in its `relations`)."""
    rev: dict[str, list[tuple[DocumentRecord, int]]] = {}
    for doc in sorted(snapshot.documents.values(), key=lambda d: d.id):
        for index, rel in enumerate(doc.relations):
            rev.setdefault(rel.target.lower(), []).append((doc, index))
    return rev


def _incoming(
    reverse: dict[str, list[tuple[DocumentRecord, int]]],
    snapshot: KnowledgeSnapshot,
    target_id: str,
    *,
    depth: int,
    exclude: set[str],
    via: str | None = None,
) -> dict[str, _Candidate]:
    found: dict[str, _Candidate] = {}
    for source, index in reverse.get(target_id.lower(), []):
        key = source.id.lower()
        if key in exclude or snapshot.get(source.id) is None:
            continue
        rel = source.relations[index]
        kind = _via_kind(rel.field)
        excerpt = None
        if rel.field == "body":
            excerpt = next(
                (
                    w.excerpt
                    for w in source.wikilinks
                    if w.id_like and w.target.lower() == target_id.lower() and w.line == rel.line
                ),
                None,
            )
        evidence = ImpactEvidence(
            kind=kind,
            source_document_id=source.id,
            source_revision=source.revision,
            field=rel.field,
            location=f"{rel.field}:{rel.line}" if rel.line else rel.field,
            relation=rel.type.value,
            line=rel.line,
            excerpt=excerpt,
        )
        cand = found.setdefault(key, _Candidate(doc=source, depth=depth, via=via))
        if all(
            (e.kind, e.field, e.line) != (evidence.kind, evidence.field, evidence.line) for e in cand.evidence
        ):
            cand.evidence.append(evidence)
    return found


def _judge(cand: _Candidate, document_id: str, lost_sections: set[str], deprecating: bool) -> None:
    """Only provable reasons make a linking document «может потребовать проверки» (its quotes are already read)."""
    if not _links(cand):
        return
    if cand.quotes:
        terms = ", ".join(dict.fromkeys(f"«{q.term}»" for q in cand.quotes))
        cand.reasons.append(f"Упоминает {terms} — изменение убирает это из документа {document_id}.")
    for wl in cand.doc.wikilinks:
        if (
            wl.id_like
            and wl.target.lower() == document_id.lower()
            and wl.anchor
            and _norm(wl.anchor) in lost_sections
        ):
            cand.reasons.append(
                f"Ссылается на раздел «{wl.anchor}» (строка {wl.line}), которого после изменения не будет."
            )
    if deprecating:
        cand.reasons.append(
            f"Ссылается на документ, который изменение переводит в статус «{_STATUS_RU['deprecated']}»."
        )


def _describe_links(cand: _Candidate, target: str) -> str:
    kinds = []
    for evidence in sorted(cand.evidence, key=lambda e: _EVIDENCE_PRIORITY[e.kind]):
        if evidence.kind == "wikilink_backlink":
            text = f"WikiLink в тексте (строка {evidence.line})" if evidence.line else "WikiLink в тексте"
        elif evidence.kind == "related_ids":
            text = "related_ids"
        elif evidence.kind == "typed_relation":
            text = f"связь «{evidence.relation}»"
        else:
            continue
        if text not in kinds:
            kinds.append(text)
    return f"Ссылается на {target}: " + ", ".join(kinds) + "." if kinds else ""


def _hop_link(hop: _Candidate) -> str:
    """How a depth-1 document is tied to the changed one — said truly for the depth-2 documents that reach it."""
    if any(e.kind != "entity_reference" for e in hop.evidence):
        return f"{hop.doc.id} ссылается на изменяемый документ."
    fields = ", ".join(dict.fromkeys(e.field for e in hop.evidence))
    return f"{hop.doc.id} объявляет связь сущностей ({fields}), которую затрагивает изменение."


def _document_item(cand: _Candidate) -> AffectedItem:
    evidence = sorted(cand.evidence, key=lambda e: (_EVIDENCE_PRIORITY[e.kind], e.field, e.line or 0))
    primary = evidence[0]
    target = cand.via if cand.depth == 2 and cand.via else "изменяемый документ"
    link_text = _describe_links(cand, target)
    if cand.depth == 2:
        why = f"{link_text} {cand.via_link or ''}".strip()
    elif cand.reasons:
        why = " ".join(dict.fromkeys([*cand.reasons, link_text, UNREAD_NOTE if cand.unread else ""])).strip()
    elif cand.unread:  # not read: no claim about what it mentions
        why = f"{link_text} {UNREAD_NOTE}".strip()
    else:
        why = f"{link_text} Изменённого текста не упоминает — показано как связанное.".strip()
    return AffectedItem(
        kind="document",
        id=cand.doc.id,
        title=cand.doc.title,
        status=cand.doc.status.value,
        type=cand.doc.type.value,
        revision=cand.doc.revision,
        source_revision=cand.doc.revision,
        depth=cand.depth,
        via=cand.via,
        evidence_kind=primary.kind,
        evidence=evidence,
        label="may_require_review" if cand.reasons and cand.depth == 1 else "related_only",
        why=why,
        quotes=cand.quotes,
        app_path=_doc_path(cand.doc.id),
    )


# --- M9 entities ---------------------------------------------------------------------------------------------------


def _provenance(refs: tuple[EvidenceRef, ...]) -> list[EntityProvenance]:
    return [
        EntityProvenance(
            document_id=r.document_id, revision=r.revision, status=r.status, field=r.field, excerpt=r.excerpt
        )
        for r in refs
    ]


def _sources(refs: tuple[EvidenceRef, ...]) -> list[str]:
    return sorted({r.document_id for r in refs})


def _entity_changes(
    before: EntityGraph, after: EntityGraph, snapshot: KnowledgeSnapshot
) -> tuple[list[ImpactChange], list[AffectedItem]]:
    """Every difference of the two projections — only the document changed, so every difference is its effect."""
    changes: list[ImpactChange] = []
    items: list[AffectedItem] = []

    def entity_item(ent_id: str, label: ImpactLabel, why: str) -> None:
        ent = after.entities.get(ent_id) or before.entities[ent_id]
        refs = ent.provenance
        items.append(
            AffectedItem(
                kind="entity",
                id=ent_id,
                title=ent.canonical_name,
                status=ent.status,
                type=ent.kind,
                depth=1,
                evidence_kind="entity_declaration",
                evidence=[
                    ImpactEvidence(
                        kind="entity_declaration",
                        source_document_id=r.document_id,
                        source_revision=r.revision,
                        field=r.field,
                        location=r.field,
                        excerpt=r.excerpt,
                    )
                    for r in refs
                ],
                label=label,
                why=why,
                app_path=f"/graph/entities?entity={quote(ent_id, safe='')}",
            )
        )

    for ent_id in sorted(set(before.entities) | set(after.entities)):
        old, new = before.entities.get(ent_id), after.entities.get(ent_id)
        if old is not None and new is None:
            changes.append(
                ImpactChange(
                    kind="entity_removed",
                    entity_id=ent_id,
                    entity_kind=old.kind,
                    name=old.canonical_name,
                    status_before=old.status,
                    provenance=_provenance(old.provenance),
                )
            )
            entity_item(
                ent_id,
                "may_require_review",
                "Сущность объявлена только в этом документе: после изменения её не будет в графе.",
            )
        elif old is None and new is not None:
            changes.append(
                ImpactChange(
                    kind="entity_added",
                    entity_id=ent_id,
                    entity_kind=new.kind,
                    name=new.canonical_name,
                    status_after=new.status,
                    provenance=_provenance(new.provenance),
                )
            )
            entity_item(ent_id, "related_only", "Новая сущность, которую объявляет этот документ.")
        elif old is not None and new is not None:
            remaining = _sources(new.provenance)
            if old.status != new.status:
                changes.append(
                    ImpactChange(
                        kind="entity_status_changed",
                        entity_id=ent_id,
                        entity_kind=new.kind,
                        name=new.canonical_name,
                        status_before=old.status,
                        status_after=new.status,
                        remaining_sources=remaining,
                        provenance=_provenance(new.provenance),
                    )
                )
                lowered = _ENTITY_STATUS_RANK.get(new.status, 0) < _ENTITY_STATUS_RANK.get(old.status, 0)
                entity_item(
                    ent_id,
                    "may_require_review" if lowered else "related_only",
                    f"Статус сущности меняется: «{_ENTITY_STATUS_RU.get(old.status, old.status)}» → "
                    f"«{_ENTITY_STATUS_RU.get(new.status, new.status)}»; объявлена в: {', '.join(remaining)}.",
                )
            elif set(_sources(old.provenance)) - set(remaining):
                changes.append(
                    ImpactChange(
                        kind="entity_source_removed",
                        entity_id=ent_id,
                        entity_kind=new.kind,
                        name=new.canonical_name,
                        status_before=old.status,
                        status_after=new.status,
                        remaining_sources=remaining,
                        provenance=_provenance(new.provenance),
                    )
                )
                entity_item(
                    ent_id, "related_only", f"Сущность остаётся: объявлена также в {', '.join(remaining)}."
                )
            elif (old.canonical_name, old.aliases, old.description, old.scope) != (
                new.canonical_name,
                new.aliases,
                new.description,
                new.scope,
            ) or set(remaining) - set(_sources(old.provenance)):
                changes.append(
                    ImpactChange(
                        kind="entity_changed",
                        entity_id=ent_id,
                        entity_kind=new.kind,
                        name=new.canonical_name,
                        before=old.canonical_name,
                        after=new.canonical_name,
                        status_before=old.status,
                        status_after=new.status,
                        remaining_sources=remaining,
                        provenance=_provenance(new.provenance),
                    )
                )
                entity_item(ent_id, "related_only", "Меняется объявление сущности в этом документе.")

    def key_of(graph: EntityGraph, ent_id: str) -> str:
        ent = graph.entities.get(ent_id)
        return ent.key if ent is not None else ent_id

    old_rel = {(r.subject_id, r.predicate, r.object_id): r for r in before.relations}
    new_rel = {(r.subject_id, r.predicate, r.object_id): r for r in after.relations}
    for triple in sorted(set(old_rel) | set(new_rel)):
        old_r, new_r = old_rel.get(triple), new_rel.get(triple)
        graph = after if new_r is not None else before
        rel = new_r or old_r
        assert rel is not None
        base = {
            "relation_id": rel.id,
            "subject": key_of(graph, triple[0]),
            "predicate": triple[1],
            "object": key_of(graph, triple[2]),
        }
        if old_r is not None and new_r is None:
            changes.append(
                ImpactChange(
                    kind="entity_relation_removed",
                    status_before=old_r.status,
                    provenance=_provenance(old_r.evidence),
                    **base,
                )
            )
        elif old_r is None and new_r is not None:
            changes.append(
                ImpactChange(
                    kind="entity_relation_added",
                    status_after=new_r.status,
                    remaining_sources=_sources(new_r.evidence),
                    provenance=_provenance(new_r.evidence),
                    **base,
                )
            )
        elif old_r is not None and new_r is not None:
            remaining = _sources(new_r.evidence)
            if old_r.status != new_r.status:
                kind: ChangeKind = "entity_relation_status_changed"
            elif set(_sources(old_r.evidence)) - set(remaining):
                kind = "entity_relation_source_removed"
            else:
                continue
            changes.append(
                ImpactChange(
                    kind=kind,
                    status_before=old_r.status,
                    status_after=new_r.status,
                    remaining_sources=remaining,
                    provenance=_provenance(new_r.evidence),
                    **base,
                )
            )
    _ = snapshot
    return changes, items


_REFERENCE_CODES = (
    "unresolved_reference",
    "ambiguous_reference",
    "domain_range_violation",
    "self_entity_relation",
)


def _declarations(graph: EntityGraph) -> dict[tuple[str, str], tuple[EvidenceRef, set[tuple[str, str, str]]]]:
    """(document id lower-cased, `entity_relations[i]`) → the declaration's evidence and the relations it resolves to in
    this projection — by the projection's own resolution: an entity is its id (kind + key), never a similar name."""
    out: dict[tuple[str, str], tuple[EvidenceRef, set[tuple[str, str, str]]]] = {}
    for rel in graph.relations:
        for ev in rel.evidence:
            if ev.source_type != "document":
                continue
            entry = out.setdefault((ev.document_id.lower(), ev.field), (ev, set()))
            entry[1].add((rel.subject_id, rel.predicate, rel.object_id))
    return out


def _entity_name(graph: EntityGraph, ent_id: str, other_key: str = "") -> str:
    """An entity as a reason names it: its key — with the kind when the other side of the comparison has the same key."""
    ent = graph.entities.get(ent_id)
    if ent is None:
        return ent_id
    return ent.key if ent.key.casefold() != other_key.casefold() else f"{ent.key} ({ent.kind})"


def _declaration(doc: DocumentRecord, where: str) -> EntityRelationDeclaration | None:
    match = re.fullmatch(r"entity_relations\[(\d+)\]", where)
    if match is None:
        return None
    index = int(match.group(1))
    return next((r for r in doc.entity_relations if r.index == index), None)


def _entity_references(
    before: EntityGraph, after: EntityGraph, snapshot: KnowledgeSnapshot, document_id: str
) -> dict[str, _Candidate]:
    """Documents whose entity relation declarations the change breaks or re-binds: an entity no longer declared, a name
    that becomes ambiguous, kinds the predicate no longer allows, both ends becoming one entity — or a declaration that
    still resolves, but to ANOTHER entity than before (a homonym with another key), or that resolves only now
    (DEF-M12-006). Compared by entity identity (kind + key) in the two projections of the reader's snapshot, never by a
    similar name; one declaration is one piece of evidence, however many of its ends change."""
    seen = {(d.code, d.document_id, d.field, d.label) for d in before.diagnostics}
    old_decl, new_decl = _declarations(before), _declarations(after)
    found: dict[str, _Candidate] = {}
    explained: set[tuple[str, str]] = set()

    def cite(doc: DocumentRecord, where: str, reason: str) -> None:
        key = (doc.id.lower(), where)
        ref = new_decl.get(key) or old_decl.get(key)
        decl = _declaration(doc, where)
        cand = found.setdefault(doc.id.lower(), _Candidate(doc=doc, depth=1))
        if all((e.kind, e.field) != ("entity_reference", where) for e in cand.evidence):
            cand.evidence.append(
                ImpactEvidence(
                    kind="entity_reference",
                    source_document_id=doc.id,
                    source_revision=doc.revision,
                    field=where,
                    location=where,
                    relation=decl.predicate.value if decl is not None else None,
                    # the declaration's own quote, if any
                    excerpt=ref[0].excerpt if ref is not None else None,
                )
            )
        if reason not in cand.reasons:
            cand.reasons.append(reason)
        explained.add(key)

    def named(doc: DocumentRecord, where: str) -> str:
        decl = _declaration(doc, where)
        if decl is None:
            return f"«сущностей» ({where})"
        return f"«{decl.subject} {decl.predicate.value} {decl.object}» ({where})"

    for diag in after.diagnostics:
        if diag.code not in _REFERENCE_CODES or diag.document_id is None:
            continue
        if (
            diag.document_id.lower() == document_id.lower()
            or (diag.code, diag.document_id, diag.field, diag.label) in seen
        ):
            continue
        doc = snapshot.get(diag.document_id)
        if doc is None:
            continue
        where = diag.field or "entity_relations"
        relation = named(doc, where)
        if diag.code in ("unresolved_reference", "ambiguous_reference"):
            what = "не будет объявлена" if diag.code == "unresolved_reference" else "станет неоднозначной"
            reason = f"Связь {relation} называет сущность «{diag.label}», которая после изменения {what}."
        elif diag.code == "domain_range_violation":
            reason = f"Связь {relation} после изменения станет недопустимой для видов её сущностей."
        else:
            reason = f"Связь {relation} после изменения будет связывать сущность саму с собой."
        cite(doc, where, reason)

    # the same declaration of another document, resolved to other entities after the change (one relation each)
    for key in sorted(set(old_decl) | set(new_decl)):
        doc_key, where = key
        if doc_key == document_id.lower():
            continue  # the changed document's own declarations are its changes, listed above
        old = min(old_decl[key][1]) if key in old_decl else None
        new = min(new_decl[key][1]) if key in new_decl else None
        if old == new:
            continue
        doc = snapshot.get(doc_key)
        if doc is None:
            continue
        relation = named(doc, where)
        if old is not None and new is not None:
            decl = _declaration(doc, where)
            labels = (decl.subject, decl.object) if decl is not None else ("субъект", "объект")
            ends = []
            for label, was, will in zip(labels, (old[0], old[2]), (new[0], new[2]), strict=True):
                if was != will:
                    was_key = before.entities[was].key if was in before.entities else was
                    will_key = after.entities[will].key if will in after.entities else will
                    ends.append(
                        f"«{label}» — {_entity_name(before, was, will_key)} → {_entity_name(after, will, was_key)}"
                    )
            reason = (
                f"Связь {relation} после изменения будет указывать на другую сущность: {'; '.join(ends)}. "
                "Проверьте, что имелась в виду именно она."
            )
        elif new is not None:
            reason = (
                f"Связь {relation} начнёт действовать только после изменения: {_entity_name(after, new[0])} "
                f"{new[1]} {_entity_name(after, new[2])}. Проверьте, что имелись в виду именно эти сущности."
            )
        elif key not in explained:
            reason = f"Связь {relation} после изменения не войдёт в граф сущностей."
        else:
            continue
        cite(doc, where, reason)
    return found
