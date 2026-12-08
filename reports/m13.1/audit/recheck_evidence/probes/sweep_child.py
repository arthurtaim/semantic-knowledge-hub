"""Child: one shape × one consumer over increasing sizes in the tree `app` is imported from (cwd <tree>/backend,
PYTHONPATH=.). Prints one JSON line per size: CPU seconds (min of repeats). usage: SHAPE CONSUMER REPEATS SIZE..."""
import hashlib
import json
import sys
import time
from pathlib import Path

import app
from shapes import SHAPES

shape, consumer, repeats, sizes = sys.argv[1], sys.argv[2], int(sys.argv[3]), [int(x) for x in sys.argv[4:]]
CORPUS = Path(__file__).resolve().parent / "relations_corpus"
FM = "---\nid: SYN-DOC-001\ntitle: T\ntype: process\nstatus: approved\nowner: team\ntags: [a]\n---\n# Раздел\n\n"

if consumer == "m13":
    from app.orchestration.claims import claims_of

    def prep(t):
        return t

    def run(x):
        return len(claims_of(x))
elif consumer == "m12":
    from app.adapters.knowledge.records import build_record
    from app.services import quality_review as q

    def prep(t):
        return build_record((FM + t + ".\n").encode(), path="SYN-DOC-001.md", source="local", source_uri_for="x/{id}",
                            revision="r1", updated_at=None, is_demo=True, issues=[])

    def run(x):
        return len(q._claims(x))
else:
    from app.adapters.knowledge.records import assemble_snapshot, build_record
    from app.services.entity_graph import build_entity_graph
    from app.services.relationship_discovery.extract import Registry, SourceText, extract_rules

    recs = []
    for p in sorted(CORPUS.glob("*.md")):
        raw = p.read_bytes()
        recs.append(build_record(raw, path=p.name, source="local", source_uri_for="local://{id}",
                                 revision=hashlib.sha256(raw).hexdigest()[:12], updated_at=None, is_demo=True,
                                 issues=[]))
    reg = Registry.from_graph(build_entity_graph(assemble_snapshot(recs, "v", []), "g"), document_ids={r.id for r in recs})

    def prep(t):
        return SourceText(document_id="SYN-X-1", revision="r", status="approved", title="t",
                          body="## Потоки\n\n" + t + ".\n")

    def run(x):
        return len(extract_rules(x, reg).candidates)

for n in sizes:
    text = SHAPES[shape](n)
    x = prep(text)
    best = None
    out = None
    for _ in range(repeats):
        t0 = time.process_time()
        out = run(x)
        dt = time.process_time() - t0
        best = dt if best is None else min(best, dt)
    print(json.dumps({"shape": shape, "consumer": consumer, "n": n, "chars": len(text), "cpu_s": round(best, 4),
                      "out": out, "app": app.__file__.split("/backend/")[0][-20:]}), flush=True)
