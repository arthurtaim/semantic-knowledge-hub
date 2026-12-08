"""Markdown table: per shape × consumer — CPU s at 64/512 KB and the max growth per doubling, fix vs base."""
import collections
import json
import sys


def load(path):
    d = collections.defaultdict(dict)
    bad = []
    for line in open(path):
        r = json.loads(line)
        if "cpu_s" in r:
            d[(r["shape"], r["consumer"])][r["n"]] = r["cpu_s"]
        else:
            bad.append(r)
    return d, bad


fix, bad_fix = load(sys.argv[1])
base, bad_base = load(sys.argv[2])


def growth(v):
    ns = sorted(v)
    g = [v[b] / v[a] for a, b in zip(ns, ns[1:]) if v[a] >= 0.005]
    return max(g) if g else None


print("| форма | потребитель | `911a668` 64 → 512 КБ, CPU с | макс. рост ×2 | `1db00b6` 512 КБ, CPU с | макс. рост ×2 |")
print("|---|---|---|---|---|---|")
worst = []
for k in sorted(fix):
    f, b = fix[k], base.get(k, {})
    gf, gb = growth(f), growth(b) if b else None
    worst.append((gf or 0, k))
    fmt = lambda x: "—" if x is None else f"{x:.1f}"
    print(f"| {k[0]} | {k[1]} | {f.get(64000, 0):.3f} → {f.get(512000, float('nan')):.3f} | {fmt(gf)} | "
          f"{b.get(512000, float('nan')):.3f} | {fmt(gb)} |")
print()
print("max growth fix:", max(worst))
allf = [g for g, _ in worst if g]
print("fix growth range:", round(min(allf), 2), "-", round(max(allf), 2), "series", len(worst))
bg = [growth(v) for v in base.values() if growth(v)]
print("base growth range:", round(min(bg), 2), "-", round(max(bg), 2), "series", len(base))
print("fix max cpu 512k:", max((v.get(512000, 0), k) for k, v in fix.items()))
print("base max cpu 512k:", max((v.get(512000, 0), k) for k, v in base.items()))
print("bad fix:", bad_fix, "bad base:", bad_base)
ratio = sorted(((fix[k].get(512000, 0) / max(base[k].get(512000, 1e-9), 1e-3)), k) for k in fix if k in base and base[k].get(512000))
print("fix/base 512k top:", [(round(r, 1), k) for r, k in ratio[-6:]])
