"""Obs 2: citation relevance is decided by the document id only. A fragment of a gold document that says nothing
about the asked fact (here: the boilerplate «synthetic demo» line) is RELEVANT; a link endpoint makes any fragment of
that document relevant too."""
from mini import corpus, score, cite, show
from app.evaluation import m14_eval as ev
c = corpus()
FACT = "Интеграция A выполняет не более 5 повторных попыток при недоступности источника."
BOILER = "Синтетический демо-документ: описывает вымышленную учебную модель."
case = {"id": "P02", "question": "Сколько повторов?", "answerable": True,
        "required": [{"fact": "≤5 повторов", "any_of": [[{"doc": "T-INT-001", "quote": FACT}]]},
                     {"fact": "A зависит от S", "any_of": [[{"link": ["T-INT-001", "depends_on", "T-SYS-001"]}]]}],
        "optional_docs": [], "forbidden_docs": [], "hidden": []}
resp = {"answer": BOILER + " Система S.",
        "citations": [cite("T-INT-001", BOILER), cite("T-SYS-001", "Система S.")], "workflow": {}}
r = score(case, resp, c)
m = ev.metrics([r])
show("citation_classes", r.citation_classes)
show("citation_relevance", m["citation_relevance"])
show("citation_relevance_required_only", m["citation_relevance_required_only"])
show("irrelevant_citation_rate", m["irrelevant_citation_rate"])
show("required_fact_recall (neither fact supported)", m["required_fact_recall"])
