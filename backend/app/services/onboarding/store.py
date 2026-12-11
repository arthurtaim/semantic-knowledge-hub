"""Staged onboarding batches in the app-state SQLite (M8). Extracted TEXT only (no raw files, no file names as paths),
bound to the server-side actor, with a TTL; every item has a revision (optimistic concurrency) and a durable outcome.

Bounded (DEF-08): the text is stored once (`content`; the analysis keeps only a preview window), every batch carries
its `staged_bytes`, an insert is refused atomically past the per-user / global quota, a closed batch keeps no text
(and `secure_delete` overwrites it in the file), and closed batches are deleted after the retention. SQLite reuses
the freed pages; the file itself shrinks only by an offline VACUUM (docs/KNOWLEDGE_ONBOARDING.md)."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.domain.safety import mask_sensitive
from app.domain.schema import DECLARABLE_RELATIONS, OPTIONAL_FIELDS, REQUIRED_FIELDS

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS onboarding_batches (id TEXT PRIMARY KEY, actor TEXT NOT NULL, source_kind TEXT NOT "
    "NULL, state TEXT NOT NULL, file_count INTEGER NOT NULL, bytes_total INTEGER NOT NULL, upload_hash TEXT NOT NULL, "
    "revision INTEGER NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, expires_ts REAL NOT NULL, "
    "staged_bytes INTEGER NOT NULL DEFAULT 0)",
    "CREATE INDEX IF NOT EXISTS onboarding_batches_actor ON onboarding_batches (actor, created_at)",
    "CREATE TABLE IF NOT EXISTS onboarding_items (id TEXT NOT NULL, batch_id TEXT NOT NULL, ord INTEGER NOT NULL, "
    "path TEXT NOT NULL, size INTEGER NOT NULL, checksum TEXT NOT NULL, media_type TEXT NOT NULL, parser TEXT NOT "
    "NULL, parse_status TEXT NOT NULL, analysis_json TEXT NOT NULL, content TEXT, decisions_json TEXT NOT NULL, "
    "ai_json TEXT NOT NULL, revision INTEGER NOT NULL, outcome_json TEXT, raw BLOB, PRIMARY KEY (batch_id, id))",
    "CREATE TABLE IF NOT EXISTS onboarding_confirmations (batch_id TEXT NOT NULL, key TEXT NOT NULL, request_hash "
    "TEXT NOT NULL, result_json TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (batch_id, key))",
    # semantic import: the batch's AI analysis (one row per batch) — its state, counters, the batch review's verdicts
    # (quotes of the files: dropped when the batch closes) and the person's merge decisions
    "CREATE TABLE IF NOT EXISTS onboarding_ai_runs (batch_id TEXT PRIMARY KEY, actor TEXT NOT NULL, mode TEXT NOT "
    "NULL, state TEXT NOT NULL, phase TEXT NOT NULL, stats_json TEXT NOT NULL DEFAULT '{}', review_json TEXT NOT NULL "
    "DEFAULT '{}', decisions_json TEXT NOT NULL DEFAULT '{}', started_at TEXT, updated_at TEXT, finished_at TEXT)",
)
_RUN_COLUMNS = frozenset(
    {
        "mode",
        "state",
        "phase",
        "stats_json",
        "review_json",
        "decisions_json",
        "started_at",
        "updated_at",
        "finished_at",
    }
)


class StagingQuotaError(Exception):
    """An insert past the per-user (`scope="user"`) or global (`scope="total"`) staging quota; nothing was stored."""

    def __init__(self, scope: str, used: int, limit: int, size: int) -> None:
        super().__init__(scope)
        self.scope, self.used, self.limit, self.size = scope, used, limit, size


# every item column but the kept bytes of a failed file (`raw`, up to the file budget): lists never load those
_ITEM_COLUMNS = (
    "id, batch_id, ord, path, size, checksum, media_type, parser, parse_status, analysis_json, content, "
    "decisions_json, ai_json, revision, outcome_json, raw IS NOT NULL AS has_raw"
)


def staged_size(items: list[dict[str, Any]]) -> int:
    """Bytes a batch keeps in staging: its text, its analysis and the kept bytes of failed files (the quota)."""
    return sum(
        len((i.get("content") or "").encode())
        + len(str(i.get("analysis_json") or "").encode())
        + len(i.get("raw") or b"")
        for i in items
    )


def _migrate(conn: sqlite3.Connection) -> None:
    """Additive: `staged_bytes` on a database created before DEF-08, backfilled once for the batches still open."""
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(onboarding_batches)")}
    if "staged_bytes" not in columns:
        conn.execute("ALTER TABLE onboarding_batches ADD COLUMN staged_bytes INTEGER NOT NULL DEFAULT 0")
        conn.execute(
            "UPDATE onboarding_batches SET staged_bytes = COALESCE((SELECT SUM(COALESCE(LENGTH(CAST(i.content AS "
            "BLOB)), 0) + LENGTH(CAST(i.analysis_json AS BLOB))) FROM onboarding_items i WHERE i.batch_id = "
            "onboarding_batches.id), 0) WHERE state NOT IN ('rejected', 'expired')"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS onboarding_batches_expiry ON onboarding_batches (state, expires_ts)"
    )
    if "source_ready" not in columns:  # «Готовая документация» (batch approval): off for every existing batch
        conn.execute("ALTER TABLE onboarding_batches ADD COLUMN source_ready INTEGER NOT NULL DEFAULT 0")
    if "raw" not in {r["name"] for r in conn.execute("PRAGMA table_info(onboarding_items)")}:
        conn.execute(
            "ALTER TABLE onboarding_items ADD COLUMN raw BLOB"
        )  # DEF-15: bytes of a retryable failure


class OnboardingStore:
    def __init__(self, path: Path | str) -> None:
        self._lock = threading.Lock()
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # dropped staged text is overwritten, not left in free pages of the file (cancel / TTL / purge, DEF-05)
        self._conn.execute("PRAGMA secure_delete = ON")
        with self._conn:
            for statement in _SCHEMA:
                self._conn.execute(statement)
            _migrate(self._conn)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock, self._conn:
            yield self._conn

    # --- batches ---------------------------------------------------------------------------------------------
    def insert_batch(
        self,
        batch: dict[str, Any],
        items: list[dict[str, Any]],
        *,
        user_quota: int | None = None,
        total_quota: int | None = None,
    ) -> None:
        """The batch and all its items in ONE transaction: a crash mid-analysis leaves no half batch. The quotas are
        checked inside the same transaction (two uploads at once cannot both slip under them)."""
        size = staged_size(items)
        with self._tx() as conn:
            used_user, used_total = self._usage(conn, str(batch["actor"]))
            if user_quota is not None and used_user + size > user_quota:
                raise StagingQuotaError("user", used_user, user_quota, size)
            if total_quota is not None and used_total + size > total_quota:
                raise StagingQuotaError("total", used_total, total_quota, size)
            conn.execute(
                "INSERT INTO onboarding_batches (id, actor, source_kind, state, file_count, bytes_total, upload_hash, "
                "revision, created_at, expires_at, expires_ts, staged_bytes, source_ready) VALUES (:id, :actor, :source_kind, "
                ":state, :file_count, :bytes_total, :upload_hash, :revision, :created_at, :expires_at, :expires_ts, "
                ":staged_bytes, :source_ready)",
                {"source_ready": 0, **batch, "staged_bytes": size},
            )
            conn.executemany(
                "INSERT INTO onboarding_items (id, batch_id, ord, path, size, checksum, media_type, parser, "
                "parse_status, analysis_json, content, decisions_json, ai_json, revision, outcome_json, raw) VALUES "
                "(:id, :batch_id, :ord, :path, :size, :checksum, :media_type, :parser, :parse_status, :analysis_json, "
                ":content, :decisions_json, :ai_json, :revision, :outcome_json, :raw)",
                [{"raw": None, **i} for i in items],
            )

    @staticmethod
    def _usage(conn: sqlite3.Connection, actor: str) -> tuple[int, int]:
        row = conn.execute(
            "SELECT COALESCE(SUM(CASE WHEN actor = ? THEN staged_bytes END), 0) AS mine, "
            "COALESCE(SUM(staged_bytes), 0) AS total FROM onboarding_batches WHERE state NOT IN ('rejected', 'expired')",
            (actor,),
        ).fetchone()
        return int(row["mine"]), int(row["total"])

    def staged_usage(self, actor: str) -> tuple[int, int]:
        """(bytes staged by this actor, bytes staged by everyone) in batches still open."""
        with self._lock:
            return self._usage(self._conn, actor)

    def purge(self, before_ts: float) -> int:
        """Deletes CLOSED batches (cancelled / expired) whose TTL ended before `before_ts` — rows, items and stored
        confirm results. Open batches (resume, idempotent retry) are never touched."""
        with self._tx() as conn:
            ids = [
                r["id"]
                for r in conn.execute(
                    "SELECT id FROM onboarding_batches WHERE state IN ('rejected', 'expired') AND expires_ts < ?",
                    (before_ts,),
                )
            ]
            for batch_id in ids:
                conn.execute("DELETE FROM onboarding_items WHERE batch_id = ?", (batch_id,))
                conn.execute("DELETE FROM onboarding_confirmations WHERE batch_id = ?", (batch_id,))
                conn.execute("DELETE FROM onboarding_ai_runs WHERE batch_id = ?", (batch_id,))
                conn.execute("DELETE FROM onboarding_batches WHERE id = ?", (batch_id,))
            return len(ids)

    def batch(self, batch_id: str) -> sqlite3.Row | None:
        with self._lock:
            row: sqlite3.Row | None = self._conn.execute(
                "SELECT * FROM onboarding_batches WHERE id = ?", (batch_id,)
            ).fetchone()
            return row

    def batches_of(self, actor: str, limit: int = 20) -> list[sqlite3.Row]:
        with self._lock:
            return list(
                self._conn.execute(
                    "SELECT * FROM onboarding_batches WHERE actor = ? ORDER BY created_at DESC LIMIT ?",
                    (actor, limit),
                )
            )

    def set_batch(self, batch_id: str, *, state: str | None = None, bump: bool = True) -> int:
        """Change the state and/or bump the revision; returns the new revision."""
        with self._tx() as conn:
            if state is not None:
                conn.execute("UPDATE onboarding_batches SET state = ? WHERE id = ?", (state, batch_id))
            if bump:
                conn.execute(
                    "UPDATE onboarding_batches SET revision = revision + 1 WHERE id = ?", (batch_id,)
                )
            row = conn.execute("SELECT revision FROM onboarding_batches WHERE id = ?", (batch_id,)).fetchone()
            return int(row["revision"]) if row else 0

    def expire(self, now_ts: float) -> int:
        """Batches past their TTL become `expired` and lose their staged text (no reads after expiry)."""
        with self._tx() as conn:
            ids = [
                r["id"]
                for r in conn.execute(
                    "SELECT id FROM onboarding_batches WHERE expires_ts <= ? AND state NOT IN ('expired')",
                    (now_ts,),
                )
            ]
            for batch_id in ids:
                conn.execute(
                    "UPDATE onboarding_batches SET state = 'expired', staged_bytes = 0 WHERE id = ?",
                    (batch_id,),
                )
                _scrub_items(conn, batch_id)
            return len(ids)

    def drop_content(self, batch_id: str) -> None:
        with self._tx() as conn:
            conn.execute("UPDATE onboarding_batches SET staged_bytes = 0 WHERE id = ?", (batch_id,))
            _scrub_items(conn, batch_id)

    def close_batch(self, batch_id: str, state: str) -> None:
        """Cancel: the state and the dropped staged text in ONE transaction (a running confirm sees both or none)."""
        with self._tx() as conn:
            conn.execute(
                "UPDATE onboarding_batches SET state = ?, revision = revision + 1, staged_bytes = 0 WHERE id = ?",
                (state, batch_id),
            )
            _scrub_items(conn, batch_id)

    # --- items -----------------------------------------------------------------------------------------------
    def items(self, batch_id: str) -> list[sqlite3.Row]:
        with self._lock:
            return list(
                self._conn.execute(
                    f"SELECT {_ITEM_COLUMNS} FROM onboarding_items WHERE batch_id = ? ORDER BY ord",  # noqa: S608
                    (batch_id,),
                )
            )

    def item(self, batch_id: str, item_id: str) -> sqlite3.Row | None:
        with self._lock:
            row: sqlite3.Row | None = self._conn.execute(
                f"SELECT {_ITEM_COLUMNS} FROM onboarding_items WHERE batch_id = ? AND id = ?",  # noqa: S608
                (batch_id, item_id),
            ).fetchone()
            return row

    def raw(self, batch_id: str, item_id: str) -> bytes | None:
        """The kept bytes of a failed file (retry of parsing, DEF-15); None once parsed, closed or never kept."""
        with self._lock:
            row = self._conn.execute(
                "SELECT raw FROM onboarding_items WHERE batch_id = ? AND id = ?", (batch_id, item_id)
            ).fetchone()
            return bytes(row["raw"]) if row is not None and row["raw"] is not None else None

    def replace_item(
        self, batch_id: str, item_id: str, expected_revision: int, fields: dict[str, Any]
    ) -> bool:
        """A re-parsed file (DEF-15): compare-and-set on the item revision, the item AND batch revisions bump, and
        the batch's `staged_bytes` follows the new text / analysis / dropped bytes — one transaction."""
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._tx() as conn:
            old = conn.execute(
                "SELECT content, analysis_json, raw FROM onboarding_items WHERE batch_id = ? AND id = ?",
                (batch_id, item_id),
            ).fetchone()
            cursor = conn.execute(
                f"UPDATE onboarding_items SET {sets}, revision = revision + 1 "  # noqa: S608
                "WHERE batch_id = ? AND id = ? AND revision = ? AND EXISTS (SELECT 1 FROM onboarding_batches b "
                "WHERE b.id = onboarding_items.batch_id AND b.state NOT IN ('rejected', 'expired'))",
                (*fields.values(), batch_id, item_id, expected_revision),
            )
            if old is None or cursor.rowcount != 1:  # stale, or the batch was closed meanwhile
                return False
            delta = staged_size([{**dict(old), **fields}]) - staged_size([dict(old)])
            conn.execute(
                "UPDATE onboarding_batches SET revision = revision + 1, staged_bytes = MAX(0, staged_bytes + ?) "
                "WHERE id = ?",
                (delta, batch_id),
            )
            return True

    def update_item(self, batch_id: str, item_id: str, expected_revision: int, **fields: Any) -> bool:
        """Compare-and-set on the item revision; bumps the item AND the batch revision. False: stale."""
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._tx() as conn:
            cursor = conn.execute(
                f"UPDATE onboarding_items SET {sets}{', ' if sets else ''}revision = revision + 1 "  # noqa: S608
                "WHERE batch_id = ? AND id = ? AND revision = ?",
                (*fields.values(), batch_id, item_id, expected_revision),
            )
            if cursor.rowcount != 1:
                return False
            conn.execute("UPDATE onboarding_batches SET revision = revision + 1 WHERE id = ?", (batch_id,))
            return True

    def update_items(self, batch_id: str, changes: list[tuple[str, int, str]]) -> bool:
        """(item_id, expected_revision, decisions_json) for MANY items in ONE transaction: all or none (a stale item
        refuses the whole change). Bumps each item and the batch revision once."""
        with self._tx() as conn:
            for item_id, expected, decisions_json in changes:
                cursor = conn.execute(
                    "UPDATE onboarding_items SET decisions_json = ?, revision = revision + 1 WHERE batch_id = ? AND "
                    "id = ? AND revision = ?",
                    (decisions_json, batch_id, item_id, expected),
                )
                if cursor.rowcount != 1:
                    conn.rollback()
                    return False
            if changes:
                conn.execute(
                    "UPDATE onboarding_batches SET revision = revision + 1 WHERE id = ?", (batch_id,)
                )
            return True

    def set_source_ready(self, batch_id: str, value: bool, expected_revision: int) -> bool:
        """«Готовая документация» on / off (compare-and-set on the batch revision, which it bumps)."""
        with self._tx() as conn:
            cursor = conn.execute(
                "UPDATE onboarding_batches SET source_ready = ?, revision = revision + 1 WHERE id = ? AND revision = ?",
                (1 if value else 0, batch_id, expected_revision),
            )
            return cursor.rowcount == 1

    def set_ai(self, batch_id: str, item_id: str, ai: dict[str, Any]) -> None:
        """Model suggestions of an item (never its decisions: the item revision does not move)."""
        with self._tx() as conn:
            conn.execute(
                "UPDATE onboarding_items SET ai_json = ? WHERE batch_id = ? AND id = ?",
                (json.dumps(ai, ensure_ascii=False, default=str), batch_id, item_id),
            )

    def set_outcome(self, batch_id: str, item_id: str, outcome: dict[str, Any]) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE onboarding_items SET outcome_json = ? WHERE batch_id = ? AND id = ?",
                (json.dumps(outcome, ensure_ascii=False), batch_id, item_id),
            )

    # --- the AI analysis of a batch (semantic import) ------------------------------------------------------------
    def run(self, batch_id: str) -> sqlite3.Row | None:
        with self._lock:
            row: sqlite3.Row | None = self._conn.execute(
                "SELECT * FROM onboarding_ai_runs WHERE batch_id = ?", (batch_id,)
            ).fetchone()
            return row

    def put_run(self, batch_id: str, actor: str, **fields: Any) -> None:
        """Insert the batch's run row, or update the given columns of an existing one."""
        unknown = set(fields) - _RUN_COLUMNS
        if unknown:
            raise ValueError(f"unknown run columns: {sorted(unknown)}")
        with self._tx() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO onboarding_ai_runs (batch_id, actor, mode, state, phase) VALUES "
                "(?, ?, 'basic', 'idle', 'profiles')",
                (batch_id, actor),
            )
            if fields:
                sets = ", ".join(f"{k} = ?" for k in fields)
                conn.execute(
                    f"UPDATE onboarding_ai_runs SET {sets} WHERE batch_id = ?",  # noqa: S608 (whitelisted columns)
                    (*fields.values(), batch_id),
                )

    # --- confirmations (idempotency) -------------------------------------------------------------------------
    def confirmation(self, batch_id: str, key: str) -> sqlite3.Row | None:
        with self._lock:
            row: sqlite3.Row | None = self._conn.execute(
                "SELECT * FROM onboarding_confirmations WHERE batch_id = ? AND key = ?", (batch_id, key)
            ).fetchone()
            return row

    def put_confirmation(
        self, batch_id: str, key: str, request_hash: str, result: dict[str, Any], now: str
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO onboarding_confirmations (batch_id, key, request_hash, result_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (batch_id, key, request_hash, json.dumps(result, ensure_ascii=False, default=str), now),
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()


_KEPT_FIELDS = ("title", "type", "template_id")

# A closed batch keeps WHAT a diagnostic said in server vocabulary only (R-4 / DEF-05): its severity, its code word
# and a schema field name. The live message may echo values of the file (an invalid relation target, an unknown
# relation type or entity kind, unknown entity fields) and is replaced; a "field" that is not a schema field name
# (e.g. an unknown YAML key) and a code that is not a code word are dropped as well — defence in depth.
_SEVERITIES = frozenset({"error", "warning", "info"})
_CODE_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_FIELD_RE = re.compile(r"(?P<root>[a-z_]{1,40})(?:\[\d{1,4}\])?(?:\.(?P<sub>[a-z_]{1,40}))?")
_SCHEMA_FIELDS = frozenset({*REQUIRED_FIELDS, *OPTIONAL_FIELDS, "template_id"})
_SUB_FIELDS = frozenset({*DECLARABLE_RELATIONS, "aliases"})


def _kept_field(value: Any) -> str | None:
    match = _FIELD_RE.fullmatch(value) if isinstance(value, str) else None
    if match is None or match["root"] not in _SCHEMA_FIELDS:
        return None
    return value if match["sub"] is None or match["sub"] in _SUB_FIELDS else None


def _closed_diagnostic(diagnostic: dict[str, Any]) -> dict[str, Any]:
    code = str(diagnostic.get("code") or "")
    code = code if _CODE_RE.fullmatch(code) else "diagnostic"
    severity = diagnostic.get("severity")
    return {
        "severity": severity if severity in _SEVERITIES else "info",
        "code": code,
        "message": f"Замечание «{code}»: подробности удалены вместе с текстом файла (пакет закрыт).",
        "field": _kept_field(diagnostic.get("field")),
    }


def _masked(value: Any) -> Any:
    """A kept value (path, title, a duplicate notice) with every likely secret / personal identifier replaced."""
    return mask_sensitive(value)[0] if isinstance(value, str) else value


def _scrub(analysis: dict[str, Any]) -> dict[str, Any]:
    """What a CLOSED batch keeps: paths, titles, ids, statuses, counts and outcomes. The staged text, its preview,
    the diff against a document, every quote of the file, the details of every diagnostic and model suggestions are
    dropped; a likely secret in a kept title or duplicate notice is masked."""
    for key in ("body", "body_preview", "preview_html", "diff", "diff_stats"):
        analysis.pop(key, None)
    analysis["fields"] = [
        {**f, "value": _masked(f.get("value")), "evidence": []}
        for f in analysis.get("fields") or []
        if f.get("field") in _KEPT_FIELDS
    ]
    if "title" in analysis:
        analysis["title"] = _masked(analysis["title"])
    analysis["diagnostics"] = [
        _closed_diagnostic(d) for d in analysis.get("diagnostics") or [] if isinstance(d, dict)
    ]
    for dup in analysis.get("duplicates") or []:
        dup["message"] = _masked(dup.get("message"))  # «Точная копия «<path>»»
    for link in analysis.get("links") or []:
        if isinstance(link.get("evidence"), dict):
            evidence = link["evidence"]
            link["evidence"] = {
                **evidence,
                "snippet": "",
                "line": None,
                "file": _masked(evidence.get("file")),
            }
    # M10 relation hypotheses quote whole sentences of the file (and of the files that deny them): DEF-05
    for rel in analysis.get("relations") or []:
        rel["excerpt"] = ""
        rel["explanation"] = ""
        rel["section"] = None
        rel["conflicts"] = [
            {"path": _masked(c.get("path")), "excerpt": ""} for c in rel.get("conflicts") or []
        ]
    return analysis


_KEPT_DECISIONS = ("excluded", "operation", "reviewed", "selected_links", "selected_relations")


def _scrub_decisions(decisions: dict[str, Any]) -> dict[str, Any]:
    """The person's decisions a closed batch keeps: what happened to the file (excluded / reviewed / operation /
    selections) and its title, type and template. An accepted model suggestion (a summary is a verbatim quote of the
    file), the other edited fields and the reasons for contradicted relations are dropped (R-4)."""
    kept = {k: decisions[k] for k in _KEPT_DECISIONS if k in decisions}
    fields = decisions.get("fields")
    if isinstance(fields, dict):
        kept["fields"] = {k: _masked(v) for k, v in fields.items() if k in _KEPT_FIELDS}
    return kept


def _scrub_items(conn: sqlite3.Connection, batch_id: str) -> None:
    """The file NAME (`path`) is kept until the purge — the closed batch still says which file became which draft —
    but a likely secret / personal identifier in it is masked (R-4; DEF-06 already kept such a file out of drafts)."""
    # the batch review quotes the files and names their contents: dropped with the text (the counters stay)
    conn.execute(
        "UPDATE onboarding_ai_runs SET review_json = '{}', state = CASE WHEN state IN ('running', 'pausing') THEN "
        "'cancelled' ELSE state END WHERE batch_id = ?",
        (batch_id,),
    )
    rows = conn.execute(
        "SELECT id, path, analysis_json, decisions_json FROM onboarding_items WHERE batch_id = ?", (batch_id,)
    ).fetchall()
    for row in rows:
        analysis = _scrub(json.loads(row["analysis_json"] or "{}"))
        decisions = _scrub_decisions(json.loads(row["decisions_json"] or "{}"))
        conn.execute(
            "UPDATE onboarding_items SET content = NULL, raw = NULL, analysis_json = ?, decisions_json = ?, "
            "ai_json = '{}', path = ? WHERE batch_id = ? AND id = ?",
            (
                json.dumps(analysis, ensure_ascii=False),
                json.dumps(decisions, ensure_ascii=False),
                _masked(row["path"]),
                batch_id,
                row["id"],
            ),
        )
