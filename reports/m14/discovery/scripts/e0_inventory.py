"""M14.E0 read-only inventory of domain knowledge in an SKH knowledge root.

Loads the root with the app's own LocalKnowledgeRepository (read-only scan) and builds the M9 entity projection with
build_entity_graph. Writes nothing to the repository; prints JSON to stdout.

Usage (from backend/): PYTHONPATH=. ../.venv/bin/python <this> <knowledge_root> [label]
"""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

from app.adapters.knowledge.local import LocalKnowledgeRepository
from app.services.entity_graph import build_entity_graph


def main() -> None:
    root = Path(sys.argv[1])
    label = sys.argv[2] if len(sys.argv) > 2 else root.name
    repo = LocalKnowledgeRepository(root, max_document_bytes=2_000_000)
    snap = repo._refresh_sync(force=True)  # read-only scan, no write
    docs = list(snap.documents.values())
    C = collections.Counter
    out: dict[str, object] = {"label": label, "root": str(root), "documents": len(docs)}
    out["load_issues"] = [i.code for i in getattr(snap, "issues", [])]
    out["by_type"] = dict(C(d.type.value for d in docs))
    out["by_status"] = dict(C(d.status.value for d in docs))
    out["importance"] = dict(C((str(getattr(d.importance, "value", d.importance)) if d.importance else "none") for d in docs))
    out["reviewed_at_set"] = sum(1 for d in docs if d.reviewed_at)
    out["owner"] = dict(C(d.owner for d in docs))
    out["template_pinned"] = dict(C(f"{d.template_id}@{d.template_version}" for d in docs if d.template_id))
    out["synthetic_true"] = sum(1 for d in docs if d.synthetic)
    out["doc_aliases_docs"] = sum(1 for d in docs if d.aliases)
    out["doc_aliases_total"] = sum(len(d.aliases) for d in docs)
    out["summary_set"] = sum(1 for d in docs if d.summary)
    out["source_refs_docs"] = sum(1 for d in docs if d.source_refs)
    tags = [t for d in docs for t in d.tags]
    out["tag_assignments"] = len(tags)
    out["distinct_tags"] = len(set(tags))
    out["tags_single_doc"] = sum(1 for _, n in C(tags).items() if n == 1)
    # document graph declarations
    rel_types = C(r.type.value if hasattr(r.type, "value") else str(r.type) for d in docs for r in d.relations)
    out["typed_relations"] = dict(rel_types)
    out["typed_relations_total"] = sum(rel_types.values())
    out["docs_with_typed_relations"] = sum(1 for d in docs if d.relations)
    out["related_ids_total"] = sum(len(d.related_ids) for d in docs)
    out["wikilinks_total"] = sum(len(d.wikilinks) for d in docs)
    out["decision_docs"] = [
        {"id": d.id, "status": d.status.value, "supersedes": [r.target for r in d.relations if str(getattr(r.type, "value", r.type)) == "supersedes"]}
        for d in docs if d.type.value == "decision"
    ]
    out["supersedes_edges"] = [
        (d.id, getattr(r, "target", None), d.status.value)
        for d in docs for r in d.relations if str(getattr(r.type, "value", r.type)) == "supersedes"
    ]
    # M9 declarations
    decl_docs = [d for d in docs if d.entities or d.entity_relations]
    out["docs_with_entity_blocks"] = [
        {"id": d.id, "status": d.status.value, "type": d.type.value, "entities": len(d.entities), "entity_relations": len(d.entity_relations),
         "quoted_relations": sum(1 for r in d.entity_relations if getattr(r, "quote", None))}
        for d in decl_docs
    ]
    out["entity_declarations"] = sum(len(d.entities) for d in docs)
    out["entity_relation_declarations"] = sum(len(d.entity_relations) for d in docs)
    out["entity_decl_aliases"] = sum(len(e.aliases or ()) for d in docs for e in d.entities)
    out["entity_decl_scope"] = sum(1 for d in docs for e in d.entities if getattr(e, "scope", None))
    out["entity_decl_description"] = sum(1 for d in docs for e in d.entities if getattr(e, "description", None))
    g = build_entity_graph(snap, "g-e0")
    ents = []
    for e in sorted(g.entities.values(), key=lambda x: x.id):
        rels_out = g.out_adj.get(e.id, [])
        rels_in = g.in_adj.get(e.id, [])
        prov_docs = sorted({p.document_id for p in e.provenance})
        rel_docs = sorted({ev.document_id for r in [*rels_out, *rels_in] for ev in r.evidence})
        ents.append({
            "id": e.id, "kind": e.kind, "name": e.canonical_name, "status": e.status, "aliases": list(e.aliases),
            "scope": e.scope, "has_description": bool(e.description),
            "declarations": len(e.provenance), "declaring_docs": prov_docs,
            "relations_out": [f"{r.predicate}->{r.object_id} [{r.status}]" for r in rels_out],
            "relations_in": [f"{r.subject_id}-{r.predicate} [{r.status}]" for r in rels_in],
            "relation_evidence_docs": rel_docs,
            "relation_evidence_with_quote": sum(1 for r in [*rels_out, *rels_in] for ev in r.evidence if ev.excerpt),
        })
    out["entities"] = ents
    out["entity_count_by_kind"] = dict(C(e.kind for e in g.entities.values()))
    out["entity_count_by_status"] = dict(C(str(e.status) for e in g.entities.values()))
    out["relations"] = [
        {"id": r.id, "s": r.subject_id, "p": r.predicate, "o": r.object_id, "status": str(r.status),
         "evidence": [(ev.document_id, ev.field, bool(ev.excerpt)) for ev in r.evidence]}
        for r in g.relations
    ]
    out["diagnostics"] = dict(C(x.code for x in g.diagnostics))
    # mentions of entity keys / names in bodies of other docs (whole-word-ish, case-insensitive) -> "primary sources"
    mention_docs: dict[str, list[str]] = {}
    for e in g.entities.values():
        labels = {e.key.casefold(), e.canonical_name.casefold(), *[a.casefold() for a in e.aliases]}
        labels = {lb for lb in labels if len(lb) >= 3}
        hits = sorted(d.id for d in docs if any(lb in d.body.casefold() for lb in labels))
        mention_docs[e.id] = hits
    out["entity_mention_docs"] = {k: len(v) for k, v in mention_docs.items()}
    out["entity_mention_docs_ids"] = mention_docs
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1, default=str)


if __name__ == "__main__":
    main()
