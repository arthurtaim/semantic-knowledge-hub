"""M9 entity knowledge graph (docs/ENTITY_GRAPH.md): typed domain entities and typed relations projected from the
`entities:` / `entity_relations:` declarations of the reader's snapshot — the same snapshot (and generation) the
catalog, the FTS index and the document graph serve.

* Pure and deterministic: the same snapshot gives the same ids, entities, relations and evidence (EG-02).
* Nothing is inferred: an entity exists only where a document declares it; a relation only where a document declares
  it AND both endpoints resolve to exactly one declared entity of a kind the predicate allows. Everything else is a
  diagnostic (unresolved / ambiguous / domain-range), never a partial or implicit fact (EG-05).
* Status follows the sources: approved → `verified`, draft / in_review → `declared`, deprecated → `deprecated`; an
  edge keeps every supporting evidence independently and is never better than its endpoints (EG-03).
* ACL by construction: built from the reader's snapshot only, so a hidden document contributes nothing (EG-06).
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import logging
import math
import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Literal

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.entities import (
    ONTOLOGY_VERSION,
    EntityKind,
    entity_id,
    locate_quote,
    normalize_label,
    predicate_allows,
    whole_quote_span,
)
from app.domain.headings import atx_headings
from app.domain.linear_scan import Scanner
from app.domain.models import DocStatus, DocumentRecord, UserContext
from app.errors import ApiError
from app.services.graph import ReaderScopes

if TYPE_CHECKING:
    from app.services.knowledge import KnowledgeService

logger = logging.getLogger("skh.entity_graph")

EntityStatus = Literal["verified", "declared", "deprecated"]
STATUS_RANK: dict[str, int] = {"verified": 2, "declared": 1, "deprecated": 0}


_RANK_STATUS: dict[int, EntityStatus] = {2: "verified", 1: "declared", 0: "deprecated"}


def status_of(doc: DocumentRecord) -> EntityStatus:
    if doc.status == DocStatus.approved:
        return "verified"
    if doc.status == DocStatus.deprecated:
        return "deprecated"
    return "declared"


def _best(statuses: list[EntityStatus]) -> EntityStatus:
    return max(statuses, key=lambda s: STATUS_RANK[s])


def _worst(statuses: list[EntityStatus]) -> EntityStatus:
    return min(statuses, key=lambda s: STATUS_RANK[s])


@dataclass(frozen=True)
class EvidenceRef:
    """Where a fact is declared: the document, its revision, the frontmatter field and — when the declaration
    carries a quote — the exact span of the body (offsets, section, excerpt and its sha256)."""

    document_id: str
    revision: str
    status: str  # the document's status
    field: str  # "entities[0]" | "entity_relations[2]"
    path: str
    section: str | None = None
    start_offset: int | None = None
    end_offset: int | None = None
    excerpt: str | None = None
    snippet_hash: str | None = None
    source_type: str = "document"


@dataclass(frozen=True)
class Entity:
    id: str
    kind: str
    key: str
    canonical_name: str
    aliases: tuple[str, ...]
    normalized_key: str
    status: EntityStatus
    description: str | None
    scope: str | None
    synthetic: bool
    provenance: tuple[EvidenceRef, ...]
    ontology_version: str = ONTOLOGY_VERSION
    # (document id, frontmatter field, declared name) of every declaration: the name a reader's request shows comes
    # from the best ADMITTED declaration, which need not be the lead one (M14.1 SA5)
    names: tuple[tuple[str, str, str], ...] = ()


@dataclass(frozen=True)
class EntityRelation:
    id: str
    subject_id: str
    predicate: str
    object_id: str
    status: EntityStatus
    evidence: tuple[EvidenceRef, ...]


@dataclass(frozen=True)
class GraphDiagnostic:
    code: (
        str  # unresolved_reference | ambiguous_reference | domain_range_violation | entity_name_conflict |
        # entity_key_kind_conflict | entity_key_alias_conflict | …
    )
    severity: Literal["error", "warning"]
    message: str
    document_id: str | None = None
    field: str | None = None
    label: str | None = (
        None  # the reference as the reader's own document wrote it (a relation id for a contradiction)
    )
    candidates: tuple[str, ...] = ()
    # every document the message names (DEF-16): a projection restricted to fewer documents drops the diagnostic
    sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class DocRef:
    """A source document as the reader's snapshot knows it. The provenance fields are document facts only — the
    owner and dates from its metadata, the time of its source revision and the link to that revision on the
    configured GitLab host — never guessed; what the snapshot does not hold (creation time) is not shown (DEF-19).
    The approving MR is not stored here: the API adds it per request on an exact revision match (R-7,
    `ProposalService.merged_approvals`), so the cached projection never carries a stale one. Not part of the
    projection's fingerprint."""

    id: str
    title: str
    status: str
    revision: str
    path: str
    owner: str | None = None
    version: str | None = None  # the human MAJOR.MINOR version from the front matter
    reviewed_at: date | None = None  # front matter `reviewed_at`
    metadata_updated_at: date | None = None  # front matter `updated_at` (the catalog's «Обновлён»)
    updated_at: datetime | None = None  # time of the source revision (commit date / file mtime)
    web_url: str | None = None  # this revision in GitLab (validated host), if any


def doc_ref(doc: DocumentRecord) -> DocRef:
    return DocRef(
        doc.id,
        doc.title,
        doc.status.value,
        doc.revision,
        doc.path,
        owner=doc.owner,
        version=doc.version,
        reviewed_at=doc.reviewed_at,
        metadata_updated_at=doc.metadata_updated_at,
        updated_at=doc.updated_at,
        web_url=doc.web_url,
    )


@dataclass
class EntityGraph:
    generation: str
    entities: dict[str, Entity]
    relations: list[EntityRelation]
    diagnostics: list[GraphDiagnostic]
    documents: dict[str, DocRef]
    ontology_version: str = ONTOLOGY_VERSION
    stale: bool = False  # served from the last healthy projection after a failed rebuild
    by_key: dict[str, list[str]] = field(default_factory=dict, compare=False)
    by_label: dict[str, list[str]] = field(default_factory=dict, compare=False)
    out_adj: dict[str, list[EntityRelation]] = field(default_factory=dict, compare=False)
    in_adj: dict[str, list[EntityRelation]] = field(default_factory=dict, compare=False)
    _triples: dict[tuple[str, str, str], EntityRelation] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        for ent in self.entities.values():
            self.by_key.setdefault(ent.key.casefold(), []).append(ent.id)
            # one entry per entity and label: its own labels collapse to a set first (M14.1 PF-06 — a membership test
            # on the growing list made N same-named entities O(N²))
            for norm in {normalize_label(label) for label in (ent.canonical_name, *ent.aliases, ent.key)}:
                self.by_label.setdefault(norm, []).append(ent.id)
        for rel in self.relations:
            self.out_adj.setdefault(rel.subject_id, []).append(rel)
            self.in_adj.setdefault(rel.object_id, []).append(rel)
            self._triples[(rel.subject_id, rel.predicate, rel.object_id)] = rel

    def relation(self, subject_id: str, predicate: str, object_id: str) -> EntityRelation | None:
        return self._triples.get((subject_id, predicate, object_id))

    def resolve(self, label: str) -> tuple[Literal["resolved", "ambiguous", "unknown"], list[str]]:
        """The projection's own rule over its entities (DEF-01): an exact key (case-insensitive) wins unless a name or
        alias of an entity of a BETTER status says otherwise; then names, aliases and keys, where only the best status
        competes. Several matches of that status are `ambiguous` — a draft or deprecated key never resolves a label
        that an approved name or alias already claims, nor breaks a tie between approved entities."""

        def rank(ent_id: str) -> int:
            return STATUS_RANK[self.entities[ent_id].status]

        keyed = self.by_key.get(label.strip().casefold(), [])
        labelled = self.by_label.get(normalize_label(label), [])
        named = [i for i in labelled if i not in keyed]
        hits = keyed if keyed and not (named and max(map(rank, named)) > max(map(rank, keyed))) else labelled
        if not hits:
            return "unknown", []
        best = max(map(rank, hits))
        ids = sorted(i for i in hits if rank(i) == best)
        return ("resolved" if len(ids) == 1 else "ambiguous"), ids

    def fingerprint(self) -> str:
        payload = {
            "ontology": self.ontology_version,
            "entities": [asdict(self.entities[k]) for k in sorted(self.entities)],
            "relations": [asdict(r) for r in self.relations],
            # `sources` only when set: the fingerprint of a graph without contradictions is unchanged (DEF-16)
            "diagnostics": [
                {k: v for k, v in asdict(d).items() if k != "sources" or v} for d in self.diagnostics
            ],
        }
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _section_of(body: str, offset: int) -> str | None:
    """The heading the offset stands under; linear in the body (PRE-02: no backtracking expression)."""
    section = None
    for start, heading in atx_headings(body):
        if start > offset:
            break
        section = heading.text
    return section


QuoteProblem = Literal["entity_quote_crosses_sentence", "entity_quote_negated"]
# Key-shaped tokens (RULE-NOT-NULL-ID) are masked before looking for a negation: «NOT» inside a key is not one.
_KEY_TOKEN_RE = re.compile(r"(?<![\w-])[A-Z0-9]+(?:[-_.][A-Z0-9]+)+(?![\w-])")


def _occurrences(text: str, labels: tuple[str, ...]) -> list[tuple[int, int]]:
    """Every whole-word mention of any of `labels` in `text` (offsets of `text`)."""
    spans: set[tuple[int, int]] = set()
    for label in dict.fromkeys(labels):
        pattern = _label_pattern(label) if label else None
        if pattern is not None:
            spans.update(m.span() for m in pattern.finditer(text))
    return sorted(spans)


def _quote_problem(
    body: str,
    sentences: list[tuple[int, int]],
    span: tuple[int, int],
    predicate: str,
    subject_labels: tuple[str, ...] = (),
    object_labels: tuple[str, ...] = (),
) -> QuoteProblem | None:
    """The M10 rule for an evidence quote (DEF-27, audit O-12, post-audit R-5), applied to a declaration's quote:
    * one sentence — a quote glued across a sentence end («X writes reports. Y …», also «.)», «."», «.»», «…») is not
      evidence of anything;
    * no negation — when the quote's sentence denies the declared relation («X не записывает в Y», «Неверно, что X
      записывает в Y», «X doesn't write into Y», «X is not writing into Y», «Y is not written by X», «X stopped writing
      into Y», «X перестал писать в Y»), the document contradicts its own declaration. The general clause check needs
      no cue: the negation between / before the two declared names (`subject_labels`, `object_labels`) and the
      predicate it governs decide; when the sentence names only one end, a negation of the quote's own clause that
      governs the declared predicate («Y is not written by it»). A negation that governs no predicate word is a bound
      or a property («не ниже 98 %», «is not null»), not a denial. Sentences and the clause rule are M10's own
      (relationship_discovery.extract)."""
    # imported here: the extraction module imports this one (EntityGraph)
    from app.services.relationship_discovery.extract import statement_denied

    sentence = next(((a, b) for a, b in sentences if a <= span[0] and span[1] <= b), None)
    if sentence is None:
        return "entity_quote_crosses_sentence"
    raw = body[sentence[0] : sentence[1]]
    if statement_denied(
        raw,
        predicate,
        _occurrences(raw, subject_labels),
        _occurrences(raw, object_labels),
        [m.span() for m in _KEY_TOKEN_RE.finditer(raw)],
        quote=(span[0] - sentence[0], span[1] - sentence[0]),
    ):
        return "entity_quote_negated"
    return None


_BLOCKQUOTE_RE = re.compile(r"^([ \t]*)(>+)")


def _sentences_of(body: str) -> list[tuple[int, int]]:
    """M10's sentence spans of the body. The «>» of a wrapped blockquote line continues the paragraph above it (M10
    alone would read it as a new block), so it is blanked first — same length, offsets unchanged."""
    from app.services.relationship_discovery.extract import _sentences

    lines = body.split("\n")
    previous = False
    for i, line in enumerate(lines):
        match = _BLOCKQUOTE_RE.match(line)
        quoted = match is not None and bool(line[match.end() :].strip())
        if match is not None and quoted and previous:
            lines[i] = match.group(1) + " " * len(match.group(2)) + line[match.end() :]
        previous = quoted
    return _sentences("\n".join(lines))


def _evidence(doc: DocumentRecord, field_name: str, span: tuple[int, int] | None) -> EvidenceRef:
    if span is None:
        return EvidenceRef(doc.id, doc.revision, doc.status.value, field_name, doc.path)
    start, end = span
    excerpt = doc.body[start:end]
    return EvidenceRef(
        doc.id,
        doc.revision,
        doc.status.value,
        field_name,
        doc.path,
        section=_section_of(doc.body, start),
        start_offset=start,
        end_offset=end,
        excerpt=excerpt,
        snippet_hash=hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
    )


_MARKUP_QUOTES = re.compile(r"[`«»\"'“”„]")
_YO = "еёЕЁ"


def _label_pattern(label: str) -> re.Pattern[str] | None:
    """A label as a whole word of the ORIGINAL text: word boundaries that also treat «-» as part of a word (as M10
    does: «ARI» is not in «PARIS-DEMO» or «ARI-X»), any whitespace between its words, case and «ё»/«е» ignored."""
    words = _MARKUP_QUOTES.sub("", label).split()
    if not words:
        return None
    parts = ["".join(f"[{_YO}]" if c in _YO else re.escape(c) for c in w) for w in words]
    return re.compile(r"(?<![\w-])" + r"\s+".join(parts) + r"(?![\w-])", re.IGNORECASE)


def _mention(doc: DocumentRecord, field_name: str, labels: tuple[str, ...]) -> EvidenceRef:
    """Provenance of an entity declaration: the field, plus the first whole-word mention of its name / key in the
    body. Offsets index the original body (never a case-folded copy, whose length may differ: «ß» → «ss»), so the
    excerpt and its hash are exactly the text at those offsets (DEF-43)."""
    for label in labels:
        pattern = _label_pattern(label) if label else None
        match = pattern.search(doc.body) if pattern else None
        if match is not None:
            start, end = match.span()
            excerpt = doc.body[start:end]
            return EvidenceRef(
                doc.id,
                doc.revision,
                doc.status.value,
                field_name,
                doc.path,
                section=_section_of(doc.body, start),
                start_offset=start,
                end_offset=end,
                excerpt=excerpt,
                snippet_hash=hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
            )
    return EvidenceRef(doc.id, doc.revision, doc.status.value, field_name, doc.path)


def build_entity_graph(snapshot: KnowledgeSnapshot, generation: str) -> EntityGraph:
    docs = sorted(snapshot.documents.values(), key=lambda d: d.id)
    diagnostics: list[GraphDiagnostic] = []
    # 1. entities: one per (kind, key); every declaring document is a provenance ref
    declared: dict[str, list[tuple[DocumentRecord, int]]] = {}
    for doc in docs:
        for decl in doc.entities:
            declared.setdefault(entity_id(decl.kind, decl.key), []).append((doc, decl.index))
    entities: dict[str, Entity] = {}
    for ent_id in sorted(declared):
        sources = declared[ent_id]
        decls = [next(e for e in d.entities if e.index == i) for d, i in sources]
        ranked = sorted(
            zip(sources, decls, strict=True), key=lambda x: (-STATUS_RANK[status_of(x[0][0])], x[0][0].id)
        )
        (lead_doc, _), lead = ranked[0]
        top = STATUS_RANK[status_of(lead_doc)]
        # aliases, description and scope only from declarations of the best status: a draft never reshapes a verified row
        shown = [d for (doc, _), d in ranked if STATUS_RANK[status_of(doc)] == top]
        names = {d.name for d in decls}
        if len(names) > 1:
            diagnostics.append(
                GraphDiagnostic(
                    "entity_name_conflict",
                    "warning",
                    f"Сущность {lead.key} названа по-разному: {', '.join(sorted(names))}; показано «{lead.name}».",
                    document_id=lead_doc.id,
                    field=f"entities[{lead.index}]",
                )
            )
        aliases = tuple(dict.fromkeys(a for d in shown for a in d.aliases if a not in names))
        entities[ent_id] = Entity(
            id=ent_id,
            kind=lead.kind.value,
            key=lead.key,
            canonical_name=lead.name,
            aliases=aliases,
            normalized_key=normalize_label(lead.key),
            status=_best([status_of(d) for d, _ in sources]),
            description=next((d.description for d in shown if d.description), None),
            scope=next((d.scope for d in shown if d.scope), None),
            synthetic=any(d.synthetic or d.is_demo for d, _ in sources),
            provenance=tuple(
                _mention(doc, f"entities[{decl.index}]", (decl.name, decl.key))
                for (doc, _), decl in sorted(zip(sources, decls, strict=True), key=lambda x: x[0][0].id)
            ),
            names=tuple(
                (doc.id, f"entities[{decl.index}]", decl.name)
                for (doc, _), decl in sorted(zip(sources, decls, strict=True), key=lambda x: x[0][0].id)
            ),
        )
    keys: dict[str, list[str]] = {}
    for ent in entities.values():
        keys.setdefault(ent.key.casefold(), []).append(ent.id)
    for key_ids in keys.values():
        if len(key_ids) > 1:
            diagnostics.append(
                GraphDiagnostic(
                    "entity_key_kind_conflict",
                    "warning",
                    f"Ключ {entities[key_ids[0]].key} объявлен для разных видов сущностей.",
                    candidates=tuple(sorted(key_ids)),
                )
            )
    key_rank: dict[str, dict[str, int]] = {}
    label_rank: dict[str, dict[str, int]] = {}
    name_rank: dict[str, dict[str, int]] = {}  # names and aliases only, without keys
    key_declarers: dict[str, list[DocumentRecord]] = {}
    for ent_id, sources in declared.items():
        for doc, index in sources:
            decl = next(e for e in doc.entities if e.index == index)
            rank = STATUS_RANK[status_of(doc)]
            hits = key_rank.setdefault(decl.key.casefold(), {})
            hits[ent_id] = max(hits.get(ent_id, -1), rank)
            key_declarers.setdefault(decl.key.casefold(), []).append(doc)
            for label in (decl.key, decl.name, *decl.aliases):
                hits = label_rank.setdefault(normalize_label(label), {})
                hits[ent_id] = max(hits.get(ent_id, -1), rank)
            for label in (decl.name, *decl.aliases):
                hits = name_rank.setdefault(normalize_label(label), {})
                hits[ent_id] = max(hits.get(ent_id, -1), rank)

    def better_named(label: str, by_key: dict[str, int]) -> dict[str, int]:
        """Entities whose name or alias equals ``label`` and whose declarations outrank every key match (DEF-01)."""
        best_key = max(by_key.values())
        named = name_rank.get(normalize_label(label), {})
        return {i: r for i, r in named.items() if i not in by_key and r > best_key}

    # A key that collides with another entity's name or alias: said out loud, whichever side wins.
    for key_cf, by_key in sorted(key_rank.items()):
        named = {i: r for i, r in name_rank.get(normalize_label(key_cf), {}).items() if i not in by_key}
        if not named:
            continue
        key_ids = sorted(by_key)
        key_label = entities[key_ids[0]].key
        declarer = min(key_declarers[key_cf], key=lambda d: (-STATUS_RANK[status_of(d)], d.id))
        if max(named.values()) > max(by_key.values()):
            message = (
                f"Ключ {key_label} совпадает с названием или псевдонимом сущности лучшего статуса "
                f"({', '.join(sorted(named))}); ссылки «{key_label}» разрешаются на неё, а не на этот ключ."
            )
        else:
            message = (
                f"Ключ {key_label} совпадает с названием или псевдонимом другой сущности "
                f"({', '.join(sorted(named))}); ссылки «{key_label}» разрешаются на ключ."
            )
        diagnostics.append(
            GraphDiagnostic(
                "entity_key_alias_conflict",
                "warning",
                message,
                document_id=declarer.id,
                label=key_label,
                candidates=tuple(sorted({*key_ids, *named})),
            )
        )

    def pick(hits: dict[str, int]) -> tuple[str, list[str], int]:
        """The best-status matches only: a draft homonym or alias never competes with an approved declaration."""
        if not hits:
            return "unknown", [], -1
        best = max(hits.values())
        ids = sorted(i for i, r in hits.items() if r == best)
        return ("resolved" if len(ids) == 1 else "ambiguous"), ids, best

    def resolve(doc: DocumentRecord, label: str) -> tuple[str, list[str], int]:
        by_key = key_rank.get(label.strip().casefold())
        # an exact key wins only if no name or alias of a better status says otherwise: a draft or deprecated key
        # never re-points a reference that an approved alias already resolves (DEF-01)
        if by_key and not better_named(label, by_key):
            return pick(by_key)
        local = sorted(
            {
                entity_id(e.kind, e.key)
                for e in doc.entities
                if normalize_label(label) in {normalize_label(x) for x in (e.name, *e.aliases)}
            }
        )
        if len(local) == 1:
            return "resolved", local, STATUS_RANK[status_of(doc)]
        return pick(label_rank.get(normalize_label(label), {}))

    # 2. relations: endpoints must resolve to one entity each and fit the predicate's domain / range
    support: dict[tuple[str, str, str], list[tuple[DocumentRecord, EvidenceRef, EntityStatus]]] = {}
    sentences: dict[str, list[tuple[int, int]]] = {}
    for doc in docs:
        for rel in doc.entity_relations:
            where = f"entity_relations[{rel.index}]"
            ends: list[str] = []
            ranks: list[int] = []
            for label in (rel.subject, rel.object):
                state, ids, rank = resolve(doc, label)
                if state == "resolved":
                    ends.append(ids[0])
                    ranks.append(rank)
                    continue
                diagnostics.append(
                    GraphDiagnostic(
                        "ambiguous_reference" if state == "ambiguous" else "unresolved_reference",
                        "error",
                        (
                            f"«{label}» соответствует нескольким сущностям — укажите ключ."
                            if state == "ambiguous"
                            else f"Сущность «{label}» не объявлена ни в одном доступном документе."
                        ),
                        document_id=doc.id,
                        field=where,
                        label=label,
                        candidates=tuple(ids),
                    )
                )
            if len(ends) != 2:
                continue
            subject, obj = entities[ends[0]], entities[ends[1]]
            if not predicate_allows(rel.predicate, EntityKind(subject.kind), EntityKind(obj.kind)):
                diagnostics.append(
                    GraphDiagnostic(
                        "domain_range_violation",
                        "error",
                        f"Связь «{rel.predicate.value}» недопустима: {subject.kind} → {obj.kind}.",
                        document_id=doc.id,
                        field=where,
                    )
                )
                continue
            if subject.id == obj.id:
                diagnostics.append(
                    GraphDiagnostic(
                        "self_entity_relation",
                        "error",
                        f"«{rel.subject}» и «{rel.object}» — одна и та же сущность.",
                        document_id=doc.id,
                        field=where,
                    )
                )
                continue
            located = locate_quote(rel.quote, doc.body) if rel.quote else None
            span = whole_quote_span(doc.body, located) if located else None
            problem = None
            if span is not None:
                if doc.id not in sentences:
                    sentences[doc.id] = _sentences_of(doc.body)
                problem = _quote_problem(
                    doc.body,
                    sentences[doc.id],
                    span,
                    rel.predicate.value,
                    (rel.subject, subject.key, subject.canonical_name, *subject.aliases),
                    (rel.object, obj.key, obj.canonical_name, *obj.aliases),
                )
            if problem == "entity_quote_negated":
                diagnostics.append(
                    GraphDiagnostic(
                        problem,
                        "error",
                        f"Цитата отрицает связь «{rel.predicate.value}»: документ противоречит своему объявлению, "
                        "связь не добавлена в граф.",
                        document_id=doc.id,
                        field=where,
                        candidates=(subject.id, obj.id),
                    )
                )
                continue
            if problem == "entity_quote_crosses_sentence":
                # the reviewed declaration stands (a quote is optional), the glued quote is never shown as evidence
                span = None
                diagnostics.append(
                    GraphDiagnostic(
                        problem,
                        "warning",
                        f"Цитата связи «{rel.predicate.value}» захватывает больше одного предложения и не показана "
                        "как доказательство: укажите цитату из одного предложения.",
                        document_id=doc.id,
                        field=where,
                        candidates=(subject.id, obj.id),
                    )
                )
            # the evidence counts no better than the declarations its endpoints were resolved through
            effective = _RANK_STATUS[min([STATUS_RANK[status_of(doc)], *ranks])]
            support.setdefault((subject.id, rel.predicate.value, obj.id), []).append(
                (doc, _evidence(doc, where, span), effective)
            )
    relations: list[EntityRelation] = []
    for (subject_id, predicate, object_id), items in sorted(support.items()):
        evidence = tuple(ev for _, ev, _ in sorted(items, key=lambda x: (x[0].id, x[1].field)))
        status = _worst(
            [
                _best([effective for _, _, effective in items]),
                entities[subject_id].status,
                entities[object_id].status,
            ]
        )
        relations.append(
            EntityRelation(
                id=f"rel:{subject_id}>{predicate}>{object_id}",
                subject_id=subject_id,
                predicate=predicate,
                object_id=object_id,
                status=status,
                evidence=evidence,
            )
        )
    documents = {d.id: doc_ref(d) for d in docs}
    graph = EntityGraph(generation, entities, relations, diagnostics, documents)
    graph.diagnostics.extend(_contradictions(graph, docs))
    return graph


# Deterministic bounds only (input size, names per sentence): no deadline, so the projection stays reproducible.
_CONTRADICTION_BOUNDS_DEADLINE = math.inf


# Two names further apart than this are never paired by the rules: at most MAX_GAP (160) characters between them, plus
# the first name itself (a declaration name is at most 200 characters).
_NEAR = 160 + 200

# A length shared by more needles than this is matched through the text's windows of that length (one pass per length)
# instead of one `str.find` per needle (M14.1 F-141-10: 32k names × 416 documents was ~10 s of a cold build).
_WINDOW_BUCKET = 64


def _paragraph(body: str, start: int, end: int) -> tuple[int, int]:
    """The paragraph (between blank lines) around [start, end): a span that begins at a sentence break, so M10's
    sentence splitter gives exactly the sentences it gives for the whole body."""
    lo = body.rfind("\n\n", 0, start)
    hi = body.find("\n\n", end)
    return (0 if lo < 0 else lo + 2), (len(body) if hi < 0 else hi)


def _contradictions(graph: EntityGraph, docs: list[DocumentRecord]) -> list[GraphDiagnostic]:
    """DEF-16: a VERIFIED relation whose denial stands in the text of an APPROVED document of the same snapshot
    («RULE-X не применяется к DATASET-Y») — found by M10's own negation rules (relationship_discovery.extract). A
    warning naming both sources, never a resolution: the reviewed relation stays as it is; people correct a document.

    Bounded so the projection stays cheap: a substring pass over the case-folded text finds where both ends of a
    verified relation are named close together; only those sentences — and only when they carry a negation or
    refutation word — are read by the rules. Every filter is a superset of what the rules can call a denial."""
    verified = {
        (r.subject_id, r.predicate, r.object_id): r for r in graph.relations if r.status == "verified"
    }
    if not verified:
        return []
    # imported here: the extraction module imports this one (EntityGraph)
    from app.services.relationship_discovery.extract import (
        FRAME_REFUTED_RE,
        NEGATION_RE,
        REFUTED_TAIL_RE,
        ExtractionBounds,
        Registry,
        SourceText,
        _name_spans,
        _sentences,
        extract_rules,
        statement_denied,
    )

    # the longest word of every normalized name / alias / key → the ends it may name (any word of a name is a
    # superset; the longest is the most selective)
    needles: dict[str, set[str]] = {}
    for ent_id in {e for s, _, o in verified for e in (s, o)}:
        ent = graph.entities[ent_id]
        for label in {ent.key, ent.canonical_name, *ent.aliases}:
            words = normalize_label(label).split()
            if words and len(" ".join(words)) >= 2:
                needles.setdefault(max(words, key=len), set()).add(ent_id)

    by_size: dict[int, list[str]] = {}
    for needle in needles:
        by_size.setdefault(len(needle), []).append(needle)
    big_buckets = {
        size: frozenset(bucket) for size, bucket in by_size.items() if len(bucket) > _WINDOW_BUCKET
    }

    def present(folded_text: str) -> list[str]:
        """The needles that occur in `folded_text` — exactly `needle in folded_text` for every needle (M14.1
        F-141-10), in time linear in the text: a length with many needles is read once as the text's windows of that
        length; a length with a few needles by `str.find` as before."""
        found: list[str] = []
        end = len(folded_text)
        for size, bucket in by_size.items():
            if size > end:
                continue
            many = big_buckets.get(size)
            if many is None:
                found.extend(needle for needle in bucket if needle in folded_text)
                continue
            hits = {w for w in (folded_text[i : i + size] for i in range(end - size + 1)) if w in many}
            found.extend(needle for needle in bucket if needle in hits)
        return found

    # verified pairs by their subject: a document or a sentence is checked only for the pairs whose ends it names
    # (the same pairs as a pass over every verified relation, in the relations' own order)
    order = {key: n for n, key in enumerate(verified)}
    by_subject: dict[str, list[tuple[str, str, str]]] = {}
    for key in verified:
        by_subject.setdefault(key[0], []).append(key)
    partners = {s: {o for _, _, o in keys} for s, keys in by_subject.items()}

    def both_ends(named_ids: set[str] | dict[str, list[int]]) -> bool:
        return any(o in named_ids for s in named_ids for o in partners.get(s, ()))

    denial_words: tuple[Scanner, ...] = (NEGATION_RE, REFUTED_TAIL_RE, FRAME_REFUTED_RE)
    registry: Registry | None = None
    bounds = ExtractionBounds(deadline_seconds=_CONTRADICTION_BOUNDS_DEADLINE)
    found: list[GraphDiagnostic] = []
    seen: set[tuple[str, str]] = set()
    for doc in docs:
        if doc.status != DocStatus.approved:
            continue  # status is eligibility: only an approved text contradicts a verified relation
        body = doc.body
        folded = body.casefold().replace("ё", "е")
        in_doc = present(folded)
        positions: dict[str, list[int]] = {}
        for needle in in_doc:
            ids = needles[needle]
            at = folded.find(needle)
            while at != -1:
                for ent_id in ids:
                    positions.setdefault(ent_id, []).append(at)
                at = folded.find(needle, at + 1)

        def named(folded_text: str, in_doc: list[str] = in_doc) -> set[str]:
            # a sentence is a part of this document: only a needle the document names can occur in it (its case fold
            # is a part of the document's; needles carry no «ё»)
            return {i for needle in in_doc if needle in folded_text for i in needles[needle]}

        if len(folded) != len(
            body
        ):  # a length-changing case fold («ß» → «ss»): offsets drift, read every paragraph
            spans = {_paragraph(body, 0, len(body))} if both_ends(positions) else set()
        else:
            spans = set()
            for s in positions:
                for o in partners.get(s, ()):
                    if o not in positions:
                        continue
                    theirs = sorted(positions[o])
                    for at in positions[s]:
                        near = theirs[bisect_left(theirs, at - _NEAR) : bisect_right(theirs, at + _NEAR)]
                        if near:
                            spans.add(_paragraph(body, min(at, near[0]), max(at, near[-1]) + 1))
        picked: dict[tuple[int, int], str] = {}
        for lo, hi in sorted(spans):
            for a, b in _sentences(body[lo:hi]):
                if (lo + a, lo + b) in picked:
                    continue
                text = body[lo + a : lo + b]
                ends_here = named(folded[lo + a : lo + b] if len(folded) == len(body) else text.casefold())
                if both_ends(ends_here) and any(p.search(text) for p in denial_words):
                    picked[(lo + a, lo + b)] = text
        if not picked:
            continue
        if registry is None:
            registry = Registry.from_graph(graph, document_ids=[d.id for d in docs])

        def flag(rel: EntityRelation, denial: str, doc: DocumentRecord = doc) -> None:
            if (rel.id, doc.id) in seen:
                return
            seen.add((rel.id, doc.id))
            subject, obj = graph.entities[rel.subject_id], graph.entities[rel.object_id]
            backers = sorted({e.document_id for e in rel.evidence if e.status == DocStatus.approved.value})
            excerpt = " ".join(denial.split())
            excerpt = excerpt if len(excerpt) <= 300 else excerpt[:299] + "…"
            found.append(
                GraphDiagnostic(
                    "entity_relation_contradicted",
                    "warning",
                    f"Связь {subject.key} «{rel.predicate}» {obj.key} подтверждена документом "
                    f"{', '.join(backers)}, но утверждённый документ {doc.id} её отрицает: «{excerpt}». "
                    "Граф не выбирает сторону: исправьте один из документов.",
                    document_id=doc.id,
                    label=rel.id,
                    candidates=(rel.subject_id, rel.object_id),
                    sources=tuple(sorted({*backers, doc.id})),
                )
            )

        # the picked sentences as paragraphs of their own: each is read exactly as in the document
        source = SourceText(doc.id, doc.revision, doc.status.value, doc.title, "\n\n".join(picked.values()))
        for neg in extract_rules(source, registry, bounds).negatives:
            rel = verified.get((str(neg.subject.entity_id), neg.predicate, str(neg.object.entity_id)))
            if rel is not None:
                flag(rel, neg.excerpt)
        # the general clause check over pairs the rules cannot pair — no cue between the names (post-audit R-2):
        # «X is not applied to Y», «К Y правило X не применяется», a table row «| X | Y | не применяется |»
        for text in picked.values():
            names = _name_spans(text, registry)
            ends_here = named(text.casefold().replace("ё", "е"))
            pairs_here = sorted(
                (key for s in ends_here for key in by_subject.get(s, ()) if key[2] in ends_here),
                key=order.__getitem__,
            )
            for key in pairs_here:
                s, _, o = key
                rel = verified[key]
                if (rel.id, doc.id) in seen:
                    continue
                subjects = _occurrences(text, _labels(graph.entities[s]))
                objects = _occurrences(text, _labels(graph.entities[o])) if subjects else []
                if objects and statement_denied(text, rel.predicate, subjects, objects, names):
                    flag(rel, text)
    return found


def _labels(ent: Entity) -> tuple[str, ...]:
    return (ent.key, ent.canonical_name, *ent.aliases)


def restrict(graph: EntityGraph, visible: set[str]) -> EntityGraph:
    """The projection limited to documents the reader can see now (used when serving the last healthy projection):
    evidence of other documents is dropped, entities and relations without remaining evidence disappear."""
    entities: dict[str, Entity] = {}
    for ent in graph.entities.values():
        provenance = tuple(p for p in ent.provenance if p.document_id in visible)
        if provenance:
            entities[ent.id] = Entity(**{**ent.__dict__, "provenance": provenance})
    relations = []
    for rel in graph.relations:
        evidence = tuple(e for e in rel.evidence if e.document_id in visible)
        if evidence and rel.subject_id in entities and rel.object_id in entities:
            relations.append(EntityRelation(**{**rel.__dict__, "evidence": evidence}))
    diagnostics = [
        d
        for d in graph.diagnostics
        if (d.document_id is None or d.document_id in visible) and all(x in visible for x in d.sources)
    ]
    documents = {k: v for k, v in graph.documents.items() if k in visible}
    return EntityGraph(
        graph.generation, entities, relations, diagnostics, documents, graph.ontology_version, stale=True
    )


class EntityGraphService:
    """One projection per (generation, reader snapshot version, documents the reader sees) — like the document graph, a projection built from a larger
    snapshot is never served to another reader. A failed rebuild keeps serving the last healthy projection,
    restricted to the documents this reader can see now and marked `stale` (EG-09)."""

    def __init__(
        self,
        knowledge: KnowledgeService,
        builder: Callable[[KnowledgeSnapshot, str], EntityGraph] = build_entity_graph,
    ) -> None:
        self._knowledge = knowledge
        self.builder = builder
        self._cache: tuple[tuple[str, str, str], EntityGraph] | None = None
        self._healthy: EntityGraph | None = None
        self._scopes = ReaderScopes()
        # M14.1 PF-02: one build per key at a time, as its OWN task (the document graph's T47 pattern)
        self._building: dict[tuple[str, str, str], asyncio.Task[EntityGraph]] = {}
        self.builds = 0  # projections started (observability and the single-flight tests)

    async def graph(self, user: UserContext) -> EntityGraph:
        snapshot = await self._knowledge.snapshot(user)
        return await self.graph_for(snapshot, self._knowledge.generation_label(snapshot))

    async def graph_for(self, snapshot: KnowledgeSnapshot, generation: str) -> EntityGraph:
        """The projection of exactly this (reader's, possibly pinned) snapshot (ADR-M14-01 §2.3)."""
        # keyed by the documents this reader sees, not only by the version: two readers share a projection only when
        # they see the same documents, and an access change rebuilds it (audit O-01)
        key = (generation, snapshot.version, self._scopes.of(snapshot))
        if self._cache is not None and self._cache[0] == key:
            return self._cache[1]
        pending = self._building.get(key)
        if pending is None:
            # every reader awaits the one build through a shield: a reader that is cancelled (its tool call timed out,
            # the client left) never cancels the build the others wait for, and the result is cached all the same
            pending = asyncio.ensure_future(self._build(key, snapshot, generation))
            self._building[key] = pending
            pending.add_done_callback(functools.partial(self._built, key))
        return await asyncio.shield(pending)

    async def current_for(self, snapshot: KnowledgeSnapshot, generation: str) -> EntityGraph:
        """`graph_for` for an ANSWER (M14.1 GR-09): the last healthy projection a failed rebuild keeps serving is the
        projection of an older generation — the entity graph page shows it with its `stale` flag (EG-09), but an answer
        never states its relations as the current ones. Raises 503 `entity_graph_stale` instead."""
        graph = await self.graph_for(snapshot, generation)
        if graph.stale:
            raise ApiError(
                503,
                "entity_graph_stale",
                "Граф сущностей текущего поколения не построен: связи сущностей не проверены.",
            )
        return graph

    def _built(self, key: tuple[str, str, str], done: asyncio.Task[EntityGraph]) -> None:
        if self._building.get(key) is done:
            self._building.pop(key, None)
        if not done.cancelled():
            done.exception()  # retrieved: a failed build every reader stopped waiting for does not warn

    async def _build(
        self, key: tuple[str, str, str], snapshot: KnowledgeSnapshot, generation: str
    ) -> EntityGraph:
        self.builds += 1
        try:
            # off the event loop: the projection reads every approved text for contradictions (DEF-16)
            built = await asyncio.to_thread(self.builder, snapshot, generation)
        except (
            Exception
        ) as exc:  # a broken projection must not take the graph down — nor leak another reader's view
            logger.exception("entity graph projection failed generation=%s", generation)
            visible = {d.id for d in snapshot.documents.values()}
            if self._healthy is None or not set(self._healthy.documents) <= visible:
                raise ApiError(
                    503, "entity_graph_unavailable", "Граф сущностей сейчас не построен: повторите позже."
                ) from exc
            fallback = restrict(self._healthy, visible)
            fallback.diagnostics.append(
                GraphDiagnostic(
                    "projection_failed",
                    "error",
                    f"Граф сущностей поколения {generation} не построен: показана последняя исправная проекция "
                    f"({self._healthy.generation}).",
                )
            )
            return fallback
        self._cache = (key, built)
        self._healthy = built
        return built
