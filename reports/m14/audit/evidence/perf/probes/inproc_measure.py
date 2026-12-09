"""In-process, no profiler: loop-thread CPU (thread_time) and wall of each question, warm (2nd of 2 runs, then a 3rd).
argv: out label then pairs question|||skill ..."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time

import httpx


async def main() -> None:
    out, label = sys.argv[1], sys.argv[2]
    pairs = [a.split("|||") for a in sys.argv[3:]]
    from app.config import get_settings
    from app.main import create_app

    application = create_app(get_settings())
    rows = []
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1", headers={"X-SKH-Client": "test"}, timeout=600) as client:
            for q, skill in pairs:
                body = {"question": q, "skill_id": skill}
                runs = []
                for i in range(3):
                    t0 = time.perf_counter(); c0 = time.thread_time(); p0 = time.process_time()
                    r = await client.post("/api/assistant/ask", json=body)
                    js = r.json() if r.status_code == 200 else {}
                    wf = js.get("workflow") or {}
                    ev = wf.get("evidence") or []
                    runs.append({"wall_s": round(time.perf_counter() - t0, 3), "loop_cpu_s": round(time.thread_time() - c0, 3),
                                 "proc_cpu_s": round(time.process_time() - p0, 3), "status": r.status_code, "state": wf.get("state"),
                                 "resp_bytes": len(r.content), "max_quote_chars": max((len(e.get("quote") or "") for e in ev), default=0)})
                rows.append({"label": label, "skill": skill, "q": q[:60], "runs": runs, "loadavg": os.getloadavg()})
    with open(out, "a") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(json.dumps(rows, ensure_ascii=False))

asyncio.run(main())
