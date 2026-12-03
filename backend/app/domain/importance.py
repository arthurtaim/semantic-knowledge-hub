"""Document importance tiers (docs/DOCUMENT_SCHEMA.md «importance»).

How important a document is for understanding and working in the team — a person's MANUAL judgement written in the
front matter (`importance: t2`). It is not the status, a task priority, a confidence, a confidentiality class or a
quality mark. Nothing computes it: not the type, the template, the title or text, the status, the link count, a model,
a search result or the graph. An absent value is «Не определён» and is never replaced by a default; it never enters
search ranking or the assistant's relevance.

This module is the one place of the typed value (`DocumentImportance`), the Russian names and explanations
(`IMPORTANCE_LEVELS`) and the line-level writer of the field (`set_importance`) that every change of an EXISTING file
uses, so a GitLab diff shows only the changed line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, TypeGuard

import yaml

DocumentImportance = Literal["t1", "t2", "t3", "t4"]
IMPORTANCE_KEY = "importance"
IMPORTANCE_VALUES: tuple[DocumentImportance, ...] = ("t1", "t2", "t3", "t4")
# The catalog filter's «Не определён» (`GET /api/documents?importance=none`, the facet value of an undefined level).
UNDEFINED_FILTER = "none"
IMPORTANCE_FILTER_VALUES: tuple[str, ...] = (*IMPORTANCE_VALUES, UNDEFINED_FILTER)


@dataclass(frozen=True)
class ImportanceLevel:
    value: DocumentImportance
    code: str  # «T1»
    name: str  # «Опорный»
    meaning: str  # what the level means
    examples: str  # typical documents of the level

    @property
    def label(self) -> str:
        return f"{self.code} — {self.name}"


IMPORTANCE_LEVELS: dict[DocumentImportance, ImportanceLevel] = {
    "t1": ImportanceLevel(
        "t1",
        "T1",
        "Опорный",
        "Основополагающий документ: ключевые определения, принципы, архитектура.",
        "глоссарий семантического слоя, целевая архитектура, принципы моделирования",
    ),
    "t2": ImportanceLevel(
        "t2",
        "T2",
        "Значимый",
        "Существенная спецификация, контракт или решение.",
        "спецификация витрины, контракт интеграции, архитектурное решение (ADR)",
    ),
    "t3": ImportanceLevel(
        "t3",
        "T3",
        "Рабочий",
        "Документ для текущей операционной или технической работы.",
        "регламент загрузки, маппинг атрибутов, инструкция по сопровождению",
    ),
    "t4": ImportanceLevel(
        "t4",
        "T4",
        "Справочный",
        "Вспомогательный, информационный или исследовательский материал.",
        "заметки встречи, обзор, исследование вариантов",
    ),
}
UNDEFINED_NAME = "Не определён"
UNDEFINED_TEXT = "Важность не определена"

_LEVELS_TEXT = ", ".join(f"{value} ({level.label})" for value, level in IMPORTANCE_LEVELS.items())
INVALID_IMPORTANCE_MESSAGE = (
    f"Поле `importance` — одно из значений: {_LEVELS_TEXT}. Без поля уровень «{UNDEFINED_NAME}». Другие значения "
    "(например, T2, high или число) недопустимы."
)
IMPORTANCE_REQUIRED_MESSAGE = (
    "Выберите уровень важности нового документа перед отправкой на ревью: T1 — Опорный, T2 — Значимый, "
    "T3 — Рабочий или T4 — Справочный. Сохранить черновик можно и без него."
)
AI_IMPORTANCE_MESSAGE = "ИИ не меняет уровень важности документа: его выбирает человек («Изменить важность» на странице документа)."


def is_importance(value: object) -> TypeGuard[DocumentImportance]:
    return isinstance(value, str) and value in IMPORTANCE_VALUES


def parse_importance(raw: Any) -> tuple[DocumentImportance | None, bool]:
    """(value, invalid) of a front-matter `importance` value. Absent / null is undefined and never an error; only the
    four exact lower-case codes are valid — `T2`, `high`, a number or an empty string are not."""
    if raw is None:
        return None, False
    if is_importance(raw):
        return raw, False
    return None, True


def importance_label(value: str | None) -> str:
    """«T2 — Значимый»; «Не определён» for no (or an unknown) value."""
    return IMPORTANCE_LEVELS[value].label if is_importance(value) else UNDEFINED_NAME


def importance_rank(value: str | None) -> int:
    """Sort key of «По важности»: T1 → T2 → T3 → T4 → «Не определён»."""
    return IMPORTANCE_VALUES.index(value) if is_importance(value) else len(IMPORTANCE_VALUES)


def frontmatter_importance(content: str) -> DocumentImportance | None:
    """The valid level of a Markdown file; None when absent, invalid or the front matter cannot be read."""
    from app.domain.schema import FrontmatterError, load_frontmatter, split_frontmatter

    try:
        meta = load_frontmatter(split_frontmatter(content)[0])
    except FrontmatterError:
        return None
    return parse_importance(meta.get(IMPORTANCE_KEY))[0]


_KEY_LINE = re.compile(rf"^{IMPORTANCE_KEY}\s*:")
_STATUS_LINE = re.compile(r"^status\s*:")


def _continues(line: str) -> bool:
    """A line of a block value under a top-level key (indented, or a sequence item at column 0)."""
    return line.startswith((" ", "\t")) or line == "-" or line.startswith("- ")


def set_importance(content: str, value: DocumentImportance | None) -> str:
    """The file with ONLY `importance` changed: the line replaced, inserted (after `status:`, else last) or removed
    (`None`); every other byte of the front matter and the body stays. A value written as a block is replaced as a
    whole. If the line edit would not read back as exactly that change (an unusual YAML layout), the mapping is
    re-serialised instead — still with every other key and value kept. Raises FrontmatterError for a file without a
    readable front matter."""
    return _set_value(content, value)


def _set_value(content: str, value: Any) -> str:
    from app.domain.schema import load_frontmatter, split_frontmatter

    normalized = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    yaml_text, _ = split_frontmatter(normalized)
    original = load_frontmatter(yaml_text)
    rest = normalized[4 + len(yaml_text) :]  # "\n---" + the blank lines + the body, unchanged
    wanted = dict(original)
    wanted.pop(IMPORTANCE_KEY, None)
    if value is not None:
        wanted[IMPORTANCE_KEY] = value
    if wanted == original and (value is None) == (IMPORTANCE_KEY not in original):
        return normalized
    lines = yaml_text.split("\n")
    start = next((i for i, line in enumerate(lines) if _KEY_LINE.match(line)), None)
    new_lines = (
        []
        if value is None
        else yaml.safe_dump({IMPORTANCE_KEY: value}, allow_unicode=True, default_flow_style=False, width=1000)
        .rstrip("\n")
        .split("\n")
    )
    if start is not None:
        end = start + 1
        while end < len(lines) and _continues(lines[end]):
            end += 1
        lines[start:end] = new_lines
    else:
        anchor = next((i for i, line in enumerate(lines) if _STATUS_LINE.match(line)), None)
        position = len(lines) if anchor is None else anchor + 1
        lines[position:position] = new_lines
    edited = "\n".join(lines)
    try:
        if load_frontmatter(edited) == wanted:
            return f"---\n{edited}{rest}"
    except ValueError:
        pass
    dumped = yaml.safe_dump(wanted, allow_unicode=True, sort_keys=False, default_flow_style=False, width=1000)
    return f"---\n{dumped.rstrip(chr(10))}{rest}"


_UNREADABLE = object()


def _raw_value(content: str) -> Any:
    """The `importance` value exactly as the file states it (None when absent or null); `_UNREADABLE` without a
    readable front matter."""
    from app.domain.schema import FrontmatterError, load_frontmatter, split_frontmatter

    try:
        return load_frontmatter(split_frontmatter(content)[0]).get(IMPORTANCE_KEY)
    except FrontmatterError:
        return _UNREADABLE


def importance_changed(before: str, after: str) -> bool:
    """Whether `after` states another `importance` than `before` (absent and null are the same «Не определён»). A file
    whose front matter cannot be read is reported by the document validation, not here."""
    old, new = _raw_value(before), _raw_value(after)
    return old is not _UNREADABLE and new is not _UNREADABLE and old != new


def restore_importance(content: str, base: str) -> str:
    """`content` with the `importance` of `base` put back (the line-level writer); unchanged when either file has no
    readable front matter."""
    value = _raw_value(base)
    if value is _UNREADABLE:
        return content
    try:
        return _set_value(content, value)
    except ValueError:
        return content
