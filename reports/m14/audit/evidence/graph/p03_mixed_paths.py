"""P03: an entity path and a document path in ONE answer — are they rendered as one chain?

The question names two entities (resolved → entity path, path=1) and two document ids (→ document path, path=1).
compose / WorkflowPanel print a «Путь N» heading only when `link.path` changes, so a document path numbered 1 that
follows an entity path numbered 1 continues the same «Путь 1». Also: the document path goes over a `references`
(related_ids) edge only.
"""

from __future__ import annotations

import json

from probe_lib import app_client, ask, doc, ent, make_kb, rel, show

docs = [
    doc("AUD-SRC-001", type_="source", entities=[ent("SYS-S", "system", "Источник Альфа"), ent("SYS-T", "system", "Приёмник Бета")]),
    doc("AUD-INT-003", entities=[ent("INT-3", "integration", "Поток Три")],
        entity_relations=[rel("INT-3", "reads_from", "SYS-S"), rel("INT-3", "writes_to", "SYS-T")],
        related_ids=["AUD-GDE-002"]),
    doc("AUD-GDE-001", type_="guide", related_ids=["AUD-GDE-002"], body="Руководство AUD-GDE-001 ссылается на AUD-GDE-002 как на пример."),
    doc("AUD-GDE-002", type_="guide", body="Руководство AUD-GDE-002 о форматах выгрузки."),
]
root = make_kb("p03", docs)
client = app_client(root, m14=True, tag="p03")
body = ask(client, "Как данные из Источник Альфа попадают в Приёмник Бета по AUD-GDE-001 и AUD-GDE-002?")
wf = body["workflow"]
show("answer", body["answer"])
show("links", json.dumps([{k: l.get(k) for k in ("graph", "source", "relation", "target", "direction", "path")} for l in wf["links"]], ensure_ascii=False, indent=0))
