"""M10 relationship discovery service (docs/RELATIONSHIP_DISCOVERY.md): bounded background runs over approved documents
the actor may read, a review queue with stale-source protection and an audit trail, and promotion ONLY through the
existing document governance (an UPDATE draft of the source document that declares the relation with its exact quote).

Status flow: pending_review → accepted_for_submission | rejected | needs_more_evidence (| stale when the source changed)
→ submitted (a draft exists) → materialized_verified (computed: the merged + synced document now declares it).
Every read is computed from the reader's snapshot: a candidate from a hidden document does not exist for that reader.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from app.adapters.ai.discovery_protocol import PROMPT_VERSION
from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.entities import (
    ENTITY_KEY_RE,
    PREDICATE_LABELS,
    EntityKind,
    EntityPredicate,
    entity_id,
    normalize_label,
    predicate_allows,
)
from app.domain.models import DocStatus, DocumentRecord, UserContext
from app.domain.proposals import DraftCreate, ProposalDetail
from app.errors import ApiError
from app.services import entity_declarations as decl
from app.services.dependencies import scan_documents
from app.services.entity_graph import EntityGraph, EntityGraphService
from app.services.relationship_discovery.conflicts import Claim as _Claim
from app.services.relationship_discovery.conflicts import firm_ref as _firm_ref
from app.services.relationship_discovery.conflicts import relation_conflicts
from app.services.relationship_discovery.extract import (
    Candidate,
    Endpoint,
    Registry,
    SourceText,
    _endpoint_for,
    _mentions,
    _named,
    _typed_keys,
    extract_model,
    extract_rules_async,
)
from app.services.relationship_discovery.extract import (
    _endpoint as _mention_endpoint,
)
from app.services.relationship_discovery.store import DiscoveryCandidateStore

logger = logging.getLogger("skh.relationship_discovery")
OPEN_STATES = ("pending_review", "needs_more_evidence", "accepted_for_submission", "stale", "draft_rejected")
# How a promotion draft can end without merge (DEF-45) → the proposal audit action that records it.
_DRAFT_OUTCOME_ACTIONS = {
    "rejected": "rejected",
    "merge_request_closed": "merge_request_closed",
    "conflict": "conflict_detected",
    "deleted": "draft_deleted",
}
REVIEW_ACTIONS = ("accept", "reject", "edit", "needs_more_evidence")
# PRE-05 (M14): a run is a derived result of the documents it read — its counts include them, its note names the ones
# that failed or were checked only partly. When ANY document the run is known to concern (its requested scope, the
# documents its note names, the sources of the candidates and negative evidence it stored) is no longer in the reader's
# snapshot (access revoked or deleted — not told apart), the run's counts and note are withheld; only what the reader
# created stays (id, mode, state, dates, the model used). Nothing is deleted: it reads in full when access returns.
RUN_WITHHELD_NOTE = (
    "Часть документов этого прогона больше недоступна вам: счётчики и примечание прогона скрыты."
)
RUN_COUNTS = (
    "documents_total",
    "documents_done",
    "candidates",
    "negatives",
    "unsupported",
    "suppressed",
    "already_verified",
    "superseded",
    "model_calls",
    "documents_model",
    "documents_rules_only",
    "documents_failed",
)


# The two notes of a run that list documents (by id, at most five, then «и ещё N»): written by `_run`, read back here.
NOTE_BOUNDED = "Проверены не полностью (предел объёма или времени)"
NOTE_FAILED = "Ошибка при обработке, связи не искались"
_NOTE_LISTS = re.compile(
    rf"(?:{re.escape(NOTE_BOUNDED)}|{re.escape(NOTE_FAILED)}): (.+?)(?: и ещё \d+)?\.(?=\s|$)"
)


def note_documents(note: str | None) -> set[str]:
    """The document ids a run's note names."""
    return {
        name.strip()
        for found in _NOTE_LISTS.finditer(note or "")
        for name in found.group(1).split(", ")
        if name
    }


def run_documents(run: dict[str, Any], sources: set[str]) -> set[str]:
    """The documents a stored run is known to concern (see RUN_WITHHELD_NOTE)."""
    try:
        scope = {str(d) for d in json.loads(run.get("scope_json") or "[]")}
    except ValueError:
        scope = set()
    return scope | note_documents(run.get("note")) | sources


def run_reads(docs: list[DocumentRecord], graph: EntityGraph, snapshot: KnowledgeSnapshot) -> set[str]:
    """Every document a run's extraction READS besides the ones it processes (M14.1 SEC-09): the declarations of every
    verified entity (the registry resolves — and its longest-match pattern shadows — mentions with all their names)
    and every document a processed text names (the registry skips a token that is a document id of the snapshot, so
    a hidden one would be read as a mention instead). Over-reading only withholds more."""
    ids = {d.casefold(): d for d in snapshot.documents}
    reads = {d.id for d in docs}
    reads.update(
        ref.document_id
        for ent in graph.entities.values()
        if ent.status == "verified"
        for ref in ent.provenance
    )
    for doc in docs:
        named, complete = scan_documents(
            doc.body, lambda token: ids.get(token.casefold()), limit=len(doc.body) + 1
        )
        reads.update(named if complete else ids.values())
    return reads


def run_hides_a_document(documents: set[str], snapshot: KnowledgeSnapshot) -> bool:
    return any(snapshot.get(d) is None for d in documents)


def _visible_run(run: dict[str, Any], sources: set[str], snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    # a whole-base run stored before M14.1 (SEC-09) has counts but no record of the documents it read: fail closed
    unknown_reads = (run.get("scope_json") or "[]") == "[]" and int(run.get("documents_total") or 0) > 0
    if not unknown_reads and not run_hides_a_document(run_documents(run, sources), snapshot):
        return {**run, "withheld": False}
    return {**run, **dict.fromkeys(RUN_COUNTS, 0), "note": RUN_WITHHELD_NOTE, "withheld": True}


@dataclass(frozen=True)
class DiscoveryLimits:
    max_documents: int = 200
    model_calls: int = 40
    model_calls_per_document: int = 3


def _endpoint(data: str) -> Endpoint:
    raw = json.loads(data)
    return Endpoint(
        raw["label"],
        raw.get("kind"),
        raw["resolution"],
        raw.get("entity_id"),
        tuple(raw.get("candidates") or ()),
        raw.get("proposed_key"),
    )


def _endpoint_dict(ep: Endpoint) -> dict[str, Any]:
    return {**asdict(ep), "candidates": list(ep.candidates)}


def _endpoint_json(ep: Endpoint) -> str:
    return json.dumps(_endpoint_dict(ep), ensure_ascii=False)


def _reader_endpoint(
    raw: dict[str, Any], graph: EntityGraph, unseen: Callable[[str], dict[str, Any]]
) -> dict[str, Any]:
    """The endpoint as THIS reader may see it (DEF-48). An end stored with an entity outside the reader's graph —
    resolved to it, or ambiguous between it and others — is named again by `unseen(label)`: the way the reader's OWN
    extraction names that label with the reader's registry. A key that names no entity of theirs is then a NEW entity
    with that key and the kind of its prefix / cue word / typed mention, a name no entity of theirs carries is a new
    name without a key, a name only one of their entities carries resolves to it. Nothing stored from the hidden
    declaration stays (id, kind, ambiguity candidate), so a hidden entity and one that exists nowhere give the same
    end — in every view, review, preview, fingerprint and submit."""
    listed = list(raw.get("candidates") or [])
    if (raw.get("entity_id") and raw["entity_id"] not in graph.entities) or any(
        c not in graph.entities for c in listed
    ):
        return unseen(str(raw.get("label") or ""))
    return {**raw, "candidates": listed}


def _reader_ref(ep: dict[str, Any]) -> str:
    """`Endpoint.ref` of a reader-scoped end: the visible entity id, else the normalized label."""
    return str(ep.get("entity_id") or f"label:{normalize_label(str(ep.get('label') or ''))}")


def _shown_endpoint(ep: dict[str, Any], graph: EntityGraph) -> dict[str, Any]:
    """A reader-scoped end plus what the page shows about it without N extra requests: the name and scope of a
    resolved entity and, for an ambiguous end, its candidate entities — all from the reader's graph."""
    ent = graph.entities.get(str(ep.get("entity_id"))) if ep.get("entity_id") else None
    choices = [graph.entities[c] for c in ep.get("candidates") or [] if c in graph.entities]
    return {
        **ep,
        "entity_name": ent.canonical_name if ent else None,
        "entity_scope": ent.scope if ent else None,
        "candidate_entities": [
            {"id": e.id, "name": e.canonical_name, "scope": e.scope, "kind": e.kind}
            for e in (choices if ep.get("resolution") == "ambiguous" else [])
        ],
    }


def _opaque(triple_key: str) -> str:
    return hashlib.sha256(triple_key.encode("utf-8")).hexdigest()[:20]


@dataclass
class _ReaderScope:
    """Everything one request computes candidate views from — ONLY what this reader may see: their snapshot and
    entity graph, candidates and current denials of their documents, and every endpoint / triple as filtered for them
    (DEF-48: a comparison or hash of stored, unfiltered endpoints would reveal a hidden entity)."""

    snapshot: KnowledgeSnapshot
    graph: EntityGraph
    rows: list[dict[str, Any]]
    negatives: list[dict[str, Any]]
    _ends: dict[str, tuple[dict[str, Any], dict[str, Any]]] = field(default_factory=dict)
    _support: dict[str, set[str]] | None = None
    _claims: dict[tuple[str, str, str], list[_Claim]] | None = None
    _constraints: dict[str, list[_Claim]] | None = None
    _registry: Registry | None = None
    _doc_kinds: dict[str, dict[str, str]] = field(default_factory=dict)

    def registry(self) -> Registry:
        """The registry this reader's own run would use (built only when an end names something they cannot see)."""
        if self._registry is None:
            self._registry = Registry.from_graph(
                self.graph, document_ids=[d.id for d in self.snapshot.documents.values()]
            )
        return self._registry

    def unseen(self, row: dict[str, Any], label: str) -> dict[str, Any]:
        """`label` of this row's quote as the reader's own run names it (DEF-48): the rules' mention scan with this
        reader's registry and the source document's typed keys; a label the rules do not name there (a model
        hypothesis) is named like the model path names it — the reader's registry, else a new entity whose kind and
        key come from the label (the model's own kind hint is not stored, see docs/RELATIONSHIP_DISCOVERY.md §7)."""
        doc_id = str(row["source_doc_id"])
        if doc_id not in self._doc_kinds:
            doc = self.snapshot.get(doc_id)
            self._doc_kinds[doc_id] = _typed_keys(doc.body, self.registry()) if doc else {}
        found = next(
            (
                m
                for m in _mentions(str(row["excerpt"]), 0, self.registry(), dict(self._doc_kinds[doc_id]))
                if m.label == label
            ),
            None,
        )
        return _endpoint_dict(
            _mention_endpoint(found) if found else _endpoint_for(label, None, self.registry())
        )

    def endpoints(self, row: dict[str, Any], key: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        key = key or str(row["id"])
        if key not in self._ends:

            def unseen(label: str) -> dict[str, Any]:
                return self.unseen(row, label)

            self._ends[key] = (
                _reader_endpoint(json.loads(row["subject_json"]), self.graph, unseen),
                _reader_endpoint(json.loads(row["object_json"]), self.graph, unseen),
            )
        return self._ends[key]

    def endpoint_objects(self, row: dict[str, Any]) -> tuple[Endpoint, Endpoint]:
        subject, obj = self.endpoints(row)
        return _endpoint(json.dumps(subject)), _endpoint(json.dumps(obj))

    def triple(self, row: dict[str, Any], key: str | None = None) -> str:
        subject, obj = self.endpoints(row, key)
        return f"{_reader_ref(subject)}|{row['predicate']}|{_reader_ref(obj)}"

    def negative_triple(self, negative: dict[str, Any]) -> str:
        return self.triple(negative, f"negative:{negative['id']}")

    def label(self, ep: dict[str, Any]) -> str:
        ent = self.graph.entities.get(str(ep.get("entity_id"))) if ep.get("entity_id") else None
        return ent.key if ent else str(ep.get("proposed_key") or ep.get("label") or "")

    def claims(self) -> dict[tuple[str, str, str], list[_Claim]]:
        """Every relation stated by a document of this reader, by (subject, predicate, object): live candidates of the
        current text (a rejected hypothesis states nothing) and the evidence of verified relations."""
        if self._claims is None:
            self._claims = {}
            for r in self.rows:
                doc = self.snapshot.get(r["source_doc_id"])
                if r["review_state"] == "rejected" or doc is None or doc.revision != r["source_revision"]:
                    continue
                subject, obj = self.endpoints(r)
                s, o = _firm_ref(subject), _firm_ref(obj)
                if s and o:
                    self._claims.setdefault((s, r["predicate"], o), []).append(
                        _Claim(
                            s,
                            r["predicate"],
                            o,
                            self.label(subject),
                            self.label(obj),
                            str(r["source_doc_id"]),
                            str(r["excerpt"]),
                            r["start_offset"],
                            r["end_offset"],
                        )
                    )
            for rel in self.graph.relations:
                if rel.status != "verified":
                    continue  # a draft declaration contradicts nothing (status is eligibility)
                s_key, o_key = self.graph.entities[rel.subject_id].key, self.graph.entities[rel.object_id].key
                for ev in rel.evidence:
                    self._claims.setdefault((rel.subject_id, rel.predicate, rel.object_id), []).append(
                        _Claim(
                            rel.subject_id,
                            rel.predicate,
                            rel.object_id,
                            s_key,
                            o_key,
                            ev.document_id,
                            ev.excerpt or f"{s_key} {rel.predicate} {o_key} (объявление {ev.field})",
                            ev.start_offset,
                            ev.end_offset,
                        )
                    )
            self._constraints = {}
            for (_, predicate, target), items in self._claims.items():
                if predicate == "applies_to":
                    self._constraints.setdefault(target, []).extend(items)
        return self._claims

    def constraints_on(self, target: str) -> list[_Claim]:
        self.claims()
        assert self._constraints is not None
        return self._constraints.get(target, [])

    def supporting(self, row: dict[str, Any]) -> int:
        """Documents of this reader proposing the same relation as they see it (rejected ones do not support)."""
        if self._support is None:
            self._support = {}
            for r in self.rows:
                if r["review_state"] != "rejected":
                    self._support.setdefault(self.triple(r), set()).add(str(r["source_doc_id"]))
        return len(self._support.get(self.triple(row), ()))


_HIDDEN_EVENT_KEYS = {"subject_json", "object_json", "triple_key"}


@dataclass(frozen=True)
class PromotionPlan:
    """One source document of a promotion: the content its draft gets, the candidates it declares, and the check and
    graph impact the preview shows for it."""

    document: DocumentRecord
    raw: str
    rows: list[dict[str, Any]]
    issues: list[dict[str, Any]]
    impact: dict[str, Any]


@dataclass(frozen=True)
class PromotionPreview:
    plans: list[PromotionPlan]
    fingerprint: str  # REQUIRED by the submit: the drafts are exactly what this preview showed (DEF-33)


def _triple_key(subject: Endpoint, predicate: str, obj: Endpoint) -> str:
    return f"{subject.ref}|{predicate}|{obj.ref}"


class RelationshipDiscoveryService:
    def __init__(
        self,
        store: DiscoveryCandidateStore,
        *,
        knowledge: Any,
        entity_graph: EntityGraphService,
        proposals: Any,
        provider: Any,
        limits: DiscoveryLimits | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self._knowledge = knowledge
        self._graph = entity_graph
        self._proposals = proposals
        self.provider = provider
        self.limits = limits or DiscoveryLimits()
        self._clock = clock
        self._run_lock = asyncio.Lock()
        self._submit_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def model_available(self) -> bool:
        return bool(getattr(self.provider, "supports_relationship_discovery", False))

    def status(self) -> dict[str, Any]:
        return {
            "model_available": self.model_available,
            "schema_version": self.store.schema_version(),
            "limits": asdict(self.limits),
            "note": None
            if self.model_available
            else "Языковая модель не подключена: связи ищутся только по правилам (явные формулировки в одном предложении).",
        }

    # --- runs ------------------------------------------------------------------------------------------------
    async def start_run(self, user: UserContext, document_ids: list[str] | None, mode: str) -> dict[str, Any]:
        if document_ids is not None and len(document_ids) > self.limits.max_documents:
            raise ApiError(
                422, "too_many_documents", f"Не больше {self.limits.max_documents} документов за прогон."
            )
        run_id = uuid.uuid4().hex
        self.store.create_run(
            run_id, actor=user.user_id, mode=mode, scope=document_ids or [], now=self._clock()
        )
        task = asyncio.create_task(self._execute(run_id, user, document_ids, mode))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        run = self.store.run(run_id)
        assert run is not None
        return run

    async def get_run(self, user: UserContext, run_id: str) -> dict[str, Any]:
        run = self.store.run(run_id)
        if run is None or run["actor"] != user.user_id:
            raise ApiError(404, "run_not_found", "Прогон не найден.")
        snapshot = await self._knowledge.snapshot(user)  # PRE-05
        return _visible_run(run, self.store.run_sources([run_id]).get(run_id, set()), snapshot)

    async def list_runs(self, user: UserContext) -> list[dict[str, Any]]:
        runs = self.store.runs_of(user.user_id)
        snapshot = await self._knowledge.snapshot(user)  # PRE-05
        sources = self.store.run_sources([r["id"] for r in runs])
        return [_visible_run(r, sources.get(r["id"], set()), snapshot) for r in runs]

    async def _execute(
        self, run_id: str, user: UserContext, document_ids: list[str] | None, mode: str
    ) -> None:
        async with self._run_lock:
            try:
                await self._run(run_id, user, document_ids, mode)
            except Exception:  # an unexpected failure is explicit, never a silent half-run
                logger.exception("relationship discovery run failed id=%s", run_id)
                self.store.set_run(
                    run_id,
                    state="failed",
                    finished_at=self._clock(),
                    note="Прогон завершился ошибкой: кандидаты уже обработанных документов сохранены, остальные не искались.",
                )

    async def _run(self, run_id: str, user: UserContext, document_ids: list[str] | None, mode: str) -> None:
        self.store.set_run(run_id, state="running", started_at=self._clock())
        snapshot = await self._knowledge.snapshot(user)
        graph = await self._graph.graph(user)
        registry = Registry.from_graph(graph, document_ids=[d.id for d in snapshot.documents.values()])
        notes: list[str] = []
        if document_ids:
            chosen = [snapshot.get(d) for d in dict.fromkeys(document_ids)]
            docs = [d for d in chosen if d is not None and d.status == DocStatus.approved]
            if len(docs) < len(chosen):
                notes.append("Пропущены недоступные или неутверждённые документы.")
        else:
            docs = sorted(
                (d for d in snapshot.documents.values() if d.status == DocStatus.approved), key=lambda d: d.id
            )
            if len(docs) > self.limits.max_documents:
                notes.append(f"Обработаны первые {self.limits.max_documents} документов (лимит прогона).")
        # SEC-09: the counts stand on every document this run READ (a whole-base run: every approved one decided what
        # was processed and counted); stored before any is processed, so a run that stops half-way is covered too
        self.store.set_run_scope(
            run_id, sorted(set(document_ids or [d.id for d in docs]) | run_reads(docs, graph, snapshot))
        )
        docs = docs[: self.limits.max_documents]
        use_model = mode in ("model", "auto") and self.model_available
        if mode == "model" and not self.model_available:
            notes.append("Языковая модель не подключена — связи найдены только по правилам.")
        provider_name = str(getattr(self.provider, "mode", None) or type(self.provider).__name__)
        model_name = getattr(self.provider, "model", None) or getattr(self.provider, "_model", None)
        model_error: str | None = None
        counts = {
            "candidates": 0,
            "negatives": 0,
            "unsupported": 0,
            "suppressed": 0,
            "already_verified": 0,
            "superseded": 0,
            "model_calls": 0,
            # DEF-31: every finished document is either read by the model or by the rules only; a failed one by neither
            "documents_model": 0,
            "documents_rules_only": 0,
            "documents_failed": 0,
        }
        self.store.set_run(run_id, documents_total=len(docs))
        bounded: list[str] = []  # documents whose extraction hit a bound (size, names per sentence, deadline)
        failed: list[str] = []  # documents whose extraction raised: named in the note, the run goes on
        budget_hit = False
        for done, doc in enumerate(docs, start=1):
            source = SourceText(doc.id, doc.revision, doc.status.value, doc.title, doc.body)
            try:
                found = await extract_rules_async(source, registry)  # bounded, off the event loop (DEF-32)
            except Exception:  # one broken document must not cost the others their search (DEF-31)
                logger.exception(
                    "relationship discovery extraction failed run=%s document=%s", run_id, doc.id
                )
                failed.append(doc.id)
                counts["documents_failed"] += 1
                self.store.set_run(run_id, documents_done=done, **counts)
                continue
            if found.limits_hit:
                bounded.append(doc.id)
            extra: list[Candidate] = []
            budget = self.limits.model_calls - counts["model_calls"]
            read_by_model = False
            if use_model and model_error is None and budget <= 0:
                budget_hit = True
            elif use_model and model_error is None:
                try:
                    model = await extract_model(
                        source,
                        registry,
                        self.provider,
                        provider_name=str(provider_name),
                        model_version=str(model_name) if model_name else None,
                        max_calls=min(budget, self.limits.model_calls_per_document),
                    )
                except (
                    Exception
                ) as exc:  # an adapter error that is not AIProviderError stops the MODEL, not the run (O5)
                    logger.warning(
                        "relationship discovery model failed run=%s document=%s error=%s",
                        run_id,
                        doc.id,
                        type(exc).__name__,
                    )
                    counts["model_calls"] += 1  # at least the call that failed
                    model_error = type(exc).__name__
                else:
                    counts["model_calls"] += model.model_calls
                    counts["unsupported"] += len(model.unsupported)
                    model_error = model.model_error
                    extra = model.candidates
                    read_by_model = model.model_error is None
            counts["documents_model" if read_by_model else "documents_rules_only"] += 1
            seen = {c.triple_key for c in found.candidates}
            for cand in [*found.candidates, *(c for c in extra if c.triple_key not in seen)]:
                outcome = self._store_candidate(run_id, cand, graph)
                if outcome in counts:  # "inserted": the same hypothesis is already stored — nothing to count
                    counts[outcome] += 1
            for neg in found.negatives:
                if self.store.insert_negative(
                    {
                        "run_id": run_id,
                        "source_doc_id": neg.source_doc_id,
                        "source_revision": neg.source_revision,
                        "triple_key": neg.triple_key,
                        "predicate": neg.predicate,
                        "subject_json": _endpoint_json(neg.subject),
                        "object_json": _endpoint_json(neg.object),
                        "excerpt": neg.excerpt,
                        "start_offset": neg.start_offset,
                        "end_offset": neg.end_offset,
                        "created_at": self._clock(),
                    }
                ):
                    counts["negatives"] += 1
            self.store.set_run(run_id, documents_done=done, **counts)
            await asyncio.sleep(0)
        if bounded:
            more = f" и ещё {len(bounded) - 5}" if len(bounded) > 5 else ""
            notes.append(f"{NOTE_BOUNDED}: {', '.join(bounded[:5])}{more}.")
        if failed:
            more = f" и ещё {len(failed) - 5}" if len(failed) > 5 else ""
            notes.append(f"{NOTE_FAILED}: {', '.join(failed[:5])}{more}.")
        if model_error:
            notes.append(f"Модель не ответила ({model_error}) — остальные связи найдены по правилам.")
        if use_model and counts["documents_rules_only"]:
            read = counts["documents_model"]
            finished = read + counts["documents_rules_only"]
            cause = (
                f": исчерпан лимит {self.limits.model_calls} вызовов модели за прогон,"
                if budget_hit and model_error is None
                else ","
            )
            notes.append(
                f"Модель проверила {read} из {finished} документов{cause} "
                f"остальные {counts['documents_rules_only']} — только по правилам."
            )
        # «rules only» is what happened, not what was asked: a model run in which the model read no document
        rules_only = mode == "model" and counts["documents_model"] == 0
        state = "completed_rules_only" if rules_only else "completed"
        if docs and len(failed) == len(docs):
            state = "failed"
        self.store.set_run(
            run_id,
            state=state,
            finished_at=self._clock(),
            model_provider=str(provider_name) if use_model else None,
            model_version=str(model_name) if use_model and model_name else None,
            prompt_version=PROMPT_VERSION if use_model else None,  # one source: the protocol module
            note=" ".join(notes) or None,
            **counts,
        )

    def _store_candidate(self, run_id: str, cand: Candidate, graph: EntityGraph) -> str:
        if self.store.suppressed(cand.source_doc_id, cand.triple_key):
            return "suppressed"
        if self.store.superseded(cand.source_doc_id, cand.source_revision, cand.triple_key):
            return "superseded"  # a person corrected this hypothesis of this very text (DEF-47)
        if cand.subject.entity_id and cand.object.entity_id:
            rel = graph.relation(cand.subject.entity_id, cand.predicate, cand.object.entity_id)
            if rel is not None and any(e.document_id == cand.source_doc_id for e in rel.evidence):
                return "already_verified"
        # the predecessor: the same hypothesis of an earlier revision, or the candidate a person corrected it into
        previous = self.store.latest_for(cand.source_doc_id, cand.triple_key) or self.store.superseded_by(
            cand.source_doc_id, cand.triple_key
        )
        inserted = self.store.insert_candidate(
            {
                "id": uuid.uuid4().hex,
                "run_id": run_id,
                "source_doc_id": cand.source_doc_id,
                "source_revision": cand.source_revision,
                "source_status": cand.source_status,
                "triple_key": cand.triple_key,
                "subject_json": _endpoint_json(cand.subject),
                "predicate": cand.predicate,
                "object_json": _endpoint_json(cand.object),
                "section": cand.section,
                "start_offset": cand.start_offset,
                "end_offset": cand.end_offset,
                "excerpt": cand.excerpt,
                "excerpt_hash": cand.excerpt_hash,
                "confidence": cand.confidence,
                "method": cand.method,
                "certainty": cand.certainty,
                "explanation": cand.explanation,
                "model_provider": cand.model_provider,
                "model_version": cand.model_version,
                "prompt_version": cand.prompt_version,
                "supersedes_candidate": previous["id"]
                if previous and previous["source_revision"] != cand.source_revision
                else None,
                "created_at": self._clock(),
            }
        )
        return "candidates" if inserted else "inserted"

    # --- views -----------------------------------------------------------------------------------------------
    async def _scope(self, user: UserContext) -> tuple[KnowledgeSnapshot, EntityGraph]:
        return await self._knowledge.snapshot(user), await self._graph.graph(user)

    def _state(self, row: dict[str, Any], scope: _ReaderScope) -> str:
        stored = str(row["review_state"])
        doc = scope.snapshot.get(row["source_doc_id"])
        if stored in ("pending_review", "needs_more_evidence", "accepted_for_submission") and (
            doc is None or doc.revision != row["source_revision"]
        ):
            return "stale"
        if stored == "submitted" and row["proposal_id"] and self._draft_outcome(row["proposal_id"]):
            # the draft ended without merge: said out loud, never a silent «accepted» again (DEF-45) — the person
            # decides anew (accept → a NEW draft, reject, …); a source changed since then needs a new search first
            return "stale" if doc is None or doc.revision != row["source_revision"] else "draft_rejected"
        if stored == "submitted":
            # the ends as THIS reader sees them: never a stored id of an entity they cannot read (DEF-48)
            s, o = scope.endpoint_objects(row)
            sid = s.entity_id or (entity_id(s.kind, s.proposed_key) if s.kind and s.proposed_key else None)
            oid = o.entity_id or (entity_id(o.kind, o.proposed_key) if o.kind and o.proposed_key else None)
            rel = scope.graph.relation(sid, row["predicate"], oid) if sid and oid else None
            if (
                rel is not None
                and rel.status == "verified"
                and any(e.document_id == row["source_doc_id"] for e in rel.evidence)
            ):
                return "materialized_verified"
        return stored

    def _draft_outcome(self, proposal_id: str) -> str | None:
        """How the promotion draft ended without merge — `rejected` (on review), `merge_request_closed` (in GitLab),
        `conflict` (its document changed) or `deleted` — or None while it is open or merged."""
        proposal = self._proposals._store.get(proposal_id)
        if proposal is None:
            return "deleted"
        status = str(proposal["status"])
        if status == "conflict":
            return "conflict"
        if status != "rejected":
            return None
        history = self._proposals._store.history(proposal_id)
        return (
            "merge_request_closed"
            if any(e["action"] == "merge_request_closed" for e in history)
            else "rejected"
        )

    def _reconcile_drafts(self, rows: list[dict[str, Any]]) -> None:
        """Write into the candidate's journal what happened to its promotion draft (DEF-45): once per (candidate,
        draft) — a unique index makes concurrent observers converge — with the actor, time and comment of the draft
        decision itself, whoever observes it first. The draft decision lives in the proposal workflow (local reject,
        MR closed in GitLab, conflict, deletion); this is its trace on the hypothesis."""
        pending = [r for r in rows if r["review_state"] == "submitted" and r["proposal_id"]]
        if not pending:
            return
        recorded = self.store.draft_outcomes()
        for row in pending:
            pid = str(row["proposal_id"])
            outcome = None if (row["id"], pid) in recorded else self._draft_outcome(pid)
            if outcome is None:
                continue
            decision = [
                e
                for e in self._proposals._store.history(pid)
                if e["action"] == _DRAFT_OUTCOME_ACTIONS[outcome]
            ]
            proposal = self._proposals._store.get(pid)
            comment = str(proposal["review_comment"] or "") if proposal is not None else ""
            at = self._clock()
            if decision:
                with contextlib.suppress(ValueError):  # an unreadable timestamp: the time of observation
                    at = datetime.fromisoformat(str(decision[-1]["at"])).timestamp()
            self.store.add_event(
                row["id"],
                actor=str(decision[-1]["actor"]) if decision else "system",
                action="draft_rejected",
                before_json=json.dumps({"review_state": "submitted", "proposal_id": pid}),
                after_json=json.dumps(
                    {"review_state": "draft_rejected", "draft_outcome": outcome, "proposal_id": pid}
                ),
                reason=comment[:500] or None,
                request_id=None,
                source_revision=row["source_revision"],
                created_at=at,
                proposal_id=pid,
            )

    def _conflicts(self, row: dict[str, Any], scope: _ReaderScope) -> list[dict[str, Any]]:
        """What may contradict the relation, as THIS reader sees it (`negation`, `opposite_direction` — accept needs a
        reason; `competing_constraint` — a warning): the one rule set shared with the bulk import (conflicts.py)."""
        subject, obj = scope.endpoints(row)
        return relation_conflicts(
            triple=scope.triple(row),
            subject=_firm_ref(subject),
            predicate=str(row["predicate"]),
            obj=_firm_ref(obj),
            own=frozenset({str(row["source_doc_id"])}),
            negatives=[(scope.negative_triple(n), n) for n in scope.negatives],
            claims=scope.claims(),
            constraints_on=scope.constraints_on,
        )

    def _view(self, row: dict[str, Any], scope: _ReaderScope) -> dict[str, Any]:
        snapshot, graph = scope.snapshot, scope.graph
        doc = snapshot.get(row["source_doc_id"])
        subject, obj = scope.endpoints(row)
        return {
            "id": row["id"],
            "extraction_run_id": row["run_id"],
            "source_doc_id": row["source_doc_id"],
            "source_title": doc.title if doc else row["source_doc_id"],
            "source_revision": row["source_revision"],
            "current_source_revision": doc.revision if doc else None,
            "source_status": row["source_status"],
            # a hash of the relation AS THIS READER SEES IT: never of an entity id they cannot read (DEF-48)
            "triple_key": _opaque(scope.triple(row)),
            "supporting_documents": scope.supporting(row),
            "subject": _shown_endpoint(subject, graph),
            "predicate": row["predicate"],
            "predicate_label": PREDICATE_LABELS.get(row["predicate"], row["predicate"]),
            "object": _shown_endpoint(obj, graph),
            "section": row["section"],
            "start_offset": row["start_offset"],
            "end_offset": row["end_offset"],
            "excerpt": row["excerpt"],
            "excerpt_hash": row["excerpt_hash"],
            "confidence": row["confidence"],
            "method": row["method"],
            "certainty": row["certainty"],
            "explanation": row["explanation"],
            "model_provider": row["model_provider"],
            "model_version": row["model_version"],
            "prompt_version": row["prompt_version"],
            "review_state": self._state(row, scope),
            "reviewer": row["reviewer"],
            "reviewed_at": row["reviewed_at"],
            "rejection_reason": row["rejection_reason"],
            "supersedes_candidate": row["supersedes_candidate"],
            "proposal_id": row["proposal_id"],
            "revision": row["revision"],
            "created_at": row["created_at"],
            "conflicts": self._conflicts(row, scope),
        }

    def _reader_scope(self, snapshot: KnowledgeSnapshot, graph: EntityGraph) -> _ReaderScope:
        visible = {d.id for d in snapshot.documents.values()}
        rows = [r for r in self.store.candidates() if r["source_doc_id"] in visible]
        return _ReaderScope(snapshot, graph, rows, self._current_negatives(snapshot))

    async def list_candidates(
        self, user: UserContext, state: str | None = None, document_id: str | None = None
    ) -> list[dict[str, Any]]:
        snapshot, graph = await self._scope(user)
        scope = self._reader_scope(snapshot, graph)
        self._reconcile_drafts(scope.rows)
        views = [
            self._view(r, scope)
            for r in scope.rows
            if document_id is None or r["source_doc_id"] == document_id
        ]
        if state in (None, "", "open"):
            return [v for v in views if v["review_state"] in OPEN_STATES]
        if state == "all":
            return views
        return [v for v in views if v["review_state"] == state]

    async def _visible(
        self, user: UserContext, candidate_id: str
    ) -> tuple[dict[str, Any], KnowledgeSnapshot, EntityGraph]:
        snapshot, graph = await self._scope(user)
        row = self.store.candidate(candidate_id)
        if row is None or snapshot.get(row["source_doc_id"]) is None:
            raise ApiError(
                404, "candidate_not_found", "Кандидат не найден."
            )  # hidden and missing look the same
        return row, snapshot, graph

    async def get_candidate(self, user: UserContext, candidate_id: str) -> dict[str, Any]:
        row, snapshot, graph = await self._visible(user, candidate_id)
        self._reconcile_drafts([row])
        view = self._view(row, self._reader_scope(snapshot, graph))

        def shown(raw: str) -> dict[str, Any]:  # endpoint JSON may name entities the reader cannot see
            data = json.loads(raw)
            return {k: v for k, v in data.items() if k not in _HIDDEN_EVENT_KEYS} | (
                {"endpoints_changed": True} if _HIDDEN_EVENT_KEYS & set(data) else {}
            )

        view["events"] = [
            {k: e[k] for k in ("action", "actor", "reason", "request_id", "source_revision", "created_at")}
            | {"before": shown(e["before_json"]), "after": shown(e["after_json"])}
            for e in self.store.events(candidate_id)
        ]
        return view

    def _current_negatives(self, snapshot: KnowledgeSnapshot) -> list[dict[str, Any]]:
        """Denials of documents the reader sees, from their CURRENT revision only (a corrected text retires them)."""
        out = []
        for n in self.store.negatives():
            doc = snapshot.get(n["source_doc_id"])
            if doc is not None and doc.revision == n["source_revision"]:
                out.append(n)
        return out

    # --- review ----------------------------------------------------------------------------------------------
    async def review(
        self,
        user: UserContext,
        candidate_id: str,
        *,
        action: str,
        expected_source_revision: str,
        expected_revision: int,
        reason: str | None,
        edit: dict[str, Any] | None,
        request_id: str | None,
    ) -> dict[str, Any]:
        row, snapshot, graph = await self._visible(user, candidate_id)
        self._reconcile_drafts([row])  # the draft outcome precedes the new decision in the journal
        doc = snapshot.get(row["source_doc_id"])
        assert doc is not None
        scope = self._reader_scope(snapshot, graph)
        state = self._state(row, scope)
        if state in ("submitted", "materialized_verified"):
            raise ApiError(409, "candidate_closed", "Связь уже отправлена на ревью документа.")
        if doc.revision != row["source_revision"] or expected_source_revision != row["source_revision"]:
            if doc.revision != row["source_revision"] and row["review_state"] in (
                "pending_review",
                "needs_more_evidence",
                "accepted_for_submission",
            ):
                self._record(row, user, "stale", {"review_state": "stale"}, None, request_id)
            raise ApiError(
                409,
                "candidate_stale",
                "Документ изменился после поиска связей: запустите поиск заново.",
                {"current_revision": doc.revision},
            )
        target = {
            "accept": "accepted_for_submission",
            "reject": "rejected",
            "needs_more_evidence": "needs_more_evidence",
        }.get(action)
        if target and state == target:
            return await self.get_candidate(user, candidate_id)  # replay: no second audit record
        if row["revision"] != expected_revision:
            raise ApiError(
                409,
                "stale_revision",
                "Кандидата уже изменили: обновите страницу.",
                {"current_revision": row["revision"]},
            )
        subject, obj = scope.endpoint_objects(row)  # as THIS reader sees them (DEF-48)
        changes: dict[str, Any]
        if action == "accept":
            for ep in (subject, obj):
                if ep.resolution == "ambiguous" or (
                    ep.resolution != "resolved" and not (ep.kind and ep.proposed_key)
                ):
                    raise ApiError(
                        422,
                        "endpoint_unresolved",
                        f"Уточните сущность «{ep.label}»: выберите существующую или задайте ключ.",
                    )
            # the conflicts this reader is shown — never one they cannot see (DEF-48)
            conflicts = self._conflicts(row, scope)
            if any(c["requires_reason"] for c in conflicts) and not (reason and reason.strip()):
                raise ApiError(
                    422,
                    "conflict_reason_required",
                    "Есть противоречащий источник: укажите, почему связь всё же верна.",
                )
            changes = {
                "review_state": "accepted_for_submission",
                "reviewer": user.user_id,
                "reviewed_at": self._clock(),
            }
        elif action == "reject":
            reason = (reason or "").strip()
            if not reason:  # the documented rule, enforced by the server, not only by the page (DEF-44)
                raise ApiError(
                    422,
                    "rejection_reason_required",
                    "Укажите причину отклонения: она попадёт в журнал, а гипотеза больше не появится.",
                )
            changes = {
                "review_state": "rejected",
                "reviewer": user.user_id,
                "reviewed_at": self._clock(),
                "rejection_reason": reason[:500],
            }
        elif action == "needs_more_evidence":
            changes = {
                "review_state": "needs_more_evidence",
                "reviewer": user.user_id,
                "reviewed_at": self._clock(),
            }
        elif action == "edit":
            changes = self._edited(row, subject, obj, edit or {}, graph)
        else:
            raise ApiError(422, "invalid_action", "Действие: accept, reject, edit или needs_more_evidence.")
        triple = str(row["triple_key"])
        if not self.store.review_candidate(
            candidate_id,
            expected_revision,
            changes,
            event=self._event(row, user, action, changes, reason, request_id, shown_state=state),
            # a rejection is remembered for the source document: the hypothesis never comes back …
            suppress=triple if action == "reject" else None,
            # … unless the person reopens it — then a later revision may propose it again (DEF-46)
            lift=triple if row["review_state"] == "rejected" and action != "reject" else None,
            # an edit replaces the uncorrected hypothesis for this source revision (DEF-47)
            supersede=triple if action == "edit" and changes["triple_key"] != triple else None,
        ):
            raise ApiError(409, "stale_revision", "Кандидата уже изменили: обновите страницу.")
        return await self.get_candidate(user, candidate_id)

    def _event(
        self,
        row: dict[str, Any],
        user: UserContext,
        action: str,
        changes: dict[str, Any],
        reason: str | None,
        request_id: str | None,
        shown_state: str | None = None,
    ) -> dict[str, Any]:
        before = {k: row.get(k) for k in changes if k in row}
        if shown_state is not None and "review_state" in before:
            before["review_state"] = (
                shown_state  # what the reviewer saw (e.g. draft_rejected), not the stored mark
            )
        return {
            "actor": user.user_id,
            "action": action,
            "before_json": json.dumps(before, ensure_ascii=False, default=str),
            "after_json": json.dumps(changes, ensure_ascii=False, default=str),
            "reason": (reason or None) and reason[:500],
            "request_id": request_id,
            "source_revision": row["source_revision"],
            "created_at": self._clock(),
        }

    def _record(
        self,
        row: dict[str, Any],
        user: UserContext,
        action: str,
        changes: dict[str, Any],
        reason: str | None,
        request_id: str | None,
    ) -> None:
        if action == "stale":
            self.store.update_candidate(row["id"], row["revision"], review_state="stale")
        self.store.add_event(row["id"], **self._event(row, user, action, changes, reason, request_id))

    def _edited(
        self, row: dict[str, Any], subject: Endpoint, obj: Endpoint, edit: dict[str, Any], graph: EntityGraph
    ) -> dict[str, Any]:
        predicate = str(edit.get("predicate") or row["predicate"])
        if predicate not in {p.value for p in EntityPredicate}:
            raise ApiError(422, "invalid_predicate", "Неизвестный тип связи.")

        def apply(ep: Endpoint, change: dict[str, Any] | None) -> Endpoint:
            if not change:
                return ep
            if change.get("entity_id"):
                ent = graph.entities.get(str(change["entity_id"]))
                if ent is None:
                    raise ApiError(422, "entity_unknown", "Такой подтверждённой сущности нет.")
                labels = (ent.key, ent.canonical_name, *ent.aliases)
                if ent.id not in ep.candidates and not any(_named(row["excerpt"], label) for label in labels):
                    raise ApiError(422, "endpoint_not_in_quote", "Выбранная сущность не названа в цитате.")
                return Endpoint(ep.label, ent.kind, "resolved", entity_id=ent.id)
            key, kind = str(change.get("key") or ""), str(change.get("kind") or "")
            if not ENTITY_KEY_RE.fullmatch(key) or kind not in {k.value for k in EntityKind}:
                raise ApiError(
                    422,
                    "invalid_entity",
                    "Новая сущность: ключ заглавными латинскими буквами и вид из онтологии.",
                )
            name = str(change.get("name") or ep.label)[:200]
            if not any(_named(row["excerpt"], label) for label in (key, name)):
                raise ApiError(
                    422,
                    "endpoint_not_in_quote",
                    "Новая сущность должна быть названа в цитате (ключом или названием).",
                )
            return Endpoint(name, kind, "new", proposed_key=key)

        new_subject, new_object = apply(subject, edit.get("subject")), apply(obj, edit.get("object"))
        if (
            new_subject.kind
            and new_object.kind
            and not predicate_allows(
                EntityPredicate(predicate), EntityKind(new_subject.kind), EntityKind(new_object.kind)
            )
        ):
            raise ApiError(422, "domain_range_violation", "Связь недопустима между этими видами сущностей.")
        triple = _triple_key(new_subject, predicate, new_object)
        twin = self.store.latest_for(row["source_doc_id"], triple)
        if twin is not None and twin["id"] != row["id"] and twin["source_revision"] == row["source_revision"]:
            raise ApiError(
                409, "candidate_duplicate", "Такая связь из этого документа уже есть среди кандидатов."
            )
        return {
            "subject_json": _endpoint_json(new_subject),
            "object_json": _endpoint_json(new_object),
            "predicate": predicate,
            "triple_key": triple,
            "review_state": "pending_review",
        }

    # --- promotion -------------------------------------------------------------------------------------------
    def _declarations(self, rows: list[dict[str, Any]], scope: _ReaderScope) -> decl.DeclarationChange:
        graph = scope.graph
        change = decl.DeclarationChange()
        added: set[str] = set()
        for row in rows:
            keys = []
            for ep in scope.endpoint_objects(row):  # as THIS reader sees them, never a hidden entity (DEF-48)
                if ep.resolution == "resolved" and ep.entity_id in graph.entities:
                    keys.append(graph.entities[ep.entity_id].key)
                    continue
                if not (ep.kind and ep.proposed_key):
                    raise ApiError(422, "endpoint_unresolved", f"Уточните сущность «{ep.label}».")
                keys.append(ep.proposed_key)
                if ep.proposed_key not in added and entity_id(ep.kind, ep.proposed_key) not in graph.entities:
                    added.add(ep.proposed_key)
                    change.add_entities.append({"key": ep.proposed_key, "kind": ep.kind, "name": ep.label})
            change.add_relations.append(
                {
                    "subject": keys[0],
                    "predicate": row["predicate"],
                    "object": keys[1],
                    "quote": " ".join(str(row["excerpt"]).split())[:500],
                }
            )
        return change

    async def _groups(
        self, user: UserContext, candidate_ids: list[str], *, allow_submitted: bool
    ) -> tuple[_ReaderScope, dict[str, list[dict[str, Any]]]]:
        snapshot, graph = await self._scope(user)
        scope = _ReaderScope(snapshot, graph, [], [])  # endpoints and states only: no queue-wide comparisons
        groups: dict[str, list[dict[str, Any]]] = {}
        for cid in dict.fromkeys(candidate_ids):
            row = self.store.candidate(cid)
            if row is None or snapshot.get(row["source_doc_id"]) is None:
                raise ApiError(404, "candidate_not_found", "Кандидат не найден.")
            state = self._state(row, scope)
            if state == "stale":
                raise ApiError(
                    409, "candidate_stale", "Документ изменился после поиска связей: запустите поиск заново."
                )
            allowed = (
                ("accepted_for_submission", "submitted", "materialized_verified")
                if allow_submitted
                else ("accepted_for_submission",)
            )
            if state not in allowed:
                raise ApiError(409, "candidate_not_accepted", "Отправить можно только принятые связи.")
            groups.setdefault(row["source_doc_id"], []).append(row)
        for (
            rows
        ) in groups.values():  # text order, not click order: the same selection always gives the same diff
            rows.sort(key=lambda r: (r["start_offset"] or 0, r["end_offset"] or 0, str(r["id"])))
        return scope, groups

    def _plans(self, scope: _ReaderScope, groups: dict[str, list[dict[str, Any]]]) -> list[PromotionPlan]:
        """Per source document: the content its draft gets, checked the way the preview shows it — the document's own
        validation, then (only if that passes) the errors this change would ADD to the reader's entity graph, and the
        new entities and relations. The same function serves the preview and the submit."""
        plans = []
        for doc_id, rows in groups.items():
            doc = scope.snapshot.get(doc_id)
            assert doc is not None
            raw = decl.apply_declarations(doc.raw, self._declarations(rows, scope))
            issues: list[dict[str, Any]] = [i.model_dump() for i in decl.validate(raw)]
            impact: dict[str, Any] = {"new_entities": [], "new_relations": []}
            if not issues:
                result = decl.impact(scope.snapshot, scope.graph, doc, raw)
                if result is not None:
                    impact = {
                        "new_entities": [
                            {
                                "id": i,
                                "name": result.after.entities[i].canonical_name,
                                "kind": result.after.entities[i].kind,
                            }
                            for i in result.new_entities
                        ],
                        "new_relations": [
                            {
                                "subject_id": r.subject_id,
                                "predicate": r.predicate,
                                "object_id": r.object_id,
                                "status": r.status,
                            }
                            for r in result.new_relations
                        ],
                    }
                    before = {
                        (d.code, d.field, d.label) for d in scope.graph.diagnostics if d.document_id == doc.id
                    }
                    issues += [  # only problems this change would ADD — the same rule as M9 `/proposals`
                        {"code": d.code, "severity": d.severity, "message": d.message, "field": d.field}
                        for d in result.diagnostics
                        if d.severity == "error" and (d.code, d.field, d.label) not in before
                    ]
            plans.append(PromotionPlan(doc, raw, rows, issues, impact))
        return plans

    @staticmethod
    def _fingerprint(scope: _ReaderScope, plans: list[PromotionPlan]) -> str:
        """What a reviewer saw in «Проверить отправку» (DEF-33), computed ONLY from what this reader may see (DEF-48):
        per target document its id, base revision and resulting content (so its diff); the reader's entity graph the
        check and the impact were computed against; every candidate as the reader sees it — ends, predicate, quote,
        source revision. Unchanged by the submit itself (review state, draft link); changed by another selection, an
        edit of a candidate, a change of a target document or any change of the reader's entity graph."""
        candidates = sorted(
            json.dumps(
                [
                    r["id"],
                    r["source_doc_id"],
                    r["source_revision"],
                    r["predicate"],
                    *scope.endpoints(r),
                    r["excerpt"],
                ],
                ensure_ascii=False,
                sort_keys=True,
            )
            for plan in plans
            for r in plan.rows
        )
        payload = {
            "version": 2,
            "graph": scope.graph.fingerprint(),
            "documents": sorted(
                [plan.document.id, plan.document.revision, hashlib.sha256(plan.raw.encode()).hexdigest()]
                for plan in plans
            ),
            "candidates": candidates,
        }
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    async def preview_promotion(self, user: UserContext, candidate_ids: list[str]) -> PromotionPreview:
        """No writes: per source document the declarations its draft would get, their check and graph impact — and
        the fingerprint of exactly this preview, which the submit must send back (DEF-33)."""
        scope, groups = await self._groups(user, candidate_ids, allow_submitted=False)
        plans = self._plans(scope, groups)
        return PromotionPreview(plans, self._fingerprint(scope, plans))

    async def submit(
        self,
        user: UserContext,
        candidate_ids: list[str],
        request_id: str | None,
        preview_fingerprint: str,
    ) -> tuple[list[ProposalDetail], list[dict[str, Any]]]:
        """Exactly the reviewed preview, all-or-nothing (DEF-33): `preview_fingerprint` (required) must equal the
        fingerprint of the preview recomputed NOW — same selection, same candidates, same target documents and the same
        reader's entity graph, so the same diffs — otherwise `409 preview_mismatch` and nothing is created. A preview
        with problems is refused (`422 declaration_invalid`). A candidate whose earlier draft was rejected is sent again
        as a NEW draft.

        Serialized: concurrent submits of the same candidates create ONE draft — the later ones find them
        `submitted` and replay it (DEF-25; the proposal store also refuses a second draft per request id)."""
        async with self._submit_lock:
            return await self._submit(user, candidate_ids, request_id, preview_fingerprint)

    async def _submit(
        self,
        user: UserContext,
        candidate_ids: list[str],
        request_id: str | None,
        preview_fingerprint: str,
    ) -> tuple[list[ProposalDetail], list[dict[str, Any]]]:
        scope, groups = await self._groups(user, candidate_ids, allow_submitted=True)
        mismatch = ApiError(
            409,
            "preview_mismatch",
            "Выбор, кандидаты, документы или граф изменились после «Проверить отправку»: проверьте отправку заново.",
        )
        try:
            plans = self._plans(scope, groups)
        except ApiError:  # an end can no longer be declared: no preview could have shown this content
            raise mismatch from None
        if self._fingerprint(scope, plans) != preview_fingerprint:
            raise mismatch
        creates: list[tuple[PromotionPlan, set[str]]] = []
        replays: set[str] = set()
        for plan in plans:
            pending = [r for r in plan.rows if self._state(r, scope) == "accepted_for_submission"]
            if not pending:  # replay: the drafts already exist
                replays |= {r["proposal_id"] for r in plan.rows if r["proposal_id"]}
                continue
            if len(pending) < len(plan.rows):  # a part went into another draft meanwhile: not the shown diff
                raise mismatch
            if plan.issues:
                raise ApiError(
                    422,
                    "declaration_invalid",
                    f"Объявление для документа {plan.document.id} не проходит проверку: ничего не отправлено.",
                    {"document_id": plan.document.id, "issues": plan.issues},
                )
            creates.append((plan, {r["proposal_id"] for r in pending if r["proposal_id"]}))
        proposals: list[ProposalDetail] = [await self._proposals.get(user, pid) for pid in sorted(replays)]
        for plan, previous in creates:
            doc, pending = plan.document, plan.rows
            ids = ",".join(sorted(r["id"] for r in pending))
            earlier = ",".join(sorted(previous))
            request = "rd-" + hashlib.sha256(f"{doc.id}|{ids}|{earlier}".encode()).hexdigest()[:40]
            detail = await self._proposals.create(
                user,
                DraftCreate(
                    document_id=doc.id,
                    base_revision=doc.revision,
                    proposed_content=plan.raw,
                    reason=f"Обнаружение связей: {len(pending)} связ. из документа «{doc.title}» — принято на ревью кандидатов."[
                        :2000
                    ],
                    origin="ai_suggestion",
                    client_request_id=request,
                ),
            )
            proposals.append(detail)
            for row in pending:
                if self.store.update_candidate(
                    row["id"], row["revision"], review_state="submitted", proposal_id=detail.id
                ):
                    self._record(
                        row,
                        user,
                        "submit",
                        {"review_state": "submitted", "proposal_id": detail.id},
                        None,
                        request_id,
                    )
        views = [await self.get_candidate(user, cid) for cid in dict.fromkeys(candidate_ids)]
        return proposals, views
