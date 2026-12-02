"""Independent schema history of an OPTIONAL module inside `work.sqlite3` (docs/OPTIONAL_MODULES.md).

Why the same file: a module that observes task writes (Tracker Sync) must commit its outbox row in the SAME SQLite
transaction as the task change — a second database file cannot give that atomicity.

Why a separate history: the core `user_version` / `work_schema_migrations` describe the core only. A module records
its own versions in `work_extension_schema` (component, version, name, checksum, origin). The table is created only
when a module's schema is applied — a core-only installation never gets it. Rules mirror the core runner:
- released module migrations are never edited (checksums are verified; an unknown newer version refuses to start);
- before the module's DDL touches an existing database a consistent backup is written;
- `legacy`: a module may ADOPT a version an earlier application recorded in the CORE history (the historical v5 of
  M11-A) — after checking that the record carries the published checksum and that every table it created is there.
  Adoption runs no DDL and touches no data; the core history is never rewritten.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.work.db import WorkDatabase, WorkSchemaError, backup_database
from app.work.migrations import Migration

logger = logging.getLogger("skh.extensions.schema")

EXTENSION_SCHEMA_TABLE = "work_extension_schema"
_CREATE_TABLE = f"""CREATE TABLE IF NOT EXISTS {EXTENSION_SCHEMA_TABLE} (
        component TEXT NOT NULL,
        version INTEGER NOT NULL CHECK (version >= 1),
        name TEXT NOT NULL,
        checksum TEXT NOT NULL,
        origin TEXT NOT NULL,
        applied_at TEXT NOT NULL,
        PRIMARY KEY (component, version))"""
_COMPONENT = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
_CREATE_TABLE_RE = re.compile(r"^\s*CREATE TABLE (\w+)", re.IGNORECASE)


@dataclass(frozen=True)
class LegacyAdoption:
    """A version an earlier application recorded in the core history whose effect the module now owns."""

    core_version: int  # e.g. 5 (M11-A)
    core_checksum: str  # the checksum that version was released with
    adopted_version: int  # the module's own version that is the same schema (its statements are identical)


@dataclass(frozen=True)
class ExtensionSchema:
    component: str
    migrations: tuple[Migration, ...]
    legacy: LegacyAdoption | None = None

    @property
    def latest(self) -> int:
        return self.migrations[-1].version if self.migrations else 0


@dataclass
class ExtensionSchemaReport:
    component: str
    adopted: list[int] = field(default_factory=list)
    applied: list[int] = field(default_factory=list)
    backup: Path | None = None
    version: int = 0


def _validate(schema: ExtensionSchema) -> None:
    if not _COMPONENT.match(schema.component):
        raise ValueError(f"invalid extension component name: {schema.component!r}")
    versions = [m.version for m in schema.migrations]
    if versions != list(range(1, len(versions) + 1)):
        raise ValueError(f"{schema.component}: migrations must be numbered 1..n without gaps, got {versions}")
    if schema.legacy is not None and schema.legacy.adopted_version not in versions:
        raise ValueError(
            f"{schema.component}: the adopted version {schema.legacy.adopted_version} is not defined"
        )


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
        is not None
    )


def installed_version(conn: sqlite3.Connection, component: str) -> int:
    """The module's recorded schema version in this database (0 = never installed here)."""
    if not _has_table(conn, EXTENSION_SCHEMA_TABLE):
        return 0
    row = conn.execute(
        f"SELECT MAX(version) FROM {EXTENSION_SCHEMA_TABLE} WHERE component = ?",  # noqa: S608 - fixed name
        (component,),
    ).fetchone()
    return int(row[0] or 0)


def _recorded(conn: sqlite3.Connection, schema: ExtensionSchema) -> int:
    """Verifies what is recorded for the component; returns its version."""
    if not _has_table(conn, EXTENSION_SCHEMA_TABLE):
        return 0
    known = {m.version: m for m in schema.migrations}
    version = 0
    for row in conn.execute(
        f"SELECT version, name, checksum FROM {EXTENSION_SCHEMA_TABLE} WHERE component = ? ORDER BY version",  # noqa: S608
        (schema.component,),
    ):
        migration = known.get(int(row["version"]))
        if migration is None:
            raise WorkSchemaError(
                f"work.sqlite3 has schema v{row['version']} of the module {schema.component}, newer than the installed "
                f"module (v{schema.latest}); install the module version that created it or restore a backup."
            )
        if migration.checksum != row["checksum"]:
            raise WorkSchemaError(
                f"work.sqlite3 migration v{row['version']} ({row['name']}) of the module {schema.component} differs "
                "from the installed module's definition: released migrations must never be edited."
            )
        version = int(row["version"])
    return version


def _tables_upto(schema: ExtensionSchema, version: int) -> set[str]:
    names: set[str] = set()
    for migration in schema.migrations:
        if migration.version > version:
            break
        for statement in migration.statements:
            match = _CREATE_TABLE_RE.match(statement)
            if match:
                names.add(match.group(1))
    return names


def _missing_tables(conn: sqlite3.Connection, schema: ExtensionSchema, version: int) -> list[str]:
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    return sorted(_tables_upto(schema, version) - tables)


def module_problems(conn: sqlite3.Connection, schema: ExtensionSchema) -> list[str]:
    """What makes the module's recorded schema unusable in this file (`work_db verify` and the start both ask)."""
    recorded = _recorded(conn, schema)
    if recorded == 0:
        return []
    missing = _missing_tables(conn, schema, recorded)
    return [f"модуль {schema.component} v{recorded}: нет таблиц {', '.join(missing)}"] if missing else []


def _check_recorded_tables(conn: sqlite3.Connection, schema: ExtensionSchema, recorded: int) -> None:
    """A recorded history must come with its tables — never run the module over a schema that is not there."""
    missing = _missing_tables(conn, schema, recorded)
    if not missing:
        return
    if set(missing) == _tables_upto(schema, recorded):
        raise WorkSchemaError(
            f"work.sqlite3 records the module {schema.component} at v{recorded}, but none of its tables exist (e.g. a "
            "rollback tool of another application version dropped them); the file holds no data of the module. Stop "
            f"the backend and run `python -m app.tools.work_db forget-module {schema.component} --yes`, then start "
            "again: the module's schema is created anew."
        )
    raise WorkSchemaError(
        f"work.sqlite3 records the module {schema.component} at v{recorded}, but its tables {', '.join(missing)} are "
        "missing; restore the backup made before they were removed — nothing is re-created silently."
    )


def _legacy_present(conn: sqlite3.Connection, schema: ExtensionSchema) -> bool:
    legacy = schema.legacy
    if legacy is None:
        return False
    row = conn.execute(
        "SELECT checksum FROM work_schema_migrations WHERE version = ?", (legacy.core_version,)
    ).fetchone()
    if row is None:
        return False
    if row["checksum"] != legacy.core_checksum:
        raise WorkSchemaError(
            f"work.sqlite3 records core v{legacy.core_version} with an unexpected checksum: released migrations "
            "must never be edited."
        )
    return True


def _adopt(conn: sqlite3.Connection, schema: ExtensionSchema, stamp: str) -> list[int]:
    legacy = schema.legacy
    assert legacy is not None
    expected: set[str] = set()
    for migration in schema.migrations:
        if migration.version > legacy.adopted_version:
            break
        for statement in migration.statements:
            match = _CREATE_TABLE_RE.match(statement)
            if match:
                expected.add(match.group(1))
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    missing = sorted(expected - tables)
    if missing:
        raise WorkSchemaError(
            f"work.sqlite3 records core v{legacy.core_version} but its tables are missing ({', '.join(missing)}); "
            "restore the backup made before they were removed — nothing is re-created silently."
        )
    adopted = []
    for migration in schema.migrations:
        if migration.version > legacy.adopted_version:
            break
        conn.execute(
            f"INSERT INTO {EXTENSION_SCHEMA_TABLE} (component, version, name, checksum, origin, applied_at) "  # noqa: S608
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                schema.component,
                migration.version,
                migration.name,
                migration.checksum,
                f"legacy_core_v{legacy.core_version}",
                stamp,
            ),
        )
        adopted.append(migration.version)
    return adopted


def apply_extension_schema(
    db: WorkDatabase, schema: ExtensionSchema, *, backup_before_migrate: bool = True
) -> ExtensionSchemaReport:
    """Brings the module's schema in this database to its latest version: adopts the historical core version if the
    database recorded it, applies the remaining migrations (each with its record) in ONE write transaction."""
    _validate(schema)
    report = ExtensionSchemaReport(component=schema.component)
    with db.read() as conn:
        current = _recorded(conn, schema)
        if current > 0:
            _check_recorded_tables(conn, schema, current)
        adopt = current == 0 and _legacy_present(conn, schema)
        start = schema.legacy.adopted_version if adopt and schema.legacy is not None else current
        pending = [m for m in schema.migrations if m.version > start]
    if (
        pending and not db.created and backup_before_migrate
    ):  # a file created by this very start holds nothing yet
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        target = db.path.with_name(
            f"{db.path.name}.pre-{schema.component}-v{pending[-1].version}-{stamp}.bak"
        )
        report.backup = backup_database(db.path, target)
        db.backups.append(report.backup)
        logger.info("work db: backup before module %s schema → %s", schema.component, target.name)
    if not pending and not adopt:
        report.version = current
        return report
    with db.write() as conn:
        # another process may have done it meanwhile: re-read inside the write lock
        current = _recorded(conn, schema)
        conn.execute(_CREATE_TABLE)
        stamp = datetime.now(UTC).isoformat()
        if current == 0 and _legacy_present(conn, schema):
            report.adopted = _adopt(conn, schema, stamp)
            current = schema.legacy.adopted_version if schema.legacy is not None else 0
        for migration in schema.migrations:
            if migration.version <= current:
                continue
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                f"INSERT INTO {EXTENSION_SCHEMA_TABLE} (component, version, name, checksum, origin, applied_at) "  # noqa: S608
                "VALUES (?, ?, ?, ?, 'applied', ?)",
                (schema.component, migration.version, migration.name, migration.checksum, stamp),
            )
            report.applied.append(migration.version)
        report.version = _recorded(conn, schema)
    for version in report.adopted:
        logger.info(
            "work db: module %s adopted v%s from the core history (no DDL)", schema.component, version
        )
    for version in report.applied:
        logger.info("work db: module %s applied migration v%s", schema.component, version)
    return report
