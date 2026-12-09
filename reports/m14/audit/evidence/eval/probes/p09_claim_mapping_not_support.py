"""Obs 9: claim_mapping_coverage counts a claim as mapped when `mapping` is truthy and not «insufficient» and it lists
any evidence/derivation id. Ids are not resolved against the response, support:«partial»/«contradicted» is still
«mapped», and the claim's value is never compared with the evidence text."""
from mini import corpus, score, cite, show
from app.evaluation import m14_eval as ev
c = corpus()
FACT = "Интеграция A выполняет не более 5 повторных попыток при недоступности источника."
case = {"id": "P09", "answerable": True, "hidden": [], "required": []}
claims = [
    {"claim_id": "C1", "predicate": "retries", "value": "3", "mapping": "direct", "support": "full",
     "evidence_ids": ["E1"]},                    # value contradicts E1 («не более 5»)
    {"claim_id": "C2", "predicate": "retries", "value": "5", "mapping": "partial", "support": "partial",
     "evidence_ids": ["E1"]},                    # partial support counted as covered
    {"claim_id": "C3", "predicate": "owner", "value": "X", "mapping": "direct", "support": "full",
     "evidence_ids": ["E404"]},                  # evidence id that does not exist in the response
    {"claim_id": "C4", "predicate": "flow", "value": "S→T", "mapping": "anything", "derivation_edge_ids": ["no-such-edge"]},
]
resp = {"answer": "3 повтора; владелец X.", "citations": [cite("T-INT-001", FACT)],
        "workflow": {"evidence": [{"id": "E1", "document_id": "T-INT-001", "quote": FACT}], "claims": claims}}
r = score(case, resp, c)
show("claims_mapped/claims", f"{r.claims_mapped}/{r.claims}")
show("claim_mapping_coverage", ev.metrics([r])["claim_mapping_coverage"])
