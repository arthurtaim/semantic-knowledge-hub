"""Child-process probe of graph_ops work limits on synthetic entity graphs.
argv: shape size -> prints one JSON line. CPU = time.process_time in THIS process; `edge_views` counts every
entity_edge() construction (real work), against Work.examined / Work.visited (counted work)."""
from __future__ import annotations

import json
import os
import sys
import time

from app.services import entity_graph as eg
from app.services import graph_ops as ops

shape, size = sys.argv[1], int(sys.argv[2])
calls = {"edge_views": 0}
_real_entity_edge = ops.entity_edge


def counting_entity_edge(*a, **k):
    calls["edge_views"] += 1
    return _real_entity_edge(*a, **k)


ops.entity_edge = counting_entity_edge


def ref(doc: str, status: str = "approved", field: str = "entities[0]") -> eg.EvidenceRef:
    return eg.EvidenceRef(doc, "rev1", status, field, f"bench/{doc}.md")


def ent(key: str, kind: str, name: str | None = None, aliases=(), docs=("DOC-1",), status="verified", dstatus="approved"):
    eid = f"ent:{kind}:{key}"
    return eid, eg.Entity(eid, kind, key, name or key, tuple(aliases), key.casefold(), status, None, None, True,
                          tuple(ref(d, dstatus) for d in docs))


entities: dict[str, eg.Entity] = {}
relations: list[eg.EntityRelation] = []
docs_status: dict[str, str] = {"DOC-1": "approved", "DOC-DRAFT": "draft"}


def add(e):
    entities[e[0]] = e[1]
    return e[0]


def rel(n: int, s: str, p: str, o: str, doc="DOC-1", status="verified", dstatus="approved"):
    relations.append(eg.EntityRelation(f"rel{n:08d}", s, p, o, status, (ref(doc, dstatus, f"entity_relations[{n}]"),)))


n = 0
if shape in ("hub", "hub_draft"):
    hub = add(ent("SYS-HUB", "system", "Хаб"))
    cat = add(ent("SYS-CAT", "system", "Каталог"))
    draft = shape == "hub_draft"
    for i in range(size):
        it = add(ent(f"INT-{i:06d}", "integration"))
        if draft:  # every edge declared only by a draft: a reader without drafts admits none
            rel(n, it, "reads_from", hub, "DOC-DRAFT", "declared", "draft"); n += 1
            rel(n, it, "writes_to", cat, "DOC-DRAFT", "declared", "draft"); n += 1
        else:
            rel(n, it, "reads_from", hub); n += 1
            rel(n, it, "writes_to", cat); n += 1
    start, target = hub, cat
elif shape == "hub_multi":  # like m14_bench, but EVERY document (48 integrations each) also declares the hub
    ndocs = max(1, size // 48)
    doc_ids = [f"DOC-H{d:05d}" for d in range(ndocs)]
    for d in doc_ids:
        docs_status[d] = "approved"
    hub = add(ent("SYS-HUB", "system", "Хаб", docs=doc_ids))
    cat = add(ent("SYS-CAT", "system", "Каталог", docs=doc_ids))
    for i in range(size):
        d = doc_ids[i % ndocs]
        it = add(ent(f"INT-{i:06d}", "integration", docs=(d,)))
        rel(n, it, "reads_from", hub, d); n += 1
        rel(n, it, "writes_to", cat, d); n += 1
    start, target = hub, cat
elif shape == "diamond":  # layers of width w fully connected; size = w; 5 layers -> w^5 shortest paths
    w = size
    src = add(ent("SYS-SRC", "system")); dst = add(ent("SYS-DST", "system"))
    layers = [[add(ent(f"DS-{L}-{i:05d}", "dataset")) for i in range(w)] for L in range(4)]
    for x in layers[0]:
        rel(n, x, "reads_from", src); n += 1  # walk src->x along data? reads_from stored x->src; flow src->x
    for L in range(3):
        for a in layers[L]:
            for b in layers[L + 1]:
                rel(n, b, "reads_from", a); n += 1
    for x in layers[3]:
        rel(n, dst, "reads_from", x); n += 1
    start, target = src, dst
elif shape == "cycle":  # a ring of `size` nodes with chords and self-loops; target unreachable
    nodes = [add(ent(f"DS-C-{i:06d}", "dataset")) for i in range(size)]
    for i, a in enumerate(nodes):
        rel(n, a, "reads_from", nodes[(i + 1) % size]); n += 1
        rel(n, a, "reads_from", nodes[(i + 7) % size]); n += 1
        rel(n, a, "reads_from", a); n += 1  # self-loop from a broken import
    lonely = add(ent("DS-LONELY", "dataset"))
    start, target = nodes[0], lonely
elif shape == "alias":  # `size` entities sharing ONE name (alias explosion, T45)
    for i in range(size):
        add(ent(f"SYS-A{i:06d}", "system", "Общий источник", aliases=("общий", f"alias {i}")))
    start = target = next(iter(entities))
else:
    raise SystemExit("shape?")

t0 = time.process_time()
graph = eg.EntityGraph("gen", entities, relations, [], {"DOC-1": None, "DOC-DRAFT": None})
build_cpu = time.process_time() - t0


def doc_ok(d: str) -> bool:  # the reader included approved only
    return docs_status.get(d) == "approved"


row: dict[str, object] = {"shape": shape, "size": size, "entities": len(entities), "relations": len(relations),
                          "projection_post_init_cpu_s": round(build_cpu, 4)}


def measure(name, fn):
    calls["edge_views"] = 0
    t = time.process_time()
    out = fn()
    row[name] = {"cpu_s": round(time.process_time() - t, 4), "edge_views": calls["edge_views"], **(out or {})}


if shape != "alias":
    adj = ops.entity_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT, declared_ok=doc_ok)
    adj_all = ops.entity_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_ALL, declared_ok=None)

    def hood(a, depth):
        def f():
            h = ops.neighbourhood(a, start, direction="both", hops=depth, limit=12)
            return {"work": h.work.as_dict(), "steps_shown": len(h.steps), "total_edges": h.total_edges}
        return f

    measure("neighbours_d1", hood(adj, 1))
    measure("neighbours_d2", hood(adj, 2))
    measure("neighbours_d2_all", hood(adj_all, 2))

    def path(mode, a):
        def f():
            r = ops.paths_between(a, start, target, mode=mode, known=lambda x: x in graph.entities)
            return {"status": r.status, "paths": len(r.paths), "work": r.work.as_dict()}
        return f

    measure("path_connected", path("connected", adj))
    measure("path_flow", path("flow", adj))
    measure("path_flow_all", path("flow", adj_all))

    def flows():
        fl, w = ops.derived_flows(graph, start, eligible=ops.ELIGIBLE_DEFAULT, declared_ok=doc_ok)
        return {"flows": len(fl), "work": w.as_dict()}

    measure("derived_flows", flows)

# graph specialist helpers that scale with the WHOLE projection (no cap)
def labels_all():
    _ = {e: ops.display_name(graph, e, doc_ok) for e in graph.entities}
    return {"entities": len(graph.entities)}


measure("entity_labels_all", labels_all)


def relation_scan():
    target_id = relations[-1].id if relations else ""
    for _ in range(12):  # _relation_quote: one linear scan per shown link (MAX_LINKS = 12)
        next((r for r in graph.relations if r.id == target_id), None)
    return {}


measure("relation_quote_scan_x12", relation_scan)


def recheck_index():
    _ = frozenset(graph.entities)
    _ = {r.id: tuple(dict.fromkeys(e.document_id for e in r.evidence)) for r in graph.relations}
    return {}


measure("graph_now_index", recheck_index)


def resolve():
    r = ops.resolve_entity(graph, "Общий источник" if shape == "alias" else "Хаб", declared_ok=doc_ok)
    return {"status": r.status, "total": r.total}


measure("resolve", resolve)

question = ("Какие интеграции читают данные из Хаб и Общий источник? " * 40)[:2000]


def mentions():
    return {"found": ops.mentioned_labels(graph, question, limit=3), "labels": len(graph.by_label)}


measure("mentioned_labels", mentions)
row["loadavg"] = os.getloadavg()
print(json.dumps(row, ensure_ascii=False))
