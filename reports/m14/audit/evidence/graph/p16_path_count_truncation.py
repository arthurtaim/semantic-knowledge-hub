"""P16: more shortest paths than the 3 shown — is the cut said? (and diamonds / cycles / self-loops cost)

World: S is read by INT-1..INT-5, each writes T → 5 shortest flow paths S→INT-i→T. The tool returns 3 with
`truncation.reasons=["path_count_limit"]`; what do the system fact and the answer say?
Then: a lattice of 12 diamond layers (4096 shortest paths), a cycle, a self-loop document edge — CPU and counters.
"""

from __future__ import annotations

import time

from probe_lib import Harness, app_client, ask, doc, ent, make_kb, rel, show
from app.services import graph as g
from app.services import graph_ops as ops

docs = [doc("AUD-SRC-001", type_="source", entities=[ent("SYS-S", "system", "Источник Альфа"), ent("SYS-T", "system", "Приёмник Бета")])]
for i in range(1, 6):
    docs.append(doc(f"AUD-INT-00{i}", entities=[ent(f"INT-{i}", "integration", f"Поток {i}")],
                    entity_relations=[rel(f"INT-{i}", "reads_from", "SYS-S"), rel(f"INT-{i}", "writes_to", "SYS-T")]))
root = make_kb("p16", docs)
h = Harness(root, m14=True)
r = h.call({"operation": "path", "graph": "entity", "entity_id": "ent:system:SYS-S", "target_entity_id": "ent:system:SYS-T", "mode": "flow"})
show("tool: paths returned / truncation", (len(r.payload["paths"]), r.payload["truncation"]))
show("tool: system fact truncated flag / value", (r.fact.truncated, r.fact.value))
h.close()
client = app_client(root, m14=True, tag="p16")
body = ask(client, "Как данные из Источник Альфа попадают в Приёмник Бета?")
show("answer", body["answer"])
show("state / partial", body["workflow"]["state"])

# lattice of diamonds in the document graph: 12 layers of 2 nodes → 4096 shortest paths
nodes, edges = {}, []
def node(i):
    nodes[g.doc_node_id(i)] = g.GraphNode(id=g.doc_node_id(i), kind="document", label=i, document_id=i, status="approved")
prev = ["L0-A"]; node("L0-A")
for layer in range(1, 13):
    cur = [f"L{layer}-A", f"L{layer}-B"]
    for c in cur:
        node(c)
        for p in prev:
            edges.append(g.GraphEdge(id=f"e:{p}:{c}", source=g.doc_node_id(p), target=g.doc_node_id(c), type="depends_on", origin="canonical_metadata", verified=True, declared_in=p, field="relations.depends_on", path="x", revision="r"))
    prev = cur
node("END"); edges += [g.GraphEdge(id=f"e:{p}:END", source=g.doc_node_id(p), target=g.doc_node_id("END"), type="depends_on", origin="canonical_metadata", verified=True, declared_in=p, field="relations.depends_on", path="x", revision="r") for p in prev]
# a cycle back and a self-loop
edges.append(g.GraphEdge(id="e:cycle", source=g.doc_node_id("END"), target=g.doc_node_id("L0-A"), type="depends_on", origin="canonical_metadata", verified=True, declared_in="END", field="relations.depends_on", path="x", revision="r"))
edges.append(g.GraphEdge(id="e:self", source=g.doc_node_id("L3-A"), target=g.doc_node_id("L3-A"), type="depends_on", origin="canonical_metadata", verified=True, declared_in="L3-A", field="relations.depends_on", path="x", revision="r"))
cg = g.CanonicalGraph("g", nodes, edges, [])
adj = ops.doc_adjacency(cg, predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
for target, length in (("L5-A", None), ("END", None)):
    t0 = time.process_time()
    res = ops.paths_between(adj, "L0-A", target, mode="flow")
    show(f"lattice path L0-A → {target}", (res.status, len(res.paths), [len(p) for p in res.paths], res.work.as_dict(), f"cpu={time.process_time()-t0:.4f}s"))
t0 = time.process_time()
hood = ops.neighbourhood(adj, "L3-A", hops=2)
show("neighbourhood around the self-loop node", (len(hood.steps), hood.work.as_dict(), f"cpu={time.process_time()-t0:.4f}s", [s.edge.id for s in hood.steps if s.edge.id == "e:self"]))
