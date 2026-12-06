"""Idempotency keys of the M13 draft proposals (A3).

The key is derived by the SERVER from the request (actor, skill id@version, normalized question, chosen documents,
index generation) — a client cannot pick or replay it. The same request twice reuses the open proposal instead of
creating a second one. One small table in `app_state.sqlite3`, created with `CREATE TABLE IF NOT EXISTS`; a rollback of
M13 simply stops reading it.

A reservation is atomic (`INSERT OR IGNORE` on the primary key): of two simultaneous identical requests only one
creates the proposal; the other is told that it is being prepared. A reservation left behind by a crash expires.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

PENDING = ""
PENDING_TTL = timedelta(minutes=10)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS m13_proposal_keys (
    actor TEXT NOT NULL,
    key TEXT NOT NULL,
    proposal_id TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (actor, key)
)
"""


def request_key(*, skill: str, version: str, question: str, documents: list[str], generation: str) -> str:
    normalized = " ".join(question.casefold().split())
    material = "\x00".join([f"{skill}@{version}", normalized, ",".join(sorted(documents)), generation])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class ProposalKeyStore:
    def __init__(self, path: Path | str) -> None:
        self._path = str(path)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.execute(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path, timeout=5.0)

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)

    def reserve(self, actor: str, key: str) -> str | None:
        """None: the caller owns the key and must `bind` or `release` it. A string: the proposal id already bound to
        the key, or PENDING while another request is preparing it."""
        now = self._now()
        with self._lock, self._connect() as conn:
            inserted = conn.execute(
                "INSERT OR IGNORE INTO m13_proposal_keys (actor, key, proposal_id, updated_at) VALUES (?, ?, ?, ?)",
                (actor, key, PENDING, now.isoformat()),
            ).rowcount
            if inserted:
                return None
            row = conn.execute(
                "SELECT proposal_id, updated_at FROM m13_proposal_keys WHERE actor = ? AND key = ?",
                (actor, key),
            ).fetchone()
            if row is None:
                return None
            proposal_id, updated_at = str(row[0]), datetime.fromisoformat(str(row[1]))
            if proposal_id == PENDING and now - updated_at > PENDING_TTL:
                conn.execute(
                    "UPDATE m13_proposal_keys SET updated_at = ? WHERE actor = ? AND key = ?",
                    (now.isoformat(), actor, key),
                )
                return None  # a crashed reservation: take it over
            return proposal_id

    def take_over(self, actor: str, key: str) -> None:
        """The bound proposal is closed (applied, rejected, invalidated): the next proposal may take the key."""
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE m13_proposal_keys SET proposal_id = ?, updated_at = ? WHERE actor = ? AND key = ?",
                (PENDING, self._now().isoformat(), actor, key),
            )

    def bind(self, actor: str, key: str, proposal_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE m13_proposal_keys SET proposal_id = ?, updated_at = ? WHERE actor = ? AND key = ?",
                (proposal_id, self._now().isoformat(), actor, key),
            )

    def release(self, actor: str, key: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "DELETE FROM m13_proposal_keys WHERE actor = ? AND key = ? AND proposal_id = ?",
                (actor, key, PENDING),
            )
