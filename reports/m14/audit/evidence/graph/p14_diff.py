"""P14 diff: base vs M14 tree (flag off); classify differences."""
import json, sys
from pathlib import Path
d = Path(__file__).parent
a = json.loads((d / "p14_base.json").read_text()); b = json.loads((d / "p14_m14off.json").read_text())

def walk(x, y, path, out):
    if type(x) != type(y):
        out.append((path, x, y)); return
    if isinstance(x, dict):
        for k in sorted(set(x) | set(y)):
            if k not in x or k not in y:
                out.append((f"{path}.{k}", x.get(k, "<absent>"), y.get(k, "<absent>")))
            else:
                walk(x[k], y[k], f"{path}.{k}", out)
    elif isinstance(x, list):
        if len(x) != len(y):
            out.append((path + "[len]", len(x), len(y)))
        for i, (p, q) in enumerate(zip(x, y)):
            walk(p, q, f"{path}[{i}]", out)
    elif x != y:
        out.append((path, x, y))

total = 0; kinds = {}
for key in sorted(set(a) | set(b)):
    out = []
    walk(a.get(key), b.get(key), "", out)
    if out:
        total += 1
        for p, x, y in out:
            leaf = p.split(".")[-1].split("[")[0]
            kinds.setdefault(leaf, []).append((key[:90], p[:80], str(x)[:80], str(y)[:80]))
print("keys:", len(a), "differing keys:", total)
for leaf, rows in sorted(kinds.items(), key=lambda kv: -len(kv[1])):
    print(f"== field {leaf!r}: {len(rows)} differences; examples:")
    for r in rows[:3]:
        print("   ", r)
