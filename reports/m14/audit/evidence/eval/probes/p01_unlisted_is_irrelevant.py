"""Obs 1: a citation of a document the gold does not list is counted IRRELEVANT, even when its fragment states the
required fact verbatim (an equally valid alternative source the annotator did not list)."""
from mini import corpus, score, cite, show
from app.evaluation import m14_eval as ev
c = corpus()
FACT = "Интеграция A выполняет не более 5 повторных попыток при недоступности источника."
case = {"id": "P01", "question": "Сколько повторов?", "answerable": True,
        "required": [{"fact": "≤5 повторов", "any_of": [[{"doc": "T-INT-001", "quote": FACT}]]}],
        "optional_docs": [], "forbidden_docs": [], "hidden": []}
# the answer cites the SAME sentence from T-INT-003 (approved, unannotated)
resp = {"answer": FACT, "citations": [cite("T-INT-003", FACT)], "workflow": {}}
r = score(case, resp, c)
m = ev.metrics([r])
show("citation_class(T-INT-003)", ev.citation_class("T-INT-003", case, c))
show("citation_classes", r.citation_classes)
show("irrelevant_citation_rate", m["irrelevant_citation_rate"])
show("citation_relevance", m["citation_relevance"])
show("required_fact_recall (same fragment, other doc)", m["required_fact_recall"])
