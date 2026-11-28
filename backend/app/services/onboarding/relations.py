"""M8 × M10: relation hypotheses across the files of one staged batch (docs/RELATIONSHIP_DISCOVERY.md «Массовый импорт»).

The same deterministic rule extractor as M10 runs over every parsed file of the batch. Endpoints resolve against the
reader's VERIFIED entity graph and the entities the batch files declare in their own YAML (`in_batch`). A negation in
any staged file is a conflict of the matching hypothesis. Nothing is selected by default and nothing reaches the graph:
a selected hypothesis becomes an `entity_relations` declaration (with its exact quote) of the file's draft.
"""

from __future__ import annotations

import hashlib
from typing import Any

from app.domain.entities import PREDICATE_LABELS, EntityKind, entity_id
from app.domain.schema import parse_document
from app.services.entity_declarations import DeclarationChange
from app.services.entity_graph import EntityGraph
from app.services.onboarding.analysis import ItemAnalysis
from app.services.relationship_discovery.extract import Endpoint, Registry, SourceText, extract_rules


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


def discover_batch_relations(
    items: list[ItemAnalysis], graph: EntityGraph | None, document_ids: list[str]
) -> None:
    """Adds `relations` (hypotheses) to the analysis of every parsed file of the batch (in place)."""
    registry = Registry.from_graph(graph, document_ids=document_ids) if graph is not None else Registry()
    batch_ids: set[str] = set()
    for item in items:
        if item.parsed.status not in ("parsed", "conflict") or not item.analysis.get("has_valid_yaml"):
            continue
        for decl in parse_document(item.content or "").metadata.get("entities", []):
            eid = entity_id(decl["kind"], decl["key"])
            if graph is None or eid not in graph.entities:
                registry.add(eid, decl["kind"], decl["key"], (decl["name"], *decl["aliases"]))
                batch_ids.add(eid)
    negatives: list[tuple[str, str, str]] = []  # (triple_key, path, excerpt)
    per_item: list[tuple[ItemAnalysis, list[Any]]] = []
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
        negatives += [(n.triple_key, item.path, n.excerpt) for n in found.negatives]
        per_item.append((item, found.candidates))
    for item, candidates in per_item:
        relations = []
        for cand in candidates:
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
                    "conflicts": [
                        {"path": path, "excerpt": excerpt}
                        for key, path, excerpt in negatives
                        if key == cand.triple_key
                    ],
                }
            )
        item.analysis["relations"] = relations


def declarations_for(relations: list[dict[str, Any]], declared_keys: set[str]) -> DeclarationChange:
    """The declarations a draft gets for the selected hypotheses: a relation by entity keys with its exact quote, plus
    every NEW endpoint entity the file does not declare yet."""
    change = DeclarationChange()
    added = set(declared_keys)
    for rel in relations:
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
