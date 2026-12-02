"""Operator tool for the M6 work database (docs/WORK_MANAGEMENT.md «Резервная копия и откат»).

    python -m app.tools.work_db status                  # schema version, counts, integrity
    python -m app.tools.work_db migrate                 # apply pending migrations (backup first)
    python -m app.tools.work_db backup --out FILE       # consistent online backup (WAL content included)
    python -m app.tools.work_db verify                  # integrity_check + schema + foreign keys
    python -m app.tools.work_db restore --from FILE --yes   # STOP THE BACKEND FIRST; keeps a copy of the current file
    python -m app.tools.work_db seed-demo               # idempotent synthetic demo projects
    python -m app.tools.work_db downgrade-tracker --yes # STOP THE BACKEND FIRST; drops ONLY the Tracker Sync tables
                                                        # (back to a pre-M11 application; data kept in a backup)
    python -m app.tools.work_db mark-legacy-v5 --yes    # STOP THE BACKEND FIRST; a file whose Tracker Sync tables
                                                        # the optional module created → openable by the M11-A app
    python -m app.tools.work_db forget-module tracker_sync --yes  # STOP THE BACKEND FIRST; drops ONLY an orphaned
                                                        # module history whose tables are all gone (none exist)

Tracker Sync is an optional module (docs/OPTIONAL_MODULES.md); its tables are the historical core v5 of M11-A, which
this tool knows from the core's own (unchanged) history, so downgrade-tracker and mark-legacy-v5 work without the
module. `verify`, `status` and `forget-module` also check the schemas of INSTALLED modules through the allowlisted
registry (`app.extensions.registry.discover`), which imports them; an absent module is simply skipped.

`--db PATH` overrides WORK_STATE_PATH. Never prints task content. Exit: 0 ok, 1 problems, 2 usage.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.extensions.schema import EXTENSION_SCHEMA_TABLE, ExtensionSchema, module_problems
from app.work.db import WorkDatabase, WorkSchemaError, backup_database, schema_version, verify_database
from app.work.migrations import LATEST_VERSION, LEGACY_TRACKER_V5, LEGACY_V5_TABLES
from app.work.seed import seed_demo

TRACKER_COMPONENT = "tracker_sync"  # the optional module's schema component (docs/OPTIONAL_MODULES.md)


def _default_db() -> Path:
    from app.config import Settings

    return Settings().work_state_file


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _counts(path: Path) -> dict[str, int]:
    conn = sqlite3.connect(path)
    try:
        return {
            table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # noqa: S608 - fixed names
            for table in ("work_projects", "work_tasks", "work_dependencies", "work_audit_events")
        }
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.work_db", description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=None, help="work.sqlite3 (default: WORK_STATE_PATH)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("migrate")
    sub.add_parser("verify")
    sub.add_parser("seed-demo").add_argument("--timezone", default="Europe/Moscow")
    backup = sub.add_parser("backup")
    backup.add_argument("--out", type=Path, default=None)
    restore = sub.add_parser("restore")
    restore.add_argument("--from", dest="source", type=Path, required=True)
    restore.add_argument("--yes", action="store_true", help="confirm: the backend is stopped")
    downgrade = sub.add_parser("downgrade-tracker")
    downgrade.add_argument("--yes", action="store_true", help="confirm: the backend is stopped")
    marker = sub.add_parser("mark-legacy-v5")
    marker.add_argument("--yes", action="store_true", help="confirm: the backend is stopped")
    forget = sub.add_parser("forget-module")
    forget.add_argument("component")
    forget.add_argument("--yes", action="store_true", help="confirm: the backend is stopped")
    args = parser.parse_args(argv)
    path: Path = args.db or _default_db()

    if args.command == "status":
        if not path.is_file():
            print(f"{path}: нет базы (будет создана при запуске)")
            return 0
        problems = verify_database(path)
        print(
            f"{path}: schema v{schema_version(path)}; "
            + ", ".join(f"{k}={v}" for k, v in _counts(path).items())
        )
        for component, version, origin in _modules(path):
            print(f"модуль {component}: схема v{version} ({origin})")
        problems += _module_problems(path)
        for problem in problems:
            print(f"ПРОБЛЕМА: {problem}")
        return 1 if problems else 0
    if args.command == "migrate":
        db = WorkDatabase(path)
        print(f"{path}: schema v{schema_version(path)}" + (f"; backup {db.backups[0]}" if db.backups else ""))
        return 0
    if args.command == "verify":
        problems = verify_database(path) + _module_problems(path)
        print("ok" if not problems else "\n".join(problems))
        return 1 if problems else 0
    if args.command == "backup":
        if not path.is_file():
            print(f"{path}: нет базы")
            return 1
        target = args.out or path.with_name(f"{path.name}.backup-{_stamp()}")
        backup_database(path, target)
        problems = verify_database(target)
        print(f"backup → {target}" + ("" if not problems else "; ПРОБЛЕМЫ: " + "; ".join(problems)))
        return 1 if problems else 0
    if args.command == "restore":
        if not args.yes:
            print("restore заменяет базу: остановите backend и повторите с --yes")
            return 2
        problems = verify_database(args.source)
        if problems:
            print("резервная копия непригодна: " + "; ".join(problems))
            return 1
        if path.is_file():
            keep = path.with_name(f"{path.name}.before-restore-{_stamp()}")
            backup_database(path, keep)
            print(f"текущая база сохранена → {keep}")
        for suffix in ("-wal", "-shm"):
            stale = path.with_name(path.name + suffix)
            if stale.exists():
                stale.unlink()
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(args.source, path)
        print(f"restored {args.source} → {path} (schema v{schema_version(path)})")
        return 0
    if args.command == "seed-demo":
        db = WorkDatabase(path)
        report = seed_demo(db, now=datetime.now(UTC), timezone=args.timezone)
        print(
            f"created={report.created} skipped_existing={report.skipped_existing} "
            f"skipped_key_conflict={report.skipped_key_conflict} tasks={report.tasks_created}"
        )
        return 0
    if args.command == "downgrade-tracker":
        return _downgrade_tracker(path, confirmed=args.yes)
    if args.command == "mark-legacy-v5":
        return _mark_legacy_v5(path, confirmed=args.yes)
    if args.command == "forget-module":
        return _forget_module(path, args.component, confirmed=args.yes)
    return 2  # pragma: no cover - argparse enforces the choices


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
    return row is not None


def _modules(path: Path) -> list[tuple[str, int, str]]:
    """Optional modules' schema versions recorded in the file (component, version, origin of its first version)."""
    conn = sqlite3.connect(path)
    try:
        if not _has_table(conn, EXTENSION_SCHEMA_TABLE):
            return []
        rows = conn.execute(
            f"SELECT component, MAX(version), MIN(origin) FROM {EXTENSION_SCHEMA_TABLE} GROUP BY component"  # noqa: S608
        ).fetchall()
        return [(str(r[0]), int(r[1]), str(r[2])) for r in rows]
    finally:
        conn.close()


def _installed_schemas() -> dict[str, ExtensionSchema]:
    """Schemas of the installed optional modules (the allowlisted registry; absent modules are simply missing)."""
    from app.extensions.registry import discover

    found: dict[str, ExtensionSchema] = {}
    for item in discover():
        schema = item.extension.schema() if item.extension is not None else None
        if schema is not None:
            found[schema.component] = schema
    return found


def _module_problems(path: Path) -> list[str]:
    if not path.is_file():
        return []
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    problems: list[str] = []
    try:
        for schema in _installed_schemas().values():
            try:
                problems.extend(module_problems(conn, schema))
            except WorkSchemaError as exc:  # an edited or newer module history
                problems.append(str(exc))
    finally:
        conn.close()
    return problems


def _module_tables(component: str) -> set[str] | None:
    """The tables a module's schema creates: from the installed package, or — for Tracker Sync — from the core's own
    history (its v1 is the historical v5). None: unknown here."""
    schema = _installed_schemas().get(component)
    if schema is not None:
        names: set[str] = set()
        for migration in schema.migrations:
            for statement in migration.statements:
                match = re.match(r"^\s*CREATE TABLE (\w+)", statement, re.IGNORECASE)
                if match:
                    names.add(match.group(1))
        return names
    return set(LEGACY_V5_TABLES) if component == TRACKER_COMPONENT else None


def _forget_module(path: Path, component: str, *, confirmed: bool) -> int:
    """Drops a module's schema HISTORY when none of its tables exist (e.g. a rollback tool of another application
    version dropped them): the next start with the module enabled then creates its schema anew. Never touches a
    table; refuses while any of the module's tables is still there."""
    if not confirmed:
        print("forget-module удаляет записи истории схемы модуля: остановите backend и повторите с --yes")
        return 2
    if not path.is_file():
        print(f"{path}: нет базы")
        return 1
    tables = _module_tables(component)
    if tables is None:
        print(f"{path}: модуль {component} не установлен и неизвестен этому инструменту — ничего не изменено")
        return 1
    conn = sqlite3.connect(path)
    try:
        present = sorted(t for t in tables if _has_table(conn, t))
        rows = (
            conn.execute(
                f"SELECT COUNT(*) FROM {EXTENSION_SCHEMA_TABLE} WHERE component = ?",  # noqa: S608
                (component,),
            ).fetchone()[0]
            if _has_table(conn, EXTENSION_SCHEMA_TABLE)
            else 0
        )
    finally:
        conn.close()
    if present:
        print(f"{path}: таблицы модуля {component} есть ({', '.join(present[:3])}…) — история не удаляется")
        return 1
    if rows == 0:
        print(f"{path}: истории модуля {component} нет — нечего удалять")
        return 0
    keep = path.with_name(f"{path.name}.pre-forget-{component}-{_stamp()}.bak")
    backup_database(path, keep)
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(f"DELETE FROM {EXTENSION_SCHEMA_TABLE} WHERE component = ?", (component,))  # noqa: S608
            if conn.execute(f"SELECT COUNT(*) FROM {EXTENSION_SCHEMA_TABLE}").fetchone()[0] == 0:  # noqa: S608
                conn.execute(f"DROP TABLE {EXTENSION_SCHEMA_TABLE}")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    print(f"backup → {keep}; {path}: история модуля {component} удалена ({rows} записей), таблицы не тронуты")
    return 0


def _tracker_state(conn: sqlite3.Connection) -> tuple[bool, int]:
    """(the core history records the historical v5, the module's own recorded schema version)."""
    legacy = conn.execute(
        "SELECT 1 FROM work_schema_migrations WHERE version = ?", (LEGACY_TRACKER_V5.version,)
    )
    module = 0
    if _has_table(conn, EXTENSION_SCHEMA_TABLE):
        row = conn.execute(
            f"SELECT MAX(version) FROM {EXTENSION_SCHEMA_TABLE} WHERE component = ?",  # noqa: S608
            (TRACKER_COMPONENT,),
        ).fetchone()
        module = int(row[0] or 0)
    return legacy.fetchone() is not None, module


def _downgrade_tracker(path: Path, *, confirmed: bool) -> int:
    """Rollback to an application WITHOUT Tracker Sync (pre-M11): the tables are purely additive, so dropping them and
    their records (the historical core v5 and/or the module's own history) returns the file to core v4 — every
    project, task, dependency, link and audit row stays. The dropped sync data stays in the backup made first."""
    if not confirmed:
        print("downgrade-tracker удаляет таблицы синхронизации M11: остановите backend и повторите с --yes")
        return 2
    if not path.is_file():
        print(f"{path}: нет базы")
        return 1
    version = schema_version(path)
    if version > LEGACY_TRACKER_V5.version:
        print(
            f"{path}: схема v{version} новее v{LEGACY_TRACKER_V5.version} — этим инструментом не откатывается"
        )
        return 1
    probe = sqlite3.connect(path)
    try:
        legacy, module = _tracker_state(probe)
        present = _has_table(probe, "tracker_connections")
    finally:
        probe.close()
    if module > 1:
        print(
            f"{path}: схема модуля {TRACKER_COMPONENT} v{module} новее v1 — этим инструментом не откатывается"
        )
        return 1
    if not (legacy or module or present):
        print(f"{path}: схема v{version} — таблиц M11 нет, откатывать нечего")
        return 0
    keep = path.with_name(f"{path.name}.pre-downgrade-tracker-{_stamp()}.bak")
    backup_database(path, keep)
    probe = sqlite3.connect(path)
    try:
        lost = {
            "outbox ожидают": probe.execute(
                "SELECT COUNT(*) FROM work_sync_outbox WHERE state IN ('pending', 'in_flight', 'blocked')"
            ).fetchone()[0],
            "открытых конфликтов": probe.execute(
                "SELECT COUNT(*) FROM tracker_conflicts WHERE state = 'open'"
            ).fetchone()[0],
            "связей задач": probe.execute("SELECT COUNT(*) FROM tracker_task_links").fetchone()[0],
            "inbox ожидают": probe.execute(
                "SELECT COUNT(*) FROM tracker_inbox WHERE state = 'pending'"
            ).fetchone()[0],
        }
    finally:
        probe.close()
    print(
        "удаляются данные синхронизации M11 (они остаются в резервной копии): "
        + ", ".join(f"{name} {value}" for name, value in lost.items())
    )
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for table in LEGACY_V5_TABLES:
                conn.execute(f"DROP TABLE IF EXISTS {table}")  # fixed names from the core's own history
            conn.execute("DELETE FROM work_schema_migrations WHERE version = ?", (LEGACY_TRACKER_V5.version,))
            if _has_table(conn, EXTENSION_SCHEMA_TABLE):
                conn.execute(
                    f"DELETE FROM {EXTENSION_SCHEMA_TABLE} WHERE component = ?",  # noqa: S608
                    (TRACKER_COMPONENT,),
                )
                if conn.execute(f"SELECT COUNT(*) FROM {EXTENSION_SCHEMA_TABLE}").fetchone()[0] == 0:  # noqa: S608
                    conn.execute(f"DROP TABLE {EXTENSION_SCHEMA_TABLE}")
            conn.execute(f"PRAGMA user_version = {min(version, LATEST_VERSION)}")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    problems = verify_database(path)
    print(
        f"backup → {keep}; {path}: схема v{schema_version(path)} (таблицы M11 удалены, данные задач не изменены)"
        + ("" if not problems else "; ПРОБЛЕМЫ: " + "; ".join(problems))
    )
    return 1 if problems else 0


def _mark_legacy_v5(path: Path, *, confirmed: bool) -> int:
    """Rollback to the M11-A application (`main` 4996ef6…fc0a710) of a file whose Tracker Sync tables the OPTIONAL
    module created (core v4 + module v1). The module's v1 is the very statement list of the historical v5, so the
    file gets the v5 record that application expects (published checksum, user_version 5) — no DDL, no data change.
    Not needed for a file that already records v5 (created or upgraded by M11-A): that one opens as it is."""
    if not confirmed:
        print("mark-legacy-v5 меняет историю схемы файла: остановите backend и повторите с --yes")
        return 2
    if not path.is_file():
        print(f"{path}: нет базы")
        return 1
    version = schema_version(path)
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        legacy, module = _tracker_state(conn)
        if legacy:
            print(f"{path}: v5 уже записана — файл открывается приложением M11-A без изменений")
            return 0
        if (
            version != LEGACY_TRACKER_V5.version - 1 or module != 1
        ):  # exactly core v4: never lower a newer core
            print(
                f"{path}: нужна схема ядра v{LEGACY_TRACKER_V5.version - 1} и модуль {TRACKER_COMPONENT} v1 "
                f"(сейчас ядро v{version}, модуль v{module}) — отметка не ставится"
            )
            return 1
        checksum = conn.execute(
            f"SELECT checksum FROM {EXTENSION_SCHEMA_TABLE} WHERE component = ? AND version = 1",  # noqa: S608
            (TRACKER_COMPONENT,),
        ).fetchone()[0]
        missing = [t for t in LEGACY_V5_TABLES if not _has_table(conn, t)]
        if checksum != LEGACY_TRACKER_V5.checksum or missing:
            print(
                f"{path}: таблицы модуля не совпадают с v5 ({', '.join(missing) or 'checksum'}) — отметка не ставится"
            )
            return 1
    finally:
        conn.close()
    keep = path.with_name(f"{path.name}.pre-mark-legacy-v5-{_stamp()}.bak")
    backup_database(path, keep)
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "INSERT INTO work_schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
                (
                    LEGACY_TRACKER_V5.version,
                    LEGACY_TRACKER_V5.name,
                    LEGACY_TRACKER_V5.checksum,
                    datetime.now(UTC).isoformat(),
                ),
            )
            conn.execute(f"PRAGMA user_version = {LEGACY_TRACKER_V5.version}")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    problems = verify_database(path)
    print(
        f"backup → {keep}; {path}: схема v{schema_version(path)} (записана историческая v5, таблицы и данные не "
        "изменены)" + ("" if not problems else "; ПРОБЛЕМЫ: " + "; ".join(problems))
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
