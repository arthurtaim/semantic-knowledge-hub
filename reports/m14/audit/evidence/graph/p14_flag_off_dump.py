"""P14: flag-off compatibility — dump the M13 graph_inspect operations (links / neighbours / path) and the
explain_graph answer on a scratch copy of the 83-document base. Run on the M14 tree (flag off) and on base, then diff
the two JSON dumps (p14_diff.py)."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from probe_lib import ALL, APPROVED, SCR, Harness, app_client, ask

tag = sys.argv[1]
src = Path.cwd().parent / "fixtures" / "knowledge"
root = SCR / "kb" / f"p14-{tag}"
if root.exists():
    shutil.rmtree(root)
shutil.copytree(src, root)
h = Harness(root, m14=False)
docs = sorted(h.snapshot().documents)
VOL = {"generation", "as_of", "ref", "fact_ref"}


def strip(x):
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k not in VOL}
    if isinstance(x, list):
        return [strip(v) for v in x]
    return x


out: dict[str, object] = {}
pairs = [("DEMO-PROC-004", "DEMO-GOV-001"), ("DEMO-INT-002", "DEMO-SRC-007"), ("DEMO-PROC-002", "DEMO-GOV-009"), ("SEM-ARCH-001", "DEMO-INT-018"), ("DEMO-INT-017", "DEMO-INT-013")]
for allowed_name, allowed in (("approved", APPROVED), ("all", ALL)):
    for d in docs[::4]:
        for op in ({"operation": "links", "document_id": d, "direction": "both", "limit": 50},
                   {"operation": "neighbours", "document_id": d, "depth": 2, "limit": 50}):
            r = h.call(op, allowed=allowed)
            out[f"{allowed_name}|{json.dumps(op, sort_keys=True)}"] = strip({"outcome": r.outcome, "payload": r.payload, "fact": r.fact.model_dump(mode="json") if r.fact else None})
    for a, b in pairs:
        op = {"operation": "path", "document_id": a, "target_id": b}
        r = h.call(op, allowed=allowed)
        out[f"{allowed_name}|{json.dumps(op, sort_keys=True)}"] = strip({"outcome": r.outcome, "payload": r.payload, "fact": r.fact.model_dump(mode="json") if r.fact else None})
r = h.call({"operation": "neighbors", "document_id": "DEMO-INT-001"})
out["neighbors(m14 op)"] = strip({"outcome": getattr(r, "outcome", None), "payload": r.payload})
h.close()

client = app_client(root, m14=False, tag=f"p14-{tag}")
for q in ("Как связаны DEMO-PROC-004 и DEMO-GOV-001?", "Какие связи у DEMO-INT-001?", "Кто отправляет данные в Data Catalog?", "Как данные из ARIS попадают в Catalog?"):
    body = ask(client, q)
    out[f"ask|{q}"] = {"answer": body["answer"], "links": body["workflow"].get("links")}
(SCR / f"p14_{tag}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
print("written", len(out))
