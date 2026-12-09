"""Auditor's probe: bulk-import upload of one synthetic .md with a whitespace gap between governed names, through a real
uvicorn; neighbour GET /api/health latency measured meanwhile. usage: probe_onboard2.py TREE PORT SHAPE N [N ...] (recheck: shape from shapes.py)"""
import io, json, os, subprocess, sys, tempfile, threading, time, zipfile
from pathlib import Path
import httpx
sys.path.insert(0, str(Path(__file__).resolve().parent))
from shapes import SHAPES
tree, port, shape, sizes = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], [int(x) for x in sys.argv[4:]]
H = {"X-SKH-Client": "test"}; BASE = f"http://127.0.0.1:{port}"
state = Path(tempfile.mkdtemp(prefix="skh-audit-onb-"))
env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "APP_ENV": "local", "APP_HOST": "127.0.0.1",
       "APP_PORT": str(port), "AUTH_MODE": "local_demo", "AI_PROVIDER": "mock", "LOG_LEVEL": "WARNING",
       "FIXTURES_DIR": str(tree / "fixtures/knowledge"), "LOCAL_KNOWLEDGE_DIR": str(state / "knowledge"),
       "SEARCH_INDEX_PATH": str(state / "s.sqlite3"), "APP_STATE_PATH": str(state / "a.sqlite3"),
       "PUBLICATION_STATE_PATH": str(state / "p.sqlite3"), "WORK_STATE_PATH": str(state / "w.sqlite3"),
       "CONFLUENCE_MOCK_STATE_PATH": str(state / "c.json"), "TRACKER_FAKE_STATE_DIR": str(state / "t"),
       "ONBOARDING_STATE_DIR": str(state / "o"), "DISCOVERY_STATE_DIR": str(state / "d"), "PYTHONPATH": str(tree / "backend")}
proc = subprocess.Popen([str(tree / ".venv/bin/python"), "-m", "app"], cwd=tree / "backend", env=env,
                        stdout=open(state / "server.log", "wb"), stderr=subprocess.STDOUT, start_new_session=True)
try:
    t0 = time.monotonic()
    while True:
        try:
            if httpx.get(BASE + "/api/health", headers=H, timeout=2).status_code == 200: break
        except httpx.HTTPError: pass
        if proc.poll() is not None or time.monotonic() - t0 > 120: sys.exit("server failed " + str(state))
        time.sleep(0.3)
    for n in sizes:
        md = "# Поток\n\n" + SHAPES[shape](n) + ".\n"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z: z.writestr("flow.md", md)
        lat, stop = [], threading.Event()
        def neighbour():
            cl = httpx.Client(base_url=BASE, headers=H, timeout=900)
            while not stop.is_set():
                s = time.perf_counter(); cl.get("/api/health"); lat.append((s, time.perf_counter() - s)); time.sleep(0.02)
        th = threading.Thread(target=neighbour); th.start(); time.sleep(0.3)
        s = time.perf_counter()
        r = httpx.post(BASE + "/api/onboarding/batches", headers=H, timeout=900,
                       files=[("files", ("b.zip", buf.getvalue(), "application/zip"))], data={"source_kind": "zip"})
        e = time.perf_counter(); time.sleep(0.2); stop.set(); th.join()
        w = [l for (st, l) in lat if st + l >= s and st <= e]
        print(json.dumps({"tree": tree.name, "shape": shape, "n": n, "md_kb": round(len(md.encode()) / 1000, 1), "status": r.status_code,
                          "upload_s": round(e - s, 2), "neighbour_max_s": round(max(w), 2) if w else None, "neighbour_n": len(w)}))
        sys.stdout.flush()
finally:
    proc.terminate()
    try: proc.wait(10)
    except subprocess.TimeoutExpired: proc.kill()
