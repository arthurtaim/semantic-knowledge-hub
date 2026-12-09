"""P06: on a scratch COPY of the 83-document synthetic base.

(1) NC-08 (developer's own R1 control): path DEMO-PROC-004 → DEMO-GOV-001 for an approved-only reader. The M14 tool
    (flag on): does the path still run through DEMO-GOV-012 (in_review) and is it `confirmed`?
(2) flow mode mixing `depends_on` (dependent → dependency) with data predicates (producer → consumer): enumerate the
    flow-mode paths of length 2 that pass a depends_on edge and a consumes/produces/derived_from edge.
(3) compose: «данные идут» for a depends_on edge.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from probe_lib import APPROVED, SCR, Harness, show

FIX = Path(__file__).resolve().parent
src = Path.cwd().parent / "fixtures" / "knowledge"
root = SCR / "kb" / "fixture-copy"
if root.exists():
    shutil.rmtree(root)
shutil.copytree(src, root)
m14 = "--off" not in sys.argv
h = Harness(root, m14=m14)
if not m14:
    r = h.call({"operation": "path", "document_id": "DEMO-PROC-004", "target_id": "DEMO-GOV-001"})
    show("(1-base) M13 path PROC-004 → GOV-001", [(e.get("from"), e.get("relation"), e.get("to"), e.get("confirmed")) for e in r.payload["edges"]])
    sys.exit(0)
r = h.call({"operation": "path", "graph": "document", "document_id": "DEMO-PROC-004", "target_id": "DEMO-GOV-001"})
snap = h.snapshot()
show("(1) M14 path PROC-004 → GOV-001 (approved-only reader)", json.dumps([
    {"confirmed": p["confirmed"], "edges": [(e["from"], snap.get(e["from"]).status.value, e["predicate"], e["to"], snap.get(e["to"]).status.value, e["eligibility"]) for e in p["edges"]]}
    for p in r.payload["paths"]], ensure_ascii=False))

# (2) mixed-convention flow paths over the real fixture graph
import asyncio

from app.services import graph_ops as ops

graph = asyncio.run(h.executor._graph.graph_for(snap, "g"))
adj = ops.doc_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
mixed = []
for node in sorted({e.source for e in graph.edges if e.type == "depends_on"}):
    a = node.removeprefix("doc:")
    for s1 in adj(a):
        if s1.edge.predicate != "depends_on" or not ops._passes(s1, "flow"):
            continue
        for s2 in adj(s1.end):
            if s2.edge.predicate in ("consumes", "produces", "derived_from") and ops._passes(s2, "flow") and s2.end != a:
                mixed.append((a, "depends_on", s1.end, s2.edge.predicate, s2.edge.source, "→", s2.end))
show("(2) flow-mode 2-step chains depends_on + data predicate (count)", len(mixed))
for row in mixed[:6]:
    print("   ", row)
if mixed:
    a, _, mid, pred, _, _, c = mixed[0]
    r = h.call({"operation": "path", "graph": "document", "document_id": a, "target_id": c, "mode": "flow"})
    show(f"(2) tool flow path {a} → {c}", json.dumps([{"meaning": p["meaning"], "confirmed": p["confirmed"], "edges": [(e["from"], e["predicate"], e["to"], e["flow"]) for e in p["edges"]]} for p in r.payload["paths"]], ensure_ascii=False))
h.close()
