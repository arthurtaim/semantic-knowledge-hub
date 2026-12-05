var __defProp = Object.defineProperty;
var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
var __getOwnPropNames = Object.getOwnPropertyNames;
var __hasOwnProp = Object.prototype.hasOwnProperty;
var __export = (target, all) => {
  for (var name in all)
    __defProp(target, name, { get: all[name], enumerable: true });
};
var __copyProps = (to, from, except, desc) => {
  if (from && typeof from === "object" || typeof from === "function") {
    for (let key of __getOwnPropNames(from))
      if (!__hasOwnProp.call(to, key) && key !== except)
        __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
  }
  return to;
};
var __toCommonJS = (mod) => __copyProps(__defProp({}, "__esModule", { value: true }), mod);

// entry.ts
var entry_exports = {};
__export(entry_exports, {
  FENCE_LANGUAGE: () => FENCE_LANGUAGE,
  MAX_BLOCK_BYTES: () => MAX_BLOCK_BYTES,
  MAX_COLUMNS: () => MAX_COLUMNS,
  MAX_GRID_CELLS: () => MAX_GRID_CELLS,
  MAX_NESTING: () => MAX_NESTING,
  MAX_ROWS: () => MAX_ROWS,
  MAX_SPAN: () => MAX_SPAN,
  MAX_TEXT_CHARS: () => MAX_TEXT_CHARS,
  SCHEMA: () => SCHEMA,
  appendColumn: () => appendColumn,
  appendRow: () => appendRow,
  blockProblem: () => blockProblem,
  blockSource: () => blockSource,
  cellById: () => cellById,
  findGfmTables: () => findTables,
  findStructuredBlockAt: () => findStructuredBlockAt,
  findStructuredBlocks: () => findStructuredBlocks,
  fromMarkdownTable: () => fromMarkdownTable,
  joinTexts: () => joinTexts,
  mergeCells: () => mergeCells,
  mergedTextEdited: () => mergedTextEdited,
  ownerAt: () => ownerAt,
  parseGfm: () => parseTable,
  parseStructuredTable: () => parseStructuredTable,
  position: () => position,
  replaceStructuredBlock: () => replaceStructuredBlock,
  selectionOf: () => selectionOf,
  serializeStructuredTable: () => serializeStructuredTable,
  setCellText: () => setCellText,
  structuredBlock: () => structuredBlock,
  unmergeCell: () => unmergeCell
});
module.exports = __toCommonJS(entry_exports);

// ../../../../tip/frontend/src/lib/structuredTable.ts
var FENCE_LANGUAGE = "skh-table";
var SCHEMA = "skh-table/1";
var MAX_SPAN = 20;
var MAX_ROWS = 200;
var MAX_COLUMNS = 20;
var MAX_GRID_CELLS = 2e3;
var MAX_TEXT_CHARS = 1e3;
var MAX_BLOCK_BYTES = 64 * 1024;
var MAX_NESTING = 8;
var ALIGNS = ["left", "center", "right"];
var Problem = class extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
  code;
};
function fail(code, message) {
  throw new Problem(code, message);
}
function position(r, c) {
  return `\u0441\u0442\u0440\u043E\u043A\u0430 ${r + 1}, \u0441\u0442\u043E\u043B\u0431\u0435\u0446 ${c + 1}`;
}
var ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$/;
var CONTROL_RE = /[\u0000-\u001f\u007f]/;
var CONTROL_ALL_RE = new RegExp(CONTROL_RE.source, "g");
var WIKILINK_RE = /\[\[[^\]\n]+\]\]/;
var SURROGATE_RE = new RegExp("\\p{Cs}", "u");
var TOP_KEYS = ["schema", "rows", "columns", "cells"];
var CELL_REQUIRED = ["id", "r", "c", "rowspan", "colspan", "text"];
var CELL_OPTIONAL = ["header", "align", "merged_from"];
var ORIGINAL_OPTIONAL = ["header", "align"];
var NUMBER_RE = /-?(?:0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?/y;
function isObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function isInt(value, low, high) {
  return typeof value === "number" && Number.isInteger(value) && value >= low && value <= high;
}
function shown(value) {
  return (JSON.stringify(value) ?? String(value)).slice(0, 40);
}
function strictJsonProblem(text) {
  const objects = [];
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (ch === '"') {
      let j = i + 1;
      while (j < text.length && text[j] !== '"') j += text[j] === "\\" ? 2 : 1;
      const raw = text.slice(i, j + 1);
      i = j + 1;
      let k = i;
      while (k < text.length && " 	\n\r".includes(text[k])) k += 1;
      const top = objects[objects.length - 1];
      if (text[k] === ":" && top) {
        const key = JSON.parse(raw);
        if (top.has(key)) return `\u043F\u043E\u043B\u0435 \xAB${key}\xBB \u043F\u043E\u0432\u0442\u043E\u0440\u044F\u0435\u0442\u0441\u044F \u0432 \u043E\u0434\u043D\u043E\u043C \u043E\u0431\u044A\u0435\u043A\u0442\u0435`;
        top.add(key);
      }
      continue;
    }
    if (ch === "{") objects.push(/* @__PURE__ */ new Set());
    else if (ch === "[") objects.push(null);
    else if (ch === "}" || ch === "]") objects.pop();
    else if (ch === "-" || ch >= "0" && ch <= "9") {
      NUMBER_RE.lastIndex = i;
      const match = NUMBER_RE.exec(text);
      if (match) {
        if (match[1] || match[2]) return `\u0447\u0438\u0441\u043B\u043E ${match[0].slice(0, 20)} \u043D\u0435 \u0446\u0435\u043B\u043E\u0435 \u2014 \u0432 \u0431\u043B\u043E\u043A\u0435 \u0434\u043E\u043F\u0443\u0441\u0442\u0438\u043C\u044B \u0442\u043E\u043B\u044C\u043A\u043E \u0446\u0435\u043B\u044B\u0435 \u0447\u0438\u0441\u043B\u0430`;
        i += match[0].length;
        continue;
      }
    }
    i += 1;
  }
  return null;
}
function positions(cell) {
  const result = [];
  for (let r = cell.r; r < cell.r + cell.rowspan; r += 1) {
    for (let c = cell.c; c < cell.c + cell.colspan; c += 1) result.push([r, c]);
  }
  return result;
}
function byReadingOrder(a, b) {
  return a.r - b.r || a.c - b.c;
}
function readCell(raw, where, rows, columns, parent, errorCode) {
  if (!isObject(raw)) fail(errorCode, `${where}: \u043E\u0436\u0438\u0434\u0430\u0435\u0442\u0441\u044F JSON-\u043E\u0431\u044A\u0435\u043A\u0442 \u044F\u0447\u0435\u0439\u043A\u0438.`);
  const allowed = [...CELL_REQUIRED, ...parent ? ORIGINAL_OPTIONAL : CELL_OPTIONAL];
  for (const key of Object.keys(raw).filter((k) => !allowed.includes(k)).sort()) {
    if (parent && key === "merged_from") {
      fail("merged_from", `${where}: \u0432\u043B\u043E\u0436\u0435\u043D\u043D\u044B\u0439 merged_from \u043D\u0435\u0434\u043E\u043F\u0443\u0441\u0442\u0438\u043C \u2014 \u0438\u0441\u0445\u043E\u0434\u043D\u044B\u0435 \u044F\u0447\u0435\u0439\u043A\u0438 \u0445\u0440\u0430\u043D\u044F\u0442\u0441\u044F \u043E\u0434\u043D\u0438\u043C \u0443\u0440\u043E\u0432\u043D\u0435\u043C.`);
    }
    fail("unknown_field", `${where}: \u043D\u0435\u0438\u0437\u0432\u0435\u0441\u0442\u043D\u043E\u0435 \u043F\u043E\u043B\u0435 \xAB${key}\xBB.`);
  }
  for (const key of CELL_REQUIRED) {
    if (!(key in raw)) fail("missing_field", `${where}: \u043D\u0435\u0442 \u043E\u0431\u044F\u0437\u0430\u0442\u0435\u043B\u044C\u043D\u043E\u0433\u043E \u043F\u043E\u043B\u044F \xAB${key}\xBB.`);
  }
  const id = raw.id;
  if (typeof id !== "string" || !ID_RE.test(id)) {
    fail("id", `${where}: id \u2014 \u0441\u0442\u0440\u043E\u043A\u0430 \u0438\u0437 \u043B\u0430\u0442\u0438\u043D\u0441\u043A\u0438\u0445 \u0431\u0443\u043A\u0432, \u0446\u0438\u0444\u0440, \xAB-\xBB \u0438 \xAB_\xBB \u0434\u043E 32 \u0441\u0438\u043C\u0432\u043E\u043B\u043E\u0432 (\u0441\u0435\u0439\u0447\u0430\u0441 ${shown(id)}).`);
  }
  const name = parent ? `\u0438\u0441\u0445\u043E\u0434\u043D\u0430\u044F \u044F\u0447\u0435\u0439\u043A\u0430 \xAB${id}\xBB \u0432 \xAB${parent.id}\xBB` : `\u044F\u0447\u0435\u0439\u043A\u0430 \xAB${id}\xBB`;
  const { r, c, rowspan, colspan } = raw;
  if (!isInt(r, 0, rows - 1)) fail("position", `${name}: r \u2014 \u043D\u043E\u043C\u0435\u0440 \u0441\u0442\u0440\u043E\u043A\u0438 \u043E\u0442 0 \u0434\u043E ${rows - 1} (\u0441\u0435\u0439\u0447\u0430\u0441 ${shown(r)}).`);
  if (!isInt(c, 0, columns - 1)) fail("position", `${name}: c \u2014 \u043D\u043E\u043C\u0435\u0440 \u0441\u0442\u043E\u043B\u0431\u0446\u0430 \u043E\u0442 0 \u0434\u043E ${columns - 1} (\u0441\u0435\u0439\u0447\u0430\u0441 ${shown(c)}).`);
  if (!isInt(rowspan, 1, MAX_SPAN)) fail("span", `${name}: rowspan \u2014 \u0446\u0435\u043B\u043E\u0435 \u0447\u0438\u0441\u043B\u043E \u043E\u0442 1 \u0434\u043E ${MAX_SPAN} (\u0441\u0435\u0439\u0447\u0430\u0441 ${shown(rowspan)}).`);
  if (!isInt(colspan, 1, MAX_SPAN)) fail("span", `${name}: colspan \u2014 \u0446\u0435\u043B\u043E\u0435 \u0447\u0438\u0441\u043B\u043E \u043E\u0442 1 \u0434\u043E ${MAX_SPAN} (\u0441\u0435\u0439\u0447\u0430\u0441 ${shown(colspan)}).`);
  if (r + rowspan > rows || c + colspan > columns) {
    fail(
      "out_of_range",
      `${name} (${position(r, c)}, rowspan ${rowspan}, colspan ${colspan}) \u0432\u044B\u0445\u043E\u0434\u0438\u0442 \u0437\u0430 \u0433\u0440\u0430\u043D\u0438\u0446\u044B \u0442\u0430\u0431\u043B\u0438\u0446\u044B ${rows} \xD7 ${columns}.`
    );
  }
  const text = raw.text;
  if (typeof text !== "string") fail("text", `${name}: text \u2014 \u0441\u0442\u0440\u043E\u043A\u0430.`);
  if ([...text].length > MAX_TEXT_CHARS) fail("text", `${name}: \u0442\u0435\u043A\u0441\u0442 \u0434\u043B\u0438\u043D\u043D\u0435\u0435 ${MAX_TEXT_CHARS} \u0441\u0438\u043C\u0432\u043E\u043B\u043E\u0432.`);
  if (CONTROL_RE.test(text)) fail("text", `${name}: \u0432 \u0442\u0435\u043A\u0441\u0442\u0435 \u044F\u0447\u0435\u0439\u043A\u0438 \u043D\u0435\u0434\u043E\u043F\u0443\u0441\u0442\u0438\u043C\u044B \u043F\u0435\u0440\u0435\u0432\u043E\u0434\u044B \u0441\u0442\u0440\u043E\u043A \u0438 \u0443\u043F\u0440\u0430\u0432\u043B\u044F\u044E\u0449\u0438\u0435 \u0441\u0438\u043C\u0432\u043E\u043B\u044B.`);
  if (SURROGATE_RE.test(text)) fail("text", `${name}: \u0442\u0435\u043A\u0441\u0442 \u0441\u043E\u0434\u0435\u0440\u0436\u0438\u0442 \u043D\u0435\u0434\u043E\u043F\u0443\u0441\u0442\u0438\u043C\u044B\u0439 \u0441\u0438\u043C\u0432\u043E\u043B (\u043E\u0434\u0438\u043D\u043E\u0447\u043D\u044B\u0439 \u0441\u0443\u0440\u0440\u043E\u0433\u0430\u0442 UTF-16).`);
  const header = "header" in raw ? raw.header : false;
  if (typeof header !== "boolean") fail("header", `${name}: header \u2014 true \u0438\u043B\u0438 false.`);
  const align = raw.align ?? null;
  if (align !== null && !ALIGNS.includes(align)) {
    fail("align", `${name}: align \u2014 left, center \u0438\u043B\u0438 right (\u0441\u0435\u0439\u0447\u0430\u0441 ${shown(align)}).`);
  }
  const cell = { id, r, c, rowspan, colspan, text, header, align, mergedFrom: [] };
  if (parent) {
    if (r < parent.r || c < parent.c || r + rowspan > parent.r + parent.rowspan || c + colspan > parent.c + parent.colspan) {
      fail("merged_from", `${name} (${position(r, c)}) \u043B\u0435\u0436\u0438\u0442 \u0432\u043D\u0435 \u043E\u0431\u044A\u0435\u0434\u0438\u043D\u0451\u043D\u043D\u043E\u0439 \u044F\u0447\u0435\u0439\u043A\u0438 \xAB${parent.id}\xBB.`);
    }
    return cell;
  }
  if (!("merged_from" in raw)) return cell;
  const originalsRaw = raw.merged_from;
  if (!Array.isArray(originalsRaw) || originalsRaw.length < 2) {
    fail("merged_from", `${name}: merged_from \u2014 \u0441\u043F\u0438\u0441\u043E\u043A \u0438\u0437 \u0434\u0432\u0443\u0445 \u0438 \u0431\u043E\u043B\u0435\u0435 \u0438\u0441\u0445\u043E\u0434\u043D\u044B\u0445 \u044F\u0447\u0435\u0435\u043A.`);
  }
  const originals = originalsRaw.map(
    (item, k) => readCell(item, `\u0438\u0441\u0445\u043E\u0434\u043D\u0430\u044F \u044F\u0447\u0435\u0439\u043A\u0430 \u2116 ${k + 1} \u0432 \xAB${id}\xBB`, rows, columns, cell, "merged_from")
  );
  const covered = /* @__PURE__ */ new Set();
  for (const original of originals) {
    for (const [pr, pc] of positions(original)) {
      const key = `${pr}:${pc}`;
      if (covered.has(key)) fail("merged_from", `${name}: \u0438\u0441\u0445\u043E\u0434\u043D\u044B\u0435 \u044F\u0447\u0435\u0439\u043A\u0438 \u043D\u0430\u043A\u043B\u0430\u0434\u044B\u0432\u0430\u044E\u0442\u0441\u044F \u0434\u0440\u0443\u0433 \u043D\u0430 \u0434\u0440\u0443\u0433\u0430 (${position(pr, pc)}).`);
      covered.add(key);
    }
  }
  if (covered.size !== rowspan * colspan) {
    fail("merged_from", `${name}: \u0438\u0441\u0445\u043E\u0434\u043D\u044B\u0435 \u044F\u0447\u0435\u0439\u043A\u0438 \u0434\u043E\u043B\u0436\u043D\u044B \u043F\u043E\u043A\u0440\u044B\u0432\u0430\u0442\u044C \u043E\u0431\u044A\u0435\u0434\u0438\u043D\u0451\u043D\u043D\u0443\u044E \u044F\u0447\u0435\u0439\u043A\u0443 \u0446\u0435\u043B\u0438\u043A\u043E\u043C, \u0431\u0435\u0437 \u043F\u0440\u043E\u043F\u0443\u0441\u043A\u043E\u0432.`);
  }
  return { ...cell, mergedFrom: [...originals].sort(byReadingOrder) };
}
function tooDeep(source) {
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
function parseOrThrow(source) {
  if (new TextEncoder().encode(source).length > MAX_BLOCK_BYTES) {
    fail("too_large", `\u0431\u043B\u043E\u043A \u0431\u043E\u043B\u044C\u0448\u0435 ${MAX_BLOCK_BYTES / 1024} \u041A\u0411 \u2014 \u0440\u0430\u0437\u0434\u0435\u043B\u0438\u0442\u0435 \u0442\u0430\u0431\u043B\u0438\u0446\u0443 \u043D\u0430 \u043D\u0435\u0441\u043A\u043E\u043B\u044C\u043A\u043E.`);
  }
  if (tooDeep(source)) fail("json", `\u0431\u043B\u043E\u043A \u0432\u043B\u043E\u0436\u0435\u043D \u0433\u043B\u0443\u0431\u0436\u0435 ${MAX_NESTING} \u0443\u0440\u043E\u0432\u043D\u0435\u0439 \u2014 \u044D\u0442\u043E \u043D\u0435 \u0442\u0430\u0431\u043B\u0438\u0446\u0430 ${SCHEMA}.`);
  let data;
  try {
    data = JSON.parse(source);
  } catch {
    fail("json", "\u0431\u043B\u043E\u043A \u043D\u0435 \u044F\u0432\u043B\u044F\u0435\u0442\u0441\u044F \u043A\u043E\u0440\u0440\u0435\u043A\u0442\u043D\u044B\u043C JSON.");
  }
  const strict = strictJsonProblem(source);
  if (strict) fail("json", `\u0431\u043B\u043E\u043A \u043D\u0435 \u044F\u0432\u043B\u044F\u0435\u0442\u0441\u044F \u043A\u043E\u0440\u0440\u0435\u043A\u0442\u043D\u044B\u043C JSON: ${strict}.`);
  if (!isObject(data)) fail("schema", "\u0431\u043B\u043E\u043A \u0434\u043E\u043B\u0436\u0435\u043D \u0441\u043E\u0434\u0435\u0440\u0436\u0430\u0442\u044C \u043E\u0434\u0438\u043D JSON-\u043E\u0431\u044A\u0435\u043A\u0442 \u0442\u0430\u0431\u043B\u0438\u0446\u044B.");
  for (const key of Object.keys(data).filter((k) => !TOP_KEYS.includes(k)).sort()) {
    fail("unknown_field", `\u043D\u0435\u0438\u0437\u0432\u0435\u0441\u0442\u043D\u043E\u0435 \u043F\u043E\u043B\u0435 \xAB${key}\xBB \u2014 \u0434\u043E\u043F\u0443\u0441\u0442\u0438\u043C\u044B schema, rows, columns, cells.`);
  }
  for (const key of TOP_KEYS) {
    if (!(key in data)) fail("missing_field", `\u043D\u0435\u0442 \u043E\u0431\u044F\u0437\u0430\u0442\u0435\u043B\u044C\u043D\u043E\u0433\u043E \u043F\u043E\u043B\u044F \xAB${key}\xBB.`);
  }
  if (data.schema !== SCHEMA) fail("schema", `\u043F\u043E\u043B\u0435 \xABschema\xBB \u0434\u043E\u043B\u0436\u043D\u043E \u0431\u044B\u0442\u044C \xAB${SCHEMA}\xBB (\u0441\u0435\u0439\u0447\u0430\u0441 ${shown(data.schema)}).`);
  const { rows, columns } = data;
  if (!isInt(rows, 1, MAX_ROWS)) fail("size", `\u043F\u043E\u043B\u0435 \xABrows\xBB \u2014 \u0446\u0435\u043B\u043E\u0435 \u0447\u0438\u0441\u043B\u043E \u043E\u0442 1 \u0434\u043E ${MAX_ROWS} (\u0441\u0435\u0439\u0447\u0430\u0441 ${shown(rows)}).`);
  if (!isInt(columns, 1, MAX_COLUMNS)) fail("size", `\u043F\u043E\u043B\u0435 \xABcolumns\xBB \u2014 \u0446\u0435\u043B\u043E\u0435 \u0447\u0438\u0441\u043B\u043E \u043E\u0442 1 \u0434\u043E ${MAX_COLUMNS} (\u0441\u0435\u0439\u0447\u0430\u0441 ${shown(columns)}).`);
  if (rows * columns > MAX_GRID_CELLS) fail("size", `\u0442\u0430\u0431\u043B\u0438\u0446\u0430 ${rows} \xD7 ${columns} \u0431\u043E\u043B\u044C\u0448\u0435 \u0434\u043E\u043F\u0443\u0441\u0442\u0438\u043C\u044B\u0445 ${MAX_GRID_CELLS} \u043F\u043E\u0437\u0438\u0446\u0438\u0439.`);
  const rawCells = data.cells;
  if (!Array.isArray(rawCells) || rawCells.length === 0) fail("cells", "\u043F\u043E\u043B\u0435 \xABcells\xBB \u2014 \u043D\u0435\u043F\u0443\u0441\u0442\u043E\u0439 \u0441\u043F\u0438\u0441\u043E\u043A \u044F\u0447\u0435\u0435\u043A.");
  if (rawCells.length > rows * columns) {
    fail("cells", `\u044F\u0447\u0435\u0435\u043A (${rawCells.length}) \u0431\u043E\u043B\u044C\u0448\u0435, \u0447\u0435\u043C \u043F\u043E\u0437\u0438\u0446\u0438\u0439 \u0432 \u0442\u0430\u0431\u043B\u0438\u0446\u0435 (${rows * columns}).`);
  }
  const seen = /* @__PURE__ */ new Set();
  const grid = /* @__PURE__ */ new Map();
  const cells = [];
  rawCells.forEach((raw, index) => {
    const cell = readCell(raw, `\u044F\u0447\u0435\u0439\u043A\u0430 \u2116 ${index + 1}`, rows, columns, null, "cells");
    for (const id of [cell.id, ...cell.mergedFrom.map((o) => o.id)]) {
      if (seen.has(id)) fail("duplicate_id", `id \xAB${id}\xBB \u0432\u0441\u0442\u0440\u0435\u0447\u0430\u0435\u0442\u0441\u044F \u0434\u0432\u0430\u0436\u0434\u044B \u2014 id \u044F\u0447\u0435\u0435\u043A \u0432 \u0442\u0430\u0431\u043B\u0438\u0446\u0435 \u0434\u043E\u043B\u0436\u043D\u044B \u0431\u044B\u0442\u044C \u0440\u0430\u0437\u043D\u044B\u043C\u0438.`);
      seen.add(id);
    }
    for (const [r, c] of positions(cell)) {
      const owner = grid.get(`${r}:${c}`);
      if (owner !== void 0) fail("overlap", `\u044F\u0447\u0435\u0439\u043A\u0438 \xAB${owner}\xBB \u0438 \xAB${cell.id}\xBB \u043F\u0435\u0440\u0435\u043A\u0440\u044B\u0432\u0430\u044E\u0442\u0441\u044F (${position(r, c)}).`);
      grid.set(`${r}:${c}`, cell.id);
    }
    cells.push(cell);
  });
  for (let r = 0; r < rows; r += 1) {
    for (let c = 0; c < columns; c += 1) {
      if (!grid.has(`${r}:${c}`)) fail("hole", `\u043F\u043E\u0437\u0438\u0446\u0438\u044F (${position(r, c)}) \u043D\u0435 \u043F\u043E\u043A\u0440\u044B\u0442\u0430 \u043D\u0438 \u043E\u0434\u043D\u043E\u0439 \u044F\u0447\u0435\u0439\u043A\u043E\u0439.`);
    }
  }
  return { rows, columns, cells: cells.sort(byReadingOrder) };
}
function parseStructuredTable(source) {
  try {
    return { ok: true, table: parseOrThrow(source) };
  } catch (error) {
    if (error instanceof Problem) return { ok: false, code: error.code, message: error.message };
    throw error;
  }
}
function cellObject(cell) {
  const obj = { id: cell.id, r: cell.r, c: cell.c, rowspan: cell.rowspan, colspan: cell.colspan };
  if (cell.header) obj.header = true;
  if (cell.align) obj.align = cell.align;
  obj.text = cell.text;
  if (cell.mergedFrom.length > 0) obj.merged_from = cell.mergedFrom.map(cellObject);
  return obj;
}
function serializeStructuredTable(table) {
  const cells = table.cells.map((cell) => JSON.stringify(cellObject(cell))).join(",\n");
  return `{"schema":"${SCHEMA}","rows":${table.rows},"columns":${table.columns},"cells":[
${cells}
]}`;
}
function structuredBlock(table) {
  return `\`\`\`${FENCE_LANGUAGE}
${serializeStructuredTable(table)}
\`\`\``;
}
function blockProblem(table) {
  const result = parseStructuredTable(serializeStructuredTable(table));
  return result.ok ? null : result.message;
}
function checked(table) {
  const result = parseStructuredTable(serializeStructuredTable(table));
  return result.ok ? { ok: true, table } : { ok: false, code: result.code, message: result.message };
}
function joinTexts(texts) {
  return texts.map((text) => text.trim()).filter((text) => text.length > 0).join(" ");
}
function mergedTextEdited(cell) {
  return cell.mergedFrom.length > 0 && cell.text !== joinTexts(cell.mergedFrom.map((o) => o.text));
}
function allIds(table) {
  return new Set(table.cells.flatMap((cell) => [cell.id, ...cell.mergedFrom.map((o) => o.id)]));
}
function freshId(prefix, used) {
  let n = 1;
  while (used.has(`${prefix}${n}`)) n += 1;
  return `${prefix}${n}`;
}
function cellById(table, id) {
  return table.cells.find((cell) => cell.id === id);
}
function ownerAt(table, r, c) {
  return table.cells.find((cell) => r >= cell.r && r < cell.r + cell.rowspan && c >= cell.c && c < cell.c + cell.colspan);
}
function setCellText(table, id, text) {
  const clean = text.replace(CONTROL_ALL_RE, " ");
  return { ...table, cells: table.cells.map((cell) => cell.id === id ? { ...cell, text: clean } : cell) };
}
function mergeCells(table, ids) {
  const selected = [];
  for (const id of [...new Set(ids)]) {
    const cell = cellById(table, id);
    if (!cell) return { ok: false, code: "unknown_cell", message: `\u044F\u0447\u0435\u0439\u043A\u0438 \xAB${id}\xBB \u043D\u0435\u0442 \u0432 \u0442\u0430\u0431\u043B\u0438\u0446\u0435.` };
    selected.push(cell);
  }
  if (selected.length < 2) return { ok: false, code: "need_two", message: "\u0432\u044B\u0434\u0435\u043B\u0438\u0442\u0435 \u0434\u0432\u0435 \u0438\u043B\u0438 \u0431\u043E\u043B\u0435\u0435 \u0441\u043E\u0441\u0435\u0434\u043D\u0438\u0435 \u044F\u0447\u0435\u0439\u043A\u0438." };
  const top = Math.min(...selected.map((c) => c.r));
  const left = Math.min(...selected.map((c) => c.c));
  const bottom = Math.max(...selected.map((c) => c.r + c.rowspan));
  const right = Math.max(...selected.map((c) => c.c + c.colspan));
  const area = selected.reduce((sum, c) => sum + c.rowspan * c.colspan, 0);
  if (area !== (bottom - top) * (right - left)) {
    return {
      ok: false,
      code: "not_rectangular",
      message: "\u0432\u044B\u0434\u0435\u043B\u0435\u043D\u043D\u044B\u0435 \u044F\u0447\u0435\u0439\u043A\u0438 \u043D\u0435 \u043E\u0431\u0440\u0430\u0437\u0443\u044E\u0442 \u043F\u0440\u044F\u043C\u043E\u0443\u0433\u043E\u043B\u044C\u043D\u0438\u043A \u2014 \u043E\u0431\u044A\u0435\u0434\u0438\u043D\u044F\u044E\u0442\u0441\u044F \u0442\u043E\u043B\u044C\u043A\u043E \u0441\u043E\u0441\u0435\u0434\u043D\u0438\u0435 \u044F\u0447\u0435\u0439\u043A\u0438."
    };
  }
  if (bottom - top > MAX_SPAN || right - left > MAX_SPAN) {
    return {
      ok: false,
      code: "span_limit",
      message: `\u043E\u0431\u044A\u0435\u0434\u0438\u043D\u0451\u043D\u043D\u0430\u044F \u044F\u0447\u0435\u0439\u043A\u0430 \u043C\u043E\u0436\u0435\u0442 \u0437\u0430\u043D\u0438\u043C\u0430\u0442\u044C \u043D\u0435 \u0431\u043E\u043B\u044C\u0448\u0435 ${MAX_SPAN} \u0441\u0442\u0440\u043E\u043A \u0438 ${MAX_SPAN} \u0441\u0442\u043E\u043B\u0431\u0446\u043E\u0432.`
    };
  }
  if (new Set(selected.map((c) => c.header)).size > 1) {
    return { ok: false, code: "mixed_header", message: "\u043D\u0435\u043B\u044C\u0437\u044F \u043E\u0431\u044A\u0435\u0434\u0438\u043D\u0438\u0442\u044C \u044F\u0447\u0435\u0439\u043A\u0438 \u0437\u0430\u0433\u043E\u043B\u043E\u0432\u043A\u0430 \u0441 \u043E\u0431\u044B\u0447\u043D\u044B\u043C\u0438 \u044F\u0447\u0435\u0439\u043A\u0430\u043C\u0438." };
  }
  const ordered = [...selected].sort(byReadingOrder);
  const first = ordered[0];
  const originals = ordered.flatMap((cell) => cell.mergedFrom.length > 0 ? cell.mergedFrom : [{ ...cell, mergedFrom: [] }]).sort(byReadingOrder);
  const merged = {
    id: freshId("m", allIds(table)),
    r: top,
    c: left,
    rowspan: bottom - top,
    colspan: right - left,
    text: joinTexts(ordered.map((c) => c.text)),
    header: first.header,
    align: first.align,
    mergedFrom: originals
  };
  const chosen = new Set(selected.map((c) => c.id));
  return checked({ ...table, cells: [...table.cells.filter((c) => !chosen.has(c.id)), merged].sort(byReadingOrder) });
}
function unmergeCell(table, id, keepText = false) {
  const cell = cellById(table, id);
  if (!cell) return { ok: false, code: "unknown_cell", message: `\u044F\u0447\u0435\u0439\u043A\u0438 \xAB${id}\xBB \u043D\u0435\u0442 \u0432 \u0442\u0430\u0431\u043B\u0438\u0446\u0435.` };
  if (cell.rowspan === 1 && cell.colspan === 1) {
    return { ok: false, code: "not_merged", message: "\u044F\u0447\u0435\u0439\u043A\u0430 \u043D\u0435 \u043E\u0431\u044A\u0435\u0434\u0438\u043D\u0435\u043D\u0430 \u2014 \u0440\u0430\u0437\u044A\u0435\u0434\u0438\u043D\u044F\u0442\u044C \u043D\u0435\u0447\u0435\u0433\u043E." };
  }
  let restored;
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
function emptyCell(id, r, c) {
  return { id, r, c, rowspan: 1, colspan: 1, text: "", header: false, align: null, mergedFrom: [] };
}
function appendRow(table) {
  if (table.rows + 1 > MAX_ROWS || (table.rows + 1) * table.columns > MAX_GRID_CELLS) {
    return { ok: false, code: "size", message: `\u0432 \u0442\u0430\u0431\u043B\u0438\u0446\u0435 \u043C\u043E\u0436\u0435\u0442 \u0431\u044B\u0442\u044C \u043D\u0435 \u0431\u043E\u043B\u044C\u0448\u0435 ${MAX_ROWS} \u0441\u0442\u0440\u043E\u043A \u0438 ${MAX_GRID_CELLS} \u043F\u043E\u0437\u0438\u0446\u0438\u0439.` };
  }
  const used = allIds(table);
  const added = Array.from({ length: table.columns }, (_, c) => {
    const id = freshId("c", used);
    used.add(id);
    return emptyCell(id, table.rows, c);
  });
  return checked({ ...table, rows: table.rows + 1, cells: [...table.cells, ...added].sort(byReadingOrder) });
}
function appendColumn(table) {
  if (table.columns + 1 > MAX_COLUMNS || table.rows * (table.columns + 1) > MAX_GRID_CELLS) {
    return { ok: false, code: "size", message: `\u0432 \u0442\u0430\u0431\u043B\u0438\u0446\u0435 \u043C\u043E\u0436\u0435\u0442 \u0431\u044B\u0442\u044C \u043D\u0435 \u0431\u043E\u043B\u044C\u0448\u0435 ${MAX_COLUMNS} \u0441\u0442\u043E\u043B\u0431\u0446\u043E\u0432 \u0438 ${MAX_GRID_CELLS} \u043F\u043E\u0437\u0438\u0446\u0438\u0439.` };
  }
  const used = allIds(table);
  const added = Array.from({ length: table.rows }, (_, r) => {
    const id = freshId("c", used);
    used.add(id);
    return emptyCell(id, r, table.columns);
  });
  return checked({ ...table, columns: table.columns + 1, cells: [...table.cells, ...added].sort(byReadingOrder) });
}
function intersects(cell, rect) {
  return cell.r < rect.bottom && cell.r + cell.rowspan > rect.top && cell.c < rect.right && cell.c + cell.colspan > rect.left;
}
function selectionOf(table, a, b) {
  let rect = {
    top: Math.min(a.r, b.r),
    left: Math.min(a.c, b.c),
    bottom: Math.max(a.r, b.r) + 1,
    right: Math.max(a.c, b.c) + 1
  };
  for (; ; ) {
    const touched = table.cells.filter((cell) => intersects(cell, rect));
    const next = {
      top: Math.min(rect.top, ...touched.map((c) => c.r)),
      left: Math.min(rect.left, ...touched.map((c) => c.c)),
      bottom: Math.max(rect.bottom, ...touched.map((c) => c.r + c.rowspan)),
      right: Math.max(rect.right, ...touched.map((c) => c.c + c.colspan))
    };
    if (next.top === rect.top && next.left === rect.left && next.bottom === rect.bottom && next.right === rect.right) {
      return { rect, cells: touched };
    }
    rect = next;
  }
}
function fromMarkdownTable(table) {
  const columns = table.header.length;
  const grid = [table.header, ...table.rows];
  const rows = grid.length;
  if (columns > MAX_COLUMNS) {
    return { ok: false, message: `\u0412 \u0442\u0430\u0431\u043B\u0438\u0446\u0435 ${columns} \u0441\u0442\u043E\u043B\u0431\u0446\u043E\u0432, \u0430 \u0432 \u0442\u0430\u0431\u043B\u0438\u0446\u0435 \u0441 \u043E\u0431\u044A\u0435\u0434\u0438\u043D\u0435\u043D\u0438\u0435\u043C \u0438\u0445 \u043C\u043E\u0436\u0435\u0442 \u0431\u044B\u0442\u044C \u043D\u0435 \u0431\u043E\u043B\u044C\u0448\u0435 ${MAX_COLUMNS}.` };
  }
  if (rows > MAX_ROWS) {
    return { ok: false, message: `\u0412 \u0442\u0430\u0431\u043B\u0438\u0446\u0435 ${rows} \u0441\u0442\u0440\u043E\u043A, \u0430 \u0432 \u0442\u0430\u0431\u043B\u0438\u0446\u0435 \u0441 \u043E\u0431\u044A\u0435\u0434\u0438\u043D\u0435\u043D\u0438\u0435\u043C \u0438\u0445 \u043C\u043E\u0436\u0435\u0442 \u0431\u044B\u0442\u044C \u043D\u0435 \u0431\u043E\u043B\u044C\u0448\u0435 ${MAX_ROWS}.` };
  }
  if (rows * columns > MAX_GRID_CELLS) {
    return { ok: false, message: `\u0422\u0430\u0431\u043B\u0438\u0446\u0430 ${rows} \xD7 ${columns} \u0431\u043E\u043B\u044C\u0448\u0435 \u0434\u043E\u043F\u0443\u0441\u0442\u0438\u043C\u044B\u0445 ${MAX_GRID_CELLS} \u044F\u0447\u0435\u0435\u043A.` };
  }
  const cells = [];
  for (let r = 0; r < rows; r += 1) {
    for (let c = 0; c < columns; c += 1) {
      const text = grid[r]?.[c] ?? "";
      const where = r === 0 ? `\u0437\u0430\u0433\u043E\u043B\u043E\u0432\u043A\u0435, \u0441\u0442\u043E\u043B\u0431\u0435\u0446 ${c + 1}` : `\u0441\u0442\u0440\u043E\u043A\u0435 ${r}, \u0441\u0442\u043E\u043B\u0431\u0435\u0446 ${c + 1}`;
      if ([...text].length > MAX_TEXT_CHARS) {
        return { ok: false, message: `\u0422\u0435\u043A\u0441\u0442 \u0432 ${where} \u0434\u043B\u0438\u043D\u043D\u0435\u0435 ${MAX_TEXT_CHARS} \u0441\u0438\u043C\u0432\u043E\u043B\u043E\u0432.` };
      }
      if (CONTROL_RE.test(text)) {
        return { ok: false, message: `\u0412 ${where} \u0435\u0441\u0442\u044C \u0442\u0430\u0431\u0443\u043B\u044F\u0446\u0438\u044F \u0438\u043B\u0438 \u0434\u0440\u0443\u0433\u043E\u0439 \u0443\u043F\u0440\u0430\u0432\u043B\u044F\u044E\u0449\u0438\u0439 \u0441\u0438\u043C\u0432\u043E\u043B \u2014 \u0437\u0430\u043C\u0435\u043D\u0438\u0442\u0435 \u0435\u0433\u043E \u043F\u0440\u043E\u0431\u0435\u043B\u043E\u043C.` };
      }
      const link = WIKILINK_RE.exec(text);
      if (link) {
        return {
          ok: false,
          message: `\u0412 ${where} \u0435\u0441\u0442\u044C WikiLink ${link[0]}: \u0432 \u0442\u0430\u0431\u043B\u0438\u0446\u0435 \u0441 \u043E\u0431\u044A\u0435\u0434\u0438\u043D\u0435\u043D\u0438\u0435\u043C \u0441\u0441\u044B\u043B\u043A\u0438 \u043D\u0435 \u0440\u0430\u0431\u043E\u0442\u0430\u044E\u0442 \u2014 \u0441\u0441\u044B\u043B\u043A\u0430 \u0438 \u043E\u0431\u0440\u0430\u0442\u043D\u0430\u044F \u0441\u0441\u044B\u043B\u043A\u0430 \u0434\u043E\u043A\u0443\u043C\u0435\u043D\u0442\u0430 \u043F\u0440\u043E\u043F\u0430\u043B\u0438 \u0431\u044B. \u041E\u0441\u0442\u0430\u0432\u044C\u0442\u0435 \u0442\u0430\u0431\u043B\u0438\u0446\u0443 Markdown \u0438\u043B\u0438 \u043F\u0435\u0440\u0435\u043D\u0435\u0441\u0438\u0442\u0435 \u0441\u0441\u044B\u043B\u043A\u0443 \u0432 \u0442\u0435\u043A\u0441\u0442 \u043F\u043E\u0434 \u0442\u0430\u0431\u043B\u0438\u0446\u0435\u0439.`
        };
      }
      cells.push({ id: `r${r}c${c}`, r, c, rowspan: 1, colspan: 1, text, header: r === 0, align: table.align[c] ?? null, mergedFrom: [] });
    }
  }
  const converted = { rows, columns, cells };
  const problem = blockProblem(converted);
  if (problem) return { ok: false, message: `\u0411\u0435\u0437 \u043F\u043E\u0442\u0435\u0440\u044C \u043F\u0440\u0435\u043E\u0431\u0440\u0430\u0437\u043E\u0432\u0430\u0442\u044C \u043D\u0435\u043B\u044C\u0437\u044F: ${problem}` };
  return { ok: true, table: converted };
}
var FENCE_RE = /^(`{3,}|~{3,})(.*)$/;
function findStructuredBlocks(text) {
  const lines = [];
  let at = 0;
  for (; ; ) {
    const newline = text.indexOf("\n", at);
    const end = newline === -1 ? text.length : newline;
    lines.push({ text: text.slice(at, end).replace(/\r$/, ""), start: at, end });
    if (newline === -1) break;
    at = newline + 1;
  }
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const indent = /^ {0,3}/.exec(line.text)?.[0] ?? "";
    const open = FENCE_RE.exec(line.text.slice(indent.length));
    if (!open || open[1]?.startsWith("`") && open[2]?.includes("`")) {
      i += 1;
      continue;
    }
    const fence = open[1];
    const info = (open[2] ?? "").trim();
    let close = i + 1;
    for (; close < lines.length; close += 1) {
      const candidate = lines[close].text;
      const lead = /^ {0,3}/.exec(candidate)?.[0].length ?? 0;
      const rest = candidate.slice(lead);
      const run = /^(`{3,}|~{3,})\s*$/.exec(rest);
      if (run && run[1]?.[0] === fence[0] && (run[1]?.length ?? 0) >= fence.length) break;
    }
    const closed = close < lines.length;
    if (info.split(/\s+/)[0] === FENCE_LANGUAGE) {
      const inner = lines.slice(i + 1, close).map((l) => {
        const lead = /^ */.exec(l.text)?.[0].length ?? 0;
        return `${l.text.slice(Math.min(lead, indent.length))}
`;
      });
      blocks.push({
        start: line.start,
        end: closed ? lines[close].end : text.length,
        fence,
        info,
        indent,
        content: inner.join(""),
        closed
      });
    }
    i = close + 1;
  }
  return blocks;
}
function findStructuredBlockAt(text, caret) {
  return findStructuredBlocks(text).find((block) => caret >= block.start && caret <= block.end) ?? null;
}
function blockSource(block, table) {
  const json = serializeStructuredTable(table).split("\n").map((line) => `${block.indent}${line}`).join("\n");
  return `${block.indent}${block.fence}${block.info}
${json}
${block.indent}${block.fence}`;
}
function replaceStructuredBlock(text, block, table) {
  return text.slice(0, block.start) + blockSource(block, table) + text.slice(block.end);
}

// ../../../../tip/frontend/src/lib/markdownTable.ts
function splitLines(text) {
  const lines = [];
  let start = 0;
  for (; ; ) {
    const newline = text.indexOf("\n", start);
    const end = newline === -1 ? text.length : newline;
    lines.push({ text: text.slice(start, end).replace(/\r$/, ""), start, end });
    if (newline === -1) return lines;
    start = newline + 1;
  }
}
function indentOf(line) {
  let width = 0;
  for (const ch of line) {
    if (ch === " ") width += 1;
    else if (ch === "	") width += 4 - width % 4;
    else break;
  }
  return width;
}
var FENCE = /^(`{3,}|~{3,})/;
var THEMATIC_BREAK = /^([*\-_])(?:[ \t]*\1){2,}[ \t]*$/;
var LIST_ITEM = /^(?:[*+-]|\d{1,9}[.)])(?:[ \t]|$)/;
var HEADING = /^#{1,6}(?:[ \t]|$)/;
function startsBlock(content) {
  return FENCE.test(content) || content.startsWith(">") || THEMATIC_BREAK.test(content) || LIST_ITEM.test(content) || HEADING.test(content);
}
function escapedSplit(line) {
  const result = [];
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
function rowCells(line) {
  const cells = escapedSplit(line.trim());
  if (cells.length > 0 && cells[0] === "") cells.shift();
  if (cells.length > 0 && cells[cells.length - 1] === "") cells.pop();
  return cells.map((cell) => cell.trim());
}
function delimiterAligns(line) {
  const text = line.trim();
  if (text.length < 2 || !/^[-:|][-:|\s]*$/.test(text)) return null;
  if (text[0] === "-" && /\s/.test(text[1] ?? "")) return null;
  const columns = text.split("|");
  const aligns = [];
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
function normalize(header, body, align) {
  const columns = body.reduce((widest, row) => Math.max(widest, row.length), header.length);
  const pad = (row) => Array.from({ length: columns }, (_, i) => row[i] ?? "");
  return {
    header: pad(header),
    rows: body.map(pad),
    align: Array.from({ length: columns }, (_, i) => align[i] ?? null)
  };
}
function tableAt(lines, index) {
  const head = lines[index];
  const delimiter = lines[index + 1];
  if (!head || !delimiter) return null;
  if (indentOf(head.text) >= 4 || indentOf(delimiter.text) >= 4) return null;
  if (!head.text.includes("|")) return null;
  const align = delimiterAligns(delimiter.text);
  if (!align) return null;
  const header = rowCells(head.text);
  if (header.length === 0 || header.length !== align.length) return null;
  const body = [];
  let next = index + 2;
  let end = delimiter.end;
  for (; next < lines.length; next += 1) {
    const line = lines[next];
    if (!line.text.trim() || indentOf(line.text) >= 4) break;
    if (startsBlock(line.text.trimStart())) break;
    body.push(rowCells(line.text));
    end = line.end;
  }
  return { location: { start: head.start, end, table: normalize(header, body, align) }, next };
}
function findTables(text) {
  const lines = splitLines(text);
  const tables = [];
  let fence = null;
  let i = 0;
  while (i < lines.length) {
    const line = lines[i].text;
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
      fence = { char: open[1][0], size: open[1].length };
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
function parseTable(source) {
  const tables = findTables(source.trim());
  return tables.length === 1 ? tables[0].table : null;
}
// Annotate the CommonJS export names for ESM import in node:
0 && (module.exports = {
  FENCE_LANGUAGE,
  MAX_BLOCK_BYTES,
  MAX_COLUMNS,
  MAX_GRID_CELLS,
  MAX_NESTING,
  MAX_ROWS,
  MAX_SPAN,
  MAX_TEXT_CHARS,
  SCHEMA,
  appendColumn,
  appendRow,
  blockProblem,
  blockSource,
  cellById,
  findGfmTables,
  findStructuredBlockAt,
  findStructuredBlocks,
  fromMarkdownTable,
  joinTexts,
  mergeCells,
  mergedTextEdited,
  ownerAt,
  parseGfm,
  parseStructuredTable,
  position,
  replaceStructuredBlock,
  selectionOf,
  serializeStructuredTable,
  setCellText,
  structuredBlock,
  unmergeCell
});
