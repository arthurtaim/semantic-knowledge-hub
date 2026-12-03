/**
 * GFM pipe tables in Markdown source (pure functions, no DOM): find the table around the caret, read its cells and
 * column alignments, change its structure and write it back.
 *
 * The rules follow the server's renderer (markdown-it, GFM tables), so what the editor calls a table is what the
 * preview shows as one:
 * - a header line with a `|`, then a delimiter line (`---`, `:---`, `:---:`, `---:` per column) with as many cells
 *   as the header; neither indented by 4+ spaces (that is code) nor inside a fenced code block;
 * - body rows follow until a blank line, an indented code line or the start of another block (fence, `>`, a
 *   thematic break, a list item, an ATX heading); a line without `|` is still a row, as in GFM;
 * - a `|` preceded by a backslash is part of the cell (`\|`), everything else of a cell is kept verbatim (inline
 *   Markdown, spaces inside), only the spaces around it are not significant.
 *
 * Cells are edited UNESCAPED (`a | b`) and escaped again on output (`a \| b`). A row with fewer cells is padded with
 * empty ones; a row with MORE cells than the header widens the table (GFM would silently hide the extra cells — the
 * editor shows them instead of dropping text from the source). Merged cells do not exist in GFM.
 */

export type ColumnAlign = "left" | "center" | "right" | null;

export interface MarkdownTable {
  /** The header row; its length is the number of columns. */
  header: string[];
  /** Body rows, each exactly `header.length` cells. */
  rows: string[][];
  /** One per column; null: no explicit alignment (`---`). */
  align: ColumnAlign[];
}

export interface TableLocation {
  /** Offset of the first character of the header line. */
  start: number;
  /** Offset just after the last character of the last row (before its line break, if any). */
  end: number;
  table: MarkdownTable;
}

interface Line {
  text: string;
  start: number;
  end: number;
}

/** Column widths of the written table are padded for readability, but never beyond this many characters. */
const MAX_PADDED_WIDTH = 30;

function splitLines(text: string): Line[] {
  const lines: Line[] = [];
  let start = 0;
  for (;;) {
    const newline = text.indexOf("\n", start);
    const end = newline === -1 ? text.length : newline;
    lines.push({ text: text.slice(start, end).replace(/\r$/, ""), start, end });
    if (newline === -1) return lines;
    start = newline + 1;
  }
}

/** Leading indentation in columns (a tab counts as 4, like the CommonMark block structure). */
function indentOf(line: string): number {
  let width = 0;
  for (const ch of line) {
    if (ch === " ") width += 1;
    else if (ch === "\t") width += 4 - (width % 4);
    else break;
  }
  return width;
}

const FENCE = /^(`{3,}|~{3,})/;
const THEMATIC_BREAK = /^([*\-_])(?:[ \t]*\1){2,}[ \t]*$/;
const LIST_ITEM = /^(?:[*+-]|\d{1,9}[.)])(?:[ \t]|$)/;
const HEADING = /^#{1,6}(?:[ \t]|$)/;

/** A line that starts another block and so ends a table's body. */
function startsBlock(content: string): boolean {
  return FENCE.test(content) || content.startsWith(">") || THEMATIC_BREAK.test(content) || LIST_ITEM.test(content) || HEADING.test(content);
}

/** Splits a row at unescaped pipes; `\|` becomes `|` in the cell (markdown-it `escapedSplit`). */
function escapedSplit(line: string): string[] {
  const result: string[] = [];
  let current = "";
  let escaped = false;
  for (const ch of line) {
    if (ch === "|") {
      if (escaped) current = `${current.slice(0, -1)}|`;
      else {
        result.push(current);
        current = "";
      }
    } else {
      current += ch;
    }
    escaped = ch === "\\";
  }
  result.push(current);
  return result;
}

/** The cells of a header or body row: leading/trailing pipes are optional, cells are trimmed. */
function rowCells(line: string): string[] {
  const cells = escapedSplit(line.trim());
  if (cells.length > 0 && cells[0] === "") cells.shift();
  if (cells.length > 0 && cells[cells.length - 1] === "") cells.pop();
  return cells.map((cell) => cell.trim());
}

/** The alignments of a delimiter line, or null when the line is not one. */
function delimiterAligns(line: string): ColumnAlign[] | null {
  const text = line.trim();
  if (text.length < 2 || !/^[-:|][-:|\s]*$/.test(text)) return null;
  // `- ` would be a list item, not a delimiter.
  if (text[0] === "-" && /\s/.test(text[1] ?? "")) return null;
  const columns = text.split("|");
  const aligns: ColumnAlign[] = [];
  for (let i = 0; i < columns.length; i += 1) {
    const column = (columns[i] ?? "").trim();
    if (!column) {
      if (i === 0 || i === columns.length - 1) continue;
      return null;
    }
    if (!/^:?-+:?$/.test(column)) return null;
    const left = column.startsWith(":");
    const right = column.endsWith(":");
    aligns.push(left && right ? "center" : right ? "right" : left ? "left" : null);
  }
  return aligns.length > 0 ? aligns : null;
}

/** Pads every row to the widest one (the header included), so no cell is lost. */
function normalize(header: string[], body: string[][], align: ColumnAlign[]): MarkdownTable {
  const columns = body.reduce((widest, row) => Math.max(widest, row.length), header.length);
  const pad = (row: string[]) => Array.from({ length: columns }, (_, i) => row[i] ?? "");
  return {
    header: pad(header),
    rows: body.map(pad),
    align: Array.from({ length: columns }, (_, i) => align[i] ?? null),
  };
}

/** The table that starts at line `index`, if any, and the index of the first line after it. */
function tableAt(lines: Line[], index: number): { location: TableLocation; next: number } | null {
  const head = lines[index];
  const delimiter = lines[index + 1];
  if (!head || !delimiter) return null;
  if (indentOf(head.text) >= 4 || indentOf(delimiter.text) >= 4) return null;
  if (!head.text.includes("|")) return null;
  const align = delimiterAligns(delimiter.text);
  if (!align) return null;
  const header = rowCells(head.text);
  if (header.length === 0 || header.length !== align.length) return null;
  const body: string[][] = [];
  let next = index + 2;
  let end = delimiter.end;
  for (; next < lines.length; next += 1) {
    const line = lines[next] as Line;
    if (!line.text.trim() || indentOf(line.text) >= 4) break;
    if (startsBlock(line.text.trimStart())) break;
    body.push(rowCells(line.text));
    end = line.end;
  }
  return { location: { start: head.start, end, table: normalize(header, body, align) }, next };
}

/** Every GFM table of the text, in order (tables inside fenced code blocks are text, not tables). */
export function findTables(text: string): TableLocation[] {
  const lines = splitLines(text);
  const tables: TableLocation[] = [];
  let fence: { char: string; size: number } | null = null;
  let i = 0;
  while (i < lines.length) {
    const line = (lines[i] as Line).text;
    const indent = indentOf(line);
    const content = line.trimStart();
    if (fence) {
      const close = indent < 4 ? FENCE.exec(content) : null;
      if (close && close[1]?.[0] === fence.char && (close[1]?.length ?? 0) >= fence.size && !content.slice(close[1]?.length).trim()) {
        fence = null;
      }
      i += 1;
      continue;
    }
    const open = indent < 4 ? FENCE.exec(content) : null;
    if (open?.[1]) {
      fence = { char: open[1][0] as string, size: open[1].length };
      i += 1;
      continue;
    }
    const found = tableAt(lines, i);
    if (found) {
      tables.push(found.location);
      i = found.next;
    } else {
      i += 1;
    }
  }
  return tables;
}

/** The table whose lines contain the caret (from the start of its header to the end of its last row), or null. */
export function findTableAt(text: string, caret: number): TableLocation | null {
  return findTables(text).find((table) => caret >= table.start && caret <= table.end) ?? null;
}

/** Reads a table from its source lines (a header, a delimiter, rows); null when the text is not one table. */
export function parseTable(source: string): MarkdownTable | null {
  const tables = findTables(source.trim());
  return tables.length === 1 ? (tables[0] as TableLocation).table : null;
}

function cellSource(cell: string): string {
  return cell.replace(/\r\n|\r|\n/g, " ").trim().replace(/\|/g, "\\|");
}

function delimiterCell(align: ColumnAlign, width: number): string {
  switch (align) {
    case "left":
      return `:${"-".repeat(width - 1)}`;
    case "center":
      return `:${"-".repeat(width - 2)}:`;
    case "right":
      return `${"-".repeat(width - 1)}:`;
    default:
      return "-".repeat(width);
  }
}

/**
 * Writes a GFM table: leading and trailing pipes, `|` in a cell escaped as `\|`, a line break in a cell becomes a
 * space, columns padded to a common width (up to MAX_PADDED_WIDTH characters) so the source stays readable.
 */
export function serializeTable(table: MarkdownTable): string {
  const columns = Math.max(1, table.header.length);
  const grid = [table.header, ...table.rows].map((row) => Array.from({ length: columns }, (_, i) => cellSource(row[i] ?? "")));
  const widths = Array.from({ length: columns }, (_, i) =>
    Math.min(MAX_PADDED_WIDTH, grid.reduce((widest, row) => Math.max(widest, (row[i] as string).length), 3)),
  );
  const line = (row: string[]) => `| ${row.map((cell, i) => cell.padEnd(widths[i] as number)).join(" | ")} |`;
  const delimiter = `| ${widths.map((width, i) => delimiterCell(table.align[i] ?? null, width)).join(" | ")} |`;
  return [line(grid[0] as string[]), delimiter, ...grid.slice(1).map(line)].join("\n");
}

/** A new table: a header with «Столбец N» and `rows` empty rows. */
export function emptyTable(columns = 3, rows = 2): MarkdownTable {
  return {
    header: Array.from({ length: columns }, (_, i) => `Столбец ${i + 1}`),
    rows: Array.from({ length: rows }, () => Array.from({ length: columns }, () => "")),
    align: Array.from({ length: columns }, () => null),
  };
}

// --- structure edits (indexes: `row` is a BODY row index, 0-based; the header is not a body row) ---------------

/** Inserts an empty body row at `at` (0 … rows.length). */
export function insertRow(table: MarkdownTable, at: number): MarkdownTable {
  const index = Math.max(0, Math.min(at, table.rows.length));
  const row = table.header.map(() => "");
  return { ...table, rows: [...table.rows.slice(0, index), row, ...table.rows.slice(index)] };
}

/** Removes body row `index` (the header row cannot be removed). */
export function removeRow(table: MarkdownTable, index: number): MarkdownTable {
  if (index < 0 || index >= table.rows.length) return table;
  return { ...table, rows: table.rows.filter((_, i) => i !== index) };
}

/** Inserts an empty column at `at` (0 … columns), without alignment. */
export function insertColumn(table: MarkdownTable, at: number): MarkdownTable {
  const index = Math.max(0, Math.min(at, table.header.length));
  const add = <T,>(row: T[], value: T) => [...row.slice(0, index), value, ...row.slice(index)];
  return {
    header: add(table.header, ""),
    rows: table.rows.map((row) => add(row, "")),
    align: add<ColumnAlign>(table.align, null),
  };
}

/** Removes column `index`; the last remaining column cannot be removed. */
export function removeColumn(table: MarkdownTable, index: number): MarkdownTable {
  if (table.header.length <= 1 || index < 0 || index >= table.header.length) return table;
  const drop = <T,>(row: T[]) => row.filter((_, i) => i !== index);
  return { header: drop(table.header), rows: table.rows.map(drop), align: drop(table.align) };
}

export function setColumnAlign(table: MarkdownTable, index: number, align: ColumnAlign): MarkdownTable {
  if (index < 0 || index >= table.header.length) return table;
  return { ...table, align: table.align.map((value, i) => (i === index ? align : value)) };
}

/** Sets one cell; `row` -1 is the header. */
export function setCell(table: MarkdownTable, row: number, column: number, value: string): MarkdownTable {
  if (row < 0) return { ...table, header: table.header.map((cell, i) => (i === column ? value : cell)) };
  return { ...table, rows: table.rows.map((cells, r) => (r === row ? cells.map((cell, i) => (i === column ? value : cell)) : cells)) };
}
