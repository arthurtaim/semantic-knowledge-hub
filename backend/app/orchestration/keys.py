"""Idempotency keys of the M13 draft proposals (A3; cancellation-safe since M13.1 R1 / DEF-M13-002).

The key is derived by the SERVER from the request (actor, skill id@version, normalized question, chosen documents,
index generation) — a client cannot pick or replay it. The same request twice reuses the open proposal instead of
creating a second one.

Two layers, both in `app_state.sqlite3` (additive schema, created/extended in place; a rollback to M13 ignores the new
columns):

1. **The proposal row carries its key** (`ai_proposals.request_key`, written in the SAME insert as the proposal) and a
   partial UNIQUE index keeps at most one OPEN proposal per (actor, key). This is the correctness guarantee: a proposal
   saved by a request that was then cancelled, crashed or lost its HTTP response is found by the next identical request;
   two writers can never both keep an open proposal.
2. **A lease in `m13_proposal_keys`** only avoids paying for parallel identical drafts (one model call, the twins are
   told it is being prepared). A reservation has an OWNER token: only its owner binds or releases it; an abandoned one
   expires after `lease` — the workflow budget plus a bounded margin, because no reservation can legitimately outlive
   the workflow that made it. Rows written by M13 (no owner) keep working: a bound key keeps its proposal, an old
   reservation expires.

Cancellation: the reservation runs in a worker thread; if the request is cancelled while the thread is inside, the
thread is never interrupted (SQLite stays atomic) and the reservation it made is released AFTER it finished
(`reserve_async`). Binding and releasing after the draft are submitted to the same small executor and never awaited
by a request that may itself be cancelled (`bind_later`, `release_later`): correctness does not depend on them.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import sqlite3
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger("skh.orchestration")

PENDING = ""
PENDING_TTL = timedelta(
    minutes=2
)  # the default lease when no workflow budget is given (never above the M13 maximum)
LEASE_MARGIN_SECONDS = (
    30.0  # technical completion after the budget: finishing a started SQLite write, the answer
)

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


def lease_for(wall_seconds: float) -> timedelta:
    return timedelta(seconds=wall_seconds + LEASE_MARGIN_SECONDS)


class ProposalKeyStore:
    def __init__(self, path: Path | str, *, lease: timedelta = PENDING_TTL) -> None:
        self._path = str(path)
        self._lock = threading.Lock()
        self.lease = lease
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="m13-keys")
        self._background: set[Future[Any]] = set()
        self._background_lock = threading.Lock()
        with self._connect() as conn:
            conn.execute(_SCHEMA)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(m13_proposal_keys)")}
            if "owner" not in columns:  # additive (M13.1): rows written by M13 read as owner ''
                conn.execute("ALTER TABLE m13_proposal_keys ADD COLUMN owner TEXT NOT NULL DEFAULT ''")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path, timeout=5.0, isolation_level=None)

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)

    # --- synchronous operations (one short transaction each) ------------------------------------------------------
    def reserve(self, actor: str, key: str, owner: str = "", replace: str | None = None) -> str | None:
        """None: `owner` holds the reservation and must `bind` or `release` it. PENDING: another live reservation.
        Any other string: the proposal id bound to the key — call again with `replace=<that id>` once it is known to
        be closed (compare-and-set: a key bound meanwhile to a newer proposal is never taken over). An empty `owner`
        is the anonymous M13 caller: it never re-owns a pending reservation."""
        now = self._now()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                result = self._reserve(conn, actor, key, owner, replace, now)
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return result

    def _reserve(
        self, conn: sqlite3.Connection, actor: str, key: str, owner: str, replace: str | None, now: datetime
    ) -> str | None:
        inserted = conn.execute(
            "INSERT OR IGNORE INTO m13_proposal_keys (actor, key, proposal_id, updated_at, owner) VALUES (?, ?, ?, ?, ?)",
            (actor, key, PENDING, now.isoformat(), owner),
        ).rowcount
        if inserted:
            return None
        row = conn.execute(
            "SELECT proposal_id, updated_at, owner FROM m13_proposal_keys WHERE actor = ? AND key = ?",
            (actor, key),
        ).fetchone()
        if row is None:
            return None
        proposal_id, updated_at, holder = str(row[0]), datetime.fromisoformat(str(row[1])), str(row[2])
        if proposal_id == PENDING:
            if owner and holder == owner:
                return None
            if now - updated_at <= self.lease:
                return PENDING
            taken = conn.execute(  # an abandoned reservation: take it over from exactly that holder
                "UPDATE m13_proposal_keys SET owner = ?, updated_at = ? "
                "WHERE actor = ? AND key = ? AND proposal_id = ? AND owner = ?",
                (owner, now.isoformat(), actor, key, PENDING, holder),
            ).rowcount
            return None if taken else PENDING
        if replace is not None and proposal_id == replace:
            taken = conn.execute(
                "UPDATE m13_proposal_keys SET proposal_id = ?, owner = ?, updated_at = ? "
                "WHERE actor = ? AND key = ? AND proposal_id = ?",
                (PENDING, owner, now.isoformat(), actor, key, replace),
            ).rowcount
            return None if taken else proposal_id
        return proposal_id

    def take_over(self, actor: str, key: str) -> None:
        """M13 API (anonymous): the bound proposal is closed, the next proposal may take the key."""
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE m13_proposal_keys SET proposal_id = ?, owner = '', updated_at = ? WHERE actor = ? AND key = ?",
                (PENDING, self._now().isoformat(), actor, key),
            )

    def bind(self, actor: str, key: str, proposal_id: str, owner: str = "") -> bool:
        """Only the owner of the pending reservation binds it; False when it is no longer theirs."""
        with self._lock, self._connect() as conn:
            changed = conn.execute(
                "UPDATE m13_proposal_keys SET proposal_id = ?, owner = '', updated_at = ? "
                "WHERE actor = ? AND key = ? AND proposal_id = ? AND owner = ?",
                (proposal_id, self._now().isoformat(), actor, key, PENDING, owner),
            ).rowcount
        return bool(changed)

    def release(self, actor: str, key: str, owner: str = "") -> bool:
        """Frees the caller's OWN pending reservation; never another owner's and never a bound proposal."""
        with self._lock, self._connect() as conn:
            changed = conn.execute(
                "DELETE FROM m13_proposal_keys WHERE actor = ? AND key = ? AND proposal_id = ? AND owner = ?",
                (actor, key, PENDING, owner),
            ).rowcount
        return bool(changed)

    # --- cancellation-safe wrappers for the event loop ------------------------------------------------------------
    def _submit(self, fn: Any, *args: Any) -> Future[Any]:
        future = self._executor.submit(fn, *args)
        with self._background_lock:
            self._background.add(future)
        future.add_done_callback(self._forget)
        return future

    def _forget(self, future: Future[Any]) -> None:
        with self._background_lock:
            self._background.discard(future)
        if not future.cancelled() and future.exception() is not None:
            logger.warning("proposal key: background write failed (%s)", type(future.exception()).__name__)

    async def reserve_async(self, actor: str, key: str, owner: str, replace: str | None = None) -> str | None:
        """`reserve` in a worker thread. Cancelled while the thread is inside: the thread finishes its transaction and
        whatever it reserved for `owner` is released right after (never before — no orphan, no race). Every
        interleaving is decided under one lock: the thread releases if it finishes after the cancel, the request
        releases if the thread finished before it."""
        guard = threading.Lock()
        state: dict[str, Any] = {"abandoned": False, "finished": False, "result": None}

        def task() -> str | None:
            result = self.reserve(actor, key, owner, replace)
            with guard:
                state["finished"], state["result"] = True, result
                abandoned = state["abandoned"]
            if abandoned and result is None:
                self.release(actor, key, owner)
            return result

        future = self._submit(task)
        try:
            return await asyncio.wrap_future(future)
        except asyncio.CancelledError:
            with guard:
                state["abandoned"] = True
                finished, result = state["finished"], state["result"]
            if finished and result is None:
                self.release_later(actor, key, owner)
            raise

    def release_later(self, actor: str, key: str, owner: str) -> None:
        self._submit(self.release, actor, key, owner)

    def bind_later(self, actor: str, key: str, owner: str, proposal_id: str) -> None:
        self._submit(self.bind, actor, key, proposal_id, owner)

    def drain(self, timeout: float = 10.0) -> None:
        """Waits for the background writes (tests, shutdown)."""
        while True:
            with self._background_lock:
                pending = set(self._background)
            if not pending:
                return
            _done, not_done = wait_futures(pending, timeout=timeout)
            if not_done:
                raise TimeoutError("proposal key writes did not finish")

    def close(self) -> None:
        self.drain()
        self._executor.shutdown(wait=True)
