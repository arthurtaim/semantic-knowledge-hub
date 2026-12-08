"""«Актуальность»: the analyst's assessment of a document — its store and the read/change service
(docs/DOCUMENT_ACTUALITY.md, the rules in app/domain/actuality.py).

The assessment lives in app_state.sqlite3 next to the proposals, keyed by the stable document ID: it is backed up and
restored with the application state, and a knowledge sync (GitLab or local) never touches it. A change is ONE
transaction: the current row (compare-and-swap on `version`) and its history event; the content-free audit trail
(`audit_events`, the same one the proposals use) gets who / which document / which revision / which status — never
the comment.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from app.adapters.ai.base import ContextPassage
from app.domain.actuality import (
    ACTUALITY_LABEL,
    HISTORY_LIMIT,
    ActualityChange,
    ActualityEvent,
    ActualityStatus,
    ActualityView,
    DocumentActuality,
    SourceActuality,
    comment_problem,
    normalize_comment,
)
from app.domain.models import DocumentRecord, UserContext
from app.errors import ApiError

logger = logging.getLogger("skh.actuality")

AUDIT_ACTION = "actuality_set"


@dataclass(frozen=True)
class StoredActuality:
    status: ActualityStatus
    comment: str | None
    author: str
    author_name: str | None
    updated_at: datetime
    assessed_revision: str
    version: int

    def view(self, current_revision: str) -> DocumentActuality:
        return DocumentActuality(
            status=self.status,
            comment=self.comment,
            author=self.author,
            author_name=self.author_name,
            updated_at=self.updated_at,
            assessed_revision=self.assessed_revision,
            previous_revision=self.assessed_revision != current_revision,
            version=self.version,
        )


def project(stored: StoredActuality | None, current_revision: str) -> DocumentActuality:
    """What a reader of `current_revision` sees: the stored assessment, or «Не оценён» without one."""
    return stored.view(current_revision) if stored is not None else DocumentActuality()


def source_actuality(stored: StoredActuality | None, revision: str) -> SourceActuality | None:
    """The assessment of a source the assistant uses (None: the document has no assessment)."""
    if stored is None or stored.status == "unreviewed":
        return None
    return SourceActuality(
        status=stored.status,
        label=ACTUALITY_LABEL[stored.status],
        comment=stored.comment,
        assessed_revision=stored.assessed_revision,
        previous_revision=stored.assessed_revision != revision,
    )


def annotate_passages(
    passages: Sequence[ContextPassage], store: ActualityStore | None
) -> list[ContextPassage]:
    """Team-document passages with their analyst assessment (read once for the whole selection). Nothing is dropped
    or reordered: an outdated document stays a usable — historical — source; the assessment only travels with it."""
    if store is None:
        return list(passages)
    rows: dict[str, StoredActuality] | None = None
    out: list[ContextPassage] = []
    for passage in passages:
        if passage.source_type in ("local", "gitlab") and passage.actuality is None:
            rows = rows if rows is not None else store.all()
            found = source_actuality(rows.get(passage.document_id.lower()), passage.revision)
            if found is not None:
                passage = replace(passage, actuality=found)
        out.append(passage)
    return out


@dataclass(frozen=True)
class SetOutcome:
    saved: StoredActuality | None  # None: refused because `expected_version` is not the current version
    current: StoredActuality | None  # the row as it is now (after the change, or the one that won)


class ActualityStore:
    def __init__(self, path: Path | str) -> None:
        self._lock = threading.Lock()
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # Autocommit mode: every change opens its own IMMEDIATE transaction (another process writing the same file
        # waits instead of interleaving between the read of the version and the write).
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=10)
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS document_actuality (document_key TEXT PRIMARY KEY, document_id TEXT NOT "
                "NULL, status TEXT NOT NULL, comment TEXT, author TEXT NOT NULL, author_name TEXT, updated_at TEXT "
                "NOT NULL, assessed_revision TEXT NOT NULL, version INTEGER NOT NULL)"
            )
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS document_actuality_history (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
                "document_key TEXT NOT NULL, document_id TEXT NOT NULL, status TEXT NOT NULL, previous_status TEXT "
                "NOT NULL, comment TEXT, author TEXT NOT NULL, author_name TEXT, at TEXT NOT NULL, "
                "assessed_revision TEXT NOT NULL)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS document_actuality_history_by_document "
                "ON document_actuality_history (document_key, seq)"
            )

    @staticmethod
    def _row(row: tuple[object, ...]) -> StoredActuality:
        status, comment, author, author_name, updated_at, revision, version = row
        return StoredActuality(
            status=str(status),  # type: ignore[arg-type]
            comment=str(comment) if comment is not None else None,
            author=str(author),
            author_name=str(author_name) if author_name is not None else None,
            updated_at=datetime.fromisoformat(str(updated_at)),
            assessed_revision=str(revision),
            version=int(str(version)),
        )

    def _get(self, key: str) -> StoredActuality | None:
        row = self._conn.execute(
            "SELECT status, comment, author, author_name, updated_at, assessed_revision, version FROM document_actuality WHERE document_key = ?",
            (key,),
        ).fetchone()
        return self._row(row) if row else None

    def get(self, document_id: str) -> StoredActuality | None:
        with self._lock:
            return self._get(document_id.lower())

    def all(self) -> dict[str, StoredActuality]:
        """Every stored assessment by lower-case document ID (one read per catalog response)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT document_key, status, comment, author, author_name, updated_at, assessed_revision, version FROM document_actuality"
            ).fetchall()
        return {str(row[0]): self._row(row[1:]) for row in rows}

    def set(
        self,
        document_id: str,
        *,
        status: ActualityStatus,
        comment: str | None,
        author: str,
        author_name: str | None,
        revision: str,
        expected_version: int,
        at: datetime,
    ) -> SetOutcome:
        key = document_id.lower()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                current = self._get(key)
                version = current.version if current is not None else 0
                if version != expected_version:
                    self._conn.execute("ROLLBACK")
                    return SetOutcome(saved=None, current=current)
                saved = StoredActuality(status, comment, author, author_name, at, revision, version + 1)
                self._conn.execute(
                    "INSERT INTO document_actuality (document_key, document_id, status, comment, author, author_name, "
                    "updated_at, assessed_revision, version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (document_key) DO UPDATE SET document_id = excluded.document_id, status = "
                    "excluded.status, comment = excluded.comment, author = excluded.author, author_name = "
                    "excluded.author_name, updated_at = excluded.updated_at, assessed_revision = "
                    "excluded.assessed_revision, version = excluded.version",
                    (
                        key,
                        document_id,
                        status,
                        comment,
                        author,
                        author_name,
                        at.isoformat(),
                        revision,
                        saved.version,
                    ),
                )
                self._conn.execute(
                    "INSERT INTO document_actuality_history (document_key, document_id, status, previous_status, "
                    "comment, author, author_name, at, assessed_revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        key,
                        document_id,
                        status,
                        current.status if current is not None else "unreviewed",
                        comment,
                        author,
                        author_name,
                        at.isoformat(),
                        revision,
                    ),
                )
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        return SetOutcome(saved=saved, current=saved)

    def history(self, document_id: str, limit: int = HISTORY_LIMIT) -> list[ActualityEvent]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, previous_status, comment, author, author_name, at, assessed_revision "
                "FROM document_actuality_history WHERE document_key = ? ORDER BY seq DESC LIMIT ?",
                (document_id.lower(), limit),
            ).fetchall()
        return [
            ActualityEvent(
                status=row[0],
                previous_status=row[1],
                comment=row[2],
                author=row[3],
                author_name=row[4],
                at=datetime.fromisoformat(row[5]),
                assessed_revision=row[6],
            )
            for row in rows
        ]

    def close(self) -> None:
        with self._lock:
            self._conn.close()


Audit = Callable[[str, str, str | None, str | None, str | None, str | None], None]


class ActualityService:
    """Read and change the assessment of a document of the READER's snapshot. A document the reader cannot see is
    answered exactly like a missing one (404), before anything else is looked at."""

    def __init__(
        self,
        store: ActualityStore,
        *,
        document: Callable[[UserContext, str], Awaitable[DocumentRecord | None]],
        audit: Audit,
    ) -> None:
        self._store = store
        self._document = document  # the document of the READER's snapshot, or None
        self._audit = audit
        self.now: Callable[[], datetime] = lambda: datetime.now(UTC)

    async def _doc(self, user: UserContext, document_id: str) -> DocumentRecord:
        doc = await self._document(user, document_id)
        if doc is None:
            raise ApiError(404, "document_not_found", f"Документ {document_id} не найден.")
        return doc

    async def view(self, user: UserContext, document_id: str, *, can_assess: bool) -> ActualityView:
        doc = await self._doc(user, document_id)
        return ActualityView(
            document_id=doc.id,
            revision=doc.revision,
            actuality=project(self._store.get(doc.id), doc.revision),
            history=self._store.history(doc.id),
            can_assess=can_assess,
        )

    async def change(self, user: UserContext, document_id: str, change: ActualityChange) -> DocumentActuality:
        doc = await self._doc(user, document_id)
        comment = normalize_comment(change.comment)
        problem = comment_problem(change.status, comment)
        if problem:
            raise ApiError(422, "actuality_comment_required", problem, {"status": change.status})
        current = self._store.get(doc.id)
        if (
            current is not None
            and current.version == change.expected_version + 1
            and (current.status, current.comment, current.assessed_revision, current.author)
            == (change.status, comment, change.revision, user.user_id)
        ):
            return current.view(
                doc.revision
            )  # the same request again (a retry, a double click): already saved
        if change.revision != doc.revision:
            raise ApiError(
                409,
                "revision_conflict",
                "Документ обновился после того, как вы его открыли. Перечитайте текущую ревизию и оцените её.",
                {"current_revision": doc.revision},
            )
        outcome = self._store.set(
            doc.id,
            status=change.status,
            comment=comment,
            author=user.user_id,
            author_name=user.display_name,
            revision=doc.revision,
            expected_version=change.expected_version,
            at=self.now(),
        )
        if outcome.saved is None:
            winner = outcome.current
            raise ApiError(
                409,
                "actuality_conflict",
                "Оценку актуальности уже изменил другой пользователь. Посмотрите новую оценку и при необходимости "
                "измените её снова.",
                {
                    "current_status": winner.status if winner else "unreviewed",
                    "current_version": str(winner.version if winner else 0),
                    "author": (winner.author_name or winner.author) if winner else "",
                },
            )
        self._audit(user.user_id, AUDIT_ACTION, None, doc.id, doc.revision, change.status)
        logger.info(
            "actuality set document=%s revision=%s status=%s version=%d",
            doc.id,
            doc.revision,
            change.status,
            outcome.saved.version,
        )
        return outcome.saved.view(doc.revision)
