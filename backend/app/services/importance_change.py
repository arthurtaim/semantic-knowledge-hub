"""«Изменить важность» of an existing document (docs/DOCUMENT_SCHEMA.md «importance», docs/API_CONTRACTS.md).

The level of an approved document is never written directly: the change is an ordinary change PROPOSAL built from the
document's CURRENT file in the reader's snapshot with ONLY the `importance` line replaced, inserted or removed (the
line-level writer of app/domain/importance.py), so the GitLab diff shows exactly that line. It then follows the normal
path — check → «Готово к ревью» → GitLab Draft MR → merge → sync. The base revision is checked like any proposal's.
"""

from __future__ import annotations

import logging

from app.adapters.knowledge.base import (
    DocumentNotFoundError,
    DuplicateDocumentIdError,
    KnowledgeRepository,
    RepositoryUnavailableError,
)
from app.domain.frontmatter_edit import FrontmatterLayoutError
from app.domain.importance import importance_label, set_importance
from app.domain.models import DocumentRecord, UserContext
from app.domain.proposals import DraftCreate, ImportanceChange, ProposalDetail
from app.domain.schema import FrontmatterError, is_valid_document_id
from app.errors import ApiError
from app.services.proposals import ProposalService

logger = logging.getLogger("skh.importance")


def change_reason(before: str | None, after: str | None, reason: str) -> str:
    """The proposal's reason (and so the MR title and description): the change on the first line, then the person's
    reason."""
    return f"Важность: {importance_label(before)} → {importance_label(after)}. Причина: {reason.strip()}"


class ImportanceChangeService:
    def __init__(self, proposals: ProposalService, repository: KnowledgeRepository) -> None:
        self._proposals = proposals
        self._repository = repository

    async def _document(self, user: UserContext, document_id: str) -> DocumentRecord:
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
        except RepositoryUnavailableError as exc:
            raise ApiError(503, exc.code, f"Источник знаний недоступен: {exc.message}") from exc

    async def propose(self, user: UserContext, document_id: str, req: ImportanceChange) -> ProposalDetail:
        """A change proposal (operation `update`, status `draft`); the document is never modified here."""
        doc = await self._document(user, document_id)
        if req.base_revision != doc.revision:
            raise ApiError(
                409,
                "revision_conflict",
                "Документ изменился после того, как вы его открыли: важность не изменена. Обновите документ и "
                "выберите уровень ещё раз.",
                {"current_revision": doc.revision, "base_revision": req.base_revision},
            )
        try:
            proposed = set_importance(doc.raw, req.importance)
        except FrontmatterLayoutError as exc:  # never a re-serialised YAML (DEF-M12-009)
            raise ApiError(422, "importance_layout_unsupported", exc.message) from exc
        except FrontmatterError as exc:
            raise ApiError(
                422, "importance_invalid_document", f"Метаданные документа не разобрать: {exc.message}"
            ) from exc
        if proposed.replace("\r\n", "\n") == doc.raw.replace("\r\n", "\n"):
            raise ApiError(
                422,
                "importance_unchanged",
                f"Уровень важности уже «{importance_label(doc.importance)}»: изменений нет.",
            )
        created = await self._proposals.create(
            user,
            DraftCreate(
                document_id=doc.id,
                base_revision=req.base_revision,
                proposed_content=proposed,
                reason=change_reason(doc.importance, req.importance, req.reason),
                origin="manual",
            ),
        )
        logger.info(
            "importance change proposed document=%s proposal=%s to=%s", doc.id, created.id, req.importance
        )
        return created
