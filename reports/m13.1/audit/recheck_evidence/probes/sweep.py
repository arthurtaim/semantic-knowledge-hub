"""Parent: runs sweep_child for every shape × consumer in one tree, in parallel, killing a series whose child produces
no line within TIMEOUT seconds. usage: sweep.py TREE_BACKEND OUT.jsonl TIMEOUT REPEATS PARALLEL SIZE..."""
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from shapes import SHAPES  # noqa: E402

backend, out, timeout, repeats, par = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3]), sys.argv[4], int(sys.argv[5])
sizes = sys.argv[6:]
PY = os.environ.get("SKH_PY", sys.executable)  # the interpreter of the shared venv
lock = threading.Lock()
only = os.environ.get("ONLY_SHAPES")
jobs = [(s, c) for s in SHAPES for c in ("m13", "m12", "m10") if not only or s in only.split(",")]


def one(job):
    shape, consumer = job
    env = dict(os.environ, PYTHONPATH=".")
    p = subprocess.Popen([PY, str(HERE / "sweep_child.py"), shape, consumer, repeats, *sizes], cwd=backend, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    lines: list[str] = []

    def reader():
        for line in p.stdout:
            lines.append(line)

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    seen, last = 0, time.monotonic()
    while p.poll() is None:
        time.sleep(0.2)
        if len(lines) > seen:
            seen, last = len(lines), time.monotonic()
        elif time.monotonic() - last > timeout:
            p.kill()
            lines.append(json.dumps({"shape": shape, "consumer": consumer, "timeout_after_s": timeout,
                                     "n": int(sizes[seen]) if seen < len(sizes) else None}) + "\n")
            break
    th.join(2)
    err = p.stderr.read() if p.poll() is not None and p.returncode not in (0, -9) else ""
    if err:
        lines.append(json.dumps({"shape": shape, "consumer": consumer, "error": err[-300:]}) + "\n")
    with lock, out.open("a") as f:
        f.writelines(lines)


with ThreadPoolExecutor(par) as ex:
    list(ex.map(one, jobs))
