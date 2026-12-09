"""In-process: app + lifespan + ASGI transport in ONE event-loop thread. cProfile is enabled only in that thread, so it
captures exactly the CPU executed on the event loop (work offloaded with to_thread runs elsewhere and is not counted).
Env must be set by the caller (allowlisted). argv: out_prefix question skill_id [repeats]"""
from __future__ import annotations

import asyncio
import cProfile
import io
import json
import os
import pstats
import sys
import time

import httpx


async def main() -> None:
    out_prefix, question, skill = sys.argv[1], sys.argv[2], sys.argv[3]
    repeats = int(sys.argv[4]) if len(sys.argv) > 4 else 2
    import app as appmod
    from app.config import get_settings
    from app.main import create_app

    settings = get_settings()
    application = create_app(settings)
    rows = []
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1", headers={"X-SKH-Client": "test"}, timeout=300) as client:
            body = {"question": question, "skill_id": skill}
            t0 = time.perf_counter(); c0 = time.process_time()
            r = await client.post("/api/assistant/ask", json=body)
            rows.append({"phase": "warm", "status": r.status_code, "wall_s": round(time.perf_counter() - t0, 3), "cpu_s": round(time.process_time() - c0, 3), "state": ((r.json().get("workflow") or {}).get("state") if r.status_code == 200 else r.text[:200])})
            for i in range(repeats):
                prof = cProfile.Profile()
                t0 = time.perf_counter(); c0 = time.process_time(); tc0 = time.thread_time()
                prof.enable()
                r = await client.post("/api/assistant/ask", json=body)
                prof.disable()
                wall = time.perf_counter() - t0; cpu = time.process_time() - c0; tcpu = time.thread_time() - tc0
                js = r.json() if r.status_code == 200 else {}
                wf = js.get("workflow") or {}
                rows.append({"phase": f"profiled{i}", "status": r.status_code, "wall_s": round(wall, 3), "process_cpu_s": round(cpu, 3), "loop_thread_cpu_s": round(tcpu, 3), "state": wf.get("state"), "trace_steps": [(s.get("code"), s.get("state"), s.get("duration_ms")) for s in ((wf.get("trace") or {}).get("steps") or [])]})
                s = io.StringIO()
                st = pstats.Stats(prof, stream=s)
                st.sort_stats("tottime").print_stats(30)
                st.sort_stats("cumulative").print_stats(70)
                with open(f"{out_prefix}.prof{i}.txt", "w") as fh:
                    fh.write(s.getvalue())
                prof.dump_stats(f"{out_prefix}.prof{i}.pstats")
    rows.append({"app_file": appmod.__file__, "loadavg": os.getloadavg()})
    with open(f"{out_prefix}.json", "w") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    print(json.dumps(rows, ensure_ascii=False, indent=1))

asyncio.run(main())
