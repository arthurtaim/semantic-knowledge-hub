"""GitLabMRPublisher: turns a reviewed proposal into a branch + commit + Merge Request.

Safety rules (docs/GITLAB_KNOWLEDGE_WORKFLOW.md):
- never commits to the knowledge (default) branch: every write goes to `kb/update/<ID>-<suffix>`;
- one deterministic branch per proposal; an existing branch is reused only if it holds nothing but
  this proposal's commit, otherwise it is left untouched and the submission fails;
- GitLab's `last_commit_id` precondition guarantees a changed file is never overwritten;
- writes (POST) are never retried automatically; after a timeout or a lost answer the actual state
  (branch, commit trailer, MR) is inspected before anything is written again;
- one MR per proposal: an existing MR of the branch (opened, merged or closed) is always reused;
- the MR is a request for human review. Merge happens only in GitLab, by reviewers;
- writes go only to an allowlisted project: before every submission the configured project is resolved
  to its numeric ID and anything outside GITLAB_WRITE_ALLOWED_PROJECT_IDS is refused before any write.

A proposal BATCH (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b) follows the same rules with one branch per batch
(`kb/update/batch-<id>`), ONE commit whose actions are the members' files — GitLab applies all of them or none — and
ONE MR. A batch is never split: a conflict of any member writes nothing and names the members.
"""

from __future__ import annotations

import logging
import re
from typing import Any, cast
from urllib.parse import quote

from app.adapters.gitlab.client import GitLabClient, GitLabError, json_body
from app.adapters.gitlab.repository import COMMIT_SHA_RE, GitLabKnowledgeRepository
from app.adapters.knowledge.base import RepositoryUnavailableError
from app.adapters.publishers.base import (
    BatchForPublication,
    MergeEvidence,
    MergeRequestRef,
    ProposalForPublication,
    PublicationError,
    PublishResult,
)
from app.domain.models import IntegrationStatus, UserContext
from app.domain.proposals import MergeRequestState

logger = logging.getLogger("skh.gitlab.publisher")

BRANCH_PREFIX = "kb/update/"
TRAILER = "Proposal-Id"
BATCH_TRAILER = "Proposal-Batch-Id"
_SAFE_REF_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
_MR_STATES: frozenset[str] = frozenset({"opened", "merged", "closed", "locked"})
# Outcomes where the write may have happened although no success answer arrived.
_UNCERTAIN_CODES = frozenset({"gitlab_timeout", "gitlab_unreachable", "gitlab_unavailable"})


def branch_name(proposal_id: str, document_id: str = "") -> str:
    """`kb/update/SEM-ARCH-001-1a2b3c4d`: readable, unique per proposal, stable across retries."""
    slug = _SAFE_REF_CHARS.sub("-", document_id).strip("-.")[:64]
    suffix = proposal_id[:8]
    return f"{BRANCH_PREFIX}{slug}-{suffix}" if slug else f"{BRANCH_PREFIX}{suffix}"


def batch_branch_name(batch_id: str) -> str:
    """`kb/update/batch-1a2b3c4d5e6f`: one branch per proposal batch, stable across retries."""
    return f"{BRANCH_PREFIX}batch-{_SAFE_REF_CHARS.sub('-', batch_id)[:12]}"


def _trailer(proposal_id: str) -> str:
    return f"{TRAILER}: {proposal_id}"


def _batch_trailer(batch_id: str) -> str:
    return f"{BATCH_TRAILER}: {batch_id}"


def _documents(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "документ"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "документа"
    return "документов"


def _cell(text: str) -> str:
    """A value inside a Markdown table cell of the MR description: one line, no column break."""
    return " ".join(text.split()).replace("|", "\\|")[:200]


def _sha(value: Any) -> str | None:
    """A commit SHA exactly as GitLab reported it, or None (null, missing or not a SHA)."""
    return value if isinstance(value, str) and COMMIT_SHA_RE.fullmatch(value) else None


# GitLab rejects MR titles longer than 255 characters; a commit subject stays short by git convention.
MR_TITLE_MAX = 255
MR_REASON_MAX = 200
COMMIT_REASON_MAX = 100
_PHRASE_BREAKS = (" — ", " – ", "; ", ": ", ", ", ". ")
_OPEN_QUOTES, _CLOSE_QUOTES = "«“„(", "»”)"


def summary_line(text: str, limit: int) -> str:
    """The first non-empty line of `text`, whitespace collapsed, at most `limit` characters.

    A longer line is shortened at the last phrase boundary outside quotes and brackets (when that keeps at
    least half of the room), otherwise at the last word boundary outside quotes, and ends with «…». A word is
    cut only when a single word is longer than the limit. The full text stays in the MR description."""
    line = " ".join(next((raw for raw in text.splitlines() if raw.strip()), "").split())
    if len(line) <= limit:
        return line
    budget = max(limit - 1, 0)  # room for the ellipsis
    depth, phrase_cut, word_cut, any_space = 0, 0, 0, 0
    for i in range(1, budget + 1):  # a cut at i keeps line[:i]
        char = line[i - 1]
        depth += (char in _OPEN_QUOTES) - (char in _CLOSE_QUOTES)
        if line[i] == " ":
            any_space = i
        if depth != 0:
            continue
        if line[i] == " ":
            word_cut = i
        if any(line.startswith(sep, i) for sep in _PHRASE_BREAKS):
            phrase_cut = i
    cut = phrase_cut if phrase_cut * 2 >= budget else (word_cut or any_space or budget)
    return line[:cut].rstrip(" ,;:—–") + "…"


# The MR description carries the FULL reason — a bulk-import draft lists every contested relation with the person's
# reason (DEF-16). GitLab accepts ~1 MB per description; this generous bound keeps the rest of the description and is
# never silent: a cut says how much was left out.
MR_DESCRIPTION_REASON_MAX = 200_000


def description_reason(reason: str, limit: int = MR_DESCRIPTION_REASON_MAX) -> str:
    """The reason as the MR description quotes it: whole, or cut at `limit` with a note saying so."""
    text = reason.strip().replace("\r", "")
    if len(text) <= limit:
        return text
    return (
        f"{text[:limit].rstrip()}\n… [причина обрезана: показано {limit} из {len(text)} символов; полный текст — "
        "в предложении]"
    )


class GitLabMRPublisher:
    enabled = True

    def __init__(
        self, repository: GitLabKnowledgeRepository, *, allowed_project_ids: frozenset[str] | None = None
    ) -> None:
        """`allowed_project_ids`: numeric GitLab project IDs writes may target. None = no allowlist (only
        for declared test doubles); an empty set refuses every write."""
        self._repository = repository
        self._client: GitLabClient = repository.client
        self._allowed = allowed_project_ids

    async def _verify_write_target(self) -> None:
        """Fail closed: resolve the configured project and refuse anything outside the allowlist."""
        if self._allowed is None:
            return
        resolved = await self._repository.resolve_project_numeric_id()
        if resolved is None or resolved not in self._allowed:
            raise PublicationError(
                "gitlab_write_target_not_allowed",
                f"Проект GitLab {self._repository.project_id} (ID {resolved or 'не определён'}) не входит в "
                "GITLAB_WRITE_ALLOWED_PROJECT_IDS; ничего не записано.",
                retryable=False,
            )

    @property
    def target_branch(self) -> str:
        return self._repository.branch

    def branch_for(self, proposal_id: str, document_id: str) -> str:
        return branch_name(proposal_id, document_id)

    # --- GitLab state inspection -------------------------------------------------------------
    async def _branch_exists(self, branch: str) -> bool:
        response = await self._client.request(
            "GET",
            self._client.project_path(f"/repository/branches/{quote(branch, safe='')}"),
            allowed_statuses=frozenset({404}),
        )
        return response.status_code == 200

    async def _branch_commits(self, branch: str) -> list[dict[str, Any]]:
        """Commits on the proposal branch that are not on the target branch."""
        response = await self._client.request(
            "GET",
            self._client.project_path("/repository/compare"),
            params={"from": self.target_branch, "to": branch, "straight": "false"},
        )
        payload = json_body(response)
        commits = payload.get("commits") if isinstance(payload, dict) else None
        if not isinstance(commits, list):
            raise GitLabError("gitlab_invalid_response", "GitLab вернул неожиданный ответ сравнения веток.")
        return [c for c in commits if isinstance(c, dict)]

    async def _branch_state(self, branch: str, marker: str) -> str:
        """ "missing" | "empty" (created, nothing committed) | "committed" (holds our commit: every commit carries the
        `marker` trailer line — the proposal's or the batch's) | "foreign" (holds commits that are not ours)."""
        if not await self._branch_exists(branch):
            return "missing"
        commits = await self._branch_commits(branch)
        if not commits:
            return "empty"
        ours = [c for c in commits if marker in str(c.get("message", ""))]
        return "committed" if len(ours) == len(commits) else "foreign"

    def _mr_ref(self, item: dict[str, Any], branch: str) -> MergeRequestRef:
        state = str(item.get("state") or "")
        return MergeRequestRef(
            iid=str(item.get("iid") or ""),
            url=self._repository.merge_request_web_url_ok(item.get("web_url")),
            state=cast(MergeRequestState, state if state in _MR_STATES else "unknown"),
            source_branch=str(item.get("source_branch") or branch),
            target_branch=str(item.get("target_branch") or self.target_branch),
            merge_commit_sha=_sha(item.get("merge_commit_sha")),
            squash_commit_sha=_sha(item.get("squash_commit_sha")),
        )

    async def _find_mr(self, branch: str) -> MergeRequestRef | None:
        """Any MR (opened, merged or closed) for the proposal branch: a closed MR is a reviewer
        decision and must not be silently re-created."""
        response = await self._client.request(
            "GET",
            self._client.project_path("/merge_requests"),
            params={"source_branch": branch, "state": "all"},
        )
        items = json_body(response)
        if not isinstance(items, list):
            raise GitLabError("gitlab_invalid_response", "GitLab вернул неожиданный список Merge Request.")
        own = [i for i in items if isinstance(i, dict) and i.get("source_branch", branch) == branch]
        return self._mr_ref(own[0], branch) if own else None

    async def merge_request_state(
        self, proposal_id: str, document_id: str, iid: str | None, *, branch: str | None = None
    ) -> MergeRequestRef | None:
        """`branch`: the branch the proposal was sent on (a member of a batch: the batch's branch)."""
        branch = (
            branch
            if branch and branch.startswith(BRANCH_PREFIX)
            else self.branch_for(proposal_id, document_id)
        )
        try:
            if iid and iid.isdigit():
                response = await self._client.request(
                    "GET",
                    self._client.project_path(f"/merge_requests/{iid}"),
                    allowed_statuses=frozenset({404}),
                )
                payload = json_body(response) if response.status_code == 200 else None
                if isinstance(payload, dict) and payload.get("source_branch") == branch:
                    return self._mr_ref(payload, branch)
            return await self._find_mr(branch)
        except GitLabError as exc:
            raise PublicationError(exc.code, exc.message, retryable=True) from exc

    async def merged_revision_evidence(
        self, merge_request: MergeRequestRef, revision: str
    ) -> MergeEvidence | None:
        """GitLab's own evidence that `revision` (the document's commit on the knowledge branch) is part of this
        MERGED MR (DEF-M12-001). Accepted, in this order: the MR's `merge_commit_sha` (merge commit), its
        `squash_commit_sha` (squash), or GitLab relating the commit to this MR and to no other merged MR
        (`GET .../repository/commits/:sha/merge_requests` — the MR's own commits, also after a fast-forward).
        Anything else — a direct commit with the same text, another MR's commit, a list GitLab pages further,
        an MR that is not merged into the knowledge branch — is None: never attributed, never guessed."""
        if (
            merge_request.state != "merged"
            or merge_request.target_branch != self.target_branch
            or not merge_request.iid
            or not COMMIT_SHA_RE.fullmatch(revision)
        ):
            return None
        if revision == merge_request.merge_commit_sha:
            return "merge_commit"
        if revision == merge_request.squash_commit_sha:
            return "squash_commit"
        try:
            iids, complete = await self._repository.merged_merge_request_iids(revision)
        except RepositoryUnavailableError as exc:
            raise PublicationError(exc.code, exc.message, retryable=True) from exc
        if complete and iids == {merge_request.iid}:
            return "merge_request_commit"
        return None

    # --- writes --------------------------------------------------------------------------------
    async def _create_branch(self, branch: str) -> None:
        try:
            response = await self._client.request(
                "POST",
                self._client.project_path("/repository/branches"),
                params={"branch": branch, "ref": self.target_branch},
                allowed_statuses=frozenset({400, 409}),
            )
        except GitLabError as exc:
            if exc.code not in _UNCERTAIN_CODES:
                raise
            response = None
        # "Already exists" is not documented, and a lost answer may hide a created branch:
        # decide by the branch's state, never by error text.
        if (response is None or response.status_code >= 300) and not await self._branch_exists(branch):
            raise GitLabError("gitlab_branch_not_created", "GitLab не создал ветку для предложения.")

    async def _commit(self, proposal: ProposalForPublication, branch: str) -> None:
        creating = proposal.operation == "create"
        action: dict[str, Any] = {
            "action": "create" if creating else "update",
            "file_path": proposal.document_path,
            "content": proposal.proposed_content,
        }
        if not creating:
            action["last_commit_id"] = proposal.base_revision  # GitLab rejects a stale base
        trailers = [_trailer(proposal.proposal_id), f"Operation: {proposal.operation}"]
        if not creating:
            trailers.append(f"Base-Revision: {proposal.base_revision}")
        payload: dict[str, Any] = {
            "branch": branch,
            "commit_message": (
                f"docs({proposal.document_id}): {'create — ' if creating else ''}"
                f"{summary_line(proposal.reason, COMMIT_REASON_MAX)}\n\n" + "\n".join(trailers)
            ),
            # Exactly one action on the document's own file: `create` of a new file or `update` of
            # the existing one. Never delete/move/chmod, never another path.
            "actions": [action],
        }
        await self._client.request("POST", self._client.project_path("/repository/commits"), json=payload)

    @staticmethod
    def _title(proposal: ProposalForPublication) -> str:
        prefix = f"Draft: {'[новый] ' if proposal.operation == 'create' else ''}{proposal.document_id}"
        room = min(MR_REASON_MAX, MR_TITLE_MAX - len(prefix) - len(" — "))
        reason = summary_line(proposal.reason, room) if room > 0 else ""
        return f"{prefix} — {reason}" if reason else prefix[:MR_TITLE_MAX]

    def _description(self, proposal: ProposalForPublication, user: UserContext) -> str:
        reason = description_reason(proposal.reason)
        lines = [
            "Предложение изменения из Semantic Knowledge Hub. Требует ревью по правилам защищённой ветки;",
            "создание этого MR не означает утверждение изменения.",
            "",
            f"**Операция:** {'создание нового документа' if proposal.operation == 'create' else 'изменение документа'}",
            f"**Документ:** `{proposal.document_id}` — {proposal.document_title}".rstrip(" —"),
            f"**Файл:** `{proposal.document_path}`",
            f"**Базовая ревизия:** `{proposal.base_revision or '— (новый файл)'}`",
            f"**Изменения:** +{proposal.additions} / −{proposal.deletions} строк",
            f"**Автор предложения:** `{proposal.author or user.user_id}`",
            "",
            "**Причина изменения:**",
            "",
            *(f"> {line}" if line else ">" for line in reason.split("\n")),
            "",
            f"{_trailer(proposal.proposal_id)}",
        ]
        if proposal.proposal_url:
            lines.append(f"Предложение в приложении: {proposal.proposal_url}")
        return "\n".join(lines)

    async def _create_mr(
        self, proposal: ProposalForPublication, branch: str, user: UserContext
    ) -> PublishResult:
        return await self._open_mr(
            branch,
            self._title(proposal),
            self._description(proposal, user),
            f"proposal {proposal.proposal_id}",
            "Merge Request для этого предложения уже существует.",
        )

    async def _open_mr(
        self, branch: str, title: str, description: str, label: str, existing_message: str
    ) -> PublishResult:
        try:
            response = await self._client.request(
                "POST",
                self._client.project_path("/merge_requests"),
                json={
                    "source_branch": branch,
                    "target_branch": self.target_branch,
                    "title": title,
                    "description": description,
                    "remove_source_branch": True,
                },
                allowed_statuses=frozenset({400, 409, 422}),
            )
        except GitLabError as exc:
            if exc.code not in _UNCERTAIN_CODES:
                raise
            response = None
        if response is not None and response.status_code < 300:
            created = json_body(response)
            if not isinstance(created, dict) or not created.get("iid"):
                raise GitLabError(
                    "gitlab_invalid_response", "GitLab вернул неожиданный ответ при создании MR."
                )
            logger.info("merge request opened for %s", label)
            return PublishResult(
                state="created",
                merge_request=self._mr_ref(created, branch),
                message="Merge Request создан; решение о merge принимают ревьюеры в GitLab.",
            )
        # Duplicate answers are undocumented and a lost answer may hide a created MR: the only
        # acceptable explanation is an MR that exists for this branch.
        try:
            existing = await self._find_mr(branch)
        except GitLabError as exc:
            if response is None:  # the POST may have succeeded and we cannot see the result
                raise PublicationError(
                    "gitlab_write_uncertain",
                    "GitLab не подтвердил создание Merge Request, и проверить это не удалось. "
                    "Перед повторной отправкой состояние будет проверено в GitLab.",
                    uncertain=True,
                ) from exc
            raise
        if existing is None:
            if response is None:
                raise PublicationError(
                    "gitlab_write_uncertain",
                    "GitLab не подтвердил создание Merge Request; при повторной отправке состояние будет проверено.",
                    uncertain=True,
                )
            raise GitLabError(
                "gitlab_mr_rejected", f"GitLab не создал Merge Request (HTTP {response.status_code})."
            )
        return PublishResult(state="existing", merge_request=existing, message=existing_message)

    async def publish_proposal(self, proposal: ProposalForPublication, user: UserContext) -> PublishResult:
        branch = self.branch_for(proposal.proposal_id, proposal.document_id)
        if not branch.startswith(BRANCH_PREFIX) or branch == self.target_branch:
            raise PublicationError(
                "gitlab_unsafe_branch", "Запрещено коммитить в основную ветку.", retryable=False
            )
        try:
            # 0. The write target must be the allowlisted project (checked before every submission).
            await self._verify_write_target()
            # 1. Idempotency first: an MR for this proposal means the work is done (or decided).
            existing = await self._find_mr(branch)
            if existing is not None:
                return PublishResult(
                    state="existing",
                    merge_request=existing,
                    message=f"Merge Request для этого предложения уже существует (состояние: {existing.state}).",
                )
            # 2. Branch: reuse only a branch that holds nothing but this proposal.
            state = await self._branch_state(branch, _trailer(proposal.proposal_id))
            if state == "foreign":
                raise PublicationError(
                    "gitlab_branch_conflict",
                    f"Ветка {branch} уже существует и содержит чужие коммиты; она не будет перезаписана.",
                    retryable=False,
                )
            if state != "committed":
                # 3. Conflict check right before writing (the authoritative checks are GitLab's own:
                # the last_commit_id precondition of `update`, the "file exists" refusal of `create`).
                current = await self._repository.current_file_revision(proposal.document_path)
                if proposal.operation == "create" and current is not None:
                    return PublishResult(
                        state="conflict",
                        merge_request=None,
                        message=f"Файл {proposal.document_path} уже существует в GitLab; ничего не записано.",
                    )
                if proposal.operation == "update" and current != proposal.base_revision:
                    return PublishResult(
                        state="conflict",
                        merge_request=None,
                        message="Документ в GitLab изменился после создания предложения; ничего не записано.",
                    )
                if state == "missing":
                    await self._create_branch(branch)
                try:
                    await self._commit_safely(proposal, branch)
                except _Conflict:
                    return PublishResult(
                        state="conflict",
                        merge_request=None,
                        message=(
                            f"GitLab отклонил коммит: файл {proposal.document_path} уже существует. Ничего не записано."
                            if proposal.operation == "create"
                            else "GitLab отклонил коммит: файл изменился после создания предложения. Ничего не записано."
                        ),
                    )
            # 4. Merge Request.
            return await self._create_mr(proposal, branch, user)
        except RepositoryUnavailableError as exc:
            raise PublicationError(exc.code, exc.message) from exc
        except GitLabError as exc:
            raise PublicationError(
                exc.code, exc.message, retryable=exc.code not in ("gitlab_auth_failed", "gitlab_forbidden")
            ) from exc

    async def _commit_safely(self, proposal: ProposalForPublication, branch: str) -> None:
        try:
            await self._commit(proposal, branch)
        except GitLabError as exc:
            if exc.status == 400:
                # GitLab answers a stale `last_commit_id` (update) or an existing file (create) with a
                # generic 400: decide by state, never by message text.
                current = await self._repository.current_file_revision(proposal.document_path)
                if proposal.operation == "create" and current is not None:
                    raise _Conflict() from exc
                if proposal.operation == "update" and current != proposal.base_revision:
                    raise _Conflict() from exc
                raise GitLabError(
                    "gitlab_commit_rejected", "GitLab отклонил коммит предложения (400).", 400
                ) from exc
            if exc.code not in _UNCERTAIN_CODES:
                raise
            # The commit may have been applied although the answer was lost: look before retrying.
            try:
                applied = await self._branch_state(branch, _trailer(proposal.proposal_id)) == "committed"
            except GitLabError as inner:
                raise PublicationError(
                    "gitlab_write_uncertain",
                    "GitLab не подтвердил коммит, и проверить его состояние не удалось. "
                    "Повторная отправка сначала проверит ветку в GitLab.",
                    uncertain=True,
                ) from inner
            if not applied:
                raise PublicationError(
                    exc.code,
                    f"{exc.message} Коммит в GitLab не найден; отправку можно безопасно повторить.",
                ) from exc

    # --- a proposal batch (§4b) -------------------------------------------------------------------------------------
    def branch_for_batch(self, batch_id: str) -> str:
        return batch_branch_name(batch_id)

    @staticmethod
    def _batch_title(batch: BatchForPublication) -> str:
        n = len(batch.members)
        prefix = f"Draft: [пакет] {n} {_documents(n)}"
        room = min(MR_REASON_MAX, MR_TITLE_MAX - len(prefix) - len(" — "))
        title = summary_line(batch.title, room) if room > 0 and batch.title.strip() else ""
        return f"{prefix} — {title}" if title else prefix

    def _batch_description(self, batch: BatchForPublication, user: UserContext) -> str:
        creates = sum(1 for m in batch.members if m.operation == "create")
        n = len(batch.members)
        lines = [
            "Пакет предложений из Semantic Knowledge Hub: один коммит со всеми документами пакета. Требует ревью по",
            "правилам защищённой ветки; создание этого MR не означает утверждение изменений. Пакет сливается целиком.",
            "",
            f"**Документов:** {n} (новых {creates}, изменений существующих {n - creates})",
        ]
        if batch.importance:
            levels = ", ".join(f"{level} — {count}" for level, count in batch.importance)
            lines.append(f"**Важность:** {levels}")
        lines += [
            f"**Автор пакета:** `{batch.author or user.user_id}`",
            "",
            "| Операция | ID | Название | Файл | Базовая ревизия |",
            "|---|---|---|---|---|",
        ]
        for m in batch.members:
            lines.append(
                f"| {'создание' if m.operation == 'create' else 'изменение'} | `{_cell(m.document_id)}` | "
                f"{_cell(m.document_title) or '—'} | `{_cell(m.document_path)}` | "
                f"{'`' + m.base_revision[:12] + '`' if m.base_revision else '— (новый файл)'} |"
            )
        lines += ["", _batch_trailer(batch.batch_id)]
        if batch.batch_url:
            lines.append(f"Пакет в приложении: {batch.batch_url}")
        return "\n".join(lines)

    async def _commit_batch(self, batch: BatchForPublication, branch: str) -> None:
        actions: list[dict[str, Any]] = []
        for m in batch.members:
            action: dict[str, Any] = {
                "action": "create" if m.operation == "create" else "update",
                "file_path": m.document_path,
                "content": m.proposed_content,
            }
            if m.operation != "create":
                action["last_commit_id"] = m.base_revision  # GitLab rejects the WHOLE commit on a stale base
            actions.append(action)
        n = len(batch.members)
        subject = f"docs(batch): {n} {_documents(n)}"
        if batch.title.strip():
            subject += f" — {summary_line(batch.title, COMMIT_REASON_MAX)}"
        trailers = [
            _batch_trailer(batch.batch_id),
            "Operation: batch",
            *(_trailer(m.proposal_id) for m in batch.members),
        ]
        payload: dict[str, Any] = {
            "branch": branch,
            "commit_message": f"{subject}\n\n" + "\n".join(trailers),
            # One action per member, on the member's own file: `create` of a new file or `update` of an existing one.
            # Never delete/move/chmod, never another path. GitLab applies the actions atomically.
            "actions": actions,
        }
        await self._client.request("POST", self._client.project_path("/repository/commits"), json=payload)

    async def _batch_conflicts(self, batch: BatchForPublication) -> list[str]:
        """Members whose file changed after the base revision (update) or already exists (create), read now."""
        out: list[str] = []
        for m in batch.members:
            current = await self._repository.current_file_revision(m.document_path)
            if (m.operation == "create" and current is not None) or (
                m.operation == "update" and current != m.base_revision
            ):
                out.append(m.proposal_id)
        return out

    async def _commit_batch_safely(self, batch: BatchForPublication, branch: str) -> None:
        marker = _batch_trailer(batch.batch_id)
        try:
            await self._commit_batch(batch, branch)
        except GitLabError as exc:
            if exc.status == 400:  # decide by the files' state, never by message text
                if await self._batch_conflicts(batch):
                    raise _Conflict() from exc
                raise GitLabError(
                    "gitlab_commit_rejected", "GitLab отклонил коммит пакета (400): ничего не записано.", 400
                ) from exc
            if exc.status == 413:
                raise PublicationError(
                    "gitlab_request_too_large",
                    "GitLab отклонил коммит пакета как слишком большой (413): ничего не записано. Уменьшите пакет — "
                    "исключите часть документов и отправьте их отдельным пакетом.",
                    retryable=False,
                ) from exc
            if exc.code not in _UNCERTAIN_CODES:
                raise
            # The commit may have been applied although the answer was lost: look before anything else.
            try:
                applied = await self._branch_state(branch, marker) == "committed"
            except GitLabError as inner:
                raise PublicationError(
                    "gitlab_write_uncertain",
                    "GitLab не подтвердил коммит пакета, и проверить его состояние не удалось. Повторная отправка "
                    "сначала проверит ветку пакета в GitLab.",
                    uncertain=True,
                ) from inner
            if not applied:
                raise PublicationError(
                    exc.code,
                    f"{exc.message} Коммит пакета в GitLab не найден: ни один документ не записан, отправку можно "
                    "безопасно повторить.",
                ) from exc

    async def publish_batch(self, batch: BatchForPublication, user: UserContext) -> PublishResult:
        branch = self.branch_for_batch(batch.batch_id)
        if not branch.startswith(BRANCH_PREFIX) or branch == self.target_branch:
            raise PublicationError(
                "gitlab_unsafe_branch", "Запрещено коммитить в основную ветку.", retryable=False
            )
        if not batch.members:
            raise PublicationError("batch_empty", "В пакете нет документов.", retryable=False)
        marker = _batch_trailer(batch.batch_id)
        try:
            await self._verify_write_target()
            # 1. Idempotency: an MR of the batch's branch means the work is done (or decided by reviewers).
            existing = await self._find_mr(branch)
            if existing is not None:
                return PublishResult(
                    state="existing",
                    merge_request=existing,
                    message=f"Merge Request этого пакета уже существует (состояние: {existing.state}).",
                )
            # 2. The branch holds nothing but the batch's commit, or nothing at all.
            state = await self._branch_state(branch, marker)
            if state == "foreign":
                raise PublicationError(
                    "gitlab_branch_conflict",
                    f"Ветка {branch} уже существует и содержит чужие коммиты; она не будет перезаписана.",
                    retryable=False,
                )
            if state != "committed":
                # 3. Conflicts right before writing; the authoritative check is GitLab's own (one commit, all or none).
                conflicts = await self._batch_conflicts(batch)
                if conflicts:
                    return PublishResult(
                        state="conflict",
                        merge_request=None,
                        message="Часть документов пакета изменилась или уже существует в GitLab; ничего не записано.",
                        conflicts=tuple(conflicts),
                    )
                if state == "missing":
                    await self._create_branch(branch)
                try:
                    await self._commit_batch_safely(batch, branch)
                except _Conflict:
                    return PublishResult(
                        state="conflict",
                        merge_request=None,
                        message="GitLab отклонил коммит пакета: часть документов изменилась или уже существует. "
                        "Ничего не записано.",
                        conflicts=tuple(await self._batch_conflicts(batch)),
                    )
            # 4. ONE Merge Request for the whole batch.
            return await self._open_mr(
                branch,
                self._batch_title(batch),
                self._batch_description(batch, user),
                f"batch {batch.batch_id}",
                "Merge Request этого пакета уже существует.",
            )
        except RepositoryUnavailableError as exc:
            raise PublicationError(exc.code, exc.message) from exc
        except GitLabError as exc:
            raise PublicationError(
                exc.code, exc.message, retryable=exc.code not in ("gitlab_auth_failed", "gitlab_forbidden")
            ) from exc

    async def status(self) -> IntegrationStatus:
        repo_status = await self._repository.status()
        details = {"target_branch": self.target_branch, "branch_prefix": BRANCH_PREFIX}
        message = (
            f"Включено: предложение «Готово к ревью» отправляется в ветку {BRANCH_PREFIX}… и MR в "
            f"{self.target_branch}. Merge выполняют только ревьюеры GitLab."
        )
        state = "connected" if repo_status.state == "connected" else "error"
        if self._allowed is not None:
            details["write_allowed_project_ids"] = ",".join(sorted(self._allowed))
        if state == "error":
            message = (
                "Запись в GitLab недоступна, пока не работает чтение репозитория знаний: "
                f"{repo_status.human_readable_message}"
            )
        elif self._allowed is not None:
            try:
                resolved = await self._repository.resolve_project_numeric_id()
            except GitLabError as exc:
                return IntegrationStatus(
                    name="gitlab_proposals",
                    title="GitLab Merge Requests для предложений",
                    kind="proposal_publisher",
                    state="error",
                    capabilities=[
                        "create_branch",
                        "commit",
                        "open_merge_request",
                        "read_merge_request_state",
                    ],
                    details={**details, "error_code": exc.code},
                    human_readable_message=(
                        f"Запись недоступна: не удалось определить числовой ID проекта для проверки цели записи "
                        f"({exc.message}). Ничего не записывается, пока проверка не пройдёт."
                    ),
                )
            if resolved is None or resolved not in self._allowed:
                state = "error"
                message = (
                    f"Запись отключена: проект GitLab {self._repository.project_id} (ID "
                    f"{resolved or 'не определён'}) не входит в GITLAB_WRITE_ALLOWED_PROJECT_IDS."
                )
            else:
                details["write_target_project_id"] = resolved
        return IntegrationStatus(
            name="gitlab_proposals",
            title="GitLab Merge Requests для предложений",
            kind="proposal_publisher",
            state=state,
            capabilities=["create_branch", "commit", "open_merge_request", "read_merge_request_state"],
            details=details,
            human_readable_message=message,
        )


class _Conflict(GitLabError):
    def __init__(self) -> None:
        super().__init__("revision_conflict", "Документ в GitLab изменился после создания предложения.", 409)
