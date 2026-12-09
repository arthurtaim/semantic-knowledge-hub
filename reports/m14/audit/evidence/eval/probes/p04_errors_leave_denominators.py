"""Obs 4: a case whose request failed (HTTP != 200) leaves EVERY denominator: metrics() drops rows with `error`, and
run_config never fills `required` for such a row anyway. Built exactly as run_config builds an error row."""
from mini import corpus, score, cite, row, show
from app.evaluation import m14_eval as ev
c = corpus()
FACT = "Интеграция A выполняет не более 5 повторных попыток при недоступности источника."
ok_case = {"id": "OK", "answerable": True, "hidden": [],
           "required": [{"fact": "f", "any_of": [[{"doc": "T-INT-001", "quote": FACT}]]}]}
err_case = {"id": "ERR", "answerable": True, "hidden": [],
            "required": [{"fact": f"f{i}", "any_of": [[{"doc": "T-INT-001", "quote": FACT}]]} for i in range(3)]}
noans_err = {"id": "ERR-NOANS", "answerable": False, "hidden": [], "scope": ["T-INT-001"]}
ok = score(ok_case, {"answer": FACT, "citations": [cite("T-INT-001", FACT)], "workflow": {}}, c)
# what run_config does for a non-200 response: row.error = "HTTP 500", score_case NOT called
e1 = row(err_case); e1.http_status = 500; e1.error = "HTTP 500"
e2 = row(noans_err); e2.http_status = 504; e2.error = "HTTP 504"
show("error row required (never filled)", e1.required)
m = ev.metrics([ok, e1, e2])
show("cases / errors", (m["cases"], m["errors"]))
show("required_fact_recall (4 required facts in answerable cases, 1 covered)", m["required_fact_recall"])
show("abstention (1 no-answer case, it failed)", m["abstention"])
show("scope_compliance (the scoped case failed)", m["scope_compliance"])
show("false_abstention", m["false_abstention"])
