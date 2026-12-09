"""Independent PRE-03 neighbour probe (auditor's own instrument; synthetic fixtures, loopback, mock AI).
usage: probe.py TREE PORT ROUTE CONCURRENCY REPEATS"""
import json, os, statistics, subprocess, sys, tempfile, threading, time
from pathlib import Path
import httpx

tree, port, route, conc, reps = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], int(sys.argv[4]), int(sys.argv[5])
H = {"X-SKH-Client": "test"}
BASE = f"http://127.0.0.1:{port}"
BODY = "[" * 480_000
ROUTES = {
    "import": ("/api/documents/import/preview", lambda: {"content": BODY, "filename": "probe.md"}),
    "check": ("/api/authoring/check", lambda: {"metadata": {"title": "probe"}, "body": BODY}),
}
state = Path(tempfile.mkdtemp(prefix="skh-audit-pre03-"))
env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "APP_ENV": "local", "APP_HOST": "127.0.0.1",
       "APP_PORT": str(port), "AUTH_MODE": "local_demo", "AI_PROVIDER": "mock", "LOG_LEVEL": "WARNING",
       "FIXTURES_DIR": str(tree / "fixtures/knowledge"), "LOCAL_KNOWLEDGE_DIR": str(state / "knowledge"),
       "SEARCH_INDEX_PATH": str(state / "s.sqlite3"), "APP_STATE_PATH": str(state / "a.sqlite3"),
       "PUBLICATION_STATE_PATH": str(state / "p.sqlite3"), "WORK_STATE_PATH": str(state / "w.sqlite3"),
       "CONFLUENCE_MOCK_STATE_PATH": str(state / "c.json"), "TRACKER_FAKE_STATE_DIR": str(state / "t"),
       "ONBOARDING_STATE_DIR": str(state / "o"), "DISCOVERY_STATE_DIR": str(state / "d"),
       "PYTHONPATH": str(tree / "backend")}
log = open(state / "server.log", "wb")
proc = subprocess.Popen([str(tree / ".venv/bin/python"), "-m", "app"], cwd=tree / "backend", env=env,
                        stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
try:
    t0 = time.monotonic()
    while True:
        try:
            if httpx.get(BASE + "/api/health", headers=H, timeout=2).status_code == 200: break
        except httpx.HTTPError: pass
        if proc.poll() is not None or time.monotonic() - t0 > 120: sys.exit("server failed: " + str(state))
        time.sleep(0.3)
    c = httpx.Client(base_url=BASE, headers=H, timeout=300)
    c.get("/api/documents/DEMO-INT-001"); c.post(ROUTES[route][0], json={**ROUTES[route][1](), **({"content": "# x"} if route == "import" else {"body": "# x"})})
    out = []
    for rep in range(reps):
        lat, stop = [], threading.Event()
        def neighbour():
            n = httpx.Client(base_url=BASE, headers=H, timeout=300)
            i = 0
            while not stop.is_set():
                path = "/api/health" if i % 2 == 0 else "/api/documents/DEMO-INT-001"
                s = time.perf_counter(); r = n.get(path); lat.append((s, time.perf_counter() - s, r.status_code)); i += 1
                time.sleep(0.02)
        heavy = []
        def hit():
            h = httpx.Client(base_url=BASE, headers=H, timeout=300)
            s = time.perf_counter(); r = h.post(ROUTES[route][0], json=ROUTES[route][1]()); heavy.append((time.perf_counter() - s, r.status_code))
        nt = threading.Thread(target=neighbour); nt.start(); time.sleep(0.3)
        start = time.perf_counter()
        ts = [threading.Thread(target=hit) for _ in range(conc)]
        [t.start() for t in ts]; [t.join() for t in ts]
        end = time.perf_counter(); time.sleep(0.2); stop.set(); nt.join()
        window = [l for (s, l, st) in lat if s + l >= start and s <= end]
        out.append({"rep": rep + 1, "heavy_s": [round(h, 2) for h, _ in heavy], "heavy_status": sorted({st for _, st in heavy}),
                    "neighbour_max_s": round(max(window), 3) if window else None, "neighbour_n": len(window),
                    "neighbour_p50_s": round(statistics.median(window), 3) if window else None,
                    "neighbour_errors": sum(1 for (_, _, st) in lat if st != 200)})
    print(json.dumps({"tree": str(tree), "route": route, "concurrency": conc, "runs": out}, ensure_ascii=False))
finally:
    proc.terminate()
    try: proc.wait(10)
    except subprocess.TimeoutExpired: proc.kill()
