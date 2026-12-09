"""P11: document-graph semantics through the explain_graph specialist (M14 on): T08 (WikiLink without depends_on), T09
(A depends_on B, B depends_on C — no direct A→C), the quote attached to a typed link and the claim mapping it gets.

AUD-A depends_on AUD-B; AUD-B depends_on AUD-C; AUD-W only links [[AUD-C-001]] in its body (a WikiLink) and lists AUD-A in
related_ids. AUD-A's body says, in its FIRST sentence naming AUD-B, that it does NOT depend on AUD-B any more.
"""

from __future__ import annotations

import json

from probe_lib import app_client, ask, doc, make_kb, show

docs = [
    doc("AUD-A-001", type_="architecture", relations={"depends_on": ["AUD-B-001"]},
        body="Начиная с версии 2 сервис AUD-A-001 больше не зависит от AUD-B-001 и читает данные напрямую. "
             "Исторически AUD-A-001 использовал AUD-B-001 как промежуточный слой."),
    doc("AUD-B-001", type_="architecture", relations={"depends_on": ["AUD-C-001"]}, body="Сервис AUD-B-001 зависит от платформы AUD-C-001."),
    doc("AUD-C-001", type_="architecture", body="Платформа AUD-C-001 обслуживает несколько сервисов."),
    doc("AUD-W-001", type_="guide", related_ids=["AUD-A-001"], body="Руководство упоминает [[AUD-C-001]] как пример платформы, без зависимости."),
]
root = make_kb("p11", docs)
client = app_client(root, m14=True, tag="p11")

for q in ("Зависит ли AUD-A-001 от AUD-B-001?", "Как связаны AUD-A-001 и AUD-C-001?", "Зависит ли AUD-W-001 от AUD-C-001?"):
    body = ask(client, q)
    wf = body["workflow"]
    show(f"Q: {q} — answer", body["answer"])
    show("links", [(l["source"], l["relation"], l["target"], l["direction"], l.get("evidence_id")) for l in wf["links"]])
    show("graph claims", json.dumps([{k: c.get(k) for k in ("subject", "predicate", "object", "kind", "mapping", "support", "evidence_ids")} for c in wf.get("claims", []) if c.get("derivation_edge_ids")], ensure_ascii=False))
    ev = {e["id"]: e.get("quote") for e in wf.get("evidence", [])}
    show("evidence quotes", ev)
