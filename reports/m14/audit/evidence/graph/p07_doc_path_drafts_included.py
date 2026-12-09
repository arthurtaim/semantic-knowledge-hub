"""P07: a reader who INCLUDED drafts asks how two approved documents are linked; the only path runs over an edge a
draft declares (AUD-A depends_on AUD-B (draft), AUD-B depends_on AUD-C). Same question on M14 (flag on) and base."""

from __future__ import annotations

import sys

from probe_lib import app_client, ask, doc, make_kb, show

docs = [
    doc("AUD-A-001", type_="architecture", relations={"depends_on": ["AUD-B-001"]}, body="Архитектура AUD-A-001 зависит от AUD-B-001."),
    doc("AUD-B-001", type_="architecture", status="draft", relations={"depends_on": ["AUD-C-001"]}, body="Черновик AUD-B-001 зависит от AUD-C-001."),
    doc("AUD-C-001", type_="architecture", body="Архитектура AUD-C-001 описывает платформу."),
]
m14 = "--off" not in sys.argv
root = make_kb("p07" + ("m14" if m14 else "off"), docs)
client = app_client(root, m14=m14, tag="p07" + ("m14" if m14 else "off"))
body = ask(client, "Как связаны AUD-A-001 и AUD-C-001?", include_drafts=True)
show(f"answer (include_drafts=True, M14={m14})", body["answer"])
show("links", [(l["source"], l["relation"], l["target"], l.get("eligibility")) for l in body["workflow"]["links"]])
show("state", body["workflow"]["state"])
