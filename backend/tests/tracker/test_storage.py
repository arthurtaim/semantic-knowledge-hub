"""M11 storage: migration v5 is purely additive on work.sqlite3 (backup first, M6/M7 data and behaviour untouched)
and the `downgrade-tracker` tool returns a copy to v4 so the previous application version opens it."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.domain.models import UserContext
from app.tools import work_db
from app.work import migrations
from app.work.db import WorkDatabase, schema_version, verify_database
from app.work.models import ProjectCreate, TaskCreate
from app.work.permissions import WorkAccessGate, WorkAccessMode, WorkPrincipal
from app.work.seed import seed_demo
from app.work.service import WorkService

OPERATOR = UserContext(user_id="local-demo-user", display_name="demo", is_demo=True)
P = WorkPrincipal(user=OPERATOR, request_id="test")
V4 = tuple(m for m in migrations.MIGRATIONS if m.version <= 4)
WORK_TABLES = ("work_projects", "work_tasks", "work_dependencies", "work_task_links", "work_audit_events")


def _dump(path: Path) -> dict[str, list[tuple[object, ...]]]:
    conn = sqlite3.connect(path)
    try:
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in WORK_TABLES}  # noqa: S608
    finally:
        conn.close()


def _v4_database(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:
        patch.setattr("app.work.db.MIGRATIONS", V4)
        patch.setattr("app.work.db.LATEST_VERSION", 4)
        patch.setattr("app.work.migrations.MIGRATIONS", V4)
        db = WorkDatabase(path)
        seed_demo(db, now=datetime(2026, 11, 30, tzinfo=UTC), timezone="Europe/Moscow")
        svc = WorkService(db, WorkAccessGate(WorkAccessMode.local_operator), operator=OPERATOR)
        project = svc.create_project(P, ProjectCreate(key="OLD", title="Проект до M11"))
        svc.create_task(P, project.id, TaskCreate(title="Задача до M11"))
        assert schema_version(path) == 4


def test_v5_adds_only_tracker_tables_and_keeps_work_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "work.sqlite3"
    _v4_database(path, monkeypatch)
    before = _dump(path)
    db = WorkDatabase(path)
    assert schema_version(path) == 5
    assert len(db.backups) == 1 and ".pre-v5-" in db.backups[0].name
    assert _dump(path) == before  # not a single M6/M7 row changed
    statements = next(m for m in migrations.MIGRATIONS if m.version == 5).statements
    assert not [
        s
        for s in statements
        if s.lstrip().upper().startswith(("ALTER", "DROP", "UPDATE", "DELETE", "INSERT"))
    ]
    with db.read() as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for name in migrations.TRACKER_TABLES:
            assert name in tables
            assert conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] == 0  # noqa: S608
    assert verify_database(path) == []


def test_sync_event_log_is_append_only(tmp_path: Path) -> None:
    db = WorkDatabase(tmp_path / "work.sqlite3")
    with db.write() as conn:
        conn.execute(
            "INSERT INTO tracker_sync_events (id, at, actor_id, connection_id, operation, outcome) "
            "VALUES ('e1', 'now', 'a', 'c', 'op', 'ok')"
        )
    with pytest.raises(sqlite3.IntegrityError, match="append-only"), db.write() as conn:
        conn.execute("UPDATE tracker_sync_events SET outcome = 'x'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"), db.write() as conn:
        conn.execute("DELETE FROM tracker_sync_events")


def test_downgrade_tracker_returns_a_copy_to_v4_that_the_previous_version_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "work.sqlite3"
    _v4_database(path, monkeypatch)
    before = _dump(path)
    WorkDatabase(path)
    assert work_db.main(["--db", str(path), "downgrade-tracker"]) == 2  # needs --yes (backend stopped)
    assert work_db.main(["--db", str(path), "downgrade-tracker", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "backup" in out and "v4" in out
    assert schema_version(path) == 4
    assert _dump(path) == before
    with monkeypatch.context() as patch:  # the PREVIOUS application version (knows v1–v4 only)
        patch.setattr("app.work.db.MIGRATIONS", V4)
        patch.setattr("app.work.db.LATEST_VERSION", 4)
        patch.setattr("app.work.migrations.MIGRATIONS", V4)
        WorkDatabase(path)
        assert verify_database(path) == []
    conn = sqlite3.connect(path)
    leftovers = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'tracker_%' OR name LIKE 'work_sync_%'"
        )
    ]
    conn.close()
    assert leftovers == []
    WorkDatabase(path)  # and the M11 version upgrades it again
    assert schema_version(path) == 5
