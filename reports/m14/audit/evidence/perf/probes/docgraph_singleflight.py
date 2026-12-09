"""GraphService.graph_for (M14 single flight): failure propagation to every waiter, cleanup of `_building`, retry;
cancelled waiters never cancel the shared build; build runs on the 2-worker authoring pool. Probe-side monkeypatch only."""
from __future__ import annotations

import asyncio
import json
import threading
import time

from app.config import get_settings
from app.main import create_app
from app.services import graph as gmod


async def main() -> None:
    application = create_app(get_settings())
    c = application.state.container
    out = {}
    async with application.router.lifespan_context(application):
        user = c.demo_user()
        snap = await c.knowledge.snapshot(user)
        gen = c.knowledge.generation_label(snap)
        svc = c.graph
        real = gmod.build_canonical_graph
        calls = {"n": 0, "threads": set()}

        def failing(*a, **k):
            calls["n"] += 1; calls["threads"].add(threading.current_thread().name)
            time.sleep(0.3)
            raise RuntimeError("synthetic build failure")

        gmod.build_canonical_graph = failing
        svc._cache = None
        res = await asyncio.gather(*(svc.graph_for(snap, gen) for _ in range(5)), return_exceptions=True)
        out["failure"] = {"builds": calls["n"], "waiter_results": [type(r).__name__ for r in res],
                          "building_left": len(svc._building), "cache_set": svc._cache is not None,
                          "threads": sorted(calls["threads"])}
        calls["n"] = 0

        def slow(*a, **k):
            calls["n"] += 1
            time.sleep(1.0)
            return real(*a, **k)

        gmod.build_canonical_graph = slow
        tasks = [asyncio.ensure_future(svc.graph_for(snap, gen)) for _ in range(5)]
        await asyncio.sleep(0.2)
        for t in tasks[:4]:
            t.cancel()
        last = await tasks[4]
        out["cancel_waiters"] = {"builds": calls["n"], "cancelled": sum(t.cancelled() for t in tasks[:4]),
                                 "survivor_got_graph": last is not None, "building_left": len(svc._building),
                                 "cache_set": svc._cache is not None}
        # all waiters cancelled: the build still completes and fills the cache (no leak in _building)
        svc._cache = None; calls["n"] = 0
        tasks = [asyncio.ensure_future(svc.graph_for(snap, gen)) for _ in range(3)]
        await asyncio.sleep(0.2)
        for t in tasks:
            t.cancel()
        await asyncio.sleep(1.5)
        out["all_cancelled"] = {"builds": calls["n"], "building_left": len(svc._building), "cache_set": svc._cache is not None}
        gmod.build_canonical_graph = real
    print(json.dumps(out, ensure_ascii=False))

asyncio.run(main())
