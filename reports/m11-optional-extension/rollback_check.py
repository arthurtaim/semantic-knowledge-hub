"""M11-A4 compatibility and rollback check on DISPOSABLE copies (never the live demo). Synthetic data only.

    python reports/m11-optional-extension/rollback_check.py <m11a-checkout> <pre-m11-checkout> <work-dir>

`<m11a-checkout>`: the M11-A application (`main` fc0a710: Tracker Sync inside the core, historical v5);
`<pre-m11-checkout>`: the application before M11 (1780a5c). Each revision runs in its own process with its own
PYTHONPATH, through `create_app` and the HTTP API. Scenarios (docs/ADR_M11_OPTIONAL_TRACKER_EXTENSION.md §3):
- L: a v5 file made by M11-A (a connection, a binding, one exported task) → this revision core-only (no package
  importable): opens it untouched → this revision with the module enabled: adopts v5 without DDL and keeps syncing →
  M11-A opens it again → pre-M11 refuses it, `downgrade-tracker`, pre-M11 opens it;
- N: a fresh file of this revision with the module enabled → M11-A refuses it until `mark-legacy-v5`, then opens it;
- C: a fresh core-only file of this revision → pre-M11 opens it; M11-A opens and upgrades it to v5.
One JSON line per step; exits non-zero on the first failed expectation."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve()
CURRENT = HERE.parents[2] / "backend"
PYTHON = HERE.parents[2] / ".venv" / "bin" / "python"

APP = """
import json, os, sys, warnings, sqlite3, hashlib
warnings.filterwarnings("ignore")
from pathlib import Path
CORE_ONLY = os.environ.get("CORE_ONLY") == "1"
if CORE_ONLY:  # the module package is unavailable here, as in a core-only installation
    sys.meta_path[:] = [f for f in sys.meta_path if "skh_tracker_sync" not in getattr(f, "__module__", "")]
    import importlib.util
    assert importlib.util.find_spec("skh_tracker_sync") is None
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
root = Path(os.environ["CHECK_DIR"])
db_file = root / os.environ["DB_NAME"]
def client(**extra):
    settings = Settings(_env_file=None, app_env="test", project_root=root, local_knowledge_dir=root / "knowledge",
                        fixtures_dir=Path(os.environ["FIXTURES"]), seed_fixtures=True,
                        search_index_path=root / "search.sqlite3", app_state_path=root / "app.sqlite3",
                        publication_state_path=root / "pub.sqlite3", work_state_path=db_file,
                        ai_provider="mock", confluence_connector="disabled", repository_refresh_seconds=0.0,
                        tracker_fake_state_dir=root / ("fakes-" + os.environ["DB_NAME"]), **extra)
    c = TestClient(create_app(settings), base_url="http://localhost", headers={"X-SKH-Client": "check"})
    c.__enter__()
    return c
def q(sql):
    conn = sqlite3.connect(db_file)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()
def version():
    return q("PRAGMA user_version")[0][0]
def tables():
    return sorted(r[0] for r in q("SELECT name FROM sqlite_master WHERE type = 'table'"))
def digest(names):
    h = hashlib.sha256()
    for t in names:
        h.update(repr(q(f"SELECT * FROM {t} ORDER BY 1")).encode())
    return h.hexdigest()[:16]
WORK = ("work_projects", "work_tasks", "work_dependencies", "work_task_links")
SYNC = ("tracker_connections", "tracker_project_bindings", "tracker_task_links", "tracker_mapping_profiles")
def bind_and_export(c, key, task_id):
    cid = c.post("/api/tracker/connections", json={"adapter_id": "fake_a"}).json()["id"]
    space = c.get(f"/api/tracker/connections/{cid}/discovery").json()["spaces"][0]
    bid = c.post("/api/tracker/bindings", json={"connection_id": cid, "project_id": key, "remote_space_id": space["id"],
                                                 "create_unit_type_id": "Task"}).json()["id"]
    pid = c.post(f"/api/tracker/bindings/{bid}/profiles", json={"unit_type_id": "Task", "template": True}).json()["id"]
    assert c.post(f"/api/tracker/profiles/{pid}/approve").status_code == 200
    preview = c.post(f"/api/tracker/bindings/{bid}/initial-sync/preview", json={}).json()
    applied = c.post(f"/api/tracker/bindings/{bid}/initial-sync/apply", json={
        "preview_id": preview["preview_id"], "fingerprint": preview["fingerprint"], "create_remote": [task_id]})
    assert applied.status_code == 200, applied.text
    report = c.post(f"/api/tracker/connections/{cid}/sync").json()
    return cid, report
def try_start(**extra):
    try:
        c = client(**extra)
        return "started", c
    except Exception as exc:
        return type(exc).__name__ + ": " + str(exc)[:200], None
"""


def run(backend: Path, code: str, env: dict[str, str]) -> dict[str, object]:
    full = {**os.environ, **env, "PYTHONPATH": str(backend)}
    result = subprocess.run(  # noqa: S603 - fixed interpreter, inline script
        [str(PYTHON), "-c", textwrap.dedent(APP + code)],
        cwd=backend,
        env=full,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        print(result.stderr[-3000:], file=sys.stderr)
        raise SystemExit(f"step failed in {backend}")
    data: dict[str, object] = json.loads(result.stdout.strip().splitlines()[-1])
    print(json.dumps(data, ensure_ascii=False))
    return data


def tool(db: Path, *args: str) -> tuple[int, str]:
    result = subprocess.run(  # noqa: S603
        [str(PYTHON), "-m", "app.tools.work_db", "--db", str(db), *args],
        cwd=CURRENT,
        env={**os.environ, "PYTHONPATH": str(CURRENT)},
        capture_output=True,
        text=True,
        check=False,
    )
    out = result.stdout.strip()[-400:]
    print(json.dumps({"tool": args[0], "exit": result.returncode, "output": out}, ensure_ascii=False))
    return result.returncode, out


def main() -> int:
    m11a, pre, workdir = (
        Path(sys.argv[1]).resolve() / "backend",
        Path(sys.argv[2]).resolve() / "backend",
        Path(sys.argv[3]).resolve(),
    )
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    base = {"CHECK_DIR": str(workdir), "FIXTURES": str(CURRENT.parent / "fixtures" / "knowledge")}

    # --- L: a legacy v5 file made by the M11-A application ----------------------------------------------------------
    legacy = {**base, "DB_NAME": "legacy.sqlite3"}
    l1 = run(m11a, """
c = client(tracker_sync="fake", tracker_sync_interval_seconds=0)
assert c.post("/api/projects", json={"key": "LEG", "title": "Файл M11-A (синтетика)"}).status_code == 201
task = c.post("/api/projects/LEG/tasks", json={"title": "Экспортирована из M11-A"}).json()
cid, report = bind_and_export(c, "LEG", task["id"])
print(json.dumps({"step": "L1 M11-A makes a v5 file", "schema": version(), "sync": digest(SYNC), "work": digest(WORK),
                  "links": q("SELECT COUNT(*) FROM tracker_task_links")[0][0], "task": task["id"], "report": report}))
""", legacy)
    assert l1["schema"] == 5 and l1["links"] == 1
    l2 = run(CURRENT, """
c = client()
tasks = c.get("/api/projects/LEG/tasks").json()["items"]
made = c.post("/api/projects/LEG/tasks", json={"title": "Создана ядром без модуля"}).status_code
ext = c.get("/api/extensions").json()["items"]
print(json.dumps({"step": "L2 this revision, core only, opens the v5 file", "schema": version(), "sync": digest(SYNC),
                  "tasks": len(tasks), "create": made, "tracker_api": c.get("/api/tracker/status").status_code,
                  "extensions": [(e["id"], e["state"]) for e in ext],
                  "module_history": "work_extension_schema" in tables()}))
""", {**legacy, "CORE_ONLY": "1"})
    assert l2["schema"] == 5 and l2["sync"] == l1["sync"] and l2["create"] == 201 and l2["tracker_api"] == 404
    assert l2["extensions"] == [["tracker_sync", "not_installed"]] and l2["module_history"] is False
    l3 = run(CURRENT, f"""
c = client(tracker_sync="fake", tracker_sync_interval_seconds=0)
backups = [b.name for b in c.app.state.container.work.db.backups]
origin = q("SELECT origin FROM work_extension_schema WHERE component = 'tracker_sync'")
status = c.get("/api/tracker/status").json()
cid = status["connections"][0]["id"]
task = c.get("/api/tasks/{l1['task']}").json()
assert c.patch("/api/tasks/{l1['task']}", json={{"expected_version": task["version"], "title": "Правка после перехода"}}).status_code == 200
report = c.post(f"/api/tracker/connections/{{cid}}/sync").json()
print(json.dumps({{"step": "L3 this revision, module enabled: adopts v5 and keeps syncing", "schema": version(),
                  "origin": origin, "backups": backups, "sync_before_tick": None, "connections": len(status["connections"]),
                  "report": report, "badges": c.get("/api/tasks/{l1['task']}/tracker").json()[0]["sync_state"]}}))
""", legacy)
    assert l3["schema"] == 5 and l3["origin"] == [["legacy_core_v5"]] and l3["backups"] == []
    assert l3["connections"] == 1 and l3["badges"] == "linked"
    l4 = run(m11a, """
outcome, c = try_start(tracker_sync="fake", tracker_sync_interval_seconds=0)
status = c.get("/api/tracker/status").json() if c else {}
print(json.dumps({"step": "L4 M11-A opens the adopted file again", "outcome": outcome, "schema": version(),
                  "connections": len(status.get("connections", [])), "tasks": len(c.get("/api/projects/LEG/tasks").json()["items"]) if c else 0}))
""", legacy)
    assert l4["outcome"] == "started" and l4["schema"] == 5 and l4["connections"] == 1
    l5 = run(pre, """
outcome, _ = try_start()
print(json.dumps({"step": "L5 pre-M11 on the v5 file WITHOUT downgrade", "outcome": outcome}))
""", legacy)
    assert "newer" in str(l5["outcome"])
    code, out = tool(workdir / "legacy.sqlite3", "downgrade-tracker", "--yes")
    assert code == 0 and "v4" in out
    l6 = run(pre, """
before = digest(WORK)
outcome, c = try_start()
tasks = c.get("/api/projects/LEG/tasks").json()["items"] if c else []
leftovers = [t for t in tables() if t.startswith(("tracker_", "work_sync_", "work_extension_"))]
print(json.dumps({"step": "L6 pre-M11 on the downgraded file", "outcome": outcome, "schema": version(),
                  "work_before_start": before, "tasks": len(tasks), "leftovers": leftovers}))
""", legacy)
    assert l6["outcome"] == "started" and l6["schema"] == 4 and l6["leftovers"] == [] and l6["tasks"] == 2  # L1 + L2

    # --- N: a fresh file whose Tracker Sync tables the module created ------------------------------------------------
    fresh = {**base, "DB_NAME": "module.sqlite3"}
    n1 = run(CURRENT, """
c = client(tracker_sync="fake", tracker_sync_interval_seconds=0)
assert c.post("/api/projects", json={"key": "NEW", "title": "Новый файл с модулем"}).status_code == 201
task = c.post("/api/projects/NEW/tasks", json={"title": "Экспортирована модулем"}).json()
cid, report = bind_and_export(c, "NEW", task["id"])
print(json.dumps({"step": "N1 this revision makes a file with the module", "schema": version(), "sync": digest(SYNC),
                  "history": q("SELECT component, version, origin FROM work_extension_schema"), "report": report,
                  "core_records": [r[0] for r in q("SELECT version FROM work_schema_migrations ORDER BY version")]}))
""", fresh)
    assert n1["schema"] == 4 and n1["history"] == [["tracker_sync", 1, "applied"]] and n1["core_records"] == [1, 2, 3, 4]
    n2 = run(m11a, """
outcome, _ = try_start(tracker_sync="fake", tracker_sync_interval_seconds=0)
print(json.dumps({"step": "N2 M11-A on that file WITHOUT mark-legacy-v5", "outcome": outcome, "schema": version()}))
""", fresh)
    assert n2["outcome"] != "started" and "already exists" in str(n2["outcome"]) and n2["schema"] == 4
    code, out = tool(workdir / "module.sqlite3", "mark-legacy-v5", "--yes")
    assert code == 0
    n3 = run(m11a, """
outcome, c = try_start(tracker_sync="fake", tracker_sync_interval_seconds=0)
status = c.get("/api/tracker/status").json() if c else {}
print(json.dumps({"step": "N3 M11-A on the marked file", "outcome": outcome, "schema": version(), "sync": digest(SYNC),
                  "connections": len(status.get("connections", []))}))
""", fresh)
    assert n3["outcome"] == "started" and n3["schema"] == 5 and n3["connections"] == 1 and n3["sync"] == n1["sync"]

    # --- C: a fresh core-only file --------------------------------------------------------------------------------------
    core = {**base, "DB_NAME": "core.sqlite3"}
    c1 = run(CURRENT, """
c = client()
assert c.post("/api/projects", json={"key": "CORE", "title": "Только ядро"}).status_code == 201
assert c.post("/api/projects/CORE/tasks", json={"title": "Задача ядра"}).status_code == 201
print(json.dumps({"step": "C1 this revision core only", "schema": version(),
                  "module_tables": [t for t in tables() if t.startswith(("tracker_", "work_sync_", "work_extension_"))]}))
""", {**core, "CORE_ONLY": "1"})
    assert c1["schema"] == 4 and c1["module_tables"] == []
    c2 = run(pre, """
outcome, c = try_start()
print(json.dumps({"step": "C2 pre-M11 on the core-only file", "outcome": outcome, "schema": version(),
                  "tasks": len(c.get("/api/projects/CORE/tasks").json()["items"]) if c else 0}))
""", core)
    assert c2["outcome"] == "started" and c2["schema"] == 4 and c2["tasks"] == 1
    c3 = run(m11a, """
outcome, c = try_start()
print(json.dumps({"step": "C3 M11-A on the core-only file", "outcome": outcome, "schema": version(),
                  "tasks": len(c.get("/api/projects/CORE/tasks").json()["items"]) if c else 0}))
""", core)
    assert c3["outcome"] == "started" and c3["schema"] == 5 and c3["tasks"] == 1
    print(json.dumps({"result": "PASS"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
