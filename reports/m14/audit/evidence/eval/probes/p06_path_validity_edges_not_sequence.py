"""Obs 6: path_validity groups links by their `path` number and requires only that every link be individually
«correct». Connectivity, order, endpoints and the asked ends are never checked; links of several path searches that
reuse the same number are merged into one «path»; links without a number are pooled under None."""
from mini import corpus, score, link, show
from app.evaluation import m14_eval as ev
c = corpus()
case = {"id": "P06", "answerable": True, "hidden": [], "required": [], "paths_required": []}
disconnected = {"answer": "", "citations": [], "workflow": {"links": [
    link("ent:integration:INT-A", "reads_from", "ent:system:SYS-S", direction="path", path=1),
    link("T-INT-001", "depends_on", "T-SYS-001", graph="document", direction="path", path=1)]}}
r = score(case, disconnected, c)
show("a) 2 correct but DISCONNECTED links as path 1 → paths_valid/paths", f"{r.paths_valid}/{r.paths}")
two_searches = {"answer": "", "citations": [], "workflow": {"links": [
    link("ent:integration:INT-A", "reads_from", "ent:system:SYS-S", direction="path", path=1),
    link("ent:integration:INT-A", "writes_to", "ent:system:SYS-T", direction="path", path=1),
    link("T-INT-001", "depends_on", "T-SYS-001", graph="document", direction="path", path=1),
    link("T-INT-001", "depends_on", "T-SYS-002", graph="document", direction="path", path=1)]}}
r = score(case, two_searches, c)
show("b) two path searches, each numbered 1 (one has an undeclared step) → paths_valid/paths", f"{r.paths_valid}/{r.paths}")
show("   relation verdicts", r.relations)
