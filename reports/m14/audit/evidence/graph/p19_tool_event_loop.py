"""P19: one graph_inspect call through the real executor on a large projection (synthetic builder injected; the
projection is built once and cached, the measured call is the second one). The call runs on the event loop: its CPU
time is how long every other request on the loop waits. Also: an asyncio watchdog measures the actual loop stall."""
import asyncio, sys, time
from probe_lib import Harness, doc, make_kb, show, OWNER, APPROVED
from app.domain.assistant_tools import validate_call
from app.services.assistant_tools import ToolContext
from app.services.entity_graph import EntityGraphService
sys.argv = [sys.argv[0], "10"]
import p08_work_bounds as w  # reuses its builders (prints its own small runs first)
root = make_kb("p19", [doc("SYN-DOC-001")])
h = Harness(root, m14=True)
K, M = 199, int(__import__("os").environ.get("P19_M", "1000"))
big = w.star_of_hubs(K, M)
h.executor._entity_graph = EntityGraphService(h.knowledge, builder=lambda snap, gen: big)
ctx = ToolContext(user=OWNER, allowed_statuses=APPROVED)
async def one(args):
    name, parsed = validate_call("graph_inspect", args, h.executor.available(ctx))
    return await h.executor.execute(ctx, name, parsed, fact_ref="F1", cid_start=1)
async def measured(args):
    stalls = []
    async def watchdog():
        last = time.perf_counter()
        while True:
            await asyncio.sleep(0.005)
            now = time.perf_counter(); stalls.append(now - last - 0.005); last = now
    await one(args)  # warm the cache (projection build)
    dog = asyncio.create_task(watchdog()); await asyncio.sleep(0.02)
    t0 = time.process_time(); r = await one(args); cpu = time.process_time() - t0
    await asyncio.sleep(0.02); dog.cancel()
    return r, cpu, max(stalls)
for args in ({"operation": "neighbors", "graph": "entity", "entity_id": "ent:constraint:CENTRE"},
             {"operation": "neighbors", "graph": "entity", "entity_id": "ent:dataset:H000"},
             {"operation": "path", "graph": "entity", "entity_id": "ent:dataset:H000", "target_entity_id": "ent:dataset:H001", "mode": "flow"}):
    r, cpu, stall = asyncio.run(measured(args))
    print(f"{args['operation']} {args.get('entity_id')} relations={len(big.relations)}: cpu={cpu:.3f}s max loop stall={stall:.3f}s reported={r.payload.get('truncation')}")
