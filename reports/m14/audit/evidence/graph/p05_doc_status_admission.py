"""P05: status admission in the DOCUMENT graph (tool + specialist), compared with the entity graph's EG-03 rule.

World: AUD-A (approved) depends_on AUD-B (draft); AUD-B (draft) depends_on AUD-C (approved); AUD-C (approved)
consumes AUD-D (deprecated); AUD-A (approved) depends_on AUD-D (deprecated).
(a) tool neighbors / path with allowed={approved}: are draft / deprecated END documents shown on «confirmed» edges?
(b) specialist doc path A→C for a reader who INCLUDED drafts: the only path is A→B→C (B→C declared by a draft) — is it
    found, or does the answer say «связи … не найдено»? (M13 base finds it.)
"""

from __future__ import annotations

import json
import sys

from probe_lib import ALL, APPROVED, Harness, app_client, ask, doc, make_kb, show
from app.domain.models import DocStatus

docs = [
    doc("AUD-A-001", type_="architecture", relations={"depends_on": ["AUD-B-001", "AUD-D-001"]}, body="Архитектура AUD-A-001 зависит от AUD-B-001."),
    doc("AUD-B-001", type_="architecture", status="draft", relations={"depends_on": ["AUD-C-001"]}, body="Черновик AUD-B-001 зависит от AUD-C-001."),
    doc("AUD-C-001", type_="architecture", relations={"consumes": ["AUD-D-001"]}, body="Архитектура AUD-C-001 получает данные из AUD-D-001."),
    doc("AUD-D-001", type_="dataset", status="deprecated", body="Устаревший датасет AUD-D-001."),
]
root = make_kb("p05", docs)
m14 = "--off" not in sys.argv
h = Harness(root, m14=m14)
if m14:
    r = h.call({"operation": "neighbors", "graph": "document", "document_id": "AUD-A-001"}, allowed=APPROVED)
    show("(a) neighbors of AUD-A-001, allowed={approved}", json.dumps([(e["from"], e["predicate"], e["to"], e["eligibility"], e["confirmed"]) for e in r.payload["edges"]], ensure_ascii=False))
    show("(a) nodes", [(n["id"], n["status"]) for n in r.payload["nodes"]])
    r = h.call({"operation": "path", "graph": "document", "document_id": "AUD-A-001", "target_id": "AUD-D-001", "mode": "flow"}, allowed=APPROVED)
    show("(a) flow path A→D (D deprecated, reader approved only)", json.dumps([(x["confirmed"], [(e["from"], e["predicate"], e["to"], e["eligibility"]) for e in x["edges"]]) for x in r.payload["paths"]], ensure_ascii=False))
    r = h.call({"operation": "path", "graph": "document", "document_id": "AUD-A-001", "target_id": "AUD-C-001"}, allowed=frozenset({DocStatus.approved, DocStatus.draft, DocStatus.in_review}))
    show("(b0) tool path A→C, drafts included, include_unapproved default False", (r.payload["status"], r.payload["paths"]))
else:
    r = h.call({"operation": "path", "document_id": "AUD-A-001", "target_id": "AUD-C-001"}, allowed=frozenset({DocStatus.approved, DocStatus.draft, DocStatus.in_review}))
    show("(b0-base) M13 tool path A→C", (r.payload.get("path_found"), [(e.get("from"), e.get("relation"), e.get("to")) for e in r.payload.get("edges", [])]))
h.close()

client = app_client(root, m14=m14, tag="p05" + ("m14" if m14 else "off"))
body = ask(client, "Как связаны AUD-A-001 и AUD-C-001?", include_drafts=True)
show("(b) answer, drafts included, M14=" + str(m14), body["answer"])
