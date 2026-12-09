"""P02: the explain_graph specialist end-to-end (M14 on, mock provider) on wrong-chain worlds.

Q1: «Как данные из Источник Альфа попадают в Приёмник Бета?» where only a CONNECTED path exists (INT-1 reads S, INT-2
writes T, a rule applies to both) — what does the answer say: is the path marked as «connected, not a data flow»?
Q2: «Передаёт ли Приёмник Бета данные в Источник Альфа?» on a world where the data goes S→T only (the reverse
attempt b→a flow is found) — is the direction of the found flow (opposite to the question) said?
"""

from __future__ import annotations

import json

from probe_lib import app_client, ask, doc, ent, make_kb, rel, show

docs = [
    doc("AUD-SRC-001", type_="source", entities=[ent("SYS-S", "system", "Источник Альфа"), ent("SYS-T", "system", "Приёмник Бета")]),
    doc("AUD-INT-001", entities=[ent("INT-1", "integration", "Поток Один")], entity_relations=[rel("INT-1", "reads_from", "SYS-S")]),
    doc("AUD-INT-002", entities=[ent("INT-2", "integration", "Поток Два")], entity_relations=[rel("INT-2", "writes_to", "SYS-T")]),
    doc("AUD-STD-001", type_="standard", entities=[ent("RULE-X", "constraint", "Правило Икс")], entity_relations=[rel("RULE-X", "applies_to", "INT-1"), rel("RULE-X", "applies_to", "INT-2")]),
]
root = make_kb("p02a", docs)
client = app_client(root, m14=True, tag="p02a")
body = ask(client, "Как данные из Источник Альфа попадают в Приёмник Бета?")
wf = body["workflow"]
show("Q1 answer", body["answer"])
show("Q1 links", json.dumps([{k: l.get(k) for k in ("source", "relation", "target", "direction", "path", "flow_from", "flow_to", "eligibility")} for l in wf["links"]], ensure_ascii=False, indent=0))
show("Q1 flows", wf.get("derived_flows"))

docs_b = [
    doc("AUD-SRC-001", type_="source", entities=[ent("SYS-S", "system", "Источник Альфа"), ent("SYS-T", "system", "Приёмник Бета")]),
    doc("AUD-INT-003", entities=[ent("INT-3", "integration", "Поток Три")], entity_relations=[rel("INT-3", "reads_from", "SYS-S"), rel("INT-3", "writes_to", "SYS-T")]),
]
root_b = make_kb("p02b", docs_b)
client_b = app_client(root_b, m14=True, tag="p02b")
body = ask(client_b, "Передаёт ли Приёмник Бета данные в Источник Альфа?")
wf = body["workflow"]
show("Q2 answer", body["answer"])
show("Q2 links", json.dumps([{k: l.get(k) for k in ("source", "relation", "target", "direction", "path", "flow_from", "flow_to")} for l in wf["links"]], ensure_ascii=False, indent=0))
show("Q2 facts", [(f["operation"], f["label"]) for f in body.get("system_facts", [])])
