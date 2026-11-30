"""The module's own schema history inside `work.sqlite3` (component `tracker_sync`; docs/OPTIONAL_MODULES.md).

v1 IS the historical core v5 released by M11-A (`main` 4996ef6): the same statement list, so the same checksum.
- On a database that recorded core v5 (created or upgraded by the M11-A application) v1 is ADOPTED: no DDL runs,
  no row is touched, the core history stays as it is.
- On a fresh database (or one that never had v5) v1 creates the tables beside the core schema.
A later change of the module's schema is appended here as v2, v3… — never as a core migration."""

from __future__ import annotations

from app.extensions.schema import ExtensionSchema, LegacyAdoption
from app.work.migrations import LEGACY_TRACKER_V5, LEGACY_V5_TABLES, Migration

COMPONENT = "tracker_sync"
MIGRATIONS: tuple[Migration, ...] = (Migration(1, LEGACY_TRACKER_V5.name, LEGACY_TRACKER_V5.statements),)
TABLES = LEGACY_V5_TABLES  # children first (the order a rollback drops them in)
SCHEMA = ExtensionSchema(
    component=COMPONENT,
    migrations=MIGRATIONS,
    legacy=LegacyAdoption(
        core_version=LEGACY_TRACKER_V5.version, core_checksum=LEGACY_TRACKER_V5.checksum, adopted_version=1
    ),
)
