"""Proposal batches: batch approval and ONE GitLab Merge Request (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b).

Built on the existing proposal lifecycle, not beside it:
- a batch groups ordinary draft proposals (`proposals.proposal_batch_id`); a member keeps its id, document id, history,
  revision and status, and its text stays in the proposals table only (nothing is copied, no knowledge is stored);
- the check runs the same validation as «Готово к ревью» and the GitLab submission (`ProposalService.review_issues`),
  side-effect free, and binds the result to the exact texts and revisions with a fingerprint;
- the approval is the same «Готово к ревью» decision, recorded for EVERY member in ONE transaction with the batch as the
  shared operation (`audit_events.operation_id`) — all members or none;
- the submission writes ONE branch, ONE commit with every member's file (GitLab applies all or none) and ONE MR; a
  member whose file changed is named and nothing is written; a lost answer is resolved by inspecting GitLab first;
- the merge stays the reviewers' decision in GitLab; after it, ONE sync and each member's merged revision attributed
  exactly as for a single proposal.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
import uuid
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.adapters.knowledge.base import RepositoryUnavailableError
from app.adapters.publishers.base import (
    BatchForPublication,
    MergeRequestRef,
    ProposalForPublication,
    PublicationError,
)
from app.authz import Action, AuthorizationPolicy
from app.domain.frontmatter_edit import set_frontmatter_value
from app.domain.importance import IMPORTANCE_KEY, frontmatter_importance
from app.domain.models import UserContext, ValidationIssue
from app.domain.proposal_batches import (
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_FILES,
    ApproveRequest,
    BatchCheck,
    BatchIssue,
    BatchMember,
    BatchMergeRequest,
    BatchOrigin,
    BatchSummary,
    CreateBatchRequest,
    ExcludedMember,
    MemberEditChange,
    MemberEditKind,
    MemberEditRequest,
    MemberEditResult,
    MembersPatch,
    ProposalBatchListItem,
    ProposalBatchOut,
)
from app.domain.proposals import ProposalStatus
from app.domain.schema import FrontmatterError, load_frontmatter, split_frontmatter
from app.errors import ApiError
from app.services.proposals import ProposalService, base_hidden, compute_diff

logger = logging.getLogger("skh.proposal_batches")

S = ProposalStatus
_DDL = (
    "CREATE TABLE IF NOT EXISTS proposal_batches (id TEXT PRIMARY KEY, author TEXT NOT NULL, title TEXT NOT NULL, "
    "origin TEXT NOT NULL, source_batch_id TEXT, state TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, "
    "excluded_json TEXT NOT NULL DEFAULT '[]', approved_by TEXT, approved_at TEXT, approved_fingerprint TEXT, "
    "branch_name TEXT, mr_iid TEXT, mr_url TEXT, mr_state TEXT, mr_source_branch TEXT, mr_target_branch TEXT, "
    "mr_checked_at TEXT, submit_attempts INTEGER NOT NULL DEFAULT 0, last_attempt_at TEXT, error_code TEXT, "
    "error_message TEXT, uncertain INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS proposal_batches_source ON proposal_batches (source_batch_id)",
    "CREATE INDEX IF NOT EXISTS proposals_batch ON proposals (proposal_batch_id)",
)
_BATCH_ID_LEN = 32
_BATCHABLE = (S.draft.value, S.ready_for_review.value)
# a member that left the open lifecycle: its batch can no longer take it to GitLab
_CLOSED_MEMBER = {S.rejected.value, S.conflict.value, S.merged.value}
_EDITABLE_STATES = ("open", "approved", "conflict")
SUBMITTING_STALE_AFTER = timedelta(minutes=5)
# Warnings of check_content the batch replaces with its own, batch-aware ones (a link to another member is resolved).
_REPLACED_WARNINGS = {"unresolved_related", "status_to_approved"}

ImportNotes = Callable[[UserContext, str], Awaitable[dict[str, list[BatchIssue]]]]


def _now() -> datetime:
    return datetime.now(UTC)


def _dt(value: Any) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _meta(content: str) -> dict[str, Any]:
    try:
        return load_frontmatter(split_frontmatter(content)[0])
    except FrontmatterError:
        return {}


def _links(meta: dict[str, Any]) -> list[str]:
    """Every document a text links to: `related_ids` and the targets of typed `relations`."""
    targets = [str(x) for x in meta.get("related_ids") or [] if isinstance(x, str)]
    relations = meta.get("relations")
    if isinstance(relations, dict):
        for values in relations.values():
            if isinstance(values, list):
                targets += [str(x) for x in values if isinstance(x, str)]
    return list(dict.fromkeys(targets))


def _edited(content: str, key: str, value: Any, after: tuple[str, ...]) -> str | None:
    """The text with ONLY one front matter key changed (app/domain/frontmatter_edit.py), or None when that cannot be
    done on the key's own lines."""
    try:
        return set_frontmatter_value(content, key, value, after=after)
    except FrontmatterError:
        return None


def _documents(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "документ"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "документа"
    return "документов"


class ProposalBatchService:
    def __init__(
        self,
        proposals: ProposalService,
        policy: AuthorizationPolicy,
        refresh_knowledge: Callable[[], Awaitable[object]] | None = None,
        *,
        max_files: int = DEFAULT_MAX_FILES,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> None:
        self._proposals = proposals
        self._store = proposals.store
        self._policy = policy
        self._refresh = refresh_knowledge
        self.max_files = max_files
        self.max_bytes = max_bytes
        self._locks: dict[str, asyncio.Lock] = {}
        # the bulk import's own warnings per draft (unaccepted model suggestions, planned / historical state,
        # unconfirmed relation candidates): set by the container when the import is wired (app/container.py)
        self.import_notes: ImportNotes | None = None
        with self._store.atomic() as conn:
            for ddl in _DDL:
                conn.execute(ddl)

    # --- storage ---------------------------------------------------------------------------------------------------
    def _lock(self, batch_id: str) -> asyncio.Lock:
        return self._locks.setdefault(batch_id, asyncio.Lock())

    def _batch(self, batch_id: str) -> sqlite3.Row:
        row: sqlite3.Row | None = None
        if len(batch_id) == _BATCH_ID_LEN:
            with self._store.atomic() as conn:
                row = conn.execute("SELECT * FROM proposal_batches WHERE id = ?", (batch_id,)).fetchone()
        if row is None:
            raise ApiError(404, "proposal_batch_not_found", "Пакет предложений не найден.")
        return row

    def _members(self, batch_id: str) -> list[sqlite3.Row]:
        with self._store.atomic() as conn:
            return list(
                conn.execute(
                    "SELECT * FROM proposals WHERE proposal_batch_id = ? ORDER BY created_at, id", (batch_id,)
                ).fetchall()
            )

    @staticmethod
    def _set(conn: sqlite3.Connection, batch_id: str, **fields: Any) -> None:
        assignments = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(
            f"UPDATE proposal_batches SET {assignments}, updated_at = ? WHERE id = ?",  # noqa: S608 — keys from code
            (*fields.values(), _now().isoformat(), batch_id),
        )

    @staticmethod
    def _set_member(
        conn: sqlite3.Connection, proposal_id: str, allowed: Iterable[str], **fields: Any
    ) -> bool:
        allowed = tuple(allowed)
        assignments = "".join(f", {k} = ?" for k in fields)
        cursor = conn.execute(
            f"UPDATE proposals SET updated_at = ?{assignments} WHERE id = ? AND status IN "  # noqa: S608 — keys from code
            f"({', '.join('?' for _ in allowed)})",
            (_now().isoformat(), *fields.values(), proposal_id, *allowed),
        )
        return cursor.rowcount == 1

    def _audit(
        self,
        conn: sqlite3.Connection,
        user: UserContext,
        action: str,
        batch_id: str,
        member: sqlite3.Row | None = None,
        status: str | None = None,
    ) -> None:
        self._store.insert_audit(
            conn,
            user.user_id,
            action,
            member["id"] if member is not None else None,
            member["document_id"] if member is not None else None,
            member["base_revision"] if member is not None else None,
            status,
            batch_id,
        )

    # --- views -----------------------------------------------------------------------------------------------------
    async def _readable(self, user: UserContext, members: list[sqlite3.Row]) -> dict[str, bool]:
        others = [m for m in members if m["author"] != user.user_id]
        snapshot = await self._proposals.reader_snapshot(user) if others else None
        return {
            m["id"]: m["author"] == user.user_id or self._proposals.may_read(user, m, snapshot)
            for m in members
        }

    async def _visible(self, user: UserContext, batch_id: str) -> tuple[sqlite3.Row, list[sqlite3.Row]]:
        """The batch for a reader who may read EVERY member (else exactly the 404 of an unknown batch)."""
        row = self._batch(batch_id)
        members = self._members(batch_id)
        if row["author"] != user.user_id and not all((await self._readable(user, members)).values()):
            raise ApiError(404, "proposal_batch_not_found", "Пакет предложений не найден.")
        return row, members

    @staticmethod
    def _member(row: sqlite3.Row) -> BatchMember:
        meta = _meta(row["proposed_content"])
        entities = meta.get("entities")
        entity_relations = meta.get("entity_relations")
        relations = meta.get("relations")
        tags = meta.get("tags")
        return BatchMember(
            proposal_id=row["id"],
            document_id=row["document_id"],
            document_title=row["document_title"],
            document_path=row["document_path"],
            operation=row["operation"] or "update",
            status=S(row["status"]),
            origin=row["origin"],
            author=row["author"],
            additions=row["additions"],
            deletions=row["deletions"],
            importance=frontmatter_importance(row["proposed_content"]),
            doc_status=str(meta["status"]) if meta.get("status") else None,
            doc_type=str(meta["type"]) if meta.get("type") else None,
            template_id=row["template_id"] or (str(meta["template"]) if meta.get("template") else None),
            owner=str(meta["owner"]) if meta.get("owner") else None,
            tags=[str(t) for t in tags][:30] if isinstance(tags, list) else [],
            entities=len(entities) if isinstance(entities, list) else 0,
            entity_relations=len(entity_relations) if isinstance(entity_relations, list) else 0,
            relations=sum(len(v) for v in relations.values() if isinstance(v, list))
            if isinstance(relations, dict)
            else 0,
            related=len(meta.get("related_ids") or []) if isinstance(meta.get("related_ids"), list) else 0,
            merge_request_state=row["mr_state"],
            merged_revision=row["merged_revision"] if row["merged_revision_proof"] else None,
        )

    def _shown(self, row: sqlite3.Row, hidden: bool) -> BatchMember:
        """PRE-05 (M14): a member whose base document the reader no longer sees keeps only what the reader created —
        the base's id, title, path, text counts and metadata are withheld, as in the proposal views."""
        member = self._member(row)
        if not hidden:
            return member
        return BatchMember(
            proposal_id=member.proposal_id,
            document_id="",
            document_title="",
            document_path="",
            operation=member.operation,
            status=member.status,
            origin=member.origin,
            author=member.author,
            merge_request_state=member.merge_request_state,
        )

    async def _hidden_ids(self, user: UserContext, members: list[sqlite3.Row]) -> set[str]:
        updates = [m for m in members if (m["operation"] or "update") != "create"]
        if not updates:
            return set()
        snapshot = await self._proposals.reader_snapshot(user)
        return {m["id"] for m in updates if base_hidden(m, snapshot)}

    def _submitting_stale(self, row: sqlite3.Row) -> bool:
        updated = _dt(row["updated_at"])
        return row["state"] == "submitting" and (updated is None or _now() - updated > SUBMITTING_STALE_AFTER)

    def _out(
        self, user: UserContext, row: sqlite3.Row, members: list[sqlite3.Row], hidden: set[str] | None = None
    ) -> ProposalBatchOut:
        state = row["state"]
        publisher = self._proposals.publisher
        merge_request = None
        if row["mr_iid"] or row["mr_url"]:
            merge_request = BatchMergeRequest(
                iid=row["mr_iid"],
                url=row["mr_url"],
                state=row["mr_state"],
                source_branch=row["mr_source_branch"],
                target_branch=row["mr_target_branch"],
                checked_at=_dt(row["mr_checked_at"]),
            )
        pending_sync = any(m["status"] == S.merged.value and not m["synced_at"] for m in members)
        uncertain = bool(row["uncertain"])
        return ProposalBatchOut(
            id=row["id"],
            title=row["title"],
            origin=row["origin"],
            source_batch_id=row["source_batch_id"],
            state=state,
            author=row["author"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            version=row["version"],
            approved_by=row["approved_by"],
            approved_at=_dt(row["approved_at"]),
            branch_name=row["branch_name"],
            merge_request=merge_request,
            error_code=row["error_code"],
            error_message=row["error_message"],
            uncertain=uncertain,
            members=[self._shown(m, m["id"] in (hidden or set())) for m in members],
            excluded=[ExcludedMember.model_validate(e) for e in json.loads(row["excluded_json"] or "[]")],
            max_files=self.max_files,
            max_bytes=self.max_bytes,
            publisher_enabled=publisher.enabled,
            can_approve=state == "open"
            and bool(members)
            and self._policy.allows(user, Action.review_proposal),
            can_submit=publisher.enabled
            and (state in ("approved", "submission_failed") or self._submitting_stale(row))
            and self._policy.allows(user, Action.submit_proposal),
            can_refresh=publisher.enabled
            and (
                state == "submitted"
                or (state == "submission_failed" and uncertain)
                or (state == "merged" and pending_sync)
            ),
            can_edit_members=state in _EDITABLE_STATES
            or (state == "submission_failed" and not uncertain and not row["mr_iid"]),
        )

    async def get(self, user: UserContext, batch_id: str) -> ProposalBatchOut:
        row, members = await self._visible(user, batch_id)
        return self._out(user, row, members, await self._hidden_ids(user, members))

    async def list_batches(self, user: UserContext) -> list[ProposalBatchListItem]:
        with self._store.atomic() as conn:
            rows = conn.execute(
                "SELECT * FROM proposal_batches ORDER BY updated_at DESC, id LIMIT 200"
            ).fetchall()
        out = []
        for row in rows:
            members = self._members(row["id"])
            if row["author"] != user.user_id and not all((await self._readable(user, members)).values()):
                continue
            out.append(
                ProposalBatchListItem(
                    id=row["id"],
                    title=row["title"],
                    origin=row["origin"],
                    state=row["state"],
                    members=len(members),
                    created_at=datetime.fromisoformat(row["created_at"]),
                    updated_at=datetime.fromisoformat(row["updated_at"]),
                    merge_request_url=row["mr_url"],
                )
            )
        return out

    def batch_of_source(self, source_batch_id: str) -> str | None:
        """The latest proposal batch made from a bulk-import batch (to show it on the import screen)."""
        with self._store.atomic() as conn:
            row = conn.execute(
                "SELECT id FROM proposal_batches WHERE source_batch_id = ? ORDER BY created_at DESC LIMIT 1",
                (source_batch_id,),
            ).fetchone()
        return str(row["id"]) if row else None

    # --- membership ------------------------------------------------------------------------------------------------
    async def _candidates(
        self, user: UserContext, proposal_ids: list[str], batch_id: str | None
    ) -> list[sqlite3.Row]:
        """The drafts that may join a batch: readable, still open for a decision, in no other active batch, and no two
        changes of one document or one file (§11: conflicting changes never share a batch)."""
        rows = []
        for proposal_id in dict.fromkeys(proposal_ids):
            try:
                rows.append(self._proposals.row_of(proposal_id))
            except ApiError:
                raise ApiError(
                    422,
                    "proposal_unknown",
                    "В выборе есть неизвестное предложение.",
                    {"proposal_id": proposal_id},
                ) from None
        readable = await self._readable(user, rows)
        current = self._members(batch_id) if batch_id else []
        seen_ids = {m["document_id"].casefold(): m["id"] for m in current}
        seen_paths = {m["document_path"].casefold(): m["id"] for m in current}
        for row in rows:
            if not readable[row["id"]]:
                raise ApiError(
                    422,
                    "proposal_unknown",
                    "В выборе есть неизвестное предложение.",
                    {"proposal_id": row["id"]},
                )
            if row["status"] not in _BATCHABLE:
                raise ApiError(
                    422,
                    "proposal_not_batchable",
                    f"«{row['document_title']}» уже не черновик и не «Готово к ревью»: в пакет его добавить нельзя.",
                    {"proposal_id": row["id"]},
                )
            if row["proposal_batch_id"] and row["proposal_batch_id"] != batch_id:
                raise ApiError(
                    422,
                    "proposal_in_other_batch",
                    f"«{row['document_title']}» уже входит в другой пакет: сначала исключите его оттуда.",
                    {"proposal_id": row["id"], "proposal_batch_id": row["proposal_batch_id"]},
                )
            doc_key, path_key = row["document_id"].casefold(), row["document_path"].casefold()
            other = seen_ids.get(doc_key) or seen_paths.get(path_key)
            if other and other != row["id"]:
                raise ApiError(
                    422,
                    "conflicting_changes",
                    f"Два изменения документа {row['document_id']} (или его файла) не могут быть в одном пакете.",
                    {"proposal_id": row["id"], "other_proposal_id": other},
                )
            seen_ids[doc_key] = seen_paths[path_key] = row["id"]
        return rows

    def _join(
        self, conn: sqlite3.Connection, user: UserContext, batch_id: str, rows: list[sqlite3.Row]
    ) -> None:
        for row in rows:
            cursor = conn.execute(
                "UPDATE proposals SET proposal_batch_id = ? WHERE id = ? AND (proposal_batch_id IS NULL OR "
                "proposal_batch_id = ?) AND status IN (?, ?)",
                (batch_id, row["id"], batch_id, *_BATCHABLE),
            )
            if cursor.rowcount != 1:
                raise ApiError(
                    409,
                    "proposal_changed",
                    f"«{row['document_title']}» изменилось параллельно: повторите выбор.",
                )
            self._audit(conn, user, "added_to_batch", batch_id, row, row["status"])

    async def create(
        self,
        user: UserContext,
        req: CreateBatchRequest,
        *,
        origin: BatchOrigin = "drafts",
        source_batch_id: str | None = None,
    ) -> ProposalBatchOut:
        rows = await self._candidates(user, req.proposal_ids, None)
        batch_id = uuid.uuid4().hex
        n = len(rows)
        title = (req.title or "").strip() or (
            f"Массовый импорт: {n} {_documents(n)}" if origin == "import" else f"Пакет из {n} {_documents(n)}"
        )
        now = _now().isoformat()
        with self._store.atomic() as conn:
            conn.execute(
                "INSERT INTO proposal_batches (id, author, title, origin, source_batch_id, state, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
                (batch_id, user.user_id, title[:200], origin, source_batch_id, now, now),
            )
            self._join(conn, user, batch_id, rows)
            self._audit(conn, user, "batch_created", batch_id, status="open")
        logger.info("proposal batch %s created with %d members (%s)", batch_id, n, origin)
        return await self.get(user, batch_id)

    async def attach_import(
        self, user: UserContext, source_batch_id: str, proposal_ids: list[str]
    ) -> str | None:
        """The drafts of a bulk import join ONE batch per import: the latest open one (approved → back to open: the
        approval was for another set), else a new one. Drafts already in a batch or past review stay where they are."""
        ids = []
        for proposal_id in dict.fromkeys(proposal_ids):
            try:
                row = self._proposals.row_of(proposal_id)
            except ApiError:
                continue
            if row["status"] in _BATCHABLE and not row["proposal_batch_id"]:
                ids.append(proposal_id)
        existing = self.batch_of_source(source_batch_id)
        if existing is not None and self._batch(existing)["state"] in _EDITABLE_STATES:
            if ids:
                current = self._batch(existing)
                await self.update_members(
                    user, existing, MembersPatch(expected_version=current["version"], add=ids)
                )
            return existing
        if not ids:
            return existing
        created = await self.create(
            user, CreateBatchRequest(proposal_ids=ids), origin="import", source_batch_id=source_batch_id
        )
        return created.id

    async def update_members(self, user: UserContext, batch_id: str, patch: MembersPatch) -> ProposalBatchOut:
        async with self._lock(batch_id):
            row, members = await self._visible(user, batch_id)
            editable = row["state"] in _EDITABLE_STATES or (
                row["state"] == "submission_failed" and not row["uncertain"] and not row["mr_iid"]
            )
            if not editable:
                raise ApiError(
                    409, "batch_locked", "Пакет уже отправлен в GitLab: состав больше не меняется."
                )
            if row["version"] != patch.expected_version:
                raise ApiError(
                    409,
                    "stale_version",
                    "Пакет уже изменили: обновите страницу.",
                    {"current_version": row["version"]},
                )
            in_batch = {m["id"]: m for m in members}
            unknown = [p for p in patch.exclude if p not in in_batch]
            if unknown:
                raise ApiError(
                    422, "proposal_not_in_batch", "Такого документа в пакете нет.", {"proposal_ids": unknown}
                )
            adding = await self._candidates(user, [p for p in patch.add if p not in in_batch], batch_id)
            excluded = json.loads(row["excluded_json"] or "[]")
            with self._store.atomic() as conn:
                for proposal_id in dict.fromkeys(patch.exclude):
                    member = in_batch[proposal_id]
                    conn.execute(
                        "UPDATE proposals SET proposal_batch_id = NULL WHERE id = ? AND proposal_batch_id = ?",
                        (proposal_id, batch_id),
                    )
                    excluded = [e for e in excluded if e["proposal_id"] != proposal_id]
                    excluded.append(
                        {
                            "proposal_id": proposal_id,
                            "document_id": member["document_id"],
                            "document_title": member["document_title"],
                            "excluded_at": _now().isoformat(),
                            "excluded_by": user.user_id,
                        }
                    )
                    self._audit(conn, user, "excluded_from_batch", batch_id, member, member["status"])
                self._join(conn, user, batch_id, adding)
                excluded = [e for e in excluded if e["proposal_id"] not in {r["id"] for r in adding}]
                # another set of documents: the approval (if any) was for the previous one
                self._set(
                    conn,
                    batch_id,
                    version=row["version"] + 1,
                    excluded_json=json.dumps(excluded[-MAX_EXCLUDED:], ensure_ascii=False),
                    state="open",
                    approved_by=None,
                    approved_at=None,
                    approved_fingerprint=None,
                )
        return await self.get(user, batch_id)

    # --- the check (summary preview) -------------------------------------------------------------------------------
    async def check(self, user: UserContext, batch_id: str) -> BatchCheck:
        row, members = await self._visible(user, batch_id)
        return await self._check(user, row, members)

    async def _check(self, user: UserContext, row: sqlite3.Row, members: list[sqlite3.Row]) -> BatchCheck:
        if self._refresh is not None:  # ONE fresh read of the source for the ID / path checks of every member
            try:
                await self._refresh()
            except RepositoryUnavailableError as exc:
                raise ApiError(
                    503, exc.code, f"Не удалось проверить пакет по источнику знаний: {exc.message}"
                ) from exc
        snapshot = await self._proposals.reader_snapshot(user)
        readable = await self._readable(user, members)
        state = row["state"]
        allowed = set(_BATCHABLE)
        if state in ("submission_failed", "submitting"):
            allowed |= {S.submission_failed.value, S.submitting.value}
        in_batch = {m["document_id"].casefold() for m in members}
        open_drafts = {
            r["document_id"].casefold(): r for r in self._store.list_rows(None, None, open_only=True)
        }
        notes: dict[str, list[BatchIssue]] = {}
        if self.import_notes is not None and row["source_batch_id"]:
            try:
                notes = await self.import_notes(user, row["source_batch_id"])
            except Exception:  # the import's own warnings are an addition: the check stands without them
                logger.warning("import notes of batch %s unavailable", row["id"], exc_info=True)
        seen_ids: dict[str, str] = {}
        seen_paths: dict[str, str] = {}
        out: list[BatchMember] = []
        parts: list[str] = [str(row["version"])]
        total_bytes = 0
        for m in members:
            hidden = base_hidden(m, snapshot)  # PRE-05 (M14)
            member = self._shown(m, hidden)
            total_bytes += len(m["proposed_content"].encode("utf-8"))

            def err(code: str, message: str, member: BatchMember = member) -> None:
                member.errors.append(
                    BatchIssue(
                        severity="error",
                        code=code,
                        message=message,
                        proposal_id=member.proposal_id,
                        document_id=member.document_id,
                    )
                )

            def warn(code: str, message: str, member: BatchMember = member) -> None:
                member.warnings.append(
                    BatchIssue(
                        severity="warning",
                        code=code,
                        message=message,
                        proposal_id=member.proposal_id,
                        document_id=member.document_id,
                    )
                )

            current: str | None = None
            if not readable[m["id"]]:
                err("access_denied", "Недостаточно прав: документ этого предложения вам недоступен.")
            elif hidden:
                err(
                    "access_denied",
                    "Документ, который меняет этот черновик, вам сейчас не виден: черновик нельзя согласовать и "
                    "отправить — исключите его из пакета.",
                )
            elif m["status"] in _CLOSED_MEMBER or m["status"] not in allowed:
                err(
                    "member_closed",
                    f"Предложение в статусе «{m['status']}»: в этом пакете его согласовать нельзя — исключите его.",
                )
            else:
                try:
                    issues, current = await self._proposals.review_issues(user, m)
                except ApiError as exc:
                    issues = [ValidationIssue(severity="error", code=exc.code, message=exc.message)]
                for issue in issues:
                    if issue.code in _REPLACED_WARNINGS:
                        continue
                    (err if issue.severity == "error" else warn)(issue.code, issue.message)
                if member.operation == "create" and not member.template_id:
                    warn(
                        "no_template",
                        "Документ без шаблона: схема это допускает, разделы шаблона не проверяются.",
                    )
                for target in _links(_meta(m["proposed_content"])):
                    key = target.casefold()
                    if key in in_batch or key == m["document_id"].casefold():
                        continue  # another member: published in the same commit
                    if snapshot is not None and snapshot.get(target) is not None:
                        continue
                    draft = open_drafts.get(key)
                    if draft is not None and draft["proposal_batch_id"] != row["id"]:
                        warn(
                            "link_target_excluded",
                            f"Ссылка на {target}: этот документ не входит в пакет (черновик вне пакета) — после merge "
                            "ссылка укажет на документ, которого ещё нет в базе.",
                        )
                    else:
                        warn(
                            "link_target_missing",
                            f"Ссылка на {target}: такого документа нет ни в базе, ни в пакете.",
                        )
            for note in notes.get(m["id"], []):
                member.warnings.append(
                    note.model_copy(update={"proposal_id": m["id"], "document_id": member.document_id})
                )
            doc_key, path_key = m["document_id"].casefold(), m["document_path"].casefold()
            if doc_key in seen_ids or path_key in seen_paths:
                err(
                    "duplicate_in_batch",
                    f"Документ {member.document_id or 'этого черновика'} или его файл встречается в пакете дважды.",
                )
            seen_ids[doc_key], seen_paths[path_key] = m["id"], m["id"]
            content_hash = hashlib.sha256(m["proposed_content"].encode("utf-8")).hexdigest()
            parts.append(f"{m['id']}:{m['edit_version']}:{content_hash}:{m['base_revision']}:{current or ''}")
            out.append(member)
        batch_errors: list[BatchIssue] = []
        if not members:
            batch_errors.append(
                BatchIssue(severity="error", code="batch_empty", message="В пакете нет документов.")
            )
        if len(members) > self.max_files or total_bytes > self.max_bytes:
            batch_errors.append(
                BatchIssue(
                    severity="error",
                    code="batch_too_large",
                    message=f"Пакет слишком большой для одного коммита: {len(members)} {_documents(len(members))}, "
                    f"{total_bytes / 1048576:.1f} МБ (предел — {self.max_files} документов и "
                    f"{self.max_bytes / 1048576:.0f} МБ). Исключите часть документов и согласуйте их отдельным "
                    "пакетом: делить пакет молча приложение не будет.",
                )
            )
        if not self._policy.allows(user, Action.review_proposal):
            batch_errors.append(
                BatchIssue(
                    severity="error",
                    code="insufficient_rights",
                    message="Недостаточно прав для согласования.",
                )
            )
        summary = BatchSummary(
            members=len(out),
            creates=sum(1 for m in out if m.operation == "create"),
            updates=sum(1 for m in out if m.operation == "update"),
            excluded=len(json.loads(row["excluded_json"] or "[]")),
            importance={
                level: sum(1 for m in out if (m.importance or "none") == level)
                for level in ("t1", "t2", "t3", "t4", "none")
            },
            errors=sum(len(m.errors) for m in out) + len(batch_errors),
            warnings=sum(len(m.warnings) for m in out),
            entities=sum(m.entities for m in out),
            entity_relations=sum(m.entity_relations for m in out),
            relations=sum(m.relations + m.related for m in out),
            bytes=total_bytes,
        )
        fingerprint = hashlib.sha256("|".join(sorted(parts)).encode()).hexdigest()
        return BatchCheck(
            batch_id=row["id"],
            version=row["version"],
            fingerprint=fingerprint,
            checked_at=_now(),
            summary=summary,
            members=out,
            batch_errors=batch_errors,
            approvable=state == "open" and summary.errors == 0,
            may_submit=self._policy.allows(user, Action.submit_proposal),
        )

    # --- approval --------------------------------------------------------------------------------------------------
    async def approve(self, user: UserContext, batch_id: str, req: ApproveRequest) -> ProposalBatchOut:
        """ONE action, every member: the «Готово к ревью» decision of each draft with the batch as the shared
        operation, in ONE transaction — bound to the texts and revisions the person checked (fingerprint)."""
        if not self._policy.allows(user, Action.review_proposal):
            raise ApiError(403, "forbidden", "Недостаточно прав для согласования.")
        async with self._lock(batch_id):
            row, members = await self._visible(user, batch_id)
            if row["state"] != "open":
                raise ApiError(
                    409, "invalid_transition", "Согласовать можно только пакет, который ещё не согласован."
                )
            if row["version"] != req.expected_version:
                raise ApiError(409, "stale_version", "Пакет изменился: проверьте его заново.")
            check = await self._check(user, row, members)
            if check.fingerprint != req.fingerprint:
                raise ApiError(
                    409,
                    "fingerprint_mismatch",
                    "Пакет изменился после проверки (тексты, состав или ревизии документов): обновите предпросмотр и "
                    "согласуйте заново.",
                )
            if not check.approvable:
                raise ApiError(
                    422,
                    "batch_not_approvable",
                    "В пакете есть блокирующие ошибки: исправьте или исключите эти документы.",
                    {"errors": check.summary.errors},
                )
            try:
                with self._store.atomic() as conn:
                    for m in members:
                        if m["status"] == S.draft.value:
                            cursor = conn.execute(
                                "UPDATE proposals SET status = ?, updated_at = ? WHERE id = ? AND status = ? AND "
                                "edit_version = ? AND proposal_batch_id = ?",
                                (
                                    S.ready_for_review.value,
                                    _now().isoformat(),
                                    m["id"],
                                    S.draft.value,
                                    m["edit_version"],
                                    batch_id,
                                ),
                            )
                            if cursor.rowcount != 1:
                                raise _Changed()
                            self._audit(
                                conn, user, "marked_ready_for_review", batch_id, m, S.ready_for_review.value
                            )
                        else:  # already «Готово к ревью»: the batch decision is recorded for it too
                            same = conn.execute(
                                "SELECT 1 FROM proposals WHERE id = ? AND status = ? AND edit_version = ? AND "
                                "proposal_batch_id = ?",
                                (m["id"], S.ready_for_review.value, m["edit_version"], batch_id),
                            ).fetchone()
                            if same is None:
                                raise _Changed()
                            self._audit(
                                conn, user, "approved_in_batch", batch_id, m, S.ready_for_review.value
                            )
                    cursor = conn.execute(
                        "UPDATE proposal_batches SET state = 'approved', approved_by = ?, approved_at = ?, "
                        "approved_fingerprint = ?, error_code = NULL, error_message = NULL, updated_at = ? "
                        "WHERE id = ? AND state = 'open' AND version = ?",
                        (
                            user.user_id,
                            _now().isoformat(),
                            check.fingerprint,
                            _now().isoformat(),
                            batch_id,
                            row["version"],
                        ),
                    )
                    if cursor.rowcount != 1:
                        raise _Changed()
                    self._audit(conn, user, "batch_approved", batch_id, status="approved")
            except _Changed:
                raise ApiError(
                    409,
                    "fingerprint_mismatch",
                    "Пакет изменился во время согласования: проверьте его заново.",
                ) from None
        logger.info("proposal batch %s approved: %d members", batch_id, len(members))
        return await self.get(user, batch_id)

    # --- the person's bulk change of the members' drafts (docs/KNOWLEDGE_ONBOARDING.md §11) --------------------------
    def _edit_plan(
        self,
        kind: MemberEditKind,
        req: MemberEditRequest,
        row: sqlite3.Row,
        members: list[sqlite3.Row],
        hidden: set[str] | None = None,
    ) -> tuple[MemberEditResult, list[tuple[sqlite3.Row, str]]]:
        """What the operation does to every member, and the new texts of the changed ones. Only a NEW document's draft
        that is still a draft changes, and only on its own front matter line; nothing is decided by a model or a rule."""
        value = (req.level if kind == "importance" else "approved") or None
        chosen = set(req.proposal_ids) if req.proposal_ids is not None else None
        excluded = set(req.exclude)
        result = MemberEditResult(
            kind=kind, dry_run=req.dry_run, value=value, fingerprint="", version=row["version"]
        )
        parts = [f"{kind}:{value}:{int(req.overwrite)}:{int(req.only_unset)}:{','.join(sorted(excluded))}"]
        before = {level: 0 for level in ("t1", "t2", "t3", "t4", "none")}
        after = dict(before)
        changes: list[tuple[sqlite3.Row, str]] = []
        for m in members:
            content = m["proposed_content"]
            level_now = frontmatter_importance(content)
            level_after = level_now
            before[level_now or "none"] += 1
            meta = _meta(content)
            status_now = str(meta["status"]) if meta.get("status") is not None else None
            previous = level_now if kind == "importance" else status_now
            in_scope = chosen is None or m["id"] in chosen
            if in_scope and not (kind == "importance" and req.only_unset and level_now is not None):
                result.matched += 1
                parts.append(f"{m['id']}:{m['edit_version']}")
                withheld = m["id"] in (hidden or set())  # PRE-05 (M14): an update of a document now hidden
                change = MemberEditChange(
                    proposal_id=m["id"],
                    document_id="" if withheld else m["document_id"],
                    document_title="" if withheld else m["document_title"],
                    previous=None if withheld else previous,
                    value=value,
                    action="set",
                )
                new_content: str | None = None
                if m["id"] in excluded:
                    change.action, change.reason = "excluded", "исключён вами из этой операции"
                elif (m["operation"] or "update") != "create":
                    change.action, change.reason = (
                        "skipped",
                        "изменение существующего документа: важность и статус меняются отдельным согласованным "
                        "изменением документа",
                    )
                elif m["status"] != S.draft.value:
                    change.action, change.reason = (
                        "skipped",
                        "уже «Готово к ревью»: текст после этого решения не меняется",
                    )
                elif not meta:
                    change.action, change.reason = "skipped", "в тексте нет читаемых метаданных YAML"
                elif kind == "importance":
                    if previous == value and (value is not None or "importance" not in meta):
                        change.action = "unchanged"
                    elif previous is not None and not req.overwrite:
                        change.action, change.reason = (
                            "kept",
                            f"уровень уже назначен ({previous.upper()}): перезапись — только с явным подтверждением",
                        )
                    else:
                        change.action = "overwrite" if previous is not None else "set"
                        new_content = _edited(content, IMPORTANCE_KEY, req.level, ("status",))
                        level_after = req.level if new_content is not None else level_now
                elif status_now == "approved":
                    change.action = "unchanged"
                elif status_now == "deprecated":
                    change.action, change.reason = (
                        "skipped",
                        "в тексте указан статус deprecated: он не меняется",
                    )
                else:
                    new_content = _edited(content, "status", "approved", ("type", "title"))
                if change.action in ("set", "overwrite") and new_content is None:
                    change.action, change.reason = (
                        "skipped",
                        "строку метаданных нельзя изменить, не трогая остальное",
                    )
                if new_content is not None:
                    changes.append((m, new_content))
                result.items.append(change)
                counter = {"set": "changes", "overwrite": "changes", "unchanged": "unchanged", "kept": "kept"}
                name = counter.get(change.action, change.action)
                setattr(result, name, getattr(result, name) + 1)
                if change.action == "overwrite":
                    result.overwrites += 1
            after[level_after or "none"] += 1
        result.distribution_before, result.distribution_after = before, after
        result.fingerprint = hashlib.sha256("|".join(parts).encode()).hexdigest()
        return result, changes

    async def edit_members(
        self, user: UserContext, batch_id: str, kind: MemberEditKind, req: MemberEditRequest
    ) -> MemberEditResult:
        """The PERSON's level T1–T4 or «Готовая документация» for many drafts of an OPEN batch: the dry run previews,
        the apply needs its fingerprint and changes every draft or none in ONE transaction (compare-and-set on each
        draft's version), with a history record per draft and the batch as the shared operation. A level already
        chosen is replaced only with `overwrite`; a draft after «Готово к ревью» and a change of an existing document
        are never touched."""
        if not self._policy.allows(user, Action.create_proposal):
            raise ApiError(403, "forbidden", "Недостаточно прав, чтобы менять черновики.")
        if kind == "source_ready" and req.level is not None:
            raise ApiError(422, "validation_failed", "«Готовая документация» не назначает уровень важности.")
        async with self._lock(batch_id):
            row, members = await self._visible(user, batch_id)
            if row["state"] != "open":
                raise ApiError(
                    409,
                    "invalid_transition",
                    "Менять документы можно только в пакете, который ещё не согласован и не отправлен.",
                )
            if row["version"] != req.expected_version:
                raise ApiError(409, "stale_version", "Пакет изменился: обновите страницу.")
            ids = {m["id"] for m in members}
            unknown = [i for i in [*(req.proposal_ids or []), *req.exclude] if i not in ids]
            if unknown:
                raise ApiError(
                    422,
                    "proposal_not_in_batch",
                    "Таких документов в пакете нет.",
                    {"proposal_ids": unknown[:20]},
                )
            result, changes = self._edit_plan(kind, req, row, members, await self._hidden_ids(user, members))
            if req.dry_run:
                return result
            if req.fingerprint != result.fingerprint:
                raise ApiError(
                    409,
                    "fingerprint_mismatch",
                    "Документы пакета изменились после предпросмотра: откройте предпросмотр снова. Ничего не записано.",
                )
            authoring = self._proposals.authoring
            updates: list[tuple[sqlite3.Row, str, str, int, int]] = []
            for m, content in changes:  # the same validation as a saved draft, before anything is written
                template = (
                    authoring.template(m["template_id"], m["template_version"]) if m["template_id"] else None
                )
                check = await authoring.check_content(
                    user,
                    template,
                    content,
                    m["document_path"],
                    m["origin"],
                    m["document_id"],
                    exclude_proposal_id=m["id"],
                )
                diff = compute_diff("", content, m["document_path"])
                validation = json.dumps([i.model_dump() for i in check.issues], ensure_ascii=False)
                updates.append((m, content, validation, diff.additions, diff.deletions))
            action = "importance_set_in_batch" if kind == "importance" else "source_ready_in_batch"
            try:
                with self._store.atomic() as conn:
                    for m, content, validation, additions, deletions in updates:
                        cursor = conn.execute(
                            "UPDATE proposals SET proposed_content = ?, validation_json = ?, additions = ?, "
                            "deletions = ?, edit_version = edit_version + 1, updated_at = ? WHERE id = ? AND "
                            "status = ? AND edit_version = ? AND proposal_batch_id = ?",
                            (
                                content,
                                validation,
                                additions,
                                deletions,
                                _now().isoformat(),
                                m["id"],
                                S.draft.value,
                                m["edit_version"],
                                batch_id,
                            ),
                        )
                        if cursor.rowcount != 1:
                            raise _Changed()
                        self._audit(conn, user, action, batch_id, m, S.draft.value)
                    if updates:
                        self._audit(conn, user, f"batch_{kind}", batch_id, status=row["state"])
            except _Changed:
                raise ApiError(
                    409,
                    "fingerprint_mismatch",
                    "Черновик пакета изменился параллельно: откройте предпросмотр снова. Ничего не записано.",
                ) from None
        logger.info("proposal batch %s: %s for %d drafts", batch_id, kind, len(updates))
        return result

    # --- one commit, one MR ------------------------------------------------------------------------------------------
    def _publication(self, row: sqlite3.Row, members: list[sqlite3.Row]) -> BatchForPublication:
        app_url = self._proposals.app_url
        levels: dict[str, int] = {}
        for m in members:
            level = frontmatter_importance(m["proposed_content"]) or "—"
            levels[level] = levels.get(level, 0) + 1
        return BatchForPublication(
            batch_id=row["id"],
            title=row["title"],
            author=row["author"],
            batch_url=f"{app_url}/proposals/batches/{row['id']}" if app_url else None,
            importance=tuple(sorted(levels.items())),
            members=tuple(
                ProposalForPublication(
                    proposal_id=m["id"],
                    operation="create" if (m["operation"] or "update") == "create" else "update",
                    document_id=m["document_id"],
                    document_path=m["document_path"],
                    base_revision=m["base_revision"],
                    proposed_content=m["proposed_content"],
                    reason=m["reason"],
                    document_title=m["document_title"],
                    author=m["author"],
                    additions=m["additions"],
                    deletions=m["deletions"],
                    proposal_url=f"{app_url}/proposals/{m['id']}" if app_url else None,
                )
                for m in members
            ),
        )

    def _fail(
        self,
        user: UserContext,
        batch_id: str,
        members: list[sqlite3.Row],
        code: str,
        message: str,
        *,
        uncertain: bool,
    ) -> None:
        with self._store.atomic() as conn:
            for m in members:
                if self._set_member(
                    conn,
                    m["id"],
                    [S.submitting.value],
                    status=S.submission_failed.value,
                    error_code=code,
                    error_message=message[:500],
                    uncertain=1 if uncertain else 0,
                ):
                    self._audit(conn, user, "submission_failed", batch_id, m, S.submission_failed.value)
            self._set(
                conn,
                batch_id,
                state="submission_failed",
                error_code=code,
                error_message=message[:500],
                uncertain=1 if uncertain else 0,
            )
            self._audit(conn, user, "batch_submission_failed", batch_id, status="submission_failed")
        logger.warning("proposal batch %s submission failed: %s (uncertain=%s)", batch_id, code, uncertain)

    @staticmethod
    def _mr_fields(mr: MergeRequestRef) -> dict[str, Any]:
        return {
            "mr_iid": mr.iid or None,
            "mr_state": mr.state,
            "mr_source_branch": mr.source_branch,
            "mr_target_branch": mr.target_branch,
            "mr_checked_at": _now().isoformat(),
        }

    async def submit(self, user: UserContext, batch_id: str) -> ProposalBatchOut:
        publisher = self._proposals.publisher
        if not publisher.enabled:
            raise ApiError(
                503,
                "gitlab_proposals_disabled",
                "Создание Merge Request в GitLab отключено (GITLAB_PROPOSALS_ENABLED=false). Пакет остаётся локальным.",
            )
        async with self._lock(batch_id):
            row, members = await self._visible(user, batch_id)
            if not (row["state"] in ("approved", "submission_failed") or self._submitting_stale(row)):
                raise ApiError(
                    409,
                    "invalid_transition",
                    "Отправить в GitLab можно только согласованный пакет или после ошибки отправки.",
                )
            uncertain_before = bool(row["uncertain"]) or bool(row["mr_iid"])
            if not uncertain_before:
                check = await self._check(user, row, members)
                if check.fingerprint != row["approved_fingerprint"]:
                    with self._store.atomic() as conn:
                        self._set(
                            conn,
                            batch_id,
                            state="open",
                            approved_by=None,
                            approved_at=None,
                            approved_fingerprint=None,
                        )
                    raise ApiError(
                        409,
                        "batch_changed",
                        "После согласования изменились документы пакета или их ревизии: проверьте и согласуйте пакет "
                        "заново. Ничего не записано.",
                    )
                if check.summary.errors:
                    raise ApiError(
                        422,
                        "batch_not_approvable",
                        "В пакете появились блокирующие ошибки: откройте проверку пакета. Ничего не записано.",
                    )
            movable = [S.ready_for_review.value, S.submission_failed.value, S.submitting.value]
            with self._store.atomic() as conn:
                cursor = conn.execute(
                    "UPDATE proposal_batches SET state = 'submitting', submit_attempts = submit_attempts + 1, "
                    "last_attempt_at = ?, updated_at = ? WHERE id = ? AND (state IN ('approved', "
                    "'submission_failed') OR state = 'submitting')",
                    (_now().isoformat(), _now().isoformat(), batch_id),
                )
                if cursor.rowcount != 1:
                    raise ApiError(409, "submission_in_progress", "Пакет уже отправляется в GitLab.")
                for m in members:
                    if not self._set_member(
                        conn,
                        m["id"],
                        movable,
                        status=S.submitting.value,
                        submit_attempts=(m["submit_attempts"] or 0) + 1,
                        last_attempt_at=_now().isoformat(),
                    ):
                        raise ApiError(
                            409,
                            "proposal_changed",
                            f"«{m['document_title']}» изменилось параллельно: проверьте пакет.",
                        )
                    self._audit(conn, user, "submission_started", batch_id, m, S.submitting.value)
            members = self._members(batch_id)
            try:
                result = await publisher.publish_batch(self._publication(row, members), user)
            except PublicationError as exc:
                self._fail(user, batch_id, members, exc.code, exc.message, uncertain=exc.uncertain)
                status_code = {
                    "gitlab_write_target_not_allowed": 403,
                    "gitlab_branch_conflict": 409,
                    "gitlab_request_too_large": 413,
                }.get(exc.code, 502 if exc.retryable else 503)
                raise ApiError(
                    status_code,
                    exc.code,
                    exc.message,
                    {"batch_state": "submission_failed", "uncertain": "true" if exc.uncertain else "false"},
                ) from exc
            except Exception:
                self._fail(
                    user,
                    batch_id,
                    members,
                    "submission_error",
                    "Непредвиденная ошибка при отправке в GitLab.",
                    uncertain=True,
                )
                raise
            if result.state == "conflict" or result.merge_request is None:
                conflicts = set(result.conflicts)
                names = [m["document_id"] for m in members if m["id"] in conflicts]
                message = (
                    f"{result.message} Документы с конфликтом: {', '.join(names) or '—'}. Исключите их из пакета "
                    "(или создайте предложение на актуальной версии) и согласуйте пакет заново."
                )
                with self._store.atomic() as conn:
                    for m in members:
                        if m["id"] in conflicts:
                            self._set_member(
                                conn,
                                m["id"],
                                [S.submitting.value],
                                status=S.conflict.value,
                                error_message=message[:500],
                            )
                            self._audit(conn, user, "conflict_detected", batch_id, m, S.conflict.value)
                        else:  # nothing was written: the approved drafts wait for the next approval
                            self._set_member(
                                conn, m["id"], [S.submitting.value], status=S.ready_for_review.value
                            )
                    self._set(
                        conn,
                        batch_id,
                        state="conflict",
                        error_code="batch_conflict",
                        error_message=message[:500],
                        uncertain=0,
                        approved_by=None,
                        approved_at=None,
                        approved_fingerprint=None,
                    )
                    self._audit(conn, user, "batch_conflict", batch_id, status="conflict")
                raise ApiError(409, "batch_conflict", message, {"conflicts": names})
            mr = result.merge_request
            with self._store.atomic() as conn:
                for m in members:
                    self._set_member(
                        conn,
                        m["id"],
                        [S.submitting.value],
                        status=S.submitted_to_gitlab.value,
                        branch_name=mr.source_branch,
                        external_url=mr.url,
                        error_code=None,
                        error_message=None,
                        uncertain=0,
                        **self._mr_fields(mr),
                    )
                    self._audit(
                        conn,
                        user,
                        "merge_request_opened" if result.state == "created" else "merge_request_found",
                        batch_id,
                        m,
                        S.submitted_to_gitlab.value,
                    )
                self._set(
                    conn,
                    batch_id,
                    state="submitted",
                    branch_name=mr.source_branch,
                    mr_url=mr.url,
                    error_code=None,
                    error_message=None,
                    uncertain=0,
                    **self._mr_fields(mr),
                )
                self._audit(conn, user, "batch_merge_request_opened", batch_id, status="submitted")
            logger.info(
                "proposal batch %s: one MR for %d documents (%s)", batch_id, len(members), result.state
            )
        if mr.state in ("merged", "closed"):  # an existing MR may already be decided
            return await self.refresh(user, batch_id)
        return await self.get(user, batch_id)

    async def refresh(self, user: UserContext, batch_id: str) -> ProposalBatchOut:
        """GitLab's state of the batch's MR. `merged` only when GitLab says so; then ONE sync for all members."""
        publisher = self._proposals.publisher
        if not publisher.enabled:
            raise ApiError(503, "gitlab_proposals_disabled", "Интеграция с GitLab MR отключена.")
        async with self._lock(batch_id):
            row, members = await self._visible(user, batch_id)
            state = row["state"]
            if state not in ("submitted", "merged", "submission_failed", "closed"):
                raise ApiError(409, "invalid_transition", "Пакет ещё не отправлялся в GitLab.")
            branch = row["branch_name"] or publisher.branch_for_batch(batch_id)
            try:
                mr = await publisher.merge_request_state(batch_id, "", row["mr_iid"], branch=branch)
            except PublicationError as exc:
                raise ApiError(502, exc.code, exc.message) from exc
            if mr is None:
                if (
                    state == "submission_failed"
                ):  # the uncertain attempt left no MR: the next submit inspects the branch
                    with self._store.atomic() as conn:
                        self._set(conn, batch_id, uncertain=0, mr_checked_at=_now().isoformat())
                    return await self.get(user, batch_id)
                raise ApiError(502, "merge_request_missing", "GitLab не нашёл Merge Request этого пакета.")
            newly_merged: list[str] = []
            with self._store.atomic() as conn:
                fields = self._mr_fields(mr)
                batch_fields = {**fields, "branch_name": mr.source_branch}  # a lost answer: never set yet
                for m in members:
                    if m["status"] in (
                        S.submission_failed.value,
                        S.submitting.value,
                    ):  # a lost answer hid the MR
                        self._set_member(
                            conn,
                            m["id"],
                            [m["status"]],
                            status=S.submitted_to_gitlab.value,
                            branch_name=mr.source_branch,
                            external_url=mr.url,
                            error_code=None,
                            error_message=None,
                            uncertain=0,
                            **fields,
                        )
                        self._audit(
                            conn, user, "merge_request_found", batch_id, m, S.submitted_to_gitlab.value
                        )
                    elif m["status"] in (S.submitted_to_gitlab.value, S.merged.value):
                        self._set_member(conn, m["id"], [m["status"]], external_url=mr.url, **fields)
                if mr.state == "merged":
                    for m in self._members_in(conn, batch_id, S.submitted_to_gitlab.value):
                        self._set_member(conn, m["id"], [S.submitted_to_gitlab.value], status=S.merged.value)
                        self._audit(conn, user, "merged_in_gitlab", batch_id, m, S.merged.value)
                        newly_merged.append(m["id"])
                    self._set(
                        conn,
                        batch_id,
                        state="merged",
                        mr_url=mr.url,
                        uncertain=0,
                        error_code=None,
                        error_message=None,
                        **batch_fields,
                    )
                elif mr.state == "closed":
                    for m in self._members_in(conn, batch_id, S.submitted_to_gitlab.value):
                        self._set_member(
                            conn,
                            m["id"],
                            [S.submitted_to_gitlab.value],
                            status=S.rejected.value,
                            review_comment="Merge Request пакета закрыт в GitLab без merge.",
                        )
                        self._audit(conn, user, "merge_request_closed", batch_id, m, S.rejected.value)
                    self._set(conn, batch_id, state="closed", mr_url=mr.url, uncertain=0, **batch_fields)
                else:
                    self._set(
                        conn,
                        batch_id,
                        state="submitted",
                        mr_url=mr.url,
                        uncertain=0,
                        error_code=None,
                        error_message=None,
                        **batch_fields,
                    )
                self._audit(conn, user, "batch_merge_request_checked", batch_id, status=mr.state)
            if mr.state == "merged":
                pending = [
                    m["id"]
                    for m in self._members(batch_id)
                    if m["status"] == S.merged.value and not m["merged_revision"] and not m["synced_at"]
                ]
                if pending:
                    await self._proposals.sync_merged_batch(user, pending, mr, batch_id)
                logger.info(
                    "proposal batch %s merged: %d newly merged, %d synced",
                    batch_id,
                    len(newly_merged),
                    len(pending),
                )
        return await self.get(user, batch_id)

    @staticmethod
    def _members_in(conn: sqlite3.Connection, batch_id: str, status: str) -> list[sqlite3.Row]:
        return list(
            conn.execute(
                "SELECT * FROM proposals WHERE proposal_batch_id = ? AND status = ? ORDER BY created_at, id",
                (batch_id, status),
            ).fetchall()
        )


MAX_EXCLUDED = 500


class _Changed(Exception):
    """A member or the batch changed between the check and the transaction: nothing is applied."""
