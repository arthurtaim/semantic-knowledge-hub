"""Apply each mutant to the disposable worktree, run its tests, record killed/survived, revert. Never touches the audit tree."""
import json, subprocess, sys, time, os, pathlib
sys.path.insert(0, os.path.dirname(__file__))
from mutants import M
if os.environ.get('BATCH')=='2':
    from mutants2 import M2 as M
S = pathlib.Path(__file__).resolve().parent.parent
MUT = S / "mut"
assert "scratchpad" in str(MUT) and (MUT / ".git").is_file()
OUT = S / "mutants"
only = set(sys.argv[1:])
results = []
def root_for(m): return MUT / ("frontend" if m.get("kind") == "ui" else "backend")
# precheck
bad = []
for m in M:
    text = (root_for(m) / m["file"]).read_text(encoding="utf-8")
    n = text.count(m["old"])
    if n != 1: bad.append((m["id"], n))
    for (ef, eo, en) in m.get("extra", []):
        if (root_for(m) / ef).read_text(encoding="utf-8").count(eo) != 1: bad.append((m["id"]+":extra", ef))
if bad:
    print("PRECHECK FAILED", bad); sys.exit(2)
if os.environ.get("PRECHECK_ONLY"): print("precheck ok", len(M)); sys.exit(0)
for m in M:
    if only and m["id"] not in only: continue
    root = root_for(m); f = root / m["file"]
    orig = f.read_text(encoding="utf-8")
    mutated = orig.replace(m["old"], m["new"], 1)
    for (ef, eo, en) in m.get("extra", []):
        assert ef == m["file"], "extra edits must be in the same file"
        mutated = mutated.replace(eo, en, 1)
    f.write_text(mutated, encoding="utf-8")
    diff = subprocess.run(["git", "-C", str(MUT), "diff"], capture_output=True, text=True).stdout
    (OUT / f"{m['id']}.diff").write_text(diff, encoding="utf-8")
    t0 = time.time()
    if m.get("kind") == "ui":
        cmd = ["npx", "vitest", "run", *m["tests"]]
        env = {**os.environ, "CI": "1"}
    else:
        cmd = ["../.venv/bin/python", "-m", "pytest", "-p", "no:cacheprovider", "-o", "addopts=", "-q", "-x", "--no-header", "-rf", *m["tests"]]
        env = {**os.environ, "PYTHONPATH": ".", "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        r = subprocess.run(cmd, cwd=root, capture_output=True, text=True, env=env, timeout=900)
        out = r.stdout + r.stderr; code = r.returncode
    except subprocess.TimeoutExpired as e:
        out = f"TIMEOUT {e}"; code = -9
    finally:
        f.write_text(orig, encoding="utf-8")
    (OUT / f"{m['id']}.log").write_text(out, encoding="utf-8")
    killed_by = [l for l in out.splitlines() if l.startswith("FAILED") or l.startswith("ERROR") or " FAIL " in l or l.strip().startswith("×") or "✗" in l]
    status = "SURVIVED" if code == 0 else ("TIMEOUT" if code == -9 else "KILLED")
    tail = [l for l in out.splitlines() if l.strip()][-1:] 
    rec = dict(id=m["id"], area=m["area"], status=status, rc=code, secs=round(time.time()-t0,1), first_fail=killed_by[:3], tail=tail)
    results.append(rec); print(json.dumps(rec, ensure_ascii=False), flush=True)
clean = subprocess.run(["git", "-C", str(MUT), "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True).stdout
print("worktree clean after run:", clean.strip() == "", clean)
(OUT / (("results2.json" if os.environ.get("BATCH")=="2" else "results.json") if not only else "results_partial.json")).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
