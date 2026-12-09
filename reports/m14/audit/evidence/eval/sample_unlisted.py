"""Deterministic sample (every 15th) of B/dev citations the scorer classes as `unlisted` (counted irrelevant) and of
`relevant` citations whose fragment carries no gold quote of that document — for manual reading by the auditor."""
import json
from pathlib import Path
from app.evaluation import m14_eval as ev
S = Path(__file__).parent
corpus = ev.Corpus.load(Path("../fixtures/knowledge"))
cases = {c["id"]: c for _, c in ev.load_cases([Path("../fixtures/eval/m14_gold_v2/dev.yaml")])}
unl, rel = [], []
for line in open(S / "raw/dev_B.jsonl"):
    rec = json.loads(line); case = cases[rec["case_id"]]
    gq = [(p["doc"], p["quote"]) for f in case.get("required") or [] for o in f["any_of"] for p in o if "quote" in p]
    seen = set()
    for c in rec["response"].get("citations") or []:
        key = (c["document_id"], ev.norm(c.get("excerpt") or ""))
        if key in seen: continue
        seen.add(key)
        cls = ev.citation_class(c["document_id"], case, corpus)
        if cls == "unlisted":
            unl.append((case["id"], case["question"][:110], c["document_id"], (c.get("excerpt") or "")[:160]))
        own = [q for d, q in gq if d == c["document_id"]]
        if cls == "relevant" and own and not any(ev.quote_matches(q, c.get("excerpt") or "") for q in own):
            rel.append((case["id"], case["question"][:110], c["document_id"], (c.get("excerpt") or "")[:160]))
print(f"unlisted total {len(unl)}; sample:")
for x in unl[::15]: print("  U", x)
print(f"relevant-by-doc without a gold quote total {len(rel)}; sample:")
for x in rel[::10]: print("  R", x)
boiler = sum(1 for x in rel if x[3].startswith("Синтетический демо-документ"))
print("relevant-by-doc whose fragment is the «Синтетический демо-документ…» boilerplate:", boiler)
