"""Auditor's AUD-02 differential (targeted recheck): the same sentences through M13 claims_of, M12 _claims and M10
extract_rules of whichever tree `app` is imported from (run from <tree>/backend with PYTHONPATH=.). Prints JSON lines."""
import hashlib
import json
import sys
from pathlib import Path

import app
from app.adapters.knowledge.records import assemble_snapshot, build_record
from app.orchestration.claims import claims_of
from app.services import quality_review as q
from app.services.entity_graph import build_entity_graph
from app.services.relationship_discovery.extract import Registry, SourceText, extract_rules

CORPUS = Path(sys.argv[1])  # fixtures/m13_1_relations/knowledge (data only)
print(json.dumps({"app": app.__file__}), file=sys.stderr)

# single identifier, the identifier is the subject; a relation word stands where it governs nothing
SINGLE = [
    "{ID} обновляется ежечасно.",
    "По данным мониторинга {ID} обновляется ежечасно.",
    "По данным отчёта за квартал {ID} обновляется ежедневно.",
    "По данным {ID} обновляется ежечасно.",
    "Согласно новому плану {ID} обновляется ежечасно.",
    "Согласно плану, {ID} обновляется ежечасно.",
    "После замены источника {ID} обновляется ежедневно.",
    "Заменённый набор {ID} обновляется ежедневно.",
    "Замена завершена: {ID} обновляется ежечасно.",
    "После замены {ID} обновляется ежечасно.",
    "The replacement feed {ID} is refreshed hourly.",
    "According to monitoring, {ID} is refreshed hourly.",
    "Operators see {ID} refreshed hourly.",
    "As described in the plan, {ID} is refreshed daily.",
    "Как и раньше, {ID} обновляется ежечасно.",
    "Как описано выше, {ID} обновляется ежечасно.",
    "В отличие от прошлого года, {ID} обновляется ежечасно.",
    "{ID} обновляется ежечасно по данным мониторинга.",
    "{ID}, согласно мониторингу, обновляется ежечасно.",
    "Набор {ID} заменяет ручную выгрузку и обновляется ежечасно.",
    "{ID} обновляется ежечасно, см. журнал.",
    "Смотрите также: {ID} обновляется ежечасно.",
    "Указано в журнале: {ID} обновляется ежедневно.",
    "Описанный в регламенте набор {ID} обновляется ежедневно.",
    "Набор, описанный в регламенте, {ID} обновляется ежедневно.",
    "Заменённая витрина {ID} обновляется еженедельно.",
    "Replacing nothing, {ID} is refreshed daily.",
    "The replaced feed {ID} is refreshed daily.",
    "Per the replacement plan {ID} is refreshed daily.",
    "По данным мониторинга набор {ID} обновляется ежечасно.",
]
# the original defect class: a governed name must NOT get the value; the subject must
GOVERNED = [
    "{ID} обновляется ежечасно вместо {ID2}.",
    "{ID} обновляется ежечасно, в отличие от {ID2}.",
    "В отличие от {ID2}, {ID} обновляется ежечасно.",
    "Согласно регламенту {ID2}, {ID} обновляется ежечасно.",
    "По данным мониторинга {ID2} набор {ID} обновляется ежечасно.",
    "{ID} обновляется ежечасно и тем самым противоречит описанию {ID2}.",
    "{ID} replaces {ID2} and is refreshed hourly.",
    "Unlike {ID2}, {ID} is refreshed hourly.",
    "{ID} обновляется ежечасно (см. {ID2}).",
    "{ID} заменяет {ID2} и обновляется ежечасно.",
    "{ID} и {ID2} обновляются ежечасно.",
    "По данным {ID2}, {ID} обновляется ежечасно.",
]
FM = "---\nid: SYN-DOC-001\ntitle: T\ntype: process\nstatus: approved\nowner: team\ntags: [a]\n---\n# Раздел\n\n"


def m13(s: str) -> list:
    return sorted((c.subject or "", c.value) for c in claims_of(s))


def m12(s: str) -> list:
    rec = build_record((FM + s + "\n").encode(), path="SYN-DOC-001.md", source="local", source_uri_for="x/{id}",
                       revision="r1", updated_at=None, is_demo=True, issues=[])
    return sorted((c.subject, c.frequency) for c in q._claims(rec))


recs = []
for p in sorted(CORPUS.glob("*.md")):
    raw = p.read_bytes()
    recs.append(build_record(raw, path=p.name, source="local", source_uri_for="local://{id}",
                             revision=hashlib.sha256(raw).hexdigest()[:12], updated_at=None, is_demo=True, issues=[]))
graph = build_entity_graph(assemble_snapshot(recs, "v", []), "g")
reg = Registry.from_graph(graph, document_ids={r.id for r in recs})


def m10(s: str) -> list:
    src = SourceText(document_id="SYN-X-1", revision="r", status="approved", title="t", body="## Потоки\n\n" + s + "\n")
    return sorted((c.subject.label, c.predicate, c.object.label) for c in extract_rules(src, reg).candidates)


M10 = [
    "Интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
    "По данным мониторинга интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
    "По данным отчёта интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
    "После замены интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
    "Интеграция INT-RELM-DEMO пишет в заменённый датасет DATASET-RELM-DEMO.",
    "Интеграция INT-RELM-DEMO пишет в датасет замены DATASET-RELM-DEMO.",
    "Integration INT-RELM-DEMO writes into the replacement dataset DATASET-RELM-DEMO.",
    "Integration INT-RELM-DEMO writes into dataset DATASET-RELM-DEMO.",
    "Operators see that integration INT-RELM-DEMO writes into dataset DATASET-RELM-DEMO.",
    "Согласно плану интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
    # governed: the replaced dataset must not become an endpoint
    "Интеграция INT-RELA-DEMO пишет в датасет DATASET-RELA-DEMO вместо DATASET-RELB-DEMO.",
    "Integration INT-RELA-DEMO writes into dataset DATASET-RELA-DEMO instead of DATASET-RELB-DEMO.",
    "В отличие от DATASET-RELB-DEMO, интеграция INT-RELA-DEMO пишет в датасет DATASET-RELA-DEMO.",
]

for tpl in SINGLE:
    s = tpl.format(ID="SYN-A")
    print(json.dumps({"set": "single", "c": "m13", "s": s, "out": m13(s)}, ensure_ascii=False))
    s12 = tpl.format(ID="DEMO-INT-001")
    print(json.dumps({"set": "single", "c": "m12", "s": s12, "out": m12(s12)}, ensure_ascii=False))
for tpl in GOVERNED:
    s = tpl.format(ID="SYN-A", ID2="SYN-B")
    print(json.dumps({"set": "governed", "c": "m13", "s": s, "out": m13(s)}, ensure_ascii=False))
    s12 = tpl.format(ID="DEMO-INT-001", ID2="DEMO-INT-002")
    print(json.dumps({"set": "governed", "c": "m12", "s": s12, "out": m12(s12)}, ensure_ascii=False))
for s in M10:
    print(json.dumps({"set": "m10", "c": "m10", "s": s, "out": m10(s)}, ensure_ascii=False))
