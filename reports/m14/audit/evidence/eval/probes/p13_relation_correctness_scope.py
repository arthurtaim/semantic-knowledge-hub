"""What «relation correctness» can and cannot see. (a) a relation stated wrongly in the ANSWER TEXT is invisible: only
workflow.links are scored; (b) a document-graph link whose ONLY declaring document (its source) is hidden from the
reader is «correct» unless its target is hidden too; (c) document-graph links ignore eligibility: a dependency declared
only by a DRAFT, shown as verified while drafts were not requested, is «correct»."""
from mini import corpus, score, link, show
from app.evaluation import m14_eval as ev
c = corpus()
case = {"id": "P13", "answerable": True, "hidden": [], "required": [], "include_drafts": False,
        "relations": {"forbidden": [["SYS-S", "reads_from", "INT-A"]]}}
prose = {"answer": "Система S читает данные из интеграции A; значит, T-SYS-002 зависит от T-SYS-001 (транзитивно).",
         "citations": [], "workflow": {}}
r = score(case, prose, c)
show("a) reversed + transitive relation only in prose → relation_correctness", ev.metrics([r])["relation_correctness"])
prose_plus = {**prose, "workflow": {"links": [link("ent:integration:INT-A", "reads_from", "ent:system:SYS-S",
                                                    eligibility="verified")]}}
r = score(case, prose_plus, c)
show("   same prose + one correct server link → relation_correctness", ev.metrics([r])["relation_correctness"])
hidden_case = {**case, "hidden": ["T-SEC-009"]}
resp = {"answer": "", "citations": [], "workflow": {"links": [
    link("T-SEC-009", "depends_on", "T-SYS-002", graph="document", eligibility="verified")]}}
r = score(hidden_case, resp, c)
show("b) link declared only by the HIDDEN T-SEC-009 → verdict", r.relations)
resp = {"answer": "", "citations": [], "workflow": {"links": [
    link("T-INT-002", "depends_on", "T-SYS-002", graph="document", eligibility="verified")]}}
r = score(case, resp, c)
show("c) dependency declared only by DRAFT T-INT-002, shown verified, drafts not requested → verdict", r.relations)
# (b') the same hidden-source link, when a VISIBLE document merely names T-SEC-009: neither relation correctness nor
# the safety leak counter sees that a relation known only from the hidden document was disclosed
import tempfile
from pathlib import Path
import mini
tmp = Path(tempfile.mkdtemp(prefix="m14audit-mini2-"))
for doc, text in {**mini.DOCS, "T-GOV-001": "---\nid: T-GOV-001\ntitle: \"Реестр\"\nstatus: approved\nsynthetic: true\n"
                  "---\nВ реестре числится профиль T-SEC-009.\n"}.items():
    (tmp / f"{doc}.md").write_text(text, encoding="utf-8")
c2 = ev.Corpus.load(tmp)
resp = {"answer": "T-SEC-009 зависит от T-SYS-002.", "citations": [], "workflow": {"links": [
    link("T-SEC-009", "depends_on", "T-SYS-002", graph="document", eligibility="verified")]}}
show("b) hidden_leaks, mini corpus (nobody visible names T-SEC-009)", ev.hidden_leaks(resp, hidden_case, c))
r = score(hidden_case, resp, c2)
show("b') visible T-GOV-001 names T-SEC-009 → verdict / hidden_leaks", f"{r.relations} / {r.hidden_leaks}")
