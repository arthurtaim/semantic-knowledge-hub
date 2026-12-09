import hashlib, sys, time
from pathlib import Path
import app
from app.adapters.knowledge.records import build_record, assemble_snapshot
from app.services.entity_graph import build_entity_graph
from app.services.relationship_discovery.extract import Registry, SourceText, extract_rules
print(app.__file__)
CORPUS = Path("tree:m13.1@343a881(code 83ca477)/fixtures/m13_1_relations/knowledge")
recs = []
for p in sorted(CORPUS.glob("*.md")):
    raw = p.read_bytes()
    recs.append(build_record(raw, path=p.name, source="local", source_uri_for="local://{id}", revision="r", updated_at=None, is_demo=True, issues=[]))
reg = Registry.from_graph(build_entity_graph(assemble_snapshot(recs, "v", []), "g"), document_ids={r.id for r in recs})
for kb in [int(x) for x in sys.argv[1:]]:
    n = (kb * 1000 - 200) // 13
    body = "## Потоки\n\n" + "вместо " * n + "интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.\n"
    src = SourceText(document_id="SYN-X-1", revision="r", status="approved", title="t", body=body)
    s = time.perf_counter(); res = extract_rules(src, reg); d = time.perf_counter() - s
    print(f"M10 extract_rules body={len(body.encode())//1000} KB: {d:.2f}s candidates={len(res.candidates)} limits={getattr(res, 'limits_hit', None) or getattr(res, 'hits', None)}"); sys.stdout.flush()
