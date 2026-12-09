"""Markdown table of mutant results (batch 1 + 2) from run.log / run2.log."""
import json, pathlib, sys
here = pathlib.Path(__file__).parent
rows = []
for log in ("run.log", "run2.log"):
    p = here / log
    if not p.exists():
        continue
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.startswith("{"):
            rows.append(json.loads(line))
print("| Мутант | Область | Итог | Кем убит / хвост прогона |")
print("|---|---|---|---|")
for r in rows:
    how = (r["first_fail"] or r["tail"] or [""])[0].replace("|", "\\|")[:140]
    st = {"KILLED": "убит", "SURVIVED": "**выжил**", "TIMEOUT": "таймаут"}[r["status"]]
    print(f"| {r['id']} | {r['area']} | {st} | {how} |")
k = sum(r["status"] == "KILLED" for r in rows); s = sum(r["status"] == "SURVIVED" for r in rows)
print(f"\nВсего {len(rows)}: убито {k}, выжило {s}.", file=sys.stderr)
