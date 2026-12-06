"""Structured tables `skh-table/1`: merged cells inside an ordinary Markdown document (docs/ADR_M12_STRUCTURED_TABLES.md).

A table with merged cells is a fenced code block whose info string is `skh-table` and whose content is ONE JSON object:

    ```skh-table
    {"schema":"skh-table/1","rows":2,"columns":2,"cells":[
    {"id":"m1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"A B","merged_from":[…]},
    …
    ]}
    ```

This module is the server's single definition of the format: a strict validator (`parse_table`), the canonical
serialization (`serialize`) and the pure merge / unmerge operations. Everything here is pure — no I/O, no HTML. The
validator is fail-fast: it reports the FIRST problem with a stable code and a message for people (Russian), so the
frontend model (frontend/src/lib/structuredTable.ts) can mirror it exactly; the shared vectors in
fixtures/m12_governance/tables/vectors.json pin both implementations to the same results.

Cell text is inline Markdown kept as DATA: it is never HTML, never executed, and it cannot contain line breaks or other
control characters. `merged_from` keeps the original cells of a merge (id, position, spans, text, header, align) so
that unmerge restores them instead of creating empty cells.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal, NoReturn

FENCE_LANGUAGE = "skh-table"
# The validation issue of a document whose ```skh-table block is invalid (app/domain/schema.py).
STRUCTURED_TABLE_INVALID = "structured_table_invalid"
SCHEMA = "skh-table/1"
MAX_SPAN = 20
MAX_ROWS = 200
MAX_COLUMNS = 20
MAX_GRID_CELLS = 2000  # rows × columns
MAX_TEXT_CHARS = 1000  # per cell, in Unicode code points
MAX_BLOCK_BYTES = 64 * 1024  # the JSON content of one block, UTF-8
# arrays / objects inside one another; a valid table needs 5 (table → cells → cell → merged_from → cell). Checked BEFORE
# the JSON is decoded: a deeply nested block must be one block's error, never a RecursionError that breaks the snapshot
MAX_NESTING = 8
# a value from the block shown in a message: at most this many code points (a cut one ends with «…»), DEF-M12-021
ECHO_CHARS = 40
MAX_MESSAGE_CHARS = 600  # a whole validator / operation message

Align = Literal["left", "center", "right"]
ALIGNS: tuple[Align, ...] = ("left", "center", "right")

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
_TOP_KEYS = ("schema", "rows", "columns", "cells")
_CELL_REQUIRED = ("id", "r", "c", "rowspan", "colspan", "text")
_CELL_OPTIONAL = ("header", "align", "merged_from")
_ORIGINAL_OPTIONAL = ("header", "align")


def _escape_surrogates(text: str) -> str:
    """A lone UTF-16 surrogate (a `\\ud800` escape in the block's JSON decodes to one) as the JSON escape `\\udXXX`:
    UTF-8 cannot encode it, so echoed raw it broke every JSON response, nh3 and SQLite (DEF-M12-002)."""
    return _SURROGATE_RE.sub(lambda m: f"\\u{ord(m.group(0)):04x}", text)


def _clip(text: str, limit: int) -> str:
    """At most `limit` code points; a cut text ends with «…» (DEF-M12-021)."""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _safe_message(message: str) -> str:
    """The last guard of every message of this module: no raw surrogate, bounded — whatever a caller echoed."""
    return _clip(_escape_surrogates(message), MAX_MESSAGE_CHARS)


class StructuredTableError(ValueError):
    """An invalid block: `code` is stable (shared with the frontend), `message` explains it in Russian. The message
    never carries a raw lone surrogate and never exceeds MAX_MESSAGE_CHARS (it reaches JSON, HTML and SQLite)."""

    def __init__(self, code: str, message: str) -> None:
        safe = _safe_message(message)
        super().__init__(safe)
        self.code = code
        self.message = safe


class TableOperationError(ValueError):
    """A merge / unmerge that cannot be done on this table (the editor disables the button and shows `message`)."""

    def __init__(self, code: str, message: str) -> None:
        safe = _safe_message(message)
        super().__init__(safe)
        self.code = code
        self.message = safe


@dataclass(frozen=True)
class TableCell:
    """One cell: its top-left position (0-based), spans, inline-Markdown text, header flag, alignment and — for a merged
    cell — the original cells it was merged from (one level; an original never has its own `merged_from`)."""

    id: str
    r: int
    c: int
    rowspan: int
    colspan: int
    text: str
    header: bool = False
    align: Align | None = None
    merged_from: tuple[TableCell, ...] = ()


@dataclass(frozen=True)
class StructuredTable:
    rows: int
    columns: int
    cells: tuple[TableCell, ...]  # in reading order: by row, then by column


def position(r: int, c: int) -> str:
    """A grid position for people: 1-based row and column."""
    return f"строка {r + 1}, столбец {c + 1}"


def _fail(code: str, message: str) -> NoReturn:
    raise StructuredTableError(code, message)


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"поле «{_key(key)}» повторяется в одном объекте")
        result[key] = value
    return result


def _no_float(text: str) -> NoReturn:
    raise ValueError(f"число {text[:20]} не целое — в блоке допустимы только целые числа")


def _no_constant(text: str) -> NoReturn:
    raise ValueError(f"значение {text} недопустимо в JSON")


def _is_int(value: Any, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _json_text(value: Any) -> str:
    """JSON of a decoded value as the frontend's `JSON.stringify` writes it: compact, non-ASCII as is, control
    characters and lone surrogates escaped (a value of a valid block never holds a lone surrogate — always an error)."""
    return _escape_surrogates(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def _shown(value: Any) -> str:
    """A value from the block, for a message: its JSON, escaped and cut to ECHO_CHARS code points."""
    return _clip(_json_text(value), ECHO_CHARS)


def _key(key: str) -> str:
    """A key from the block, for a message («…» around it): JSON-escaped without the quotes, cut to ECHO_CHARS."""
    return _clip(_json_text(key)[1:-1], ECHO_CHARS)


def _cell(
    raw: Any, where: str, rows: int, columns: int, *, parent: TableCell | None, error_code: str
) -> TableCell:
    """Validates one cell (or one original cell of a merged cell, when `parent` is given)."""
    if not isinstance(raw, dict):
        _fail(error_code, f"{where}: ожидается JSON-объект ячейки.")
    allowed = _CELL_REQUIRED + (_ORIGINAL_OPTIONAL if parent is not None else _CELL_OPTIONAL)
    for key in sorted(k for k in raw if k not in allowed):
        if parent is not None and key == "merged_from":
            _fail(
                "merged_from",
                f"{where}: вложенный merged_from недопустим — исходные ячейки хранятся одним уровнем.",
            )
        _fail("unknown_field", f"{where}: неизвестное поле «{_key(key)}».")
    for key in _CELL_REQUIRED:
        if key not in raw:
            _fail("missing_field", f"{where}: нет обязательного поля «{key}».")
    cell_id = raw["id"]
    if not isinstance(cell_id, str) or not _ID_RE.fullmatch(cell_id):
        _fail(
            "id",
            f"{where}: id — строка из латинских букв, цифр, «-» и «_» до 32 символов (сейчас {_shown(cell_id)}).",
        )
    name = f"ячейка «{cell_id}»" if parent is None else f"исходная ячейка «{cell_id}» в «{parent.id}»"
    r, c, rowspan, colspan = raw["r"], raw["c"], raw["rowspan"], raw["colspan"]
    if not _is_int(r, 0, rows - 1):
        _fail("position", f"{name}: r — номер строки от 0 до {rows - 1} (сейчас {_shown(r)}).")
    if not _is_int(c, 0, columns - 1):
        _fail("position", f"{name}: c — номер столбца от 0 до {columns - 1} (сейчас {_shown(c)}).")
    if not _is_int(rowspan, 1, MAX_SPAN):
        _fail("span", f"{name}: rowspan — целое число от 1 до {MAX_SPAN} (сейчас {_shown(rowspan)}).")
    if not _is_int(colspan, 1, MAX_SPAN):
        _fail("span", f"{name}: colspan — целое число от 1 до {MAX_SPAN} (сейчас {_shown(colspan)}).")
    if r + rowspan > rows or c + colspan > columns:
        _fail(
            "out_of_range",
            f"{name} ({position(r, c)}, rowspan {rowspan}, colspan {colspan}) выходит за границы таблицы "
            f"{rows} × {columns}.",
        )
    text = raw["text"]
    if not isinstance(text, str):
        _fail("text", f"{name}: text — строка.")
    if len(text) > MAX_TEXT_CHARS:
        _fail("text", f"{name}: текст длиннее {MAX_TEXT_CHARS} символов.")
    if _CONTROL_RE.search(text):
        _fail("text", f"{name}: в тексте ячейки недопустимы переводы строк и управляющие символы.")
    if _SURROGATE_RE.search(text):
        _fail("text", f"{name}: текст содержит недопустимый символ (одиночный суррогат UTF-16).")
    header = raw.get("header", False)
    if not isinstance(header, bool):
        _fail("header", f"{name}: header — true или false.")
    align = raw.get("align")
    if align is not None and align not in ALIGNS:
        _fail("align", f"{name}: align — left, center или right (сейчас {_shown(align)}).")
    cell = TableCell(cell_id, r, c, rowspan, colspan, text, header, align)
    if parent is not None:
        if (
            r < parent.r
            or c < parent.c
            or r + rowspan > parent.r + parent.rowspan
            or c + colspan > parent.c + parent.colspan
        ):
            _fail("merged_from", f"{name} ({position(r, c)}) лежит вне объединённой ячейки «{parent.id}».")
        return cell
    if "merged_from" not in raw:
        return cell
    originals_raw = raw["merged_from"]
    if not isinstance(originals_raw, list) or len(originals_raw) < 2:
        _fail("merged_from", f"{name}: merged_from — список из двух и более исходных ячеек.")
    originals = [
        _cell(
            item, f"исходная ячейка № {k} в «{cell_id}»", rows, columns, parent=cell, error_code="merged_from"
        )
        for k, item in enumerate(originals_raw, start=1)
    ]
    covered: set[tuple[int, int]] = set()
    for original in originals:
        for pos in _positions(original):
            if pos in covered:
                _fail(
                    "merged_from", f"{name}: исходные ячейки накладываются друг на друга ({position(*pos)})."
                )
            covered.add(pos)
    if len(covered) != rowspan * colspan:
        _fail(
            "merged_from",
            f"{name}: исходные ячейки должны покрывать объединённую ячейку целиком, без пропусков.",
        )
    return replace(cell, merged_from=tuple(sorted(originals, key=_reading_order)))


def _positions(cell: TableCell) -> Iterable[tuple[int, int]]:
    for r in range(cell.r, cell.r + cell.rowspan):
        for c in range(cell.c, cell.c + cell.colspan):
            yield (r, c)


def _reading_order(cell: TableCell) -> tuple[int, int]:
    return (cell.r, cell.c)


def _too_deep(source: str) -> bool:
    """Whether brackets outside JSON strings nest deeper than MAX_NESTING (the frontend mirrors this scan)."""
    depth = 0
    in_string = escaped = False
    for ch in source:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            if depth > MAX_NESTING:
                return True
        elif ch in "]}":
            depth -= 1
    return False


def parse_table(source: str) -> StructuredTable:
    """The validated table of a block's content, or `StructuredTableError` with the FIRST problem found."""
    if len(source.encode("utf-8", "surrogatepass")) > MAX_BLOCK_BYTES:
        _fail("too_large", f"блок больше {MAX_BLOCK_BYTES // 1024} КБ — разделите таблицу на несколько.")
    if _too_deep(source):
        _fail("json", f"блок вложен глубже {MAX_NESTING} уровней — это не таблица {SCHEMA}.")
    try:
        data = json.loads(
            source, object_pairs_hook=_no_duplicates, parse_float=_no_float, parse_constant=_no_constant
        )
    except RecursionError:  # unreachable after the scan above; kept so one block can never break a snapshot
        _fail("json", f"блок вложен глубже {MAX_NESTING} уровней — это не таблица {SCHEMA}.")
    except json.JSONDecodeError as exc:
        _fail("json", f"блок не является корректным JSON (строка {exc.lineno}, позиция {exc.colno}).")
    except ValueError as exc:
        _fail("json", f"блок не является корректным JSON: {exc}.")
    if not isinstance(data, dict):
        _fail("schema", "блок должен содержать один JSON-объект таблицы.")
    for key in sorted(k for k in data if k not in _TOP_KEYS):
        _fail("unknown_field", f"неизвестное поле «{_key(key)}» — допустимы schema, rows, columns, cells.")
    for key in _TOP_KEYS:
        if key not in data:
            _fail("missing_field", f"нет обязательного поля «{key}».")
    if data["schema"] != SCHEMA:
        _fail("schema", f"поле «schema» должно быть «{SCHEMA}» (сейчас {_shown(data['schema'])}).")
    rows, columns = data["rows"], data["columns"]
    if not _is_int(rows, 1, MAX_ROWS):
        _fail("size", f"поле «rows» — целое число от 1 до {MAX_ROWS} (сейчас {_shown(rows)}).")
    if not _is_int(columns, 1, MAX_COLUMNS):
        _fail("size", f"поле «columns» — целое число от 1 до {MAX_COLUMNS} (сейчас {_shown(columns)}).")
    if rows * columns > MAX_GRID_CELLS:
        _fail("size", f"таблица {rows} × {columns} больше допустимых {MAX_GRID_CELLS} позиций.")
    raw_cells = data["cells"]
    if not isinstance(raw_cells, list) or not raw_cells:
        _fail("cells", "поле «cells» — непустой список ячеек.")
    if len(raw_cells) > rows * columns:
        _fail("cells", f"ячеек ({len(raw_cells)}) больше, чем позиций в таблице ({rows * columns}).")
    seen: set[str] = set()
    grid: dict[tuple[int, int], str] = {}
    cells: list[TableCell] = []
    for index, raw in enumerate(raw_cells, start=1):
        cell = _cell(raw, f"ячейка № {index}", rows, columns, parent=None, error_code="cells")
        for cell_id in (cell.id, *(o.id for o in cell.merged_from)):
            if cell_id in seen:
                _fail(
                    "duplicate_id",
                    f"id «{cell_id}» встречается дважды — id ячеек в таблице должны быть разными.",
                )
            seen.add(cell_id)
        for pos in _positions(cell):
            if pos in grid:
                _fail("overlap", f"ячейки «{grid[pos]}» и «{cell.id}» перекрываются ({position(*pos)}).")
            grid[pos] = cell.id
        cells.append(cell)
    for r in range(rows):
        for c in range(columns):
            if (r, c) not in grid:
                _fail("hole", f"позиция ({position(r, c)}) не покрыта ни одной ячейкой.")
    return StructuredTable(rows, columns, tuple(sorted(cells, key=_reading_order)))


# --- canonical serialization ----------------------------------------------------------------------------------------
def _cell_object(cell: TableCell) -> dict[str, Any]:
    obj: dict[str, Any] = {
        "id": cell.id,
        "r": cell.r,
        "c": cell.c,
        "rowspan": cell.rowspan,
        "colspan": cell.colspan,
    }
    if cell.header:
        obj["header"] = True
    if cell.align is not None:
        obj["align"] = cell.align
    obj["text"] = cell.text
    if cell.merged_from:
        obj["merged_from"] = [_cell_object(o) for o in cell.merged_from]
    return obj


def serialize(table: StructuredTable) -> str:
    """The canonical JSON of a table: one cell per line (reviewable diffs), cells and originals in reading order,
    keys in the fixed order id, r, c, rowspan, colspan, header, align, text, merged_from — `header` only when true,
    `align` only when set, `merged_from` only when non-empty; compact separators; non-ASCII characters as they are."""
    cells = ",\n".join(
        json.dumps(_cell_object(cell), ensure_ascii=False, separators=(",", ":")) for cell in table.cells
    )
    return f'{{"schema":"{SCHEMA}","rows":{table.rows},"columns":{table.columns},"cells":[\n{cells}\n]}}'


def fence_block(table: StructuredTable) -> str:
    """The whole Markdown block of a table (without a trailing line break)."""
    return f"```{FENCE_LANGUAGE}\n{serialize(table)}\n```"


def is_structured_info(info: str) -> bool:
    """True for the info string of a structured-table fence: its first word is exactly `skh-table`."""
    words = info.split()
    return bool(words) and words[0] == FENCE_LANGUAGE


# --- operations -----------------------------------------------------------------------------------------------------
def cell_by_id(table: StructuredTable, cell_id: str) -> TableCell | None:
    return next((cell for cell in table.cells if cell.id == cell_id), None)


def join_texts(texts: Iterable[str]) -> str:
    """The text of a merged cell: the non-empty texts of the merged cells in reading order, separated by one space."""
    return " ".join(text.strip() for text in texts if text.strip())


def merged_text_edited(cell: TableCell) -> bool:
    """True when a merged cell's text is no longer the join of its originals (it was edited after the merge): unmerge
    then restores the ORIGINAL texts, unless the person explicitly keeps the new text (`keep_text`)."""
    return bool(cell.merged_from) and cell.text != join_texts(o.text for o in cell.merged_from)


def _all_ids(table: StructuredTable) -> set[str]:
    return {i for cell in table.cells for i in (cell.id, *(o.id for o in cell.merged_from))}


def _fresh_id(prefix: str, used: set[str]) -> str:
    n = 1
    while f"{prefix}{n}" in used:
        n += 1
    return f"{prefix}{n}"


def _unknown(cell_id: str) -> NoReturn:
    raise TableOperationError("unknown_cell", f"ячейки «{cell_id}» нет в таблице.")


def with_text(table: StructuredTable, cell_id: str, text: str) -> StructuredTable:
    """The table with one cell's text replaced."""
    if cell_by_id(table, cell_id) is None:
        _unknown(cell_id)
    return replace(
        table, cells=tuple(replace(cell, text=text) if cell.id == cell_id else cell for cell in table.cells)
    )


def merge(table: StructuredTable, cell_ids: Sequence[str]) -> StructuredTable:
    """Merges cells that exactly tile a rectangle into one cell. No text is lost: the merged text is the join of the
    current texts (reading order) and `merged_from` keeps every original cell — the originals of an already merged
    cell are carried over (one level), so unmerge always restores the leaf cells."""
    selected: list[TableCell] = []
    for cell_id in dict.fromkeys(cell_ids):
        cell = cell_by_id(table, cell_id)
        if cell is None:
            _unknown(cell_id)
        selected.append(cell)
    if len(selected) < 2:
        raise TableOperationError("need_two", "выделите две или более соседние ячейки.")
    top = min(c.r for c in selected)
    left = min(c.c for c in selected)
    bottom = max(c.r + c.rowspan for c in selected)
    right = max(c.c + c.colspan for c in selected)
    if sum(c.rowspan * c.colspan for c in selected) != (bottom - top) * (right - left):
        raise TableOperationError(
            "not_rectangular",
            "выделенные ячейки не образуют прямоугольник — объединяются только соседние ячейки.",
        )
    if bottom - top > MAX_SPAN or right - left > MAX_SPAN:
        raise TableOperationError(
            "span_limit",
            f"объединённая ячейка может занимать не больше {MAX_SPAN} строк и {MAX_SPAN} столбцов.",
        )
    if len({c.header for c in selected}) > 1:
        raise TableOperationError("mixed_header", "нельзя объединить ячейки заголовка с обычными ячейками.")
    ordered = sorted(selected, key=_reading_order)
    originals = sorted(
        (o for cell in ordered for o in (cell.merged_from or (replace(cell, merged_from=()),))),
        key=_reading_order,
    )
    merged = TableCell(
        id=_fresh_id("m", _all_ids(table)),
        r=top,
        c=left,
        rowspan=bottom - top,
        colspan=right - left,
        text=join_texts(c.text for c in ordered),
        header=ordered[0].header,
        align=ordered[0].align,
        merged_from=tuple(originals),
    )
    chosen = {c.id for c in selected}
    rest = [cell for cell in table.cells if cell.id not in chosen]
    result = replace(table, cells=tuple(sorted((*rest, merged), key=_reading_order)))
    try:  # the kept originals add text: a merge never produces a block the validator refuses (as in the editor)
        parse_table(serialize(result))
    except StructuredTableError as exc:
        raise TableOperationError(exc.code, exc.message) from None
    return result


def unmerge(table: StructuredTable, cell_id: str, *, keep_text: bool = False) -> StructuredTable:
    """Splits a merged cell. With `merged_from`, the original cells come back exactly (ids, positions, spans, texts,
    header, align); `keep_text` instead puts the merged cell's CURRENT text into the first original and leaves the
    others empty — the person's explicit choice when the text was edited after the merge. Without `merged_from` (a
    span written by hand), the cell becomes 1 × 1 cells: the first keeps its id and text, the new ones are empty."""
    cell = cell_by_id(table, cell_id)
    if cell is None:
        _unknown(cell_id)
    if cell.rowspan == 1 and cell.colspan == 1:
        raise TableOperationError("not_merged", "ячейка не объединена — разъединять нечего.")
    restored: list[TableCell]
    if cell.merged_from:
        restored = list(cell.merged_from)
        if keep_text:
            restored = [replace(restored[0], text=cell.text), *(replace(o, text="") for o in restored[1:])]
    else:
        used = _all_ids(table)
        restored = []
        for r, c in _positions(cell):
            if (r, c) == (cell.r, cell.c):
                restored.append(replace(cell, rowspan=1, colspan=1))
                continue
            new_id = _fresh_id("c", used)
            used.add(new_id)
            restored.append(TableCell(new_id, r, c, 1, 1, "", cell.header, cell.align))
    rest = [other for other in table.cells if other.id != cell_id]
    return replace(table, cells=tuple(sorted((*rest, *restored), key=_reading_order)))
