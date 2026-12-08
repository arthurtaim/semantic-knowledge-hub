"""The unified document editor (docs/UNIFIED_DOCUMENT_EDITOR.md): the form of an EXISTING document → the proposed file.

The editor shows the person's fields — title, owner, tags, related documents, sources, summary, importance — and the
Markdown body. Saving rewrites ONLY what the person changed: each changed key on its own lines
(`set_frontmatter_value`, the same line-level edit as «Изменить важность»), the body after the front matter. Every other
byte stays as it is in the file the edit starts from: the ID, type, status, template, typed relations, entity
declarations, provenance, unknown keys, comments, the line endings and the BOM. A layout that cannot be changed line by
line is refused (`FrontmatterLayoutError`), never re-serialised — the raw editor stays for such a file.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.frontmatter_edit import set_frontmatter_value
from app.domain.importance import DocumentImportance
from app.domain.line_endings import BOM, match_line_format, normalize_newlines
from app.domain.schema import load_frontmatter, split_frontmatter

# An empty owner of a document that had one: «unknown», as for a new document — never an invented owner.
UNASSIGNED_OWNER = "unassigned"
LIST_KEYS = ("tags", "related_ids", "source_refs")
# Where a key the file does not have yet goes (after the first present anchor), so the diff reads naturally.
ANCHORS: dict[str, tuple[str, ...]] = {
    "owner": ("status",),
    "importance": ("status",),
    "tags": ("owner", "status"),
    "related_ids": ("tags", "owner", "status"),
    "source_refs": ("related_ids", "tags", "owner", "status"),
    "summary": ("title",),
}


class DocumentEditFields(BaseModel):
    """The fields of the unified editor for an existing document that the person CHANGED: a key that is not sent is
    not touched, whatever the form showed for it (the form shows some YAML values only approximately — a comma inside
    a source, duplicates, an invalid level — and an untouched field must never reach the diff). `summary` and
    `importance` sent as null remove the key; the other keys cannot be null. The ID, type, status, path and template are
    not here: they are shown, not edited (a rename or a status change is its own reviewed step)."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=300)
    owner: str | None = Field(default=None, max_length=100)
    tags: list[str] | None = Field(default=None, max_length=30)
    related_ids: list[str] | None = Field(default=None, max_length=50)
    source_refs: list[str] | None = Field(default=None, max_length=50)
    summary: str | None = Field(default=None, max_length=1000)
    importance: DocumentImportance | None = None

    @model_validator(mode="after")
    def _no_null_for_kept_keys(self) -> DocumentEditFields:
        for key in ("title", "owner", *LIST_KEYS):
            if key in self.model_fields_set and getattr(self, key) is None:
                raise ValueError(f"`{key}` cannot be null: leave it out to keep the value")
        return self


class DocumentEditView(BaseModel):
    """The form of a file: its front matter as read (JSON-safe) and its Markdown body."""

    metadata: dict[str, object]
    body: str


class DocumentEditStart(DocumentEditView):
    """`GET /api/documents/{id}/edit-view`: the form of the reader's current revision, the start of the editor."""

    document_id: str
    revision: str
    path: str


def edit_view(content: str) -> DocumentEditView:
    """The form of `content`. Raises FrontmatterError for a file without a readable front matter."""
    yaml_text, body = split_frontmatter(content)
    meta = load_frontmatter(yaml_text)
    return DocumentEditView(
        metadata={str(k): (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in meta.items()},
        body=body,
    )


def _clean_list(values: list[str]) -> list[str]:
    return [value.strip() for value in values if value.strip()]


def changed_keys(current: dict[str, Any], fields: DocumentEditFields) -> dict[str, Any]:
    """`key -> new value` (None: remove the key) for every SENT form field that differs from `current`."""
    sent = fields.model_fields_set
    changes: dict[str, Any] = {}
    if "title" in sent and fields.title is not None:
        title = fields.title.strip()
        if current.get("title") != title:
            changes["title"] = title
    if "owner" in sent and fields.owner is not None:
        owner = fields.owner.strip()
        if not owner and current.get("owner") not in (None, "", UNASSIGNED_OWNER):
            owner = UNASSIGNED_OWNER
        if owner and current.get("owner") != owner:
            changes["owner"] = owner
    for key in LIST_KEYS:
        values = getattr(fields, key)
        if key not in sent or values is None:
            continue
        wanted = _clean_list(values)
        old = current.get(key)
        old_list = [str(v) for v in old] if isinstance(old, list) else None
        if old_list == wanted or (key not in current and not wanted):
            continue
        changes[key] = wanted
    if "summary" in sent:
        summary = (fields.summary or "").strip() or None
        if summary != current.get("summary") and (summary is not None or "summary" in current):
            changes["summary"] = summary
    if (
        "importance" in sent
        and fields.importance != current.get("importance")
        and (fields.importance is not None or "importance" in current)
    ):
        changes["importance"] = fields.importance
    return changes


def replace_body(content: str, body: str) -> str:
    """`content` with the Markdown after its front matter replaced by `body` (the same bytes when it is the same)."""
    normalized = normalize_newlines(content.lstrip(BOM))
    _, old_body = split_frontmatter(normalized)
    new_body = normalize_newlines(body)
    if new_body == old_body:
        return content
    head = normalized[: len(normalized) - len(old_body)]
    if not head.endswith("\n"):
        head += "\n"
    if new_body and not new_body.endswith("\n"):
        new_body += "\n"
    return match_line_format(content, head + new_body)


def apply_document_edit(content: str, fields: DocumentEditFields, body: str) -> str:
    """The file `content` with the form's changes applied — nothing else changed. Raises FrontmatterError (unreadable
    front matter) or FrontmatterLayoutError (a key that cannot be changed on its own lines)."""
    yaml_text, _ = split_frontmatter(content)
    return apply_changes(content, changed_keys(load_frontmatter(yaml_text), fields), body)


def apply_changes(content: str, changes: Mapping[str, Any], body: str) -> str:
    """`content` with each key of `changes` rewritten on its own lines (None removes it) and the body replaced; every
    other byte stays. Shared by the form and by accepted AI items of an existing document. Raises
    FrontmatterLayoutError when a key cannot be changed on its own lines."""
    result = content
    for key, value in changes.items():
        result = set_frontmatter_value(result, key, value, after=ANCHORS.get(key, ("status",)))
    return replace_body(result, body)
