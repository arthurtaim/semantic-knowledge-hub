"""P17: misc admission / references checks.

(a) references-only documents: flow-mode path must be not_found; connected path is labelled «connected».
(b) include_unapproved=true asked by the MODEL for an approved-only reader: must not widen.
(c) a reader who included drafts: a 2-step path over a DRAFT edge vs a 3-step all-verified path (entity graph) — which is
    shown by the specialist? Is the verified connection mentioned at all?
(d) evidence_lookup of a draft-declared entity relation for an approved-only reader.
"""

from __future__ import annotations

from probe_lib import APPROVED, Harness, app_client, ask, doc, ent, make_kb, rel, show
from app.domain.models import DocStatus

docs = [
    doc("AUD-R-001", type_="guide", related_ids=["AUD-R-002"], body="См. [[AUD-R-002]]."),
    doc("AUD-R-002", type_="guide", related_ids=["AUD-R-003"]),
    doc("AUD-R-003", type_="guide"),
    doc("AUD-SRC-001", type_="source", entities=[ent("SYS-S", "system", "Источник Альфа"), ent("SYS-T", "system", "Приёмник Бета"), ent("DS-M", "dataset", "Промежуточная Витрина")]),
    # verified, 4 steps: S <-reads- INT-V1 -writes-> DS-M <-reads- INT-V2 -writes-> T
    doc("AUD-INT-001", entities=[ent("INT-V1", "integration", "Проверенный Поток 1")], entity_relations=[rel("INT-V1", "reads_from", "SYS-S"), rel("INT-V1", "writes_to", "DS-M")]),
    doc("AUD-INT-002", entities=[ent("INT-V2", "integration", "Проверенный Поток 2")], entity_relations=[rel("INT-V2", "reads_from", "DS-M"), rel("INT-V2", "writes_to", "SYS-T")]),
    # draft, 2 steps: S <-reads- INT-D -writes-> T
    doc("AUD-DRF-001", status="draft", entities=[ent("INT-D", "integration", "Черновой Поток")], entity_relations=[rel("INT-D", "reads_from", "SYS-S"), rel("INT-D", "writes_to", "SYS-T")]),
]
root = make_kb("p17", docs)
h = Harness(root, m14=True)
r = h.call({"operation": "path", "graph": "document", "document_id": "AUD-R-001", "target_id": "AUD-R-003", "mode": "flow"})
show("(a) flow path over references only", r.payload["status"])
r = h.call({"operation": "path", "graph": "document", "document_id": "AUD-R-001", "target_id": "AUD-R-003"})
show("(a) connected path", [(p["meaning"], [(e["predicate"], e["flow"]) for e in p["edges"]]) for p in r.payload["paths"]])
r = h.call({"operation": "neighbors", "graph": "entity", "entity_id": "ent:system:SYS-T", "include_unapproved": True}, allowed=APPROVED)
show("(b) include_unapproved for approved-only reader: eligibility filter / edges", (r.payload["effective_filters"]["eligibility"] if "effective_filters" in r.payload else r.fact.effective_filters["eligibility"], [(e["from"], e["eligibility"]) for e in r.payload["edges"]]))
r = h.call({"operation": "evidence_lookup", "graph": "entity", "item_id": "rel:ent:integration:INT-D>writes_to>ent:system:SYS-T"}, allowed=APPROVED)
show("(d) evidence_lookup draft relation, approved-only reader", (r.outcome, r.payload.get("message") or r.payload.get("edge", {}).get("eligibility")))
r = h.call({"operation": "evidence_lookup", "graph": "entity", "item_id": "rel:ent:integration:INT-D>writes_to>ent:system:SYS-T"}, allowed=frozenset({DocStatus.approved, DocStatus.draft, DocStatus.in_review}))
show("(d') same, drafts included but include_unapproved=false", (r.outcome, r.payload.get("edge", {}).get("eligibility")))
h.close()

client = app_client(root, m14=True, tag="p17")
for drafts in (False, True):
    body = ask(client, "Как данные из Источник Альфа попадают в Приёмник Бета?", include_drafts=drafts)
    show(f"(c) include_drafts={drafts}", body["answer"])
