import hashlib
from pathlib import Path
import app
from app.adapters.knowledge.records import build_record
from app.adapters.knowledge.records import assemble_snapshot
from app.services.entity_graph import build_entity_graph
from app.services.relationship_discovery.extract import Registry, SourceText, extract_rules
CORPUS = Path("tree:m13.1@343a881(code 83ca477)/fixtures/m13_1_relations/knowledge")
recs = []
for p in sorted(CORPUS.glob("*.md")):
    raw = p.read_bytes()
    recs.append(build_record(raw, path=p.name, source="local", source_uri_for="local://{id}",
                             revision=hashlib.sha256(raw).hexdigest()[:12], updated_at=None, is_demo=True, issues=[]))
graph = build_entity_graph(assemble_snapshot(recs, "v", []), "g")
reg = Registry.from_graph(graph, document_ids={r.id for r in recs})
S = [
 "Интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
 "По данным мониторинга интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
 "После замены интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
 "Интеграция INT-RELM-DEMO пишет в заменённый датасет DATASET-RELM-DEMO.",
 "Integration INT-RELM-DEMO writes into the replacement dataset DATASET-RELM-DEMO.",
 "Integration INT-RELM-DEMO writes into dataset DATASET-RELM-DEMO.",
 "Интеграция INT-RELA-DEMO пишет в датасет DATASET-RELA-DEMO вместо DATASET-RELB-DEMO.",
]
for s in S:
    src = SourceText(document_id="SYN-X-1", revision="r", status="approved", title="t", body="## Потоки\n\n" + s + "\n")
    res = extract_rules(src, reg)
    print(f"{s:84s} -> {sorted((c.subject.label, c.predicate, c.object.label, c.certainty) for c in res.candidates)}")
