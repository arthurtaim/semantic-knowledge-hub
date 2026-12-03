"""The history of `work.sqlite3` after M11-A4 (docs/ADR_M11_OPTIONAL_TRACKER_EXTENSION.md): the core owns v1–v4, the
historical v5 (published by M11-A, PR #15) is kept UNCHANGED and never applied by this application, and optional
modules keep their own schema history in the same file (`work_extension_schema`). Core only — no optional module is
imported here: the extension schema runner is exercised with a synthetic schema."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.extensions.schema import (
    EXTENSION_SCHEMA_TABLE,
    ExtensionSchema,
    LegacyAdoption,
    apply_extension_schema,
    installed_version,
    module_problems,
)
from app.work import migrations
from app.work.db import WorkDatabase, WorkSchemaError, schema_version, verify_database
from app.work.migrations import Migration

# The checksums released in `main` (M11-A merge commit 4996ef6). A released migration is never edited.
PUBLISHED = {
    1: ("work_core", "beed2542889b14e45cf8a6326503a68a9f2abbccb540709a031dd1c67e8a03ba"),
    2: ("task_document_links", "7ef416239cb05470e6fa9302e701f209cd2908bcbc300a34b373e8e0c1ce65f7"),
    3: ("work_ai_proposals", "34d474333c656bd051070e76ce7df0bb6fcfd62d8277a9b34f287a4c49b73828"),
    4: ("work_task_change_proposals", "84aa5651bddea5b625d702e252d2567b34258299a335f5fdff21ed60dc02d636"),
    5: ("tracker_sync_foundation", "3292e361331c630b74de34603b5f4cd0348fda373e5773a67487ba4e3524f126"),
}


def _tables(path: Path) -> set[str]:
    conn = sqlite3.connect(path)
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        conn.close()


def _schema_digest(path: Path) -> str:
    conn = sqlite3.connect(path)
    try:
        rows = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall()
        return hashlib.sha256(repr(rows).encode()).hexdigest()
    finally:
        conn.close()


def make_legacy_v5(path: Path) -> None:
    """A database exactly as the M11-A application (4996ef6) leaves it: core v1–v4, then the published v5 applied
    with its record and `user_version = 5`, plus one synthetic tracker connection row."""
    WorkDatabase(path)
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for statement in migrations.LEGACY_TRACKER_V5.statements:
            conn.execute(statement)
        conn.execute(
            "INSERT INTO work_schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
            (
                5,
                migrations.LEGACY_TRACKER_V5.name,
                migrations.LEGACY_TRACKER_V5.checksum,
                datetime.now(UTC).isoformat(),
            ),
        )
        conn.execute("PRAGMA user_version = 5")
        conn.execute(
            "INSERT INTO tracker_connections (id, title, kind, adapter_id, created_by, created_at, updated_by, "
            "updated_at) VALUES ('c1', 'Тестовый трекер A', 'fake', 'fake_a', 'u', 't', 'u', 't')"
        )
        conn.execute("COMMIT")
    finally:
        conn.close()


# --- the core history ---------------------------------------------------------------------------------------------
def test_the_published_history_is_unchanged_including_the_historical_v5() -> None:
    recorded = {m.version: (m.name, m.checksum) for m in migrations.HISTORY}
    assert recorded == PUBLISHED
    assert [m.version for m in migrations.MIGRATIONS] == [1, 2, 3, 4]  # what this application applies
    assert migrations.LATEST_VERSION == 4 and migrations.MAX_KNOWN_VERSION == 5
    assert 5 not in {
        m.version for m in migrations.MIGRATIONS
    }  # a future core migration is v6, never a new «v5»


def test_a_new_core_database_has_no_tracker_tables(tmp_path: Path) -> None:
    path = tmp_path / "work.sqlite3"
    WorkDatabase(path)
    assert schema_version(path) == 4
    tables = _tables(path)
    assert not {t for t in tables if t.startswith("tracker_") or t.startswith("work_sync_")}
    assert EXTENSION_SCHEMA_TABLE not in tables  # nothing of an optional module without one
    conn = sqlite3.connect(path)
    assert [r[0] for r in conn.execute("SELECT version FROM work_schema_migrations ORDER BY version")] == [
        1,
        2,
        3,
        4,
    ]
    conn.close()
    assert verify_database(path) == []


def test_a_legacy_v5_database_opens_in_core_untouched(tmp_path: Path) -> None:
    path = tmp_path / "work.sqlite3"
    make_legacy_v5(path)
    before = _schema_digest(path)
    db = WorkDatabase(path)
    assert db.backups == []  # nothing to migrate: no backup, no DDL
    assert schema_version(path) == 5 and _schema_digest(path) == before
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tracker_connections").fetchone()[0] == 1
    assert verify_database(path) == []


def test_an_edited_historical_v5_record_or_an_unknown_newer_schema_refuses(tmp_path: Path) -> None:
    edited = tmp_path / "edited.sqlite3"
    make_legacy_v5(edited)
    conn = sqlite3.connect(edited)
    conn.execute("UPDATE work_schema_migrations SET checksum = 'tampered' WHERE version = 5")
    conn.commit()
    conn.close()
    with pytest.raises(WorkSchemaError, match="never be edited"):
        WorkDatabase(edited)
    newer = tmp_path / "newer.sqlite3"
    WorkDatabase(newer)
    conn = sqlite3.connect(newer)
    conn.execute(f"PRAGMA user_version = {migrations.MAX_KNOWN_VERSION + 1}")
    conn.close()
    with pytest.raises(WorkSchemaError, match="newer"):
        WorkDatabase(newer)


# --- an optional module's own schema history -----------------------------------------------------------------------
DEMO = ExtensionSchema(
    component="demo_ext",
    migrations=(
        Migration(
            1, "demo_items", ("CREATE TABLE demo_ext_items (id TEXT PRIMARY KEY, title TEXT NOT NULL)",)
        ),
        Migration(2, "demo_tags", ("CREATE TABLE demo_ext_tags (item_id TEXT NOT NULL, tag TEXT NOT NULL)",)),
    ),
)


def test_an_extension_schema_is_applied_once_beside_the_core_and_backed_up_first(tmp_path: Path) -> None:
    path = tmp_path / "work.sqlite3"
    WorkDatabase(path)  # a file from an earlier start (a file created by this start is not backed up: DEF-4)
    db = WorkDatabase(path)
    report = apply_extension_schema(db, DEMO)
    assert report.applied == [1, 2] and report.adopted == [] and report.backup is not None
    assert (
        report.backup.is_file() and verify_database(report.backup) == []
    )  # the state before the module's DDL
    assert {"demo_ext_items", "demo_ext_tags", EXTENSION_SCHEMA_TABLE} <= _tables(path)
    assert schema_version(path) == 4  # the core version does not move
    again = apply_extension_schema(WorkDatabase(path), DEMO)
    assert again.applied == [] and again.adopted == [] and again.backup is None
    with db.read() as conn:
        assert installed_version(conn, "demo_ext") == 2
        rows = conn.execute(f"SELECT version, checksum, origin FROM {EXTENSION_SCHEMA_TABLE}").fetchall()  # noqa: S608
    assert [(r[0], r[1], r[2]) for r in rows] == [(m.version, m.checksum, "applied") for m in DEMO.migrations]


def test_an_extension_schema_refuses_an_edited_or_newer_recorded_history(tmp_path: Path) -> None:
    path = tmp_path / "work.sqlite3"
    db = WorkDatabase(path)
    apply_extension_schema(db, DEMO)
    older_package = ExtensionSchema(component="demo_ext", migrations=DEMO.migrations[:1])
    with pytest.raises(WorkSchemaError, match="newer"):
        apply_extension_schema(db, older_package)  # the file was written by a newer module version
    edited = ExtensionSchema(
        component="demo_ext",
        migrations=(DEMO.migrations[0], Migration(2, "demo_tags", ("CREATE TABLE demo_ext_tags (x TEXT)",))),
    )
    with pytest.raises(WorkSchemaError, match="never be edited"):
        apply_extension_schema(db, edited)


LEGACY = ExtensionSchema(
    component="legacy_ext",
    migrations=(Migration(1, migrations.LEGACY_TRACKER_V5.name, migrations.LEGACY_TRACKER_V5.statements),),
    legacy=LegacyAdoption(core_version=5, core_checksum=PUBLISHED[5][1], adopted_version=1),
)


def test_an_extension_adopts_the_historical_v5_without_running_any_ddl(tmp_path: Path) -> None:
    path = tmp_path / "work.sqlite3"
    make_legacy_v5(path)
    db = WorkDatabase(path)
    report = apply_extension_schema(db, LEGACY)
    assert report.adopted == [1] and report.applied == [] and report.backup is None
    assert schema_version(path) == 5  # the core history is not rewritten
    with db.read() as conn:
        assert installed_version(conn, "legacy_ext") == 1
        row = conn.execute(f"SELECT checksum, origin FROM {EXTENSION_SCHEMA_TABLE}").fetchone()  # noqa: S608
        assert (row[0], row[1]) == (PUBLISHED[5][1], "legacy_core_v5")
        assert conn.execute("SELECT COUNT(*) FROM tracker_connections").fetchone()[0] == 1  # data kept
        assert (
            conn.execute("SELECT checksum FROM work_schema_migrations WHERE version = 5").fetchone()[0]
            == (PUBLISHED[5][1])
        )
    again = apply_extension_schema(
        WorkDatabase(path), LEGACY
    )  # a re-install: nothing applied or adopted twice
    assert again.adopted == [] and again.applied == []


def test_a_fresh_install_of_the_same_module_creates_its_tables_without_the_core_v5_record(
    tmp_path: Path,
) -> None:
    path = tmp_path / "work.sqlite3"
    db = WorkDatabase(path)
    report = apply_extension_schema(db, LEGACY)
    assert report.applied == [1] and report.adopted == []
    assert "tracker_connections" in _tables(path) and schema_version(path) == 4
    conn = sqlite3.connect(path)
    assert [r[0] for r in conn.execute("SELECT version FROM work_schema_migrations ORDER BY version")] == [
        1,
        2,
        3,
        4,
    ]
    conn.close()


def test_adoption_refuses_a_v5_record_whose_tables_are_missing(tmp_path: Path) -> None:
    path = tmp_path / "work.sqlite3"
    make_legacy_v5(path)
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE tracker_previews")
    conn.commit()
    conn.close()
    with pytest.raises(WorkSchemaError, match="tracker_previews"):
        apply_extension_schema(WorkDatabase(path), LEGACY)  # never re-created silently, never declared fine


# --- audit M11-A4 ---------------------------------------------------------------------------------------------------
def _drop_demo_tables(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE demo_ext_items")
    conn.execute("DROP TABLE demo_ext_tags")
    conn.commit()
    conn.close()


def test_def1_a_recorded_module_history_without_its_tables_refuses_instead_of_running(tmp_path: Path) -> None:
    """E.g. an older application's rollback tool dropped the tables but not `work_extension_schema`."""
    path = tmp_path / "work.sqlite3"
    apply_extension_schema(WorkDatabase(path), DEMO)
    _drop_demo_tables(path)
    with pytest.raises(WorkSchemaError, match="forget-module demo_ext"):
        apply_extension_schema(WorkDatabase(path), DEMO)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE demo_ext_items (id TEXT PRIMARY KEY, title TEXT NOT NULL)"
    )  # only one of two back
    conn.commit()
    conn.close()
    with pytest.raises(WorkSchemaError, match="demo_ext_tags"):
        apply_extension_schema(WorkDatabase(path), DEMO)


def test_def1_module_problems_name_the_missing_tables(tmp_path: Path) -> None:
    path = tmp_path / "work.sqlite3"
    db = WorkDatabase(path)
    apply_extension_schema(db, DEMO)
    with db.read() as conn:
        assert module_problems(conn, DEMO) == []
    _drop_demo_tables(path)
    with db.read() as conn:
        assert module_problems(conn, DEMO) == ["модуль demo_ext v2: нет таблиц demo_ext_items, demo_ext_tags"]


def test_def4_a_database_created_in_this_start_is_not_backed_up_and_the_switch_is_honoured(
    tmp_path: Path,
) -> None:
    fresh = WorkDatabase(tmp_path / "fresh.sqlite3")
    assert apply_extension_schema(fresh, DEMO).backup is None  # nothing to protect yet
    existing_path = tmp_path / "existing.sqlite3"
    WorkDatabase(existing_path)
    reopened = WorkDatabase(existing_path)  # a file from an earlier start
    off = apply_extension_schema(reopened, DEMO, backup_before_migrate=False)
    assert off.applied == [1, 2] and off.backup is None
    other = tmp_path / "other.sqlite3"
    WorkDatabase(other)
    assert apply_extension_schema(WorkDatabase(other), DEMO).backup is not None
