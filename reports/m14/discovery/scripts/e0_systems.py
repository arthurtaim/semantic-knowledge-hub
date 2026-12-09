"""M14.E0 read-only: per-system candidate metrics on the synthetic corpus.

For each system (M9 entity or only a `source` document): the profile document, typed document edges touching it,
M9 relations, whole-word mention documents by status, and documents of the candidate's "family"
(deprecated / draft / in_review mentioning it). Prints JSON.

Usage (from backend/): PYTHONPATH=. ../.venv/bin/python <this> <knowledge_root>
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from app.adapters.knowledge.local import LocalKnowledgeRepository
from app.services.entity_graph import build_entity_graph

SYSTEMS = {
    # name: (source document, M9 entity id or None, labels for whole-word mention search)
    "ARIS": ("DEMO-SRC-002", "ent:system:SYS-ARIS", ["ARIS", "SYS-ARIS"]),
    "CATIA": ("DEMO-SRC-003", "ent:system:SYS-CATIA", ["CATIA", "SYS-CATIA"]),
    "Data Catalog": ("DEMO-SRC-007", "ent:system:SYS-CAT", ["Data Catalog", "SYS-CAT"]),
    "CRM": ("DEMO-SRC-004", None, ["CRM"]),
    "ERP": ("DEMO-SRC-005", None, ["ERP"]),
    "MDM": ("DEMO-SRC-006", None, ["MDM"]),
    "Event Hub": ("DEMO-SRC-008", None, ["Event Hub", "EventHub", "event-hub"]),
    "External Registry": ("DEMO-SRC-009", None, ["External Registry"]),
    "Archive Store": ("DEMO-SRC-010", None, ["Archive Store"]),
    "Data Quality Monitor": ("DEMO-SRC-011", None, ["Data Quality Monitor", "DQ Monitor"]),
}


def pat(label: str) -> re.Pattern[str]:
    return re.compile(r"(?<![\w-])" + re.escape(label.casefold()) + r"(?![\w-])")


def main() -> None:
    snap = LocalKnowledgeRepository(Path(sys.argv[1]), max_document_bytes=2_000_000)._refresh_sync(force=True)
    docs = sorted(snap.documents.values(), key=lambda d: d.id)
    g = build_entity_graph(snap, "g-e0")
    rows = []
    for name, (src, ent, labels) in SYSTEMS.items():
        src_doc = snap.get(src)
        pats = [pat(lb) for lb in labels]
        hits = [d for d in docs if any(p.search((d.title + "\n" + d.body).casefold()) for p in pats)]
        typed_out = [f"{getattr(r.type, 'value', r.type)}:{r.target}" for r in (src_doc.relations if src_doc else []) if str(getattr(r.type, 'value', r.type)) != "references"]
        typed_in = [f"{d.id}-{getattr(r.type, 'value', r.type)}" for d in docs for r in d.relations
                    if r.target.lower() == src.lower() and str(getattr(r.type, 'value', r.type)) != "references"]
        refs_in = sorted({d.id for d in docs for r in d.relations
                          if r.target.lower() == src.lower() and str(getattr(r.type, 'value', r.type)) == "references"})
        m9 = []
        if ent:
            # relations whose subject or object is the system or an integration that reads/writes it
            for r in g.relations:
                if ent in (r.subject_id, r.object_id):
                    m9.append(f"{r.subject_id.split(':')[-1]} {r.predicate} {r.object_id.split(':')[-1]} [{r.status}]")
        rows.append({
            "system": name, "source_doc": src, "source_doc_status": src_doc.status.value if src_doc else None,
            "source_doc_chars": len(src_doc.body) if src_doc else 0,
            "m9_entity": ent, "m9_relations": m9,
            "typed_doc_edges_out": typed_out, "typed_doc_edges_in": typed_in, "references_in": len(refs_in),
            "mention_docs_approved": sum(1 for d in hits if d.status.value == "approved"),
            "mention_docs_other": [f"{d.id}:{d.status.value}" for d in hits if d.status.value != "approved"],
            "mention_docs_by_type": {t: sum(1 for d in hits if d.type.value == t and d.status.value == "approved")
                                     for t in sorted({d.type.value for d in hits})},
            "tags_equal": sorted({d.id for d in docs if name.casefold() in d.tags or f"sys-{name.casefold()}" in d.tags}),
        })
    json.dump(rows, sys.stdout, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
