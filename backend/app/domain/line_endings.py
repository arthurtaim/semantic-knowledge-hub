"""The line endings and the byte-order mark of a file SKH proposes to change (DEF-M12-008).

SKH compares and shows text with normalized `\\n` line endings (the diff, the «no changes» check, the merged-text
check), but what a proposal commits to GitLab is the text itself: a CRLF document committed with `\\n` would change
EVERY line in the merge request while SKH shows one. `match_line_format` writes a proposed text in the layout of the
file it changes — the BOM is kept, a line that stays keeps its own ending, a changed or new line takes the ending of
the line it replaces or, for an inserted line, the file's prevailing one — so the GitLab diff is the diff SKH shows.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter

BOM = "﻿"
_LINE_END = re.compile(r"\r\n|\r|\n")


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def match_line_format(base: str, text: str) -> str:
    """`text` (any line endings) in the line-ending layout and with the BOM of `base`, the file it changes.

    A file with `\\n` only gets `\\n` only (the text normalized, as before); a file with ONE other style (CRLF, or a
    lone CR) gets that style on every line; a file with mixed endings keeps, line by line, the ending of every line
    the text keeps or replaces one for one (the same line matching as the shown diff). A BOM of `base` is put back
    when the text lost it; a BOM is never removed."""
    result = normalize_newlines(text)
    if base.startswith(BOM) and not result.startswith(BOM):
        result = BOM + result
    endings = _LINE_END.findall(base)
    styles = Counter(endings)
    if not styles or set(styles) == {"\n"}:
        return result
    if len(styles) == 1:
        return result.replace("\n", endings[0])
    prevailing = max(("\r\n", "\n", "\r"), key=lambda style: styles[style])  # ties: CRLF, then LF
    old_lines = normalize_newlines(base).split("\n")
    new_lines = result.split("\n")
    chosen = [prevailing] * (len(new_lines) - 1)  # the ending after new_lines[j]; the last line has none
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old_lines, new_lines).get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for offset in range(j2 - j1):
                old, new = i1 + offset, j1 + offset
                if old < len(endings) and new < len(chosen):
                    chosen[new] = endings[old]
    return "".join(line + ending for line, ending in zip(new_lines, chosen, strict=False)) + new_lines[-1]
