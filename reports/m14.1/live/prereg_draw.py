"""Pre-registration draw of the 20 extra cases for the limited live series (owner order 2026-12-10, item 4)."""
import random

import yaml  # run from backend/: python ../reports/m14.1/live/prereg_draw.py
SEED = 20261210
PILOT = {"M141-D-001","M141-D-008","M141-D-020","M141-D-030","M141-D-040","M141-D-052","G2-D-014","G2-D-041","G2-D-054","G2-D-067"}
def load(path):
    d = yaml.safe_load(open(path)); return d if isinstance(d, list) else d.get("cases", d)
m141, g2 = load("../fixtures/eval/m14_1/dev.yaml"), load("../fixtures/eval/m14_gold_v2/dev.yaml")
ok = lambda c: c["id"] not in PILOT
ans = lambda c: c.get("answerable", True)
STRATA = [  # (name, priority from the order, pool, k)
 ("S1 multi-step paths (m14_1)", "multi-step paths", [c for c in m141 if c.get("group")=="paths" and ans(c)], 2),
 ("S1 multi-step paths (gold-v2)", "multi-step paths", [c for c in g2 if c.get("group")=="paths" and ans(c)], 2),
 ("S2 flow direction / adaptive extension (m14_1)", "flow direction; adaptive extra search", [c for c in m141 if c.get("group")=="direction" and ans(c)], 2),
 ("S2 flow direction / adaptive extension (gold-v2)", "flow direction; adaptive extra search", [c for c in g2 if c.get("group")=="direction" and ans(c)], 2),
 ("S3 real contradictions", "contradictions", [c for c in m141+g2 if c.get("conflict")=="real"], 3),
 ("S4 complex claims: negation / time / condition / environment", "complex claims", [c for c in m141 if c.get("group")=="context" and c.get("conflict")!="real"], 3),
 ("S5 source exclusion / scope", "source exclusion", [c for c in m141+g2 if c.get("scope") or c.get("excluded")], 2),
 ("S6 insufficiency (answerable: false)", "insufficiency", [c for c in m141+g2 if not ans(c)], 3),
 ("S7 plain factual control (text / resolution)", "control", [c for c in m141+g2 if c.get("group") in ("text","resolution") and ans(c)], 1),
]
rng = random.Random(SEED); chosen = []; out = []
for name, prio, pool, k in STRATA:
    pool = sorted((c for c in pool if ok(c) and c["id"] not in {x["id"] for x in chosen}), key=lambda c: c["id"])
    pick = sorted(rng.sample(pool, k), key=lambda c: c["id"])
    chosen += pick
    out.append((name, prio, len(pool), pick))
assert len(chosen) == 20 and len({c["id"] for c in chosen}) == 20
for name, prio, n, pick in out:
    print(f"| {name} | {prio} | {n} | " + ", ".join(c["id"] for c in pick) + " |")
print("IDS", " ".join(c["id"] for c in chosen))
