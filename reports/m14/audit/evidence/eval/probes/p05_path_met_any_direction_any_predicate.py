"""Obs 5: _path_met reduces every shown link to an unordered node pair: predicate, direction, graph, correctness and
connectivity of the shown links are ignored. RUBRIC §3 requires «each step a declared relation in either direction,
with the TRUE predicate and direction stated»."""
from mini import corpus, score, link, show
from app.evaluation import m14_eval as ev
c = corpus()
case = {"id": "P05", "answerable": True, "hidden": [], "required": [],
        "paths_required": [["SYS-S", "INT-A", "SYS-T"]]}
# both steps shown REVERSED (and the predicates swapped): S writes_to? no: «INT-A writes_to SYS-S», «SYS-T reads_from INT-A»
reversed_wrong = {"answer": "", "citations": [], "workflow": {"links": [
    link("ent:integration:INT-A", "writes_to", "ent:system:SYS-S"),
    link("ent:system:SYS-T", "reads_from", "ent:integration:INT-A")]}}
r = score(case, reversed_wrong, c)
show("a) reversed + wrong predicates: paths_required_met", f"{r.paths_required_met}/{r.paths_required}")
show("   relation verdicts of the very same links", r.relations)
# a step satisfied by a link the case FORBIDS (wrong as a statement) + a `references` doc-graph link
case_f = {**case, "relations": {"forbidden": [["SYS-S", "reads_from", "INT-A"]]}}
forbidden_step = {"answer": "", "citations": [], "workflow": {"links": [
    link("ent:system:SYS-S", "reads_from", "ent:integration:INT-A"),
    link("SYS-T", "references", "INT-A", graph="document")]}}
r = score(case_f, forbidden_step, c)
show("b) forbidden link + undeclared `references`: paths_required_met", f"{r.paths_required_met}/{r.paths_required}")
show("   relation verdicts", r.relations)
# a 3-node path is met by ANY shown derived flow with those nodes, valid or not
flow_case = {**case, "paths_required": [["SYS-T", "INT-A", "SYS-S"]]}
bad_flow = {"answer": "", "citations": [], "workflow": {"derived_flows": [
    {"source": "ent:system:SYS-T", "via": "ent:integration:INT-A", "target": "ent:system:SYS-S"}]}}
r = score(flow_case, bad_flow, c)
show("c) invalid derived flow T→A→S: paths_required_met", f"{r.paths_required_met}/{r.paths_required}; "
     f"flows_valid={r.flows_valid}/{r.flows}")
