"""P10: entity identity resolution (T02–T05) through the tool and the specialist, with differential «world without the
document» checks for documents the reader's request EXCLUDED by status (the M14 doc §4 claims T04 holds for them:
«Сущность, объявленная только в черновике, для читателя без черновиков неизвестна (T04: ответ тот же, что в мире без
такого документа)»).
"""

from __future__ import annotations

import json

from probe_lib import APPROVED, Harness, app_client, ask, doc, ent, make_kb, rel, show
from app.domain.models import DocStatus

BASE_DOCS = [
    doc("AUD-SRC-001", type_="source", entities=[
        ent("SYS-STAGE-A", "system", "Stage", scope="RETAIL"),
        ent("SYS-STAGE-B", "system", "Stage", scope="TREASURY"),
        ent("SYS-CORE", "system", "Core Banking", aliases=["Ядро"]),
        ent("SYS-YOZH", "system", "Ёжик Система", aliases=["ёжик"]),
        ent("SYS-OLD", "system", "Старая Шина", aliases=["Шина Данных"]),
    ]),
    doc("AUD-INT-001", entities=[ent("INT-CORE", "integration", "Поток Ядра")],
        entity_relations=[rel("INT-CORE", "reads_from", "SYS-CORE"), rel("INT-CORE", "writes_to", "SYS-YOZH")]),
]
# (R4) a DRAFT declares «Core Banking Ledger» (a longer label containing the approved «Core Banking»)
# (R5) a DRAFT declares «Шина Данных» as a name; the approved SYS-OLD has it only as an alias — but SYS-OLD's declaring
#      document is DEPRECATED in the R5 world.
DRAFT = doc("AUD-DRF-001", status="draft", entities=[ent("SYS-LEDGER", "system", "Core Banking Ledger"), ent("SYS-BUS", "system", "Шина Данных")])

with_draft = make_kb("p10-with", BASE_DOCS + [DRAFT])
without = make_kb("p10-without", BASE_DOCS)

for name, root in (("with draft", with_draft), ("without draft", without)):
    h = Harness(root, m14=True)
    print(f"===== world {name}")
    for label in ("stage", "STAGE", "Ядро", "core banking", "ежик", "ЁЖИК СИСТЕМА", "sys-yozh", "SYS-NOWHERE", "Шина Данных", "Core Banking Ledger"):
        r = h.call({"operation": "resolve", "graph": "entity", "label": label})
        show(f"resolve {label!r}", (r.payload["status"], [(c["entity_id"], c["name"], c["scope"]) for c in r.payload["candidates"]]))
    r = h.call({"operation": "resolve", "graph": "entity", "label": "stage", "scope": "treasury"})
    show("resolve 'stage' scope=Казначейство", (r.payload["status"], [c["entity_id"] for c in r.payload["candidates"]]))
    h.close()

# R5: SYS-OLD declared ONLY by a deprecated document; reader includes deprecated, not drafts
R5 = [
    doc("AUD-SRC-009", type_="source", status="deprecated", entities=[ent("SYS-OLD", "system", "Старая Шина", aliases=["Шина Данных"])]),
]
r5_with = make_kb("p10-r5-with", R5 + [doc("AUD-DRF-009", status="draft", entities=[ent("SYS-BUS", "system", "Шина Данных")])])
r5_without = make_kb("p10-r5-without", R5)
allowed = frozenset({DocStatus.approved, DocStatus.deprecated})
for name, root in (("with draft", r5_with), ("without draft", r5_without)):
    h = Harness(root, m14=True)
    r = h.call({"operation": "resolve", "graph": "entity", "label": "Шина Данных"}, allowed=allowed)
    show(f"R5 world {name}: resolve 'Шина Данных' for approved+deprecated reader", (r.payload["status"], [c["entity_id"] for c in r.payload["candidates"]]))
    h.close()

# R4 through the specialist: approved-only reader asks about «Core Banking Ledger»-containing text
for name, root in (("with draft", with_draft), ("without draft", without)):
    client = app_client(root, m14=True, tag="p10-" + name.replace(" ", ""))
    body = ask(client, "Куда передаёт данные Core Banking Ledger?")
    wf = body["workflow"]
    show(f"R4 specialist, world {name}: links", [(l["source"], l["relation"], l["target"]) for l in wf["links"]])
    show(f"R4 specialist, world {name}: facts", [(f["operation"], f["label"]) for f in body.get("system_facts", [])])
    show(f"R4 answer head ({name})", body["answer"][:400])
