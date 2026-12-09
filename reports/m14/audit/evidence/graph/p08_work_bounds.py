"""P08: work actually done vs the declared per-call bounds (200 visited / 500 examined / depth 2 / path 6 / 3 paths).

Synthetic EntityGraph built from the projection dataclasses (as tests/test_m14_graph_ops.py does). Every adjacency call is
instrumented: `views` counts the Edge views the adjacency built (entity_edge + admitted_status per relation), which is
the real work; `examined`/`visited` are what the call REPORTS. CPU time via time.process_time (other auditors run in
parallel).
"""

from __future__ import annotations

import sys
import time

from app.services import graph_ops as ops
from app.services.entity_graph import DocRef, Entity, EntityGraph, EntityRelation, EvidenceRef


def ref(doc: str, field: str = "entity_relations[0]") -> EvidenceRef:
    return EvidenceRef(document_id=doc, revision=f"rev-{doc}", status="approved", field=field, path=f"{doc}.md")


def entity(kind: str, key: str) -> Entity:
    return Entity(f"ent:{kind}:{key}", kind, key, key, (), key.casefold(), "verified", None, None, True,
                  (ref("SYN-DOC-001", "entities[0]"),))


def relation(s: str, p: str, o: str) -> EntityRelation:
    return EntityRelation(f"rel:{s}>{p}>{o}", s, p, o, "verified", (ref("SYN-DOC-001"),))


def graph(ents: list[Entity], rels: list[EntityRelation]) -> EntityGraph:
    return EntityGraph("g", {e.id: e for e in ents}, rels, [],
                       {"SYN-DOC-001": DocRef("SYN-DOC-001", "Док", "approved", "rev-SYN-DOC-001", "x.md")})


class Counted:
    def __init__(self, adj):
        self.adj = adj
        self.views = 0
        self.calls = 0

    def __call__(self, node):
        self.calls += 1
        for step in self.adj(node):
            self.views += 1
            yield step


def doc_ok(_d: str) -> bool:
    return True


def run(label, fn):
    t0 = time.process_time()
    out = fn()
    dt = time.process_time() - t0
    print(f"{label}: cpu={dt:.3f}s {out}")


def hub_world(n: int) -> EntityGraph:
    """A dataset hub written by n integrations (in-edges), plus one attribute."""
    hub = entity("dataset", "HUB")
    ints = [entity("integration", f"I{i:06d}") for i in range(n)]
    rels = [relation(i.id, "writes_to", hub.id) for i in ints]
    return graph([hub, *ints], rels)


for n in [int(x) for x in (sys.argv[1:] or ["1000", "10000", "50000"])]:
    g = hub_world(n)
    hub = "ent:dataset:HUB"
    adj = Counted(ops.entity_adjacency(g, predicates=None, eligible=ops.ELIGIBLE_DEFAULT, declared_ok=doc_ok))

    def s1():
        hood = ops.neighbourhood(adj, hub, hops=1)
        return f"reported visited={hood.work.visited} examined={hood.work.examined} reasons={hood.work.reasons} | actual edge views={adj.views} adjacency calls={adj.calls}"

    run(f"S1 neighbors depth1 of a hub with {n} in-edges", s1)

    adj2 = Counted(ops.entity_adjacency(g, predicates=None, eligible=ops.ELIGIBLE_DEFAULT, declared_ok=doc_ok))

    def s2():
        # from one integration: level 0 = I0 (1 edge to hub), level 1 = hub (n edges), depth 1 → the hub's adjacency is
        # materialised only to set beyond_depth
        hood = ops.neighbourhood(adj2, "ent:integration:I000000", hops=1)
        return f"reported visited={hood.work.visited} examined={hood.work.examined} beyond_depth={hood.work.beyond_depth} | actual edge views={adj2.views}"

    run(f"S2 neighbors depth1 of a leaf next to that hub (n={n})", s2)

    adj3 = Counted(ops.entity_adjacency(g, predicates=None, eligible=ops.ELIGIBLE_DEFAULT, declared_ok=doc_ok))

    def s3():
        flows, work = ops.derived_flows(g, hub, declared_ok=doc_ok)
        return f"flows={len(flows)} reported examined={work.examined} reasons={work.reasons}"

    run(f"S3 derived_flows of the hub (n={n})", s3)


# S4: 199 hubs one hop away, each with m edges: depth 1 from the centre → the frontier (level 1) hubs are all expanded
# beyond the bound (to compute beyond_depth); depth 2 → examined cap stops, but the last level is expanded again.
def star_of_hubs(k: int, m: int) -> EntityGraph:
    centre = entity("constraint", "CENTRE")
    hubs = [entity("dataset", f"H{h:03d}") for h in range(k)]
    attrs = [entity("attribute", f"A{h:03d}-{j:05d}") for h in range(k) for j in range(m)]
    rels = [relation(centre.id, "applies_to", h.id) for h in hubs]
    rels += [relation(f"ent:dataset:H{h:03d}", "has_attribute", f"ent:attribute:A{h:03d}-{j:05d}") for h in range(k) for j in range(m)]
    return graph([centre, *hubs, *attrs], rels)


g4 = star_of_hubs(199, 1000)
for hops in (1, 2):
    adj4 = Counted(ops.entity_adjacency(g4, predicates=None, eligible=ops.ELIGIBLE_DEFAULT, declared_ok=doc_ok))

    def s4():
        hood = ops.neighbourhood(adj4, "ent:constraint:CENTRE", hops=hops)
        return f"reported visited={hood.work.visited} examined={hood.work.examined} reasons={hood.work.reasons} beyond={hood.work.beyond_depth} | actual edge views={adj4.views} calls={adj4.calls}"

    run(f"S4 neighbors depth{hops} from a centre with 199 hubs × 1000 attributes ({len(g4.relations)} relations)", s4)


# S5: flow-mode path whose layer holds a hub of non-flow (structural) edges: `_passes` filters BEFORE work.examine()
def flow_trap(m: int) -> EntityGraph:
    s = entity("system", "S")
    t = entity("system", "T")
    i = entity("integration", "I")
    d = entity("dataset", "D")
    attrs = [entity("attribute", f"A{j:06d}") for j in range(m)]
    rels = [relation(i.id, "reads_from", s.id), relation(i.id, "writes_to", d.id)]
    rels += [relation(d.id, "has_attribute", a.id) for a in attrs]
    return graph([s, t, i, d, *attrs], rels)


for m in (10000, 100000):
    g5 = flow_trap(m)
    adj5 = Counted(ops.entity_adjacency(g5, predicates=None, eligible=ops.ELIGIBLE_DEFAULT, declared_ok=doc_ok))

    def s5():
        res = ops.paths_between(adj5, "ent:system:S", "ent:system:T", mode="flow")
        return f"status={res.status} reported visited={res.work.visited} examined={res.work.examined} reasons={res.work.reasons} | actual edge views={adj5.views}"

    run(f"S5 flow path S→T past a dataset with {m} has_attribute edges", s5)

    adj6 = Counted(ops.entity_adjacency(g5, predicates=None, eligible=ops.ELIGIBLE_DEFAULT, declared_ok=doc_ok))

    def s6():
        res = ops.paths_between(adj6, "ent:system:S", "ent:system:T", mode="connected", max_length=2)
        return f"status={res.status} reported visited={res.work.visited} examined={res.work.examined} reasons={res.work.reasons} | actual edge views={adj6.views}"

    run(f"S6 connected path S→T (T isolated) with {m} attributes", s6)


# S7: derived flows cross product — an integration reading 250 and writing 250 datasets
def cross(n: int) -> EntityGraph:
    i = entity("integration", "I")
    src = [entity("dataset", f"S{j:04d}") for j in range(n)]
    dst = [entity("dataset", f"T{j:04d}") for j in range(n)]
    rels = [relation(i.id, "reads_from", s.id) for s in src] + [relation(i.id, "writes_to", d.id) for d in dst]
    return graph([i, *src, *dst], rels)


g7 = cross(240)


def s7():
    flows, work = ops.derived_flows(g7, "ent:integration:I", declared_ok=doc_ok)
    return f"flows returned={len(flows)} examined={work.examined} reasons={work.reasons}"


run("S7 derived_flows of an integration with 240 reads × 240 writes", s7)
