"""M8 knowledge onboarding orchestration (docs/KNOWLEDGE_ONBOARDING.md).

    POST batches (ZIP / folder / files) → bounded ingestion → per-file deterministic analysis → ONE stored batch
    PATCH item (expected_revision)        → the person's decisions (fields, exclusion, selected relation candidates)
    POST suggest (≤ 10 items)             → optional, bounded model suggestions (verified evidence or dropped)
    POST preview                          → side-effect-free plan + fingerprint
    POST confirm (fingerprint, key)       → ordinary DRAFT proposals through ProposalService (create_imported /
                                            create_new_document / create for an UPDATE), per-item durable outcomes,
                                            idempotent per item (`client_request_id`) and per call (key)
    POST cancel                           → the batch is closed and its staged text dropped

Nothing here writes knowledge, the index or the graph: a draft becomes canonical only after the existing review →
GitLab merge → sync. A draft is never `approved` by onboarding.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import annotated_types
import yaml
from pydantic import ValidationError

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.importance import (
    IMPORTANCE_KEY,
    INVALID_IMPORTANCE_MESSAGE,
    DocumentImportance,
    is_importance,
)
from app.domain.models import DocStatus, DocType, UserContext
from app.domain.onboarding import (
    ACCEPT_PARTS,
    EDITABLE_FIELDS,
    MAX_RELATION_REASON,
    MAX_SELECTED_RELATIONS,
    AcceptChange,
    AcceptItem,
    AcceptRequest,
    AcceptResult,
    AcceptSkip,
    AiRunOut,
    AiRunRequest,
    BatchCounts,
    BatchDocRelation,
    BatchListItem,
    BatchOut,
    BatchPreview,
    BatchRelation,
    BulkImportanceRequest,
    BulkImportanceResult,
    CandidateLink,
    ConfirmRequest,
    ConfirmResult,
    Diagnostic,
    DraftOutcome,
    ExistingDocRef,
    FieldSuggestion,
    ImportanceChange,
    ItemDecisions,
    ItemDetail,
    ItemPatch,
    ItemSummary,
    MergeDecisionRequest,
    ModePatch,
    OnboardingCapabilities,
    PlannedItem,
    PreviewGraph,
    RelationSuggestion,
    SemanticSummary,
    SemanticView,
    SuggestOutcome,
    SuggestResult,
)
from app.domain.proposal_batches import BatchIssue
from app.domain.proposals import (
    MAX_IMPORT_REASON_CHARS,
    DraftCreate,
    NewDocumentDraftCreate,
    NewDocumentMetadata,
)
from app.domain.schema import FrontmatterError, load_frontmatter, parse_document, split_frontmatter
from app.errors import ApiError, is_storage_busy
from app.services.attachments import AttachmentLimits
from app.services.entity_declarations import DeclarationChange, apply_declarations
from app.services.knowledge import KnowledgeService
from app.services.metadata import MetadataService
from app.services.onboarding.analysis import (
    PREVIEW_CHARS,
    Analyzer,
    ItemAnalysis,
    analyze_file,
    body_key,
    body_of,
    failure_codes,
    resolve_batch,
    restore_item,
    retryable,
    stored_analysis,
)
from app.services.onboarding.ingest import MIB, IncomingFile, Ingested, IngestLimits, read_zip
from app.services.onboarding.parsing import BINARY_FORMATS, TEXT_FORMATS, parser_available
from app.services.onboarding.relations import (
    contested,
    declarations_for,
    discover_batch_relations,
    is_declared,
)
from app.services.onboarding.run import SemanticRunner, merged_review
from app.services.onboarding.semantic import BatchSemantics, preview_graph
from app.services.onboarding.semantic import build as build_semantics
from app.services.onboarding.store import OnboardingStore, StagingQuotaError
from app.services.onboarding.suggest import ai_usage, failure_note
from app.services.onboarding.workers import WorkerPool, check
from app.services.proposals import ProposalService
from app.services.relationship_discovery.extract import Registry
from app.services.retrieval import id_candidates

logger = logging.getLogger("skh.onboarding")

CLOSED = ("rejected", "expired")
REASON = "Массовый импорт {batch}: файл «{path}»"
MIN_RELATION_REASON = 3
GRAPH_NOTE = (
    "Предварительный граф пакета: не утверждённые знания, а кандидаты из смысловых профилей файлов. Он не попадает "
    "в индекс и в граф базы; знанием станет только то, что вы примете в черновики и что пройдёт ревью, merge и "
    "синхронизацию."
)
FIELD_LABELS = {
    "type": "Тип",
    "template_id": "Шаблон",
    "title": "Название",
    "summary": "Краткое описание",
    "owner": "Владелец",
    "tags": "Теги",
}
FILE_ORIGINS = ("frontmatter", "parser", "system")  # a value the file itself gives: never overwritten in bulk
DUPLICATE_MESSAGE = (
    "Это точная копия (см. «Дубликаты»): второй черновик по ней не создаётся. Правьте первый файл или открытый "
    "черновик."
)


def _metadata_max_length(name: str) -> int | None:
    """The limit the draft itself enforces (NewDocumentMetadata): a PATCH never accepts more (DEF-04)."""
    info = NewDocumentMetadata.model_fields.get(name)
    for item in info.metadata if info is not None else []:
        if isinstance(item, annotated_types.MaxLen):
            return int(item.max_length)
    return None


# per editable text field: what a draft accepts — the PATCH, the plan and the draft agree
TEXT_LIMITS = {name: _metadata_max_length(name) or 300 for name in ("title", "owner", "summary")}
LIST_LIMITS = {name: _metadata_max_length(name) or 50 for name in ("tags", "related_ids")}


# PRE-05 (M14): a staged analysis is a derived result — built at upload from the reader's snapshot, it names documents
# (the existing document of an UPDATE and its diff, duplicates, resolved link targets and their titles in the rendered
# preview, similar documents, contradicting documents of a relation, documents a note lists). When ANY of them is no
# longer in the reader's snapshot (access revoked, deleted — not told apart), the whole file is withheld on every read
# (batch, list, file, preview), its counts leave the batch counts, and it cannot be edited or confirmed. Only the
# reader's own file stays (path, size, parse status, decisions). Nothing is deleted: it reads in full again when access
# returns; re-uploading the file analyses it against what the reader sees now.
IMPORT_WITHHELD_MESSAGE = (
    "Документ, с которым сопоставлялся файл, больше недоступен вам: результаты разбора файла скрыты. "
    "Загрузите файл заново."
)
# duplicates that name a document of the snapshot (not another file of the batch, not a draft)
SNAPSHOT_DUPLICATES = ("existing_content", "similar_title")
# diagnostics whose message lists documents of the snapshot by id
NOTE_DIAGNOSTICS = ("relation_conflicts_incomplete",)


def referenced_documents(analysis: dict[str, Any]) -> set[str]:
    """Every document of the reader's snapshot the stored analysis names (ids as stored)."""
    refs: set[str] = set()
    existing = analysis.get("existing_doc") or {}
    if existing.get("document_id"):
        refs.add(str(existing["document_id"]))
    for dup in analysis.get("duplicates") or []:
        if dup.get("kind") in SNAPSHOT_DUPLICATES and dup.get("document_id"):
            refs.add(str(dup["document_id"]))
    for link in analysis.get("links") or []:
        if link.get("resolve_state") == "resolved" and link.get("target_document_id"):
            refs.add(str(link["target_document_id"]))
    for field in analysis.get("fields") or []:
        if field.get("field") == "related_ids" and field.get("origin") != "frontmatter":
            values = field.get("value") if isinstance(field.get("value"), list) else []
            refs.update(str(v) for v in values if v)
    for rel in analysis.get("relations") or []:
        for conflict in rel.get("conflicts") or []:
            if conflict.get("source") == "knowledge" and conflict.get("document_id"):
                refs.add(str(conflict["document_id"]))
    for diag in analysis.get("diagnostics") or []:
        if diag.get("code") == "declared_id_not_used" and analysis.get("declared_id"):
            refs.add(str(analysis["declared_id"]))  # said only when that id named an existing document
        elif diag.get("code") in NOTE_DIAGNOSTICS:
            refs.update(id_candidates(str(diag.get("message") or "")))
    return refs


def hides_a_reference(analysis: dict[str, Any], snapshot: KnowledgeSnapshot) -> bool:
    return any(snapshot.get(d) is None for d in referenced_documents(analysis))


def _visible_outcome(outcome: DraftOutcome, snapshot: KnowledgeSnapshot) -> DraftOutcome:
    """PRE-05: the outcome of an UPDATE of a document the reader no longer sees keeps only the reader's own draft."""
    if outcome.operation == "update" and outcome.document_id and snapshot.get(outcome.document_id) is None:
        return DraftOutcome(state=outcome.state, proposal_id=outcome.proposal_id, code=outcome.code)
    return outcome


def _now() -> datetime:
    return datetime.now(UTC)


def _diag(severity: str, code: str, message: str, fld: str | None = None) -> Diagnostic:
    return Diagnostic(severity=severity, code=code, message=message, field=fld)


def _reason_required(relation_id: str) -> ApiError:
    return ApiError(
        422,
        "conflict_reason_required",
        "Есть противоречащий источник: укажите, почему связь всё же верна.",
        {"relation_id": relation_id},
    )


LABEL_CHARS = 120  # an end or a source as the draft's reason names it
SOURCES_PER_RELATION = 10  # sources named per contested relation; the rest are counted
_KIND_LABELS = {"negation": "отрицание", "opposite_direction": "обратное направление"}


def _short(text: str, limit: int = LABEL_CHARS) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _triple(rel: dict[str, Any]) -> str:
    predicate = rel.get("predicate_label") or rel["predicate"]
    return f"{_short(rel['subject']['label'])} {predicate} {_short(rel['object']['label'])}"


def _against(rel: dict[str, Any]) -> str:
    """«отрицание: файл «a.md», документ X; обратное направление: …» — every source of a conflict that needs a reason
    (a row stored before kinds were recorded: a denying staged file)."""
    by_kind: dict[str, list[str]] = {}
    for c in rel.get("conflicts") or []:
        if not c.get("requires_reason", True):
            continue
        if c.get("source") == "knowledge":
            source = f"doc:{c.get('document_id') or c.get('path')}"
        else:
            source = f"file:{c.get('path')}"
        sources = by_kind.setdefault(str(c.get("kind") or "negation"), [])
        if source not in sources:  # distinct by the full name; shortened only when shown
            sources.append(source)
    parts, shown, total = [], 0, sum(len(v) for v in by_kind.values())
    for kind, sources in by_kind.items():
        room = sources[: max(0, SOURCES_PER_RELATION - shown)]
        shown += len(room)
        names = [
            f"документ {_short(s[4:])}" if s.startswith("doc:") else f"файл «{_short(s[5:])}»" for s in room
        ]
        if names:
            parts.append(f"{_KIND_LABELS.get(kind, kind)}: {', '.join(names)}")
    if total > shown:
        parts.append(f"и ещё {total - shown} источн.")
    return "; ".join(parts)


class OnboardingService:
    def __init__(
        self,
        store: OnboardingStore,
        *,
        knowledge: KnowledgeService,
        metadata: MetadataService,
        proposals: ProposalService,
        limits: IngestLimits,
        ttl_hours: int,
        ai_items: int,
        clock: Callable[[], datetime] = _now,
        workers: int = 2,
        file_seconds: float = 20.0,
        user_quota_mb: int = 300,
        total_quota_mb: int = 1000,
        retention_days: int = 30,
    ) -> None:
        self._store = store
        self._knowledge = knowledge
        self._metadata = metadata
        self._proposals = proposals
        self.limits = limits
        self._ttl = timedelta(hours=ttl_hours)
        self.ai_items = ai_items
        self._clock = clock
        self._locks: dict[str, asyncio.Lock] = {}
        self._parse_limits = AttachmentLimits(file_bytes=limits.file_bytes)
        self.pool = WorkerPool(workers, file_seconds)  # DEF-07: parsing / analysis off the event loop
        self.user_quota = user_quota_mb * MIB  # DEF-08: staged bytes per person / for everyone (open batches)
        self.total_quota = total_quota_mb * MIB
        self._retention = timedelta(days=retention_days)  # closed batches are deleted after their TTL + this
        self.suggester: Any = None  # set by the container: OnboardingSuggester (model suggestions), optional
        self.relation_hypotheses = (
            True  # DEF-53: follows RELATIONSHIP_DISCOVERY_ENABLED (set by the container)
        )
        self.entity_graph: Any = (
            None  # set by the container: EntityGraphService (M10 relation hypotheses), optional
        )
        self.runner = SemanticRunner(self)  # semantic import: the batch's AI analysis (background, bounded)
        # batch approval (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b), set by the container: the import's drafts join ONE
        # proposal batch on the person's request; the import screen shows that batch
        self.attach_drafts: Callable[[UserContext, str, list[str]], Awaitable[str | None]] | None = None
        self.proposal_batch_of: Callable[[str], str | None] | None = None

    def _relation_hypotheses(self, items: list[ItemAnalysis], graph: Any, snapshot: Any) -> None:
        """M10 rule hypotheses over the batch (in place) — only while relationship discovery is enabled (DEF-53)."""
        if not self.relation_hypotheses:
            for item in items:
                item.analysis["relations"] = []
            return
        discover_batch_relations(items, graph, snapshot)

    @property
    def knowledge(self) -> KnowledgeService:
        return self._knowledge

    @property
    def store(self) -> OnboardingStore:
        return self._store

    @property
    def registry(self) -> Any:
        """The template registry (the same one people and the AI use)."""
        return self._metadata._authoring.registry

    # --- capabilities --------------------------------------------------------------------------------------
    @property
    def ai_available(self) -> bool:
        return (
            self.suggester is not None
            and bool(getattr(self.suggester, "available", False))
            and self.ai_items > 0
        )

    def capabilities(self) -> OnboardingCapabilities:
        return OnboardingCapabilities(
            formats=[*TEXT_FORMATS, *BINARY_FORMATS, ".zip"],
            parsers={
                kind: "available" if parser_available(kind) else "unavailable"
                for kind in ("markdown", "text", *BINARY_FORMATS.values())
            },
            upload_mb=self.limits.upload_bytes // MIB,
            expanded_mb=self.limits.expanded_bytes // MIB,
            max_files=self.limits.max_files,
            file_mb=self.limits.file_bytes // MIB,
            ttl_hours=int(self._ttl.total_seconds() // 3600),
            ai_available=self.ai_available,
            ai_items_per_batch=self.ai_items,
            ai_semantic_available=self.runner.available,
            ai_concurrency=self.runner.concurrency,
            ai_batch_review_calls=self.runner.review_calls,
            ai_model=self.runner.model if self.runner.available else None,
        )

    # --- create ----------------------------------------------------------------------------------------------
    async def upload(
        self,
        user: UserContext,
        parts: list[Any],
        source_kind: str,
        ai_mode: str = "basic",
        *,
        source_ready: bool = False,
    ) -> BatchOut:
        """The whole upload in a bounded worker slot (DEF-07): unpacking and analysis run off the event loop; while
        `workers` uploads are being analysed the next one waits, then gets `503 onboarding_busy`. `ai_mode="ai"`
        starts the semantic analysis in the background right after parsing (when a model is available)."""
        self._expire()
        self._check_quota(
            user.user_id, *self._store.staged_usage(user.user_id), 0
        )  # full already: no analysis
        async with self.pool.slot():
            ingested = await self.pool.run(lambda _abandoned: self.ingest_upload(parts, source_kind))
            batch = await self.create_batch(user, ingested, source_ready=source_ready)
        self.runner.prepare(user, batch.batch_id, ai_mode)
        if ai_mode == "ai" and self.runner.available:
            await self.runner.act(user, batch.batch_id, "start")
        return await self.get_batch(user, batch.batch_id)

    def _check_quota(self, actor: str, used_user: int, used_total: int, size: int) -> None:
        if used_user + size > self.user_quota or (size == 0 and used_user >= self.user_quota):
            raise self._quota_error(StagingQuotaError("user", used_user, self.user_quota, size))
        if used_total + size > self.total_quota or (size == 0 and used_total >= self.total_quota):
            raise self._quota_error(StagingQuotaError("total", used_total, self.total_quota, size))

    def _quota_error(self, exc: StagingQuotaError) -> ApiError:
        """Honest, actionable: how much is used, the limit, and how space comes back (DEF-08)."""

        def mb(n: int) -> float:
            return round(n / MIB, 1)

        details = {"used_mb": mb(exc.used), "limit_mb": mb(exc.limit), "needed_mb": mb(exc.size)}
        if exc.scope == "user":
            return ApiError(
                413,
                "staging_quota_exceeded",
                f"Во временном хранилище уже {mb(exc.used)} МБ ваших пакетов"
                + (f", этот добавил бы {mb(exc.size)} МБ" if exc.size else "")
                + f" — лимит {mb(exc.limit)} МБ. Создайте черновики по готовым пакетам и отмените их (или отмените "
                "ненужные) — место освободится сразу. Ничего не сохранено.",
                details,
            )
        hours = int(self._ttl.total_seconds() // 3600)
        return ApiError(
            503,
            "staging_full",
            f"Временное хранилище импорта заполнено ({mb(exc.used)} из {mb(exc.limit)} МБ). Повторите позже: место "
            f"освобождается, когда пакеты отменяют или истекает их срок ({hours} ч). Ничего не сохранено.",
            {**details, "retryable": True},
        )

    async def create_batch(
        self, user: UserContext, ingested: Ingested, *, source_ready: bool = False
    ) -> BatchOut:
        if not ingested.files:
            raise ApiError(422, "upload_empty", "Не выбрано ни одного файла.")
        if len(ingested.files) > self.limits.max_files:
            raise ApiError(
                413, "too_many_files", f"В пакете больше {self.limits.max_files} файлов: разделите его."
            )
        self._expire()
        snapshot = await self._knowledge.snapshot(user)  # once, on the event loop; the workers read it pinned
        taken = {d.id for d in snapshot.documents.values()} | self._proposals._store.open_create_ids()
        analyzer = Analyzer.pinned(self._metadata, snapshot, taken, self.pool)
        analysed: list[ItemAnalysis] = []
        for ordinal, incoming in enumerate(ingested.files):
            analysed.append(await analyze_file(user, incoming, ordinal, analyzer, self._parse_limits))
        graph = await self.entity_graph.graph(user) if self.entity_graph is not None else None
        now = self._clock()
        batch_id = uuid.uuid4().hex

        def resolve_and_stage(abandoned: threading.Event) -> None:
            """Batch-level resolution, relation hypotheses and the ONE staging transaction — in a worker too."""
            resolve_batch(
                analysed, snapshot, self._proposals._store.open_create_ids(), self._open_draft_bodies(user)
            )
            self._relation_hypotheses(analysed, graph, snapshot)
            upload_hash = hashlib.sha256("".join(i.checksum for i in analysed).encode()).hexdigest()
            rows = [
                {
                    "id": i.item_id,
                    "batch_id": batch_id,
                    "ord": n,
                    "path": i.path,
                    "size": i.size,
                    "checksum": i.checksum,
                    "media_type": i.parsed.media_type,
                    "parser": i.parsed.parser,
                    "parse_status": i.parsed.status,
                    "analysis_json": json.dumps(stored_analysis(i), ensure_ascii=False, default=str),
                    "content": i.content,
                    "decisions_json": json.dumps(i.decisions, ensure_ascii=False),
                    "ai_json": json.dumps({"state": "none"}),
                    "revision": 1,
                    "outcome_json": None,
                    # DEF-15: the bytes of a failure a retry may fix (bounded by the quota, dropped with the batch)
                    "raw": incoming.data if retryable(i) else None,
                }
                for n, (i, incoming) in enumerate(zip(analysed, ingested.files, strict=True))
            ]
            check(abandoned)
            self._store.insert_batch(
                {
                    "id": batch_id,
                    "actor": user.user_id,
                    "source_kind": ingested.source_kind,
                    "state": "parsed",
                    "file_count": len(analysed),
                    "bytes_total": ingested.bytes_total,
                    "upload_hash": upload_hash,
                    "revision": 1,
                    "created_at": now.isoformat(),
                    "expires_at": (now + self._ttl).isoformat(),
                    "expires_ts": (now + self._ttl).timestamp(),
                    "source_ready": 1 if source_ready else 0,
                },
                rows,
                user_quota=self.user_quota,
                total_quota=self.total_quota,
            )

        try:
            await self.pool.run(resolve_and_stage)
        except StagingQuotaError as exc:
            raise self._quota_error(exc) from None
        logger.info(
            "onboarding batch created id=%s files=%d parsed=%d kind=%s",
            batch_id,
            len(analysed),
            sum(1 for i in analysed if i.parsed.status == "parsed"),
            ingested.source_kind,
        )
        return await self.get_batch(user, batch_id)

    def _open_draft_bodies(self, user: UserContext) -> dict[str, str]:
        """Body key → document id of THIS author's open create drafts (another author's drafts are never revealed)."""
        out: dict[str, str] = {}
        for row in self._proposals._store.list_rows(None, None, open_only=True):
            if row["author"] != user.user_id or (row["operation"] or "update") != "create":
                continue
            try:
                body = split_frontmatter(row["proposed_content"] or "")[1]
            except FrontmatterError:
                continue
            if body.strip():
                out.setdefault(body_key(body), row["document_id"])
        return out

    def ingest_upload(self, parts: list[Any], source_kind: str) -> Ingested:
        """Form parts → files; a ZIP part is unpacked (bounded), every other part is one file (its name may carry
        the folder path the browser reported)."""
        from app.services.onboarding.ingest import _add, declared_size, is_system_junk, is_zip

        out = Ingested(source_kind=source_kind)
        seen: dict[str, str] = {}
        files = [p for p in parts if p.filename is not None and not is_system_junk(p.filename)]
        if not files or all(not p.data for p in files):
            raise ApiError(422, "upload_empty", "Не выбрано ни одного файла.")
        # the budget over ALL parts first (cheapest, most actionable), before any archive is decompressed
        declared = sum(
            declared_size(p.data, self.limits) if is_zip(p.filename) else len(p.data) for p in files
        )
        if declared > self.limits.expanded_bytes:
            raise ApiError(
                413, "archive_too_large", f"После распаковки больше {self.limits.expanded_bytes // MIB} МБ."
            )
        for part in files:
            if is_zip(part.filename):
                out.source_kind = "zip" if len(files) == 1 else source_kind
                read_zip(part.data, self.limits, out, seen)
            else:
                if len(out.files) >= self.limits.max_files:
                    raise ApiError(413, "too_many_files", f"В пакете больше {self.limits.max_files} файлов.")
                _add(out, seen, part.filename or "", part.data, self.limits)
        if out.expanded_total > self.limits.expanded_bytes:
            raise ApiError(
                413, "archive_too_large", f"Файлы занимают больше {self.limits.expanded_bytes // MIB} МБ."
            )
        return out

    # --- read ------------------------------------------------------------------------------------------------
    def _expire(self) -> None:
        now = self._clock()
        self._store.expire(now.timestamp())
        self._store.purge((now - self._retention).timestamp())

    def _batch_row(self, user: UserContext, batch_id: str) -> Any:
        self._expire()
        row = self._store.batch(batch_id) if len(batch_id) == 32 else None
        if row is None or row["actor"] != user.user_id:  # another user's batch is the same answer as none
            raise ApiError(404, "batch_not_found", "Пакет импорта не найден.")
        return row

    def _open_batch(self, user: UserContext, batch_id: str) -> Any:
        row = self._batch_row(user, batch_id)
        if row["state"] == "expired":
            raise ApiError(410, "staging_expired", "Срок хранения пакета истёк: загрузите файлы заново.")
        if row["state"] == "rejected":
            raise ApiError(409, "batch_closed", "Пакет отменён.")
        return row

    @staticmethod
    def _decisions(row: Any) -> ItemDecisions:
        return ItemDecisions.model_validate(json.loads(row["decisions_json"] or "{}"))

    def _summary(self, row: Any, snapshot: KnowledgeSnapshot) -> ItemSummary:
        a = json.loads(row["analysis_json"])
        d = self._decisions(row)
        outcome = (
            DraftOutcome.model_validate(json.loads(row["outcome_json"])) if row["outcome_json"] else None
        )
        if hides_a_reference(a, snapshot):
            return self._withheld_summary(row, d, outcome)
        parse_status = row["parse_status"]
        status: str
        if outcome is not None:
            status = outcome.state
        elif parse_status in ("invalid", "unsupported"):
            status = parse_status
        elif d.excluded:
            status = "skipped"
        elif d.reviewed:
            status = "reviewed"
        else:
            status = parse_status
        diagnostics = a.get("diagnostics") or []
        operation = (
            "skip"
            if d.excluded or parse_status in ("invalid", "unsupported")
            else (d.operation or a.get("operation") or "create")
        )
        ai = json.loads(row["ai_json"] or "{}")
        title = d.fields.get("title") or a.get("title") or ""
        return ItemSummary(
            item_id=row["id"],
            path=row["path"],
            display_name=row["path"].rsplit("/", 1)[-1],
            size=row["size"],
            media_type=row["media_type"],
            parser=row["parser"],
            parse_status=parse_status,
            status=status,
            proposed_operation=operation,
            document_id=a.get("document_id"),
            title=str(title),
            template_id=d.fields.get("template_id", a.get("template_id")),
            doc_type=d.fields.get("type", a.get("doc_type")),
            existing_doc=ExistingDocRef.model_validate(a["existing_doc"]) if a.get("existing_doc") else None,
            duplicates=a.get("duplicates") or [],
            errors=sum(1 for x in diagnostics if x["severity"] == "error"),
            warnings=sum(1 for x in diagnostics if x["severity"] == "warning"),
            links=len(a.get("links") or []),
            relations=len(a.get("relations") or []),
            needs_review=parse_status == "parsed"
            and not d.reviewed
            and (not a.get("has_valid_yaml") or operation == "update" or self._importance_unresolved(a, d)),
            excluded=d.excluded,
            ai_state=ai.get("state", "none"),
            revision=row["revision"],
            outcome=outcome,
            risky_markup=bool(a.get("risky_markup")),
            retryable=bool(row["has_raw"]) and parse_status in ("invalid", "unsupported"),
            importance=self._importance(a, d),
            tags=self._tags(a, d),
        )

    @staticmethod
    def _withheld_summary(row: Any, d: ItemDecisions, outcome: DraftOutcome | None) -> ItemSummary:
        """PRE-05: the reader's own file only. Duplicate / conflict are batch-level results of the comparison — the
        file itself parsed (as `restore_item` reads it); the UPDATE, the counts and the outcome's target are gone."""
        stored = row["parse_status"]
        parse_status = "parsed" if stored in ("parsed", "duplicate", "conflict") else stored
        status: str
        if outcome is not None:
            status = outcome.state
            outcome = DraftOutcome(state=outcome.state, proposal_id=outcome.proposal_id, code=outcome.code)
        elif parse_status in ("invalid", "unsupported"):
            status = parse_status
        elif d.excluded:
            status = "skipped"
        elif d.reviewed:
            status = "reviewed"
        else:
            status = parse_status
        return ItemSummary(
            item_id=row["id"],
            path=row["path"],
            display_name=row["path"].rsplit("/", 1)[-1],
            size=row["size"],
            media_type=row["media_type"],
            parser=row["parser"],
            parse_status=parse_status,
            status=status,
            proposed_operation="skip",
            warnings=1,  # the one neutral diagnostic of the withheld file
            needs_review=False,
            excluded=d.excluded,
            revision=row["revision"],
            outcome=outcome,
            withheld=True,
        )

    @classmethod
    def _tags(cls, a: dict[str, Any], d: ItemDecisions) -> list[str]:
        value = cls._value(a, d, "tags")
        return [str(t) for t in value][:30] if isinstance(value, list) else []

    @classmethod
    def _importance(cls, a: dict[str, Any], d: ItemDecisions) -> DocumentImportance | None:
        """The person's level, else a VALID level of the file's own YAML; never a model's, never a default."""
        value = cls._value(a, d, IMPORTANCE_KEY)
        return value if is_importance(value) else None

    @staticmethod
    def _importance_unresolved(a: dict[str, Any], d: ItemDecisions) -> bool:
        """The file states an invalid level and the person has not chosen one yet."""
        return IMPORTANCE_KEY not in d.fields and any(
            x.get("code") == "invalid_importance" for x in a.get("diagnostics") or []
        )

    @staticmethod
    def _counts(items: list[ItemSummary]) -> BatchCounts:
        counts = BatchCounts(total=len(items))
        for i in items:
            if i.parse_status in ("parsed", "conflict", "duplicate", "invalid", "unsupported"):
                setattr(counts, i.parse_status, getattr(counts, i.parse_status) + 1)
            counts.updates += int(i.proposed_operation == "update")
            counts.excluded += int(i.excluded)
            counts.withheld += int(i.withheld)
            if i.outcome is not None:
                setattr(counts, i.outcome.state, getattr(counts, i.outcome.state) + 1)
        return counts

    @staticmethod
    def _distribution(items: list[ItemSummary]) -> dict[str, int]:
        """Levels of the files to be imported (not excluded, parsed, not a duplicate): t1…t4 and `none`."""
        counts = {level: 0 for level in ("t1", "t2", "t3", "t4", "none")}
        for i in items:
            if i.proposed_operation != "skip" and i.parse_status in ("parsed", "conflict"):
                counts[i.importance or "none"] += 1
        return counts

    async def get_batch(self, user: UserContext, batch_id: str) -> BatchOut:
        """The batch as the reader may see it NOW (PRE-05: one snapshot, read on the event loop)."""
        self._batch_row(user, batch_id)
        return self._batch_out(user, batch_id, await self._knowledge.snapshot(user))

    def _batch_out(self, user: UserContext, batch_id: str, snapshot: KnowledgeSnapshot) -> BatchOut:
        row = self._batch_row(user, batch_id)
        items = [self._summary(r, snapshot) for r in self._store.items(batch_id)]
        return BatchOut(
            source_ready=bool(row["source_ready"]),
            importance_counts=self._distribution(items),
            proposal_batch_id=self.proposal_batch_of(batch_id)
            if self.proposal_batch_of is not None
            else None,
            batch_id=row["id"],
            state=row["state"],
            source_kind=row["source_kind"],
            created_at=datetime.fromisoformat(row["created_at"]),
            expires_at=datetime.fromisoformat(row["expires_at"]),
            file_count=row["file_count"],
            bytes_total=row["bytes_total"],
            revision=row["revision"],
            counts=self._counts(items),
            items=items,
            ai_available=self.ai_available,
            ai_run=self.runner.out(batch_id) if self._store.run(batch_id) is not None else None,
        )

    async def list_batches(self, user: UserContext) -> list[BatchListItem]:
        self._expire()
        snapshot = await self._knowledge.snapshot(user)  # PRE-05: counts of what the reader may see now
        out = []
        for row in self._store.batches_of(user.user_id):
            items = [self._summary(r, snapshot) for r in self._store.items(row["id"])]
            out.append(
                BatchListItem(
                    batch_id=row["id"],
                    state=row["state"],
                    created_at=datetime.fromisoformat(row["created_at"]),
                    expires_at=datetime.fromisoformat(row["expires_at"]),
                    file_count=row["file_count"],
                    counts=self._counts(items),
                )
            )
        return out

    def _item_row(self, user: UserContext, batch_id: str, item_id: str) -> Any:
        self._batch_row(user, batch_id)
        row = self._store.item(batch_id, item_id)
        if row is None:
            raise ApiError(404, "item_not_found", "Файл в пакете не найден.")
        return row

    async def item_detail(self, user: UserContext, batch_id: str, item_id: str) -> ItemDetail:
        """The file's card with its semantic profile resolved across the batch (entities, links, canonical tags),
        as the reader may see it now (PRE-05)."""
        row = self._item_row(user, batch_id, item_id)
        snapshot = await self._knowledge.snapshot(user)
        return self._item_detail(row, snapshot, await self.semantics(user, batch_id))

    get_item = item_detail

    def _item_detail(
        self, row: Any, snapshot: KnowledgeSnapshot, sem: BatchSemantics | None = None
    ) -> ItemDetail:
        item_id = row["id"]
        a = json.loads(row["analysis_json"])
        d = self._decisions(row)
        if hides_a_reference(a, snapshot):
            # PRE-05: only the reader's own file and their exclusion / review mark
            return ItemDetail(
                **self._summary(row, snapshot).model_dump(),
                checksum_sha256=row["checksum"],
                diagnostics=[_diag("warning", "source_withheld", IMPORT_WITHHELD_MESSAGE)],
                decisions=ItemDecisions(excluded=d.excluded, reviewed=d.reviewed),
            )
        fields = [FieldSuggestion.model_validate(f) for f in a.get("fields") or []]
        ai = json.loads(row["ai_json"] or "{}")
        item_sem = sem.items.get(item_id) if sem is not None else None
        fields += [
            FieldSuggestion.model_validate(
                {**s, "value": item_sem.tags}
                if item_sem is not None and s.get("field") == "tags" and s.get("origin") == "model"
                else s
            )
            for s in ai.get("suggestions") or []
        ]  # never applied by itself; tags in the batch's canonical form
        for name, value in d.fields.items():  # the person's edits are values of origin `user`
            fields = [f for f in fields if f.field != name or f.origin == "model"]
            fields.append(FieldSuggestion(field=name, value=value, origin="user", needs_review=False))
        links = [CandidateLink.model_validate(link) for link in a.get("links") or []]
        if d.selected_links is not None:  # the person decided: exactly these
            chosen = set(d.selected_links)
            for link in links:
                link.selected_by_user = link.link_id in chosen
        summary = self._summary(row, snapshot)
        return ItemDetail(
            **summary.model_dump(),
            checksum_sha256=row["checksum"],
            diagnostics=[Diagnostic.model_validate(x) for x in a.get("diagnostics") or []],
            fields=fields,
            candidate_links=links,
            relation_candidates=[
                RelationSuggestion.model_validate(
                    {
                        **rel,
                        # a relation the file declares in its YAML is in the draft anyway (DEF-16 post-audit)
                        "selected_by_user": rel["relation_id"] in set(d.selected_relations or [])
                        or is_declared(rel),
                    }
                )
                for rel in [*(a.get("relations") or []), *(item_sem.relations if item_sem else [])]
            ],
            decisions=d,
            body_preview=a.get("body_preview") or body_of(a, row["content"])[:PREVIEW_CHARS],
            preview_html=a.get("preview_html") or "",
            diff=a.get("diff"),
            diff_stats=a.get("diff_stats"),
            # a failed call: the reason of its stored code (a file failed before the reasons existed included)
            ai_note=failure_note(ai.get("code")) if ai.get("state") == "failed" else ai.get("note"),
            profile=item_sem.profile if item_sem is not None else None,
        )

    # --- decisions -------------------------------------------------------------------------------------------
    async def update_item(
        self, user: UserContext, batch_id: str, item_id: str, patch: ItemPatch
    ) -> ItemDetail:
        """Serialized with confirm and suggest on the batch lock: an edit never lands between a confirm's plan and
        its drafts (DEF-03); after a confirm it meets the created draft (409 item_confirmed)."""
        self._item_row(user, batch_id, item_id)
        snapshot = await self._knowledge.snapshot(user)
        async with self._lock(batch_id):
            self._update_item(user, batch_id, item_id, patch, snapshot, await self.semantics(user, batch_id))
        return await self.item_detail(user, batch_id, item_id)  # the selections as they are now

    def _update_item(
        self,
        user: UserContext,
        batch_id: str,
        item_id: str,
        patch: ItemPatch,
        snapshot: KnowledgeSnapshot,
        sem: BatchSemantics | None = None,
    ) -> ItemDetail:
        self._open_batch(user, batch_id)
        row = self._item_row(user, batch_id, item_id)
        if row["outcome_json"] and json.loads(row["outcome_json"]).get("state") == "draft_created":
            raise ApiError(409, "item_confirmed", "Черновик по этому файлу уже создан: правьте сам черновик.")
        if hides_a_reference(json.loads(row["analysis_json"]), snapshot):
            # PRE-05: no decision is taken over an analysis the reader may not see
            raise ApiError(409, "item_withheld", IMPORT_WITHHELD_MESSAGE)
        if row["revision"] != patch.expected_revision:
            raise ApiError(
                409,
                "stale_revision",
                "Файл уже изменили в другой вкладке: обновите страницу.",
                {"current_revision": row["revision"]},
            )
        a = json.loads(row["analysis_json"])
        d = self._decisions(row)
        if row["parse_status"] == "duplicate" and (
            patch.excluded is False or patch.operation in ("create", "update")
        ):  # an exact copy (of a file, a draft or the current document) never becomes a second draft: DEF-40
            raise ApiError(422, "item_duplicate", DUPLICATE_MESSAGE)
        if patch.excluded is not None:
            if not patch.excluded and row["parse_status"] in ("invalid", "unsupported"):
                raise ApiError(422, "item_not_importable", "Этот файл нельзя импортировать: см. диагностику.")
            d.excluded = patch.excluded
        if patch.operation is not None:
            allowed = {"skip"} | ({"update"} if a.get("existing_doc") else {"create"})
            if patch.operation not in allowed:
                raise ApiError(422, "operation_invalid", "Для этого файла такая операция недоступна.")
            d.operation = patch.operation
            if patch.operation == "skip":
                d.excluded = True
            elif patch.excluded is None:
                d.excluded = False
        if patch.fields is not None:
            if (d.operation or a.get("operation")) == "update" and patch.fields:
                raise ApiError(
                    422,
                    "update_fields_locked",
                    "Изменение существующего документа создаётся из файла как есть; поля правьте в черновике после "
                    "создания.",
                )
            d.fields = {**d.fields, **self._validate_fields(patch.fields)}
        if patch.selected_links is not None:
            links = {link["link_id"]: link for link in a.get("links") or []}
            for link_id in patch.selected_links:
                link = links.get(link_id)
                if link is None:
                    raise ApiError(422, "link_unknown", "Такой связи в файле нет.")
                if link["resolve_state"] not in ("resolved", "in_batch"):
                    raise ApiError(
                        422, "link_unresolved", "Связь не разрешена (документ не найден или неоднозначен)."
                    )
            d.selected_links = list(dict.fromkeys(patch.selected_links))
        item_sem = sem.items.get(item_id) if sem is not None else None
        if patch.selected_entities is not None:
            known = {e.entity_id: e for e in item_sem.profile.entities} if item_sem else {}
            for entity in patch.selected_entities:
                found = known.get(entity)
                if found is None:
                    raise ApiError(422, "entity_unknown", "Такой сущности в профиле файла нет.")
                if not found.selectable:
                    raise ApiError(
                        422, "entity_unselectable", found.unresolved_reason or "Сущность нельзя объявить."
                    )
            d.selected_entities = list(dict.fromkeys(patch.selected_entities))
        if patch.selected_doc_relations is not None:
            if patch.selected_doc_relations and (d.operation or a.get("operation")) == "update":
                raise ApiError(
                    422,
                    "update_fields_locked",
                    "Изменение существующего документа создаётся из файла как есть; связи с документами правьте в "
                    "черновике после создания.",
                )
            links = {r.rel_id: r for r in item_sem.profile.doc_relations} if item_sem else {}
            for rel_id in patch.selected_doc_relations:
                link = links.get(rel_id)
                if link is None:
                    raise ApiError(
                        422, "doc_relation_unknown", "Такой связи с документом в профиле файла нет."
                    )
                if not link.selectable:
                    raise ApiError(
                        422, "doc_relation_unresolved", link.unresolved_reason or "Связь не разрешена."
                    )
            d.selected_doc_relations = list(dict.fromkeys(patch.selected_doc_relations))
        if patch.selected_relations is not None or patch.relation_reasons is not None:
            relations = {
                rel["relation_id"]: rel
                for rel in [*(a.get("relations") or []), *(item_sem.relations if item_sem else [])]
            }
            declared = {k for k, rel in relations.items() if is_declared(rel)}
            chosen = list(
                dict.fromkeys(
                    patch.selected_relations
                    if patch.selected_relations is not None
                    else d.selected_relations or []
                )
            )
            reasons = {
                **d.relation_reasons,
                **{k: v.strip() for k, v in (patch.relation_reasons or {}).items()},
            }
            for relation_id in chosen:
                rel = relations.get(relation_id)
                if rel is None:
                    raise ApiError(422, "relation_unknown", "Такой связи в файле нет.")
                if relation_id in declared:
                    continue  # declared in the file's YAML: in the draft anyway, only its reason is decided here
                if not rel["selectable"]:
                    raise ApiError(
                        422, "relation_unresolved", rel.get("unresolved_reason") or "Сущность не определена."
                    )
                # DEF-16: the same review rule as the M10 queue — a contradicted relation needs an explicit reason
                if contested(rel) and len(reasons.get(relation_id, "")) < MIN_RELATION_REASON:
                    raise _reason_required(relation_id)
            for relation_id in declared & set(patch.relation_reasons or {}):
                if contested(relations[relation_id]) and len(reasons[relation_id]) < MIN_RELATION_REASON:
                    raise _reason_required(relation_id)  # a contested declaration's reason is a real one too
            d.selected_relations = [k for k in chosen if k not in declared]
            kept = {
                k: v[:MAX_RELATION_REASON]
                for k, v in reasons.items()
                if k in relations and contested(relations[k]) and (k in declared or k in d.selected_relations)
            }
            if len(kept) > MAX_SELECTED_RELATIONS:
                raise ApiError(
                    422,
                    "too_many_contested_relations",
                    f"В файле больше {MAX_SELECTED_RELATIONS} спорных связей: разделите файл или уберите часть "
                    "объявлений.",
                )
            d.relation_reasons = kept
        if patch.reviewed is not None:
            d.reviewed = patch.reviewed
        if not self._store.update_item(
            batch_id, item_id, patch.expected_revision, decisions_json=d.model_dump_json()
        ):
            raise ApiError(409, "stale_revision", "Файл уже изменили: обновите страницу.")
        self._store.set_batch(batch_id, state="review", bump=False)
        return self._item_detail(self._item_row(user, batch_id, item_id), snapshot, sem)

    def _validate_fields(self, fields: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, value in fields.items():
            if name not in EDITABLE_FIELDS:
                raise ApiError(422, "field_not_editable", f"Поле {name} нельзя менять при импорте.")
            if name in ("tags", "related_ids"):
                if not isinstance(value, list) or not all(
                    isinstance(v, str) and 0 < len(v) <= 128 for v in value
                ):
                    raise ApiError(422, "field_invalid", f"{name}: нужен список строк.", {"field": name})
                out[name] = list(dict.fromkeys(v.strip() for v in value if v.strip()))[: LIST_LIMITS[name]]
            elif name == "type":  # None: «по шаблону» — the type comes from the template
                if value is not None and value not in {t.value for t in DocType}:
                    raise ApiError(422, "field_invalid", "Неизвестный тип документа.", {"field": name})
                out[name] = value
            elif (
                name == IMPORTANCE_KEY
            ):  # None: «Не определён» (also the way to drop an invalid source value)
                if value is not None and not is_importance(value):
                    raise ApiError(422, "field_invalid", INVALID_IMPORTANCE_MESSAGE, {"field": name})
                out[name] = value
            elif name == "template_id":
                if value is not None and self._metadata._authoring.registry.get(str(value)) is None:
                    raise ApiError(422, "field_invalid", "Такого шаблона нет.", {"field": name})
                out[name] = value
            else:
                limit = TEXT_LIMITS.get(name, 300)
                if value is not None and (not isinstance(value, str) or len(value.strip()) > limit):
                    raise ApiError(
                        422,
                        "field_invalid",
                        f"{name}: не текст или длиннее {limit} символов.",
                        {"field": name, "max_length": limit},
                    )
                out[name] = value.strip() if isinstance(value, str) else value
        if "title" in out and not out["title"]:
            raise ApiError(422, "field_invalid", "Название не может быть пустым.", {"field": "title"})
        return out

    # --- plan / preview --------------------------------------------------------------------------------------
    @staticmethod
    def _value(a: dict[str, Any], d: ItemDecisions, name: str) -> Any:
        if name in d.fields:
            return d.fields[name]
        for f in a.get("fields") or []:  # deterministic suggestions; a model's one counts only once accepted
            if f["field"] == name and f["origin"] != "model":
                return f["value"]
        return None

    async def _plan(
        self, user: UserContext, batch_id: str, item_ids: list[str], used: dict[str, Any] | None = None
    ) -> BatchPreview:
        """`used` (confirm) receives the very rows the plan was built from: the drafts are made from them."""
        row = self._open_batch(user, batch_id)
        rows = {r["id"]: r for r in self._store.items(batch_id)}
        if used is not None:
            used.update(rows)
        unknown = [i for i in item_ids if i not in rows]
        if unknown:
            raise ApiError(
                422, "item_unknown", "В выборе есть файлы не из этого пакета.", {"item_ids": unknown}
            )
        snapshot = await self._knowledge.snapshot(user)
        sem = await self.semantics(user, batch_id, list(rows.values()))
        ready = bool(row["source_ready"])
        planned: list[PlannedItem] = []
        blocked: list[PlannedItem] = []
        targets: dict[str, str] = {}
        fingerprint_parts: list[str] = [str(row["revision"])]
        for item_id in dict.fromkeys(item_ids):
            r = rows[item_id]
            a = json.loads(r["analysis_json"])
            d = self._decisions(r)
            if hides_a_reference(a, snapshot):
                # PRE-05: never a draft from (nor a plan naming) a withheld analysis
                blocked.append(
                    PlannedItem(
                        item_id=item_id,
                        path=r["path"],
                        operation="skip",
                        document_id=None,
                        title="",
                        template_id=None,
                        related_ids=[],
                        errors=[_diag("error", "source_withheld", IMPORT_WITHHELD_MESSAGE)],
                    )
                )
                fingerprint_parts.append(f"{item_id}:{r['revision']}:withheld")
                continue
            errors: list[Diagnostic] = []
            outcome = json.loads(r["outcome_json"]) if r["outcome_json"] else None
            operation = d.operation or a.get("operation") or "create"
            if r["parse_status"] in ("invalid", "unsupported"):
                errors.append(
                    _diag("error", "item_not_importable", "Файл не разобран: импортировать нельзя.")
                )
            if d.excluded or operation == "skip":
                errors.append(_diag("error", "item_excluded", "Файл исключён из импорта."))
            if r["parse_status"] == "duplicate":
                errors.append(_diag("error", "item_duplicate", DUPLICATE_MESSAGE))
            if r["content"] is None and not (outcome and outcome.get("state") == "draft_created"):
                errors.append(
                    _diag("error", "staging_missing", "Текст файла больше не хранится: загрузите заново.")
                )
            if a.get("sensitive"):
                errors.append(
                    _diag(
                        "error",
                        "secret_detected",
                        "В файле вероятные секреты или персональные данные: удалите их и загрузите файл заново.",
                    )
                )
            chosen = set(d.selected_relations or [])
            item_sem = sem.items.get(item_id)
            for rel in [*(a.get("relations") or []), *(item_sem.relations if item_sem else [])]:
                declared = is_declared(rel)
                if not contested(rel) or not (declared or rel["relation_id"] in chosen):
                    continue
                if len(d.relation_reasons.get(rel["relation_id"], "")) < MIN_RELATION_REASON:
                    errors.append(
                        _diag(
                            "error",
                            "conflict_reason_required",
                            f"Связь «{_triple(rel)}», объявленная в YAML файла, оспорена другим источником: "
                            "укажите причину в карточке файла."
                            if declared
                            else "У выбранной связи есть противоречащий источник: укажите причину в карточке файла.",
                        )
                    )
            title = str(self._value(a, d, "title") or "").strip()
            if not title:
                errors.append(_diag("error", "title_missing", "Укажите название.", "title"))
            if self._importance_unresolved(a, d):
                errors.append(
                    _diag(
                        "error",
                        "invalid_importance",
                        "В YAML файла недопустимое значение `importance`: исправьте файл и загрузите его заново."
                        if operation == "update"
                        else "В YAML файла недопустимое значение `importance`: выберите в карточке файла уровень "
                        "T1–T4 или «Не определён».",
                        IMPORTANCE_KEY,
                    )
                )
            if operation == "create" and not a.get("has_valid_yaml"):  # the fields become NewDocumentMetadata
                for name, limit in TEXT_LIMITS.items():
                    value = self._value(a, d, name)
                    if isinstance(value, str) and len(value.strip()) > limit:
                        errors.append(
                            _diag("error", "field_invalid", f"Поле {name} длиннее {limit} символов.", name)
                        )
            doc_id = a.get("document_id")
            existing_rev = ""
            if operation == "update":
                existing = snapshot.get(doc_id or "")
                if existing is None:
                    errors.append(
                        _diag("error", "update_target_missing", "Документ для изменения больше не доступен.")
                    )
                else:
                    existing_rev = existing.revision
                    base = (a.get("existing_doc") or {}).get("revision")
                    if base != existing.revision:
                        errors.append(
                            _diag(
                                "error",
                                "revision_conflict",
                                f"{doc_id} изменился после загрузки: загрузите файл заново.",
                            )
                        )
            if doc_id and operation == "create":
                key = doc_id.lower()  # drafts and the base compare ids case-insensitively (DEF-37)
                if key in targets:
                    errors.append(
                        _diag(
                            "error",
                            "duplicate_target",
                            f"ID {doc_id} выбран дважды (и в «{targets[key]}»).",
                            "id",
                        )
                    )
                targets.setdefault(key, r["path"])
            related = self._related_ids(a, d)
            plan = PlannedItem(
                item_id=item_id,
                path=r["path"],
                operation="update" if operation == "update" else "create",
                document_id=doc_id,
                title=title,
                template_id=self._value(a, d, "template_id"),
                related_ids=related,
                entity_relations=len(d.selected_relations or []),
                errors=errors,
                importance=self._importance(a, d),
                doc_status="approved"
                if ready and operation == "create" and self._promotable(r["content"])
                else None,
            )
            if operation == "create":
                if plan.importance is None and not self._importance_unresolved(a, d):
                    plan.warnings.append(
                        _diag(
                            "warning",
                            "importance_missing",
                            "Уровень важности не назначен: черновик создать можно, но для согласования пакета он "
                            "обязателен (назначьте его массово в панели «Важность»).",
                            IMPORTANCE_KEY,
                        )
                    )
                if not plan.template_id:
                    plan.warnings.append(
                        _diag(
                            "warning",
                            "no_template",
                            "Без шаблона: схема это допускает, разделы шаблона не проверяются.",
                        )
                    )
            plan.warnings.extend(self._notes(r, sem))
            (blocked if errors else planned).append(plan)
            fingerprint_parts.append(f"{item_id}:{r['revision']}:{existing_rev}")
        fingerprint = hashlib.sha256("|".join(fingerprint_parts).encode()).hexdigest()
        selected = set(item_ids)
        skipped = [self._summary(r, snapshot) for r in rows.values() if r["id"] not in selected]
        return BatchPreview(
            batch_id=batch_id,
            revision=row["revision"],
            fingerprint=fingerprint,
            planned=planned,
            blocked=blocked,
            skipped=skipped,
            creates=sum(1 for p in planned if p.operation == "create"),
            updates=sum(1 for p in planned if p.operation == "update"),
        )

    def _notes(self, row: Any, sem: BatchSemantics) -> list[Diagnostic]:
        """Non-blocking notes of a file (and of its draft in a proposal batch): what the person has NOT accepted of
        the analysis (counted as a dry bulk acceptance would see it) and a planned / historical state the analysis
        named. A correct document is published without its unaccepted suggestions — they never block it."""
        item_sem = sem.items.get(row["id"])
        if item_sem is None:
            return []
        probe = {**dict(row), "outcome_json": None}  # a created draft: what was left out
        item, _ = self._accept_one(probe, sem, set(ACCEPT_PARTS))
        if item.refused:
            return []
        notes: list[Diagnostic] = []
        fields = sum(1 for c in item.changes if c.part in ("fields", "tags"))
        entities = sum(1 for c in item.changes if c.part == "entities")
        links = sum(1 for c in item.changes if c.part in ("relations", "doc_relations"))
        links += sum(1 for x in item.skipped if x.part == "relations")
        if fields or entities:
            notes.append(
                _diag(
                    "warning",
                    "ai_suggestions_pending",
                    f"Не приняты предложения AI: поля и теги — {fields}, сущности — {entities}. Документ будет "
                    "опубликован без них; согласование это не блокирует.",
                )
            )
        if links:
            notes.append(
                _diag(
                    "warning",
                    "relations_unconfirmed",
                    f"Не подтверждено кандидатов связей: {links}. В документ попадут только связи, принятые вами.",
                )
            )
        temporal = item_sem.profile.temporal
        if temporal in ("planned", "historical"):
            notes.append(
                _diag(
                    "warning",
                    "temporal_state",
                    "AI отметил, что документ описывает "
                    + ("планируемое" if temporal == "planned" else "прошлое")
                    + " состояние: проверьте статус и формулировки.",
                )
            )
        return notes

    @staticmethod
    def _promotable(content: str | None) -> bool:
        """A ready batch's NEW document becomes `approved` unless its own YAML already says otherwise than draft /
        in review (a `deprecated` or an `approved` text stays as written)."""
        if not content:
            return False
        try:
            meta = load_frontmatter(split_frontmatter(content)[0]) if content.startswith("---") else {}
        except FrontmatterError:
            return True  # no valid YAML: the draft is built from the fields, status by the mode
        return str(meta.get("status") or "draft") in (DocStatus.draft.value, DocStatus.in_review.value)

    @staticmethod
    def _related_ids(a: dict[str, Any], d: ItemDecisions) -> list[str]:
        links = {link["link_id"]: link for link in a.get("links") or []}
        if "related_ids" in d.fields:
            chosen = list(d.fields["related_ids"])
        else:
            chosen = list(a.get("yaml_related_ids") or [])
        if d.selected_links is not None:  # a preselected (YAML) link the person unticked leaves the draft
            unticked = {
                v["target_document_id"]
                for k, v in links.items()
                if v.get("selected_by_user") and k not in d.selected_links
            }
            chosen = [x for x in chosen if x not in unticked]
        selected = (
            d.selected_links
            if d.selected_links is not None
            else [k for k, v in links.items() if v.get("selected_by_user")]
        )
        for link_id in selected:
            link = links.get(link_id)
            if link and link["resolve_state"] in ("resolved", "in_batch"):
                chosen.append(link["target_document_id"])
        own = a.get("document_id")
        return [x for x in dict.fromkeys(chosen) if x and x != own][:50]

    async def preview(self, user: UserContext, batch_id: str, item_ids: list[str]) -> BatchPreview:
        """Side-effect free: nothing is created, the batch revision does not move."""
        return await self._plan(user, batch_id, item_ids)

    # --- confirm ---------------------------------------------------------------------------------------------
    def _lock(self, batch_id: str) -> asyncio.Lock:
        return self._locks.setdefault(batch_id, asyncio.Lock())

    async def confirm(self, user: UserContext, batch_id: str, req: ConfirmRequest) -> ConfirmResult:
        request_hash = hashlib.sha256(
            json.dumps({"items": sorted(set(req.item_ids)), "fp": req.fingerprint}).encode()
        ).hexdigest()
        async with self._lock(batch_id):
            self._batch_row(user, batch_id)
            stored = self._store.confirmation(batch_id, req.idempotency_key)
            if (
                stored is not None
            ):  # a retried confirm (double click, lost answer): the same result, nothing new
                if stored["request_hash"] != request_hash:
                    raise ApiError(
                        409,
                        "idempotency_key_reused",
                        "Ключ подтверждения уже использован для другого выбора.",
                    )
                result = ConfirmResult.model_validate(json.loads(stored["result_json"]))
                # PRE-05: the replay names only documents the reader sees now
                snapshot = await self._knowledge.snapshot(user)
                shown = {k: _visible_outcome(o, snapshot) for k, o in result.outcomes.items()}
                return result.model_copy(update={"replayed": True, "outcomes": shown})
            row = self._open_batch(user, batch_id)
            if row["revision"] != req.expected_revision:
                raise ApiError(
                    409,
                    "stale_revision",
                    "Пакет изменился: проверьте выбор заново.",
                    {"current_revision": row["revision"]},
                )
            used: dict[str, Any] = {}
            plan = await self._plan(user, batch_id, req.item_ids, used)
            if plan.fingerprint != req.fingerprint:
                raise ApiError(
                    409,
                    "fingerprint_mismatch",
                    "План импорта устарел (изменились файлы или документы): проверьте выбор заново.",
                )
            if plan.blocked:
                raise ApiError(
                    422,
                    "selection_invalid",
                    "Часть выбранных файлов нельзя создать как есть.",
                    {"blocked": [b.model_dump() for b in plan.blocked]},
                )
            outcomes: dict[str, DraftOutcome] = {}
            try:
                return await self._apply(user, batch_id, req, request_hash, plan, used, outcomes)
            except ApiError:
                raise
            except Exception as exc:  # infrastructure: no stored result — the retry with the same key resumes
                raise self._interrupted(batch_id, plan, outcomes, exc) from exc

    @staticmethod
    def _interrupted(
        batch_id: str, plan: BatchPreview, outcomes: dict[str, DraftOutcome], exc: Exception
    ) -> ApiError:
        """An infrastructure failure mid-confirm (a database lock, a crash) says exactly what exists (DEF-39): the
        drafts created so far stay (each is idempotent per file), the rest are not created, and the SAME request
        resumes. Nothing is stored as the confirm's result, so the retry is not a replay of this failure."""
        total = len(plan.planned)
        done = [i for i, o in outcomes.items() if o.state == "draft_created"]
        busy = is_storage_busy(exc)
        logger.warning(
            "onboarding confirm interrupted batch=%s created=%d of=%d error=%s",
            batch_id,
            len(done),
            total,
            type(exc).__name__,
        )
        cause = "хранилище занято другой операцией" if busy else "внутренняя ошибка сервера"
        created = (
            f"черновики уже созданы для {len(done)} из {total} файлов, остальные не созданы"
            if done
            else f"черновики не созданы (0 из {total})"
        )
        return ApiError(
            503 if busy else 500,
            "storage_busy" if busy else "confirm_interrupted",
            f"Подтверждение прервано ({cause}): {created}. Повторите «Создать черновики» — уже созданные черновики "
            "не продублируются.",
            {
                "retryable": True,
                "created": len(done),
                "pending": total - len(done),
                "created_item_ids": done,
            },
        )

    async def _apply(
        self,
        user: UserContext,
        batch_id: str,
        req: ConfirmRequest,
        request_hash: str,
        plan: BatchPreview,
        used: dict[str, Any],
        outcomes: dict[str, DraftOutcome],
    ) -> ConfirmResult:
        """Creates the planned drafts (filling `outcomes` as it goes) and stores the confirm's result. A file another
        selected file links to (semantic import) is created first: the link gets the ID its draft received."""
        closed: str | None = None
        sem = await self.semantics(user, batch_id, list(used.values()))
        batch_row = self._store.batch(batch_id)
        ready = bool(batch_row["source_ready"]) if batch_row is not None else False
        created: dict[str, str] = {}
        for item in self._creation_order(plan.planned, sem, used):
            # a cancel (or the TTL) may close the batch while drafts are being created: the file in flight
            # finishes from the plan's snapshot, nothing after it is created (DEF-03)
            current = self._store.batch(batch_id)
            closed = closed or (
                "rejected" if current is None else current["state"] if current["state"] in CLOSED else None
            )
            if closed is not None:
                outcomes[item.item_id] = DraftOutcome(
                    state="draft_failed",
                    operation=item.operation,
                    code="batch_closed",
                    message="Пакет отменён или истёк во время подтверждения: черновик по файлу не создан.",
                    document_id=item.document_id,
                )
            else:
                outcomes[item.item_id] = await self._create_one(
                    user, batch_id, item, used[item.item_id], sem, created, ready=ready
                )
            if outcomes[item.item_id].state == "draft_created" and outcomes[item.item_id].document_id:
                created[item.item_id] = str(outcomes[item.item_id].document_id)
            self._store.set_outcome(batch_id, item.item_id, outcomes[item.item_id].model_dump())
        failed = sum(1 for o in outcomes.values() if o.state == "draft_failed")
        current = self._store.batch(batch_id)
        if closed is None and current is not None and current["state"] in CLOSED:
            closed = current["state"]
        state = closed or ("partially_confirmed" if failed else "confirmed")
        if closed is None:  # a closed batch stays closed: a confirm never reopens a cancelled batch
            self._store.set_batch(batch_id, state=state)
        result = ConfirmResult(
            batch_id=batch_id,
            state=state,
            outcomes=outcomes,
            created=len(outcomes) - failed,
            failed=failed,
        )
        self._store.put_confirmation(
            batch_id,
            req.idempotency_key,
            request_hash,
            result.model_dump(mode="json"),
            self._clock().isoformat(),
        )
        logger.info("onboarding confirm batch=%s created=%d failed=%d", batch_id, result.created, failed)
        return result

    @staticmethod
    def _merged_yaml(
        content: str,
        d: ItemDecisions,
        item: PlannedItem,
        typed: dict[str, list[str]] | None = None,
        references: list[str] | None = None,
        *,
        approved: bool = False,
    ) -> str:
        """The file's valid frontmatter with ONLY the person's decisions applied: every other key (typed `relations`,
        `version`, `synthetic`, a pinned `template_version`, …) stays as the author wrote it. `approved`: the batch is
        «Готовая документация» — the person's statement, in force only after review, merge and sync."""
        yaml_text, body = split_frontmatter(content)
        meta = load_frontmatter(yaml_text)
        if approved:
            meta["status"] = DocStatus.approved.value
        for name in ("title", "type", "owner", "tags", "summary"):
            if name in d.fields:
                value = d.fields[name]
                if value in (None, "", []):
                    meta.pop(name, None)
                else:
                    meta[name] = value
        if "template_id" in d.fields:  # another template: pinned to its active version on import
            meta.pop("template_version", None)
            if d.fields["template_id"]:
                meta["template"] = d.fields["template_id"]
            else:
                meta.pop("template", None)
        related = list(dict.fromkeys([*item.related_ids, *(references or [])]))[:50]
        if related:
            meta["related_ids"] = related
        else:
            meta.pop("related_ids", None)
        if typed:  # links to other documents the person accepted: added to the file's own `relations`
            own = meta.get("relations")
            merged = {str(k): list(v) for k, v in own.items()} if isinstance(own, dict) else {}
            for kind, targets in typed.items():
                merged[kind] = list(dict.fromkeys([*(merged.get(kind) or []), *targets]))
            meta["relations"] = merged
        if IMPORTANCE_KEY in d.fields:  # the person's level; «Не определён» removes the key (never `null`)
            if d.fields[IMPORTANCE_KEY] is None:
                meta.pop(IMPORTANCE_KEY, None)
            else:
                meta[IMPORTANCE_KEY] = d.fields[IMPORTANCE_KEY]
        dumped = yaml.safe_dump(
            meta, allow_unicode=True, sort_keys=False, default_flow_style=None, width=1000
        )
        return f"---\n{dumped}---\n\n{body}"

    @staticmethod
    def _reason(batch_id: str, path: str, disputed: list[dict[str, Any]], d: ItemDecisions) -> str:
        """The draft's reason (and so the MR description): EVERY contested relation of the file — selected or declared
        in its YAML — with what contradicts it and the person's reason (DEF-16). The first line is the short summary
        (the MR title and the commit subject); each relation is a line of its own, ended by a space so a one-line
        field that drops line breaks still separates them. Each part is bounded (labels, sources per relation, the
        reason ≤ MAX_RELATION_REASON), the whole by MAX_IMPORT_REASON_CHARS — nothing is cut silently."""
        head = REASON.format(batch=batch_id[:8], path=path)
        if not disputed:
            return head
        lines = [f"{head}. Спорные связи: {len(disputed)} — каждая принята с причиной."]
        for n, rel in enumerate(disputed, start=1):
            reason = d.relation_reasons.get(rel["relation_id"], "")[:MAX_RELATION_REASON]
            declared = " (объявлена в YAML файла)" if is_declared(rel) else ""
            lines.append(
                f"{n}) Связь «{_triple(rel)}»{declared} оспорена ({_against(rel)}); принята с причиной: {reason}"
            )
        text = " \n".join(lines)
        if len(text) <= MAX_IMPORT_REASON_CHARS:
            return text
        # never expected (≤ 25 bounded lines fit): the rest is counted, not dropped silently
        kept: list[str] = []
        for line in lines:
            if len(" \n".join([*kept, line])) > MAX_IMPORT_REASON_CHARS - 300:
                break
            kept.append(line)
        rest = len(lines) - len(kept)
        return " \n".join(
            [
                *kept,
                f"… и ещё {rest} спорных связей не поместились в описание: см. entity_relations черновика.",
            ]
        )

    async def _create_one(
        self,
        user: UserContext,
        batch_id: str,
        item: PlannedItem,
        row: Any,
        sem: BatchSemantics | None = None,
        created: dict[str, str] | None = None,
        *,
        ready: bool = False,
    ) -> DraftOutcome:
        """One draft from the row the plan was built from (`row`). A failure of THIS file (an API refusal, a value
        the draft refuses) is its outcome (`draft_failed` with a code), never a failed confirm (DEF-04). An
        infrastructure failure (database, crash) still stops the confirm: the idempotent retry resumes it."""
        if row["outcome_json"]:
            previous = DraftOutcome.model_validate(json.loads(row["outcome_json"]))
            if previous.state == "draft_created":  # confirmed before: never a second draft
                return previous
        content: str | None = row["content"]
        if content is None:  # never a draft from an empty string (DEF-03)
            return DraftOutcome(
                state="draft_failed",
                operation=item.operation,
                code="staging_missing",
                message="Текст файла больше не хранится: загрузите файл заново.",
                document_id=item.document_id,
            )
        a = json.loads(row["analysis_json"])
        d = self._decisions(row)
        chosen = set(d.selected_relations or [])
        item_sem = sem.items.get(item.item_id) if sem is not None else None
        model_relations = [r for r in (item_sem.relations if item_sem else []) if r["selectable"]]
        relations = [*(a.get("relations") or []), *model_relations]
        selected = [r for r in relations if r["relation_id"] in chosen and not is_declared(r)]
        disputed = [r for r in relations if contested(r) and (r in selected or is_declared(r))]
        reason = self._reason(batch_id, row["path"], disputed, d)
        request_id = (
            f"onb-{batch_id[:16]}-{item.item_id[:16]}"  # per item: a crash/retry finds the same draft
        )
        entities = self._entity_declarations(item_sem, sem, d)
        typed, references, missing = self._doc_links(item_sem, d, created or {})
        try:
            declared = {str(e["key"]) for e in parse_document(content).metadata.get("entities", [])}
            declared |= {str(e["key"]) for e in entities}
            change = declarations_for(selected, declared) if selected else None
            if entities:
                change = change or DeclarationChange()
                change.add_entities = [*entities, *change.add_entities]
            if change is not None:  # one declaration per triple (a rule and a model hypothesis may coincide)
                change.add_relations = list(
                    {(r["subject"], r["predicate"], r["object"]): r for r in change.add_relations}.values()
                )
            if item.operation == "update":
                existing = a["existing_doc"]
                if change is not None:  # M10: the selected relations as declarations of the change
                    content = apply_declarations(content, change)
                detail = await self._proposals.create(
                    user,
                    DraftCreate(
                        document_id=existing["document_id"],
                        base_revision=existing["revision"],
                        proposed_content=content,
                        reason=reason,
                        origin="import",
                        client_request_id=request_id,
                    ),
                )
            elif a.get(
                "has_valid_yaml"
            ):  # the file's own YAML is kept; the person's decisions are merged into it
                promote = ready and self._promotable(content)
                if (
                    d.fields
                    or set(item.related_ids) != set(a.get("yaml_related_ids") or [])
                    or typed
                    or references
                    or promote
                ):
                    content = self._merged_yaml(content, d, item, typed, references, approved=promote)
                if change is not None:
                    content = apply_declarations(content, change)
                detail = await self._proposals.create_imported(
                    user, content, reason=reason, client_request_id=request_id
                )
            else:
                doc_type = self._value(a, d, "type") or a.get("doc_type")
                metadata = NewDocumentMetadata(
                    id=a.get("document_id") or "",
                    title=item.title,
                    owner=str(self._value(a, d, "owner") or ""),
                    tags=[str(t) for t in (self._value(a, d, "tags") or [])][:30],
                    related_ids=list(dict.fromkeys([*item.related_ids, *references]))[:50],
                    relations=typed,
                    summary=(str(self._value(a, d, "summary"))[:1000] or None)
                    if self._value(a, d, "summary")
                    else None,
                    type=DocType(doc_type)
                    if doc_type in {t.value for t in DocType} and not item.template_id
                    else None,
                    entities=change.add_entities if change else [],
                    entity_relations=change.add_relations if change else [],
                    importance=self._importance(a, d),
                    status=DocStatus.approved if ready else DocStatus.draft,
                )
                body = (body_of(a, content) or content).strip("\n") + "\n"
                detail = await self._proposals.create_new_document(
                    user,
                    NewDocumentDraftCreate(
                        template_id=item.template_id,
                        metadata=metadata,
                        body=body,
                        reason=reason,
                        origin="import",
                        client_request_id=request_id,
                    ),
                )
        except ApiError as exc:
            return DraftOutcome(
                state="draft_failed",
                operation=item.operation,
                code=exc.code,
                message=exc.message,
                document_id=item.document_id,
            )
        except ValidationError as exc:  # a value the draft refuses: named, never echoed (it is file text)
            fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
            logger.warning(
                "onboarding draft invalid batch=%s item=%s fields=%s",
                batch_id,
                item.item_id,
                ",".join(fields),
            )
            return DraftOutcome(
                state="draft_failed",
                operation=item.operation,
                code="draft_invalid",
                message=f"Черновик не прошёл проверку полей: {', '.join(fields)}. Исправьте их и подтвердите снова.",
                document_id=item.document_id,
            )
        return DraftOutcome(
            state="draft_created",
            proposal_id=detail.id,
            document_id=detail.document_id,
            operation=item.operation,
            message=(
                f"Связи с документами без ID ({missing}) не добавлены: их черновики не созданы в этом подтверждении "
                "— добавьте связь в черновике."
            )
            if missing
            else None,
        )

    @staticmethod
    def _creation_order(
        planned: list[PlannedItem], sem: BatchSemantics, rows: dict[str, Any]
    ) -> list[PlannedItem]:
        """Targets before the files that link to them (a selected link to a file of the batch without its own ID needs
        the ID its draft gets). A cycle keeps the plan's order; its last link is reported, never invented."""
        ids = {p.item_id for p in planned}
        needs: dict[str, set[str]] = {p.item_id: set() for p in planned}
        for p in planned:
            item_sem = sem.items.get(p.item_id)
            if item_sem is None:
                continue
            chosen = set(OnboardingService._decisions(rows[p.item_id]).selected_doc_relations or [])
            for rel in item_sem.profile.doc_relations:
                if rel.rel_id in chosen and rel.target_item_id in ids and not rel.target_document_id:
                    needs[p.item_id].add(str(rel.target_item_id))
        order: list[PlannedItem] = []
        placed: set[str] = set()
        pending = list(planned)
        while pending:
            ready = [p for p in pending if needs[p.item_id] <= placed]
            if not ready:  # a cycle: the next of the plan goes first
                ready = [pending[0]]
            for p in ready:
                order.append(p)
                placed.add(p.item_id)
            pending = [p for p in pending if p.item_id not in placed]
        return order

    @staticmethod
    def _entity_declarations(
        item_sem: Any, sem: BatchSemantics | None, d: ItemDecisions
    ) -> list[dict[str, Any]]:
        """The NEW entities of the batch the person selected for this file, declared under their batch key (the
        canonical name after accepted merges, its aliases as the documents name them)."""
        if item_sem is None or sem is None:
            return []
        chosen = set(d.selected_entities or [])
        out: list[dict[str, Any]] = []
        for e in item_sem.profile.entities:
            if e.entity_id not in chosen or not e.selectable or not e.key:
                continue
            group = sem.groups.get(e.entity_id)
            name = group.name if group is not None else e.name
            aliases = [x for x in (group.aliases if group is not None else e.aliases) if 0 < len(x) <= 100][
                :10
            ]
            out.append(
                {
                    "key": e.key,
                    "kind": e.kind,
                    "name": name[:200],
                    **({"aliases": aliases} if aliases else {}),
                }
            )
        return out

    @staticmethod
    def _doc_links(
        item_sem: Any, d: ItemDecisions, created: dict[str, str]
    ) -> tuple[dict[str, list[str]], list[str], int]:
        """(typed `relations`, `references` → related_ids, links left out for lack of a target ID)."""
        typed: dict[str, list[str]] = {}
        references: list[str] = []
        missing = 0
        if item_sem is None:
            return typed, references, missing
        chosen = set(d.selected_doc_relations or [])
        for rel in item_sem.profile.doc_relations:
            if rel.rel_id not in chosen or not rel.selectable:
                continue
            target = rel.target_document_id or created.get(rel.target_item_id or "")
            if not target:
                missing += 1
            elif rel.predicate == "references":
                references.append(target)
            else:
                typed.setdefault(rel.predicate, [])
                if target not in typed[rel.predicate]:
                    typed[rel.predicate].append(target)
        return typed, references, missing

    # --- batch approval (docs/KNOWLEDGE_ONBOARDING.md «Пакетное согласование») -------------------------------
    async def set_mode(self, user: UserContext, batch_id: str, patch: ModePatch) -> BatchOut:
        """«Готовая документация» on / off for a loaded batch: no re-analysis, nothing re-run. It applies to the drafts
        created after it (a created draft keeps its status: change it in the draft)."""
        async with self._lock(batch_id):
            row = self._open_batch(user, batch_id)
            if row["revision"] != patch.expected_revision:
                raise ApiError(
                    409,
                    "stale_revision",
                    "Пакет изменился: обновите страницу.",
                    {"current_revision": row["revision"]},
                )
            if bool(row["source_ready"]) != patch.source_ready and not self._store.set_source_ready(
                batch_id, patch.source_ready, patch.expected_revision
            ):
                raise ApiError(409, "stale_revision", "Пакет изменился: обновите страницу.")
        logger.info("onboarding batch=%s source_ready=%s", batch_id, patch.source_ready)
        return await self.get_batch(user, batch_id)

    async def bulk_importance(
        self, user: UserContext, batch_id: str, req: BulkImportanceRequest
    ) -> BulkImportanceResult:
        """The PERSON's level for many files in one operation — never a model's or a rule's: the type and the tags
        only narrow the scope. The dry run (default) previews; the apply re-plans under the batch lock, needs the dry
        run's fingerprint and changes every file in ONE transaction (compare-and-set per file): all or none. A level
        already chosen (by the person or in the file) is kept unless `overwrite`. A file withheld by PRE-05 is skipped."""
        snapshot = await self._knowledge.snapshot(user)  # PRE-05: the files as the reader may see them now
        async with self._lock(batch_id):
            row = self._open_batch(user, batch_id)
            rows = self._store.items(batch_id)
            by_id = {r["id"]: r for r in rows}
            unknown = [i for i in [*(req.scope.item_ids or []), *req.exclude_item_ids] if i not in by_id]
            if unknown:
                raise ApiError(
                    422, "item_unknown", "В выборе есть файлы не из этого пакета.", {"item_ids": unknown[:20]}
                )
            chosen = set(req.scope.item_ids) if req.scope.item_ids is not None else None
            excluded = set(req.exclude_item_ids)
            types = set(req.scope.types)
            tags = {t.casefold() for t in req.scope.tags}
            summaries = {r["id"]: self._summary(r, snapshot) for r in rows}
            result = BulkImportanceResult(dry_run=req.dry_run, level=req.level, fingerprint="")
            parts = [f"{req.level}:{int(req.overwrite)}:{','.join(sorted(excluded))}"]
            changes: list[tuple[str, int, str]] = []
            for r in rows:
                summary = summaries[r["id"]]
                if chosen is not None and r["id"] not in chosen:
                    continue
                if types and (summary.doc_type or "") not in types:
                    continue
                if tags and not tags & {t.casefold() for t in summary.tags}:
                    continue
                previous = summary.importance
                if req.scope.only_unset and previous is not None:
                    continue
                result.matched += 1
                parts.append(f"{r['id']}:{r['revision']}")
                a = json.loads(r["analysis_json"])
                d = self._decisions(r)
                change = ImportanceChange(
                    item_id=r["id"],
                    path=r["path"],
                    title=summary.title,
                    doc_type=summary.doc_type,
                    previous=previous,
                    level=req.level,
                    action="set",
                )
                if r["id"] in excluded:
                    change.action, change.reason = "excluded", "исключён вами из этой операции"
                elif summary.outcome is not None and summary.outcome.state == "draft_created":
                    change.action, change.reason = (
                        "skipped",
                        "черновик уже создан: важность меняйте в черновике",
                    )
                elif summary.proposed_operation == "skip" or r["parse_status"] not in ("parsed", "conflict"):
                    change.action, change.reason = (
                        "skipped",
                        "файл не импортируется (исключён, дубликат или не разобран)",
                    )
                elif summary.proposed_operation == "update":
                    change.action, change.reason = (
                        "skipped",
                        "изменение существующего документа создаётся из файла как есть: важность — в черновике",
                    )
                elif previous == req.level and not self._importance_unresolved(a, d):
                    change.action = "unchanged"
                elif previous is not None and not req.overwrite:
                    change.action, change.reason = (
                        "kept",
                        f"уровень уже назначен ({previous.upper()}): перезапись — только с явным подтверждением",
                    )
                else:
                    change.action = "overwrite" if previous is not None else "set"
                    d.fields[IMPORTANCE_KEY] = req.level
                    changes.append((r["id"], r["revision"], d.model_dump_json()))
                result.items.append(change)
            result.fingerprint = hashlib.sha256("|".join(parts).encode()).hexdigest()
            for change in result.items:
                result.changes += int(change.action in ("set", "overwrite"))
                result.overwrites += int(change.action == "overwrite")
                result.kept += int(change.action == "kept")
                result.unchanged += int(change.action == "unchanged")
                result.skipped += int(change.action == "skipped")
                result.excluded += int(change.action == "excluded")
            result.distribution_before = self._distribution(list(summaries.values()))
            after = {
                c.item_id: summaries[c.item_id].model_copy(update={"importance": c.level})
                for c in result.items
                if c.action in ("set", "overwrite")
            }
            result.distribution_after = self._distribution([after.get(k, v) for k, v in summaries.items()])
            result.revision = row["revision"]
            if not req.dry_run:
                if req.fingerprint != result.fingerprint:
                    raise ApiError(
                        409,
                        "fingerprint_mismatch",
                        "Файлы изменились после предпросмотра: проверьте выбор и уровни заново.",
                    )
                if changes:
                    if not self._store.update_items(batch_id, changes):
                        raise ApiError(409, "stale_revision", "Файлы изменились: обновите страницу.")
                    self._store.set_batch(batch_id, state="review", bump=False)
                current = self._store.batch(batch_id)
                result.revision = int(current["revision"]) if current is not None else row["revision"]
                logger.info(
                    "onboarding bulk importance batch=%s level=%s changed=%d kept=%d",
                    batch_id,
                    req.level,
                    result.changes,
                    result.kept,
                )
            return result

    async def make_proposal_batch(self, user: UserContext, batch_id: str) -> str:
        """The drafts this import created join ONE proposal batch (batch approval, ONE MR). A draft already sent, decided
        or in another batch stays where it is; the drafts stay ordinary drafts (each can still leave the batch)."""
        if self.attach_drafts is None:
            raise ApiError(503, "batch_approval_unavailable", "Пакетное согласование недоступно.")
        async with self._lock(batch_id):
            self._batch_row(user, batch_id)
            ids = []
            for r in self._store.items(batch_id):
                outcome = json.loads(r["outcome_json"]) if r["outcome_json"] else {}
                if outcome.get("state") == "draft_created" and outcome.get("proposal_id"):
                    ids.append(str(outcome["proposal_id"]))
            if not ids:
                raise ApiError(
                    409, "no_drafts", "Черновики по этому пакету ещё не созданы: сначала «Создать черновики»."
                )
            proposal_batch_id = await self.attach_drafts(user, batch_id, ids)
        if proposal_batch_id is None:
            raise ApiError(
                409,
                "no_batchable_drafts",
                "Черновики этого импорта уже отправлены на ревью по одному или входят в другой пакет.",
            )
        return proposal_batch_id

    async def import_notes(self, user: UserContext, batch_id: str) -> dict[str, list[BatchIssue]]:
        """The import's own non-blocking notes per DRAFT (proposal id → warnings) for a proposal batch's check. Only
        the batch's own author sees them (the analysis is theirs); a closed batch has no profiles left — no notes."""
        row = self._store.batch(batch_id) if len(batch_id) == 32 else None
        if row is None or row["actor"] != user.user_id:
            return {}
        rows = self._store.items(batch_id)
        sem = await self.semantics(user, batch_id, rows)
        out: dict[str, list[BatchIssue]] = {}
        for r in rows:
            outcome = json.loads(r["outcome_json"]) if r["outcome_json"] else {}
            if outcome.get("state") != "draft_created" or not outcome.get("proposal_id"):
                continue
            notes = self._notes(r, sem)
            if notes:
                out[str(outcome["proposal_id"])] = [
                    BatchIssue(severity="warning", code=n.code, message=n.message) for n in notes
                ]
        return out

    # --- model suggestions (bounded, optional) ------------------------------------------------------------
    async def suggest(self, user: UserContext, batch_id: str, item_ids: list[str]) -> SuggestResult:
        """Model suggestions for up to 10 files. Without a model: `unavailable`, the deterministic analysis stays.
        Serialized with confirm and edits on the batch lock (the per-batch budget is counted inside it)."""
        async with self._lock(batch_id):
            return await self._suggest(user, batch_id, item_ids)

    def is_closed(self, batch_id: str) -> bool:
        row = self._store.batch(batch_id)
        return row is None or row["state"] in CLOSED

    async def _suggest(self, user: UserContext, batch_id: str, item_ids: list[str]) -> SuggestResult:
        self._open_batch(user, batch_id)
        rows = {r["id"]: r for r in self._store.items(batch_id)}
        unknown = [i for i in item_ids if i not in rows]
        if unknown:
            raise ApiError(
                422, "item_unknown", "В выборе есть файлы не из этого пакета.", {"item_ids": unknown}
            )
        item_ids = list(dict.fromkeys(item_ids))  # a file listed twice is sent once
        states: dict[str, str] = {}
        note = None
        if not self.ai_available:
            note = "AI_UNAVAILABLE: языковая модель не подключена — предложения только по правилам."
            for item_id in item_ids:
                states[item_id] = "unavailable"
            outcome = SuggestOutcome(not_sent=len(item_ids))
        else:
            states, note, outcome = await self.suggester.run(
                self, user, batch_id, [rows[i] for i in item_ids]
            )
        # a batch cancelled while the model answered stays cancelled (never back to «review»)
        revision = self._store.set_batch(batch_id, state=None if self.is_closed(batch_id) else "review")
        return SuggestResult(
            batch_id=batch_id,
            revision=revision,
            states=states,
            note=note,
            outcome=outcome,
            usage=ai_usage(self._store.items(batch_id), self.ai_items),
        )

    # --- retry of parsing (DEF-15) ----------------------------------------------------------------------------
    async def reparse(
        self, user: UserContext, batch_id: str, item_ids: list[str], expected_revisions: dict[str, int]
    ) -> BatchOut:
        """Parses failed files again from the bytes staging kept. Under the batch lock (no edit / confirm / model
        call in between), idempotent (a file no longer failed is skipped; one failing again the same way is left as
        it was), never a draft. A stale revision is 409; a file whose bytes were never kept is 422."""
        async with self._lock(batch_id):
            self._open_batch(user, batch_id)
            rows = {r["id"]: r for r in self._store.items(batch_id)}
            unknown = [i for i in item_ids if i not in rows]
            if unknown:
                raise ApiError(
                    422, "item_unknown", "В выборе есть файлы не из этого пакета.", {"item_ids": unknown}
                )
            todo = []
            for item_id in dict.fromkeys(item_ids):
                row = rows[item_id]
                if row["parse_status"] not in ("invalid", "unsupported"):
                    continue  # parsed already (e.g. by an earlier try of this very request): nothing to do
                if expected_revisions.get(item_id) != row["revision"]:
                    raise ApiError(
                        409,
                        "stale_revision",
                        "Файл уже изменили: обновите страницу.",
                        {"item_id": item_id, "current_revision": row["revision"]},
                    )
                if not row["has_raw"]:
                    raise ApiError(
                        422,
                        "item_not_retryable",
                        "Повторить разбор этого файла нельзя: он отклонён при загрузке или ошибка не исправится "
                        "повтором (см. диагностику). Исправьте файл и загрузите его заново.",
                        {"item_id": item_id},
                    )
                todo.append(row)
            if todo:
                async with self.pool.slot():
                    await self._reparse(user, batch_id, todo, list(rows.values()))
            return await self.get_batch(user, batch_id)

    async def _reparse(self, user: UserContext, batch_id: str, todo: list[Any], rows: list[Any]) -> None:
        snapshot = await self._knowledge.snapshot(user)
        taken = {d.id for d in snapshot.documents.values()} | self._proposals._store.open_create_ids()
        analyzer = Analyzer.pinned(self._metadata, snapshot, taken, self.pool)
        fresh: list[tuple[Any, ItemAnalysis, bytes]] = []
        for row in todo:
            data = self._store.raw(batch_id, row["id"])
            if data is None:  # dropped meanwhile (the batch was closed): nothing to parse
                continue
            item = await analyze_file(
                user, IncomingFile(path=row["path"], data=data), row["ord"], analyzer, self._parse_limits
            )
            item.item_id = row["id"]
            fresh.append((row, item, data))
        graph = await self.entity_graph.graph(user) if self.entity_graph is not None else None
        ids = {row["id"] for row, _, _ in fresh}

        def resolve_and_store(abandoned: threading.Event) -> list[str]:
            # the rest of the batch as it stood before resolution; the re-parsed files come last, so an identical
            # or same-id file already in the batch keeps its place and the re-parsed one is the duplicate
            items = [restore_item(r) for r in rows if r["id"] not in ids] + [i for _, i, _ in fresh]
            resolve_batch(
                items, snapshot, self._proposals._store.open_create_ids(), self._open_draft_bodies(user)
            )
            self._relation_hypotheses(items, graph, snapshot)
            refused: list[str] = []
            for row, item, data in fresh:
                old = json.loads(row["analysis_json"])
                if item.parsed.status in ("invalid", "unsupported") and failure_codes(
                    item.analysis
                ) == failure_codes(old):
                    continue  # failing the same way again: left as it was (a repeated request changes nothing)
                check(abandoned)
                fields = {
                    "parse_status": item.parsed.status,
                    "media_type": item.parsed.media_type,
                    "parser": item.parsed.parser,
                    "analysis_json": json.dumps(stored_analysis(item), ensure_ascii=False, default=str),
                    "content": item.content,
                    "decisions_json": json.dumps(item.decisions, ensure_ascii=False),
                    "ai_json": json.dumps({"state": "none"}),
                    "raw": data if retryable(item) else None,
                }
                if not self._store.replace_item(batch_id, row["id"], row["revision"], fields):
                    refused.append(row["id"])
            return refused

        refused = await self.pool.run(resolve_and_store)
        if refused:
            if self.is_closed(batch_id):
                raise ApiError(409, "batch_closed", "Пакет отменён или истёк: повтор разбора не сохранён.")
            raise ApiError(
                409, "stale_revision", "Файл уже изменили: обновите страницу.", {"item_ids": refused}
            )
        logger.info("onboarding reparse batch=%s files=%d", batch_id, len(fresh))

    # --- cancel ----------------------------------------------------------------------------------------------
    async def cancel(self, user: UserContext, batch_id: str) -> BatchOut:
        """Closes the batch at once (one transaction: state + dropped staged text). It does not wait for a running
        confirm or model call: they see the closed batch before their next file and stop (DEF-03)."""
        self._open_batch(user, batch_id)
        self._store.close_batch(batch_id, "rejected")
        self.runner.batch_closed(batch_id)  # a running AI analysis stops before its next call
        logger.info("onboarding batch cancelled id=%s running=%s", batch_id, self._lock(batch_id).locked())
        return await self.get_batch(user, batch_id)

    # --- semantic import (docs/KNOWLEDGE_ONBOARDING.md «Семантический импорт») ---------------------------------------
    async def semantics(
        self, user: UserContext, batch_id: str, rows: list[Any] | None = None
    ) -> BatchSemantics:
        """The batch as a proposed knowledge structure, from the verified profiles, resolved against the READER's
        verified entity graph and snapshot (nothing else is read; nothing is written)."""
        graph = await self.entity_graph.graph(user) if self.entity_graph is not None else None
        snapshot = await self._knowledge.snapshot(user)
        rows = rows if rows is not None else self._store.items(batch_id)
        # PRE-05: a file withheld from the reader contributes nothing (no profile, entity, relation or tag)
        rows = [r for r in rows if not hides_a_reference(json.loads(r["analysis_json"]), snapshot)]
        fingerprints = self.runner.fingerprints(rows)
        run = self._store.run(batch_id)
        review = merged_review(
            json.loads(run["review_json"] or "{}") if run is not None else {}, fingerprints
        )
        decisions = json.loads(run["decisions_json"] or "{}") if run is not None else {}
        outcomes: dict[str, str] = {}
        for r in rows:
            outcome = json.loads(r["outcome_json"]) if r["outcome_json"] else {}
            if outcome.get("state") == "draft_created" and outcome.get("document_id"):
                outcomes[r["id"]] = str(outcome["document_id"])
        documents = list(snapshot.documents.values())
        return build_semantics(
            rows,
            registry=Registry.from_graph(graph) if graph is not None else Registry(),
            snapshot_docs=documents,
            vocabulary={t for doc in documents for t in doc.tags},
            review=review,
            merge_decisions=decisions.get("merges") or {},
            fingerprints=fingerprints,
            outcomes=outcomes,
        )

    def run_state(self, user: UserContext, batch_id: str) -> AiRunOut:
        return self.runner.state(user, batch_id)

    async def run_action(self, user: UserContext, batch_id: str, req: AiRunRequest) -> AiRunOut:
        return await self.runner.act(user, batch_id, req.action, req.item_ids)

    async def semantic_view(self, user: UserContext, batch_id: str) -> SemanticView:
        row = self._batch_row(user, batch_id)
        snapshot = await self._knowledge.snapshot(user)
        rows = [
            r
            for r in self._store.items(batch_id)
            if not hides_a_reference(json.loads(r["analysis_json"]), snapshot)
        ]  # PRE-05: the counts of what the reader may see now
        sem = await self.semantics(user, batch_id, rows)
        run = self.runner.out(batch_id)
        relations = [
            BatchRelation.model_validate({**rel, "item_id": item_id, "path": sem.item_paths[item_id]})
            for item_id, item in sem.items.items()
            for rel in item.relations
        ]
        doc_relations = [
            BatchDocRelation.model_validate(
                {**rel.model_dump(), "item_id": item_id, "path": sem.item_paths[item_id]}
            )
            for item_id, item in sem.items.items()
            for rel in item.profile.doc_relations
        ]
        types: Counter[str] = Counter()
        for r in rows:
            if r["parse_status"] not in ("parsed", "conflict") or self._decisions(r).excluded:
                continue
            item_sem = sem.items.get(r["id"])
            kind = (
                item_sem.effective_type
                if item_sem is not None
                else self._decisions(r).fields.get("type", json.loads(r["analysis_json"]).get("doc_type"))
            )
            types[str(kind or "не определён")] += 1
        disputed = sum(
            1 for c in sem.conflicts if c.kind in ("negation", "contradiction", "same_name_other_kind")
        )
        return SemanticView(
            batch_id=batch_id,
            revision=row["revision"],
            run=run,
            summary=SemanticSummary(
                documents=len(rows),
                parsed=sum(1 for r in rows if r["parse_status"] in ("parsed", "conflict")),
                duplicates=sum(1 for r in rows if r["parse_status"] == "duplicate"),
                errors=sum(1 for r in rows if r["parse_status"] in ("invalid", "unsupported")),
                ai_done=run.done,
                ai_failed=run.failed,
                ai_pending=run.pending,
                types=dict(types),
                tags=len(sem.tags),
                entities=len(sem.groups),
                relations=len(relations),
                doc_relations=len(doc_relations),
                disputed=disputed,
            ),
            entities=sem.entities(),
            merges=sem.merges,
            relations=relations,
            doc_relations=doc_relations,
            conflicts=sem.conflicts,
            tags=sem.tags,
        )

    async def preview_graph(self, user: UserContext, batch_id: str, layer: str = "entities") -> PreviewGraph:
        """The PRELIMINARY graph of the batch (`entities` or `documents` — two graphs, never mixed)."""
        self._batch_row(user, batch_id)
        nodes, edges = preview_graph(await self.semantics(user, batch_id), layer)
        return PreviewGraph(note=GRAPH_NOTE, nodes=nodes, edges=edges)

    async def merge_decision(
        self, user: UserContext, batch_id: str, merge_id: str, req: MergeDecisionRequest
    ) -> SemanticView:
        """The person's answer to «is this one entity?». Accepted, the two candidates become one (the batch keeps
        the canonical name, the other as an alias); nothing of the graph changes."""
        async with self._lock(batch_id):
            row = self._open_batch(user, batch_id)
            if row["revision"] != req.expected_revision:
                raise ApiError(
                    409,
                    "stale_revision",
                    "Пакет изменился: обновите страницу.",
                    {"current_revision": row["revision"]},
                )
            sem = await self.semantics(user, batch_id)
            merge = next((m for m in sem.merges if m.merge_id == merge_id), None)
            if merge is None:
                raise ApiError(404, "merge_not_found", "Такого предложения объединить сущности нет.")
            existing = {
                sem.groups[sem.alias_of[g]].existing_id
                for g in merge.entity_ids
                if sem.alias_of.get(g) in sem.groups and sem.groups[sem.alias_of[g]].existing_id
            }
            if req.decision == "accepted" and len(existing) > 1:
                raise ApiError(
                    422,
                    "merge_existing_entities",
                    "Обе сущности уже есть в графе базы: объединить их можно только изменением документов, не при "
                    "импорте.",
                )
            run = self._store.run(batch_id)
            decisions = json.loads(run["decisions_json"] or "{}") if run is not None else {}
            decisions.setdefault("merges", {})[merge_id] = req.decision
            self._store.put_run(batch_id, user.user_id, decisions_json=json.dumps(decisions))
            self._store.set_batch(batch_id, state="review")
        return await self.semantic_view(user, batch_id)

    async def accept(self, user: UserContext, batch_id: str, req: AcceptRequest) -> AcceptResult:
        """Bulk acceptance of the model's suggestions for the chosen files. `dry_run` (the default) shows what WOULD
        change and what is skipped and why; nothing disputed, planned, denied, stale or set by the file's author is
        ever accepted in bulk. Applied, each file's decisions change under its own revision (compare-and-set)."""
        async with self._lock(batch_id):
            self._open_batch(user, batch_id)
            rows = {r["id"]: r for r in self._store.items(batch_id)}
            unknown = [i for i in req.item_ids if i not in rows]
            if unknown:
                raise ApiError(
                    422, "item_unknown", "В выборе есть файлы не из этого пакета.", {"item_ids": unknown}
                )
            sem = await self.semantics(user, batch_id, list(rows.values()))
            result = AcceptResult(dry_run=req.dry_run)
            for item_id in dict.fromkeys(req.item_ids):
                row = rows[item_id]
                item, decided = self._accept_one(row, sem, set(req.parts))
                if not req.dry_run and decided is not None and item.changes:
                    expected = (req.expected_revisions or {}).get(item_id, row["revision"])
                    if self._store.update_item(
                        batch_id, item_id, expected, decisions_json=decided.model_dump_json()
                    ):
                        item.revision = expected + 1
                    else:
                        item.refused = "Файл уже изменили в другой вкладке: обновите страницу."
                        item.changes = []
                result.items.append(item)
            result.changes = sum(len(i.changes) for i in result.items)
            result.skipped = sum(len(i.skipped) for i in result.items)
            result.refused = sum(1 for i in result.items if i.refused)
            if not req.dry_run and result.changes:
                self._store.set_batch(batch_id, state="review", bump=False)
            return result

    def _accept_one(
        self, row: Any, sem: BatchSemantics, parts: set[str]
    ) -> tuple[AcceptItem, ItemDecisions | None]:
        a = json.loads(row["analysis_json"])
        d = self._decisions(row)
        item = AcceptItem(item_id=row["id"], path=row["path"], revision=row["revision"])
        outcome = json.loads(row["outcome_json"]) if row["outcome_json"] else {}
        if outcome.get("state") == "draft_created":
            item.refused = "Черновик по файлу уже создан: правьте сам черновик."
            return item, None
        if row["parse_status"] not in ("parsed", "conflict") or d.excluded:
            item.refused = "Файл не импортируется (исключён, дубликат или не разобран)."
            return item, None
        item_sem = sem.items.get(row["id"])
        if item_sem is None:
            item.refused = "У файла нет смыслового профиля: запустите AI-анализ."
            return item, None
        if item_sem.profile.stale:
            item.refused = "Профиль устарел (изменился файл или настройки анализа): запустите анализ снова."
            return item, None
        new = d.model_copy(deep=True)
        update = (d.operation or a.get("operation")) == "update"
        ai = json.loads(row["ai_json"] or "{}")
        model = {s["field"]: s for s in ai.get("suggestions") or [] if s.get("origin") == "model"}
        from_file = {
            f["field"]: f["value"]
            for f in a.get("fields") or []
            if f.get("origin") in FILE_ORIGINS and f.get("value") not in (None, "", [])
        }

        def skip(part: str, name: str, reason: str) -> None:
            item.skipped.append(AcceptSkip(part=part, name=name, reason=reason))

        def field_change(name: str, value: Any) -> None:
            label = FIELD_LABELS.get(name, name)
            if update:
                return skip(
                    "fields" if name != "tags" else "tags",
                    label,
                    "изменение существующего документа: поля правьте в черновике",
                )
            if name in d.fields:
                if d.fields[name] != value:
                    skip("fields" if name != "tags" else "tags", label, "значение уже выбрано вами")
                return None
            if name in from_file:
                if from_file[name] != value:
                    skip(
                        "fields" if name != "tags" else "tags",
                        label,
                        "значение указано в самом файле — не перезаписывается",
                    )
                return None
            previous = self._value(a, d, name)
            if previous == value:
                return None
            new.fields[name] = value
            item.changes.append(
                AcceptChange(
                    part="fields" if name != "tags" else "tags",
                    name=name,
                    label=label,
                    value=value,
                    previous=previous,
                )
            )
            return None

        if "fields" in parts:
            for name in ("type", "template_id", "title", "summary", "owner"):
                if name in model:
                    field_change(name, model[name]["value"])
            template = new.fields.get("template_id", self._value(a, new, "template_id"))
            kind = new.fields.get("type", self._value(a, new, "type"))
            tpl = self.registry.get(str(template)) if template else None
            if tpl is not None and kind and tpl.doc_type.value != kind and "template_id" in new.fields:
                new.fields.pop("template_id")  # never a template of another type
                item.changes = [c for c in item.changes if c.name != "template_id"]
                skip(
                    "fields", FIELD_LABELS["template_id"], "шаблон другого типа, чем выбранный тип документа"
                )
        if "tags" in parts and item_sem.tags:
            base = list(from_file.get("tags") or [])
            field_change("tags", list(dict.fromkeys([*base, *item_sem.tags]))[:30])
        if "entities" in parts:
            chosen = list(new.selected_entities or [])
            for e in item_sem.profile.entities:
                if e.entity_id in chosen:
                    continue
                if not e.selectable:
                    skip("entities", e.name, e.unresolved_reason or "сущность нельзя объявить")
                    continue
                chosen.append(e.entity_id)
                item.changes.append(
                    AcceptChange(
                        part="entities", name=e.entity_id, label=f"{e.name} ({e.kind_label})", value=e.key
                    )
                )
            new.selected_entities = chosen
        if "relations" in parts:
            chosen = list(new.selected_relations or [])
            for rel in item_sem.relations:
                name = f"{rel['subject']['label']} {rel['predicate_label']} {rel['object']['label']}"
                if rel["relation_id"] in chosen:
                    continue
                if not rel["selectable"]:
                    skip("relations", name, rel["unresolved_reason"] or "связь нельзя принять")
                elif contested(rel):
                    sources = ", ".join(sorted({str(c.get("path")) for c in rel["conflicts"]}))
                    skip("relations", name, f"оспорена ({sources}): примите вручную, указав причину")
                elif rel.get("review_verdict") in ("reject", "unclear"):
                    skip("relations", name, "сверка пакета не подтвердила связь: проверьте вручную")
                else:
                    chosen.append(rel["relation_id"])
                    item.changes.append(AcceptChange(part="relations", name=rel["relation_id"], label=name))
            new.selected_relations = chosen
        if "doc_relations" in parts:
            chosen = list(new.selected_doc_relations or [])
            for link in item_sem.profile.doc_relations:
                name = f"{link.predicate_label} {link.target_label}"
                if link.rel_id in chosen:
                    continue
                if update:
                    skip(
                        "doc_relations", name, "изменение существующего документа: связи правьте в черновике"
                    )
                elif not link.selectable:
                    skip("doc_relations", name, link.unresolved_reason or "связь не разрешена")
                else:
                    chosen.append(link.rel_id)
                    item.changes.append(AcceptChange(part="doc_relations", name=link.rel_id, label=name))
            new.selected_doc_relations = chosen
        return item, new
