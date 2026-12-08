"""Line-level edits of ONE top-level front-matter key of an existing Markdown file.

Every change of an existing document's metadata that SKH proposes by itself — «Изменить важность» (`importance`,
app/domain/importance.py) and «Подтвердить актуальность» (`reviewed_at`, app/services/freshness_confirm.py) — goes
through `set_frontmatter_value`, so the GitLab diff shows only the changed line: the key's own lines are replaced, a new
line is inserted after an anchor key, or the key's lines are removed; every other byte of the front matter and the
body stays, the line endings and the BOM included (app/domain/line_endings.py, DEF-M12-008). The key and the anchor are
found by the YAML parser, not by the text of a line: a quoted key (`"reviewed_at": …`) is the key, the words
`reviewed_at:` inside a multi-line quoted title are not. If the edit would not read back as exactly that change (an
unusual YAML layout), nothing is rewritten — `FrontmatterLayoutError`, never a re-serialised YAML (DEF-M12-009).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import yaml
from yaml.nodes import MappingNode, ScalarNode

from app.domain.line_endings import BOM, match_line_format, normalize_newlines
from app.domain.schema import FrontmatterError, load_frontmatter, split_frontmatter


class FrontmatterLayoutError(FrontmatterError):
    """The key cannot be changed on its own lines only: the file is left as it is, for a person to edit."""

    def __init__(self, key: str) -> None:
        super().__init__(
            "frontmatter_layout_unsupported",
            f"Поле `{key}` записано в YAML-блоке так, что его нельзя изменить, не переписав другие строки "
            "метаданных. Ничего не изменено: измените поле вручную в исходном тексте документа («Редактировать» → «Открыть "
            "исходный текст»).",
        )


def _key_lines(yaml_text: str, lines: list[str]) -> dict[str, tuple[int, int]]:
    """`key -> (first line, end line)` (end exclusive) of every top-level key that starts a line, as the YAML parser
    reads it: the range ends with the value's last line; blank lines and comment lines after it are not part of it.
    Empty for a front matter that is not a block mapping (a flow mapping `{…}`, for one)."""
    root = yaml.compose(yaml_text, Loader=yaml.SafeLoader)
    if not isinstance(root, MappingNode) or root.flow_style:
        return {}
    spans: dict[str, tuple[int, int]] = {}
    for key_node, value_node in root.value:
        if not isinstance(key_node, ScalarNode) or key_node.start_mark.column != 0:
            continue
        start = key_node.start_mark.line
        end_mark = value_node.end_mark
        end = max(start + 1, end_mark.line + (1 if end_mark.column > 0 else 0))
        # A comment line after the value is not part of it, indented too — except inside a block scalar (`|`, `>`),
        # where a line starting with `#` is text.
        block_scalar = isinstance(value_node, ScalarNode) and value_node.style in ("|", ">")
        while end - 1 > start and (
            not lines[end - 1].strip()
            or lines[end - 1].startswith("#")
            or (not block_scalar and lines[end - 1].lstrip().startswith("#"))
        ):
            end -= 1
        spans.setdefault(str(key_node.value), (start, end))
    return spans


_ABSENT = object()


def key_only_change(before: str, after: str, key: str) -> tuple[bool, Any]:
    """`(True, new value)` when `after` changes `before` in the top-level `key` ONLY — the body and every other key are
    the same (the new value is None for a removed key); `(False, None)` for any other difference, for no difference and
    for a file whose front matter cannot be read."""
    try:
        old_yaml, old_body = split_frontmatter(before)
        new_yaml, new_body = split_frontmatter(after)
        old, new = load_frontmatter(old_yaml), load_frontmatter(new_yaml)
    except FrontmatterError:
        return False, None
    old_value, new_value = old.pop(key, _ABSENT), new.pop(key, _ABSENT)
    if old_body != new_body or old != new or old_value == new_value:
        return False, None
    return True, None if new_value is _ABSENT else new_value


def set_frontmatter_value(content: str, key: str, value: Any, *, after: Sequence[str] = ("status",)) -> str:
    """The file with ONLY `key` changed (`None` removes it). A new line goes after the first present key of `after`,
    else last. Raises FrontmatterError for a file without a readable front matter, FrontmatterLayoutError when the
    change cannot be made on the key's own lines."""
    normalized = normalize_newlines(content.lstrip(BOM))
    yaml_text, _ = split_frontmatter(normalized)
    original = load_frontmatter(yaml_text)
    rest = normalized[4 + len(yaml_text) :]  # "\n---" + the blank lines + the body, unchanged
    wanted = dict(original)
    wanted.pop(key, None)
    if value is not None:
        wanted[key] = value
    if wanted == original and (value is None) == (key not in original):
        return content
    lines = yaml_text.split("\n")
    spans = _key_lines(yaml_text, lines)
    new_lines = (
        []
        if value is None
        else yaml.safe_dump({key: value}, allow_unicode=True, default_flow_style=False, width=1000)
        .rstrip("\n")
        .split("\n")
    )
    if key in original:
        if key not in spans:
            raise FrontmatterLayoutError(key)
        start, end = spans[key]
        lines[start:end] = new_lines
    else:
        position = next((spans[anchor][1] for anchor in after if anchor in spans), len(lines))
        lines[position:position] = new_lines
    edited = "\n".join(lines)
    try:
        exact = load_frontmatter(edited) == wanted
    except FrontmatterError:
        exact = False
    if not exact:
        raise FrontmatterLayoutError(key)
    return match_line_format(content, f"---\n{edited}{rest}")
