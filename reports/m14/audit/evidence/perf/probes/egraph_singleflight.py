"""In-process (probe-side instrumentation only): count entity-projection builds started / finished when c concurrent
M14 entity questions arrive on a COLD cache, and whether a later request is still cold. argv: out c question"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time

import httpx


async def main() -> None:
    out, c, question = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    from app.config import get_settings
    from app.main import create_app

    application = create_app(get_settings())
    svc = application.state.container.entity_graph
    real = svc.builder
    log: list[dict] = []
    lock = threading.Lock()
    t_start = time.perf_counter()

    def counting(snapshot, generation):
        t0 = time.perf_counter()
        with lock:
            log.append({"event": "start", "t": round(t0 - t_start, 2), "thread": threading.current_thread().name})
        g = real(snapshot, generation)
        with lock:
            log.append({"event": "end", "t": round(time.perf_counter() - t_start, 2), "dur": round(time.perf_counter() - t0, 2), "thread": threading.current_thread().name})
        return g

    svc.builder = counting
    rows: list[dict] = []
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1", headers={"X-SKH-Client": "test"}, timeout=600) as client:
            body = {"question": question, "skill_id": "explain_graph"}

            async def one(k: int) -> dict:
                t = time.perf_counter()
                r = await client.post("/api/assistant/ask", json=body)
                wf = (r.json().get("workflow") or {}) if r.status_code == 200 else {}
                return {"k": k, "status": r.status_code, "state": wf.get("state"), "wall_s": round(time.perf_counter() - t, 2),
                        "steps": [(s.get("code"), s.get("state"), s.get("duration_ms")) for s in (wf.get("trace") or {}).get("steps") or []]}

            t_start = time.perf_counter()
            rows += await asyncio.gather(*(one(k) for k in range(c)))
            rows.append({"after_batch_builds": list(log), "threads_alive": threading.active_count(), "cache_set": svc._cache is not None})
            t = time.perf_counter()
            rows.append({"followup": await one(99), "builds_total_started": sum(1 for e in log if e["event"] == "start")})
            # let orphan builds finish to count them
            for _ in range(240):
                if sum(1 for e in log if e["event"] == "end") >= sum(1 for e in log if e["event"] == "start"):
                    break
                await asyncio.sleep(0.5)
            rows.append({"final_builds": list(log), "loadavg": os.getloadavg()})
    with open(out, "w") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    print(json.dumps(rows, ensure_ascii=False))

asyncio.run(main())
