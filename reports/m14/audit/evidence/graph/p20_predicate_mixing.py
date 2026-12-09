"""P20: predicate vocabularies of the two graphs in ONE argument schema — is a document predicate accepted for the entity
graph (and vice versa), and what filter is then applied / reported?"""
from probe_lib import Harness, SCR, show
import p01_entity_semantics  # builds kb/p01 (prints its own output first)
h = Harness(SCR / "kb" / "p01", m14=True)
r = h.call({"operation": "neighbors", "graph": "entity", "entity_id": "ent:system:SYS-S", "relations": ["depends_on"]})
show("entity graph + document relations=[depends_on]", (r.outcome, r.fact.effective_filters if r.fact else r.payload, [(e["predicate"]) for e in r.payload.get("edges", [])]))
r = h.call({"operation": "path", "graph": "entity", "entity_id": "ent:system:SYS-S", "target_entity_id": "ent:dataset:DS-Q", "relations": ["references"]})
show("entity path + relations=[references]", (r.outcome, r.payload.get("status"), [[e["predicate"] for e in p["edges"]] for p in r.payload.get("paths", [])]))
r = h.call({"operation": "neighbors", "graph": "document", "document_id": "AUD-INT-001", "predicates": ["reads_from"]})
show("document graph + entity predicates=[reads_from]", (r.outcome, r.payload.get("message") or [(e["predicate"]) for e in r.payload.get("edges", [])]))
