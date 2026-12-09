"""P22: «Кто отправляет данные в X?» when X has 8 incoming derived flows (8 integrations, each reads its own source and
writes X; 8 in-edges < the 12-link page). Tool caps derived flows at 10, the specialist at MAX_FLOWS=6 — is the cut said?"""
from probe_lib import Harness, app_client, ask, doc, ent, make_kb, rel, show
docs = [doc("AUD-DS-001", type_="dataset", entities=[ent("DS-X", "dataset", "Хранилище Икс")])]
for i in range(1, 9):
    docs.append(doc(f"AUD-INT-01{i}", entities=[ent(f"SYS-{i}", "system", f"Система {i}"), ent(f"INT-{i}", "integration", f"Загрузка {i}")],
                    entity_relations=[rel(f"INT-{i}", "reads_from", f"SYS-{i}"), rel(f"INT-{i}", "writes_to", "DS-X")]))
root = make_kb("p22", docs)
h = Harness(root, m14=True)
r = h.call({"operation": "neighbors", "graph": "entity", "entity_id": "ent:dataset:DS-X", "limit": 12})
show("tool: edges / derived flows / truncation", (len(r.payload["edges"]), len(r.payload["derived_flows"]), r.payload["truncation"]))
client = app_client(root, m14=True, tag="p22")
body = ask(client, "Кто отправляет данные в Хранилище Икс?")
wf = body["workflow"]
show("answer", body["answer"])
show("derived_flows shown / links / state", (len(wf["derived_flows"]), len(wf["links"]), wf["state"]))
