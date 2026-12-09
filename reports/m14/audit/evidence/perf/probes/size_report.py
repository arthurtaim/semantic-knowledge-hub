import json, sys
from collections import defaultdict
S = "<audit-evidence>/perf/results/size_sweep.jsonl"
tab = defaultdict(dict)
meta = {}
for line in open(S):
    r = json.loads(line)
    shape, kb, tree, m14 = r["label"].split("_")
    # warm: median of runs 2 and 3 loop cpu
    runs = r["runs"][1:]
    cpu = min(x["loop_cpu_s"] for x in runs)
    tab[(shape, r["skill"], tree, m14)][int(kb)] = cpu
    meta[(shape, r["skill"], tree, m14, int(kb))] = (runs[-1]["state"], runs[-1]["resp_bytes"], runs[-1]["max_quote_chars"], runs[-1]["wall_s"])
for key in sorted(tab):
    row = tab[key]
    sizes = sorted(row)
    cells = []
    prev = None
    for kb in sizes:
        g = f"x{row[kb]/prev:.2f}" if prev else ""
        cells.append(f"{kb}K:{row[kb]:.3f}{g}")
        prev = row[kb]
    print(" ".join(key), "|", " ".join(cells))
    st = meta[(*key, sizes[-1])]
    print("    largest:", "state", st[0], "resp_bytes", st[1], "max_quote_chars", st[2], "wall", st[3])
