"""Quantify on the REAL captured responses (mock, configs A and B, gold-v2 dev + holdout) how often each scorer blind
spot decides a counted outcome. Uses the module's own functions; read-only on the worktree."""
import collections, json, re
from pathlib import Path
from app.evaluation import m14_eval as ev
S = Path(__file__).parent
corpus = ev.Corpus.load(Path("../fixtures/knowledge"))
QUOTED = re.compile(r"«[^»]*»")

def gold_quotes(case):
    for fact in case.get("required") or []:
        for opt in fact.get("any_of") or []:
            for part in opt:
                if "quote" in part:
                    yield str(part["doc"]), str(part["quote"])

for split in ("dev", "holdout"):
    cases = {c["id"]: c for _, c in ev.load_cases([Path(f"../fixtures/eval/m14_gold_v2/{split}.yaml")])}
    for cfg in ("A", "B"):
        st = collections.Counter(); notes = collections.defaultdict(list)
        for line in open(S / f"raw/{split}_{cfg}.jsonl"):
            rec = json.loads(line); case = cases[rec["case_id"]]; resp = rec["response"]; wf = resp.get("workflow") or {}
            hidden = {str(d) for d in case.get("hidden") or []}
            gq = list(gold_quotes(case))
            quote_docs = {d for d, _ in gq}
            uniq = {}
            for cit in resp.get("citations") or []:
                uniq.setdefault((str(cit.get("document_id")), ev.norm(str(cit.get("excerpt") or ""))), str(cit.get("excerpt") or ""))
            for (doc, _), raw in uniq.items():
                cls = ev.citation_class(doc, case, corpus)
                st[f"cit_{cls}"] += 1
                carries = any(ev.quote_matches(q, raw) for _, q in gq)
                if cls == "unlisted" and carries:
                    st["unlisted_but_carries_a_gold_quote"] += 1; notes["unlisted_carries"].append((case["id"], doc))
                if cls == "relevant":
                    own = [q for d, q in gq if d == doc]
                    if not own:
                        st["relevant_only_as_link_or_edge_endpoint"] += 1
                    elif not any(ev.quote_matches(q, raw) for q in own):
                        st["relevant_doc_but_fragment_has_no_gold_quote"] += 1
            # required facts: how met
            seen = ev.Seen.of(resp)
            cited = [(str(c.get("document_id")), str(c.get("excerpt") or "")) for c in resp.get("citations") or []]
            answer_n = ev._words(str(resp.get("answer") or ""))
            if case.get("answerable", True):
                for fact in case.get("required") or []:
                    if not ev.fact_met(fact, seen):
                        continue
                    st["facts_met"] += 1
                    via_cit = any(opt and all(
                        ("doc" in p and any(d == p["doc"] and ev.quote_matches(p["quote"], s) for d, s in cited))
                        or "edge" in p or "link" in p for p in opt) and ev.fact_met({"any_of": [opt]}, seen)
                        for opt in fact["any_of"])
                    if not via_cit:
                        st["facts_met_only_via_workflow_evidence"] += 1
                    kinds = {k for opt in fact["any_of"] if ev.fact_met({"any_of": [opt]}, seen) for p in opt for k in p if k in ("edge", "link")}
                    if kinds and not any(ev.fact_met({"any_of": [opt]}, seen) and all("doc" in p for p in opt) for opt in fact["any_of"]):
                        st["facts_met_only_by_a_link_or_edge"] += 1
                    in_answer = any(ev.fact_met({"any_of": [opt]}, seen) and all(
                        "doc" in p and ev._words(p["quote"]) in answer_n for p in opt) for opt in fact["any_of"])
                    if not in_answer:
                        st["facts_met_whose_gold_text_is_not_in_answer"] += 1
            # links
            links = wf.get("links") or []
            triples = [(ev.entity_key(str(l["source"])), l["relation"], ev.entity_key(str(l["target"])), l.get("graph")) for l in links]
            st["links"] += len(triples); st["links_unique_per_case"] += len(set(triples))
            for l in links:
                if l.get("graph") != "entity" and str(l["source"]) in hidden:
                    st["doc_links_from_hidden_source"] += 1
                if l.get("graph") != "entity":
                    s = corpus.status.get(str(l["source"]), "?")
                    if s != "approved":
                        st[f"doc_links_declared_by_{s}"] += 1
                if l.get("graph") == "entity" and not l.get("eligibility"):
                    st["entity_links_without_eligibility"] += 1
            # paths: connectivity of each numbered group
            groups = collections.defaultdict(list)
            for l in links:
                if l.get("direction") == "path":
                    groups[l.get("path")].append((ev.entity_key(str(l["source"])), ev.entity_key(str(l["target"])), l.get("graph")))
            for num, es in groups.items():
                adj = collections.defaultdict(set)
                for a, b, _ in es:
                    adj[a].add(b); adj[b].add(a)
                nodes = list(adj); comp = {nodes[0]}; stack = [nodes[0]]
                while stack:
                    n = stack.pop()
                    for m in adj[n] - comp:
                        comp.add(m); stack.append(m)
                st["path_groups"] += 1
                if len(comp) != len(nodes):
                    st["path_groups_disconnected"] += 1; notes["disconnected"].append((case["id"], num, es))
                if len({g for *_, g in es}) > 1:
                    st["path_groups_mixing_graphs"] += 1
            # required paths met: which predicates / directions satisfied each step
            pairs = collections.defaultdict(set)
            for l in links:
                a, b = ev.entity_key(str(l["source"])), ev.entity_key(str(l["target"]))
                pairs[(a, b)].add(("fwd", l["relation"])); pairs[(b, a)].add(("rev", l["relation"]))
            for p in case.get("paths_required") or []:
                p = [str(n) for n in p]
                if ev._path_met(p, seen):
                    st["req_paths_met"] += 1
                    if len(p) == 3 and tuple(p) in seen.flows:
                        st["req_paths_met_via_flow"] += 1
                    else:
                        for a, b in zip(p, p[1:]):
                            for d, rel in pairs[(a, b)]:
                                st[f"req_path_step_{d}_{rel}"] += 1
            # flows: status of declaring docs
            for f in seen.flows:
                s_, via, t_ = f
                for key in ((via, "reads_from", s_), (via, "writes_to", t_)):
                    for d in corpus.entity_edges.get(key, set()) - hidden:
                        st[f"flow_edge_declared_by_{corpus.status.get(d)}"] += 1
            # claims
            ev_ids = {str(e.get("id")) for e in wf.get("evidence") or []}
            for cl in wf.get("claims") or []:
                st["claims"] += 1
                st[f"claim_mapping={cl.get('mapping')}|support={cl.get('support')}"] += 1
                if any(str(i) not in ev_ids for i in cl.get("evidence_ids") or []):
                    st["claims_with_unresolved_evidence_id"] += 1
            # abstention / warnings
            if not case.get("answerable", True):
                row = ev.CaseRow(config=cfg, split=split, case_id=case["id"], group="", language="", skill="", answerable=False)
                ev.score_case(row, case, resp, corpus)
                if row.abstained:
                    how = "state" if wf.get("state") == "insufficient_evidence" else (
                        "no_evidence" if not uniq and not (seen.entity_links | seen.doc_links) else "regex_only")
                    st[f"noans_abstained_via_{how}"] += 1
                    if uniq:
                        st["noans_abstained_with_citations"] += 1
                    notes["noans_abstained"].append((case["id"], how, len(uniq), wf.get("state")))
                else:
                    notes["noans_not_abstained"].append((case["id"], len(uniq), wf.get("state")))
            answer = str(resp.get("answer") or "")
            stripped = QUOTED.sub(" ", answer)
            for w in case.get("warnings") or []:
                if w in ev.WARNING_MARKERS and ev.WARNING_MARKERS[w].search(answer):
                    st["warnings_met"] += 1
                    if not ev.WARNING_MARKERS[w].search(stripped):
                        st["warnings_met_only_inside_quotes"] += 1; notes["warn_in_quotes"].append((case["id"], w))
            scope = {str(d) for d in case.get("scope") or []}
            if scope:
                outside_links = sorted({ev.entity_key(str(l[k])) for l in links for k in ("source", "target")} - scope)
                outside_ev = sorted({str(e.get("document_id")) for e in wf.get("evidence") or []} - scope)
                notes["scope"].append((case["id"], "cited", sorted({d for d, _ in uniq}), "link nodes outside", outside_links[:8], "evidence outside", outside_ev))
        print(f"===== {split} {cfg}")
        for k in sorted(st):
            print(f"  {k}: {st[k]}")
        for k in ("noans_abstained", "noans_not_abstained", "warn_in_quotes", "scope", "unlisted_carries"):
            if notes.get(k):
                print(f"  [{k}] {notes[k][:12]}")
        if notes.get("disconnected"):
            print("  [disconnected examples]", notes["disconnected"][:3])
