"""Re-score the captured raw responses with m14_eval.score_case and compare with the committed per-case CSV."""
import csv, json
from pathlib import Path
from app.evaluation import m14_eval as ev
S = Path(__file__).parent
corpus = ev.Corpus.load(Path("../fixtures/knowledge"))
committed = {}
for split in ("dev", "holdout"):
    for r in csv.DictReader(open(f"../reports/m14/eval/{split}_cases.csv")):
        committed[(r["config"], r["case_id"])] = r
diffs = 0
for split in ("dev", "holdout"):
    cases = {c["id"]: c for _, c in ev.load_cases([Path(f"../fixtures/eval/m14_gold_v2/{split}.yaml")])}
    for cfg in ("A", "B"):
        for line in open(S / f"raw/{split}_{cfg}.jsonl"):
            rec = json.loads(line); case = cases[rec["case_id"]]
            row = ev.CaseRow(config=cfg, split=split, case_id=case["id"], group="", language="", skill="",
                             answerable=bool(case.get("answerable", True)))
            ev.score_case(row, case, rec["response"], corpus)
            c = committed[(cfg, case["id"])]
            for k in ("required_met", "citations", "paths", "paths_valid", "paths_required_met", "flows_valid",
                      "claims", "claims_mapped", "abstained", "scope_ok"):
                if str(getattr(row, k)) != c[k]:
                    diffs += 1; print("DIFF", cfg, case["id"], k, getattr(row, k), c[k])
print("diffs vs committed CSV:", diffs)
