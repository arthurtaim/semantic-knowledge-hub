"""Line-level edits of ONE top-level front-matter key of an existing Markdown file.

Every change of an existing document's metadata that SKH proposes by itself — «Изменить важность» (`importance`,
app/domain/importance.py) and «Подтвердить актуальность» (`reviewed_at`, app/services/freshness_confirm.py) — goes
through `set_frontmatter_value`, so the GitLab diff shows only the changed line: the line is replaced, inserted after an
anchor key, or removed; every other byte of the front matter and the body stays, the line endings and the BOM included
(app/domain/line_endings.py, DEF-M12-008). If the line edit would not read back as exactly that change (an unusual YAML
layout), the mapping is re-serialised instead — still with every other key and value kept.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import yaml

from app.domain.line_endings import BOM, match_line_format, normalize_newlines


def _continues(line: str) -> bool:
    """A line of a block value under a top-level key (indented, or a sequence item at column 0)."""
    return line.startswith((" ", "\t")) or line == "-" or line.startswith("- ")


def _key_line(key: str) -> re.Pattern[str]:
    return re.compile(rf"^{re.escape(key)}\s*:")


def set_frontmatter_value(content: str, key: str, value: Any, *, after: Sequence[str] = ("status",)) -> str:
    """The file with ONLY `key` changed (`None` removes it). A new line goes after the first present key of `after`,
    else last. Raises FrontmatterError for a file without a readable front matter."""
    from app.domain.schema import load_frontmatter, split_frontmatter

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
    pattern = _key_line(key)
    start = next((i for i, line in enumerate(lines) if pattern.match(line)), None)
    new_lines = (
        []
        if value is None
        else yaml.safe_dump({key: value}, allow_unicode=True, default_flow_style=False, width=1000)
        .rstrip("\n")
        .split("\n")
    )
    if start is not None:
        end = start + 1
        while end < len(lines) and _continues(lines[end]):
            end += 1
        lines[start:end] = new_lines
    else:
        position = len(lines)
        for anchor_key in after:
            anchor_re = _key_line(anchor_key)
            anchor = next((i for i, line in enumerate(lines) if anchor_re.match(line)), None)
            if anchor is not None:
                position = anchor + 1
                while position < len(lines) and _continues(lines[position]):
                    position += 1
                break
        lines[position:position] = new_lines
    edited = "\n".join(lines)
    try:
        if load_frontmatter(edited) == wanted:
            return match_line_format(content, f"---\n{edited}{rest}")
    except ValueError:
        pass
    dumped = yaml.safe_dump(wanted, allow_unicode=True, sort_keys=False, default_flow_style=False, width=1000)
    return match_line_format(content, f"---\n{dumped.rstrip(chr(10))}{rest}")
