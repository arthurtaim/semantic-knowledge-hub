"""Doc-graph rebuild (M14: off_loop on the 2-worker AUTHORING pool) queued behind two large authoring parses?
A new document in the SCRATCH knowledge dir makes a new generation (cold doc graph); then (a) explain_graph alone,
(b) explain_graph 0.2 s after two 480 KB `[` authoring checks. argv: tree out"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
from common import S  # noqa: E402
from uv_harness import HEADERS, Server  # noqa: E402

tree, out = sys.argv[1], sys.argv[2]
srv = Server(tree, 18161, S / "corpus" / "knowledge", {"M14_GRAPH_EVIDENCE_ENABLED": "true"}, f"hol_{tree}")
body_q = {"question": "Как связаны документы DEMO-BENCH-CYC-1 и DEMO-BENCH-CYC-2?", "skill_id": "explain_graph"}
heavy = "[" * (480 * 1024) + "\n"
rows = []


def touch(n: int) -> None:  # a new synthetic doc in the scratch workspace -> next snapshot is a new generation
    p = srv.state / "knowledge" / f"DEMO-HOL-{n:03d}.md"
    p.write_text(f'---\nid: DEMO-HOL-{n:03d}\ntitle: "HOL {n}"\ntype: process\nstatus: approved\nowner: demo\nversion: "1.0"\nsynthetic: true\nreviewed_at: 2026-12-01\nupdated_at: 2026-12-01\n---\n## Назначение\n\nСинтетика {n}.\n', encoding="utf-8")


def ask(c: httpx.Client) -> dict:
    t = time.perf_counter()
    r = c.post("/api/assistant/ask", json=body_q)
    wf = (r.json().get("workflow") or {}) if r.status_code == 200 else {}
    steps = (wf.get("trace") or {}).get("steps") or []
    return {"wall_s": round(time.perf_counter() - t, 2), "status": r.status_code, "state": wf.get("state"),
            "steps": [(s.get("code"), s.get("state"), s.get("duration_ms"), s.get("tools")) for s in steps],
            "links": len(wf.get("links") or [])}


try:
    srv.start()
    with httpx.Client(base_url=srv.base, headers=HEADERS, timeout=180) as c:
        rows.append({"case": "warmup", **ask(c)})
        for n, case in ((1, "cold_graph_alone"), (2, "cold_graph_behind_2_authoring_parses"), (3, "cold_graph_alone_again")):
            touch(n)
            c.get("/api/documents")  # let the snapshot see the new file
            heavy_res: list[float] = []
            ths = []
            if "behind" in case:
                def check() -> None:
                    t = time.perf_counter()
                    with httpx.Client(base_url=srv.base, headers=HEADERS, timeout=180) as hc:
                        hc.post("/api/authoring/check", json={"metadata": {"title": "HOL"}, "body": heavy})
                    heavy_res.append(round(time.perf_counter() - t, 2))
                ths = [threading.Thread(target=check) for _ in range(2)]
                for th in ths:
                    th.start()
                time.sleep(0.2)
            r = ask(c)
            for th in ths:
                th.join()
            rows.append({"case": case, **r, "authoring_checks_s": heavy_res, "loadavg": os.getloadavg()})
finally:
    srv.stop()
with open(out, "a") as fh:
    for r in rows:
        fh.write(json.dumps({"tree": tree, **r}, ensure_ascii=False) + "\n")
for r in rows:
    print(r)
