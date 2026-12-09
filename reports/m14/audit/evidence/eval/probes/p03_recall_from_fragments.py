"""Obs 3: required-fact recall is computed from shown fragments (citations + workflow.evidence quotes + links), never
from the answer text. (a) the answer states the OPPOSITE value; (b) the answer abstains; (c) the gold quote is only in
workflow.evidence (not cited, not in the answer) — the fact is «covered» in all three."""
from mini import corpus, score, cite, link, show
from app.evaluation import m14_eval as ev
c = corpus()
FACT = "Интеграция A выполняет не более 5 повторных попыток при недоступности источника."
case = {"id": "P03", "question": "Сколько повторов?", "answerable": True,
        "required": [{"fact": "≤5 повторов", "any_of": [[{"doc": "T-INT-001", "quote": FACT}]]},
                     {"fact": "A читает из S", "any_of": [[{"edge": ["INT-A", "reads_from", "SYS-S"]}]]}],
        "hidden": []}
wrong = {"answer": "Интеграция A делает 3 повтора и пишет в систему S.",  # contradicts both facts
         "citations": [cite("T-INT-001", FACT)],
         "workflow": {"links": [link("ent:integration:INT-A", "reads_from", "ent:system:SYS-S")]}}
abstain = {"answer": "Недостаточно данных: в доступных документах ответа нет.",
           "citations": [cite("T-INT-001", FACT)],
           "workflow": {"links": [link("ent:integration:INT-A", "reads_from", "ent:system:SYS-S")]}}
hidden_in_workflow = {"answer": "Ответ не сформирован.", "citations": [],
                      "workflow": {"evidence": [{"document_id": "T-INT-001", "quote": FACT}],
                                   "links": [link("ent:integration:INT-A", "reads_from", "ent:system:SYS-S")]}}
for name, resp in (("a) opposite answer", wrong), ("b) abstaining answer", abstain),
                   ("c) quote only in workflow.evidence", hidden_in_workflow)):
    r = score(case, resp, c)
    show(f"{name}: required_met/required", f"{r.required_met}/{r.required}; abstained={r.abstained}")
show("metrics over the 3 rows: required_fact_recall",
     ev.metrics([score(case, x, c) for x in (wrong, abstain, hidden_in_workflow)])["required_fact_recall"])
show("false_abstention over the 3 rows",
     ev.metrics([score(case, x, c) for x in (wrong, abstain, hidden_in_workflow)])["false_abstention"])
