"""P12: differential hidden-world test (T04, T13, diagnostics): every M14 graph_inspect operation for reader-b, who
cannot see AUD-HID-001, must equal the owner's result in a world physically WITHOUT AUD-HID-001 (volatile fields
stripped). AUD-HID-001: adds alias «Секрет» to SYS-CORE (same key, approved), declares SYS-H2 named «Ядро» (= an alias of
the visible SYS-CORE), re-declares INT-1 writes_to SYS-CORE (a second source — T13) with a quote, declares an edge whose
end is unknown (a diagnostic) and a key/alias conflict.
"""

from __future__ import annotations

import json

from probe_lib import Harness, doc, ent, make_kb, rel, show
from app.domain.models import UserContext

READER = UserContext(user_id="reader-b", display_name="Reader B")
OWNER = UserContext(user_id="owner", display_name="Owner")
VISIBLE = [
    doc("AUD-SRC-001", type_="source", entities=[ent("SYS-CORE", "system", "Core Banking", aliases=["Ядро"]), ent("DS-OUT", "dataset", "Выход")]),
    doc("AUD-INT-001", entities=[ent("INT-1", "integration", "Поток Один")],
        entity_relations=[rel("INT-1", "reads_from", "SYS-CORE"), rel("INT-1", "writes_to", "DS-OUT")]),
]
HIDDEN = doc("AUD-HID-001", entities=[ent("SYS-CORE", "system", "Core Banking", aliases=["Секрет"]), ent("SYS-H2", "system", "Ядро"), ent("DS-OUT", "dataset", "Выход")],
             entity_relations=[rel("INT-1", "reads_from", "SYS-CORE", quote="Поток Один читает из Core Banking ежедневно"),
                               rel("INT-1", "writes_to", "SYS-NOWHERE")],
             body="Поток Один читает из Core Banking ежедневно. Секретная деталь.")
full = make_kb("p12-full", VISIBLE + [HIDDEN])
without = make_kb("p12-without", VISIBLE)
reader_h = Harness(full, m14=True, hidden={"reader-b": frozenset({"AUD-HID-001"})})
world_h = Harness(without, m14=True)

CALLS = [
    {"operation": "resolve", "graph": "entity", "label": "Ядро"},
    {"operation": "resolve", "graph": "entity", "label": "Секрет"},
    {"operation": "resolve", "graph": "entity", "label": "core banking"},
    {"operation": "neighbors", "graph": "entity", "entity_id": "ent:system:SYS-CORE"},
    {"operation": "neighbors", "graph": "entity", "entity_id": "ent:integration:INT-1", "depth": 2},
    {"operation": "path", "graph": "entity", "entity_id": "ent:system:SYS-CORE", "target_entity_id": "ent:dataset:DS-OUT", "mode": "flow"},
    {"operation": "entity_documents", "graph": "entity", "entity_id": "ent:system:SYS-CORE"},
    {"operation": "evidence_lookup", "graph": "entity", "item_id": "rel:ent:integration:INT-1>reads_from>ent:system:SYS-CORE"},
    {"operation": "evidence_lookup", "graph": "entity", "item_id": "ent:system:SYS-H2"},
    {"operation": "diagnostics", "graph": "entity", "entity_id": "ent:system:SYS-CORE"},
    {"operation": "diagnostics", "graph": "entity", "item_id": "AUD-HID-001"},
    {"operation": "diagnostics", "graph": "entity", "item_id": "SYS-NOWHERE"},
    {"operation": "neighbors", "graph": "entity", "entity_id": "ent:system:SYS-H2"},
]
VOLATILE = {"generation", "as_of", "ref", "fact_ref", "cid", "snapshot_version"}


def strip(x):
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k not in VOLATILE}
    if isinstance(x, list):
        return [strip(v) for v in x]
    return x


def view(r):
    fact = r.fact.model_dump(mode="json") if getattr(r, "fact", None) is not None else None
    return strip({"outcome": r.outcome, "payload": r.payload, "fact": fact, "error": getattr(r, "error_code", None), "message": getattr(r, "message", None)})


diffs = 0
for args in CALLS:
    a = view(reader_h.call(args, reader=READER))
    b = view(world_h.call(args, reader=OWNER))
    same = json.dumps(a, sort_keys=True, ensure_ascii=False) == json.dumps(b, sort_keys=True, ensure_ascii=False)
    dump = json.dumps(a, ensure_ascii=False)
    leak = [w for w in ("AUD-HID-001", "Секрет", "SYS-H2", "SYS-NOWHERE", "ежедневно") if w in dump and w not in json.dumps(args, ensure_ascii=False)]
    print(f"{'SAME' if same else 'DIFF'} leak={leak} {args['operation']} {json.dumps({k: v for k, v in args.items() if k != 'operation'}, ensure_ascii=False)}")
    if not same:
        diffs += 1
        print("   reader:", json.dumps(a, ensure_ascii=False)[:900])
        print("   world :", json.dumps(b, ensure_ascii=False)[:900])
show("calls differing from the hidden-free world", diffs)

# T13 as the owner who sees both declarations: the reads_from relation stands on two documents
own = Harness(full, m14=True)
r = own.call({"operation": "evidence_lookup", "graph": "entity", "item_id": "rel:ent:integration:INT-1>reads_from>ent:system:SYS-CORE"})
show("T13 owner: declarations of reads_from", [(e["document_id"], e["support"], e.get("excerpt")) for e in r.payload["evidence"]])
