import sys, time
import app
from app.services import quality_review as q
from app.adapters.knowledge.records import build_record
print(app.__file__)
FM = "---\nid: SYN-DOC-001\ntitle: T\ntype: process\nstatus: approved\nowner: team\ntags: [a]\n---\n# Раздел\n\n"
for kb in [int(x) for x in sys.argv[1:]]:
    n = (kb * 1000 - 200) // 13
    body = "вместо " * n + "SYN-A обновляется ежечасно.\n"
    raw = (FM + body).encode()
    rec = build_record(raw, path="SYN-DOC-001.md", source="local", source_uri_for="x/{id}", revision="r", updated_at=None, is_demo=True, issues=[])
    s = time.perf_counter(); c = q._claims(rec); d = time.perf_counter() - s
    print(f"quality_review._claims doc={len(raw)//1000} KB ({n} relation words): {d:.2f}s claims={len(c)}"); sys.stdout.flush()
