"""P7: a quote OUTSIDE the document frame kept as a link's support: its claim is labelled scope_relation=in_scope. Run like p1."""
from app.domain.workflow import EvidenceItem, WorkflowResult, LinkInfo
from app.orchestration.claims import analyse
from app.orchestration.evidence_map import apply_frame, map_claims
from app.orchestration.frame import QuestionFrame
def q(eid, doc, text): return EvidenceItem(id=eid, kind="verified_fact", step_id="s1", statement=text, document_id=doc, status="approved", revision="r", quote=text)
ev = [q("E1", "SYN-A", "SYN-FEED обновляется ежедневно."), q("E2", "SYN-B", "SYN-B читает SYN-FEED и обновляется ежечасно.")]
r = WorkflowResult(skill_id="research_compare", skill_version="1.0", state="completed", evidence=ev,
                   links=[LinkInfo(source="SYN-B", target="SYN-A", relation="references", declared=False, evidence_id="E2")])
c, k, _ = analyse(ev, negation_conflicts=True); r.claims += c
fr = QuestionFrame(documents=["SYN-A"])
apply_frame(r, fr); map_claims(r, fr)
for cl in r.claims: print(cl.claim_id, cl.document_id, cl.subject, cl.value, "scope_relation=", cl.scope_relation)
