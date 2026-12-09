import hashlib, json, sys
from pathlib import Path
import app
from app.adapters.knowledge.records import assemble_snapshot, build_record
from app.services import quality_review as q
from app.services.entity_graph import build_entity_graph
from app.services.relationship_discovery.extract import Registry, SourceText, extract_rules
C = Path(sys.argv[1]); recs = []
for p in sorted(C.glob("*.md")):
    raw = p.read_bytes()
    recs.append(build_record(raw, path=p.name, source="local", source_uri_for="local://{id}", revision=hashlib.sha256(raw).hexdigest()[:12], updated_at=None, is_demo=True, issues=[]))
reg = Registry.from_graph(build_entity_graph(assemble_snapshot(recs, "v", []), "g"), document_ids={r.id for r in recs})
FM = "---\nid: SYN-DOC-001\ntitle: T\ntype: process\nstatus: approved\nowner: team\ntags: [a]\n---\n# Раздел\n\n"
for s in ["Вместо этого интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
          "Смотрите также: интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
          "См.: INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
          "Unlike others INT-RELM-DEMO writes into dataset DATASET-RELM-DEMO."]:
    src = SourceText(document_id="SYN-X-1", revision="r", status="approved", title="t", body="## Потоки\n\n" + s + "\n")
    print(json.dumps({"c": "m10", "s": s, "out": sorted((c.subject.label, c.predicate, c.object.label) for c in extract_rules(src, reg).candidates)}, ensure_ascii=False))
for s in ["Вместо этого DEMO-INT-001 обновляется ежечасно.", "См.: DEMO-INT-001 обновляется ежечасно."]:
    rec = build_record((FM + s + "\n").encode(), path="SYN-DOC-001.md", source="local", source_uri_for="x/{id}", revision="r1", updated_at=None, is_demo=True, issues=[])
    print(json.dumps({"c": "m12", "s": s, "out": sorted((c.subject, c.frequency) for c in q._claims(rec))}, ensure_ascii=False))
