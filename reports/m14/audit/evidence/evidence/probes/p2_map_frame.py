"""P2: map_claims labels (support/kind/modality/polarity/scope_relation) and apply_frame on crafted inputs.
Run: cd <worktree>/backend && PYTHONPATH=. ../.venv/bin/python <this file>"""
import copy
from types import SimpleNamespace
from app.domain.workflow import EvidenceItem, WorkflowResult, LinkInfo, DerivedFlowInfo
from app.orchestration.claims import analyse
from app.orchestration.evidence_map import apply_frame, map_claims
from app.orchestration.frame import QuestionFrame, rule_frame, checked_frame

class Snap:
    def __init__(self, *ids): self.ids = set(ids)
    def get(self, i): return SimpleNamespace(id=i) if i in self.ids else None

def q(eid, doc, text, status="approved"):
    return EvidenceItem(id=eid, kind="verified_fact" if status == "approved" else "unapproved_quote", step_id="s1",
                        statement=text, document_id=doc, status=status, revision=f"r-{doc}", quote=text)

def result(ev, **kw):
    r = WorkflowResult(skill_id="research_compare", skill_version="1.0", state="completed", evidence=ev, **kw)
    claims, conflicts, _ = analyse(ev, negation_conflicts=True)
    r.claims += claims; r.conflicts += conflicts
    return r

def show(r):
    for c in r.claims:
        print(f"  {c.claim_id} subj={c.subject} pred={c.predicate} val={c.value} obj={c.object} kind={c.kind} "
              f"mapping={c.mapping} support={c.support} polarity={c.polarity} modality={c.modality} "
              f"scope={c.scope_relation} ev={c.evidence_ids} edges={c.derivation_edge_ids}")

print("=== A. support/modality asserted by construction (historical, planned, rejected, test-env) ===")
ev = [q("E1", "SYN-A", "До 2024 года SYN-FEED обновлялся ежедневно."),
      q("E2", "SYN-B", "С 2027 года SYN-FEED будет обновляться ежечасно."),
      q("E3", "SYN-C", "Утверждение, что SYN-FEED обновляется еженедельно, отклонено архитектурным комитетом."),
      q("E4", "SYN-D", "В тестовой среде SYN-FEED обновляется ежемесячно."),
      q("E5", "SYN-E", "Неверно, что SYN-FEED не обновляется ежегодно.")]
r = result(ev); map_claims(r, QuestionFrame()); show(r)
print("  conflicts:", [(k.classification, k.evidence_ids) for k in r.conflicts])

print("\n=== B. many-to-many: two documents state the same value -> two claims, each with ONE evidence ===")
ev = [q("E1", "SYN-A", "SYN-FEED обновляется ежедневно."), q("E2", "SYN-B", "SYN-FEED обновляется ежедневно в 06:00.")]
r = result(ev); map_claims(r, QuestionFrame()); show(r)

print("\n=== C. a graph link claim is 'supported' by construction (eligibility=verified); no check of the quote ===")
r = WorkflowResult(skill_id="explain_graph", skill_version="1.0", state="completed",
    links=[LinkInfo(source="ent:integration:I1", target="ent:system:S1", relation="reads_from", declared=True,
                    graph="entity", edge_id="rel-1", eligibility="verified", declared_in=["SYN-INT-001"],
                    evidence_id="E9")],
    evidence=[q("E9", "SYN-INT-001", "Документ описывает выгрузку; источник SYN-S1 упомянут для контекста.")])
map_claims(r, QuestionFrame()); show(r)

print("\n=== D. frame fields direction/time/subjects have NO effect on apply_frame (dead) ===")
base_ev = [q("E1", "SYN-A", "SYN-FEED обновляется ежедневно."), q("E2", "SYN-B", "SYN-OUT читает данные из SYN-FEED ежечасно.")]
links = [LinkInfo(source="ent:integration:IN", target="ent:system:FEED", relation="writes_to", declared=True, graph="entity",
                  edge_id="in-1", eligibility="verified", declared_in=["SYN-A"], direction="in"),
         LinkInfo(source="ent:integration:OUT", target="ent:system:FEED", relation="reads_from", declared=True, graph="entity",
                  edge_id="out-1", eligibility="verified", declared_in=["SYN-B"], direction="in")]
outs = {}
for label, fr in {"any": QuestionFrame(),
                  "to+historical+subjects": QuestionFrame(direction="to", time="historical", subjects=["SYN-FEED"]),
                  "from+current": QuestionFrame(direction="from", time="current", subjects=["SYN-OTHER"]),
                  "relation=writes_to": QuestionFrame(relation="writes_to")}.items():
    r = WorkflowResult(skill_id="explain_graph", skill_version="1.0", state="completed",
                       evidence=copy.deepcopy(base_ev), links=copy.deepcopy(links))
    n = apply_frame(r, fr)
    outs[label] = ([e.id for e in r.evidence], [l.edge_id for l in r.links], n)
    print(f"  {label:28s} evidence={outs[label][0]} links={outs[label][1]} dropped={n}")
print("  identical outputs:", len({str(v) for v in outs.values()}) == 1)

print("\n=== E. rule_frame: what forms a scope ===")
snap = Snap("SYN-INT-001", "SYN-INT-002", "SYN-INT-003")
for qn in ["Какие документы, кроме SYN-INT-001, указывают частоту SYN-FEED?",
           "Найди документы, которые противоречат SYN-INT-001 по частоте SYN-FEED.",
           "Что сказано о частоте SYN-FEED в двух документах?",
           "Сравни частоту SYN-FEED только в двух интеграционных документах.",
           "Ответь, не используя SYN-INT-001: какая частота у SYN-FEED?",
           "What does SYN-INT-002 say, ignoring SYN-INT-001, about SYN-FEED frequency?",
           "Только по SYN-INT-001: какая частота у SYN-FEED?",
           "Как SYN-FEED обновлялся раньше?",
           "Какая частота будет у SYN-FEED после миграции в 2027 году?"]:
    f = rule_frame(qn, snap)
    print(f"  {qn!r}\n     -> documents={f.documents} exclusive={f.exclusive} relation={f.relation} time={f.time} conditions={f.conditions} subjects={f.subjects}")

print("\n=== F. naming a document = scope -> other documents' quotes dropped (over-narrowing) ===")
qn = "Какие документы, кроме SYN-INT-001, указывают частоту SYN-FEED?"
fr = rule_frame(qn, snap).with_question(qn)
ev = [q("E1", "SYN-INT-001", "SYN-FEED обновляется ежедневно."),
      q("E2", "SYN-INT-002", "SYN-FEED обновляется ежедневно в 06:00 UTC."),
      q("E3", "SYN-INT-003", "Загрузка SYN-FEED выполняется ежедневно.")]
r = result(ev)
n = apply_frame(r, fr)
print("  frame:", fr.describe())
print("  kept evidence:", [(e.id, e.document_id) for e in r.evidence], "dropped:", n)

print("\n=== G. 'ignoring X' / 'не используя X' -> X becomes THE scope ===")
qn = "Ответь, не используя SYN-INT-001: какая частота у SYN-FEED?"
fr = rule_frame(qn, snap).with_question(qn)
r = result(copy.deepcopy(ev)); n = apply_frame(r, fr)
print("  kept evidence:", [(e.id, e.document_id) for e in r.evidence], "dropped:", n)

print("\n=== H. relation frame drops conditional quotes only for 'frequency'; for a graph predicate nothing ===")
ev = [q("E1", "SYN-A", "Если SYN-CRM недоступна, SYN-FEED читает данные из SYN-BACKUP.")]
r = result(ev); n = apply_frame(r, QuestionFrame(relation="reads_from"))
print("  relation=reads_from, conditional reads_from quote kept:", [e.id for e in r.evidence], "dropped", n)
ev = [q("E1", "SYN-A", "Если нагрузка высока, SYN-FEED обновляется ежечасно.")]
r = result(ev); n = apply_frame(r, QuestionFrame(relation="frequency"))
print("  relation=frequency, conditional frequency quote kept:", [e.id for e in r.evidence], "dropped", n)

print("\n=== I. model frame with direction/time is accepted and then ignored ===")
f = checked_frame({"subjects": ["SYN-FEED"], "relation": "writes_to", "direction": "to", "time": "historical"}, snap)
print("  checked:", f)
