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
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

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
from app.services.entity_graph import EntityGraph, EntityRelation

ALGORITHM = "extractive/1"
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
EDGE_MODALITY: dict[str, ProfileModality] = {
    "verified": "asserted",
    "declared": "hypothesis",
    "deprecated": "historical",
}
SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


@dataclass(frozen=True)
class Subject:
    profile_id: str
    kind: ProfileKind
    subject_ref: str
    label: str
    core: tuple[str, ...] = ()  # domains: the documents of the experimental scope (R5 §3.3), at most MAX_DOCS
    names: tuple[str, ...] = ()  # domains: the labels people gave the experimental scope (mention match only)
    contrast: tuple[str, ...] = ()  # domains: neighbouring scopes — navigation, never evidence


SUBJECTS: tuple[Subject, ...] = (
    Subject("derived:system:SYS-ARIS", "system", "ent:system:SYS-ARIS", "ARIS"),
    Subject("derived:system:SYS-CATIA", "system", "ent:system:SYS-CATIA", "CATIA"),
    Subject("derived:system:SYS-CAT", "system", "ent:system:SYS-CAT", "Data Catalog"),
    Subject(
        "derived:domain:process-metadata",
        "domain",
        "exp:domain:process-metadata",
        "Процессные метаданные",
        core=(
            "DEMO-SRC-002",
            "DEMO-INT-001",
            "DEMO-INT-002",
            "DEMO-INT-003",
            "DEMO-INT-013",
            "DEMO-SEM-002",
            "DEMO-SEM-005",
            "DEMO-SEM-009",
        ),
        names=("процессные метаданные", "метаданные процессов", "process metadata"),
        contrast=("derived:domain:product-structure",),
    ),
    Subject(
        "derived:domain:product-structure",
        "domain",
        "exp:domain:product-structure",
        "Структура изделий",
        core=("DEMO-SRC-003", "DEMO-INT-004", "DEMO-INT-005", "DEMO-SEM-003", "DEMO-SEM-010"),
        names=("структура изделий", "метаданные изделий", "product structure"),
        contrast=("derived:domain:process-metadata",),
    ),
    Subject(
        "derived:domain:reference-master-data",
        "domain",
        "exp:domain:reference-master-data",
        "Справочники и мастер-данные",
        core=("DEMO-SRC-004", "DEMO-SRC-005", "DEMO-SRC-006", "DEMO-INT-006", "DEMO-INT-007", "DEMO-SEM-008"),
        names=("справочники и мастер-данные", "мастер-данные", "master data", "reference data"),
        contrast=("derived:domain:process-metadata", "derived:domain:product-structure"),
    ),
)
BY_ID: dict[str, Subject] = {s.profile_id: s for s in SUBJECTS}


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


class _Builder:
    def __init__(self, subject: Subject, snapshot: KnowledgeSnapshot, egraph: EntityGraph) -> None:
        self.subject = subject
        self.snapshot = snapshot
        self.egraph = egraph
        self.read: dict[str, DocumentRecord] = {}
        self.claims: list[ProfileClaimInfo] = []

    def _read(self, doc_ids: list[str]) -> None:
        for doc_id in doc_ids:
            if len(self.read) >= MAX_DOCS:
                return
            doc = self.snapshot.get(doc_id)
            if doc is not None and doc.id not in self.read:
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

    def _sections(self, docs: list[DocumentRecord]) -> None:
        for doc in docs:
            if (
                doc.status != DocStatus.approved
            ):  # drafts never raise a status; deprecated is not a current rule
                continue
            for prefix, aspect in SECTION_ASPECTS:
                section = next((s for s in doc.sections if s.heading.casefold().startswith(prefix)), None)
                if section is None or not section.text.strip():
                    continue
                self._add(
                    aspect,
                    _lead(section.text),
                    "asserted",
                    ProfileSourceInfo(
                        kind="quote", document_id=doc.id, revision=doc.revision, section=section.heading
                    ),
                )

    def _name(self, entity_id: str) -> str:
        ent = self.egraph.entities.get(entity_id)
        return ent.canonical_name if ent else entity_id

    def _edges(self, relations: list[EntityRelation]) -> None:
        for rel in sorted(relations, key=lambda r: r.id):
            declared = sorted({e.document_id for e in rel.evidence if e.document_id in self.read})
            if not declared:
                continue  # the declaration was not read for this profile (cap): not used
            text = f"{self._name(rel.subject_id)} — {PREDICATE_LABELS.get(rel.predicate, rel.predicate)} — "
            self._add(
                "typical_relation",
                text + self._name(rel.object_id),
                EDGE_MODALITY.get(rel.status, "hypothesis"),
                ProfileSourceInfo(kind="edge", edge_id=rel.id, declared_in=declared),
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
        present = {c.aspect for c in self.claims}
        gaps = [a for a in REQUIRED[self.subject.kind] if a not in present]
        for aspect in gaps:
            self._add("gap", f"В доступных документах не найдено: {aspect}.", "unknown", None)
        return gaps

    def system(self) -> ProfileInfo | None:
        ent = self.egraph.entities.get(self.subject.subject_ref)
        if ent is None:
            return None
        declaring = [r.document_id for r in ent.provenance]
        relations = [*self.egraph.out_adj.get(ent.id, []), *self.egraph.in_adj.get(ent.id, [])]
        touching = sorted({e.document_id for r in relations for e in r.evidence} - set(declaring))
        self._read(declaring + touching)
        own = [self.read[d] for d in declaring if d in self.read]
        self._sections(own)
        self._edges(relations)
        if ent.aliases and own:
            self._add(
                "alias_signal",
                "Другие названия: " + ", ".join(ent.aliases),
                "hypothesis",
                ProfileSourceInfo(kind="metadata", document_id=own[0].id, revision=own[0].revision),
                experimental=True,
            )
        self._tags(own)
        return self._finish(self.subject.label if not ent.canonical_name else ent.canonical_name)

    def domain(self) -> ProfileInfo | None:
        self._read(list(self.subject.core[:MAX_DOCS]))
        if not self.read:
            return None
        docs = list(self.read.values())
        self._sections(docs)
        self._tags(docs)
        for other in self.subject.contrast:
            self._add("contrast", f"Смежная область: {BY_ID[other].label}", "hypothesis", None)
        return self._finish(self.subject.label)

    def _finish(self, label: str) -> ProfileInfo:
        gaps = self._gaps()
        manifest = [ProfileManifestEntry(document_id=d.id, revision=d.revision) for d in self.read.values()]
        body = json.dumps(
            {
                "manifest": [m.model_dump() for m in manifest],
                "claims": [c.model_dump() for c in self.claims],
                "algorithm": ALGORITHM,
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
            claims=self.claims,
            gaps=gaps,
            manifest=manifest,
        )


def build_profile(subject: Subject, snapshot: KnowledgeSnapshot, egraph: EntityGraph) -> ProfileInfo | None:
    """The profile as THIS snapshot gives it; None — the reader cannot see the subject (no trace of it)."""
    builder = _Builder(subject, snapshot, egraph)
    return builder.system() if subject.kind == "system" else builder.domain()


def _inputs(subject: Subject, snapshot: KnowledgeSnapshot, egraph: EntityGraph) -> str:
    """A cheap key of everything a build of this subject would read (ids, revisions, statuses) — no claims built."""
    rel_parts: list[str] = []
    if subject.kind == "system":
        ent = egraph.entities.get(subject.subject_ref)
        if ent is None:
            return ""
        rels = [*egraph.out_adj.get(ent.id, []), *egraph.in_adj.get(ent.id, [])]
        doc_ids = [r.document_id for r in ent.provenance]
        doc_ids += sorted({e.document_id for r in rels for e in r.evidence})
        rel_parts = sorted(f"{r.id}:{r.status}" for r in rels)
    else:
        doc_ids = list(subject.core)
    parts = []
    for doc_id in doc_ids:
        doc = snapshot.get(doc_id)
        parts.append(f"{doc_id}@{doc.revision}:{doc.status.value}" if doc else f"{doc_id}@-")
    return hashlib.sha256("|".join(parts + rel_parts).encode()).hexdigest()


class ProfileStore:
    """Bounded in-memory cache of built profiles, keyed by the reader-visible inputs (never by subject id alone)."""

    def __init__(self, size: int = CACHE_SIZE) -> None:
        self._size = size
        self._cache: OrderedDict[tuple[str, str, str], ProfileInfo | None] = OrderedDict()
        self.builds = 0

    def get(self, subject: Subject, snapshot: KnowledgeSnapshot, egraph: EntityGraph) -> ProfileInfo | None:
        key = (subject.profile_id, _inputs(subject, snapshot, egraph), ALGORITHM)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        profile = build_profile(subject, snapshot, egraph)
        self.builds += 1
        self._cache[key] = profile
        if len(self._cache) > self._size:
            self._cache.popitem(last=False)
        return profile

    def all(self, snapshot: KnowledgeSnapshot, egraph: EntityGraph) -> list[ProfileListItem]:
        items: list[ProfileListItem] = []
        for subject in SUBJECTS:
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


def mentioned(question: str, egraph: EntityGraph) -> list[Subject]:
    """The subjects a question names: a system by the reader's own entity labels (resolved, never guessed), a domain
    by the labels people gave the experimental scope. At most MAX_PER_ANSWER, in the order of the text."""
    found: list[Subject] = []
    for label in graph_ops.mentioned_labels(egraph, question):
        for ent_id in egraph.by_label.get(normalize_label(label), []):
            subject = next((s for s in SUBJECTS if s.subject_ref == ent_id), None)
            if (
                subject is not None
                and subject not in found
                and len(egraph.by_label[normalize_label(label)]) == 1
            ):
                found.append(subject)
    text = normalize_label(question)
    for subject in SUBJECTS:
        if (
            subject.kind == "domain"
            and subject not in found
            and any(normalize_label(n) in text for n in subject.names)
        ):
            found.append(subject)
    return found[:MAX_PER_ANSWER]


def still_visible(profile: ProfileInfo, snapshot: KnowledgeSnapshot | None) -> bool:
    """Every document the profile READ is still visible to the reader at the same revision (fail-closed)."""
    if snapshot is None:
        return False
    for entry in profile.manifest:
        doc = snapshot.get(entry.document_id)
        if doc is None or doc.revision != entry.revision:
            return False
    return True
