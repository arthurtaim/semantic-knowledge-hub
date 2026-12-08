"""The unified document editor (docs/UNIFIED_DOCUMENT_EDITOR.md): the form of an EXISTING document → the proposed file.

The editor shows the person's fields — title, owner, tags, related documents, sources, summary, importance — and the
Markdown body. Saving rewrites ONLY what the person changed: each changed key on its own lines
(`set_frontmatter_value`, the same line-level edit as «Изменить важность»), the body after the front matter. Every other
byte stays as it is in the file the edit starts from: the ID, type, status, template, typed relations, entity
declarations, provenance, unknown keys, comments, the line endings and the BOM. A layout that cannot be changed line by
line is refused (`FrontmatterLayoutError`), never re-serialised — the raw editor stays for such a file.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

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
    """The fields of the unified editor for an existing document. The ID, type, status, path and template are not
    here: they are shown, not edited (a rename or a status change is its own reviewed step)."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=300)
    owner: str = Field(default="", max_length=100)
    tags: list[str] = Field(default_factory=list, max_length=30)
    related_ids: list[str] = Field(default_factory=list, max_length=50)
    source_refs: list[str] = Field(default_factory=list, max_length=50)
    summary: str | None = Field(default=None, max_length=1000)
    importance: DocumentImportance | None = None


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
    """`key -> new value` (None: remove the key) for every form field that differs from `current`."""
    changes: dict[str, Any] = {}
    title = fields.title.strip()
    if current.get("title") != title:
        changes["title"] = title
    owner = fields.owner.strip()
    if not owner and current.get("owner") not in (None, "", UNASSIGNED_OWNER):
        owner = UNASSIGNED_OWNER
    if owner and current.get("owner") != owner:
        changes["owner"] = owner
    for key in LIST_KEYS:
        wanted = _clean_list(getattr(fields, key))
        old = current.get(key)
        old_list = [str(v) for v in old] if isinstance(old, list) else None
        if old_list == wanted or (key not in current and not wanted):
            continue
        changes[key] = wanted
    summary = (fields.summary or "").strip() or None
    if summary != current.get("summary") and (summary is not None or "summary" in current):
        changes["summary"] = summary
    if fields.importance != current.get("importance") and (
        fields.importance is not None or "importance" in current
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
    result = content
    for key, value in changed_keys(load_frontmatter(yaml_text), fields).items():
        result = set_frontmatter_value(result, key, value, after=ANCHORS.get(key, ("status",)))
    return replace_body(result, body)
