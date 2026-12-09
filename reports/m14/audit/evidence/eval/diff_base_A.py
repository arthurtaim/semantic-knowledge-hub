"""Compare config A on the M14 tree (committed CSV) with the same scorer run against main d190988 (base)."""
import csv, json, sys
from pathlib import Path
S = Path(__file__).parent
REPO = Path("<audit-tree>/reports/m14/eval")
for sp in ("dev", "holdout"):
    m14 = {r["case_id"]: r for r in csv.DictReader(open(REPO / f"{sp}_cases.csv")) if r["config"] == "A"}
    base = {r["case_id"]: r for r in csv.DictReader(open(S / f"base/base_{sp}_cases.csv"))}
    n = 0
    for cid, r in m14.items():
        b = base[cid]
        for k in r:
            if k in ("latency_ms",):
                continue
            if r[k] != b[k]:
                n += 1; print("DIFF", sp, cid, k, "m14-A=", r[k], "base=", b[k])
    print(sp, "cases", len(m14), "non-timing per-case differences A(M14 flag off) vs main d190988:", n)
    jm = json.load(open(REPO / f"{sp}.json"))["metrics"]["A"]; jb = json.load(open(S / f"base/base_{sp}.json"))["metrics"]["A"]
    print("  model_calls m14-A", jm["model_calls"], "base", jb["model_calls"])
