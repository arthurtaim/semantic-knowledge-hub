/**
 * Structured tables `skh-table/1` — merged cells in an ordinary Markdown document (docs/ADR_M12_STRUCTURED_TABLES.md).
 * Pure functions, no DOM. This is the frontend mirror of backend/app/domain/structured_table.py: the same fail-fast
 * validator (same codes), the same canonical serialization and the same merge / unmerge; the shared vectors in
 * fixtures/m12_governance/tables/vectors.json pin both to identical results. The server stays the authority: it
 * validates every saved draft again.
 *
 * A block is a fenced code block whose info string starts with the word `skh-table` and whose content is ONE JSON
 * object. Cell text is inline Markdown kept as data (never HTML, one line, no control characters). `merged_from` keeps
 * the original cells of a merge so that «Разъединить» restores them instead of creating empty cells.
 */

import type { MarkdownTable } from "./markdownTable";

export const FENCE_LANGUAGE = "skh-table";
export const SCHEMA = "skh-table/1";
export const MAX_SPAN = 20;
export const MAX_ROWS = 200;
export const MAX_COLUMNS = 20;
export const MAX_GRID_CELLS = 2000;
export const MAX_TEXT_CHARS = 1000;
export const MAX_BLOCK_BYTES = 64 * 1024;
/** Arrays / objects inside one another (a valid table needs 5); checked before parsing, as the server does. */
export const MAX_NESTING = 8;
/** A value from the block shown in a message: at most this many code points (a cut one ends with «…»). */
export const ECHO_CHARS = 40;
/** A whole validator message. */
export const MAX_MESSAGE_CHARS = 600;

export type CellAlign = "left" | "center" | "right";
const ALIGNS: readonly CellAlign[] = ["left", "center", "right"];

export interface TableCell {
  id: string;
  /** Top-left position, 0-based. */
  r: number;
  c: number;
  rowspan: number;
  colspan: number;
  /** Inline Markdown as data. */
  text: string;
  header: boolean;
  align: CellAlign | null;
  /** The original cells of a merged cell (one level; an original has none). */
  mergedFrom: TableCell[];
}

export interface StructuredTable {
  rows: number;
  columns: number;
  /** In reading order: by row, then by column. */
  cells: TableCell[];
}

export type ParseResult = { ok: true; table: StructuredTable } | { ok: false; code: string; message: string };
export type OperationResult = { ok: true; table: StructuredTable } | { ok: false; code: string; message: string };

const LONE_SURROGATE_RE = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g;

/** At most `limit` code points; a cut text ends with «…» (as the server's `_clip`). */
function clip(text: string, limit: number): string {
  const points = Array.from(text);
  return points.length <= limit ? text : points.slice(0, limit - 1).join("") + "…";
}

/** The server's last guard of a message: a lone surrogate as the escape `\udXXX`, the length bounded. */
function safeMessage(message: string): string {
  return clip(
    message.replace(LONE_SURROGATE_RE, (ch) => `\\u${ch.charCodeAt(0).toString(16).padStart(4, "0")}`),
    MAX_MESSAGE_CHARS,
  );
}

class Problem extends Error {
  constructor(
    readonly code: string,
    message: string,
  ) {
    super(safeMessage(message));
  }
}

function fail(code: string, message: string): never {
  throw new Problem(code, message);
}

/** A grid position for people: 1-based row and column. */
export function position(r: number, c: number): string {
  return `строка ${r + 1}, столбец ${c + 1}`;
}

const ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$/;
// Line breaks and other C0 control characters (and DEL) are not allowed in a cell — the server refuses them too.
// eslint-disable-next-line no-control-regex
const CONTROL_RE = /[\u0000-\u001f\u007f]/;
const CONTROL_ALL_RE = new RegExp(CONTROL_RE.source, "g");
/** Anything WikiLink-like in a cell: a conversion would turn a working link into plain text (refused, conservatively). */
const WIKILINK_RE = /\[\[[^\]\n]+\]\]/;
const SURROGATE_RE = /\p{Cs}/u;
const TOP_KEYS = ["schema", "rows", "columns", "cells"];
const CELL_REQUIRED = ["id", "r", "c", "rowspan", "colspan", "text"];
const CELL_OPTIONAL = ["header", "align", "merged_from"];
const ORIGINAL_OPTIONAL = ["header", "align"];
const NUMBER_RE = /-?(?:0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?/y;

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isInt(value: unknown, low: number, high: number): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= low && value <= high;
}

/** A value from the block, for a message: its JSON (a lone surrogate escaped), cut to ECHO_CHARS code points. */
function shown(value: unknown): string {
  return clip(JSON.stringify(value) ?? String(value), ECHO_CHARS);
}

/** A key from the block, for a message («…» around it): JSON-escaped without the quotes, cut to ECHO_CHARS. */
function shownKey(key: string): string {
  return clip(JSON.stringify(key).slice(1, -1), ECHO_CHARS);
}

/**
 * What `JSON.parse` lets through but the server's strict parser refuses, in an already valid JSON text: a key that
 * repeats within one object, a number with a fraction or an exponent.
 */
function strictJsonProblem(text: string): string | null {
  const objects: (Set<string> | null)[] = [];
  let i = 0;
  while (i < text.length) {
    const ch = text[i] as string;
    if (ch === '"') {
      let j = i + 1;
      while (j < text.length && text[j] !== '"') j += text[j] === "\\" ? 2 : 1;
      const raw = text.slice(i, j + 1);
      i = j + 1;
      let k = i;
      while (k < text.length && " \t\n\r".includes(text[k] as string)) k += 1;
      const top = objects[objects.length - 1];
      if (text[k] === ":" && top) {
        const key = JSON.parse(raw) as string;
        if (top.has(key)) return `поле «${shownKey(key)}» повторяется в одном объекте`;
        top.add(key);
      }
      continue;
    }
    if (ch === "{") objects.push(new Set());
    else if (ch === "[") objects.push(null);
    else if (ch === "}" || ch === "]") objects.pop();
    else if (ch === "-" || (ch >= "0" && ch <= "9")) {
      NUMBER_RE.lastIndex = i;
      const match = NUMBER_RE.exec(text);
      if (match) {
        if (match[1] || match[2]) return `число ${match[0].slice(0, 20)} не целое — в блоке допустимы только целые числа`;
        i += match[0].length;
        continue;
      }
    }
    i += 1;
  }
  return null;
}

function positions(cell: TableCell): [number, number][] {
  const result: [number, number][] = [];
  for (let r = cell.r; r < cell.r + cell.rowspan; r += 1) {
    for (let c = cell.c; c < cell.c + cell.colspan; c += 1) result.push([r, c]);
  }
  return result;
}

function byReadingOrder(a: TableCell, b: TableCell): number {
  return a.r - b.r || a.c - b.c;
}

function readCell(raw: unknown, where: string, rows: number, columns: number, parent: TableCell | null, errorCode: string): TableCell {
  if (!isObject(raw)) fail(errorCode, `${where}: ожидается JSON-объект ячейки.`);
  const allowed = [...CELL_REQUIRED, ...(parent ? ORIGINAL_OPTIONAL : CELL_OPTIONAL)];
  for (const key of Object.keys(raw).filter((k) => !allowed.includes(k)).sort()) {
    if (parent && key === "merged_from") {
      fail("merged_from", `${where}: вложенный merged_from недопустим — исходные ячейки хранятся одним уровнем.`);
    }
    fail("unknown_field", `${where}: неизвестное поле «${shownKey(key)}».`);
  }
  for (const key of CELL_REQUIRED) {
    if (!(key in raw)) fail("missing_field", `${where}: нет обязательного поля «${key}».`);
  }
  const id = raw.id;
  if (typeof id !== "string" || !ID_RE.test(id)) {
    fail("id", `${where}: id — строка из латинских букв, цифр, «-» и «_» до 32 символов (сейчас ${shown(id)}).`);
  }
  const name = parent ? `исходная ячейка «${id}» в «${parent.id}»` : `ячейка «${id}»`;
  const { r, c, rowspan, colspan } = raw;
  if (!isInt(r, 0, rows - 1)) fail("position", `${name}: r — номер строки от 0 до ${rows - 1} (сейчас ${shown(r)}).`);
  if (!isInt(c, 0, columns - 1)) fail("position", `${name}: c — номер столбца от 0 до ${columns - 1} (сейчас ${shown(c)}).`);
  if (!isInt(rowspan, 1, MAX_SPAN)) fail("span", `${name}: rowspan — целое число от 1 до ${MAX_SPAN} (сейчас ${shown(rowspan)}).`);
  if (!isInt(colspan, 1, MAX_SPAN)) fail("span", `${name}: colspan — целое число от 1 до ${MAX_SPAN} (сейчас ${shown(colspan)}).`);
  if (r + rowspan > rows || c + colspan > columns) {
    fail(
      "out_of_range",
      `${name} (${position(r, c)}, rowspan ${rowspan}, colspan ${colspan}) выходит за границы таблицы ${rows} × ${columns}.`,
    );
  }
  const text = raw.text;
  if (typeof text !== "string") fail("text", `${name}: text — строка.`);
  if ([...text].length > MAX_TEXT_CHARS) fail("text", `${name}: текст длиннее ${MAX_TEXT_CHARS} символов.`);
  if (CONTROL_RE.test(text)) fail("text", `${name}: в тексте ячейки недопустимы переводы строк и управляющие символы.`);
  if (SURROGATE_RE.test(text)) fail("text", `${name}: текст содержит недопустимый символ (одиночный суррогат UTF-16).`);
  const header = "header" in raw ? raw.header : false;
  if (typeof header !== "boolean") fail("header", `${name}: header — true или false.`);
  const align = raw.align ?? null;
  if (align !== null && !ALIGNS.includes(align as CellAlign)) {
    fail("align", `${name}: align — left, center или right (сейчас ${shown(align)}).`);
  }
  const cell: TableCell = { id, r, c, rowspan, colspan, text, header, align: align as CellAlign | null, mergedFrom: [] };
  if (parent) {
    if (r < parent.r || c < parent.c || r + rowspan > parent.r + parent.rowspan || c + colspan > parent.c + parent.colspan) {
      fail("merged_from", `${name} (${position(r, c)}) лежит вне объединённой ячейки «${parent.id}».`);
    }
    return cell;
  }
  if (!("merged_from" in raw)) return cell;
  const originalsRaw = raw.merged_from;
  if (!Array.isArray(originalsRaw) || originalsRaw.length < 2) {
    fail("merged_from", `${name}: merged_from — список из двух и более исходных ячеек.`);
  }
  const originals = originalsRaw.map((item: unknown, k) =>
    readCell(item, `исходная ячейка № ${k + 1} в «${id}»`, rows, columns, cell, "merged_from"),
  );
  const covered = new Set<string>();
  for (const original of originals) {
    for (const [pr, pc] of positions(original)) {
      const key = `${pr}:${pc}`;
      if (covered.has(key)) fail("merged_from", `${name}: исходные ячейки накладываются друг на друга (${position(pr, pc)}).`);
      covered.add(key);
    }
  }
  if (covered.size !== rowspan * colspan) {
    fail("merged_from", `${name}: исходные ячейки должны покрывать объединённую ячейку целиком, без пропусков.`);
  }
  return { ...cell, mergedFrom: [...originals].sort(byReadingOrder) };
}

/** Whether brackets outside JSON strings nest deeper than MAX_NESTING — the same scan as the server's. */
function tooDeep(source: string): boolean {
  let depth = 0;
  let inString = false;
  let escaped = false;
  for (const ch of source) {
    if (inString) {
      if (escaped) escaped = false;
      else if (ch === "\\") escaped = true;
      else if (ch === '"') inString = false;
    } else if (ch === '"') inString = true;
    else if (ch === "[" || ch === "{") {
      depth += 1;
      if (depth > MAX_NESTING) return true;
    } else if (ch === "]" || ch === "}") depth -= 1;
  }
  return false;
}

function parseOrThrow(source: string): StructuredTable {
  if (new TextEncoder().encode(source).length > MAX_BLOCK_BYTES) {
    fail("too_large", `блок больше ${MAX_BLOCK_BYTES / 1024} КБ — разделите таблицу на несколько.`);
  }
  if (tooDeep(source)) fail("json", `блок вложен глубже ${MAX_NESTING} уровней — это не таблица ${SCHEMA}.`);
  let data: unknown;
  try {
    data = JSON.parse(source);
  } catch {
    fail("json", "блок не является корректным JSON.");
  }
  const strict = strictJsonProblem(source);
  if (strict) fail("json", `блок не является корректным JSON: ${strict}.`);
  if (!isObject(data)) fail("schema", "блок должен содержать один JSON-объект таблицы.");
  for (const key of Object.keys(data).filter((k) => !TOP_KEYS.includes(k)).sort()) {
    fail("unknown_field", `неизвестное поле «${shownKey(key)}» — допустимы schema, rows, columns, cells.`);
  }
  for (const key of TOP_KEYS) {
    if (!(key in data)) fail("missing_field", `нет обязательного поля «${key}».`);
  }
  if (data.schema !== SCHEMA) fail("schema", `поле «schema» должно быть «${SCHEMA}» (сейчас ${shown(data.schema)}).`);
  const { rows, columns } = data;
  if (!isInt(rows, 1, MAX_ROWS)) fail("size", `поле «rows» — целое число от 1 до ${MAX_ROWS} (сейчас ${shown(rows)}).`);
  if (!isInt(columns, 1, MAX_COLUMNS)) fail("size", `поле «columns» — целое число от 1 до ${MAX_COLUMNS} (сейчас ${shown(columns)}).`);
  if (rows * columns > MAX_GRID_CELLS) fail("size", `таблица ${rows} × ${columns} больше допустимых ${MAX_GRID_CELLS} позиций.`);
  const rawCells = data.cells;
  if (!Array.isArray(rawCells) || rawCells.length === 0) fail("cells", "поле «cells» — непустой список ячеек.");
  if (rawCells.length > rows * columns) {
    fail("cells", `ячеек (${rawCells.length}) больше, чем позиций в таблице (${rows * columns}).`);
  }
  const seen = new Set<string>();
  const grid = new Map<string, string>();
  const cells: TableCell[] = [];
  rawCells.forEach((raw: unknown, index) => {
    const cell = readCell(raw, `ячейка № ${index + 1}`, rows, columns, null, "cells");
    for (const id of [cell.id, ...cell.mergedFrom.map((o) => o.id)]) {
      if (seen.has(id)) fail("duplicate_id", `id «${id}» встречается дважды — id ячеек в таблице должны быть разными.`);
      seen.add(id);
    }
    for (const [r, c] of positions(cell)) {
      const owner = grid.get(`${r}:${c}`);
      if (owner !== undefined) fail("overlap", `ячейки «${owner}» и «${cell.id}» перекрываются (${position(r, c)}).`);
      grid.set(`${r}:${c}`, cell.id);
    }
    cells.push(cell);
  });
  for (let r = 0; r < rows; r += 1) {
    for (let c = 0; c < columns; c += 1) {
      if (!grid.has(`${r}:${c}`)) fail("hole", `позиция (${position(r, c)}) не покрыта ни одной ячейкой.`);
    }
  }
  return { rows, columns, cells: cells.sort(byReadingOrder) };
}

/** The validated table of a block's content, or the FIRST problem (stable code + message for people). */
export function parseStructuredTable(source: string): ParseResult {
  try {
    return { ok: true, table: parseOrThrow(source) };
  } catch (error) {
    if (error instanceof Problem) return { ok: false, code: error.code, message: error.message };
    throw error;
  }
}

// --- canonical serialization ---------------------------------------------------------------------------------------

function cellObject(cell: TableCell): Record<string, unknown> {
  const obj: Record<string, unknown> = { id: cell.id, r: cell.r, c: cell.c, rowspan: cell.rowspan, colspan: cell.colspan };
  if (cell.header) obj.header = true;
  if (cell.align) obj.align = cell.align;
  obj.text = cell.text;
  if (cell.mergedFrom.length > 0) obj.merged_from = cell.mergedFrom.map(cellObject);
  return obj;
}

/**
 * The canonical JSON: one cell per line (reviewable diffs), cells and originals in reading order, keys in the order
 * id, r, c, rowspan, colspan, header, align, text, merged_from (`header` only when true, `align` only when set,
 * `merged_from` only when non-empty), compact separators, non-ASCII characters as they are.
 */
export function serializeStructuredTable(table: StructuredTable): string {
  const cells = table.cells.map((cell) => JSON.stringify(cellObject(cell))).join(",\n");
  return `{"schema":"${SCHEMA}","rows":${table.rows},"columns":${table.columns},"cells":[\n${cells}\n]}`;
}

/** A new block (without a trailing line break). */
export function structuredBlock(table: StructuredTable): string {
  return `\`\`\`${FENCE_LANGUAGE}\n${serializeStructuredTable(table)}\n\`\`\``;
}

/**
 * Why this table could not be written as a valid block (the server's own rules: 64 KB, 1000 characters per cell, …) —
 * or null. Every editor operation and «Вставить / Обновить таблицу» check it first: the editor never writes a block
 * the validator would refuse.
 */
export function blockProblem(table: StructuredTable): string | null {
  const result = parseStructuredTable(serializeStructuredTable(table));
  return result.ok ? null : result.message;
}

function checked(table: StructuredTable): OperationResult {
  const result = parseStructuredTable(serializeStructuredTable(table));
  return result.ok ? { ok: true, table } : { ok: false, code: result.code, message: result.message };
}

// --- operations ------------------------------------------------------------------------------------------------------

/** The text of a merged cell: the non-empty texts of the merged cells in reading order, separated by one space. */
export function joinTexts(texts: string[]): string {
  return texts
    .map((text) => text.trim())
    .filter((text) => text.length > 0)
    .join(" ");
}

/** True when a merged cell's text is no longer the join of its originals (edited after the merge). */
export function mergedTextEdited(cell: TableCell): boolean {
  return cell.mergedFrom.length > 0 && cell.text !== joinTexts(cell.mergedFrom.map((o) => o.text));
}

function allIds(table: StructuredTable): Set<string> {
  return new Set(table.cells.flatMap((cell) => [cell.id, ...cell.mergedFrom.map((o) => o.id)]));
}

function freshId(prefix: string, used: Set<string>): string {
  let n = 1;
  while (used.has(`${prefix}${n}`)) n += 1;
  return `${prefix}${n}`;
}

export function cellById(table: StructuredTable, id: string): TableCell | undefined {
  return table.cells.find((cell) => cell.id === id);
}

/** The cell that covers grid position (r, c). */
export function ownerAt(table: StructuredTable, r: number, c: number): TableCell | undefined {
  return table.cells.find((cell) => r >= cell.r && r < cell.r + cell.rowspan && c >= cell.c && c < cell.c + cell.colspan);
}

/** The table with one cell's text replaced (line breaks and control characters become spaces, as in the GFM editor). */
export function setCellText(table: StructuredTable, id: string, text: string): StructuredTable {
  const clean = text.replace(CONTROL_ALL_RE, " ");
  return { ...table, cells: table.cells.map((cell) => (cell.id === id ? { ...cell, text: clean } : cell)) };
}

/**
 * Merges cells that exactly tile a rectangle into one. No text is lost: the merged text is the join of the current
 * texts (reading order), `merged_from` keeps every original — those of an already merged cell are carried over (one
 * level), so «Разъединить» always restores the leaf cells.
 */
export function mergeCells(table: StructuredTable, ids: string[]): OperationResult {
  const selected: TableCell[] = [];
  for (const id of [...new Set(ids)]) {
    const cell = cellById(table, id);
    if (!cell) return { ok: false, code: "unknown_cell", message: `ячейки «${id}» нет в таблице.` };
    selected.push(cell);
  }
  if (selected.length < 2) return { ok: false, code: "need_two", message: "выделите две или более соседние ячейки." };
  const top = Math.min(...selected.map((c) => c.r));
  const left = Math.min(...selected.map((c) => c.c));
  const bottom = Math.max(...selected.map((c) => c.r + c.rowspan));
  const right = Math.max(...selected.map((c) => c.c + c.colspan));
  const area = selected.reduce((sum, c) => sum + c.rowspan * c.colspan, 0);
  if (area !== (bottom - top) * (right - left)) {
    return {
      ok: false,
      code: "not_rectangular",
      message: "выделенные ячейки не образуют прямоугольник — объединяются только соседние ячейки.",
    };
  }
  if (bottom - top > MAX_SPAN || right - left > MAX_SPAN) {
    return {
      ok: false,
      code: "span_limit",
      message: `объединённая ячейка может занимать не больше ${MAX_SPAN} строк и ${MAX_SPAN} столбцов.`,
    };
  }
  if (new Set(selected.map((c) => c.header)).size > 1) {
    return { ok: false, code: "mixed_header", message: "нельзя объединить ячейки заголовка с обычными ячейками." };
  }
  const ordered = [...selected].sort(byReadingOrder);
  const first = ordered[0] as TableCell;
  const originals = ordered
    .flatMap((cell) => (cell.mergedFrom.length > 0 ? cell.mergedFrom : [{ ...cell, mergedFrom: [] }]))
    .sort(byReadingOrder);
  const merged: TableCell = {
    id: freshId("m", allIds(table)),
    r: top,
    c: left,
    rowspan: bottom - top,
    colspan: right - left,
    text: joinTexts(ordered.map((c) => c.text)),
    header: first.header,
    align: first.align,
    mergedFrom: originals,
  };
  const chosen = new Set(selected.map((c) => c.id));
  return checked({ ...table, cells: [...table.cells.filter((c) => !chosen.has(c.id)), merged].sort(byReadingOrder) });
}

/**
 * Splits a merged cell. With `merged_from` the originals come back exactly; `keepText` instead puts the merged cell's
 * CURRENT text into the first original and leaves the others empty (the person's explicit choice when the text was
 * edited after the merge). Without `merged_from` (a span written by hand) the first 1 × 1 cell keeps the id and the
 * text, the new ones are empty.
 */
export function unmergeCell(table: StructuredTable, id: string, keepText = false): OperationResult {
  const cell = cellById(table, id);
  if (!cell) return { ok: false, code: "unknown_cell", message: `ячейки «${id}» нет в таблице.` };
  if (cell.rowspan === 1 && cell.colspan === 1) {
    return { ok: false, code: "not_merged", message: "ячейка не объединена — разъединять нечего." };
  }
  let restored: TableCell[];
  if (cell.mergedFrom.length > 0) {
    restored = cell.mergedFrom.map((o) => ({ ...o, mergedFrom: [] }));
    if (keepText) restored = restored.map((o, i) => ({ ...o, text: i === 0 ? cell.text : "" }));
  } else {
    const used = allIds(table);
    restored = positions(cell).map(([r, c]) => {
      if (r === cell.r && c === cell.c) return { ...cell, rowspan: 1, colspan: 1 };
      const fresh = freshId("c", used);
      used.add(fresh);
      return { id: fresh, r, c, rowspan: 1, colspan: 1, text: "", header: cell.header, align: cell.align, mergedFrom: [] };
    });
  }
  return { ok: true, table: { ...table, cells: [...table.cells.filter((c) => c.id !== id), ...restored].sort(byReadingOrder) } };
}

function emptyCell(id: string, r: number, c: number): TableCell {
  return { id, r, c, rowspan: 1, colspan: 1, text: "", header: false, align: null, mergedFrom: [] };
}

/** A row of empty cells at the bottom. */
export function appendRow(table: StructuredTable): OperationResult {
  if (table.rows + 1 > MAX_ROWS || (table.rows + 1) * table.columns > MAX_GRID_CELLS) {
    return { ok: false, code: "size", message: `в таблице может быть не больше ${MAX_ROWS} строк и ${MAX_GRID_CELLS} позиций.` };
  }
  const used = allIds(table);
  const added = Array.from({ length: table.columns }, (_, c) => {
    const id = freshId("c", used);
    used.add(id);
    return emptyCell(id, table.rows, c);
  });
  return checked({ ...table, rows: table.rows + 1, cells: [...table.cells, ...added].sort(byReadingOrder) });
}

/** A column of empty cells on the right. */
export function appendColumn(table: StructuredTable): OperationResult {
  if (table.columns + 1 > MAX_COLUMNS || table.rows * (table.columns + 1) > MAX_GRID_CELLS) {
    return { ok: false, code: "size", message: `в таблице может быть не больше ${MAX_COLUMNS} столбцов и ${MAX_GRID_CELLS} позиций.` };
  }
  const used = allIds(table);
  const added = Array.from({ length: table.rows }, (_, r) => {
    const id = freshId("c", used);
    used.add(id);
    return emptyCell(id, r, table.columns);
  });
  return checked({ ...table, columns: table.columns + 1, cells: [...table.cells, ...added].sort(byReadingOrder) });
}

// --- selection ---------------------------------------------------------------------------------------------------------

/** A rectangle of grid positions; `bottom` and `right` are exclusive. */
export interface Rect {
  top: number;
  left: number;
  bottom: number;
  right: number;
}

export interface Selection {
  rect: Rect;
  /** Every cell inside the rectangle, in reading order. */
  cells: TableCell[];
}

function intersects(cell: TableCell, rect: Rect): boolean {
  return cell.r < rect.bottom && cell.r + cell.rowspan > rect.top && cell.c < rect.right && cell.c + cell.colspan > rect.left;
}

/**
 * The selection between two grid positions (the anchor and the focus): their rectangle grown until every cell it
 * touches lies inside it — a merged cell is never cut, so the selected cells always tile the rectangle.
 */
export function selectionOf(table: StructuredTable, a: { r: number; c: number }, b: { r: number; c: number }): Selection {
  let rect: Rect = {
    top: Math.min(a.r, b.r),
    left: Math.min(a.c, b.c),
    bottom: Math.max(a.r, b.r) + 1,
    right: Math.max(a.c, b.c) + 1,
  };
  for (;;) {
    const touched = table.cells.filter((cell) => intersects(cell, rect));
    const next: Rect = {
      top: Math.min(rect.top, ...touched.map((c) => c.r)),
      left: Math.min(rect.left, ...touched.map((c) => c.c)),
      bottom: Math.max(rect.bottom, ...touched.map((c) => c.r + c.rowspan)),
      right: Math.max(rect.right, ...touched.map((c) => c.c + c.colspan)),
    };
    if (next.top === rect.top && next.left === rect.left && next.bottom === rect.bottom && next.right === rect.right) {
      return { rect, cells: touched };
    }
    rect = next;
  }
}

// --- GFM conversion ------------------------------------------------------------------------------------------------------

/**
 * A GFM table as a structured one, without loss: every cell text as it is (unescaped `|`), the header row as header
 * cells, the column alignment on each cell of the column. Refused with an explanation when it would not fit the format.
 */
export function fromMarkdownTable(table: MarkdownTable): { ok: true; table: StructuredTable } | { ok: false; message: string } {
  const columns = table.header.length;
  const grid = [table.header, ...table.rows];
  const rows = grid.length;
  if (columns > MAX_COLUMNS) {
    return { ok: false, message: `В таблице ${columns} столбцов, а в таблице с объединением их может быть не больше ${MAX_COLUMNS}.` };
  }
  if (rows > MAX_ROWS) {
    return { ok: false, message: `В таблице ${rows} строк, а в таблице с объединением их может быть не больше ${MAX_ROWS}.` };
  }
  if (rows * columns > MAX_GRID_CELLS) {
    return { ok: false, message: `Таблица ${rows} × ${columns} больше допустимых ${MAX_GRID_CELLS} ячеек.` };
  }
  const cells: TableCell[] = [];
  for (let r = 0; r < rows; r += 1) {
    for (let c = 0; c < columns; c += 1) {
      const text = grid[r]?.[c] ?? "";
      const where = r === 0 ? `заголовке, столбец ${c + 1}` : `строке ${r}, столбец ${c + 1}`;
      if ([...text].length > MAX_TEXT_CHARS) {
        return { ok: false, message: `Текст в ${where} длиннее ${MAX_TEXT_CHARS} символов.` };
      }
      if (CONTROL_RE.test(text)) {
        return { ok: false, message: `В ${where} есть табуляция или другой управляющий символ — замените его пробелом.` };
      }
      const link = WIKILINK_RE.exec(text);
      if (link) {
        return {
          ok: false,
          message: `В ${where} есть WikiLink ${link[0]}: в таблице с объединением ссылки не работают — ссылка и обратная ссылка документа пропали бы. Оставьте таблицу Markdown или перенесите ссылку в текст под таблицей.`,
        };
      }
      cells.push({ id: `r${r}c${c}`, r, c, rowspan: 1, colspan: 1, text, header: r === 0, align: table.align[c] ?? null, mergedFrom: [] });
    }
  }
  const converted: StructuredTable = { rows, columns, cells };
  const problem = blockProblem(converted);
  if (problem) return { ok: false, message: `Без потерь преобразовать нельзя: ${problem}` };
  return { ok: true, table: converted };
}

// --- blocks in Markdown text -----------------------------------------------------------------------------------------------

export interface StructuredBlockLocation {
  /** Offset of the opening fence line. */
  start: number;
  /** Offset just after the closing fence line (before its line break), or the end of the text when unclosed. */
  end: number;
  /** The fence characters of the opening line (```, ~~~~ …). */
  fence: string;
  /** The info string of the opening line, trimmed (starts with `skh-table`). */
  info: string;
  /** Spaces before the opening fence (kept on every line when the block is rewritten). */
  indent: string;
  /** The block's content as the server's parser sees it (each line + "\n", up to `indent` spaces removed). */
  content: string;
  closed: boolean;
}

const FENCE_RE = /^(`{3,}|~{3,})(.*)$/;

/** Every ```skh-table block of the text that starts at the top level of a line (indented less than 4 spaces). */
export function findStructuredBlocks(text: string): StructuredBlockLocation[] {
  const lines: { text: string; start: number; end: number }[] = [];
  let at = 0;
  for (;;) {
    const newline = text.indexOf("\n", at);
    const end = newline === -1 ? text.length : newline;
    lines.push({ text: text.slice(at, end).replace(/\r$/, ""), start: at, end });
    if (newline === -1) break;
    at = newline + 1;
  }
  const blocks: StructuredBlockLocation[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i] as { text: string; start: number; end: number };
    const indent = /^ {0,3}/.exec(line.text)?.[0] ?? "";
    const open = FENCE_RE.exec(line.text.slice(indent.length));
    if (!open || (open[1]?.startsWith("`") && open[2]?.includes("`"))) {
      i += 1;
      continue;
    }
    const fence = open[1] as string;
    const info = (open[2] ?? "").trim();
    let close = i + 1;
    for (; close < lines.length; close += 1) {
      const candidate = (lines[close] as { text: string }).text;
      const lead = /^ {0,3}/.exec(candidate)?.[0].length ?? 0;
      const rest = candidate.slice(lead);
      const run = /^(`{3,}|~{3,})\s*$/.exec(rest);
      if (run && run[1]?.[0] === fence[0] && (run[1]?.length ?? 0) >= fence.length) break;
    }
    const closed = close < lines.length;
    if (info.split(/\s+/)[0] === FENCE_LANGUAGE) {
      const inner = lines.slice(i + 1, close).map((l) => {
        const lead = /^ */.exec(l.text)?.[0].length ?? 0;
        return `${l.text.slice(Math.min(lead, indent.length))}\n`;
      });
      blocks.push({
        start: line.start,
        end: closed ? (lines[close] as { end: number }).end : text.length,
        fence,
        info,
        indent,
        content: inner.join(""),
        closed,
      });
    }
    i = close + 1;
  }
  return blocks;
}

/** The block whose lines contain the caret, or null. */
export function findStructuredBlockAt(text: string, caret: number): StructuredBlockLocation | null {
  return findStructuredBlocks(text).find((block) => caret >= block.start && caret <= block.end) ?? null;
}

/** The block's new source: its own fence, info string and indentation, the canonical JSON, a closing fence. */
export function blockSource(block: Pick<StructuredBlockLocation, "fence" | "info" | "indent">, table: StructuredTable): string {
  const json = serializeStructuredTable(table)
    .split("\n")
    .map((line) => `${block.indent}${line}`)
    .join("\n");
  return `${block.indent}${block.fence}${block.info}\n${json}\n${block.indent}${block.fence}`;
}

/** The text with one block replaced by the table (everything outside the block is kept byte for byte). */
export function replaceStructuredBlock(text: string, block: StructuredBlockLocation, table: StructuredTable): string {
  return text.slice(0, block.start) + blockSource(block, table) + text.slice(block.end);
}
