"""M10 candidate store (docs/RELATIONSHIP_DISCOVERY.md «Хранение»): runs, relationship candidates, negative evidence,
review events and rejection suppressions in the app-state SQLite — versioned separately from everything else.

* Additive schema with its own version (`rd_meta.schema_version`); the migration runs in ONE transaction, so a failure
  leaves no half schema, and a NEWER schema than this code knows is refused (no silent downgrade writes).
* Candidates are unique per (source document, source revision, triple): a re-run never duplicates one.
* Review is compare-and-set on the candidate revision; every decision is an append-only event.
* Runs that were queued or running when the process stopped are reported as `interrupted` on the next start.
The canonical entity graph is NOT stored here — it is a projection of approved documents (docs/ENTITY_GRAPH.md).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
REVIEW_STATES = (
    "pending_review",
    "accepted_for_submission",
    "rejected",
    "needs_more_evidence",
    "stale",
    "submitted",
)
RUN_STATES = ("queued", "running", "completed", "completed_rules_only", "failed", "interrupted")
_PREDICATES = ("exposes", "reads_from", "writes_to", "represents", "has_attribute", "applies_to")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


_SCHEMA: list[str] = [
    "CREATE TABLE rd_runs (id TEXT PRIMARY KEY, actor TEXT NOT NULL, mode TEXT NOT NULL, "
    f"state TEXT NOT NULL CHECK (state IN ({_in(RUN_STATES)})), scope_json TEXT NOT NULL, created_at REAL NOT NULL, "
    "started_at REAL, finished_at REAL, documents_total INTEGER NOT NULL DEFAULT 0, documents_done INTEGER NOT NULL "
    "DEFAULT 0, candidates INTEGER NOT NULL DEFAULT 0, negatives INTEGER NOT NULL DEFAULT 0, unsupported INTEGER NOT "
    "NULL DEFAULT 0, suppressed INTEGER NOT NULL DEFAULT 0, already_verified INTEGER NOT NULL DEFAULT 0, model_calls "
    "INTEGER NOT NULL DEFAULT 0, model_provider TEXT, model_version TEXT, prompt_version TEXT, note TEXT)",
    "CREATE INDEX rd_runs_actor ON rd_runs (actor, created_at)",
    "CREATE TABLE rd_candidates (id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES rd_runs (id), source_doc_id TEXT "
    "NOT NULL, source_revision TEXT NOT NULL, source_status TEXT NOT NULL, triple_key TEXT NOT NULL, subject_json TEXT "
    f"NOT NULL, predicate TEXT NOT NULL CHECK (predicate IN ({_in(_PREDICATES)})), object_json TEXT NOT NULL, section "
    "TEXT, start_offset INTEGER NOT NULL, end_offset INTEGER NOT NULL, excerpt TEXT NOT NULL, excerpt_hash TEXT NOT "
    "NULL, confidence REAL, method TEXT NOT NULL CHECK (method IN ('rule', 'model')), certainty TEXT NOT NULL, "
    "explanation TEXT NOT NULL, model_provider TEXT, model_version TEXT, prompt_version TEXT, review_state TEXT NOT "
    f"NULL CHECK (review_state IN ({_in(REVIEW_STATES)})), reviewer TEXT, reviewed_at REAL, rejection_reason TEXT, "
    "supersedes_candidate TEXT, proposal_id TEXT, revision INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, "
    "updated_at REAL NOT NULL, UNIQUE (source_doc_id, source_revision, triple_key))",
    "CREATE INDEX rd_candidates_state ON rd_candidates (review_state)",
    "CREATE INDEX rd_candidates_doc ON rd_candidates (source_doc_id)",
    "CREATE INDEX rd_candidates_triple ON rd_candidates (triple_key)",
    "CREATE TABLE rd_negatives (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL REFERENCES rd_runs (id), "
    "source_doc_id TEXT NOT NULL, source_revision TEXT NOT NULL, triple_key TEXT NOT NULL, predicate TEXT NOT NULL, "
    "subject_json TEXT NOT NULL, object_json TEXT NOT NULL, excerpt TEXT NOT NULL, start_offset INTEGER NOT NULL, "
    "end_offset INTEGER NOT NULL, created_at REAL NOT NULL, UNIQUE (source_doc_id, source_revision, triple_key))",
    "CREATE INDEX rd_negatives_triple ON rd_negatives (triple_key)",
    "CREATE TABLE rd_events (id INTEGER PRIMARY KEY AUTOINCREMENT, candidate_id TEXT NOT NULL REFERENCES rd_candidates "
    "(id), actor TEXT NOT NULL, action TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, reason TEXT, "
    "request_id TEXT, source_revision TEXT NOT NULL, created_at REAL NOT NULL)",
    "CREATE INDEX rd_events_candidate ON rd_events (candidate_id, id)",
    "CREATE TABLE rd_suppressions (source_doc_id TEXT NOT NULL, triple_key TEXT NOT NULL, candidate_id TEXT NOT NULL "
    "REFERENCES rd_candidates (id), actor TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY (source_doc_id, "
    "triple_key))",
]


_RUN_COLUMNS = frozenset(
    {
        "state",
        "started_at",
        "finished_at",
        "documents_total",
        "documents_done",
        "candidates",
        "negatives",
        "unsupported",
        "suppressed",
        "already_verified",
        "model_calls",
        "model_provider",
        "model_version",
        "prompt_version",
        "note",
    }
)
_CANDIDATE_COLUMNS = frozenset(
    {
        "review_state",
        "reviewer",
        "reviewed_at",
        "rejection_reason",
        "proposal_id",
        "subject_json",
        "object_json",
        "predicate",
        "triple_key",
        "excerpt",
        "excerpt_hash",
    }
)


def _columns(fields: dict[str, Any], allowed: frozenset[str]) -> None:
    """Column names in an UPDATE come from this code only — never from a request; anything else is a bug."""
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"unknown columns {sorted(unknown)}")


class DiscoveryCandidateStore:
    def __init__(self, path: Path | str) -> None:
        self._lock = threading.Lock()
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._migrate()
        self._recover()

    # --- schema ----------------------------------------------------------------------------------------------
    def _migrate(self) -> None:
        conn = self._conn
        with self._lock:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("CREATE TABLE IF NOT EXISTS rd_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                row = conn.execute("SELECT value FROM rd_meta WHERE key = 'schema_version'").fetchone()
                version = int(row["value"]) if row else 0
                if version > SCHEMA_VERSION:
                    raise RuntimeError(
                        f"relationship discovery store has a newer schema ({version} > {SCHEMA_VERSION}): refusing to write"
                    )
                if version == 0:
                    for statement in _SCHEMA:
                        conn.execute(statement)
                    conn.execute(
                        "INSERT INTO rd_meta (key, value) VALUES ('schema_version', ?)",
                        (str(SCHEMA_VERSION),),
                    )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            if conn.execute("PRAGMA foreign_key_check").fetchall():
                raise RuntimeError("relationship discovery store failed the foreign key check")

    def schema_version(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT value FROM rd_meta WHERE key = 'schema_version'").fetchone()
        return int(row["value"]) if row else 0

    def _recover(self) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE rd_runs SET state = 'interrupted', finished_at = ?, note = COALESCE(note, '') || "
                "'Прогон прерван перезапуском сервиса.' WHERE state IN ('queued', 'running')",
                (time.time(),),
            )

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def _read(self, sql: str, args: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, args))

    # --- runs ------------------------------------------------------------------------------------------------
    def create_run(self, run_id: str, *, actor: str, mode: str, scope: list[str], now: float) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO rd_runs (id, actor, mode, state, scope_json, created_at) VALUES (?, ?, ?, 'queued', ?, ?)",
                (run_id, actor, mode, json.dumps(scope), now),
            )

    def set_run(self, run_id: str, **fields: Any) -> None:
        if not fields:
            return
        _columns(fields, _RUN_COLUMNS)
        columns = ", ".join(f"{k} = ?" for k in fields)
        with self._tx() as conn:
            conn.execute(f"UPDATE rd_runs SET {columns} WHERE id = ?", (*fields.values(), run_id))  # noqa: S608 - fixed column names

    def run(self, run_id: str) -> dict[str, Any] | None:
        rows = self._read("SELECT * FROM rd_runs WHERE id = ?", (run_id,))
        return dict(rows[0]) if rows else None

    def runs_of(self, actor: str, limit: int = 20) -> list[dict[str, Any]]:
        return [
            dict(r)
            for r in self._read(
                "SELECT * FROM rd_runs WHERE actor = ? ORDER BY created_at DESC LIMIT ?", (actor, limit)
            )
        ]

    # --- candidates ------------------------------------------------------------------------------------------
    def insert_candidate(self, row: dict[str, Any]) -> bool:
        """False when the same (document, revision, triple) is already stored — a re-run never duplicates."""
        with self._tx() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO rd_candidates (id, run_id, source_doc_id, source_revision, source_status, triple_key, "
                "subject_json, predicate, object_json, section, start_offset, end_offset, excerpt, excerpt_hash, confidence, "
                "method, certainty, explanation, model_provider, model_version, prompt_version, review_state, "
                "supersedes_candidate, revision, created_at, updated_at) VALUES (:id, :run_id, :source_doc_id, "
                ":source_revision, :source_status, :triple_key, :subject_json, :predicate, :object_json, :section, "
                ":start_offset, :end_offset, :excerpt, :excerpt_hash, :confidence, :method, :certainty, :explanation, "
                ":model_provider, :model_version, :prompt_version, 'pending_review', :supersedes_candidate, 1, "
                ":created_at, :created_at)",
                row,
            )
            return cursor.rowcount == 1

    def candidate(self, candidate_id: str) -> dict[str, Any] | None:
        rows = self._read("SELECT * FROM rd_candidates WHERE id = ?", (candidate_id,))
        return dict(rows[0]) if rows else None

    def candidates(self) -> list[dict[str, Any]]:
        return [
            dict(r)
            for r in self._read("SELECT * FROM rd_candidates ORDER BY source_doc_id, start_offset, id")
        ]

    def latest_for(self, source_doc_id: str, triple_key: str) -> dict[str, Any] | None:
        rows = self._read(
            "SELECT * FROM rd_candidates WHERE source_doc_id = ? AND triple_key = ? ORDER BY created_at DESC LIMIT 1",
            (source_doc_id, triple_key),
        )
        return dict(rows[0]) if rows else None

    def update_candidate(self, candidate_id: str, expected_revision: int, **fields: Any) -> bool:
        _columns(fields, _CANDIDATE_COLUMNS)
        columns = ", ".join(f"{k} = ?" for k in fields)
        with self._tx() as conn:
            cursor = conn.execute(
                f"UPDATE rd_candidates SET {columns}, revision = revision + 1, updated_at = ? "  # noqa: S608 - fixed columns
                "WHERE id = ? AND revision = ?",
                (*fields.values(), time.time(), candidate_id, expected_revision),
            )
            return cursor.rowcount == 1

    # --- negatives, events, suppressions ---------------------------------------------------------------------
    def insert_negative(self, row: dict[str, Any]) -> bool:
        with self._tx() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO rd_negatives (run_id, source_doc_id, source_revision, triple_key, predicate, "
                "subject_json, object_json, excerpt, start_offset, end_offset, created_at) VALUES (:run_id, "
                ":source_doc_id, :source_revision, :triple_key, :predicate, :subject_json, :object_json, :excerpt, "
                ":start_offset, :end_offset, :created_at)",
                row,
            )
            return cursor.rowcount == 1

    def negatives(self) -> list[dict[str, Any]]:
        return [
            dict(r) for r in self._read("SELECT * FROM rd_negatives ORDER BY source_doc_id, start_offset")
        ]

    def add_event(self, candidate_id: str, **fields: Any) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO rd_events (candidate_id, actor, action, before_json, after_json, reason, request_id, "
                "source_revision, created_at) VALUES (?, :actor, :action, :before_json, :after_json, :reason, :request_id, "
                ":source_revision, :created_at)".replace("?", ":candidate_id"),
                {"candidate_id": candidate_id, **fields},
            )

    def events(self, candidate_id: str) -> list[dict[str, Any]]:
        return [
            dict(r)
            for r in self._read("SELECT * FROM rd_events WHERE candidate_id = ? ORDER BY id", (candidate_id,))
        ]

    def suppress(
        self, source_doc_id: str, triple_key: str, candidate_id: str, actor: str, now: float
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO rd_suppressions (source_doc_id, triple_key, candidate_id, actor, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (source_doc_id, triple_key, candidate_id, actor, now),
            )

    def suppressed(self, source_doc_id: str, triple_key: str) -> bool:
        return bool(
            self._read(
                "SELECT 1 FROM rd_suppressions WHERE source_doc_id = ? AND triple_key = ?",
                (source_doc_id, triple_key),
            )
        )
