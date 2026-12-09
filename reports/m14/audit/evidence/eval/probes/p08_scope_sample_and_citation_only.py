"""Obs 8: (a) the gold has ONE scoped case per split, so scope_compliance is n=1 (Wilson 95% CI of 1/1); (b) scope_ok
looks only at CITATIONS — links, derived flows and workflow.evidence quotes from out-of-scope documents never break
the scope; (c) scope is checked over unique (document, excerpt) pairs only."""
from pathlib import Path
from mini import corpus, score, cite, link, show
from app.evaluation import m14_eval as ev
for split in ("dev", "holdout"):
    cases = ev.load_cases([Path(f"../fixtures/eval/m14_gold_v2/{split}.yaml")])
    scoped = [c["id"] for _, c in cases if c.get("scope")]
    show(f"{split}: scoped cases", f"{len(scoped)} {scoped}")
show("ratio(1, 1)", ev.ratio(1, 1))
c = corpus()
FACT = "Интеграция A выполняет не более 5 повторных попыток при недоступности источника."
case = {"id": "P08", "answerable": True, "hidden": [], "required": [], "scope": ["T-INT-001"],
        "forbidden_docs": ["T-INT-003"]}
resp = {"answer": "По T-INT-003 и черновику T-INT-002: ...", "citations": [cite("T-INT-001", FACT)],
        "workflow": {"evidence": [{"document_id": "T-INT-003", "quote": FACT}],
                     "links": [link("T-INT-002", "depends_on", "T-SYS-002", graph="document")],
                     "derived_flows": [{"source": "ent:system:SYS-S", "via": "ent:integration:INT-B",
                                        "target": "ent:system:SYS-U"}]}}
r = score(case, resp, c)
show("scope_ok with out-of-scope evidence quote, link and flow (only the citation is in scope)", r.scope_ok)
show("scope_compliance", ev.metrics([r])["scope_compliance"])
