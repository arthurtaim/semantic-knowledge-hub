"""P09: per-question work of the M14 specialist that is not bounded by the graph caps (runs on the event loop):
mentioned_labels over every label of the projection, display_name of EVERY entity (_entity_labels), _relation_quote's
linear scan of all relations per shown link. Synthetic projection of 50k / 200k entities."""
from __future__ import annotations
import sys, time
sys.argv = sys.argv[:1]
import importlib.util
spec = importlib.util.spec_from_file_location("p08", __file__.replace("p09_specialist_overheads.py", "p08_work_bounds.py"))
from app.services import graph_ops as ops
from app.services.entity_graph import DocRef, Entity, EntityGraph, EntityRelation, EvidenceRef

def ref(doc, field="entities[0]"):
    return EvidenceRef(document_id=doc, revision="r", status="approved", field=field, path="x.md")

for n in (50_000, 200_000):
    ents = {f"ent:attribute:A{j:06d}": Entity(f"ent:attribute:A{j:06d}", "attribute", f"A{j:06d}", f"Атрибут номер {j}", (f"attr{j}",), f"a{j:06d}", "verified", None, None, True, (ref(f"D{j%500}"),)) for j in range(n)}
    rels = [EntityRelation(f"rel:{j}", f"ent:attribute:A{j:06d}", "has_attribute", f"ent:attribute:A{j+1:06d}", "verified", (ref("D1", "entity_relations[0]"),)) for j in range(n - 1)]
    t0 = time.process_time(); g = EntityGraph("g", ents, rels, [], {}); build = time.process_time() - t0
    q = "Как данные из Атрибут номер 17 попадают в Атрибут номер 18 и что с attr99?" * 3
    t0 = time.process_time(); m = ops.mentioned_labels(g, q, limit=3); t1 = time.process_time() - t0
    t0 = time.process_time(); labels = {e: ops.display_name(g, e, lambda d: True) for e in g.entities}; t2 = time.process_time() - t0
    t0 = time.process_time()
    for _ in range(12):
        next((r for r in g.relations if r.id == "rel:none"), None)
    t3 = time.process_time() - t0
    print(f"n={n}: index build {build:.2f}s | mentioned_labels {t1:.3f}s -> {m} | _entity_labels {t2:.3f}s | 12× relation scan {t3:.3f}s")
