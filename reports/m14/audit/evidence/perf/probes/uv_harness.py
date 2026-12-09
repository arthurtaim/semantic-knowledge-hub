"""Real uvicorn (`python -m app`, the app's own entry point) with an ALLOWLISTED env, ports 18100-18199 only.
For each level c: c concurrent POST /api/assistant/ask while two neighbours loop (GET /api/health) and
(GET /api/documents/DEMO-PROC-009). Records per request latency/status/state, neighbour max/p95/max gap, server CPU
(ps) and peak RSS, loadavg before/after. Cold = fresh server per batch (no warm-up)."""
from __future__ import annotations

import argparse
import json
import os
import signal
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
from common import PY, S, TREES, app_env, fresh_state

HEADERS = {"X-SKH-Client": "test"}


class Server:
    def __init__(self, tree: str, port: int, corpus: Path, flags: dict[str, str], name: str) -> None:
        assert 18100 <= port <= 18199
        self.tree, self.port = TREES[tree], port
        self.state = fresh_state(name)
        self.env = app_env(self.tree, self.state, corpus, port, flags)
        self.proc: subprocess.Popen[bytes] | None = None
        self.base = f"http://127.0.0.1:{port}"

    def start(self) -> float:
        t0 = time.perf_counter()
        log = open(self.state / "server.log", "ab")
        self.proc = subprocess.Popen([PY, "-m", "app"], cwd=self.tree / "backend", env=self.env, stdout=log,
                                     stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{self.base}/api/health", timeout=2).status_code == 200:
                    return time.perf_counter() - t0
            except httpx.HTTPError:
                pass
            if self.proc.poll() is not None:
                raise SystemExit(f"server exited; log {self.state / 'server.log'}")
            time.sleep(0.2)
        raise SystemExit("no start")

    def stop(self) -> None:
        if self.proc is None:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
            self.proc.wait(timeout=15)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.proc = None

    def usage(self) -> tuple[float, float]:
        assert self.proc is not None
        out = subprocess.run(["/bin/ps", "-o", "time=,rss=", "-p", str(self.proc.pid)], capture_output=True,
                             text=True, check=False).stdout.split()
        if len(out) < 2:
            return 0.0, 0.0
        parts = [float(p) for p in out[0].replace("-", ":").split(":")]
        return sum(p * 60**i for i, p in enumerate(reversed(parts))), int(out[1]) / 1024

    def threads(self) -> int:
        out = subprocess.run(["/bin/ps", "-M", "-p", str(self.proc.pid)], capture_output=True, text=True,
                             check=False).stdout.strip().splitlines()
        return max(0, len(out) - 1)


class Neighbour(threading.Thread):
    def __init__(self, base: str, path: str) -> None:
        super().__init__(daemon=True)
        self.base, self.path = base, path
        self.stop_event = threading.Event()
        self.lat: list[float] = []
        self.stamps: list[float] = []
        self.errors: list[str] = []

    def run(self) -> None:
        with httpx.Client(base_url=self.base, headers=HEADERS, timeout=120) as c:
            self.stamps.append(time.perf_counter())
            while not self.stop_event.is_set():
                t = time.perf_counter()
                try:
                    r = c.get(self.path)
                    if r.status_code != 200:
                        self.errors.append(str(r.status_code))
                except httpx.HTTPError as e:
                    self.errors.append(type(e).__name__)
                now = time.perf_counter()
                self.lat.append(now - t)
                self.stamps.append(now)
                time.sleep(0.02)

    def summary(self, prefix: str) -> dict:
        lat = sorted(self.lat) or [0.0]
        gaps = [b - a for a, b in zip(self.stamps, self.stamps[1:])] or [0.0]
        return {f"{prefix}_n": len(self.lat), f"{prefix}_max_s": round(lat[-1], 3),
                f"{prefix}_p95_s": round(lat[max(0, int(0.95 * len(lat)) - 1)], 3),
                f"{prefix}_p50_s": round(statistics.median(lat), 3), f"{prefix}_max_gap_s": round(max(gaps), 3),
                f"{prefix}_errors": self.errors[:3]}


def batch(server: Server, body: dict, n: int, timeout: float) -> dict:
    nh, nd = Neighbour(server.base, "/api/health"), Neighbour(server.base, "/api/documents/DEMO-PROC-009")
    peak = [0.0]
    stop = threading.Event()

    def sample() -> None:
        while not stop.is_set():
            peak[0] = max(peak[0], server.usage()[1])
            time.sleep(0.1)

    sampler = threading.Thread(target=sample, daemon=True)
    la0 = os.getloadavg()
    nh.start(); nd.start(); sampler.start()
    time.sleep(0.3)
    cpu0, _ = server.usage()
    th0 = server.threads()
    lat = [0.0] * n
    outc = [""] * n
    extra: list[dict] = [{} for _ in range(n)]

    def one(k: int) -> None:
        t = time.perf_counter()
        try:
            with httpx.Client(base_url=server.base, headers=HEADERS, timeout=timeout) as c:
                r = c.post("/api/assistant/ask", json=body)
            if r.status_code == 200:
                wf = r.json().get("workflow") or {}
                outc[k] = f"200:{wf.get('state')}"
                tr = wf.get("trace") or {}
                extra[k] = {"duration_ms": tr.get("duration_ms"), "steps": [(s.get("code"), s.get("state"), s.get("duration_ms")) for s in tr.get("steps") or []]}
            else:
                outc[k] = f"{r.status_code}:{r.text[:80]}"
        except httpx.HTTPError as e:
            outc[k] = type(e).__name__
        lat[k] = time.perf_counter() - t

    t0 = time.perf_counter()
    ts = [threading.Thread(target=one, args=(k,)) for k in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    el = time.perf_counter() - t0
    time.sleep(0.2)
    cpu1, _ = server.usage()
    th1 = server.threads()
    nh.stop_event.set(); nd.stop_event.set(); stop.set()
    nh.join(); nd.join(); sampler.join()
    return {"batch_s": round(el, 3), "latencies_s": [round(x, 3) for x in lat], "outcomes": outc, "traces": extra,
            "server_cpu_s": round(cpu1 - cpu0, 2), "rss_peak_mb": round(peak[0], 1), "threads_before": th0,
            "threads_after": th1, "loadavg_before": [round(x, 2) for x in la0],
            "loadavg_after": [round(x, 2) for x in os.getloadavg()], **nh.summary("health"), **nd.summary("doc")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--flags", default="{}")
    ap.add_argument("--question", required=True)
    ap.add_argument("--skill", required=True)
    ap.add_argument("--levels", default="1,2,4,8")
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--timeout", type=float, default=240)
    ap.add_argument("--label", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cold", action="store_true")
    a = ap.parse_args()
    flags = json.loads(a.flags)
    body = {"question": a.question, "skill_id": a.skill}
    levels = [int(x) for x in a.levels.split(",")]
    meta = {"label": a.label, "tree": a.tree, "flags": flags, "skill": a.skill, "corpus": Path(a.corpus).name}
    with open(a.out, "a") as out:
        def emit(row: dict) -> None:
            out.write(json.dumps(row, ensure_ascii=False) + "\n"); out.flush()
            print(json.dumps({k: row.get(k) for k in ("label", "tree", "mode", "c", "repeat", "batch_s", "latencies_s", "health_max_s", "doc_max_s", "server_cpu_s", "outcomes", "loadavg_before")}, ensure_ascii=False), flush=True)
        if a.cold:
            for level in levels:
                for rep in range(1, a.repeats + 1):
                    srv = Server(a.tree, a.port, Path(a.corpus), flags, f"uv_{a.label}")
                    try:
                        start_s = srv.start()
                        emit({**meta, "mode": "cold", "c": level, "repeat": rep, "startup_s": round(start_s, 2), **batch(srv, body, level, a.timeout)})
                    finally:
                        srv.stop()
            return
        srv = Server(a.tree, a.port, Path(a.corpus), flags, f"uv_{a.label}")
        try:
            start_s = srv.start()
            with httpx.Client(base_url=srv.base, headers=HEADERS, timeout=a.timeout) as c:
                t = time.perf_counter(); r = c.post("/api/assistant/ask", json=body)
                emit({**meta, "mode": "warmup", "c": 1, "repeat": 0, "startup_s": round(start_s, 2), "batch_s": round(time.perf_counter() - t, 3), "outcomes": [f"{r.status_code}:{(r.json().get('workflow') or {}).get('state') if r.status_code == 200 else r.text[:100]}"]})
            for level in levels:
                for rep in range(1, a.repeats + 1):
                    emit({**meta, "mode": "warm", "c": level, "repeat": rep, **batch(srv, body, level, a.timeout)})
        finally:
            srv.stop()


if __name__ == "__main__":
    main()
