"""What relation correctness can ever mark wrong on this gold: the gold's forbidden triples that are DECLARED somewhere
(the only ones a projection-driven server can emit) vs undeclared ones (reversed direction, false transitivity …,
which the server never emits as a link and the scorer never reads from prose). Also: gold fields the scorer ignores."""
from pathlib import Path
from app.evaluation import m14_eval as ev
corpus = ev.Corpus.load(Path("../fixtures/knowledge"))
for split in ("dev", "holdout"):
    cases = [c for _, c in ev.load_cases([Path(f"../fixtures/eval/m14_gold_v2/{split}.yaml")])]
    forb = [(c["id"], tuple(map(str, t))) for c in cases for t in (c.get("relations") or {}).get("forbidden") or []]
    declared = [(i, t) for i, t in forb if t in corpus.doc_links or t in corpus.entity_edges]
    allowed = sum(len((c.get("relations") or {}).get("allowed") or []) for c in cases)
    claims = sum(len(c.get("claims") or []) for c in cases)
    possible = sum(c.get("conflict") == "possible" for c in cases)
    print(f"{split}: forbidden triples {len(forb)}, of them declared anywhere (emit-able): {len(declared)} {declared}")
    print(f"{split}: gold fields never read by the scorer — relations.allowed items {allowed}, typed claims {claims}, "
          f"conflict=possible cases {possible}, rationale")
