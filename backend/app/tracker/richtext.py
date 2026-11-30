"""Text conversions between SKH Markdown and remote text formats, with explicit loss detection (M11, T09).

A conversion either preserves the meaning of the supported subset or returns None («needs a person's decision»):
formatting, attachments, tables, links or unknown markup are never dropped silently.

`rich_text_subset_v1` — paragraphs, line breaks, bold, italic, inline code, bullet and numbered lists (an HTML
subset). `plain_text` — text without Markdown markup."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import ClassVar

# Markdown constructs outside the supported subset: headings, tables, fences, quotes, images, links, raw HTML, rules.
_UNSUPPORTED = re.compile(
    r"(^\s{0,3}#)|(^\s*\|)|(^\s*```)|(^\s*~~~)|(^\s*>)|(!\[)|(\[[^\]]*\]\()|((?<!\\)<[A-Za-z/!])|(^\s*(-{3,}|\*{3,}|_{3,})\s*$)",
    re.MULTILINE,
)
# Any Markdown markup at all (for a plain-text target).
_MARKUP = re.compile(r"(\*\*|__|`|^\s*[-*+]\s|^\s*\d+\.\s|(?<![\w*])[*_](?=\S))", re.MULTILINE)
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_ORDERED = re.compile(r"^\s*\d+\.\s+(.*)$")


_ESCAPED = re.compile(r"\\([\\*_`<>])")  # a Markdown backslash escape of a literal character
_SPECIAL = re.compile(r"([\\*_`<>])")


def _inline(text: str) -> str:
    kept: list[str] = []

    def keep(match: re.Match[str]) -> str:
        kept.append(match.group(1))
        return f"\x00{len(kept) - 1}\x00"

    text = _ESCAPED.sub(
        keep, text
    )  # literal characters are restored AFTER formatting, never parsed as markup
    out = html.escape(text, quote=False)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", out)
    out = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"<em>\1</em>", out)
    return re.sub("\x00(\\d+)\x00", lambda m: html.escape(kept[int(m.group(1))], quote=False), out)


def markdown_to_html(markdown: str) -> str | None:
    if not markdown.strip():
        return ""
    if _UNSUPPORTED.search(markdown):
        return None
    parts: list[str] = []
    for block in re.split(r"\n\s*\n", markdown.strip()):
        lines = block.split("\n")
        bullets = [_BULLET.match(line) for line in lines]
        ordered = [_ORDERED.match(line) for line in lines]
        if all(bullets):
            parts.append("<ul>" + "".join(f"<li>{_inline(m.group(1))}</li>" for m in bullets if m) + "</ul>")
        elif all(ordered):
            parts.append("<ol>" + "".join(f"<li>{_inline(m.group(1))}</li>" for m in ordered if m) + "</ol>")
        elif any(bullets) or any(ordered):
            return None  # a list mixed with text in one block: no faithful subset form
        else:
            parts.append("<p>" + "<br>".join(_inline(line) for line in lines) + "</p>")
    return "".join(parts)


class _ToMarkdown(HTMLParser):
    _INLINE: ClassVar[dict[str, str]] = {"strong": "**", "b": "**", "em": "*", "i": "*", "code": "`"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self.current: list[str] = []
        self.list_kind: str | None = None
        self.counter = 0
        self.lost = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if attrs:
            self.lost = True  # styles, classes, hrefs: not representable
        if tag in self._INLINE:
            self.current.append(self._INLINE[tag])
        elif tag == "br":
            self.current.append("\n")
        elif tag == "p":
            self._flush()
        elif tag in ("ul", "ol"):
            self._flush()
            self.list_kind, self.counter = tag, 0
        elif tag == "li" and self.list_kind:
            self.counter += 1
            self.current.append("- " if self.list_kind == "ul" else f"{self.counter}. ")
        else:
            self.lost = True

    def handle_endtag(self, tag: str) -> None:
        if tag in self._INLINE:
            self.current.append(self._INLINE[tag])
        elif tag == "p":
            self._flush()
        elif tag == "li":
            self.current.append("\n")
        elif tag in ("ul", "ol"):
            self._flush(strip_newline=True)
            self.list_kind = None
        elif tag != "br":
            self.lost = True

    def handle_data(self, data: str) -> None:
        # remote TEXT that looks like Markdown stays text: escaped, so it is never re-read as formatting or HTML
        self.current.append(_SPECIAL.sub(r"\\\1", data))

    def _flush(self, strip_newline: bool = False) -> None:
        text = "".join(self.current)
        if strip_newline:
            text = text.rstrip("\n")
        if text.strip():
            self.blocks.append(text)
        self.current = []


def html_to_markdown(value: str) -> str | None:
    parser = _ToMarkdown()
    parser.feed(value)
    parser.close()
    parser._flush()
    if parser.lost:
        return None
    return "\n\n".join(parser.blocks)


def markdown_to_plain(markdown: str) -> str | None:
    if _UNSUPPORTED.search(markdown) or _MARKUP.search(markdown):
        return None
    return markdown
