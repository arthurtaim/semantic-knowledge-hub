"""Russian labels of document statuses for text a reader sees (M13.1 R3, DEF-M13-007).

The API keeps the machine values (`approved`, `draft`, `in_review`, `deprecated`); text the server writes for a
person (answer warnings, the scope of a check, why a source was excluded) uses these labels — the same wording as the
UI (`frontend/src/lib/labels.ts` `STATUS_LABEL`).
"""

from __future__ import annotations

from app.domain.models import DocStatus

DOC_STATUS_LABEL: dict[str, str] = {
    DocStatus.approved.value: "Утверждён",
    DocStatus.draft.value: "Черновик",
    DocStatus.in_review.value: "На рассмотрении",
    DocStatus.deprecated.value: "Устаревший",
}
UNKNOWN_STATUS = "статус неизвестен"
DRAFT_SOURCES_WARNING = (
    "Среди цитируемых источников есть неутверждённые документы (черновики или на рассмотрении)."
)
DEPRECATED_SOURCES_WARNING = "Среди цитируемых источников есть устаревшие документы."


def status_label(status: str | DocStatus | None, *, lower: bool = False) -> str:
    value = status.value if isinstance(status, DocStatus) else status
    label = DOC_STATUS_LABEL.get(value or "", UNKNOWN_STATUS)
    return label.lower() if lower else label
