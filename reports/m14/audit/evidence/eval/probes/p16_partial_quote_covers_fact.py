"""quote_matches accepts any shown fragment of >= 20 characters that is CONTAINED in the gold span: a prefix that drops
the very value the fact is about («30 с → … → 8 мин», «не более 5») still covers the whole required fact."""
from mini import corpus, score, cite, show
from app.evaluation import m14_eval as ev
GOLD = "Задержка растёт экспоненциально (exponential backoff): 30 с → 60 с → 2 мин → 4 мин → 8 мин."
show("quote_matches(gold, 'Задержка растёт экспоненциально')", ev.quote_matches(GOLD, "Задержка растёт экспоненциально"))
c = corpus()
FACT = "Интеграция A выполняет не более 5 повторных попыток при недоступности источника."
case = {"id": "P16", "answerable": True, "hidden": [],
        "required": [{"fact": "не более 5 повторов", "any_of": [[{"doc": "T-INT-001", "quote": FACT}]]}]}
resp = {"answer": "Интеграция A выполняет повторные попытки.", "citations": [cite("T-INT-001", "Интеграция A выполняет не более")],
        "workflow": {}}
r = score(case, resp, c)
show("fragment 'Интеграция A выполняет не более' (no number) → required_met/required", f"{r.required_met}/{r.required}")
