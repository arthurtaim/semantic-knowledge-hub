"""P5: T20 ('P' vs 'not P') ignores context: scope (environment), quantifier, time. Run like p1."""
from app.orchestration.claims import analyse
from app.domain.workflow import EvidenceItem
def q(eid, doc, text): return EvidenceItem(id=eid, kind="verified_fact", step_id="s1", statement=text, document_id=doc, status="approved", revision="r", quote=text)
cases = {
 "env scope": ("SYN-FEED обновляется ежедневно.", "В тестовой среде SYN-FEED не обновляется ежедневно."),
 "quantifier": ("SYN-FEED обновляется ежедневно.", "Не все разделы SYN-FEED обновляются ежедневно."),
 "past": ("SYN-FEED обновляется ежедневно.", "В 2019 году SYN-FEED не обновлялся ежедневно."),
 "weekend exception (no freq in neg clause)": ("SYN-FEED обновляется ежедневно.", "SYN-FEED обновляется ежедневно, но не в выходные."),
 "EN future": ("SYN-FEED is updated daily.", "After the 2027 migration SYN-FEED will not be updated daily."),
}
for name, (a, b) in cases.items():
    _c, k, _i = analyse([q("E1", "SYN-A", a), q("E2", "SYN-B", b)], negation_conflicts=True)
    print(f"{name:42s} -> {[(x.classification, x.explanation[:90]) for x in k]}")
