"""P01: entity-graph semantics through the real executor (graph_inspect, M14 on).

World: S (system) <-reads- INT-1 ; INT-2 -writes-> T (system) ; RULE-X applies_to INT-1 and INT-2 (connects them);
INT-3 reads S and writes DS-Q (a real flow). Checks: derived flows never join two different integrations; flow path
S→T is not found; the connected path S…T exists and what it carries; direction fields.
"""

from __future__ import annotations

import json

from probe_lib import ALL, Harness, doc, ent, make_kb, rel, show

docs = [
    doc("AUD-SRC-001", type_="source", entities=[ent("SYS-S", "system", "Источник Альфа"), ent("SYS-T", "system", "Приёмник Бета")]),
    doc("AUD-DS-001", type_="dataset", entities=[ent("DS-Q", "dataset", "Витрина Кью")]),
    doc("AUD-INT-001", entities=[ent("INT-1", "integration", "Поток Один")], entity_relations=[rel("INT-1", "reads_from", "SYS-S")]),
    doc("AUD-INT-002", entities=[ent("INT-2", "integration", "Поток Два")], entity_relations=[rel("INT-2", "writes_to", "SYS-T")]),
    doc("AUD-INT-003", entities=[ent("INT-3", "integration", "Поток Три")], entity_relations=[rel("INT-3", "reads_from", "SYS-S"), rel("INT-3", "writes_to", "DS-Q")]),
    doc("AUD-STD-001", type_="standard", entities=[ent("RULE-X", "constraint", "Правило Икс")], entity_relations=[rel("RULE-X", "applies_to", "INT-1"), rel("RULE-X", "applies_to", "INT-2")]),
]
root = make_kb("p01", docs)
h = Harness(root, m14=True)
S, T, Q = "ent:system:SYS-S", "ent:system:SYS-T", "ent:dataset:DS-Q"

eg = __import__("asyncio").run(h.entity_graph.graph_for(h.snapshot(), "g"))
show("entities", sorted(eg.entities))
show("relations", [r.id for r in eg.relations])
show("diagnostics", [(d.code, d.message) for d in eg.diagnostics])

for target in (S, T, Q):
    r = h.call({"operation": "neighbors", "graph": "entity", "entity_id": target})
    show(f"derived flows around {target}", [(f["from"], f["via"], f["to"]) for f in r.payload["derived_flows"]])

for mode in ("flow", "connected"):
    r = h.call({"operation": "path", "graph": "entity", "entity_id": S, "target_entity_id": T, "mode": mode})
    p = r.payload
    show(f"path S->T mode={mode}", json.dumps({
        "status": p["status"],
        "paths": [
            {"meaning": x["meaning"], "confirmed": x["confirmed"],
             "edges": [(e["from"], e["predicate"], e["to"], e["traversal"], e["flow"]) for e in x["edges"]]}
            for x in p["paths"]
        ],
        "truncation": p["truncation"],
    }, ensure_ascii=False, indent=1))
    if r.fact:
        show("fact", (r.fact.label, r.fact.value, r.fact.truncated, [i.title for i in r.fact.items]))

r = h.call({"operation": "path", "graph": "entity", "entity_id": S, "target_entity_id": Q, "mode": "flow"})
show("flow path S->Q", [(e["from"], e["predicate"], e["to"], e["traversal"], e["flow"]) for x in r.payload["paths"] for e in x["edges"]])
r = h.call({"operation": "path", "graph": "entity", "entity_id": Q, "target_entity_id": S, "mode": "flow"})
show("flow path Q->S (reverse must not be found)", r.payload["status"])
h.close()
