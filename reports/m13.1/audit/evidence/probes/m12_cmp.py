from types import SimpleNamespace
from app.services import quality_review as q
S = ["По данным мониторинга DEMO-INT-001 обновляется ежечасно.", "Заменённый набор DEMO-INT-001 обновляется ежедневно.", "DEMO-INT-001 обновляется ежечасно."]
for s in S:
    doc = SimpleNamespace(id="DEMO-X-001", body="# T\n\n" + s + "\n", sections=[], title="T", path="x.md")
    try:
        out = q._claims(doc)
        print(f"{s!r:62} -> {[(getattr(c,'subject',None), getattr(c,'value',None) or getattr(c,'frequency',None)) for c in out]}")
    except Exception as e:
        print(s, "ERR", type(e).__name__, str(e)[:100])
