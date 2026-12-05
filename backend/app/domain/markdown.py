"""Safe Markdown processing: one parser for sections, plain text, anchors and sanitized HTML.

Using the same token stream for section extraction and HTML rendering guarantees that a
citation's `section_anchor` matches the `id` of the rendered heading.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any
from urllib.parse import quote

import nh3
from markdown_it import MarkdownIt
from markdown_it.renderer import RendererHTML
from markdown_it.token import Token
from markdown_it.utils import EnvType, OptionsDict

from app.domain.models import Section
from app.domain.structured_table import (
    FENCE_LANGUAGE,
    MAX_SPAN,
    StructuredTable,
    StructuredTableError,
    is_structured_info,
    parse_table,
)
from app.domain.wikilinks import WikiLink, use_wikilinks, wikilinks_from_tokens

_ALLOWED_TAGS = {
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "p",
    "br",
    "hr",
    "blockquote",
    "ul",
    "ol",
    "li",
    "strong",
    "em",
    "s",
    "del",
    "code",
    "pre",
    "a",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "span",
}
_ALLOWED_ATTRIBUTES = {
    "h1": {"id"},
    "h2": {"id"},
    "h3": {"id"},
    "h4": {"id"},
    "h5": {"id"},
    "h6": {"id"},
    "a": {"href", "title", "target", "class"},
    "code": {"class"},
    "span": {"class"},
    "ol": {"start"},
    # M12-G4 structured tables: spans only, and only as integers 2…MAX_SPAN (`_attribute_filter`).
    "th": {"rowspan", "colspan"},
    "td": {"rowspan", "colspan"},
}
_ALLOWED_URL_SCHEMES = {"http", "https", "mailto"}
# GFM column alignment (`:---`, `:---:`, `---:`) as one of three fixed classes on table cells — the parser's
# `style="text-align:…"` never reaches the HTML; nothing else may set a class on th/td (docs/DOCUMENT_TABLES.md).
_ALIGN_CLASSES = {"left": "md-align-left", "center": "md-align-center", "right": "md-align-right"}
_ALLOWED_CLASSES = {"th": set(_ALIGN_CLASSES.values()), "td": set(_ALIGN_CLASSES.values())}
_TEXT_ALIGN_RE = re.compile(r"^\s*text-align\s*:\s*(left|center|right)\s*;?\s*$")
_DOC_LINK_RE = re.compile(r"^(?:\./)?([A-Za-z0-9][A-Za-z0-9_.-]{0,127})\.md(#[\w-]*)?$")
_SPAN_VALUE_RE = re.compile(r"[0-9]{1,2}")


def _attribute_filter(element: str, attribute: str, value: str) -> str | None:
    """Defence in depth for the structured-table spans: a rowspan/colspan survives sanitizing only as an integer
    2…MAX_SPAN (the renderer writes them only from a validated table, never from cell text)."""
    if attribute in ("rowspan", "colspan"):
        return value if _SPAN_VALUE_RE.fullmatch(value) and 2 <= int(value) <= MAX_SPAN else None
    return value


def slugify(text: str) -> str:
    """GitHub-like heading slug that keeps Unicode letters (Cyrillic) and digits."""
    normalized = unicodedata.normalize("NFKC", text).strip().lower()
    chars: list[str] = []
    for ch in normalized:
        if ch.isalnum():
            chars.append(ch)
        elif ch in (" ", "-", "_"):
            chars.append("-")
    slug = re.sub(r"-{2,}", "-", "".join(chars)).strip("-")
    return slug or "section"


class AnchorRegistry:
    """Assigns unique anchors in document order (`intro`, `intro-1`, …)."""

    def __init__(self) -> None:
        self._seen: dict[str, int] = {}

    def assign(self, heading: str) -> str:
        base = slugify(heading)
        count = self._seen.get(base, 0)
        self._seen[base] = count + 1
        return base if count == 0 else f"{base}-{count}"


def _new_parser() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False})
    md.enable(["table", "strikethrough"])
    return use_wikilinks(md)


# Resolves a WikiLink target to (canonical ID, title) among documents the READER can see; None otherwise.
WikiResolver = Callable[[str], tuple[str, str] | None]


_PARSER = _new_parser()
# The text of a structured-table cell (docs/ADR_M12_STRUCTURED_TABLES.md): inline Markdown as data — no raw HTML, no
# tables, no WikiLinks (a `[[ID]]` in a cell stays text, so no link edge exists that the link graph does not show).
_CELL_PARSER = MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False}).enable(
    ["strikethrough"]
)


def _inline_plain(token: Token) -> str:
    parts: list[str] = []
    for child in token.children or []:
        if child.type in ("text", "code_inline", "wikilink"):
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
        elif child.type == "image":
            parts.append(child.content)
    return "".join(parts)


def cell_inline_tokens(text: str) -> list[Token]:
    tokens = _CELL_PARSER.parseInline(text, {})
    return list(tokens[0].children or []) if tokens else []


def cell_plain(text: str) -> str:
    """The plain text of a structured-table cell, as a GFM cell contributes it to `Section.text`."""
    tokens = _CELL_PARSER.parseInline(text, {})
    return _inline_plain(tokens[0]).strip() if tokens else ""


def structured_table_of(token: Token) -> StructuredTable | None:
    """The validated table of a ```skh-table fence; None for any other token. Raises StructuredTableError."""
    if token.type != "fence" or not is_structured_info(token.info):
        return None
    return parse_table(token.content)


@dataclass(frozen=True)
class StructuredBlock:
    """A ```skh-table fence of a body, found as `parse_markdown` finds it (the server's parser, any nesting): its lines
    `[start, end)` of `body.split("\\n")` (0-based, the fences included), its content and its valid table (None when
    the block is invalid)."""

    start: int
    end: int
    content: str
    table: StructuredTable | None


def structured_blocks(body: str) -> list[StructuredBlock]:
    """Every ```skh-table block of a body, in document order."""
    if FENCE_LANGUAGE not in body:
        return []
    blocks: list[StructuredBlock] = []
    for token in _PARSER.parse(body):
        if token.type != "fence" or not is_structured_info(token.info):
            continue
        try:
            table = parse_table(token.content)
        except StructuredTableError:
            table = None
        start, end = token.map or (0, 0)
        blocks.append(StructuredBlock(start, end, token.content, table))
    return blocks


@dataclass(frozen=True)
class ParsedMarkdown:
    sections: list[Section]
    plain_text: str
    paragraphs: list[str]
    wikilinks: list[WikiLink]
    # (ordinal of the ```skh-table block in the document, 1-based; the validator's message) of every INVALID block.
    table_problems: list[tuple[int, str]] = field(default_factory=list)


def parse_markdown(body: str, title_fallback: str = "") -> ParsedMarkdown:
    """Split Markdown into heading-delimited sections of plain text."""
    tokens = _PARSER.parse(body)
    anchors = AnchorRegistry()
    sections: list[Section] = []
    paragraphs: list[str] = []
    current_heading = title_fallback
    current_anchor = ""
    current_level = 0
    current_blocks: list[str] = []
    in_heading = False
    heading_level = 0
    table_problems: list[tuple[int, str]] = []
    structured = 0

    def flush() -> None:
        text = "\n".join(b for b in current_blocks if b).strip()
        if text or current_anchor:
            sections.append(
                Section(heading=current_heading, anchor=current_anchor, level=current_level, text=text)
            )

    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            in_heading = True
            heading_level = int(token.tag[1])
        elif token.type == "heading_close":
            in_heading = False
        elif token.type == "inline" and in_heading:
            flush()
            current_heading = _inline_plain(token).strip()
            current_anchor = anchors.assign(current_heading)
            current_level = heading_level
            current_blocks = []
        elif token.type == "inline":
            text = _inline_plain(token).strip()
            if text:
                current_blocks.append(text)
                prev = tokens[i - 1].type if i > 0 else ""
                if prev == "paragraph_open":
                    paragraphs.append(text)
        elif token.type == "fence" and is_structured_info(token.info):
            # M12-G4: a valid structured table contributes its cell texts (reading order, one line per cell) — never
            # the JSON keys, positions or `merged_from`; an invalid block stays code. Independent of the display flag,
            # so switching the flag never leaves a stale index.
            structured += 1
            try:
                table = parse_table(token.content)
            except StructuredTableError as exc:
                table_problems.append((structured, exc.message))
                code = token.content.strip()
                if code:
                    current_blocks.append(code)
            else:
                current_blocks.extend(line for line in (cell_plain(c.text) for c in table.cells) if line)
        elif token.type in ("fence", "code_block"):
            code = token.content.strip()
            if code:
                current_blocks.append(code)
    flush()
    plain = "\n".join(s.text for s in sections if s.text)
    return ParsedMarkdown(
        sections=sections,
        plain_text=plain,
        paragraphs=paragraphs,
        wikilinks=wikilinks_from_tokens(tokens, body),
        table_problems=table_problems,
    )


@dataclass(frozen=True)
class TextBlock:
    """A prose block of a section (paragraph, list item, code): its plain text, as in `Section.text`."""

    text: str


@dataclass(frozen=True)
class TableBlock:
    """A Markdown table of a section: the header row and the body rows, cells as plain text (pipes escaped as
    `\\|` in the source are plain `|` here; the alignment row is not a row)."""

    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


Block = TextBlock | TableBlock


@lru_cache(maxsize=128)
def section_blocks(body: str) -> tuple[tuple[str, tuple[Block, ...]], ...]:
    """(anchor, blocks) of every section, in document order, from the SAME token stream and anchors as
    `parse_markdown`: a table cell is exactly the line it contributes to `Section.text`, so the words of a
    passage (and of a quote from it) can be traced back to the table, row and cell they come from.
    Display only — retrieval and quote verification keep using `Section.text`."""
    tokens = _PARSER.parse(body)
    anchors = AnchorRegistry()
    result: list[tuple[str, tuple[Block, ...]]] = []
    current_anchor = ""
    blocks: list[Block] = []
    in_heading = False
    table: list[list[str]] | None = None

    def flush() -> None:
        if blocks or current_anchor:
            result.append((current_anchor, tuple(blocks)))

    for token in tokens:
        if token.type == "heading_open":
            in_heading = True
        elif token.type == "heading_close":
            in_heading = False
        elif token.type == "inline" and in_heading:
            flush()
            current_anchor = anchors.assign(_inline_plain(token).strip())
            blocks = []
        elif token.type == "table_open":
            table = []
        elif token.type == "tr_open" and table is not None:
            table.append([])
        elif token.type == "inline" and table is not None and table:
            table[-1].append(_inline_plain(token).strip())
        elif token.type == "table_close" and table is not None:
            if table:
                blocks.append(TableBlock(tuple(table[0]), tuple(tuple(row) for row in table[1:])))
            table = None
        elif token.type == "inline":
            text = _inline_plain(token).strip()
            if text:
                blocks.append(TextBlock(text))
        elif token.type in ("fence", "code_block"):
            grid = _structured_grid(token)
            if grid is not None:
                blocks.append(TableBlock(tuple(grid[0]), tuple(tuple(row) for row in grid[1:])))
                continue
            code = token.content.strip()
            if code:
                blocks.append(TextBlock(code))
    flush()
    return tuple(result)


def _structured_grid(token: Token) -> list[list[str]] | None:
    """A valid structured table as a grid of plain cell texts: each cell at its top-left position, the positions it
    covers empty (they add no words, so the words of the grid are exactly the lines it adds to `Section.text`)."""
    try:
        table = structured_table_of(token)
    except StructuredTableError:
        return None
    if table is None:
        return None
    grid = [["" for _ in range(table.columns)] for _ in range(table.rows)]
    for cell in table.cells:
        grid[cell.r][cell.c] = cell_plain(cell.text)
    return grid


class _SafeRenderer(RendererHTML):
    """Adds heading anchors, neutralizes images and marks external links."""

    def heading_open(self, tokens: Sequence[Token], idx: int, options: OptionsDict, env: EnvType) -> str:
        registry: AnchorRegistry = env.setdefault("anchors", AnchorRegistry())
        inline = tokens[idx + 1]
        tokens[idx].attrSet("id", registry.assign(_inline_plain(inline).strip()))
        return self.renderToken(tokens, idx, options, env)

    def _aligned_cell(self, tokens: Sequence[Token], idx: int, options: OptionsDict, env: EnvType) -> str:
        token = tokens[idx]
        style = token.attrGet("style")
        if style is not None:
            match = _TEXT_ALIGN_RE.match(str(style))
            token.attrs.pop("style", None)
            if match:
                token.attrSet("class", _ALIGN_CLASSES[match.group(1)])
        return self.renderToken(tokens, idx, options, env)

    def th_open(self, tokens: Sequence[Token], idx: int, options: OptionsDict, env: EnvType) -> str:
        return self._aligned_cell(tokens, idx, options, env)

    def td_open(self, tokens: Sequence[Token], idx: int, options: OptionsDict, env: EnvType) -> str:
        return self._aligned_cell(tokens, idx, options, env)

    def fence(self, tokens: Sequence[Token], idx: int, options: OptionsDict, env: EnvType) -> str:
        token = tokens[idx]
        if not env.get("structured_tables") or not is_structured_info(token.info):
            return super().fence(tokens, idx, options, env)
        ordinal = int(env.get("structured_ordinal", 0)) + 1
        env["structured_ordinal"] = ordinal
        try:
            table = parse_table(token.content)
        except StructuredTableError as exc:  # never a half table: say why, and show the block as it is
            notice = html.escape(
                f"Таблица skh-table № {ordinal} не показана: {exc.message} Исходный блок — ниже."
            )
            return f'<p><span class="md-table-error">{notice}</span></p>\n' + super().fence(
                tokens, idx, options, env
            )
        return self._structured_table(table, options)

    def _structured_table(self, table: StructuredTable, options: OptionsDict) -> str:
        """A validated table: spans only from its bounded integers, alignment only as the three fixed classes, cell
        text rendered as inline Markdown with this renderer's rules (raw HTML is text, images are placeholders)."""
        rows: list[list[str]] = [[] for _ in range(table.rows)]
        inline_env: dict[str, Any] = {}
        for cell in table.cells:
            tag = "th" if cell.header else "td"
            attrs = ""
            if cell.rowspan > 1:
                attrs += f' rowspan="{cell.rowspan}"'
            if cell.colspan > 1:
                attrs += f' colspan="{cell.colspan}"'
            if cell.align is not None:
                attrs += f' class="{_ALIGN_CLASSES[cell.align]}"'
            content = self.renderInline(cell_inline_tokens(cell.text), options, inline_env)
            rows[cell.r].append(f"<{tag}{attrs}>{content}</{tag}>\n")
        body = "".join(f"<tr>\n{''.join(cells)}</tr>\n" for cells in rows)
        return f"<table>\n<tbody>\n{body}</tbody>\n</table>\n"

    def image(self, tokens: Sequence[Token], idx: int, options: OptionsDict, env: EnvType) -> str:
        alt = html.escape(_inline_plain(tokens[idx]) or "без подписи")
        return f'<span class="md-image-placeholder">[Изображение: {alt}]</span>'

    def wikilink(self, tokens: Sequence[Token], idx: int, options: OptionsDict, env: EnvType) -> str:
        meta = tokens[idx].meta
        label = str(meta.get("label") or "")
        resolve: WikiResolver | None = env.get("wikilink_resolve")
        found = resolve(str(meta.get("target", ""))) if resolve else None
        if found is None:  # missing, inaccessible or a title link: show only what the author wrote
            text = html.escape(label or str(meta.get("target", "")))
            return f'<span class="wikilink wikilink--unresolved" title="Ссылка не разрешена">{text}</span>'
        doc_id, title = found
        anchor = str(meta.get("anchor") or "")
        href = f"/documents/{quote(doc_id)}" + (f"#{quote(slugify(anchor))}" if anchor else "")
        text = html.escape(label or doc_id)
        return f'<a href="{href}" class="wikilink" title="{html.escape(title)}">{text}</a>'

    def link_open(self, tokens: Sequence[Token], idx: int, options: OptionsDict, env: EnvType) -> str:
        token = tokens[idx]
        href = str(token.attrGet("href") or "")
        doc_match = _DOC_LINK_RE.match(href)
        if doc_match:  # repository-relative link to another knowledge document
            anchor = doc_match.group(2) or ""
            token.attrSet("href", f"/documents/{doc_match.group(1)}{anchor}")
        elif href.startswith(("http://", "https://")):
            token.attrSet("target", "_blank")
        return self.renderToken(tokens, idx, options, env)


def render_html(body: str, resolve: WikiResolver | None = None, *, structured_tables: bool = False) -> str:
    """Render Markdown to sanitized HTML. Raw HTML in the source is escaped, never executed.
    `resolve` turns WikiLinks into links to documents the reader can see; without it they stay text.
    `structured_tables` (STRUCTURED_TABLES_ENABLED): a ```skh-table block is shown as a table (or as an explicit
    error notice + the code when it is invalid); off, it is an ordinary code block."""
    md = _new_parser()
    md.renderer = _SafeRenderer(md)
    env: dict[str, Any] = {"wikilink_resolve": resolve, "structured_tables": structured_tables}
    rendered = md.render(body, env)
    return nh3.clean(
        rendered,
        tags=_ALLOWED_TAGS,
        attributes=_ALLOWED_ATTRIBUTES,
        url_schemes=_ALLOWED_URL_SCHEMES,
        allowed_classes=_ALLOWED_CLASSES,
        attribute_filter=_attribute_filter,
        link_rel="noopener noreferrer nofollow",
        strip_comments=True,
    )


def first_meaningful_paragraph(paragraphs: list[str], limit: int = 280) -> str:
    """Excerpt for lists: first paragraph that is not a DEMO banner."""
    for paragraph in paragraphs:
        if re.match(r"^\W*(DEMO ONLY|ДЕМО)", paragraph, flags=re.IGNORECASE):
            continue
        return truncate(paragraph, limit)
    return truncate(paragraphs[0], limit) if paragraphs else ""


def truncate(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0]
    return cut + "…"
