import json, sys
sys.path.insert(0, sys.argv[1])
from shapes import SHAPES
LIMIT = 512 * 1024
def load(p):
    d = {}
    for l in open(p):
        if l.startswith("{"):
            r = json.loads(l); d[(r["shape"], r["n"])] = r
    return d
fix, base = load(sys.argv[2]), load(sys.argv[3])
print("| форма | символов | `911a668`: загрузка / сосед, с | `1db00b6`: загрузка / сосед, с |")
print("|---|---|---|---|")
worst = (0, None)
for k in fix:
    chars = len(SHAPES[k[0]](k[1])) + len("# Поток\n\n.\n")
    if chars > LIMIT:
        continue
    f, b = fix[k], base.get(k)
    worst = max(worst, (f["neighbour_max_s"] or 0, k))
    bs = f'{b["upload_s"]:.2f} / {b["neighbour_max_s"]:.2f}' if b else "—"
    print(f'| {k[0]} | {chars:,} | {f["upload_s"]:.2f} / {f["neighbour_max_s"]:.2f} | {bs} |'.replace(",", " "))
print()
print("worst fix neighbour:", worst, "statuses:", sorted({r["status"] for r in fix.values()}), sorted({r["status"] for r in base.values()}))
print("over-limit points skipped:", sum(1 for k in fix if len(SHAPES[k[0]](k[1])) + 11 > LIMIT))
