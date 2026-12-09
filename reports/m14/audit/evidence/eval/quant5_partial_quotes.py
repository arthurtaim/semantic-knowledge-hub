"""Real data: how many required facts are met ONLY through the «shown part inside the gold span» branch of quote_matches."""
import json
from pathlib import Path
from app.evaluation import m14_eval as ev
S = Path(__file__).parent
def full(g, s): return ev._words(g) in ev._words(s)
for split in ("dev", "holdout"):
    cases = {c["id"]: c for _, c in ev.load_cases([Path(f"../fixtures/eval/m14_gold_v2/{split}.yaml")])}
    for cfg in ("A", "B"):
        only_part = []
        for line in open(S / f"raw/{split}_{cfg}.jsonl"):
            rec = json.loads(line); case = cases[rec["case_id"]]
            if not case.get("answerable", True): continue
            seen = ev.Seen.of(rec["response"])
            strict = ev.Seen(quotes=seen.quotes, entity_links=seen.entity_links, doc_links=seen.doc_links, flows=seen.flows)
            for f in case.get("required") or []:
                if not ev.fact_met(f, seen): continue
                def opt_strict(o):
                    return all(("doc" in p and any(d == p["doc"] and full(p["quote"], s) for d, s in seen.quotes))
                               or ("edge" in p and tuple(p["edge"]) in seen.entity_links)
                               or ("link" in p and tuple(p["link"]) in seen.doc_links) for p in o)
                if not any(opt_strict(o) for o in f["any_of"]):
                    q = [(p["doc"], p["quote"][:90]) for o in f["any_of"] for p in o if "quote" in p]
                    shown = [s[:90] for d, s in seen.quotes if any(d == p[0] and ev.quote_matches(p[1], s) for p in
                             [(pp["doc"], pp["quote"]) for o in f["any_of"] for pp in o if "quote" in pp])]
                    only_part.append((case["id"], f["fact"][:70], shown[:1]))
        print(f"{split} {cfg}: facts met only via a shown PART of the gold span: {len(only_part)}")
        for x in only_part: print("   ", x)
