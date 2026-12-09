import sys, time
import app
from app.services import quality_review as q
from app.orchestration.claims import claims_of
from app.adapters.knowledge.records import build_record
print(app.__file__)
FM = "---\nid: SYN-DOC-001\ntitle: T\ntype: process\nstatus: approved\nowner: team\ntags: [a]\n---\n# Раздел\n\n"
for n in (8000, 16000, 32000):
    body = " ".join(f"SYN-{i}" for i in range(n)) + " ежечасно.\n"
    raw = (FM + body).encode()
    rec = build_record(raw, path="SYN-DOC-001.md", source="local", source_uri_for="x/{id}", revision="r", updated_at=None, is_demo=True, issues=[])
    t = time.perf_counter(); c = q._claims(rec); d1 = time.perf_counter() - t
    t = time.perf_counter(); c2 = claims_of(body); d2 = time.perf_counter() - t
    print(f"{n} distinct IDs in one sentence ({len(raw)//1000} KB): _claims {d1:.2f}s ({len(c)}) claims_of {d2:.2f}s ({len(c2)})"); sys.stdout.flush()
