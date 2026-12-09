"""M14.E0 read-only: connected components of the document graph (typed only / typed+references) from the mentions JSON."""
import json, sys, collections
d = json.load(open(sys.argv[1]))
docs = {x["id"]: x for x in d["docs"]}
def comps(edges):
    parent = {k: k for k in docs}
    def f(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x
    for a, b in edges:
        if a in docs and b in docs:
            parent[f(a)] = f(b)
    groups = collections.defaultdict(list)
    for k in docs: groups[f(k)].append(k)
    return sorted(groups.values(), key=len, reverse=True)
typed = [(x["id"], t.split(":", 1)[1]) for x in docs.values() for t in x["typed"]]
c1 = comps(typed)
print("typed-only components:", len(c1), "sizes:", [len(g) for g in c1])
for g in c1[:6]: print("  ", len(g), sorted(g)[:40])
print("isolated (no typed edge):", sum(1 for g in c1 if len(g) == 1))
