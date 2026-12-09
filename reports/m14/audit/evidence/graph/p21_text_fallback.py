"""P21 (T29): no entity edge, but an approved document's TEXT states the flow. Entities S and T are declared (so the
question's labels resolve); no entity_relations. Does explain_graph fall back to the text, or answer only «no path»?
Compared with M14 off (the M13 specialist searches the text when no document id is named)."""

from __future__ import annotations

import sys

from probe_lib import app_client, ask, doc, ent, make_kb, show

docs = [
    doc("AUD-SRC-001", type_="source", entities=[ent("SYS-S", "system", "Источник Альфа"), ent("SYS-T", "system", "Приёмник Бета")],
        body="Профиль систем Источник Альфа и Приёмник Бета."),
    doc("AUD-INT-007", title="Ежедневная выгрузка клиентов", body="Данные клиентов из Источник Альфа ежедневно передаются в Приёмник Бета пакетной выгрузкой в 02:00."),
]
root = make_kb("p21", docs)
for m14 in (True, False):
    client = app_client(root, m14=m14, tag=f"p21-{m14}")
    for skill in ("explain_graph", None):
        body = ask(client, "Как данные из Источник Альфа попадают в Приёмник Бета?", skill=skill) if skill else \
            client.post("/api/assistant/ask", json={"question": "Как данные из Источник Альфа попадают в Приёмник Бета?"}, headers={"X-SKH-Client": "test"}).json()
        show(f"M14={m14} skill={skill}", body.get("answer", body)[:900])
        print("   cites AUD-INT-007:", "AUD-INT-007" in json_dump if (json_dump := __import__("json").dumps(body, ensure_ascii=False)) else None)
