"""Aggregation checks on the committed per-case CSV (and the captured responses): Wilson formula vs an independent
implementation, micro vs macro required-fact recall, and the duplicate-citation rule (unique (doc, excerpt) vs unique
document per case) for citation relevance."""
import csv, json, math
from pathlib import Path
from app.evaluation import m14_eval as ev
S = Path(__file__).parent
def wilson(k, n, z=1.959963984540054):
    p = k / n; d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(c - h, 4), round(c + h, 4)
for k, n in ((0, 14), (6, 14), (64, 156), (1, 1), (94, 94), (231, 524)):
    print(f"wilson {k}/{n}: module {ev.ratio(k, n)['ci95']} independent(z=1.95996) {list(wilson(k, n))}")
corpus = ev.Corpus.load(Path("../fixtures/knowledge"))
for split in ("dev", "holdout"):
    rows = list(csv.DictReader(open(f"../reports/m14/eval/{split}_cases.csv")))
    for cfg in ("A", "B"):
        ans = [r for r in rows if r["config"] == cfg and r["answerable"] == "True" and int(r["required"]) > 0]
        micro = sum(int(r["required_met"]) for r in ans) / sum(int(r["required"]) for r in ans)
        macro = sum(int(r["required_met"]) / int(r["required"]) for r in ans) / len(ans)
        print(f"{split} {cfg}: required-fact recall micro {micro:.4f}  macro-over-cases {macro:.4f}  (n cases {len(ans)})")
    cases = {c["id"]: c for _, c in ev.load_cases([Path(f"../fixtures/eval/m14_gold_v2/{split}.yaml")])}
    for cfg in ("A", "B"):
        pair_rel = pair_all = doc_rel = doc_all = 0
        for line in open(S / f"raw/{split}_{cfg}.jsonl"):
            rec = json.loads(line); case = cases[rec["case_id"]]
            pairs = {(c["document_id"], ev.norm(c.get("excerpt") or "")) for c in rec["response"].get("citations") or []}
            docs = {d for d, _ in pairs}
            pair_all += len(pairs); doc_all += len(docs)
            pair_rel += sum(ev.citation_class(d, case, corpus) in ("relevant", "optional") for d, _ in pairs)
            doc_rel += sum(ev.citation_class(d, case, corpus) in ("relevant", "optional") for d in docs)
        print(f"{split} {cfg}: citation relevance per unique (doc,excerpt) {pair_rel}/{pair_all}={pair_rel/pair_all:.4f}; "
              f"per unique document per case {doc_rel}/{doc_all}={doc_rel/doc_all:.4f}")
