"""Tracker Sync storage as an optional module (docs/OPTIONAL_MODULES.md, ADR M11-A4): its own schema history in
work.sqlite3 — created beside the core on a fresh database, ADOPTED without DDL on a database that recorded the
historical core v5 of M11-A — and the rollback tools (`downgrade-tracker` back to a pre-M11 application,
`mark-legacy-v5` back to the M11-A application). Work data is never touched."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from skh_tracker_sync.migrations import SCHEMA, TABLES

from app.domain.models import UserContext
from app.extensions.schema import EXTENSION_SCHEMA_TABLE, apply_extension_schema, installed_version
from app.tools import work_db
from app.work import migrations
from app.work.db import WorkDatabase, schema_version, verify_database
from app.work.models import ProjectCreate, TaskCreate
from app.work.permissions import WorkAccessGate, WorkAccessMode, WorkPrincipal
from app.work.seed import seed_demo
from app.work.service import WorkService

OPERATOR = UserContext(user_id="local-demo-user", display_name="demo", is_demo=True)
P = WorkPrincipal(user=OPERATOR, request_id="test")
WORK_TABLES = ("work_projects", "work_tasks", "work_dependencies", "work_task_links", "work_audit_events")
PUBLISHED_V5 = "3292e361331c630b74de34603b5f4cd0348fda373e5773a67487ba4e3524f126"  # main 4996ef6


def _dump(path: Path) -> dict[str, list[tuple[object, ...]]]:
    conn = sqlite3.connect(path)
    try:
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in WORK_TABLES}  # noqa: S608
    finally:
        conn.close()


def _leftovers(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE 'tracker_%' OR name LIKE 'work_sync_%' OR name = ?",
                (EXTENSION_SCHEMA_TABLE,),
            )
        ]
    finally:
        conn.close()


def _core_database(path: Path) -> WorkDatabase:
    db = WorkDatabase(path)
    seed_demo(db, now=datetime(2026, 11, 30, tzinfo=UTC), timezone="Europe/Moscow")
    svc = WorkService(db, WorkAccessGate(WorkAccessMode.local_operator), operator=OPERATOR)
    project = svc.create_project(P, ProjectCreate(key="OLD", title="Проект до модуля"))
    svc.create_task(P, project.id, TaskCreate(title="Задача до модуля"))
    assert schema_version(path) == 4
    return WorkDatabase(
        path
    )  # opened again, as by a later start (a file created by this start is not backed up)


def _legacy_v5_database(path: Path) -> None:
    """As the M11-A application (4996ef6) leaves a file: core v1–v4 + the published v5, its record, user_version 5."""
    _core_database(path)
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for statement in migrations.LEGACY_TRACKER_V5.statements:
            conn.execute(statement)
        conn.execute(
            "INSERT INTO work_schema_migrations (version, name, checksum, applied_at) VALUES (5, ?, ?, 't')",
            (migrations.LEGACY_TRACKER_V5.name, PUBLISHED_V5),
        )
        conn.execute("PRAGMA user_version = 5")
        conn.execute(
            "INSERT INTO tracker_connections (id, title, kind, adapter_id, created_by, created_at, updated_by, "
            "updated_at) VALUES ('c1', 'Тестовый трекер A', 'fake', 'fake_a', 'u', 't', 'u', 't')"
        )
        conn.execute("COMMIT")
    finally:
        conn.close()


def _as_application(
    monkeypatch: pytest.MonkeyPatch, applied: tuple[migrations.Migration, ...], path: Path
) -> None:
    """Opens the file as an EARLIER application would: it applies `applied` and knows nothing newer."""
    with monkeypatch.context() as patch:
        patch.setattr("app.work.db.MIGRATIONS", applied)
        patch.setattr("app.work.db.HISTORY", applied)
        patch.setattr("app.work.db.LATEST_VERSION", applied[-1].version)
        patch.setattr("app.work.db.MAX_KNOWN_VERSION", applied[-1].version)
        WorkDatabase(path)
        assert verify_database(path) == []


PRE_M11 = migrations.MIGRATIONS  # v1–v4
M11_A = (*migrations.MIGRATIONS, migrations.LEGACY_TRACKER_V5)  # v1–v5, v5 applied


def test_the_module_schema_adds_only_its_tables_beside_the_core_and_keeps_work_data(tmp_path: Path) -> None:
    path = tmp_path / "work.sqlite3"
    db = _core_database(path)
    before = _dump(path)
    report = apply_extension_schema(db, SCHEMA)
    assert report.applied == [1] and report.adopted == []
    assert report.backup is not None and ".pre-tracker_sync-v1-" in report.backup.name
    assert _dump(path) == before and schema_version(path) == 4  # not a single work row, not the core version
    assert SCHEMA.migrations[0].checksum == PUBLISHED_V5  # the module's v1 IS the historical v5
    assert not [
        s
        for s in SCHEMA.migrations[0].statements
        if s.lstrip().upper().startswith(("ALTER", "DROP", "UPDATE", "DELETE", "INSERT"))
    ]
    with db.read() as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for name in TABLES:
            assert name in tables
            assert conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] == 0  # noqa: S608
        assert installed_version(conn, "tracker_sync") == 1
    assert verify_database(path) == []


def test_sync_event_log_is_append_only(tmp_path: Path) -> None:
    db = WorkDatabase(tmp_path / "work.sqlite3")
    apply_extension_schema(db, SCHEMA)
    with db.write() as conn:
        conn.execute(
            "INSERT INTO tracker_sync_events (id, at, actor_id, connection_id, operation, outcome) "
            "VALUES ('e1', 'now', 'a', 'c', 'op', 'ok')"
        )
    with pytest.raises(sqlite3.IntegrityError, match="append-only"), db.write() as conn:
        conn.execute("UPDATE tracker_sync_events SET outcome = 'x'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"), db.write() as conn:
        conn.execute("DELETE FROM tracker_sync_events")


def test_a_legacy_v5_database_is_adopted_without_ddl_and_keeps_its_sync_data(tmp_path: Path) -> None:
    path = tmp_path / "work.sqlite3"
    _legacy_v5_database(path)
    before = _dump(path)
    db = WorkDatabase(path)  # the core opens it as it is
    report = apply_extension_schema(db, SCHEMA)
    assert report.adopted == [1] and report.applied == [] and report.backup is None
    assert schema_version(path) == 5 and _dump(path) == before
    with db.read() as conn:
        assert conn.execute("SELECT id FROM tracker_connections").fetchall()[0][0] == "c1"
    again = apply_extension_schema(WorkDatabase(path), SCHEMA)  # re-enabling / re-installing the module
    assert again.adopted == [] and again.applied == []


def test_downgrade_tracker_returns_a_module_database_to_core_v4_for_a_pre_m11_application(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "work.sqlite3"
    db = _core_database(path)
    before = _dump(path)
    apply_extension_schema(db, SCHEMA)
    assert work_db.main(["--db", str(path), "downgrade-tracker"]) == 2  # needs --yes (backend stopped)
    assert work_db.main(["--db", str(path), "downgrade-tracker", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "backup" in out and "v4" in out and "связей задач 0" in out
    assert schema_version(path) == 4 and _dump(path) == before and _leftovers(path) == []
    _as_application(monkeypatch, PRE_M11, path)
    report = apply_extension_schema(WorkDatabase(path), SCHEMA)  # the module enabled again later
    assert report.applied == [1]


def test_downgrade_tracker_returns_a_legacy_v5_database_to_v4(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "work.sqlite3"
    _legacy_v5_database(path)
    before = _dump(path)
    apply_extension_schema(WorkDatabase(path), SCHEMA)  # adopted by the module first
    assert work_db.main(["--db", str(path), "downgrade-tracker", "--yes"]) == 0
    assert schema_version(path) == 4 and _dump(path) == before and _leftovers(path) == []
    conn = sqlite3.connect(path)
    assert [r[0] for r in conn.execute("SELECT version FROM work_schema_migrations ORDER BY version")] == [
        1,
        2,
        3,
        4,
    ]
    conn.close()
    _as_application(monkeypatch, PRE_M11, path)


def test_mark_legacy_v5_lets_the_m11a_application_open_a_module_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "work.sqlite3"
    db = _core_database(path)
    apply_extension_schema(db, SCHEMA)
    before = _dump(path)
    with pytest.raises(
        Exception, match="already exists"
    ):  # what M11-A would do without the mark: apply v5 again
        _as_application(monkeypatch, M11_A, path)
    assert schema_version(path) == 4  # its failed migration rolled back completely
    assert work_db.main(["--db", str(path), "mark-legacy-v5"]) == 2
    assert work_db.main(["--db", str(path), "mark-legacy-v5", "--yes"]) == 0
    assert "записана историческая v5" in capsys.readouterr().out
    assert schema_version(path) == 5 and _dump(path) == before
    _as_application(monkeypatch, M11_A, path)  # M11-A now opens it as its own v5 file: nothing applied
    again = apply_extension_schema(
        WorkDatabase(path), SCHEMA
    )  # and this application still reads it as before
    assert again.adopted == [] and again.applied == []
    assert work_db.main(["--db", str(path), "mark-legacy-v5", "--yes"]) == 0  # idempotent: already marked


def test_mark_legacy_v5_refuses_a_file_without_the_module_schema(tmp_path: Path) -> None:
    path = tmp_path / "work.sqlite3"
    _core_database(path)
    assert work_db.main(["--db", str(path), "mark-legacy-v5", "--yes"]) == 1
    assert schema_version(path) == 4


def test_def5_mark_legacy_v5_never_lowers_a_newer_core_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "work.sqlite3"
    apply_extension_schema(_core_database(path), SCHEMA)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 6")  # a future core migration v6 on top of the module's tables
    conn.close()
    monkeypatch.setattr(work_db, "LATEST_VERSION", 6)  # as the application that will ship core v6
    assert work_db.main(["--db", str(path), "mark-legacy-v5", "--yes"]) == 1
    assert schema_version(path) == 6
