"""Reviewable change proposals. The canonical document is NEVER modified here.

Lifecycle (docs/GITLAB_KNOWLEDGE_WORKFLOW.md):

    draft ──mark-ready──▶ ready_for_review ──submit──▶ submitting ──▶ submitted_to_gitlab ──GitLab merge──▶ merged
      │                        │                          │  └──▶ submission_failed ──retry──▶ submitting
      └──reject──▶ rejected ◀──┘                          └──▶ conflict (source changed; nothing overwritten)
                                     submitted_to_gitlab ──MR closed in GitLab──▶ rejected

The local status and the GitLab MR state are stored separately; `merged` is set only after GitLab
reported the MR as merged. Proposals live in local derived state (SQLite under the ignored workspace).

Operations: `update` changes an existing document (base revision = its commit SHA); `create` adds a new
file (no base revision; the path must not exist). A proposal in `draft` is an editable, persistent
draft (save with optimistic versioning, delete with confirmation). After GitLab confirms the merge, the
knowledge base is re-synced and the merged revision is recorded; publication is a separate lifecycle.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import re
import sqlite3
import threading
import uuid
from collections.abc import Awaitable, Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from app.adapters.ai.base import AIProvider, AIProviderError, ai_error_status
from app.adapters.knowledge.base import (
    DocumentNotFoundError,
    DuplicateDocumentIdError,
    KnowledgeRepository,
    KnowledgeSnapshot,
    RepositoryUnavailableError,
)
from app.adapters.publishers.base import (
    MergeRequestRef,
    ProposalForPublication,
    ProposalPublisher,
    PublicationError,
)
from app.authz import may_read_draft
from app.domain.document_edit import DocumentEditFields, DocumentEditStart, apply_document_edit, edit_view
from app.domain.importance import (
    AI_IMPORTANCE_MESSAGE,
    IMPORTANCE_KEY,
    IMPORTANCE_REQUIRED_MESSAGE,
    INVALID_IMPORTANCE_MESSAGE,
    frontmatter_importance,
    importance_changed,
    restore_importance,
)
from app.domain.line_endings import match_line_format
from app.domain.markdown import structured_blocks
from app.domain.models import DocStatus, DocumentRecord, UserContext, ValidationIssue
from app.domain.proposals import (
    LEGACY_STATUS_MAP,
    MAX_REASON_CHARS,
    OPEN_STATUSES,
    TERMINAL_STATUSES,
    AuthoringCheckResponse,
    DiffLine,
    DiffResult,
    DocumentEditCheckRequest,
    DraftCreate,
    DraftUpdate,
    MergeRequestInfo,
    NewDocumentDraftCreate,
    NewDocumentView,
    ProposalDetail,
    ProposalEvent,
    ProposalList,
    ProposalStatus,
    ProposalSummary,
    PublicationState,
    SourceDocumentState,
    SubmissionInfo,
    SuggestRequest,
    SuggestResponse,
)
from app.domain.schema import FrontmatterError, is_valid_document_id, parse_document, split_frontmatter
from app.domain.structured_table import STRUCTURED_TABLE_INVALID
from app.domain.templates import suggest_path
from app.errors import ApiError
from app.services.offload import off_loop

if TYPE_CHECKING:
    from app.services.authoring import AuthoringService, NewDocumentCheck

logger = logging.getLogger("skh.proposals")

PROPOSAL_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
# A submission that is still "submitting" after this long was interrupted (e.g. a restart): it may
# be retried, and the retry inspects GitLab before writing anything.
SUBMITTING_STALE_AFTER = timedelta(minutes=5)
# PRE-05 (M14): a draft is a derived result of its base document — an UPDATE draft stores that document's whole text,
# its title, the diff and a copy of the text it changes. When the base is no longer in the reader's snapshot (access
# revoked, the document deleted — the two read the same; an unreachable source fails closed), every path that serves the
# draft withholds it — the single read, the list (and a list filtered by that document answers nothing) — and every
# content-changing action is refused. Only what the reader created stays (id, kind, status, dates); the neutral message
# names no document. Nothing is deleted: the draft reads in full again when access returns. New-document drafts (no
# base) are not affected.
DRAFT_WITHHELD_MESSAGE = "Исходный документ черновика больше недоступен вам: содержание черновика скрыто."
DRAFT_WITHHELD_REFUSED = (
    "Исходный документ изменился или больше недоступен вам. Ничего не изменено; содержание черновика скрыто."
)
_ALLOWED_SUFFIXES = (".md",)
S = ProposalStatus


def _now() -> datetime:
    return datetime.now(UTC)


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def compute_diff(before: str, after: str, path: str) -> DiffResult:
    """Line diff. A new file (`before == ""`) is shown as one hunk adding every line."""
    old_lines = _normalize_newlines(before).split("\n") if before else []
    new_lines = _normalize_newlines(after).split("\n")
    unified = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile="/dev/null" if not before else f"a/{path}",
            tofile=f"b/{path}",
            lineterm="",
            n=3,
        )
    )
    lines: list[DiffLine] = []
    additions = deletions = 0
    old_no = new_no = 0
    for raw in unified[2:]:
        match = _HUNK_RE.match(raw)
        if match:
            old_no, new_no = int(match.group(1)), int(match.group(3))
            lines.append(DiffLine(kind="hunk", text=raw))
        elif raw.startswith("+"):
            lines.append(DiffLine(kind="add", new_no=new_no, text=raw[1:]))
            new_no += 1
            additions += 1
        elif raw.startswith("-"):
            lines.append(DiffLine(kind="remove", old_no=old_no, text=raw[1:]))
            old_no += 1
            deletions += 1
        else:
            lines.append(DiffLine(kind="context", old_no=old_no, new_no=new_no, text=raw[1:] if raw else ""))
            old_no += 1
            new_no += 1
    return DiffResult(
        unified="\n".join(unified),
        lines=lines,
        additions=additions,
        deletions=deletions,
        changed=bool(unified),
    )


def repository_path_problem(path: str, knowledge_prefix: str = "") -> str | None:
    """Reject anything but a plain relative Markdown path inside the knowledge directory."""
    if not path or len(path) > 400:
        return "Путь файла пуст или слишком длинный."
    if "\\" in path or any(ord(c) < 32 for c in path) or path.startswith("/") or ":" in path.split("/")[0]:
        return "Путь файла должен быть относительным POSIX-путём."
    parts = PurePosixPath(path).parts
    if any(part in ("", ".", "..") for part in parts) or "//" in path:
        return "Путь файла не должен содержать `.`/`..` или пустые сегменты."
    if not path.lower().endswith(_ALLOWED_SUFFIXES):
        return "Изменять можно только Markdown-файлы базы знаний (.md)."
    prefix = knowledge_prefix.strip("/")
    if prefix and not path.startswith(prefix + "/"):
        return "Файл находится вне каталога базы знаний."
    return None


UNCHANGED_TABLE_NOTE = " Блок не изменён правкой, а показ таблиц skh-table выключен: правку это не блокирует."


def _tolerate_unchanged_tables(
    issues: list[ValidationIssue], base_raw: str, proposed_body: str
) -> list[ValidationIssue]:
    """DEF-M12-025 (docs/ADR_M12_STRUCTURED_TABLES.md §10): with STRUCTURED_TABLES_ENABLED off, an invalid ```skh-table
    block that a change proposal leaves byte for byte as it is in the base document (a code block written before
    M12-G4, say) is a warning, not an error — it does not block an edit elsewhere. Each base block excuses one block
    of the proposal; a new or edited invalid block stays an error."""
    if not any(i.code == STRUCTURED_TABLE_INVALID and i.severity == "error" for i in issues):
        return issues
    try:
        base_body = split_frontmatter(base_raw)[1]
    except FrontmatterError:
        return issues
    unchanged: list[str] = [b.content for b in structured_blocks(base_body) if b.table is None]
    # the issues of invalid blocks come in document order, as the blocks do (parse_markdown, the same parser)
    invalid = iter(b for b in structured_blocks(proposed_body) if b.table is None)
    result: list[ValidationIssue] = []
    for issue in issues:
        if issue.code != STRUCTURED_TABLE_INVALID or issue.severity != "error":
            result.append(issue)
            continue
        block = next(invalid, None)
        if block is not None and block.content in unchanged:
            unchanged.remove(block.content)
            issue = issue.model_copy(
                update={"severity": "warning", "message": issue.message + UNCHANGED_TABLE_NOTE}
            )
        result.append(issue)
    return result


def compose_edit(content: str, fields: DocumentEditFields, body: str) -> str:
    """The unified editor's form applied to `content` (app/domain/document_edit.py); a file whose front matter cannot
    be edited line by line is a 422 that tells the person to use the raw editor — never a re-serialised YAML."""
    try:
        return apply_document_edit(content, fields, body)
    except FrontmatterError as exc:
        raise ApiError(422, exc.code, exc.message, {"field": "frontmatter"}) from exc


def validate_proposal(
    doc: DocumentRecord,
    proposed: str,
    origin: str,
    *,
    max_bytes: int | None = None,
    knowledge_prefix: str = "",
    structured_tables: bool = True,
) -> list[ValidationIssue]:
    """Markdown + YAML front matter + required fields + unchanged id + path + size + no-op check.
    `structured_tables` is STRUCTURED_TABLES_ENABLED: off, an unchanged invalid ```skh-table block is a warning."""
    parsed = parse_document(proposed, expected_id=doc.id)
    issues = list(parsed.issues)
    if not structured_tables:
        issues = _tolerate_unchanged_tables(issues, doc.raw, parsed.body)
    if max_bytes is not None and len(proposed.encode("utf-8")) > max_bytes:
        issues.append(
            ValidationIssue(
                severity="error",
                code="document_too_large",
                message=f"Документ превышает допустимый размер ({max_bytes // 1024} КБ).",
            )
        )
    path_problem = repository_path_problem(doc.path, knowledge_prefix)
    if path_problem:
        issues.append(ValidationIssue(severity="error", code="unsafe_path", message=path_problem))
    if _normalize_newlines(proposed).strip() == _normalize_newlines(doc.raw).strip():
        issues.append(
            ValidationIssue(severity="error", code="no_changes", message="Предложение не содержит изменений.")
        )
    if origin in ("ai_suggestion", "external_page") and importance_changed(doc.raw, proposed):
        # The level is a person's decision («Изменить важность»): an AI-originated change never carries it.
        issues.append(
            ValidationIssue(
                severity="error",
                code="ai_cannot_change_importance",
                message=AI_IMPORTANCE_MESSAGE,
                field=IMPORTANCE_KEY,
            )
        )
    new_status = parsed.metadata.get("status")
    if new_status is not None and new_status != doc.status:
        if new_status == DocStatus.approved:
            if origin in ("ai_suggestion", "external_page"):
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="ai_cannot_approve",
                        message="ИИ-предложение не может переводить документ в статус approved.",
                        field="status",
                    )
                )
            else:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="status_to_approved",
                        message="Перевод в approved вступит в силу только после ревью и merge в GitLab.",
                        field="status",
                    )
                )
        else:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="status_changed",
                    message=f"Статус меняется: {doc.status.value} → {new_status.value}.",
                    field="status",
                )
            )
    return issues


_NEW_COLUMNS = {
    "external_url": "TEXT",  # MR web URL (name kept for stores created by earlier builds)
    "branch_name": "TEXT",
    "mr_iid": "TEXT",
    "mr_state": "TEXT",
    "mr_source_branch": "TEXT",
    "mr_target_branch": "TEXT",
    "mr_checked_at": "TEXT",
    "submit_attempts": "INTEGER NOT NULL DEFAULT 0",
    "last_attempt_at": "TEXT",
    "error_code": "TEXT",
    "error_message": "TEXT",
    "uncertain": "INTEGER NOT NULL DEFAULT 0",
    "operation": "TEXT NOT NULL DEFAULT 'update'",
    "template_id": "TEXT",
    "template_version": "INTEGER",
    "edit_version": "INTEGER NOT NULL DEFAULT 1",
    "merged_revision": "TEXT",
    "synced_at": "TEXT",
    # DEF-M12-001: the document's revision at the post-merge sync when its text was exactly this proposal's text but
    # GitLab did NOT show that revision as part of this MR (a direct commit, another MR's commit with the same text).
    # Never this proposal's merged revision; a competing claim on that revision, so `merged_approvals` names no MR.
    "unproven_revision": "TEXT",
    # DEF-M12-001, re-audit NEW-1: how GitLab proved `merged_revision` belongs to this draft's MR (`merge_commit`,
    # `squash_commit`, `merge_request_commit`). A `merged_revision` WITHOUT it was written by an earlier build from text
    # equality alone: it is never trusted (no approval, not shown as the draft's revision) until «Проверить статус»
    # re-checks it with GitLab.
    "merged_revision_proof": "TEXT",
    "client_request_id": "TEXT",
    # Batch approval (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b): the proposal batch the draft belongs to (NULL: none).
    # A member is approved and sent to GitLab only with its batch — one commit, one MR.
    "proposal_batch_id": "TEXT",
}
_UPDATABLE = frozenset(_NEW_COLUMNS) - {"operation", "template_id", "template_version", "edit_version"} | {
    "review_comment"
}
# Fields a draft save may change (only while the proposal is still a `draft`).
_DRAFT_FIELDS = frozenset(
    {
        "document_id",
        "document_title",
        "document_path",
        "proposed_content",
        "reason",
        "origin",
        "validation_json",
        "additions",
        "deletions",
        "branch_name",
    }
)
_OPEN = tuple(sorted(s.value for s in OPEN_STATUSES))


class DuplicateClientRequest(Exception):  # a signal carrying the winning row, not a failure
    """Another request with the same (author, client_request_id) already created its draft."""

    def __init__(self, row: sqlite3.Row) -> None:
        super().__init__(row["id"])
        self.row = row


class ProposalStore:
    """SQLite store for proposal records and a content-free audit trail."""

    def __init__(self, path: Path | str) -> None:
        self._path = str(path)
        if self._path != ":memory:":
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS proposals (
                    id TEXT PRIMARY KEY, document_id TEXT NOT NULL, document_title TEXT NOT NULL,
                    document_path TEXT NOT NULL, source TEXT NOT NULL, base_revision TEXT NOT NULL,
                    base_content TEXT NOT NULL, proposed_content TEXT NOT NULL, reason TEXT NOT NULL,
                    origin TEXT NOT NULL, author TEXT NOT NULL, status TEXT NOT NULL,
                    validation_json TEXT NOT NULL, additions INTEGER NOT NULL, deletions INTEGER NOT NULL,
                    review_comment TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"""
            )
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(proposals)")}
            for name, ddl in _NEW_COLUMNS.items():  # additive migrations for older stores
                if name not in columns:
                    self._conn.execute(f"ALTER TABLE proposals ADD COLUMN {name} {ddl}")
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS audit_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL,
                    action TEXT NOT NULL, proposal_id TEXT, document_id TEXT, revision TEXT, status TEXT)"""
            )
            audit_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(audit_events)")}
            if "operation_id" not in audit_columns:  # batch approval: the shared operation of a decision
                self._conn.execute("ALTER TABLE audit_events ADD COLUMN operation_id TEXT")
            for old, new in LEGACY_STATUS_MAP.items():
                self._conn.execute("UPDATE proposals SET status = ? WHERE status = ?", (new, old))
                self._conn.execute("UPDATE audit_events SET status = ? WHERE status = ?", (new, old))
        self.client_request_unique = self._unique_client_requests()

    def _unique_client_requests(self) -> bool:
        """One draft per (author, client_request_id) also across processes (DEF-25, M8 R1). A store that already
        holds duplicates keeps working: the index is skipped (logged) and `insert` still checks in-process."""
        try:
            with self._conn:
                self._conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS proposals_client_request "
                    "ON proposals(author, client_request_id) WHERE client_request_id IS NOT NULL"
                )
            return True
        except sqlite3.IntegrityError:
            logger.warning("proposals: duplicate client_request_id rows exist; unique index not created")
            return False

    def insert(self, row: dict[str, Any]) -> None:
        """Atomic per (author, client_request_id): a concurrent request that got there first wins and this one
        raises `DuplicateClientRequest` with its row — the caller answers with that draft (DEF-25)."""
        columns = ", ".join(row)
        placeholders = ", ".join(f":{k}" for k in row)
        request = row.get("client_request_id")
        with self._lock:
            if request:
                existing = self._conn.execute(
                    "SELECT * FROM proposals WHERE author = ? AND client_request_id = ?",
                    (row["author"], request),
                ).fetchone()
                if existing is not None:
                    raise DuplicateClientRequest(existing)
            try:
                with self._conn:
                    self._conn.execute(f"INSERT INTO proposals ({columns}) VALUES ({placeholders})", row)
            except sqlite3.IntegrityError:
                existing = (
                    self._conn.execute(
                        "SELECT * FROM proposals WHERE author = ? AND client_request_id = ?",
                        (row["author"], request),
                    ).fetchone()
                    if request
                    else None
                )
                if existing is None:
                    raise
                raise DuplicateClientRequest(existing) from None

    def get(self, proposal_id: str) -> sqlite3.Row | None:
        with self._lock:
            row: sqlite3.Row | None = self._conn.execute(
                "SELECT * FROM proposals WHERE id = ?", (proposal_id,)
            ).fetchone()
            return row

    def list_rows(
        self,
        status: str | None,
        document_id: str | None,
        *,
        exclude_author: str | None = None,
        open_only: bool = False,
    ) -> list[sqlite3.Row]:
        sql = "SELECT * FROM proposals WHERE 1=1"
        params: list[str] = []
        if status:
            sql += " AND status = ?"
            params.append(status)
        if document_id:
            sql += " AND lower(document_id) = lower(?)"
            params.append(document_id)
        if exclude_author is not None:
            sql += " AND author != ?"
            params.append(exclude_author)
        if open_only:
            sql += f" AND status IN ({', '.join('?' for _ in _OPEN)})"
            params.extend(_OPEN)
        sql += " ORDER BY created_at DESC, id"
        with self._lock:
            return list(self._conn.execute(sql, params).fetchall())

    def transition(
        self,
        proposal_id: str,
        allowed_from: set[str],
        new_status: str,
        comment: str | None = None,
        **fields: Any,
    ) -> bool:
        """Atomic compare-and-set of the status (guards against double submit and races)."""
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"not updatable: {sorted(unknown)}")
        placeholders = ", ".join("?" for _ in allowed_from)
        assignments = "".join(f", {name} = ?" for name in fields)
        with self._lock, self._conn:
            cursor = self._conn.execute(
                f"UPDATE proposals SET status = ?, updated_at = ?, review_comment = COALESCE(?, review_comment)"
                f"{assignments} WHERE id = ? AND status IN ({placeholders})",
                (
                    new_status,
                    _now().isoformat(),
                    comment,
                    *fields.values(),
                    proposal_id,
                    *sorted(allowed_from),
                ),
            )
            return cursor.rowcount == 1

    def update(self, proposal_id: str, **fields: Any) -> None:
        unknown = set(fields) - _UPDATABLE
        if unknown or not fields:
            raise ValueError(f"not updatable: {sorted(unknown)}")
        assignments = ", ".join(f"{name} = ?" for name in fields)
        with self._lock, self._conn:
            self._conn.execute(
                f"UPDATE proposals SET {assignments}, updated_at = ? WHERE id = ?",
                (*fields.values(), _now().isoformat(), proposal_id),
            )

    def set_external_url(self, proposal_id: str, url: str | None) -> None:
        self.update(proposal_id, external_url=url)

    def save_draft(self, proposal_id: str, expected_version: int, **fields: Any) -> bool:
        """Compare-and-set save of a draft: only while `draft` and only from the expected version."""
        unknown = set(fields) - _DRAFT_FIELDS
        if unknown or not fields:
            raise ValueError(f"not a draft field: {sorted(unknown)}")
        assignments = ", ".join(f"{name} = ?" for name in fields)
        with self._lock, self._conn:
            cursor = self._conn.execute(
                f"UPDATE proposals SET {assignments}, edit_version = edit_version + 1, updated_at = ? "
                "WHERE id = ? AND status = 'draft' AND edit_version = ?",
                (*fields.values(), _now().isoformat(), proposal_id, expected_version),
            )
            return cursor.rowcount == 1

    def apply_template(
        self,
        proposal_id: str,
        expected_version: int,
        *,
        template_id: str,
        template_version: int,
        proposed_content: str,
        validation_json: str,
        additions: int,
        deletions: int,
    ) -> bool:
        """Re-pin the template of a `create` draft (compare-and-set like `save_draft`). The only write of
        `template_id` / `template_version` after creation — an explicit, confirmed action of the author."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "UPDATE proposals SET template_id = ?, template_version = ?, proposed_content = ?, "
                "validation_json = ?, additions = ?, deletions = ?, edit_version = edit_version + 1, "
                "updated_at = ? WHERE id = ? AND operation = 'create' AND status = 'draft' AND edit_version = ?",
                (
                    template_id,
                    template_version,
                    proposed_content,
                    validation_json,
                    additions,
                    deletions,
                    _now().isoformat(),
                    proposal_id,
                    expected_version,
                ),
            )
            return cursor.rowcount == 1

    def delete_draft(self, proposal_id: str) -> bool:
        """Delete a proposal that never reached GitLab (draft, or a conflict before any submission).
        The content-free audit trail is kept."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "DELETE FROM proposals WHERE id = ? AND (status = 'draft' OR "
                "(status = 'conflict' AND submit_attempts = 0 AND mr_iid IS NULL))",
                (proposal_id,),
            )
            return cursor.rowcount == 1

    def open_create_conflicts(self, document_id: str, path: str, exclude_id: str | None) -> list[sqlite3.Row]:
        """Unfinished `create` proposals that claim the same ID or path (case-insensitive)."""
        placeholders = ", ".join("?" for _ in _OPEN)
        with self._lock:
            return list(
                self._conn.execute(
                    f"SELECT id, document_id, document_path, reason FROM proposals WHERE operation = 'create' "
                    f"AND status IN ({placeholders}) AND id != ? "
                    "AND (lower(document_id) = lower(?) OR lower(document_path) = lower(?))",
                    (*_OPEN, exclude_id or "", document_id, path),
                ).fetchall()
            )

    def find_client_request(self, author: str, client_request_id: str) -> sqlite3.Row | None:
        with self._lock:
            row: sqlite3.Row | None = self._conn.execute(
                "SELECT * FROM proposals WHERE author = ? AND client_request_id = ?",
                (author, client_request_id),
            ).fetchone()
            return row

    def open_create_ids(self) -> set[str]:
        placeholders = ", ".join("?" for _ in _OPEN)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT document_id FROM proposals WHERE operation = 'create' AND status IN ({placeholders})",
                _OPEN,
            ).fetchall()
        return {r[0] for r in rows}

    def audit(
        self,
        actor: str,
        action: str,
        proposal_id: str | None,
        document_id: str | None,
        revision: str | None,
        status: str | None,
        operation_id: str | None = None,
    ) -> None:
        with self._lock, self._conn:
            self.insert_audit(
                self._conn, actor, action, proposal_id, document_id, revision, status, operation_id
            )

    @staticmethod
    def insert_audit(
        conn: sqlite3.Connection,
        actor: str,
        action: str,
        proposal_id: str | None,
        document_id: str | None,
        revision: str | None,
        status: str | None,
        operation_id: str | None = None,
    ) -> None:
        """One audit event inside the caller's transaction (`atomic`). `operation_id`: the proposal batch whose
        operation this per-document decision is part of."""
        conn.execute(
            "INSERT INTO audit_events (at, actor, action, proposal_id, document_id, revision, status, operation_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (_now().isoformat(), actor, action, proposal_id, document_id, revision, status, operation_id),
        )

    @contextmanager
    def atomic(self) -> Iterator[sqlite3.Connection]:
        """ONE transaction on the proposals store under its lock (the proposal batch's decisions over many drafts:
        all of them or none)."""
        with self._lock, self._conn:
            yield self._conn

    def history(self, proposal_id: str) -> list[sqlite3.Row]:
        with self._lock:
            return list(
                self._conn.execute(
                    "SELECT * FROM audit_events WHERE proposal_id = ? ORDER BY seq", (proposal_id,)
                ).fetchall()
            )

    def merged_rows(self) -> list[sqlite3.Row]:
        """Merged drafts with a recorded merged revision or an unproven claim on one (DEF-M12-001) — the metadata
        only (no texts), read-only (R-7)."""
        with self._lock:
            return list(
                self._conn.execute(
                    "SELECT id, document_id, author, operation, status, merged_revision, merged_revision_proof, "
                    "unproven_revision, external_url, synced_at FROM proposals WHERE status = ? AND ("
                    "(merged_revision IS NOT NULL AND merged_revision != '') OR "
                    "(unproven_revision IS NOT NULL AND unproven_revision != ''))",
                    (ProposalStatus.merged.value,),
                ).fetchall()
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def base_hidden(row: Any, snapshot: KnowledgeSnapshot | None) -> bool:
    """PRE-05: the draft concerns an existing document (an UPDATE) that is not in the reader's snapshot now; `None` —
    the source cannot be read — fails closed."""
    if (row["operation"] or "update") == "create":
        return False
    return snapshot is None or snapshot.get(row["document_id"]) is None


def withheld_draft_error() -> ApiError:
    """The refusal of a content-changing action on a withheld draft (the stale-draft code; names no document)."""
    return ApiError(409, "revision_conflict", DRAFT_WITHHELD_REFUSED)


def _status(value: str) -> ProposalStatus:
    return ProposalStatus(LEGACY_STATUS_MAP.get(value, value))


def _dt(value: Any) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _unproven_merged_revision(row: Any) -> bool:
    """A `merged_revision` without GitLab's proof: written by an earlier build from text equality alone (re-audit
    NEW-1). Never trusted until «Проверить статус» re-checks it."""
    return bool(row["merged_revision"]) and not row["merged_revision_proof"]


@dataclass(frozen=True)
class MergedApproval:
    """The merge request that approved one document revision (R-7 / DEF-19): a merged draft whose recorded
    `merged_revision` IS that revision of the reader's snapshot. `synced_at` is when SKH recorded the merged revision
    (GitLab's own merge time is not stored and is not shown)."""

    proposal_id: str
    merge_request_url: str
    synced_at: datetime | None
    author: str | None = (
        None  # the SKH user who proposed exactly this text (M12-G5); not who merged it in GitLab
    )


@dataclass(frozen=True)
class SnapshotRevisions:
    """(document id, revision) pairs read from ONE reader snapshot, to be judged in exactly that snapshot: a caller
    that already holds the reader's snapshot passes it here instead of letting `merged_approvals` read another one
    (one snapshot per request, DEF-M12-007). Iterates like the plain pairs it carries."""

    snapshot: KnowledgeSnapshot
    pairs: tuple[tuple[str, str], ...]

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return iter(self.pairs)


class ProposalService:
    def __init__(
        self,
        store: ProposalStore,
        repository: KnowledgeRepository,
        publisher: ProposalPublisher,
        ai: AIProvider,
        *,
        max_document_bytes: int | None = None,
        knowledge_prefix: str = "",
        app_public_url: str = "",
        on_merged: Callable[[], Awaitable[object]] | None = None,
        authoring: AuthoringService | None = None,
        after_sync: Callable[[UserContext, str, str, str], Awaitable[None]] | None = None,
        structured_tables: bool = False,
    ) -> None:
        self._store = store
        # STRUCTURED_TABLES_ENABLED: decides validate_proposal's rule for unchanged invalid blocks (DEF-M12-025)
        self.structured_tables = structured_tables
        self._repository = repository
        self._publisher = publisher
        self._ai = ai
        self._max_bytes = max_document_bytes
        self._prefix = knowledge_prefix
        self._app_url = app_public_url.rstrip("/")
        # on_merged: re-sync the knowledge base + index; after_sync(user, document_id, revision,
        # proposal_id): next lifecycle (publication job), called after the post-merge sync with the document's current revision (also when it is not attributed to the proposal: the job concerns the current approved document).
        self._on_merged = on_merged
        self._authoring = authoring
        self._after_sync = after_sync
        self._create_lock = asyncio.Lock()
        # Serialises a check-then-create of a proposal that must stay unique — one open «Подтверждение актуальности»
        # of a document revision (app/services/freshness_confirm.py, DEF-M12-011) — within this process, like the
        # ID allocation above.
        self.unique_proposal_lock = asyncio.Lock()

    @property
    def authoring(self) -> AuthoringService:
        if self._authoring is None:
            raise ApiError(503, "authoring_unavailable", "Создание документов не настроено.")
        return self._authoring

    # --- helpers ---------------------------------------------------------------------------------
    def _current_template_version(self, template_id: str | None) -> int | None:
        if not template_id or self._authoring is None:
            return None
        current = self._authoring.registry.get(template_id)
        return current.version if current else None

    async def _document(self, document_id: str, user: UserContext) -> DocumentRecord:
        if not is_valid_document_id(document_id):
            raise ApiError(400, "invalid_document_id", "Некорректный идентификатор документа.")
        try:
            return await self._repository.get_document(document_id, user)
        except DocumentNotFoundError as exc:
            raise ApiError(404, "document_not_found", f"Документ {document_id} не найден.") from exc
        except DuplicateDocumentIdError as exc:
            raise ApiError(
                422, "duplicate_document_id", f"Идентификатор {document_id} неоднозначен: несколько файлов."
            ) from exc

    async def _snapshot_revision(self, document_id: str, user: UserContext) -> str | None:
        try:
            return (await self._repository.get_document(document_id, user)).revision
        except (DocumentNotFoundError, DuplicateDocumentIdError, RepositoryUnavailableError):
            return None

    async def _fresh_revision(self, document_id: str, user: UserContext) -> str | None:
        """Revision as the source reports it now — the only acceptable basis for a write decision."""
        try:
            return await self._repository.current_revision(document_id, user)
        except RepositoryUnavailableError as exc:
            raise ApiError(
                503, exc.code, f"Не удалось проверить актуальную ревизию документа: {exc.message}"
            ) from exc

    def _row(self, proposal_id: str) -> Any:
        if not PROPOSAL_ID_RE.fullmatch(proposal_id):
            raise ApiError(404, "proposal_not_found", "Предложение не найдено.")
        row = self._store.get(proposal_id)
        if row is None:
            raise ApiError(404, "proposal_not_found", "Предложение не найдено.")
        return row

    def open_update_rows(self, document_id: str) -> list[Any]:
        """The open change proposals (operation `update`, OPEN_STATUSES) of one existing document, oldest first — rows
        with their texts. For a caller that has already read the document from the reader's snapshot: an update draft
        is readable by every reader of its document (`may_read_draft`)."""
        rows = self._store.list_rows(None, document_id, open_only=True)
        return sorted(
            (row for row in rows if (row["operation"] or "update") == "update"),
            key=lambda row: (row["created_at"], row["id"]),
        )

    # --- reader isolation (DEF-36): every read of a draft is decided for THIS reader ----------------------------
    async def _reader_snapshot(self, user: UserContext) -> KnowledgeSnapshot | None:
        """The reader's own snapshot; None while the source is unreachable (fail closed: only their own drafts)."""
        try:
            return await self._repository.snapshot(user)
        except RepositoryUnavailableError:
            return None

    @staticmethod
    def _may_read(user: UserContext, row: Any, snapshot: KnowledgeSnapshot | None) -> bool:
        concerns_existing = (row["operation"] or "update") != "create" or _status(row["status"]) == S.merged
        return may_read_draft(
            user,
            author=row["author"],
            concerns_existing_document=concerns_existing,
            document_readable=snapshot is not None and snapshot.get(row["document_id"]) is not None,
        )

    async def _refuse_withheld(self, user: UserContext, row: Any) -> None:
        """PRE-05: a content-changing action on a draft whose base the reader no longer sees changes nothing."""
        if (row["operation"] or "update") != "create" and base_hidden(row, await self._reader_snapshot(user)):
            raise withheld_draft_error()

    async def readable_row(self, user: UserContext, proposal_id: str) -> Any:
        """The proposal row if `user` may read it; otherwise exactly the 404 of an unknown id (`_row`), so a hidden
        draft is indistinguishable from a missing one. Every route that takes a draft id calls this first."""
        row = self._row(proposal_id)
        if row["author"] != user.user_id and not self._may_read(user, row, await self._reader_snapshot(user)):
            raise ApiError(404, "proposal_not_found", "Предложение не найдено.")
        return row

    async def merged_approvals(
        self, user: UserContext, wanted: Iterable[tuple[str, str]]
    ) -> dict[tuple[str, str], MergedApproval]:
        """Read-only, no GitLab call (R-7 / DEF-19): for each (document id, revision) the merge request that approved
        exactly that revision, or nothing. A revision gets an approval only when ALL of this holds:
        - it is the document's revision in the READER's snapshot (when `wanted` is a `SnapshotRevisions`, exactly
          that snapshot — no second read, DEF-M12-007);
        - exactly one merged draft of that document has a claim on it, and that claim is its `merged_revision` with
          GitLab's proof recorded (`merged_revision_proof`): a revision GitLab itself showed as part of the draft's MR
          (DEF-M12-001). Two claims — two drafts recording it, or another merged draft whose identical text sat on it
          without GitLab proof (`unproven_revision`, or a `merged_revision` an earlier build recorded from text
          equality alone, re-audit NEW-1) — cannot be told apart: nothing is guessed;
        - the document text at that revision is exactly the draft's proposed text;
        - the draft has an MR url and the reader may read the draft (`may_read_draft`, DEF-36).
        Computed per request from the store, so a later status refresh is never hidden by a cached projection."""
        keys = {(doc_id, revision) for doc_id, revision in wanted if doc_id and revision}
        if not keys:
            return {}
        by_revision: dict[tuple[str, str], list[Any]] = {}
        for row in self._store.merged_rows():
            document = str(row["document_id"]).lower()
            for claimed in {row["merged_revision"], row["unproven_revision"]} - {None, ""}:
                by_revision.setdefault((document, str(claimed)), []).append(row)
        candidates = {key: by_revision.get((key[0].lower(), key[1]), []) for key in keys}
        if not any(candidates.values()):
            return {}
        snapshot = (
            wanted.snapshot if isinstance(wanted, SnapshotRevisions) else await self._reader_snapshot(user)
        )
        if snapshot is None:  # the source is unreachable: fail closed
            return {}
        found: dict[tuple[str, str], MergedApproval] = {}
        for (doc_id, revision), matches in candidates.items():
            if len(matches) != 1:
                continue
            row, doc = matches[0], snapshot.get(doc_id)
            if row["merged_revision"] != revision or not row["merged_revision_proof"]:
                continue  # the only claim is an unproven one (no GitLab proof recorded): no MR
            if doc is None or doc.revision != revision or not row["external_url"]:
                continue
            if not self._may_read(user, row, snapshot):
                continue
            full = self._store.get(row["id"])
            if full is None or _normalize_newlines(full["proposed_content"]) != _normalize_newlines(doc.raw):
                continue
            found[(doc_id, revision)] = MergedApproval(
                row["id"], str(row["external_url"]), _dt(row["synced_at"]), author=row["author"] or None
            )
        return found

    @staticmethod
    def _issues(row: Any) -> list[ValidationIssue]:
        return [ValidationIssue(**i) for i in json.loads(row["validation_json"])]

    def _summary(self, row: Any) -> ProposalSummary:
        issues = self._issues(row)
        return ProposalSummary(
            id=row["id"],
            operation=row["operation"] or "update",
            document_id=row["document_id"],
            document_title=row["document_title"],
            source=row["source"],
            status=_status(row["status"]),
            reason=row["reason"],
            origin=row["origin"],
            author=row["author"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            base_revision=row["base_revision"],
            additions=row["additions"],
            deletions=row["deletions"],
            error_count=sum(1 for i in issues if i.severity == "error"),
            warning_count=sum(1 for i in issues if i.severity == "warning"),
            merge_request_url=row["external_url"],
            merge_request_state=row["mr_state"],
            proposal_batch_id=row["proposal_batch_id"],
        )

    def _withheld_summary(self, row: Any) -> ProposalSummary:
        """PRE-05: the summary of a draft whose base is hidden — only what the reader created."""
        return ProposalSummary(
            id=row["id"],
            operation=row["operation"] or "update",
            document_id="",
            document_title="",
            source=row["source"],
            status=_status(row["status"]),
            reason="",  # a server-made reason may quote the base (M10 promotion names its title)
            origin=row["origin"],
            author=row["author"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            base_revision="",
            additions=0,
            deletions=0,
            error_count=0,
            warning_count=0,
            merge_request_url=None,
            merge_request_state=row["mr_state"],
            withheld=True,
            warnings=[DRAFT_WITHHELD_MESSAGE],
        )

    def _withheld_detail(self, row: Any) -> ProposalDetail:
        summary = self._withheld_summary(row)
        status = summary.status
        if row["mr_iid"] or row["external_url"]:
            publication = PublicationState(state="submitted", message=DRAFT_WITHHELD_MESSAGE)
        else:
            publication = PublicationState(
                state="local_only" if self._publisher.enabled else "disabled", message=DRAFT_WITHHELD_MESSAGE
            )
        return ProposalDetail(
            **summary.model_dump(),
            document_path="",
            current_revision=None,
            is_stale=True,
            base_content="",
            proposed_content="",
            validation=[],
            diff=DiffResult(unified="", lines=[], additions=0, deletions=0, changed=False),
            history=[
                ProposalEvent(
                    at=datetime.fromisoformat(e["at"]),
                    actor=e["actor"],
                    action=e["action"],
                    status=_status(e["status"]) if e["status"] else None,
                )
                for e in self._store.history(row["id"])
            ],
            review_comment=None,
            can_mark_ready=False,
            can_reject=status in (S.draft, S.ready_for_review)
            or (status == S.submission_failed and not row["uncertain"]),
            can_submit=False,
            can_refresh_status=False,
            publication=publication,
            source_document_state="missing",
            branch_name=None,
            merge_request=None,
            submission=SubmissionInfo(
                attempts=row["submit_attempts"] or 0,
                last_attempt_at=_dt(row["last_attempt_at"]),
                error_code=row["error_code"],
                error_message=None,
                uncertain=bool(row["uncertain"]),
            ),
            template_id=row["template_id"],
            template_version=row["template_version"],
            template_current_version=self._current_template_version(row["template_id"]),
            edit_version=row["edit_version"] or 1,
            can_edit=False,
            can_delete=status == S.draft
            or (status == S.conflict and not (row["submit_attempts"] or 0) and not row["mr_iid"]),
            synced_at=_dt(row["synced_at"]),
        )

    def _submitting_is_stale(self, row: Any) -> bool:
        updated = _dt(row["updated_at"])
        return _status(row["status"]) == S.submitting and (
            updated is None or _now() - updated > SUBMITTING_STALE_AFTER
        )

    async def _detail(self, row: Any, user: UserContext) -> ProposalDetail:
        if (row["operation"] or "update") != "create" and base_hidden(row, await self._reader_snapshot(user)):
            return self._withheld_detail(row)  # PRE-05
        summary = self._summary(row)
        status = summary.status
        creating = summary.operation == "create"
        current = await self._snapshot_revision(row["document_id"], user)
        # A new document has no base revision: it is "stale" only if its ID got taken meanwhile.
        is_stale = (
            (current is not None and status != S.merged) if creating else current != row["base_revision"]
        )
        history = [
            ProposalEvent(
                at=datetime.fromisoformat(e["at"]),
                actor=e["actor"],
                action=e["action"],
                status=_status(e["status"]) if e["status"] else None,
                operation_id=e["operation_id"],
            )
            for e in self._store.history(row["id"])
        ]
        merge_request = None
        if row["mr_iid"] or row["external_url"]:
            merge_request = MergeRequestInfo(
                iid=row["mr_iid"],
                url=row["external_url"],
                state=row["mr_state"],
                source_branch=row["mr_source_branch"],
                target_branch=row["mr_target_branch"],
                checked_at=_dt(row["mr_checked_at"]),
            )
        if merge_request is not None:
            publication = PublicationState(
                state="submitted",
                message="Merge Request открыт в GitLab; решение о merge принимают ревьюеры.",
                external_url=merge_request.url,
            )
        elif self._publisher.enabled:
            publication = PublicationState(
                state="local_only", message="Можно отправить в GitLab MR после статуса «Готово к ревью»."
            )
        else:
            publication = PublicationState(
                state="disabled",
                message="GitLab MR отключён: предложение хранится локально, исходный документ не меняется.",
            )
        source_state: SourceDocumentState
        legacy = _unproven_merged_revision(row)
        if status == S.merged:
            if (
                legacy
            ):  # recorded by an earlier build without GitLab's proof: re-checked on «Проверить статус»
                source_state = "merged_pending_sync"
            elif row["merged_revision"]:
                source_state = "updated_by_this_proposal"
            elif row["synced_at"]:
                source_state = "changed_after_merge"
            else:
                source_state = "merged_pending_sync"
        elif creating:
            source_state = "id_taken" if current is not None else "new_document"
        elif current is None:
            source_state = "missing"
        elif is_stale:
            source_state = "changed_since_base"
        else:
            source_state = "unchanged"
        new_document = None
        if creating:
            try:
                from app.services.authoring import split_document

                meta, body = split_document(row["proposed_content"])
                new_document = NewDocumentView(metadata=meta, body=body)
            except FrontmatterError:
                new_document = None
        document_fields = None
        if not creating:
            try:
                view = edit_view(row["proposed_content"])
                document_fields = NewDocumentView(metadata=view.metadata, body=view.body)
            except FrontmatterError:
                document_fields = None
        uncertain = bool(row["uncertain"])
        submittable = status in (S.ready_for_review, S.submission_failed) or self._submitting_is_stale(row)
        importance = frontmatter_importance(row["proposed_content"])
        return ProposalDetail(
            **summary.model_dump(),
            document_path=row["document_path"],
            current_revision=current,
            is_stale=is_stale,
            base_content=row["base_content"],
            proposed_content=row["proposed_content"],
            validation=self._issues(row),
            diff=compute_diff(row["base_content"], row["proposed_content"], row["document_path"]),
            history=history,
            review_comment=row["review_comment"],
            can_mark_ready=status == S.draft and summary.error_count == 0 and not is_stale,  # create: ID free
            can_reject=status in (S.draft, S.ready_for_review)
            or (status == S.submission_failed and not uncertain),
            # a member of a proposal batch goes to GitLab only with its batch (one commit, one MR)
            can_submit=self._publisher.enabled
            and submittable
            and summary.error_count == 0
            and not row["proposal_batch_id"],
            can_refresh_status=self._publisher.enabled
            and (
                status == S.submitted_to_gitlab
                or (status == S.submission_failed and uncertain)
                or (
                    status == S.merged and not row["merged_revision"] and not row["synced_at"]
                )  # retry the sync
                or (status == S.merged and legacy)  # re-check an earlier build's unproven merged revision
            ),
            publication=publication,
            source_document_state=source_state,
            branch_name=row["branch_name"] or self._publisher.branch_for(row["id"], row["document_id"]),
            merge_request=merge_request,
            submission=SubmissionInfo(
                attempts=row["submit_attempts"] or 0,
                last_attempt_at=_dt(row["last_attempt_at"]),
                error_code=row["error_code"],
                error_message=row["error_message"],
                uncertain=uncertain,
            ),
            template_id=row["template_id"],
            template_version=row["template_version"],
            template_current_version=self._current_template_version(row["template_id"]),
            edit_version=row["edit_version"] or 1,
            can_edit=status == S.draft,
            can_delete=status == S.draft
            or (status == S.conflict and not (row["submit_attempts"] or 0) and not row["mr_iid"]),
            new_document=new_document,
            document_fields=document_fields,
            merged_revision=None if legacy else row["merged_revision"],
            synced_at=_dt(row["synced_at"]),
            importance=importance,
            importance_required=creating and importance is None and status not in TERMINAL_STATUSES,
        )

    @staticmethod
    def _require_importance(row: Any) -> None:
        """A NEW document goes to review only with a level a person chose (an existing one is never blocked)."""
        if (row["operation"] or "update") == "create" and frontmatter_importance(
            row["proposed_content"]
        ) is None:
            raise ApiError(422, "importance_required", IMPORTANCE_REQUIRED_MESSAGE, {"field": IMPORTANCE_KEY})

    def _mark_conflict(
        self,
        user: UserContext,
        row: Any,
        allowed_from: set[str],
        current: str | None,
        *,
        reason: str | None = None,
    ) -> ApiError:
        if self._store.transition(
            row["id"], allowed_from, S.conflict.value, comment=reason, error_message=reason
        ):
            self._store.audit(
                user.user_id, "conflict_detected", row["id"], row["document_id"], current, S.conflict.value
            )
        if (row["operation"] or "update") == "create":
            return ApiError(
                409,
                "document_exists",
                reason
                or "Документ с таким ID или файл с таким путём уже появился в базе знаний. Ничего не "
                "перезаписано; измените ID в новом предложении.",
                {"document_id": row["document_id"], "path": row["document_path"]},
            )
        return ApiError(
            409,
            "revision_conflict",
            "Исходный документ изменился после создания предложения. Ничего не перезаписано; "
            "создайте новое предложение на основе актуальной версии.",
            {"current_revision": current or "", "base_revision": row["base_revision"]},
        )

    def _store_mr(self, proposal_id: str, mr: MergeRequestRef) -> dict[str, Any]:
        return {
            "mr_iid": mr.iid or None,
            "external_url": mr.url,
            "mr_state": mr.state,
            "mr_source_branch": mr.source_branch,
            "mr_target_branch": mr.target_branch,
            "mr_checked_at": _now().isoformat(),
        }

    # --- commands ----------------------------------------------------------------------------------
    async def create(self, user: UserContext, payload: DraftCreate) -> ProposalDetail:
        if payload.client_request_id:
            existing = self._store.find_client_request(user.user_id, payload.client_request_id)
            if existing is not None:  # a retried request: the same draft, never a second one
                return await self._detail(existing, user)
        doc = await self._document(payload.document_id, user)
        if payload.base_revision != doc.revision:
            raise ApiError(
                409,
                "revision_conflict",
                "Документ изменился после начала редактирования. Обновите страницу и повторите правку.",
                {"current_revision": doc.revision, "base_revision": payload.base_revision},
            )
        # Committed in the line endings and with the BOM of the file it changes: the MR diff is the diff shown here.
        if payload.fields is not None:
            proposed = compose_edit(doc.raw, payload.fields, payload.body or "")
        else:
            proposed = match_line_format(doc.raw, payload.proposed_content or "")
        issues = (
            await off_loop(  # M13.1 R5 / PRE-03: the parse never holds the event loop; the insert stays below
                validate_proposal,
                doc,
                proposed,
                payload.origin,
                max_bytes=self._max_bytes,
                knowledge_prefix=self._prefix,
                structured_tables=self.structured_tables,
            )
        )
        diff = compute_diff(doc.raw, proposed, doc.path)
        proposal_id = uuid.uuid4().hex
        now = _now().isoformat()
        try:
            self._insert_update(proposal_id, now, doc, proposed, payload, user, issues, diff)
        except DuplicateClientRequest as dup:  # a concurrent retry of the same request created it first
            return await self._detail(dup.row, user)
        self._store.audit(user.user_id, "created", proposal_id, doc.id, doc.revision, S.draft.value)
        logger.info(
            "proposal created id=%s document=%s errors=%d",
            proposal_id,
            doc.id,
            sum(1 for i in issues if i.severity == "error"),
        )
        return await self._detail(self._row(proposal_id), user)

    async def edit_start(self, user: UserContext, document_id: str) -> DocumentEditStart:
        """The unified editor's form of the reader's current revision (a hidden document is the 404 of a missing one)."""
        doc = await self._document(document_id, user)
        try:
            view = edit_view(doc.raw)
        except FrontmatterError as exc:
            raise ApiError(422, exc.code, exc.message, {"field": "frontmatter"}) from exc
        return DocumentEditStart(
            document_id=doc.id, revision=doc.revision, path=doc.path, metadata=view.metadata, body=view.body
        )

    async def check_edit(
        self, user: UserContext, request: DocumentEditCheckRequest
    ) -> AuthoringCheckResponse:
        """The unified editor's live check (docs/UNIFIED_DOCUMENT_EDITOR.md): the file the form would propose, its
        validation against the base revision and the preview. Nothing is stored."""
        doc = await self._document(request.document_id, user)
        if request.proposal_id:
            row = await self.readable_row(user, request.proposal_id)
            if row["document_id"] != doc.id or (row["operation"] or "update") == "create":
                raise ApiError(404, "proposal_not_found", "Предложение не найдено.")
            start, base = (
                row["proposed_content"],
                doc.model_copy(update={"raw": row["base_content"], "path": row["document_path"]}),
            )
        else:
            if request.base_revision != doc.revision:
                raise ApiError(
                    409,
                    "revision_conflict",
                    "Документ изменился после начала редактирования. Обновите страницу и повторите правку.",
                    {"current_revision": doc.revision, "base_revision": request.base_revision},
                )
            start, base = doc.raw, doc
        content = compose_edit(start, request.fields, request.body)
        issues = await off_loop(  # M13.1 R5 / PRE-03: the live check never holds the event loop
            validate_proposal,
            base,
            content,
            request.origin,
            max_bytes=self._max_bytes,
            knowledge_prefix=self._prefix,
            structured_tables=self.structured_tables,
        )
        return AuthoringCheckResponse(
            content=content,
            path=base.path,
            validation=issues,
            preview_html=await self.authoring.preview_html(user, request.body),
            id_available=True,
            path_available=True,
            error_count=sum(1 for i in issues if i.severity == "error"),
            warning_count=sum(1 for i in issues if i.severity == "warning"),
        )

    def _insert_update(
        self,
        proposal_id: str,
        now: str,
        doc: Any,
        proposed: str,
        payload: DraftCreate,
        user: UserContext,
        issues: list[Any],
        diff: Any,
    ) -> None:
        self._store.insert(
            {
                "id": proposal_id,
                "document_id": doc.id,
                "document_title": doc.title,
                "document_path": doc.path,
                "source": doc.source,
                "base_revision": doc.revision,
                "base_content": doc.raw,
                "proposed_content": proposed,
                "reason": payload.reason.strip(),
                "origin": payload.origin,
                "author": user.user_id,
                "status": S.draft.value,
                "validation_json": json.dumps([i.model_dump() for i in issues], ensure_ascii=False),
                "additions": diff.additions,
                "deletions": diff.deletions,
                "review_comment": None,
                "created_at": now,
                "updated_at": now,
                "branch_name": self._publisher.branch_for(proposal_id, doc.id),
                "client_request_id": payload.client_request_id,
            }
        )

    # --- new documents (operation=create) --------------------------------------------------------
    @staticmethod
    def _raise_taken(check: NewDocumentCheck) -> None:
        issue = check.taken_issue()
        if issue is not None:
            raise ApiError(
                409,
                issue.code,
                issue.message,
                {"field": issue.field or "", "validation": [i.model_dump() for i in check.issues]},
            )

    async def create_new_document(self, user: UserContext, payload: NewDocumentDraftCreate) -> ProposalDetail:
        """Persist a draft of a NEW document. Nothing is written to the knowledge base or GitLab.
        Without `template_id` it is a blank document (`SEM-DOC-NNN`, the chosen type, no `template`)."""
        authoring = self.authoring
        template = authoring.template(payload.template_id) if payload.template_id else None
        if payload.client_request_id:
            existing = self._store.find_client_request(user.user_id, payload.client_request_id)
            if existing is not None:  # a retried request: the same draft, never a second one
                return await self._detail(existing, user)
        async with self._create_lock:  # ID allocation + insert are one step: no two drafts get the same ID
            metadata = payload.metadata
            if not metadata.id.strip():
                metadata = metadata.model_copy(update={"id": await authoring.allocate_id(user, template)})
            check = await authoring.check_new_document(
                user, template.id if template else None, metadata, payload.body, payload.path, payload.origin
            )
            self._raise_taken(check)
            document_id = metadata.id.strip()
            proposal_id = uuid.uuid4().hex
            try:
                self._insert_create(
                    user,
                    proposal_id,
                    template_id=template.id if template else None,
                    template_version=template.version if template else None,
                    document_id=document_id,
                    title=metadata.title.strip(),
                    check=check,
                    reason=payload.reason,
                    origin=payload.origin,
                    client_request_id=payload.client_request_id,
                )
            except DuplicateClientRequest as dup:
                return await self._detail(dup.row, user)
        self._store.audit(user.user_id, "created_new_document", proposal_id, document_id, None, S.draft.value)
        logger.info("new-document draft created id=%s errors=%d", proposal_id, len(check.errors))
        return await self._detail(self._row(proposal_id), user)

    def _insert_create(
        self,
        user: UserContext,
        proposal_id: str,
        *,
        template_id: str | None,
        template_version: int | None,
        document_id: str,
        title: str,
        check: Any,
        reason: str,
        origin: str,
        client_request_id: str | None,
    ) -> None:
        diff = compute_diff("", check.content, check.path)
        now = _now().isoformat()
        self._store.insert(
            {
                "id": proposal_id,
                "operation": "create",
                "template_id": template_id,
                "template_version": template_version,
                "document_id": document_id,
                "document_title": title,
                "document_path": check.path,
                "source": self._repository.source,
                "base_revision": "",
                "base_content": "",
                "proposed_content": check.content,
                "reason": reason.strip(),
                "origin": origin,
                "author": user.user_id,
                "status": S.draft.value,
                "validation_json": json.dumps([i.model_dump() for i in check.issues], ensure_ascii=False),
                "additions": diff.additions,
                "deletions": diff.deletions,
                "review_comment": None,
                "created_at": now,
                "updated_at": now,
                "branch_name": self._publisher.branch_for(proposal_id, document_id),
                "client_request_id": client_request_id,
            }
        )

    async def create_imported(
        self,
        user: UserContext,
        content: str,
        *,
        reason: str,
        client_request_id: str | None,
    ) -> ProposalDetail:
        """Import Markdown that already has VALID YAML: the original metadata and stable ID are kept
        verbatim; it is still only a draft proposal (approved only through review + merge)."""
        if client_request_id:
            existing = self._store.find_client_request(user.user_id, client_request_id)
            if existing is not None:
                return await self._detail(existing, user)
        parsed = await off_loop(parse_document, content)  # M13.1 R5: off the event loop
        # only load-tolerated errors: name the one that is there
        if parsed.errors and not parsed.fatal_errors:
            if any(i.code == "invalid_importance" for i in parsed.errors):  # say which values are allowed
                raise ApiError(
                    422, "invalid_importance", INVALID_IMPORTANCE_MESSAGE, {"field": IMPORTANCE_KEY}
                )
            table = parsed.errors[0]  # today `structured_table_invalid`: block number + reason (DEF-M12-020)
            raise ApiError(422, table.code, table.message, {"field": table.field or "body"})
        if not parsed.is_valid:
            raise ApiError(
                422,
                "import_invalid",
                "YAML документа некорректен: сначала примите сгенерированные метаданные.",
            )
        document_id = str(parsed.metadata["id"])
        template_id = parsed.metadata.get("template")
        template = self.authoring.registry.get(str(template_id)) if template_id else None
        version = parsed.metadata.get("template_version")
        if template is not None and isinstance(version, int):
            template = self.authoring.registry.get(template.id, version) or template
        async with self._create_lock:
            check = await self.authoring.check_content(
                user,
                template,
                _normalize_newlines(content),
                suggest_path(document_id, self._prefix),
                "import",
                document_id,
            )
            self._raise_taken(check)
            proposal_id = uuid.uuid4().hex
            try:
                self._insert_create(
                    user,
                    proposal_id,
                    template_id=template.id if template else None,
                    template_version=template.version if template else None,
                    document_id=document_id,
                    title=str(parsed.metadata["title"]),
                    check=check,
                    reason=reason,
                    origin="import",
                    client_request_id=client_request_id,
                )
            except DuplicateClientRequest as dup:
                return await self._detail(dup.row, user)
        self._store.audit(user.user_id, "imported_document", proposal_id, document_id, None, S.draft.value)
        return await self._detail(self._row(proposal_id), user)

    async def save_draft(self, user: UserContext, proposal_id: str, payload: DraftUpdate) -> ProposalDetail:
        """Save an editable draft. Only `draft` proposals change; a stale `expected_version` is a 409."""
        row = self._row(proposal_id)
        await self._refuse_withheld(user, row)  # PRE-05
        if _status(row["status"]) != S.draft:
            raise ApiError(
                409, "draft_not_editable", "Редактировать можно только черновик (до «Готово к ревью»)."
            )
        if payload.expected_version != (row["edit_version"] or 1):
            raise ApiError(
                409,
                "draft_modified",
                "Черновик изменён в другом окне или другим пользователем. Ваш текст не потерян: "
                "скопируйте его и обновите страницу.",
                {"current_version": str(row["edit_version"] or 1)},
            )
        # The STORED origin decides the reason bound: only a draft the bulk import created carries its long reason
        # (every contested relation, DEF-16 post-audit); a request cannot lift the bound by saying `origin: import`.
        if (
            payload.reason is not None
            and len(payload.reason) > MAX_REASON_CHARS
            and row["origin"] != "import"
        ):
            raise ApiError(
                422,
                "validation_failed",
                f"Причина черновика длиннее {MAX_REASON_CHARS} символов.",
                {"field": "reason"},
            )
        fields: dict[str, Any] = {}
        origin = payload.origin or row["origin"]
        if (row["operation"] or "update") == "create":
            if payload.metadata is None or payload.body is None:
                raise ApiError(422, "validation_failed", "Для нового документа нужны поля metadata и body.")
            metadata = payload.metadata
            if not metadata.id.strip():
                metadata = metadata.model_copy(update={"id": row["document_id"]})
            elif metadata.id.strip() != row["document_id"]:
                raise ApiError(
                    422,
                    "document_id_immutable",
                    f"ID документа выделен при создании черновика и не меняется: {row['document_id']}.",
                    {"field": "id"},
                )
            check = await self.authoring.check_new_document(
                user,
                row["template_id"],
                metadata,
                payload.body,
                payload.path,
                origin,
                exclude_proposal_id=proposal_id,
                template_version=row["template_version"],
            )
            self._raise_taken(check)
            document_id = metadata.id.strip()
            diff = compute_diff("", check.content, check.path)
            fields.update(
                document_id=document_id,
                document_title=metadata.title.strip(),
                document_path=check.path,
                proposed_content=check.content,
                validation_json=json.dumps([i.model_dump() for i in check.issues], ensure_ascii=False),
                additions=diff.additions,
                deletions=diff.deletions,
                branch_name=self._publisher.branch_for(proposal_id, document_id),
            )
        else:
            if payload.fields is not None:
                # The form applies to the STORED text of this version (expected_version): a change made in the raw
                # editor to a key the form does not show stays.
                proposed = compose_edit(row["proposed_content"], payload.fields, payload.body or "")
            elif payload.proposed_content is not None:
                proposed = match_line_format(row["base_content"], payload.proposed_content)
            else:
                raise ApiError(
                    422,
                    "validation_failed",
                    "Для изменения документа нужно поле proposed_content или форма редактора (fields и body).",
                )
            doc = await self._document(row["document_id"], user)
            issues = (
                await off_loop(  # M13.1 R5: off the event loop; the guarded save stays below, on the loop
                    validate_proposal,
                    doc.model_copy(update={"raw": row["base_content"], "path": row["document_path"]}),
                    proposed,
                    origin,
                    max_bytes=self._max_bytes,
                    knowledge_prefix=self._prefix,
                    structured_tables=self.structured_tables,
                )
            )
            diff = compute_diff(row["base_content"], proposed, row["document_path"])
            fields.update(
                proposed_content=proposed,
                validation_json=json.dumps([i.model_dump() for i in issues], ensure_ascii=False),
                additions=diff.additions,
                deletions=diff.deletions,
            )
        if payload.reason is not None:
            fields["reason"] = payload.reason.strip()
        fields["origin"] = origin
        if not self._store.save_draft(proposal_id, payload.expected_version, **fields):
            raise ApiError(409, "draft_modified", "Черновик изменился параллельно; обновите страницу.")
        self._store.audit(
            user.user_id,
            "draft_saved",
            proposal_id,
            fields.get("document_id", row["document_id"]),
            None,
            S.draft.value,
        )
        return await self._detail(self._row(proposal_id), user)

    async def delete_draft(self, user: UserContext, proposal_id: str) -> None:
        row = self._row(proposal_id)
        if not self._store.delete_draft(proposal_id):
            raise ApiError(
                409,
                "draft_not_deletable",
                "Удалить можно только черновик, который ещё не отправлялся в GitLab.",
            )
        self._store.audit(user.user_id, "draft_deleted", proposal_id, row["document_id"], None, None)
        logger.info("draft deleted id=%s", proposal_id)

    async def _fresh_new_document_check(self, user: UserContext, row: Any) -> NewDocumentCheck:
        authoring = self.authoring
        template = (
            authoring.template(row["template_id"], row["template_version"]) if row["template_id"] else None
        )
        return await authoring.check_content(
            user,
            template,
            row["proposed_content"],
            row["document_path"],
            row["origin"],
            row["document_id"],
            exclude_proposal_id=row["id"],
            fresh=True,
        )

    async def get(self, user: UserContext, proposal_id: str) -> ProposalDetail:
        return await self._detail(await self.readable_row(user, proposal_id), user)

    def row_of(self, proposal_id: str) -> Any:
        """The stored proposal (404 when there is none) — for the proposal batch service of the same process."""
        return self._row(proposal_id)

    def may_read(self, user: UserContext, row: Any, snapshot: KnowledgeSnapshot | None) -> bool:
        return self._may_read(user, row, snapshot)

    async def reader_snapshot(self, user: UserContext) -> KnowledgeSnapshot | None:
        return await self._reader_snapshot(user)

    @property
    def publisher(self) -> ProposalPublisher:
        return self._publisher

    @property
    def store(self) -> ProposalStore:
        return self._store

    @property
    def app_url(self) -> str:
        return self._app_url

    async def review_issues(self, user: UserContext, row: Any) -> tuple[list[ValidationIssue], str | None]:
        """What «Готово к ревью» and the GitLab submission check, WITHOUT changing anything (a proposal batch's check,
        docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b): validation, the importance a new document needs, the ID and path of a
        new document against the snapshot the CALLER refreshed once for the whole batch, and the base revision of an
        update against the source read now. Returns the issues and, for an update, the source's current revision."""
        issues: list[ValidationIssue] = []
        if (row["operation"] or "update") == "create":
            authoring = self.authoring
            template = (
                authoring.template(row["template_id"], row["template_version"])
                if row["template_id"]
                else None
            )
            check = await authoring.check_content(
                user,
                template,
                row["proposed_content"],
                row["document_path"],
                row["origin"],
                row["document_id"],
                exclude_proposal_id=row["id"],
            )
            issues.extend(check.issues)
            if frontmatter_importance(row["proposed_content"]) is None:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="importance_required",
                        message=IMPORTANCE_REQUIRED_MESSAGE,
                        field=IMPORTANCE_KEY,
                    )
                )
            return issues, None
        try:
            doc = await self._document(row["document_id"], user)
        except ApiError as exc:
            return [ValidationIssue(severity="error", code=exc.code, message=exc.message)], None
        issues.extend(
            validate_proposal(
                doc.model_copy(update={"raw": row["base_content"], "path": row["document_path"]}),
                row["proposed_content"],
                row["origin"],
                max_bytes=self._max_bytes,
                knowledge_prefix=self._prefix,
                structured_tables=self.structured_tables,
            )
        )
        current = await self._fresh_revision(row["document_id"], user)
        if current != row["base_revision"]:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="revision_conflict",
                    message="Исходный документ изменился после создания предложения: создайте новое предложение на "
                    "основе актуальной версии.",
                )
            )
        return issues, current

    async def list_proposals(
        self,
        user: UserContext,
        status: ProposalStatus | None,
        document_id: str | None,
        *,
        exclude_own: bool = False,
        open_only: bool = False,
    ) -> ProposalList:
        """`exclude_own`: leave out the caller's own proposals (nobody reviews their own change — the «Ревью»
        list). `open_only`: only `OPEN_STATUSES` (the work still in progress — the «Предложения» count).
        Only drafts this reader may read are listed (DEF-36, `may_read_draft`); `total` counts what is listed."""
        rows = self._store.list_rows(
            status.value if status else None,
            document_id,
            exclude_author=user.user_id if exclude_own else None,
            open_only=open_only,
        )
        others = any(r["author"] != user.user_id for r in rows)
        updates = any((r["operation"] or "update") != "create" for r in rows)
        snapshot = await self._reader_snapshot(user) if others or updates else None
        items: list[ProposalSummary] = []
        for r in rows:
            if not self._may_read(user, r, snapshot):
                continue
            if base_hidden(r, snapshot):  # PRE-05: the author's own draft of a document they no longer see
                if document_id:
                    continue  # a filter by a document the reader cannot see answers nothing (no existence oracle)
                items.append(self._withheld_summary(r))
            else:
                items.append(self._summary(r))
        return ProposalList(items=items, total=len(items))

    async def reject(self, user: UserContext, proposal_id: str, comment: str | None) -> ProposalDetail:
        row = self._row(proposal_id)
        status = _status(row["status"])
        if status == S.submission_failed and row["uncertain"]:
            raise ApiError(
                409,
                "submission_uncertain",
                "Результат записи в GitLab не подтверждён: сначала проверьте статус в GitLab или повторите отправку.",
            )
        allowed = {S.draft.value, S.ready_for_review.value, S.submission_failed.value}
        if not self._store.transition(proposal_id, allowed, S.rejected.value, comment):
            if _status(self._row(proposal_id)["status"]) in (S.submitted_to_gitlab, S.submitting):
                raise ApiError(
                    409,
                    "invalid_transition",
                    "Предложение уже отправлено в GitLab MR: отклонить или закрыть его можно только в GitLab.",
                )
            raise ApiError(409, "invalid_transition", "Предложение уже закрыто и не может быть отклонено.")
        self._store.audit(
            user.user_id, "rejected", proposal_id, row["document_id"], row["base_revision"], S.rejected.value
        )
        return await self._detail(self._row(proposal_id), user)

    async def mark_ready(self, user: UserContext, proposal_id: str) -> ProposalDetail:
        row = self._row(proposal_id)
        await self._refuse_withheld(user, row)  # PRE-05: never a conflict transition on a hidden base
        if _status(row["status"]) != S.draft:
            raise ApiError(
                409, "invalid_transition", "Отметить «Готово к ревью» можно только новое предложение."
            )
        if any(i.severity == "error" for i in self._issues(row)):
            raise ApiError(422, "validation_failed", "Исправьте ошибки валидации перед отправкой на ревью.")
        self._require_importance(row)
        current: str | None = None
        if (row["operation"] or "update") == "create":
            check = await self._fresh_new_document_check(user, row)
            taken = check.taken_issue()
            if taken is not None:
                raise self._mark_conflict(user, row, {S.draft.value}, None, reason=taken.message)
            if check.errors:
                raise ApiError(
                    422, "validation_failed", "Документ не проходит валидацию: " + check.errors[0].message
                )
        else:
            current = await self._fresh_revision(row["document_id"], user)
            if current != row["base_revision"]:
                raise self._mark_conflict(user, row, {S.draft.value}, current)
        if not self._store.transition(proposal_id, {S.draft.value}, S.ready_for_review.value):
            raise ApiError(409, "invalid_transition", "Статус предложения изменился параллельно.")
        self._store.audit(
            user.user_id,
            "marked_ready_for_review",
            proposal_id,
            row["document_id"],
            row["base_revision"],
            S.ready_for_review.value,
        )
        return await self._detail(self._row(proposal_id), user)

    async def submit(self, user: UserContext, proposal_id: str) -> ProposalDetail:
        """Create (or find) the GitLab branch, commit and MR for a reviewed proposal."""
        row = self._row(proposal_id)
        await self._refuse_withheld(user, row)  # PRE-05
        if not self._publisher.enabled:
            raise ApiError(
                503,
                "gitlab_proposals_disabled",
                "Создание Merge Request в GitLab отключено (GITLAB_PROPOSALS_ENABLED=false). "
                "Предложение остаётся локальным.",
            )
        if row["proposal_batch_id"]:
            raise ApiError(
                409,
                "proposal_in_batch",
                "Документ входит в пакет предложений: отправьте пакет целиком одним Merge Request или исключите "
                "документ из пакета.",
                {"proposal_batch_id": row["proposal_batch_id"]},
            )
        status = _status(row["status"])
        allowed = {S.ready_for_review.value, S.submission_failed.value}
        if self._submitting_is_stale(row):
            allowed.add(S.submitting.value)
        elif status not in (S.ready_for_review, S.submission_failed):
            raise ApiError(
                409,
                "invalid_transition",
                "Отправить в GitLab можно только предложение «Готово к ревью» или после ошибки отправки.",
            )
        uncertain_before = bool(row["uncertain"])
        creating = (row["operation"] or "update") == "create"
        current: str | None = None
        if creating:
            if not (
                uncertain_before or row["mr_iid"]
            ):  # an MR that may already exist is the publisher's to find
                self._require_importance(row)
            # Re-validate and re-check ID/path against the fresh source. After an uncertain attempt
            # the file may be OUR commit on the proposal branch — the publisher decides by state.
            check = await self._fresh_new_document_check(user, row)
            taken = check.taken_issue()
            if taken is not None and not (uncertain_before or row["mr_iid"]):
                raise self._mark_conflict(user, row, allowed, None, reason=taken.message)
            if any(
                i.severity == "error" and i.code not in ("document_id_taken", "document_path_taken")
                for i in check.issues
            ):
                raise ApiError(
                    422, "validation_failed", "Предложение не проходит валидацию; отправка отменена."
                )
        else:
            # Re-validate the stored content against the current rules before anything is written.
            doc = await self._document(row["document_id"], user)
            issues = validate_proposal(
                doc.model_copy(update={"raw": row["base_content"], "path": row["document_path"]}),
                row["proposed_content"],
                row["origin"],
                max_bytes=self._max_bytes,
                knowledge_prefix=self._prefix,
                structured_tables=self.structured_tables,
            )
            if any(i.severity == "error" for i in issues):
                raise ApiError(
                    422, "validation_failed", "Предложение не проходит валидацию; отправка отменена."
                )
            current = await self._fresh_revision(row["document_id"], user)
            if current != row["base_revision"] and not (uncertain_before or row["mr_iid"]):
                # With an uncertain earlier attempt the commit may be ours: the publisher decides by state.
                raise self._mark_conflict(user, row, allowed, current)
        attempts = (row["submit_attempts"] or 0) + 1
        if not self._store.transition(
            proposal_id,
            allowed,
            S.submitting.value,
            submit_attempts=attempts,
            last_attempt_at=_now().isoformat(),
        ):
            raise ApiError(409, "submission_in_progress", "Предложение уже отправляется в GitLab.")
        self._store.audit(
            user.user_id,
            "submission_started",
            proposal_id,
            row["document_id"],
            row["base_revision"],
            S.submitting.value,
        )
        publication = ProposalForPublication(
            proposal_id=row["id"],
            operation="create" if creating else "update",
            document_id=row["document_id"],
            document_path=row["document_path"],
            base_revision=row["base_revision"],
            proposed_content=row["proposed_content"],
            reason=row["reason"],
            document_title=row["document_title"],
            author=row["author"],
            additions=row["additions"],
            deletions=row["deletions"],
            proposal_url=f"{self._app_url}/proposals/{row['id']}" if self._app_url else None,
        )
        try:
            result = await self._publisher.publish_proposal(publication, user)
        except PublicationError as exc:
            self._fail(user, row, exc.code, exc.message, uncertain=exc.uncertain)
            if exc.code == "gitlab_write_target_not_allowed":
                status_code = 403
            elif exc.code == "gitlab_branch_conflict":
                status_code = 409
            else:
                status_code = 503 if not exc.retryable else 502
            raise ApiError(
                status_code,
                exc.code,
                exc.message,
                {"proposal_status": S.submission_failed.value, "proposal_preserved": "true"},
            ) from exc
        except Exception:
            # Unknown outcome: never leave the proposal stuck in "submitting".
            self._fail(
                user, row, "submission_error", "Непредвиденная ошибка при отправке в GitLab.", uncertain=True
            )
            raise
        if result.state == "conflict" or result.merge_request is None:
            raise self._mark_conflict(
                user, row, {S.submitting.value}, current, reason=result.message if creating else None
            )
        mr = result.merge_request
        self._store.transition(
            proposal_id,
            {S.submitting.value},
            S.submitted_to_gitlab.value,
            branch_name=mr.source_branch,
            error_code=None,
            error_message=None,
            uncertain=0,
            **self._store_mr(proposal_id, mr),
        )
        self._store.audit(
            user.user_id,
            "merge_request_opened" if result.state == "created" else "merge_request_found",
            proposal_id,
            row["document_id"],
            row["base_revision"],
            S.submitted_to_gitlab.value,
        )
        detail = await self._detail(self._row(proposal_id), user)
        if mr.state in ("merged", "closed"):  # an existing MR may already be decided
            return await self.refresh_status(user, proposal_id)
        return detail

    def _fail(self, user: UserContext, row: Any, code: str, message: str, *, uncertain: bool) -> None:
        self._store.transition(
            row["id"],
            {S.submitting.value},
            S.submission_failed.value,
            error_code=code,
            error_message=message[:500],
            uncertain=1 if uncertain else 0,
        )
        self._store.audit(
            user.user_id,
            "submission_failed",
            row["id"],
            row["document_id"],
            row["base_revision"],
            S.submission_failed.value,
        )
        logger.warning("proposal %s submission failed: %s (uncertain=%s)", row["id"], code, uncertain)

    async def refresh_status(self, user: UserContext, proposal_id: str) -> ProposalDetail:
        """Ask GitLab for the MR state. `merged` is recorded only when GitLab reports it."""
        row = self._row(proposal_id)
        status = _status(row["status"])
        if not self._publisher.enabled:
            raise ApiError(503, "gitlab_proposals_disabled", "Интеграция с GitLab MR отключена.")
        if status not in (S.submitted_to_gitlab, S.submission_failed, S.merged, S.rejected):
            raise ApiError(409, "invalid_transition", "Предложение ещё не отправлялось в GitLab.")
        try:
            mr = await self._publisher.merge_request_state(
                row["id"],
                row["document_id"],
                row["mr_iid"],
                branch=row["branch_name"] if row["proposal_batch_id"] else None,  # a member: the batch's MR
            )
        except PublicationError as exc:
            raise ApiError(502, exc.code, exc.message) from exc
        if mr is None:
            if status == S.submission_failed:
                # Uncertain earlier attempt and no MR in GitLab: the next submit will inspect the branch.
                self._store.update(proposal_id, uncertain=0, mr_checked_at=_now().isoformat())
                return await self._detail(self._row(proposal_id), user)
            raise ApiError(
                502,
                "merge_request_missing",
                "GitLab не нашёл Merge Request этого предложения (возможно, удалён).",
            )
        fields = self._store_mr(proposal_id, mr)
        if status == S.submission_failed:
            # The lost answer hid a created MR: adopt it instead of creating another one.
            self._store.transition(
                proposal_id,
                {S.submission_failed.value},
                S.submitted_to_gitlab.value,
                error_code=None,
                error_message=None,
                uncertain=0,
                **fields,
            )
            self._store.audit(
                user.user_id,
                "merge_request_found",
                proposal_id,
                row["document_id"],
                row["base_revision"],
                S.submitted_to_gitlab.value,
            )
            status = S.submitted_to_gitlab
        else:
            self._store.update(proposal_id, **fields)
        if status == S.submitted_to_gitlab and mr.state == "merged":
            if self._store.transition(proposal_id, {S.submitted_to_gitlab.value}, S.merged.value):
                self._store.audit(
                    user.user_id,
                    "merged_in_gitlab",
                    proposal_id,
                    row["document_id"],
                    row["base_revision"],
                    S.merged.value,
                )
                await self._sync_after_merge(user, proposal_id, mr)
        elif status == S.merged and not row["merged_revision"] and not row["synced_at"]:
            await self._sync_after_merge(user, proposal_id, mr)  # an earlier sync failed: try again
        elif status == S.merged and _unproven_merged_revision(row):
            await self._recheck_merged_revision(user, proposal_id, mr)
        elif status == S.submitted_to_gitlab and mr.state == "closed":
            if self._store.transition(
                proposal_id,
                {S.submitted_to_gitlab.value},
                S.rejected.value,
                comment="Merge Request закрыт в GitLab без merge.",
            ):
                self._store.audit(
                    user.user_id,
                    "merge_request_closed",
                    proposal_id,
                    row["document_id"],
                    row["base_revision"],
                    S.rejected.value,
                )
        else:
            self._store.audit(
                user.user_id,
                "merge_request_checked",
                proposal_id,
                row["document_id"],
                row["base_revision"],
                _status(self._row(proposal_id)["status"]).value,
            )
        return await self._detail(self._row(proposal_id), user)

    async def sync_merged_batch(
        self, user: UserContext, proposal_ids: list[str], mr: MergeRequestRef, operation_id: str
    ) -> None:
        """A merged proposal batch: ONE knowledge sync, then each member's merged revision is attributed exactly as for
        a single proposal (its own text, GitLab's own evidence that the revision is part of the batch's MR)."""
        try:
            if self._on_merged is not None:
                await self._on_merged()
        except RepositoryUnavailableError:
            logger.warning(
                "knowledge sync after the merge of batch %s failed; next status check retries", operation_id
            )
            return
        for proposal_id in proposal_ids:
            await self._sync_after_merge(user, proposal_id, mr, refresh=False)

    async def _sync_after_merge(
        self, user: UserContext, proposal_id: str, mr: MergeRequestRef, *, refresh: bool = True
    ) -> None:
        """After GitLab confirmed the merge: re-sync the knowledge base and the search index, record
        the revision the document now has on the knowledge branch — only when GitLab proves it is this MR's — then
        hand over to publication. A failure here never undoes the merge; the next status check retries.
        `refresh=False`: the caller has just synced (a merged batch syncs once for all its members)."""
        row = self._row(proposal_id)
        try:
            if self._on_merged is not None and refresh:
                await self._on_merged()
            revision = await self._repository.current_revision(row["document_id"], user)
            record = await self._repository.get_document(row["document_id"], user) if revision else None
        except (DocumentNotFoundError, DuplicateDocumentIdError):
            revision, record = None, None
        except RepositoryUnavailableError:
            logger.warning("knowledge sync after merge failed for %s; next status check retries", proposal_id)
            return
        if revision is None:
            logger.warning("merged document of %s is not visible on the knowledge branch yet", proposal_id)
            return
        if record is None or record.revision != revision:
            # The snapshot has not caught up with the file's fresh revision (a sync read failed or is behind): the
            # text cannot be compared yet. Not a verdict — the next status check retries, as after an unavailable
            # GitLab (independent verification of 0193ffc, F1).
            logger.warning(
                "knowledge snapshot of %s is behind the merged revision; next status check retries",
                proposal_id,
            )
            return
        # The revision the document has NOW is this draft's merged revision only when BOTH hold (DEF-M12-001):
        # - its text is exactly the draft's text (a reviewer who amended the MR merged another text, G-3b);
        # - GitLab itself shows the revision as part of this MR: its merge commit, its squash commit, or one of its
        #   own commits. Equal text proves nothing — a direct commit with the same text, another MR's commit with
        #   the same text, a rename or a change-and-revert landing before this status check all have it.
        # Otherwise nothing is attributed: the sync is done, the merged revision stays unknown, never guessed later.
        text_matches = _normalize_newlines(record.raw) == _normalize_newlines(row["proposed_content"])
        evidence = None
        if text_matches:
            try:
                evidence = await self._publisher.merged_revision_evidence(mr, revision)
            except PublicationError:
                # GitLab could not be asked: not a verdict — the proposal stays merged_pending_sync, the next status
                # check retries (as after an unavailable knowledge branch).
                logger.warning(
                    "GitLab could not confirm the merged revision of %s; next status check retries",
                    proposal_id,
                )
                return
        if evidence is not None:
            self._store.update(
                proposal_id,
                merged_revision=revision,
                merged_revision_proof=evidence,
                unproven_revision=None,
                synced_at=_now().isoformat(),
            )
            self._store.audit(
                user.user_id, "knowledge_synced", proposal_id, row["document_id"], revision, S.merged.value
            )
            logger.info("merged revision of %s attributed by GitLab evidence: %s", proposal_id, evidence)
        else:
            # Equal text without GitLab's proof is still a claim on that revision: no other draft is named for it.
            self._store.update(
                proposal_id,
                synced_at=_now().isoformat(),
                unproven_revision=revision if text_matches else None,
            )
            self._store.audit(
                user.user_id,
                "knowledge_synced_revision_not_attributed",
                proposal_id,
                row["document_id"],
                revision,
                S.merged.value,
            )
            logger.info(
                "current revision of the merged document of %s is not attributed (%s)",
                proposal_id,
                "GitLab does not show it in the MR" if text_matches else "its text is not the proposal's",
            )
        if self._after_sync is not None:
            try:
                await self._after_sync(user, row["document_id"], revision, proposal_id)
            except Exception:  # publication is a separate lifecycle: it never blocks the merge
                logger.exception("post-merge publication hook failed for %s", proposal_id)

    async def _recheck_merged_revision(
        self, user: UserContext, proposal_id: str, mr: MergeRequestRef
    ) -> None:
        """Re-audit NEW-1 (DEF-M12-001): a `merged_revision` an earlier build recorded from text equality alone (no
        `merged_revision_proof`) is re-checked against GitLab on «Проверить статус» — exactly that revision, with the
        same evidence as a fresh attribution. Proven → kept, with its proof. Not proven → it was never this MR's
        revision: it becomes an unproven claim (`unproven_revision`), `changed_after_merge`, never re-attributed.
        GitLab not answering → no verdict: unchanged, still not trusted, the next status check retries."""
        row = self._row(proposal_id)
        revision = str(row["merged_revision"])
        try:
            evidence = await self._publisher.merged_revision_evidence(mr, revision)
        except PublicationError:
            logger.warning(
                "GitLab could not re-check the recorded merged revision of %s; next status check retries",
                proposal_id,
            )
            return
        if evidence is not None:
            self._store.update(proposal_id, merged_revision_proof=evidence)
            action = "merged_revision_confirmed"
        else:
            self._store.update(
                proposal_id, merged_revision=None, merged_revision_proof=None, unproven_revision=revision
            )
            action = "merged_revision_not_confirmed"
        self._store.audit(user.user_id, action, proposal_id, row["document_id"], revision, S.merged.value)
        logger.info(
            "recorded merged revision of %s re-checked with GitLab: %s", proposal_id, evidence or "no proof"
        )

    # Backwards-compatible name (POST /api/drafts/{id}/open-mr).
    open_merge_request = submit

    async def suggest(self, user: UserContext, payload: SuggestRequest) -> SuggestResponse:
        doc = await self._document(payload.document_id, user)
        if payload.base_revision != doc.revision:
            raise ApiError(
                409,
                "revision_conflict",
                "Документ изменился; обновите страницу.",
                {"current_revision": doc.revision},
            )
        try:
            proposed = await self._ai.suggest_edit(payload.instruction, doc.raw)
        except AIProviderError as exc:
            status = 503 if exc.code == "ai_edit_unsupported" else ai_error_status(exc.code)
            raise ApiError(status, exc.code, exc.message) from exc
        warnings = ["Черновик сгенерирован ИИ: проверьте каждое изменение перед созданием предложения."]
        if importance_changed(doc.raw, proposed):
            # Never silently applied: the person's level is put back and the refusal is said out loud.
            proposed = restore_importance(proposed, doc.raw)
            warnings.append(
                "ИИ предложил изменить уровень важности — это изменение отклонено: в предложении оставлен прежний "
                "уровень. Важность выбирает человек («Изменить важность» на странице документа)."
                if not importance_changed(doc.raw, proposed)
                # The line could not be put back on its own (an unusual YAML layout, never re-serialised): the
                # validation refuses the proposal until the person restores the level.
                else "ИИ предложил изменить уровень важности — это изменение недопустимо, и автоматически вернуть "
                "прежний уровень не удалось: верните строку `importance` вручную перед созданием предложения."
            )
        return SuggestResponse(
            document_id=doc.id,
            base_revision=doc.revision,
            proposed_content=proposed,
            mode=self._ai.mode,
            warnings=warnings,
        )
