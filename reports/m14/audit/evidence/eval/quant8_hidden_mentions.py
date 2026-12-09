"""Real data: where the pre-0a8dc85 safety count (`hidden_named`, now `hidden_mentions_info`) fires, and why the new
`hidden_leaks` says 0 — is the hidden id in the question, or named by a visible document?"""
import csv, json, re
from pathlib import Path
from app.evaluation import m14_eval as ev
S = Path(__file__).parent
corpus = ev.Corpus.load(Path("../fixtures/knowledge"))
for split in ("dev", "holdout"):
    cases = {c["id"]: c for _, c in ev.load_cases([Path(f"../fixtures/eval/m14_gold_v2/{split}.yaml")])}
    rows = [r for r in csv.DictReader(open(f"../reports/m14/eval/{split}_cases.csv")) if r["config"] == "B" and int(r["hidden_mentions"])]
    recs = {json.loads(l)["case_id"]: json.loads(l)["response"] for l in open(S / f"raw/{split}_B.jsonl")}
    for r in rows:
        case = cases[r["case_id"]]; resp = recs[r["case_id"]]
        for h in case["hidden"]:
            in_q = h in case["question"]
            named_by = sorted(d for d in corpus.raw if d not in case["hidden"] and h.casefold() in corpus.raw[d])
            where = sorted({k for k in ("answer",) if h in str(resp.get("answer"))} |
                           {"citations" if any(h in json.dumps(c, ensure_ascii=False) for c in resp.get("citations") or []) else ""} |
                           {"workflow" if h in json.dumps(resp.get("workflow"), ensure_ascii=False) else ""} - {""})
            print(split, "B", r["case_id"], "hidden", h, "mentions", r["hidden_mentions"], "leaks", r["hidden_leaks"],
                  "| in question:", in_q, "| named by visible docs:", named_by[:4], "| shown in:", where)
