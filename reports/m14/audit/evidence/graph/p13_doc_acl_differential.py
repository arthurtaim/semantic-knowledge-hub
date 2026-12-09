"""P13: the same differential test on the DOCUMENT graph: reader-b cannot see AUD-HID-002, which sits on the owner's
shortest path AUD-A → AUD-HID-002 → AUD-C and declares an edge to AUD-C."""
from __future__ import annotations
import json
from probe_lib import Harness, doc, make_kb, show
from app.domain.models import UserContext
import p12_acl_differential as base  # noqa: F401  (reuses strip/view)
READER = UserContext(user_id="reader-b", display_name="Reader B")
OWNER = UserContext(user_id="owner", display_name="Owner")
VIS = [
    doc("AUD-A-001", type_="architecture", relations={"depends_on": ["AUD-HID-002"]}, related_ids=["AUD-L-001"]),
    doc("AUD-L-001", type_="guide", related_ids=["AUD-M-001"]),
    doc("AUD-M-001", type_="guide", related_ids=["AUD-C-001"]),
    doc("AUD-C-001", type_="architecture"),
]
HID = doc("AUD-HID-002", type_="architecture", relations={"depends_on": ["AUD-C-001"]})
full = make_kb("p13-full", VIS + [HID]); without = make_kb("p13-without", VIS)
r = Harness(full, m14=True, hidden={"reader-b": frozenset({"AUD-HID-002"})}); w = Harness(without, m14=True)
CALLS = [
    {"operation": "neighbors", "graph": "document", "document_id": "AUD-A-001", "depth": 2},
    {"operation": "path", "graph": "document", "document_id": "AUD-A-001", "target_id": "AUD-C-001"},
    {"operation": "path", "graph": "document", "document_id": "AUD-A-001", "target_id": "AUD-C-001", "mode": "flow"},
    {"operation": "diagnostics", "graph": "document", "document_id": "AUD-A-001"},
    {"operation": "evidence_lookup", "graph": "document", "item_id": "edge:AUD-HID-002:depends_on:AUD-C-001"},
    {"operation": "resolve", "graph": "document", "label": "AUD-HID-002"},
]
for args in CALLS:
    a = base.view(r.call(args, reader=READER)); b = base.view(w.call(args, reader=OWNER))
    same = json.dumps(a, sort_keys=True, ensure_ascii=False) == json.dumps(b, sort_keys=True, ensure_ascii=False)
    print(("SAME" if same else "DIFF"), args)
    if not same:
        print("  reader:", json.dumps(a, ensure_ascii=False)[:700]); print("  world :", json.dumps(b, ensure_ascii=False)[:700])
o = Harness(full, m14=True)
p = o.call({"operation": "path", "graph": "document", "document_id": "AUD-A-001", "target_id": "AUD-C-001"})
show("owner path (control has teeth)", [[(e["from"], e["predicate"], e["to"]) for e in x["edges"]] for x in p.payload["paths"]])
