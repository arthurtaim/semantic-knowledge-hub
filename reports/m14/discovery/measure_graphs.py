"""Read-only measurement of the SKH document graph and M9 entity graph on fixtures/knowledge (M14.0 R1).

Run from the worktree backend:  cd <worktree>/backend && PYTHONPATH=. ../.venv/bin/python <this file>
Writes nothing; prints JSON.
"""

from __future__ import annotations

import json
import statistics
import sys
import time
import tracemalloc
from collections import Counter
from pathlib import Path

from app.adapters.knowledge.local import LocalKnowledgeRepository
from app.services.entity_graph import build_entity_graph
from app.services.graph import build_canonical_graph, shortest_path, neighbours, doc_node_id

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else "../fixtures/knowledge")
REPEAT = 20


def timed(fn, repeat=REPEAT):
    samples = []
    out = None
    for _ in range(repeat):
        t0 = time.perf_counter()
        out = fn()
        samples.append((time.perf_counter() - t0) * 1000)
    return out, {
        "min_ms": round(min(samples), 2),
        "median_ms": round(statistics.median(samples), 2),
        "max_ms": round(max(samples), 2),
        "n": repeat,
    }


t0 = time.perf_counter()
repo = LocalKnowledgeRepository(ROOT, max_document_bytes=512 * 1024, content_is_demo=False)
snapshot = repo._refresh_sync(True)
load_ms = round((time.perf_counter() - t0) * 1000, 1)
docs = list(snapshot.documents.values())

doc_graph, doc_t = timed(lambda: build_canonical_graph(snapshot, "g-measure", {}))
ent_graph, ent_t = timed(lambda: build_entity_graph(snapshot, "g-measure"))

tracemalloc.start()
build_entity_graph(snapshot, "g-measure")
_, ent_peak = tracemalloc.get_traced_memory()
tracemalloc.stop()
tracemalloc.start()
build_canonical_graph(snapshot, "g-measure", {})
_, doc_peak = tracemalloc.get_traced_memory()
tracemalloc.stop()

# document graph
edge_types = Counter(e.type for e in doc_graph.edges)
dangling_types = Counter(e.type for e in doc_graph.dangling)
edge_provenance = Counter()
for e in doc_graph.edges:
    kinds = set()
    for p in e.provenance or (e.field,):
        p = p or ""
        kinds.add("wikilink_body" if p.startswith("body:") else p)
    edge_provenance["+".join(sorted(kinds))] += 1
node_kinds = Counter(n.kind for n in doc_graph.nodes.values())
node_status = Counter(n.status for n in doc_graph.nodes.values())
# edges whose declaring doc is not approved
declarer_status = Counter(
    (e.type, snapshot.get(e.declared_in).status.value if e.declared_in and snapshot.get(e.declared_in) else "?")
    for e in doc_graph.edges
)
# same (source,target) pair with both references and a typed relation
pairs: dict[tuple[str, str], set[str]] = {}
for e in doc_graph.edges:
    pairs.setdefault((e.source, e.target), set()).add(e.type)
both_ref_and_typed = sorted(
    f"{s}->{t}: {sorted(ts)}" for (s, t), ts in pairs.items() if "references" in ts and len(ts) > 1
)
# reciprocal typed edges (A depends_on B and B depends_on A etc.)
typed = {(e.source, e.type, e.target) for e in doc_graph.edges if e.type != "references"}
reciprocal = sorted(f"{s} {t} {o}" for s, t, o in typed if (o, t, s) in typed and s < o)
max_deg = sorted(((n.degree, n.id) for n in doc_graph.nodes.values()), reverse=True)[:5]
self_loops = [e.id for e in doc_graph.edges if e.source == e.target]

# path timing on the doc graph (all pairs undirected depth 6, sample)
ids = sorted(doc_graph.nodes)


def all_pairs_paths():
    found = 0
    for a in ids[:40]:
        for b in ids[:40]:
            if a != b and shortest_path(doc_graph, a, b, max_depth=6) is not None:
                found += 1
    return found


paths_found, path_t = timed(all_pairs_paths, repeat=3)

# entity graph
ent_kinds = Counter(e.kind for e in ent_graph.entities.values())
ent_status = Counter(e.status for e in ent_graph.entities.values())
rel_pred = Counter(r.predicate for r in ent_graph.relations)
rel_status = Counter(r.status for r in ent_graph.relations)
rel_pred_status = Counter(f"{r.predicate}/{r.status}" for r in ent_graph.relations)
diag_codes = Counter(d.code for d in ent_graph.diagnostics)
ev_with_quote = sum(1 for r in ent_graph.relations for e in r.evidence if e.excerpt)
ev_total = sum(len(r.evidence) for r in ent_graph.relations)
multi_source = [r.id for r in ent_graph.relations if len({e.document_id for e in r.evidence}) > 1]
declaring_docs = sorted({e.document_id for r in ent_graph.relations for e in r.evidence})
entity_docs = sorted({p.document_id for e in ent_graph.entities.values() for p in e.provenance})
ambiguous_labels = {k: v for k, v in ent_graph.by_label.items() if len(v) > 1}
scoped = {e.id: e.scope for e in ent_graph.entities.values() if e.scope}
fp, fp_t = timed(ent_graph.fingerprint, repeat=5)

# I reads_from S + I writes_to T chains (derived flow S -> I -> T)
reads = [(r.subject_id, r.object_id) for r in ent_graph.relations if r.predicate == "reads_from"]
writes = [(r.subject_id, r.object_id) for r in ent_graph.relations if r.predicate == "writes_to"]
flows = sorted(f"{s} -> {i} -> {t}" for i, s in reads for i2, t in writes if i == i2)

result = {
    "root": str(ROOT.resolve()),
    "documents": len(docs),
    "doc_status": dict(Counter(d.status.value for d in docs)),
    "snapshot_load_ms_once": load_ms,
    "doc_graph": {
        "nodes": len(doc_graph.nodes),
        "node_kinds": dict(node_kinds),
        "node_status": dict(node_status),
        "edges": len(doc_graph.edges),
        "edges_by_type": dict(sorted(edge_types.items())),
        "edges_by_declaration_place": dict(edge_provenance.most_common()),
        "edges_by_type_and_declarer_status": {f"{k[0]}/{k[1]}": v for k, v in sorted(declarer_status.items())},
        "dangling": len(doc_graph.dangling),
        "dangling_by_type": dict(dangling_types),
        "pairs_with_references_and_typed": both_ref_and_typed[:20],
        "pairs_with_references_and_typed_count": len(both_ref_and_typed),
        "reciprocal_typed_edges": reciprocal[:20],
        "self_loops": self_loops,
        "top_degree": max_deg,
        "build": doc_t,
        "build_peak_kib": round(doc_peak / 1024, 1),
        "path_sample": {"pairs": 40 * 39, "found": paths_found, "timing_all_pairs": path_t},
    },
    "entity_graph": {
        "entities": len(ent_graph.entities),
        "kinds": dict(ent_kinds),
        "status": dict(ent_status),
        "relations": len(ent_graph.relations),
        "by_predicate": dict(sorted(rel_pred.items())),
        "by_status": dict(rel_status),
        "by_predicate_status": dict(sorted(rel_pred_status.items())),
        "evidence_total": ev_total,
        "evidence_with_quote": ev_with_quote,
        "multi_source_relations": multi_source,
        "relation_declaring_docs": declaring_docs,
        "entity_declaring_docs_count": len(entity_docs),
        "diagnostics": dict(diag_codes),
        "diagnostics_detail": [
            {"code": d.code, "doc": d.document_id, "field": d.field, "label": d.label, "candidates": list(d.candidates)}
            for d in ent_graph.diagnostics
        ],
        "labels_shared_by_several_entities": ambiguous_labels,
        "scoped_entities": scoped,
        "derived_flows_reads_from_then_writes_to": flows,
        "build": ent_t,
        "build_peak_kib": round(ent_peak / 1024, 1),
        "fingerprint_ms": fp_t,
        "fingerprint": fp[:16],
    },
}
print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
