import sys, time
from pathlib import Path
import app
from app.adapters.knowledge.records import build_record, assemble_snapshot
from app.services.entity_graph import build_entity_graph
from app.services.relationship_discovery.extract import Registry, SourceText, extract_rules
print(app.__file__)
CORPUS = Path("tree:m13.1@343a881(code 83ca477)/fixtures/m13_1_relations/knowledge")
recs = [build_record(p.read_bytes(), path=p.name, source="local", source_uri_for="local://{id}", revision="r", updated_at=None, is_demo=True, issues=[]) for p in sorted(CORPUS.glob("*.md"))]
reg = Registry.from_graph(build_entity_graph(assemble_snapshot(recs, "v", []), "g"), document_ids={r.id for r in recs})
for n in [int(x) for x in sys.argv[1:]]:
    body = "## П\n\nINT-RELM-DEMO пишет в датасет вместо DATASET-RELA-DEMO" + " " * n + "DATASET-RELB-DEMO.\n"
    src = SourceText(document_id="SYN-X-1", revision="r", status="approved", title="t", body=body)
    t = time.perf_counter(); res = extract_rules(src, reg); d = time.perf_counter() - t
    print(f"M10 whitespace gap {n} ({len(body)//1000} KB): {d:.2f}s candidates={len(res.candidates)}"); sys.stdout.flush()
