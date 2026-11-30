"""M11-A migration / rollback check on a DISPOSABLE copy (never the live demo). Synthetic data only.

    python reports/m11-tracker-sync/rollback_check.py <previous-revision-checkout> <work-dir>

The previous application revision (a checkout of the pre-M11 `main`, e.g. a git worktree) and this revision run in
separate processes with their own `PYTHONPATH`, both through `create_app` and the HTTP API:

1. previous revision: a fresh work database (v4) with the demo seed, a project and tasks;
2. this revision, TRACKER_SYNC=fake: the upgrade to v5 (backup first), a synthetic tracker connection, a binding,
   the first synchronisation of one selected task, a sync tick, a further edit → outbox / links / inbox / events;
3. `python -m app.tools.work_db downgrade-tracker --yes` (this revision): back to v4, work rows unchanged;
4. previous revision again: refuses the v5 file BEFORE the downgrade (copy kept), starts on the downgraded file,
   reads every task and creates a new one.
Prints one JSON line per step; exits non-zero on the first failed expectation."""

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


def run(backend: Path, code: str, env: dict[str, str]) -> dict[str, object]:
    full = {**os.environ, **env, "PYTHONPATH": str(backend)}
    result = subprocess.run(  # noqa: S603 - fixed interpreter, code from this file
        [str(PYTHON), "-c", textwrap.dedent(code)],
        cwd=backend,
        env=full,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        print(result.stderr[-3000:], file=sys.stderr)
        raise SystemExit(f"step failed in {backend}")
    line = result.stdout.strip().splitlines()[-1]
    data: dict[str, object] = json.loads(line)
    return data


APP = """
import json, os, warnings
warnings.filterwarnings("ignore")
from pathlib import Path
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
root = Path(os.environ["CHECK_DIR"])
def client(**extra):
    settings = Settings(_env_file=None, app_env="test", project_root=root, local_knowledge_dir=root / "knowledge",
                        fixtures_dir=Path(os.environ["FIXTURES"]), seed_fixtures=True,
                        search_index_path=root / "search.sqlite3", app_state_path=root / "app.sqlite3",
                        publication_state_path=root / "pub.sqlite3", work_state_path=root / "work.sqlite3",
                        ai_provider="mock", confluence_connector="disabled", repository_refresh_seconds=0.0, **extra)
    app = create_app(settings)
    c = TestClient(app, base_url="http://localhost", headers={"X-SKH-Client": "check"})
    c.__enter__()
    return c
def rows(table):
    import sqlite3
    conn = sqlite3.connect(root / "work.sqlite3")
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()
def digest():
    import hashlib, sqlite3
    conn = sqlite3.connect(root / "work.sqlite3")
    try:
        h = hashlib.sha256()
        for table in ("work_projects", "work_tasks", "work_dependencies", "work_task_links", "work_audit_events"):
            for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1"):
                h.update(repr(row).encode())
        return h.hexdigest()[:16]
    finally:
        conn.close()
"""


def main() -> int:
    previous, workdir = (
        Path(sys.argv[1]).resolve() / "backend",
        Path(sys.argv[2]).resolve(),
    )
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    env = {
        "CHECK_DIR": str(workdir),
        "FIXTURES": str(CURRENT.parent / "fixtures" / "knowledge"),
    }

    step1 = run(
        previous,
        APP
        + """
c = client()
from app.work.db import schema_version
assert c.post("/api/projects", json={"key": "RBK", "title": "Проверка отката (синтетика)"}).status_code == 201
for title in ("Первая задача", "Вторая задача"):
    assert c.post("/api/projects/RBK/tasks", json={"title": title}).status_code == 201
print(json.dumps({"step": "1 previous revision: fresh v4", "schema": schema_version(root / "work.sqlite3"),
                  "tasks": rows("work_tasks"), "digest": digest()}))
""",
        env,
    )
    print(json.dumps(step1, ensure_ascii=False))
    assert step1["schema"] == 4

    step2 = run(
        CURRENT,
        APP
        + """
c = client(tracker_sync="fake", tracker_sync_interval_seconds=0, tracker_fake_state_dir=root / "fakes")
from app.work.db import schema_version, verify_database
backups = sorted(p.name for p in root.glob("work.sqlite3.pre-v5-*.bak"))
backup_ok = verify_database(root / backups[0]) == [] and schema_version(root / backups[0]) == 4
cid = c.post("/api/tracker/connections", json={"adapter_id": "fake_a"}).json()["id"]
space = c.get(f"/api/tracker/connections/{cid}/discovery").json()["spaces"][0]
bid = c.post("/api/tracker/bindings", json={"connection_id": cid, "project_id": "RBK", "remote_space_id": space["id"],
                                             "create_unit_type_id": "Task"}).json()["id"]
pid = c.post(f"/api/tracker/bindings/{bid}/profiles", json={"unit_type_id": "Task", "template": True}).json()["id"]
assert c.post(f"/api/tracker/profiles/{pid}/approve").status_code == 200
first = c.get("/api/projects/RBK/tasks").json()["items"][0]
preview = c.post(f"/api/tracker/bindings/{bid}/initial-sync/preview", json={}).json()
applied = c.post(f"/api/tracker/bindings/{bid}/initial-sync/apply", json={
    "preview_id": preview["preview_id"], "fingerprint": preview["fingerprint"], "create_remote": [first["id"]]})
assert applied.status_code == 200, applied.text
report = c.post(f"/api/tracker/connections/{cid}/sync").json()
created = c.post("/api/projects/RBK/tasks", json={"title": "Создана при включённой синхронизации"}).json()
counts = {t: rows(t) for t in ("work_sync_outbox", "tracker_task_links", "tracker_inbox", "tracker_sync_events",
                                 "tracker_conflicts")}
print(json.dumps({"step": "2 M11 revision: v4 → v5 with fake sync", "schema": schema_version(root / "work.sqlite3"),
                  "backup": backups, "backup_v4_and_valid": backup_ok, "sync_report": report, "counts": counts,
                  "verify": verify_database(root / "work.sqlite3"), "tasks": rows("work_tasks"), "digest": digest(),
                  "new_task": created["key"]}))
""",
        env,
    )
    print(json.dumps(step2, ensure_ascii=False))
    assert (
        step2["schema"] == 5 and step2["backup_v4_and_valid"] and step2["verify"] == []
    )
    counts = step2["counts"]
    assert (
        isinstance(counts, dict)
        and counts["tracker_task_links"] >= 1
        and counts["work_sync_outbox"] >= 2
    )

    shutil.copyfile(workdir / "work.sqlite3", workdir / "work-v5-copy.sqlite3")
    step3 = run(
        previous,
        APP.replace('"work.sqlite3"', '"work-v5-copy.sqlite3"').replace(
            'work_state_path=root / "work.sqlite3"',
            'work_state_path=root / "work-v5-copy.sqlite3"',
        )
        + """
try:
    client()
    outcome = "started"
except Exception as exc:
    outcome = type(exc).__name__ + ": " + str(exc)[:160]
print(json.dumps({"step": "3 previous revision on the v5 file WITHOUT downgrade", "outcome": outcome}))
""",
        env,
    )
    print(json.dumps(step3, ensure_ascii=False))
    assert "newer" in str(step3["outcome"])

    tool = subprocess.run(  # noqa: S603
        [
            str(PYTHON),
            "-m",
            "app.tools.work_db",
            "--db",
            str(workdir / "work.sqlite3"),
            "downgrade-tracker",
            "--yes",
        ],
        cwd=CURRENT,
        env={**os.environ, "PYTHONPATH": str(CURRENT)},
        capture_output=True,
        text=True,
        check=False,
    )
    print(
        json.dumps(
            {
                "step": "4 downgrade-tracker",
                "exit": tool.returncode,
                "output": tool.stdout.strip()[-300:],
            },
            ensure_ascii=False,
        )
    )
    assert tool.returncode == 0

    step5 = run(
        previous,
        APP
        + """
from app.work.db import schema_version, verify_database
before = digest()
c = client()
tasks = c.get("/api/projects/RBK/tasks").json()["items"]
made = c.post("/api/projects/RBK/tasks", json={"title": "Создана после отката"})
import sqlite3
conn = sqlite3.connect(root / "work.sqlite3")
leftovers = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'tracker_%' OR name LIKE 'work_sync_%'")]
conn.close()
print(json.dumps({"step": "5 previous revision on the downgraded file", "schema": schema_version(root / "work.sqlite3"),
                  "verify": verify_database(root / "work.sqlite3"), "digest_before_start": before,
                  "tasks_read": [t["key"] for t in tasks], "create_status": made.status_code, "m11_leftovers": leftovers}))
""",
        env,
    )
    print(json.dumps(step5, ensure_ascii=False))
    assert (
        step5["schema"] == 4 and step5["verify"] == [] and step5["create_status"] == 201
    )
    assert (
        step5["digest_before_start"] == step2["digest"]
    )  # every work row as it was under v5 (also the M11-era task)
    assert step2["new_task"] in step5["tasks_read"] and step5["m11_leftovers"] == []  # type: ignore[operator]
    print(json.dumps({"result": "PASS"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
