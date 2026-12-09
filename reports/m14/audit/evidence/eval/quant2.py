"""Real-data detail: document links declared by non-approved documents and derived flows standing on deprecated edges —
which cases, what the reader requested, what eligibility the response showed, and what the scorer said."""
import json
from pathlib import Path
from app.evaluation import m14_eval as ev
S = Path(__file__).parent
corpus = ev.Corpus.load(Path("../fixtures/knowledge"))
for split in ("dev", "holdout"):
    cases = {c["id"]: c for _, c in ev.load_cases([Path(f"../fixtures/eval/m14_gold_v2/{split}.yaml")])}
    for cfg in ("A", "B"):
        for line in open(S / f"raw/{split}_{cfg}.jsonl"):
            rec = json.loads(line); case = cases[rec["case_id"]]; wf = rec["response"].get("workflow") or {}
            hidden = {str(d) for d in case.get("hidden") or []}
            forb = [list(r) for r in (case.get("relations") or {}).get("forbidden") or []]
            for l in wf.get("links") or []:
                if l.get("graph") != "entity" and corpus.status.get(str(l["source"])) != "approved":
                    print(split, cfg, case["id"], "drafts=", case.get("include_drafts"), "depr=", case.get("include_deprecated"),
                          "LINK", l["source"], corpus.status.get(str(l["source"])), l["relation"], l["target"],
                          "shown_elig=", l.get("eligibility"), "status=", l.get("status"),
                          "verdict=", ev.relation_verdict(l, corpus, forbidden=forb, hidden=hidden),
                          "forbidden_docs_hit=", str(l["source"]) in (case.get("forbidden_docs") or []))
            for f in wf.get("derived_flows") or []:
                s, v, t = (ev.entity_key(str(f[k])) for k in ("source", "via", "target"))
                decl = {k: sorted(corpus.entity_edges.get(k, set())) for k in ((v, "reads_from", s), (v, "writes_to", t))}
                stat = {d: corpus.status.get(d) for ds in decl.values() for d in ds}
                if any(x != "approved" for x in stat.values()):
                    print(split, cfg, case["id"], "depr=", case.get("include_deprecated"), "FLOW", (s, v, t),
                          "shown_elig=", f.get("eligibility"), "declaring=", stat,
                          "flow_valid=", ev.flow_valid((s, v, t), corpus, hidden=hidden))
