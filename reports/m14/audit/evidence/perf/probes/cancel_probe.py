"""Client disconnect mid-request on a real uvicorn: does the server stop working? argv: tree label corpus question skill"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
from uv_harness import HEADERS, Server  # noqa: E402

tree, label, corpus, question, skill, out = sys.argv[1:7]
srv = Server(tree, 18160, Path(corpus), {"M14_GRAPH_EVIDENCE_ENABLED": "true"}, f"cancel_{label}")
rows = []
body = {"question": question, "skill_id": skill}


def cpu_trace(seconds: float) -> list[tuple[float, float]]:
    pts, t0 = [], time.perf_counter()
    while time.perf_counter() - t0 < seconds:
        pts.append((round(time.perf_counter() - t0, 2), srv.usage()[0]))
        time.sleep(0.1)
    return pts


try:
    srv.start()
    with httpx.Client(base_url=srv.base, headers=HEADERS, timeout=120) as c:
        r = c.post("/api/assistant/ask", json=body)  # warm-up
        c0 = srv.usage()[0]; t = time.perf_counter()
        r = c.post("/api/assistant/ask", json=body)
        full = {"full_request_wall_s": round(time.perf_counter() - t, 2), "full_request_cpu_s": round(srv.usage()[0] - c0, 2), "status": r.status_code}
    rows.append({"label": label, "case": "full", **full})
    time.sleep(1.0)
    for case, path in (("ask_disconnect_0.3s", "/api/assistant/ask"), ("stream_disconnect_after_first_event", "/api/assistant/ask/stream")):
        time.sleep(1.0)
        c0 = srv.usage()[0]
        t_disc = None
        def client() -> None:
            global t_disc
            try:
                if path.endswith("stream"):
                    with httpx.Client(base_url=srv.base, headers=HEADERS, timeout=60) as c:
                        with c.stream("POST", path, json=body) as resp:
                            for line in resp.iter_lines():
                                break  # first event, then close the connection
                    t_disc = time.perf_counter()
                else:
                    with httpx.Client(base_url=srv.base, headers=HEADERS, timeout=httpx.Timeout(0.3)) as c:
                        c.post(path, json=body)
            except httpx.HTTPError:
                t_disc = time.perf_counter()
        t0 = time.perf_counter()
        th = threading.Thread(target=client); th.start()
        trace = cpu_trace(8.0)
        th.join()
        # CPU spent after the client went away
        after = [cpu for (ts, cpu) in trace if t_disc is not None and t0 + ts >= t_disc]
        spent_after = round(after[-1] - after[0], 2) if len(after) > 1 else None
        busy_until = max((ts for (ts, cpu), (_, prev) in zip(trace[1:], trace[:-1]) if cpu - prev > 0.03), default=None)
        rows.append({"label": label, "case": case, "disconnect_at_s": round(t_disc - t0, 2) if t_disc else None,
                     "server_cpu_total_s": round(trace[-1][1] - c0, 2), "server_cpu_after_disconnect_s": spent_after,
                     "server_busy_until_s": busy_until, "loadavg": os.getloadavg()})
    log = (srv.state / "server.log").read_text(errors="replace")[-3000:]
    rows.append({"label": label, "server_log_tail_cancel_lines": [l for l in log.splitlines() if "cancel" in l.lower() or "interrupt" in l.lower()][-5:]})
finally:
    srv.stop()
with open(out, "a") as fh:
    for r in rows:
        fh.write(json.dumps(r, ensure_ascii=False) + "\n")
for r in rows:
    print(r)
