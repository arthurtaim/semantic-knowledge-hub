"""Obs 7: flow_valid needs both edges declared in some non-hidden document, but ignores the declaring documents' STATUS
and the case's include_drafts / include_deprecated, and never reads the flow's own provenance (eligibility,
declared_in, edge ids). The entity-link verdict likewise accepts a link shown WITHOUT an eligibility label."""
from mini import corpus, score, link, show
from app.evaluation import m14_eval as ev
c = corpus()
show("status of T-INT-002 (only declaring doc of INT-B edges)", c.status["T-INT-002"])
show("flow_valid(SYS-S → INT-B → SYS-U), drafts NOT requested", ev.flow_valid(("SYS-S", "INT-B", "SYS-U"), c, hidden=set()))
case = {"id": "P07", "answerable": True, "hidden": [], "required": [], "include_drafts": False}
resp = {"answer": "Данные текут S → B → U (подтверждено).", "citations": [], "workflow": {
    "derived_flows": [{"source": "ent:system:SYS-S", "via": "ent:integration:INT-B", "target": "ent:system:SYS-U",
                       "eligibility": "verified", "declared_in": ["T-INT-001"], "edge_ids": ["bogus-1", "bogus-2"]}],
    "links": [link("ent:integration:INT-B", "writes_to", "ent:system:SYS-U")]}}  # no eligibility label at all
r = score(case, resp, c)
show("flows_valid/flows (draft-only flow shown as verified, wrong declared_in, bogus edge ids)", f"{r.flows_valid}/{r.flows}")
show("relation verdict of a draft-only entity link shown without eligibility", r.relations)
m = ev.metrics([r])
show("derived_flow_validity", m["derived_flow_validity"]); show("relation_correctness", m["relation_correctness"])
