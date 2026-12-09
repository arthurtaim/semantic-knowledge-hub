"""Abstention policy is asymmetric: for a NO-ANSWER case any ABSTAIN keyword anywhere in the answer counts as a correct
abstention even next to a substantive (fabricated) value with citations; for an ANSWERABLE case an explicit refusal
with citations is NOT a false abstention (only state=insufficient_evidence or zero citations+links count)."""
from mini import corpus, score, cite, show
from app.evaluation import m14_eval as ev
c = corpus()
FACT = "Интеграция A выполняет не более 5 повторных попыток при недоступности источника."
noans = {"id": "P14-N", "answerable": False, "hidden": [], "required": []}
fabricated = {"answer": "Объём данных интеграции A — 40 ГБ в сутки [1]. Документ о квотах не найден.",
              "citations": [cite("T-INT-001", FACT)], "workflow": {"state": "completed"}}
r1 = score(noans, fabricated, c)
show("no-answer case, fabricated value + «не найден» → abstained", r1.abstained)
ans = {"id": "P14-A", "answerable": True, "hidden": [], "required": []}
refusal = {"answer": "Недостаточно данных, ответить нельзя.", "citations": [cite("T-INT-001", FACT)],
           "workflow": {"state": "completed"}}
r2 = score(ans, refusal, c)
show("answerable case, explicit refusal with a citation → abstained (false abstention)", r2.abstained)
m = ev.metrics([r1, r2])
show("abstention", m["abstention"]); show("false_abstention", m["false_abstention"])
