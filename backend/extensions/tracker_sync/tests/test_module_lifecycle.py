"""Tracker Sync as an optional module across application restarts on ONE work.sqlite3 (docs/OPTIONAL_MODULES.md):
- enabled on a database that recorded the historical core v5 of M11-A: adopted without DDL, its connections, links
  and outbox keep working;
- enabled → installed but disabled → not installed (core only) → enabled again: nothing is dropped or re-applied,
  and task edits made while the module was off are sent once it is on again.
Both synthetic trackers (A: CAS + change feed; B: workflow actions, scan only)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.extensions.registry import discover, not_installed
from app.main import create_app
from app.tools import work_db
from tests.conftest import CLIENT_HEADERS

FAKE = {"tracker_sync": "fake", "tracker_sync_interval_seconds": 0}


def _start(settings: Settings, *, installed: bool = True) -> TestClient:
    app = create_app(settings, extensions=discover() if installed else not_installed())
    client = TestClient(app, base_url="http://localhost", headers=CLIENT_HEADERS)
    client.__enter__()
    return client


def _stop(client: TestClient) -> None:
    client.__exit__(None, None, None)


def _bind_and_export(client: TestClient, project: str, adapter: str, task_id: str) -> str:
    cid = client.post("/api/tracker/connections", json={"adapter_id": adapter}).json()["id"]
    space = client.get(f"/api/tracker/connections/{cid}/discovery").json()["spaces"][0]
    unit = space["unit_types"][0]["id"]
    bid = client.post(
        "/api/tracker/bindings",
        json={
            "connection_id": cid,
            "project_id": project,
            "remote_space_id": space["id"],
            "create_unit_type_id": unit,
        },
    ).json()["id"]
    profile = client.post(
        f"/api/tracker/bindings/{bid}/profiles", json={"unit_type_id": unit, "template": True}
    ).json()
    assert client.post(f"/api/tracker/profiles/{profile['id']}/approve").status_code == 200
    preview = client.post(f"/api/tracker/bindings/{bid}/initial-sync/preview", json={}).json()
    applied = client.post(
        f"/api/tracker/bindings/{bid}/initial-sync/apply",
        json={
            "preview_id": preview["preview_id"],
            "fingerprint": preview["fingerprint"],
            "create_remote": [task_id],
        },
    )
    assert applied.status_code == 200, applied.text
    assert client.post(f"/api/tracker/connections/{cid}/sync").status_code == 200
    return cid


def _remote_title(client: TestClient, task_id: str) -> str:
    """The title the synthetic tracker holds for the task (its own state, read through the module's registry)."""
    runtime = client.app.state.container.extensions.runtime("tracker_sync")  # type: ignore[attr-defined]
    with client.app.state.container.work.db.read() as conn:  # type: ignore[attr-defined]
        link = conn.execute(
            "SELECT connection_id, remote_task_id FROM tracker_task_links WHERE task_id = ?", (task_id,)
        ).fetchone()
        connection = conn.execute(
            "SELECT * FROM tracker_connections WHERE id = ?", (link["connection_id"],)
        ).fetchone()
    fake = runtime.registry.get(connection)
    fields: dict[str, Any] = fake.state["tasks"][link["remote_task_id"]]["fields"]
    return str(fields.get("summary") or fields.get("name"))


def _edit(client: TestClient, task_id: str, title: str) -> None:
    task = client.get(f"/api/tasks/{task_id}").json()
    assert (
        client.patch(
            f"/api/tasks/{task_id}", json={"expected_version": task["version"], "title": title}
        ).status_code
        == 200
    )


def _sync_rows(path: Path) -> tuple[int, int, int]:
    conn = sqlite3.connect(path)
    try:
        return tuple(  # type: ignore[return-value]
            conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: S608 - fixed names
            for t in ("tracker_connections", "tracker_task_links", "tracker_sync_events")
        )
    finally:
        conn.close()


@pytest.mark.parametrize("adapter", ["fake_a", "fake_b"])
def test_disable_uninstall_and_re_enable_keep_the_sync_state_and_send_what_changed_meanwhile(
    settings_factory: Callable[..., Settings], adapter: str
) -> None:
    enabled = settings_factory(**FAKE)
    path = enabled.work_state_file
    client = _start(enabled)
    project = client.post("/api/projects", json={"key": "LIFE", "title": "Жизненный цикл модуля"}).json()
    task_id = client.post(f"/api/projects/{project['key']}/tasks", json={"title": "Первая версия"}).json()[
        "id"
    ]
    _bind_and_export(client, project["id"], adapter, task_id)
    assert _remote_title(client, task_id) == "Первая версия"
    _stop(client)
    kept = _sync_rows(path)

    client = _start(settings_factory())  # installed, TRACKER_SYNC=disabled
    _edit(client, task_id, "Правка при выключенном модуле")
    assert client.get(f"/api/tasks/{task_id}/tracker").json() == []  # nothing of the sync runs
    _stop(client)
    assert _sync_rows(path)[:2] == kept[:2]

    client = _start(settings_factory(), installed=False)  # the package removed: core only
    _edit(client, task_id, "Правка без модуля")
    assert client.get("/api/tracker/status").status_code == 404
    _stop(client)
    assert _sync_rows(path)[:2] == kept[:2]  # no DROP, no write by the core

    client = _start(enabled)  # installed and enabled again
    container = client.app.state.container  # type: ignore[attr-defined]
    assert container.work.db.backups == []  # nothing to migrate or apply again
    cid = client.get("/api/tracker/status").json()["connections"][0]["id"]
    assert client.post(f"/api/tracker/connections/{cid}/sync").status_code == 200
    assert _remote_title(client, task_id) == "Правка без модуля"  # the drift made while off went out
    _stop(client)


def test_an_enabled_module_adopts_a_legacy_v5_database_and_keeps_syncing_it(
    settings_factory: Callable[..., Settings], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    enabled = settings_factory(**FAKE)
    path = enabled.work_state_file
    client = _start(enabled)
    project = client.post("/api/projects", json={"key": "OLDV5", "title": "База M11-A"}).json()
    task_id = client.post(f"/api/projects/{project['key']}/tasks", json={"title": "Из M11-A"}).json()["id"]
    _bind_and_export(client, project["id"], "fake_a", task_id)
    _stop(client)
    # turn the file into exactly what the M11-A application leaves: core v5 recorded, no module history table
    assert work_db.main(["--db", str(path), "mark-legacy-v5", "--yes"]) == 0
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE work_extension_schema")
    conn.commit()
    conn.close()
    capsys.readouterr()
    kept = _sync_rows(path)

    client = _start(enabled)
    container = client.app.state.container  # type: ignore[attr-defined]
    assert container.work.db.backups == []  # adopted: no DDL, so no backup was needed
    with container.work.db.read() as conn:
        origin = conn.execute(
            "SELECT origin FROM work_extension_schema WHERE component = 'tracker_sync'"
        ).fetchone()[0]
        assert origin == "legacy_core_v5" and conn.execute("PRAGMA user_version").fetchone()[0] == 5
    assert _sync_rows(path)[:2] == kept[:2]
    _edit(client, task_id, "После перехода на модуль")
    cid = client.get("/api/tracker/status").json()["connections"][0]["id"]
    assert client.post(f"/api/tracker/connections/{cid}/sync").status_code == 200
    assert _remote_title(client, task_id) == "После перехода на модуль"
    _stop(client)


def test_def1_tables_dropped_by_an_older_rollback_tool_refuse_the_start_until_forget_module(
    settings_factory: Callable[..., Settings], capsys: pytest.CaptureFixture[str]
) -> None:
    """The M11-A `downgrade-tracker` drops the tables and the v5 record but knows nothing of `work_extension_schema`."""
    from app.work.db import WorkSchemaError

    enabled = settings_factory(**FAKE)
    path = enabled.work_state_file
    client = _start(enabled)
    project = client.post("/api/projects", json={"key": "DROP", "title": "Откат старым инструментом"}).json()
    task_id = client.post(f"/api/projects/{project['key']}/tasks", json={"title": "Задача"}).json()["id"]
    _bind_and_export(client, project["id"], "fake_a", task_id)
    _stop(client)
    conn = sqlite3.connect(path)  # exactly what the M11-A tool does: tables and core v5 record gone
    for table in ("tracker_sync_events", "tracker_worker_leases", "tracker_ignored_remote", "tracker_previews",
                  "tracker_remote_snapshots", "tracker_conflicts", "tracker_checkpoints", "tracker_inbox",
                  "work_sync_outbox", "tracker_task_links", "tracker_mapping_profiles", "tracker_project_bindings",
                  "tracker_connections"):  # fmt: skip
        conn.execute(f"DROP TABLE {table}")
    conn.commit()
    conn.close()

    assert work_db.main(["--db", str(path), "verify"]) == 1  # the tool sees the broken module schema
    assert "нет таблиц" in capsys.readouterr().out
    with pytest.raises(WorkSchemaError, match="forget-module tracker_sync"):
        _start(enabled)  # fail closed at start — never 500s on every task write later
    client = _start(settings_factory())  # disabled (B): the core works on this file
    assert (
        client.post(f"/api/projects/{project['key']}/tasks", json={"title": "Ядро работает"}).status_code
        == 201
    )
    _stop(client)
    assert work_db.main(["--db", str(path), "forget-module", "tracker_sync"]) == 2  # needs --yes
    assert work_db.main(["--db", str(path), "forget-module", "tracker_sync", "--yes"]) == 0
    client = _start(enabled)  # the module's schema is created anew
    assert (
        client.post(f"/api/projects/{project['key']}/tasks", json={"title": "Снова с модулем"}).status_code
        == 201
    )
    assert client.get("/api/tracker/status").json()["connections"] == []
    _stop(client)


def test_forget_module_refuses_while_its_tables_exist(settings_factory: Callable[..., Settings]) -> None:
    enabled = settings_factory(**FAKE)
    _stop(_start(enabled))
    assert work_db.main(["--db", str(enabled.work_state_file), "forget-module", "tracker_sync", "--yes"]) == 1
