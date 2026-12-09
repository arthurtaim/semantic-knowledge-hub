"""M14.E0 read-only: whole-word mentions of M9 entities across a knowledge root + per-document listing.

Usage (from backend/): PYTHONPATH=. ../.venv/bin/python <this> <knowledge_root>
"""

from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path

from app.adapters.knowledge.local import LocalKnowledgeRepository
from app.services.entity_graph import build_entity_graph


def word_re(label: str) -> re.Pattern[str]:
    # hyphen and underscore are word characters (same idea as the M9 "whole word" rule)
    return re.compile(r"(?<![\w-])" + re.escape(label.casefold().replace("ё", "е")) + r"(?![\w-])")


def main() -> None:
    root = Path(sys.argv[1])
    snap = LocalKnowledgeRepository(root, max_document_bytes=2_000_000)._refresh_sync(force=True)
    docs = sorted(snap.documents.values(), key=lambda d: d.id)
    g = build_entity_graph(snap, "g-e0")
    out: dict[str, object] = {}
    ent_rows = []
    for e in sorted(g.entities.values(), key=lambda x: x.id):
        labels = {e.key, e.canonical_name, *e.aliases}
        pats = [word_re(lb) for lb in labels if len(lb) >= 3]
        hits = [d for d in docs if any(p.search((d.title + "\n" + d.body).casefold().replace("ё", "е")) for p in pats)]
        tag_hits = [d.id for d in docs if any(t in {e.key.casefold(), e.canonical_name.casefold()} or t == f"sys-{e.key.casefold()}" for t in d.tags)]
        ent_rows.append({
            "id": e.id, "status": str(e.status),
            "mention_docs_all": len(hits),
            "mention_docs_approved": sum(1 for d in hits if d.status.value == "approved"),
            "mention_docs_by_type": dict(collections.Counter(d.type.value for d in hits if d.status.value == "approved")),
            "mention_docs_non_approved": [f"{d.id}:{d.status.value}" for d in hits if d.status.value != "approved"],
            "tag_equal_docs": tag_hits,
        })
    out["entities"] = ent_rows
    out["docs"] = [
        {"id": d.id, "type": d.type.value, "status": d.status.value, "folder": d.path.split("/")[0] if "/" in d.path else ".",
         "title": d.title, "owner": d.owner, "version": d.version, "n_tags": len(d.tags), "n_aliases": len(d.aliases),
         "body_chars": len(d.body),
         "typed": sorted({f"{getattr(r.type, 'value', r.type)}:{r.target}" for r in d.relations if str(getattr(r.type, 'value', r.type)) != "references"}),
         "refs": len([r for r in d.relations if str(getattr(r.type, 'value', r.type)) == "references"])}
        for d in docs
    ]
    out["body_chars_total"] = sum(len(d.body) for d in docs)
    out["body_chars_max"] = max(len(d.body) for d in docs)
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1, default=str)


if __name__ == "__main__":
    main()
