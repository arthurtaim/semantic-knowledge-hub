"""M8 × M10: relation hypotheses across the files of one staged batch (docs/RELATIONSHIP_DISCOVERY.md «Массовый импорт»).

The same deterministic rule extractor as M10 runs over every parsed file of the batch. Endpoints resolve against the
reader's VERIFIED entity graph and the entities the batch files declare in their own YAML (`in_batch`). Nothing is
selected by default and nothing reaches the graph: a selected hypothesis becomes an `entity_relations` declaration
(with its exact quote) of the file's draft.

Conflicts (DEF-16, post-audit R-2) come from the ONE rule set of «Связи на проверке» (relationship_discovery/
conflicts.py) over what the batch AND the reader's knowledge base state and deny: every staged file, every APPROVED
document of the reader's snapshot (a document the reader cannot see is never read — DEF-48) and the verified relations
of their graph. Only the kinds that need a reason are shown here (`negation`, `opposite_direction`); the approved
version of a document the batch updates is replaced by its staged text. A relation the staged file already DECLARES
in its YAML (`entity_relations`) is checked too: contested, it is listed (`method: declared`, always in the draft) and
needs the person's reason like a selected hypothesis — unless the approved base of an UPDATE already declares it.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import asdict, dataclass, field
from typing import Any

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.entities import PREDICATE_LABELS, EntityKind, entity_id, locate_quote, normalize_label
from app.domain.models import DocStatus
from app.domain.schema import parse_document
from app.services.entity_declarations import DeclarationChange
from app.services.entity_graph import EntityGraph
from app.services.onboarding.analysis import ItemAnalysis
from app.services.relationship_discovery.conflicts import Claim, firm_ref, relation_conflicts
from app.services.relationship_discovery.extract import Endpoint, Registry, SourceText, extract_rules

logger = logging.getLogger("skh.onboarding.relations")

# source keys: a staged file of the batch / a document of the reader's knowledge base
FILE, DOC = "file:", "doc:"
DECLARED = "declared"


def is_declared(rel: dict[str, Any]) -> bool:
    """A relation the staged file already declares in its YAML: in the draft anyway, only its reason is decided."""
    return rel.get("method") == DECLARED


def contested(rel: dict[str, Any]) -> bool:
    """A conflict that needs the person's reason (rows stored before the kinds were recorded: every conflict)."""
    return any(c.get("requires_reason", True) for c in rel.get("conflicts") or [])


def _endpoint(ep: Endpoint, batch_ids: set[str]) -> dict[str, Any]:
    resolution = "in_batch" if ep.entity_id in batch_ids else ep.resolution
    return {
        "label": ep.label,
        "kind": ep.kind,
        "resolution": resolution,
        "entity_id": ep.entity_id,
        "candidates": list(ep.candidates),
        "proposed_key": ep.proposed_key,
    }


def _unresolved(ep: dict[str, Any]) -> str | None:
    if ep["resolution"] in ("resolved", "in_batch"):
        return None
    if ep["resolution"] == "ambiguous":
        return f"«{ep['label']}» соответствует нескольким сущностям — уточните после импорта в «Связях на проверке»."
    if ep.get("proposed_key") and ep.get("kind") in {k.value for k in EntityKind}:
        return None
    return (
        f"«{ep['label']}» не распознан как сущность с ключом — объявите её в YAML или уточните после импорта."
    )


def _key_of(ep: Endpoint) -> str:
    """How a claim names an end: the entity key, else the proposed key, else the label (as M10 does)."""
    if ep.entity_id:
        return ep.entity_id.split(":", 2)[2]
    return ep.proposed_key or ep.label


def _source_name(source: str) -> str:
    if source.startswith(FILE):
        return f"Файл «{source[len(FILE) :]}»"
    return f"Документ {source[len(DOC) :]}"


def _shown_conflict(conflict: dict[str, Any]) -> dict[str, Any]:
    """A conflict as the batch shows it: `path` is the staged file or the id of the reader's document."""
    source = str(conflict["source_doc_id"])
    in_batch = source.startswith(FILE)
    where = source[len(FILE) :] if in_batch else source[len(DOC) :]
    return {
        "kind": conflict["kind"],
        "path": where,
        "document_id": None if in_batch else where,
        "source": "batch" if in_batch else "knowledge",
        "excerpt": conflict["excerpt"],
        "start_offset": conflict["start_offset"],
        "end_offset": conflict["end_offset"],
        "requires_reason": conflict["requires_reason"],
        "message": conflict["message"],
    }


@dataclass
class _Statements:
    """What the batch and the reader's knowledge base state and deny, resolved by ONE registry (graph + batch)."""

    negatives: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    claims: dict[tuple[str, str, str], list[Claim]] = field(default_factory=dict)

    def deny(self, source: str, triple: str, excerpt: str, start: int, end: int) -> None:
        self.negatives.append(
            (triple, {"source_doc_id": source, "excerpt": excerpt, "start_offset": start, "end_offset": end})
        )

    def state(
        self,
        source: str,
        subject: Endpoint,
        predicate: str,
        obj: Endpoint,
        excerpt: str,
        start: int | None,
        end: int | None,
    ) -> None:
        s, o = firm_ref(asdict(subject)), firm_ref(asdict(obj))
        if s and o:
            self.claims.setdefault((s, predicate, o), []).append(
                Claim(s, predicate, o, _key_of(subject), _key_of(obj), source, excerpt, start, end)
            )

    def constraints_on(self, target: str) -> list[Claim]:
        return [
            c for (_, p, t), found in self.claims.items() if p == "applies_to" and t == target for c in found
        ]

    def conflicts(
        self, triple: str, subject: Endpoint, predicate: str, obj: Endpoint, own: str
    ) -> list[dict[str, Any]]:
        found = relation_conflicts(
            triple=triple,
            subject=firm_ref(asdict(subject)),
            predicate=predicate,
            obj=firm_ref(asdict(obj)),
            own=frozenset({own}),
            negatives=self.negatives,
            claims=self.claims,
            constraints_on=self.constraints_on,
            name=_source_name,
        )
        # the M10 warning without a reason (`competing_constraint`) is not a conflict of the import
        return [_shown_conflict(c) for c in found if c["requires_reason"]]


@dataclass(frozen=True)
class _Declared:
    subject: Endpoint
    predicate: str
    object: Endpoint
    quote: str
    index: int
    start: int
    end: int

    @property
    def triple(self) -> str:
        return f"{self.subject.ref}|{self.predicate}|{self.object.ref}"


def _declared_endpoint(label: str, registry: Registry) -> Endpoint:
    resolution, found = registry.lookup(label)
    if resolution == "resolved":
        (eid, kind), *_ = found
        return Endpoint(label, kind, "resolved", eid)
    if resolution == "ambiguous":
        return Endpoint(label, None, "ambiguous", None, tuple(eid for eid, _ in found))
    return Endpoint(label, None, "unknown")


def _declared(item: ItemAnalysis, registry: Registry) -> list[_Declared]:
    """The `entity_relations` the staged file declares in its own (valid) YAML, resolved like the hypotheses."""
    if not item.analysis.get("has_valid_yaml"):
        return []
    parsed = parse_document(item.content or "")
    out = []
    for rel in parsed.metadata.get("entity_relations", []):
        quote = str(rel.get("quote") or "")
        span = locate_quote(quote, parsed.body) if quote else None
        out.append(
            _Declared(
                _declared_endpoint(str(rel["subject"]), registry),
                str(rel["predicate"]),
                _declared_endpoint(str(rel["object"]), registry),
                quote,
                int(rel.get("index") or 0),
                span[0] if span else 0,
                span[1] if span else 0,
            )
        )
    return out


def _base_triples(snapshot: KnowledgeSnapshot | None, document_id: str | None) -> set[tuple[str, str, str]]:
    """The relations the approved base of an UPDATE already declares (by normalized labels): not introduced now."""
    doc = snapshot.get(document_id) if snapshot is not None and document_id else None
    if doc is None:
        return set()
    return {
        (normalize_label(r.subject), r.predicate.value, normalize_label(r.object))
        for r in doc.entity_relations
    }


def discover_batch_relations(
    items: list[ItemAnalysis], graph: EntityGraph | None, snapshot: KnowledgeSnapshot | None
) -> None:
    """Adds `relations` (hypotheses + contested declarations, each with its conflicts) to the analysis of every
    parsed file of the batch (in place). `graph` and `snapshot` are the READER's: nothing else is read."""
    documents = list(snapshot.documents.values()) if snapshot is not None else []
    registry = (
        Registry.from_graph(graph, document_ids=[d.id for d in documents])
        if graph is not None
        else Registry()
    )
    batch_ids: set[str] = set()
    for item in items:
        if item.parsed.status not in ("parsed", "conflict") or not item.analysis.get("has_valid_yaml"):
            continue
        for decl in parse_document(item.content or "").metadata.get("entities", []):
            eid = entity_id(decl["kind"], decl["key"])
            if graph is None or eid not in graph.entities:
                registry.add(eid, decl["kind"], decl["key"], (decl["name"], *decl["aliases"]))
                batch_ids.add(eid)
    # the approved version of a document the batch UPDATES is replaced by its staged text: it states nothing now
    replaced = {
        str((item.analysis.get("existing_doc") or {}).get("document_id") or "").casefold()
        for item in items
        if item.analysis.get("existing_doc")
    } - {""}
    statements = _Statements()
    per_item: list[tuple[ItemAnalysis, list[Any], list[_Declared]]] = []
    for item in items:
        a = item.analysis
        if item.parsed.status not in ("parsed", "conflict") or not a.get("body"):
            a["relations"] = []
            continue
        source = SourceText(
            a.get("document_id") or item.path,
            item.checksum,
            "staged",
            str(a.get("title") or item.path),
            str(a["body"]),
        )
        found = extract_rules(source, registry)
        own = FILE + item.path
        for n in found.negatives:
            statements.deny(own, n.triple_key, n.excerpt, n.start_offset, n.end_offset)
        for c in found.candidates:
            statements.state(own, c.subject, c.predicate, c.object, c.excerpt, c.start_offset, c.end_offset)
        declared = _declared(item, registry)
        for d in declared:
            statements.state(own, d.subject, d.predicate, d.object, d.quote, d.start, d.end)
        per_item.append((item, found.candidates, declared))
    incomplete = _read_knowledge(documents, replaced, registry, statements)
    if graph is not None:
        for rel in graph.relations:
            if rel.status != "verified":
                continue  # a draft declaration contradicts nothing (status is eligibility)
            s_key, o_key = graph.entities[rel.subject_id].key, graph.entities[rel.object_id].key
            for ev in rel.evidence:
                if ev.document_id.casefold() in replaced:
                    continue
                statements.claims.setdefault((rel.subject_id, rel.predicate, rel.object_id), []).append(
                    Claim(
                        rel.subject_id,
                        rel.predicate,
                        rel.object_id,
                        s_key,
                        o_key,
                        DOC + ev.document_id,
                        ev.excerpt or f"{s_key} {rel.predicate} {o_key} (объявление {ev.field})",
                        ev.start_offset,
                        ev.end_offset,
                    )
                )
    for item, candidates, declared in per_item:
        own = FILE + item.path
        relations: list[dict[str, Any]] = []
        base = _base_triples(snapshot, (item.analysis.get("existing_doc") or {}).get("document_id"))
        listed: set[str] = set()
        for d in declared:
            conflicts = statements.conflicts(d.triple, d.subject, d.predicate, d.object, own)
            label_triple = (normalize_label(d.subject.label), d.predicate, normalize_label(d.object.label))
            if not conflicts or label_triple in base:
                continue
            listed.add(d.triple)
            relations.append(
                {
                    "relation_id": hashlib.sha256(d.triple.encode()).hexdigest()[:16],
                    "triple_key": d.triple,
                    "subject": _endpoint(d.subject, batch_ids),
                    "predicate": d.predicate,
                    "predicate_label": PREDICATE_LABELS.get(d.predicate, d.predicate),
                    "object": _endpoint(d.object, batch_ids),
                    "excerpt": d.quote,
                    "section": None,
                    "start_offset": d.start,
                    "end_offset": d.end,
                    "method": DECLARED,
                    "certainty": "explicit",
                    "explanation": f"Объявлена в YAML этого файла (entity_relations[{d.index}]).",
                    "selectable": False,
                    "unresolved_reason": "Связь объявлена в YAML файла и войдёт в черновик как есть; другой "
                    "источник её оспаривает — укажите, почему она всё же верна.",
                    "conflicts": conflicts,
                }
            )
        for cand in candidates:
            if cand.triple_key in listed:
                continue  # the file declares this very relation: one entry, the declaration
            subject, obj = _endpoint(cand.subject, batch_ids), _endpoint(cand.object, batch_ids)
            reason = _unresolved(subject) or _unresolved(obj)
            relations.append(
                {
                    "relation_id": hashlib.sha256(cand.triple_key.encode()).hexdigest()[:16],
                    "triple_key": cand.triple_key,
                    "subject": subject,
                    "predicate": cand.predicate,
                    "predicate_label": PREDICATE_LABELS.get(cand.predicate, cand.predicate),
                    "object": obj,
                    "excerpt": cand.excerpt,
                    "section": cand.section,
                    "start_offset": cand.start_offset,
                    "end_offset": cand.end_offset,
                    "method": cand.method,
                    "certainty": cand.certainty,
                    "explanation": cand.explanation,
                    "selectable": reason is None,
                    "unresolved_reason": reason,
                    "conflicts": statements.conflicts(
                        cand.triple_key, cand.subject, cand.predicate, cand.object, own
                    ),
                }
            )
        item.analysis["relations"] = relations
        if incomplete and relations:
            item.analysis.setdefault("diagnostics", []).append(
                {
                    "severity": "warning",
                    "code": "relation_conflicts_incomplete",
                    "message": "Противоречия связей проверены не по всем документам базы (предел объёма или "
                    f"ошибка разбора: {', '.join(incomplete[:5])}"
                    + (f" и ещё {len(incomplete) - 5}" if len(incomplete) > 5 else "")
                    + "). Проверьте связи при ревью черновика.",
                    "field": None,
                }
            )


def _read_knowledge(
    documents: list[Any], replaced: set[str], registry: Registry, statements: _Statements
) -> list[str]:
    """What the reader's APPROVED documents state and deny (their current text, the same rules and bounds as an M10
    run). Returns the documents read only in part or not at all — said out loud, never a silent gap."""
    incomplete: list[str] = []
    for doc in sorted(documents, key=lambda d: d.id):
        if doc.status != DocStatus.approved or doc.id.casefold() in replaced:
            continue
        source = SourceText(doc.id, doc.revision, doc.status.value, doc.title, doc.body)
        try:
            found = extract_rules(source, registry)
        except Exception:  # one broken document must not cost the batch its analysis (as in an M10 run)
            logger.exception("onboarding relation conflicts: extraction failed document=%s", doc.id)
            incomplete.append(doc.id)
            continue
        if found.limits_hit:
            incomplete.append(doc.id)
        own = DOC + doc.id
        for n in found.negatives:
            statements.deny(own, n.triple_key, n.excerpt, n.start_offset, n.end_offset)
        for c in found.candidates:
            statements.state(own, c.subject, c.predicate, c.object, c.excerpt, c.start_offset, c.end_offset)
    return incomplete


def declarations_for(relations: list[dict[str, Any]], declared_keys: set[str]) -> DeclarationChange:
    """The declarations a draft gets for the selected hypotheses: a relation by entity keys with its exact quote, plus
    every NEW endpoint entity the file does not declare yet. A relation the file already declares adds nothing."""
    change = DeclarationChange()
    added = set(declared_keys)
    for rel in relations:
        if is_declared(rel):
            continue
        keys = []
        for ep in (rel["subject"], rel["object"]):
            if ep["resolution"] in ("resolved", "in_batch") and ep.get("entity_id"):
                keys.append(str(ep["entity_id"]).split(":", 2)[2])
                continue
            key = str(ep["proposed_key"])
            keys.append(key)
            if key not in added:
                added.add(key)
                change.add_entities.append({"key": key, "kind": ep["kind"], "name": ep["label"]})
        change.add_relations.append(
            {
                "subject": keys[0],
                "predicate": rel["predicate"],
                "object": keys[1],
                "quote": " ".join(str(rel["excerpt"]).split())[:500],
            }
        )
    return change
