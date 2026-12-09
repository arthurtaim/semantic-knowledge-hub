"""P15: snapshot consistency when the entity projection of the pinned snapshot cannot be built (EG-09 fallback).

EntityGraphService.graph_for serves the last healthy projection (another generation) restricted to the visible
documents, marked `stale=True`. Does the M14 tool notice? Scenario: v1 declares INT-1 writes_to SYS-T; v2 (a new revision
of AUD-INT-001) REMOVES that relation; the v2 build fails (fault injection: the builder raises once).
"""

from __future__ import annotations

import asyncio
import json

from probe_lib import Harness, doc, ent, make_kb, rel, show
from app.services.entity_graph import EntityGraphService, build_entity_graph

docs = [
    doc("AUD-SRC-001", type_="source", entities=[ent("SYS-S", "system", "Источник Альфа"), ent("SYS-T", "system", "Приёмник Бета")]),
    doc("AUD-INT-001", entities=[ent("INT-1", "integration", "Поток Один")],
        entity_relations=[rel("INT-1", "reads_from", "SYS-S"), rel("INT-1", "writes_to", "SYS-T")]),
]
root = make_kb("p15", docs)
h = Harness(root, m14=True)
fail = {"on": False}


def builder(snapshot, generation):
    if fail["on"]:
        raise RuntimeError("synthetic projection failure")
    return build_entity_graph(snapshot, generation)


svc = EntityGraphService(h.knowledge, builder=builder)
h.executor._entity_graph = svc
r1 = h.call({"operation": "neighbors", "graph": "entity", "entity_id": "ent:integration:INT-1"})
show("v1 edges", [(e["predicate"], e["to"], e["revisions"]) for e in r1.payload["edges"]])

# v2: the relation INT-1 writes_to SYS-T is removed by a new revision of AUD-INT-001
_, text = doc("AUD-INT-001", entities=[ent("INT-1", "integration", "Поток Один")], entity_relations=[rel("INT-1", "reads_from", "SYS-S")],
              body="Версия 2: поток больше не пишет в Приёмник Бета.")
(root / "AUD-INT-001.md").write_text(text, encoding="utf-8")
fail["on"] = True
snap = h.snapshot()
show("pinned v2 revision of AUD-INT-001", snap.get("AUD-INT-001").revision)
show("v2 declares", [(r.subject, r.predicate.value, r.object) for r in snap.get("AUD-INT-001").entity_relations])
r2 = h.call({"operation": "neighbors", "graph": "entity", "entity_id": "ent:integration:INT-1"})
show("v2 (projection failed) tool outcome", r2.outcome)
show("v2 edges as the tool returns them", json.dumps([(e["predicate"], e["to"], e["eligibility"], e["confirmed"], e["revisions"]) for e in r2.payload.get("edges", [])], ensure_ascii=False))
show("payload mentions stale?", "stale" in json.dumps(r2.payload, ensure_ascii=False))
eg = asyncio.run(svc.graph_for(snap, "g2"))
show("projection served: stale flag / generation", (eg.stale, eg.generation))
h.close()
