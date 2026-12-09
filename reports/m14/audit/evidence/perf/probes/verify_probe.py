"""validator._section_of / verify worst case: a quote from the LAST section of a ~500 KB document (CPU, loop-bound)."""
import asyncio, json, time
from app.config import get_settings
from app.main import create_app
from app.orchestration import validator
from app.orchestration.specialists import Candidate
from app.orchestration.specialists.research import sentences
from app.domain.models import DocStatus


async def main():
    application = create_app(get_settings()); c = application.state.container
    async with application.router.lifespan_context(application):
        snap = await c.knowledge.snapshot(c.demo_user())
        doc = snap.get("DEMO-BENCH-L1")
        first = sentences(doc.sections[1].text)[0]
        last = sentences(doc.sections[-1].text)[0]
        out = {"sections": len(doc.sections), "bytes": len(doc.body.encode())}
        for name, q in (("first_section_quote", first), ("last_section_quote", last)):
            cands = [("s1", Candidate(f"k{i}", doc.id, q, q)) for i in range(2)]
            t = time.process_time()
            v = validator.verify(cands, snap, snap, frozenset({DocStatus.approved}))
            out[name] = {"cpu_s": round(time.process_time() - t, 3), "kept": len(v.items)}
        # 6 documents x 2 quotes from the last section: what research could hand the validator
        cands = []
        for k in range(1, 7):
            d = snap.get(f"DEMO-BENCH-L{k}")
            q = sentences(d.sections[-1].text)[0]
            cands += [("s1", Candidate(f"{k}a", d.id, q, q)), ("s1", Candidate(f"{k}b", d.id, q + " ", q))]
        t = time.process_time()
        v = validator.verify(cands, snap, snap, frozenset({DocStatus.approved}))
        out["six_docs_last_section"] = {"cpu_s": round(time.process_time() - t, 3), "kept": len(v.items)}
    print(json.dumps(out))

asyncio.run(main())
