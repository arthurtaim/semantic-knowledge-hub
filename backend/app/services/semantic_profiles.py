"""M14.E1 Semantic Profiles (docs/m14/09 §3; experiment, off by default — M14_SEMANTIC_PROFILES_ENABLED).

EXTRACTIVE (`extractive/1`): a profile is a pure function of the READER's visible snapshot and its entity projection —
verbatim spans of the «Назначение / Границы / Сущности / Ограничения» sections of approved documents, the typed edges
people declared (by edge id; verified → asserted, unapproved → hypothesis, deprecated → historical), tags and aliases
as experimental signals, and a gap for every required aspect nobody documented. No model call, no write, no profile
read from another profile.

Safety by construction: the manifest lists every document READ (≤ 8, cited or not) with its revision; the artifact is
cached under (profile, manifest, algorithm), so a document the reader no longer sees — or a new revision — gives a
different manifest and the old text is never served (two worlds: hidden == deleted). `still_visible` re-checks a
profile against the reader's CURRENT snapshot before an answer leaves: one lost input suppresses the whole profile.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from app.adapters.ai import metering
from app.adapters.ai.base import ProfileGenerationAIProvider, ProfileGenerationRequest
from app.adapters.ai.profile_protocol import PROMPT_VERSION
from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.entities import PREDICATE_LABELS, normalize_label
from app.domain.models import DocStatus, DocumentRecord
from app.domain.profiles import (
    ProfileClaimInfo,
    ProfileInfo,
    ProfileKind,
    ProfileListItem,
    ProfileManifestEntry,
    ProfileModality,
    ProfileSourceInfo,
)
from app.services import graph_ops
from app.services.actuality import ActualityStore, StoredActuality
from app.services.entity_graph import EntityGraph, EntityRelation
from app.services.offload import off_loop_read

ALGORITHM = "extractive/1"
GENERATED_ALGORITHM = "llm/1"  # M14.1 SM-03: model-written claims over the extractive build's verified quotes
GENERATION_CHARS = 12_000  # the bounded data block of one generation call
GENERATED_ASPECTS: dict[str, tuple[str, ...]] = {
    "system": (
        "purpose",
        "boundary",
        "constraint",
        "characteristic_entities",
        "positive_signal",
        "exclusion",
    ),
    "domain": ("purpose", "boundary", "characteristic_entities", "positive_signal", "exclusion"),
}
GENERATED_MODALITIES: frozenset[str] = frozenset(
    {"asserted", "conditional", "negated", "historical", "hypothesis"}
)
GENERATED_FIELDS: frozenset[str] = frozenset({"aspect", "text", "modality", "evidence"})
SCHEMA_VERSION = 1
MAX_DOCS = 8  # primary documents read per profile (09 §6)
MAX_CLAIMS = 24
CLAIM_CHARS = 320
MAX_TAGS = 8
CACHE_SIZE = 64
MAX_PER_ANSWER = 2
NOTE_CHARS = 360  # a plan note: purpose and boundary leads, cut
SECTION_ASPECTS: tuple[tuple[str, str], ...] = (
    ("назначение", "purpose"),
    ("границы", "boundary"),
    ("сущности", "characteristic_entities"),
    ("ограничения", "constraint"),
)
REQUIRED: dict[str, tuple[str, ...]] = {
    "system": ("purpose", "boundary", "constraint"),
    "domain": ("purpose", "boundary"),
}
ELIGIBILITY_MODALITY: dict[str, ProfileModality] = {
    "verified": "asserted",
    "declared_unapproved": "hypothesis",
    "historical": "historical",
}
SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")
# M14.1 SM-01: an analyst's «Актуальность» that limits what a source says — its claims are never «asserted»
ACTUALITY_MODALITY: dict[str, ProfileModality] = {
    "outdated": "historical",
    "needs_clarification": "hypothesis",
}


@dataclass(frozen=True)
class Subject:
    profile_id: str
    kind: ProfileKind
    subject_ref: str
    label: str
    core: tuple[str, ...] = ()  # domains: the documents of the experimental scope (R5 §3.3), at most MAX_DOCS
    names: tuple[str, ...] = ()  # domains: the labels people gave the experimental scope (mention match only)


SYSTEM_PREFIX = "ent:system:"
SCOPE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
# the document type whose sections describe ONE source system (the «Source System Profile» template): only such a
# document, declaring the system, gives the system's purpose / boundary / constraints (M14.1 SM-02)
SYSTEM_DOC_TYPE = "source"


def system_subject(entity_id: str, label: str) -> Subject:
    """M14.1 SM-05: a system profile for every system entity of the reader's projection — never a fixed list."""
    return Subject(f"derived:system:{entity_id[len(SYSTEM_PREFIX) :]}", "system", entity_id, label)


def load_scopes(path: Path | None) -> tuple[Subject, ...]:
    """M14.1 SM-05: experimental domain scopes are DATA people declared (09 §2: an explicit experimental scoped id),
    read from a configured file — never ids in this module. No file: no domain profiles."""
    if path is None:
        return ()
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    scopes: list[Subject] = []
    for item in data.get("scopes") or []:
        scope_id, label = str(item.get("id") or ""), str(item.get("label") or "").strip()
        if not SCOPE_ID.match(scope_id) or not label:
            raise ValueError(f"profile scope needs an id [a-z0-9-] and a label: {scope_id!r}")
        scopes.append(
            Subject(
                f"derived:domain:{scope_id}",
                "domain",
                f"exp:domain:{scope_id}",
                label[:80],
                core=tuple(str(d) for d in item.get("documents") or [])[:MAX_DOCS],
                names=tuple(str(n) for n in item.get("names") or [] if str(n).strip()),
            )
        )
    return tuple(scopes)


def subjects(egraph: EntityGraph, scopes: tuple[Subject, ...] = ()) -> list[Subject]:
    systems = sorted(e.id for e in egraph.entities.values() if e.id.startswith(SYSTEM_PREFIX))
    return [system_subject(e, egraph.entities[e].canonical_name) for e in systems] + list(scopes)


def _lead(text: str) -> str:
    """A verbatim lead of a section (as the reader's snapshot parses it): whole sentences while they fit, else a
    verbatim prefix cut at a space — never a word cut in half, never re-joined text."""
    text = text.strip()
    if len(text) <= CLAIM_CHARS:
        return text
    cut = 0
    for match in SENTENCE_END.finditer(text):
        if match.start() > CLAIM_CHARS:
            break
        cut = match.start()
    if cut:
        return text[:cut]
    space = text.rfind(" ", 0, CLAIM_CHARS)
    return text[: space if space > 0 else CLAIM_CHARS]


Statuses = frozenset[str] | None  # the document statuses a reader's request included; None: every visible one


def _doc_ok(snapshot: KnowledgeSnapshot, allowed: Statuses) -> graph_ops.DocOk:
    def ok(document_id: str) -> bool:
        doc = snapshot.get(document_id)
        return doc is not None and (allowed is None or doc.status.value in allowed)

    return ok


class _Builder:
    def __init__(
        self,
        subject: Subject,
        snapshot: KnowledgeSnapshot,
        egraph: EntityGraph,
        allowed: Statuses = None,
        actuality: ActualityStore | None = None,
    ) -> None:
        self.subject = subject
        self.actuality = actuality
        self.assessed: dict[str, StoredActuality | None] = {}
        self.snapshot = snapshot
        self.egraph = egraph
        self.doc_ok = _doc_ok(snapshot, allowed)
        self.allowed = allowed
        self.read: dict[str, DocumentRecord] = {}
        self.named: dict[str, DocumentRecord] = {}  # documents whose declarations gave a shown entity name
        self.claims: list[ProfileClaimInfo] = []

    def _read(self, doc_ids: list[str]) -> None:
        for doc_id in doc_ids:
            if len(self.read) >= MAX_DOCS:
                return
            doc = self.snapshot.get(doc_id)
            if doc is not None and doc.id not in self.read and self.doc_ok(doc.id):
                self.read[doc.id] = doc

    def _add(
        self, aspect: str, text: str, modality: ProfileModality, source: ProfileSourceInfo | None, **kw: Any
    ) -> None:
        if len(self.claims) < MAX_CLAIMS and text:
            self.claims.append(
                ProfileClaimInfo(
                    claim_id=f"p{len(self.claims) + 1}",
                    aspect=aspect,
                    text=text,
                    modality=modality,
                    source=source,
                    **kw,
                )
            )

    def _assessment(self, document_id: str) -> StoredActuality | None:
        """The analyst's assessment of a read document, read once per build (SM-01)."""
        key = document_id.lower()
        if key not in self.assessed:
            self.assessed[key] = self.actuality.get(document_id) if self.actuality is not None else None
        return self.assessed[key]

    def _limit(self, document_id: str) -> str | None:
        """The assessment status that limits what the document says (outdated / needs_clarification), else None."""
        found = self._assessment(document_id)
        return found.status if found is not None and found.status in ACTUALITY_MODALITY else None

    def _sections(
        self, docs: list[DocumentRecord], aspects: tuple[tuple[str, str], ...] = SECTION_ASPECTS
    ) -> None:
        for doc in docs:
            if (
                doc.status != DocStatus.approved
            ):  # drafts never raise a status; deprecated is not a current rule
                continue
            limit = self._limit(doc.id)
            for prefix, aspect in aspects:
                section = next((s for s in doc.sections if s.heading.casefold().startswith(prefix)), None)
                if section is None or not section.text.strip():
                    continue
                self._add(
                    aspect,
                    _lead(section.text),
                    ACTUALITY_MODALITY[limit] if limit else "asserted",
                    ProfileSourceInfo(
                        kind="quote",
                        document_id=doc.id,
                        revision=doc.revision,
                        section=section.heading,
                        actuality=limit,
                    ),
                )

    def _name(self, entity_id: str) -> str:
        """The entity's name as the reader's request admits it; the document that gives it joins the manifest (a name
        is read text: the profile stands on it like on a quote — review P2-1)."""
        ent = self.egraph.entities.get(entity_id)
        if ent is None:
            return entity_id
        name = graph_ops.display_name(self.egraph, entity_id, self.doc_ok)
        source = graph_ops.admitted_name_source(ent, self.doc_ok)
        if source is not None and (doc := self.snapshot.get(source.document_id)):
            self.named.setdefault(doc.id, doc)
        return name

    def _edges(self, relations: list[EntityRelation]) -> None:
        # only a relation that a document this profile READ declares can give a claim (`declared` below): the others
        # cost a scan, never an edge view each — a hub of 16k flows made 16k views (M14.1 PF-08)
        used = [r for r in relations if any(e.document_id in self.read for e in r.evidence)]
        for rel in sorted(used, key=lambda r: r.id):
            edge = graph_ops.entity_edge(rel, self.doc_ok, self.egraph)
            if edge is None:
                continue  # no declaration in a status the reader included
            declared = sorted(d for d in edge.declared_in if d in self.read)
            if not declared:
                continue  # the declaration was not read for this profile (cap): not used
            text = f"{self._name(rel.subject_id)} — {PREDICATE_LABELS.get(rel.predicate, rel.predicate)} — "
            modality = ELIGIBILITY_MODALITY[edge.eligibility]
            limits = [self._limit(d) for d in declared]
            limit = (
                None
                if None in limits
                else ("outdated" if set(limits) == {"outdated"} else "needs_clarification")
            )
            if modality == "asserted" and limit is not None:  # SM-01: every declaring document is limited
                modality = ACTUALITY_MODALITY[limit]
            self._add(
                "typical_relation",
                text + self._name(rel.object_id),
                modality,
                ProfileSourceInfo(kind="edge", edge_id=rel.id, declared_in=declared, actuality=limit),
            )

    def _tags(self, docs: list[DocumentRecord]) -> None:
        approved = [d for d in docs if d.status == DocStatus.approved]
        tags: list[str] = []
        for doc in approved:
            tags += [t for t in doc.tags if t not in tags]
        if approved and tags:
            self._add(
                "tag_signal",
                "Метки документов: " + ", ".join(tags[:MAX_TAGS]),
                "hypothesis",
                ProfileSourceInfo(kind="metadata", document_id=approved[0].id, revision=approved[0].revision),
                experimental=True,
            )

    def _gaps(self) -> list[str]:
        # SM-01: an aspect only an outdated or unclear source states is not present as a current fact
        present = {c.aspect for c in self.claims if c.modality == "asserted"}
        limited = {c.aspect for c in self.claims}
        gaps = [a for a in REQUIRED[self.subject.kind] if a not in present]
        for aspect in gaps:
            text = (
                f"Источник аспекта {aspect} аналитик отметил как неактуальный или требующий уточнения."
                if aspect in limited
                else f"Для области не задано людьми: {aspect} (паспорт области — агрегат её документов)."
                if self.subject.kind == "domain"
                else f"В доступных документах не найдено: {aspect}."
            )
            self._add("gap", text, "unknown", None)
        return gaps

    def _entry(self, doc: DocumentRecord) -> ProfileManifestEntry:
        found = self._assessment(doc.id)
        if found is None:
            return ProfileManifestEntry(document_id=doc.id, revision=doc.revision, status=doc.status.value)
        return ProfileManifestEntry(
            document_id=doc.id,
            revision=doc.revision,
            status=doc.status.value,
            actuality=found.status,
            assessed_revision=found.assessed_revision,
            actuality_version=found.version,
        )

    def system(self) -> ProfileInfo | None:
        ent = self.egraph.entities.get(self.subject.subject_ref)
        if ent is None or not graph_ops.entity_admitted(self.egraph, ent.id, self.doc_ok):
            return None
        declaring = [r.document_id for r in ent.provenance if self.doc_ok(r.document_id)]
        relations = [*self.egraph.out_adj.get(ent.id, []), *self.egraph.in_adj.get(ent.id, [])]
        touching = sorted(
            {e.document_id for r in relations for e in r.evidence if self.doc_ok(e.document_id)}
            - set(declaring)
        )
        self._read(declaring + touching)
        own = [self.read[d] for d in declaring if d in self.read]
        # M14.1 SM-02: an integration or dataset document that DECLARES the system to reference it describes itself,
        # not the system — only a source-system profile gives the system's aspects
        about = [d for d in own if d.type.value == SYSTEM_DOC_TYPE]
        label = self._name(ent.id)
        self._sections(about)
        self._edges(relations)
        lead = graph_ops.name_source(ent)
        if ent.aliases and own and lead is not None and self.doc_ok(lead.document_id):
            # aliases come from the declarations of the best status only (M9): the documents that give them are read
            top = [r.document_id for r in ent.provenance if r.status == lead.status]
            for doc_id in top:
                if (doc := self.snapshot.get(doc_id)) is not None:
                    self.named.setdefault(doc.id, doc)
            self._add(
                "alias_signal",
                "Другие названия: " + ", ".join(ent.aliases),
                "hypothesis",
                ProfileSourceInfo(kind="metadata", document_id=own[0].id, revision=own[0].revision),
                experimental=True,
            )
        self._tags(own)
        return self._finish(label or self.subject.label)

    def domain(self) -> ProfileInfo | None:
        """M14.1 SM-02: a domain profile is an AGGREGATE of the documents people put into the scope — each member's
        purpose is shown as that document's purpose (`member_purpose`), never as the domain's; the domain's own purpose
        and boundary stay gaps unless a person documents them. No neighbouring-scope «contrast» without a source."""
        self._read(list(self.subject.core[:MAX_DOCS]))
        if not self.read:
            return None
        docs = list(self.read.values())
        self._sections(docs, aspects=(("назначение", "member_purpose"),))
        self._tags(docs)
        return self._finish(self.subject.label)

    def _finish(self, label: str) -> ProfileInfo:
        gaps = self._gaps()
        used = {**self.read, **{k: v for k, v in self.named.items() if k not in self.read}}
        manifest = [self._entry(d) for d in used.values()]
        # M14.1 SM-06: the inputs a reader may see — the ontology the build stood on and the statuses it admitted.
        # The projection's generation is in the cache key only: a counter that differs between two worlds with the
        # same visible content must not change the artifact (two worlds)
        projection = self.egraph.ontology_version
        statuses = sorted(self.allowed) if self.allowed is not None else []
        body = json.dumps(
            {
                "manifest": [m.model_dump() for m in manifest],
                "claims": [c.model_dump() for c in self.claims],
                "algorithm": ALGORITHM,
                "schema_version": SCHEMA_VERSION,
                "projection": projection,
                "statuses": statuses,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return ProfileInfo(
            profile_id=self.subject.profile_id,
            kind=self.subject.kind,
            subject_ref=self.subject.subject_ref,
            label=label,
            state="incomplete" if gaps else "usable",
            algorithm=ALGORITHM,
            schema_version=SCHEMA_VERSION,
            artifact_revision=hashlib.sha256(body.encode()).hexdigest()[:16],
            experimental=self.subject.kind == "domain",
            aggregate=self.subject.kind == "domain",
            claims=self.claims,
            gaps=gaps,
            manifest=manifest,
            projection=projection,
            statuses=statuses,
        )


def build_profile(
    subject: Subject,
    snapshot: KnowledgeSnapshot,
    egraph: EntityGraph,
    allowed: Statuses = None,
    actuality: ActualityStore | None = None,
) -> ProfileInfo | None:
    """The profile as THIS snapshot, the statuses the reader included and the analysts' assessments give it; None —
    the reader cannot see the subject (no trace of it)."""
    builder = _Builder(subject, snapshot, egraph, allowed, actuality)
    return builder.system() if subject.kind == "system" else builder.domain()


def _inputs(
    subject: Subject,
    snapshot: KnowledgeSnapshot,
    egraph: EntityGraph,
    allowed: Statuses,
    actuality: ActualityStore | None = None,
) -> str:
    """A cheap key of everything a build of this subject would read (ids, revisions, statuses) — no claims built.
    It covers the documents that NAME the entities a claim shows (both ends of every relation, review P2-1) and the
    statuses the reader included: a reader who cannot see a name-giving document never gets a profile built for one
    who can."""
    rel_parts: list[str] = [
        f"allowed={','.join(sorted(allowed)) if allowed is not None else '*'}",
        f"projection={egraph.generation}:{egraph.ontology_version}",  # SM-01: the projection the build stands on
    ]
    if subject.kind == "system":
        ent = egraph.entities.get(subject.subject_ref)
        if ent is None:
            return ""
        rels = [*egraph.out_adj.get(ent.id, []), *egraph.in_adj.get(ent.id, [])]
        ends = sorted({ent.id, *(r.subject_id for r in rels), *(r.object_id for r in rels)})
        doc_ids = sorted({e.document_id for r in rels for e in r.evidence})
        doc_ids += sorted(
            {p.document_id for end in ends if (x := egraph.entities.get(end)) for p in x.provenance}
        )
        rel_parts += sorted(f"{r.id}:{r.status}" for r in rels)
    else:
        doc_ids = list(subject.core)
    parts = []
    for doc_id in doc_ids:
        doc = snapshot.get(doc_id)
        found = actuality.get(doc_id) if actuality is not None and doc is not None else None
        assessed = f":{found.status}@{found.assessed_revision}#{found.version}" if found is not None else ""
        parts.append(f"{doc_id}@{doc.revision}:{doc.status.value}{assessed}" if doc else f"{doc_id}@-")
    return hashlib.sha256("|".join(parts + rel_parts).encode()).hexdigest()


class ProfileStore:
    """Bounded in-memory cache of built profiles, keyed by the reader-visible inputs (never by subject id alone)."""

    def __init__(
        self,
        size: int = CACHE_SIZE,
        actuality: ActualityStore | None = None,
        scopes: tuple[Subject, ...] = (),
    ) -> None:
        self._size = size
        self.scopes = scopes  # M14.1 SM-05: people-declared experimental domain scopes (a configured file)
        self.actuality = actuality  # M14.1 SM-01: the analysts' assessments are an input of every profile
        self._cache: OrderedDict[tuple[str, str, str], ProfileInfo | None] = OrderedDict()
        # M14.1 SM-03: `llm/1` profiles generated on an explicit request, under the same reader-visible inputs key
        self._generated: OrderedDict[tuple[str, str, str], ProfileInfo] = OrderedDict()
        self._lock = threading.Lock()  # builds run in the read lane's threads (M14.1 PF-08)
        self.builds = 0

    async def fetch(
        self, subject: Subject, snapshot: KnowledgeSnapshot, egraph: EntityGraph, allowed: Statuses = None
    ) -> ProfileInfo | None:
        """`get` in the read lane: the key (every relation of the subject) and the build never run in the event loop
        (M14.1 PF-08 — a cold profile of a 16k-relation hub held the loop for seconds)."""
        return await off_loop_read(self.get, subject, snapshot, egraph, allowed)

    async def fetch_all(self, snapshot: KnowledgeSnapshot, egraph: EntityGraph) -> list[ProfileListItem]:
        return await off_loop_read(self.all, snapshot, egraph)

    def get(
        self, subject: Subject, snapshot: KnowledgeSnapshot, egraph: EntityGraph, allowed: Statuses = None
    ) -> ProfileInfo | None:
        inputs = _inputs(subject, snapshot, egraph, allowed, self.actuality)
        key = (subject.profile_id, inputs, ALGORITHM)
        with self._lock:
            generated = self._generated.get((subject.profile_id, inputs, GENERATED_ALGORITHM))
            if (
                generated is not None
            ):  # a generation for exactly these inputs — any change of them is a new key
                return generated
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        # built outside the lock: two threads may build the same key once each — a pure function, same result
        profile = build_profile(subject, snapshot, egraph, allowed, self.actuality)
        with self._lock:
            self.builds += 1
            self._cache[key] = profile
            if len(self._cache) > self._size:
                self._cache.popitem(last=False)
        return profile

    async def generate(
        self,
        subject: Subject,
        snapshot: KnowledgeSnapshot,
        egraph: EntityGraph,
        provider: ProfileGenerationAIProvider,
        allowed: Statuses = None,
    ) -> tuple[ProfileInfo | None, tuple[str, str, str] | None]:
        """M14.1 SM-03: ONE model call on an explicit request. The model reads only the verified quotes of the
        reader's own extractive build (never another profile); the reply is validated here. Returns the profile and
        the key to `keep` it under after the caller re-checked its inputs — None when there is nothing to generate
        from (the extractive profile is returned as is)."""
        base = await self.fetch(subject, snapshot, egraph, allowed)
        if base is None or base.algorithm != ALGORITHM:
            return base, None
        quoted = [c for c in base.claims if c.source is not None and c.source.kind == "quote"]
        if not quoted:
            return base, None
        quotes = {f"Q{i + 1}": c for i, c in enumerate(quoted)}
        request = ProfileGenerationRequest(
            label=base.label,
            kind=base.kind,
            aspects=GENERATED_ASPECTS[base.kind],
            quotes=tuple((qid, c.source.document_id or "", c.text) for qid, c in quotes.items() if c.source),
        )
        with metering.purpose("derived"):  # Semantic Memory generation: the meter's `derived` counter (E21)
            reply = await provider.generate_profile(request, max_chars=GENERATION_CHARS)
        claims, rejected = parse_generated(reply, quotes, base.kind)
        label = getattr(provider, "mode", "") or type(provider).__name__
        profile = _generated_profile(base, claims, rejected, f"{label}; {PROMPT_VERSION}")
        inputs = _inputs(subject, snapshot, egraph, allowed, self.actuality)
        return profile, (subject.profile_id, inputs, GENERATED_ALGORITHM)

    def keep(self, key: tuple[str, str, str], profile: ProfileInfo) -> None:
        with self._lock:
            self._generated[key] = profile
            if len(self._generated) > self._size:
                self._generated.popitem(last=False)

    def subject(self, profile_id: str, egraph: EntityGraph) -> Subject | None:
        return next((s for s in subjects(egraph, self.scopes) if s.profile_id == profile_id), None)

    def all(self, snapshot: KnowledgeSnapshot, egraph: EntityGraph) -> list[ProfileListItem]:
        items: list[ProfileListItem] = []
        for subject in subjects(egraph, self.scopes):
            profile = self.get(subject, snapshot, egraph)
            if profile is not None:
                items.append(
                    ProfileListItem(
                        profile_id=profile.profile_id,
                        kind=profile.kind,
                        subject_ref=profile.subject_ref,
                        label=profile.label,
                        state=profile.state,
                        experimental=profile.experimental,
                    )
                )
        return items


def mentioned(
    question: str,
    egraph: EntityGraph,
    snapshot: KnowledgeSnapshot | None = None,
    allowed: Statuses = None,
    scopes: tuple[Subject, ...] = (),
) -> list[Subject]:
    """The subjects a question names: a system by the reader's own entity labels (resolved, never guessed), a domain
    by the labels people gave the experimental scope. At most MAX_PER_ANSWER, in the order of the text. With the
    reader's `snapshot`, only the declarations in a status the request included name a system (M14.1 GR-07)."""
    found: list[Subject] = []
    admitted = (
        graph_ops.admitted_labels(egraph, snapshot, _doc_ok(snapshot, allowed))
        if snapshot is not None
        else None
    )
    for label in graph_ops.mentioned_labels(egraph, question, admitted=admitted):
        norm = normalize_label(label)
        named = (
            sorted(
                {
                    e
                    for e, d in admitted.index.get(norm, [])
                    if e in egraph.entities and admitted.declared_ok(d)
                }
            )
            if admitted is not None
            else egraph.by_label.get(norm, [])
        )
        for ent_id in named:
            if not ent_id.startswith(SYSTEM_PREFIX) or len(named) != 1:
                continue
            subject = system_subject(ent_id, egraph.entities[ent_id].canonical_name)
            if subject not in found:
                found.append(subject)
    text = normalize_label(question)
    for subject in scopes:
        # M14.1 SM-04: a scope label is named as whole words, never as a substring of another word
        if subject not in found and any(_names_whole(normalize_label(n), text) for n in subject.names):
            found.append(subject)
    return found[:MAX_PER_ANSWER]


def _json_object(reply: str) -> Any:
    start, end = reply.find("{"), reply.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(reply[start : end + 1])
    except ValueError:
        return None


def parse_generated(
    reply: str, quotes: dict[str, ProfileClaimInfo], kind: str
) -> tuple[list[ProfileClaimInfo], int]:
    """The model's claims that pass the server's checks, and how many it dropped. A claim needs a listed aspect and
    modality, a short text and at least one listed quote id; its modality is never above its quotes: a claim standing
    only on quotes of an outdated / unclear source is at most `historical` / `hypothesis`. This checks STRUCTURE and
    traceability — it does not prove that the quotes entail the text (09 §3.3)."""
    data = _json_object(reply)
    items = data.get("claims") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return [], 1
    out: list[ProfileClaimInfo] = []
    rejected = 0
    for item in items[: MAX_CLAIMS * 2]:
        aspect = item.get("aspect") if isinstance(item, dict) else None
        text = item.get("text") if isinstance(item, dict) else None
        modality = item.get("modality") if isinstance(item, dict) else None
        evidence = item.get("evidence") if isinstance(item, dict) else None
        ids = list(dict.fromkeys(evidence)) if isinstance(evidence, list) else []
        if (
            not isinstance(item, dict)
            or set(item) - GENERATED_FIELDS
            or aspect not in GENERATED_ASPECTS[kind]
            or not isinstance(text, str)
            or not text.strip()
            or modality not in GENERATED_MODALITIES
            or not ids
            or any(not isinstance(q, str) or q not in quotes for q in ids)
            or len(out) >= MAX_CLAIMS
        ):
            rejected += 1
            continue
        stood_on = [quotes[q] for q in ids]
        final: ProfileModality = modality
        if modality == "asserted" and all(q.modality != "asserted" for q in stood_on):
            final = "historical" if any(q.modality == "historical" for q in stood_on) else "hypothesis"
        sources = [q.source for q in stood_on if q.source is not None]
        out.append(
            ProfileClaimInfo(
                claim_id=f"g{len(out) + 1}",
                aspect=aspect,
                text=" ".join(text.split())[:CLAIM_CHARS],
                modality=final,
                source=sources[0],
                evidence=sources,
                generated=True,
            )
        )
    return out, rejected


def _generated_profile(
    base: ProfileInfo, claims: list[ProfileClaimInfo], rejected: int, generator: str
) -> ProfileInfo:
    """`llm/1`: the model's validated claims replace the extractive quotes; the declared edges and the experimental
    signals stay as they are (graph facts are never written by a model); a required aspect no asserted claim states
    is a gap. Same manifest: the model read nothing the extractive build did not."""
    kept = [c for c in base.claims if c.source is None or c.source.kind != "quote"]
    kept = [c for c in kept if c.aspect != "gap"]
    present = {c.aspect for c in claims if c.modality == "asserted"}
    gaps = [a for a in REQUIRED[base.kind] if a not in present]
    all_claims = claims + kept
    all_claims += [
        ProfileClaimInfo(
            claim_id=f"gap{i + 1}",
            aspect="gap",
            text=f"Модель не нашла в цитатах утверждения об аспекте {a}.",
            modality="unknown",
        )
        for i, a in enumerate(gaps)
    ]
    body = json.dumps(
        {
            "base": base.artifact_revision,
            "claims": [c.model_dump() for c in all_claims],
            "algorithm": GENERATED_ALGORITHM,
            "generator": generator,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return base.model_copy(
        update={
            "algorithm": GENERATED_ALGORITHM,
            "claims": all_claims,
            "gaps": gaps,
            "state": "incomplete" if gaps else "usable",
            "artifact_revision": hashlib.sha256(body.encode()).hexdigest()[:16],
            "generator": generator,
            "rejected_claims": rejected,
        }
    )


def _names_whole(name: str, text: str) -> bool:
    return bool(name) and re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text) is not None


def still_visible(
    profile: ProfileInfo, snapshot: KnowledgeSnapshot | None, actuality: ActualityStore | None = None
) -> bool:
    """Every document the profile READ is still visible to the reader at the same revision and, with the assessments'
    store, has the same analyst assessment it was built with (M14.1 SM-01) — fail-closed."""
    if snapshot is None:
        return False
    for entry in profile.manifest:
        doc = snapshot.get(entry.document_id)
        if doc is None or doc.revision != entry.revision:
            return False
        if actuality is not None:
            found = actuality.get(entry.document_id)
            now = (
                (found.status, found.assessed_revision, found.version)
                if found is not None
                else (None, None, None)
            )
            if now != (entry.actuality, entry.assessed_revision, entry.actuality_version):
                return False
    return True
