"""Batch 2: specialist truncation notes (T31 end to end), two-layer status mutants, extra PRE-05 / T33 controls."""
from mutants import GRAPH_T, T33_T, PRE05_T, PROF_T, GO, GT, GC, SP, ENG
SPEC = "app/orchestration/specialists/graph.py"
M2 = [
    dict(id="T31a-entity-path-cut-reported-as-absent", file=SPEC, tests=GRAPH_T, area="T31",
         old="        if status == \"not_found_within_bounds\":  # T31: a cut search is not «no link»\n            out.partial = True\n",
         new="        if False:  # T31: a cut search is not «no link»\n            out.partial = True\n"),
    dict(id="T31b-truncated-neighbours-note-removed", file=SPEC, tests=GRAPH_T, area="T31",
         old="    if isinstance(truncation, dict) and truncation.get(\"truncated\"):\n        out.partial = True\n",
         new="    if False:\n        out.partial = True\n"),
    dict(id="T31c-doc-path-cut-reported-as-absent", file=SPEC, tests=GRAPH_T, area="T31",
         old="            elif result.payload.get(\"search_truncated\") or result.payload.get(\"status\") == (\n                \"not_found_within_bounds\"\n            ):",
         new="            elif False:"),
    dict(id="SA6+SA7-two-layer-status-widening", file=GT, tests=GRAPH_T, area="status",
         old="        ops.admitted_eligibilities(s.value for s in allowed)\n        if args.include_unapproved",
         new="        ops.ELIGIBLE_ALL\n        if args.include_unapproved",
         extra=[(GT, "        return doc is not None and doc.status in allowed\n", "        return doc is not None\n")]),
    dict(id="SA1+SA4-doc-graph-partial-inclusion", file=GO, tests=GRAPH_T, area="status",
         old="    if included & {\"draft\", \"in_review\"}:\n", new="    if True:\n",
         extra=[(GO, "        if declared_ok is not None and view.declared_in and not declared_ok(view.declared_in[0]):\n            return None\n", "")]),
    dict(id="T33k-recheck-skipped-entirely", file=ENG, tests=T33_T, area="T33",
         old="        recheck_links(result, graph_seen)\n", new="\n"),
]
CACHE_T = GRAPH_T + ["tests/test_entity_graph_audit_fixes.py", "tests/test_sync_and_graph.py", "tests/test_entity_graph.py"]
M2 += [
    dict(id="CK1-doc-graph-cache-key-without-reader-scope", file="app/services/graph.py", tests=CACHE_T, area="visibility",
         old="        key = (generation, snapshot.version, self._scopes.of(snapshot), repr(sorted(templates.items())))",
         new="        key = (generation, snapshot.version, \"\", repr(sorted(templates.items())))"),
    dict(id="CK2-entity-graph-cache-key-without-reader-scope", file="app/services/entity_graph.py", tests=CACHE_T, area="visibility",
         old="        key = (generation, snapshot.version, self._scopes.of(snapshot))\n",
         new="        key = (generation, snapshot.version, \"\")\n"),
]
