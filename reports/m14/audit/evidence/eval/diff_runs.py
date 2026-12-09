"""Diff the auditor's re-run against the committed M14 eval artifacts, ignoring timing fields."""
import csv, json, sys
from pathlib import Path
REPO = Path("<audit-tree>/reports/m14/eval")
RUN = Path(sys.argv[1])
TIMING = {"latency_ms", "at"}
def strip(o):
    if isinstance(o, dict):
        return {k: strip(v) for k, v in o.items() if k not in TIMING}
    if isinstance(o, list):
        return [strip(v) for v in o]
    return o
def walk(a, b, path=""):
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                print("KEY", path + "/" + k, "only in", "committed" if k in a else "rerun"); continue
            walk(a[k], b[k], path + "/" + k)
    elif a != b:
        print("DIFF", path, "committed=", a, "rerun=", b)
for label in ("dev", "holdout"):
    c = strip(json.load(open(REPO / f"{label}.json")))
    r = strip(json.load(open(RUN / f"{label}.json")))
    print(f"== {label}.json (timing fields removed)")
    walk(c, r)
    rows_c = list(csv.DictReader(open(REPO / f"{label}_cases.csv")))
    rows_r = list(csv.DictReader(open(RUN / f"{label}_cases.csv")))
    print(f"== {label}_cases.csv rows committed={len(rows_c)} rerun={len(rows_r)}")
    n = 0
    for x, y in zip(rows_c, rows_r):
        for k in x:
            if k == "latency_ms":
                continue
            if x[k] != y[k]:
                n += 1; print("CSVDIFF", x["config"], x["case_id"], k, x[k], "->", y[k])
    print("csv non-timing diffs:", n)
