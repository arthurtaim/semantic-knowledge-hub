// M12-G4 audit: runs the esbuild bundle of tip/frontend/src/lib/structuredTable.ts on vectors written by pytest and
// prints the TS results as JSON (pure functions only; no DOM, no network).
"use strict";
const fs = require("fs");
const lib = require("./structuredTable.cjs");

const input = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const out = { parse: [], ops: [], blocks: [], convert: [] };

for (const src of input.parse) {
  let r;
  try {
    r = lib.parseStructuredTable(src);
  } catch (e) {
    out.parse.push({ crash: String(e) });
    continue;
  }
  if (r.ok) out.parse.push({ ok: true, canonical: lib.serializeStructuredTable(r.table) });
  else out.parse.push({ ok: false, code: r.code, message: r.message });
}

for (const op of input.ops) {
  const parsed = lib.parseStructuredTable(op.source);
  if (!parsed.ok) {
    out.ops.push({ error: "parse " + parsed.code });
    continue;
  }
  let r;
  if (op.kind === "merge") r = lib.mergeCells(parsed.table, op.ids);
  else r = lib.unmergeCell(parsed.table, op.id, op.keep);
  if (r.ok) out.ops.push({ ok: true, canonical: lib.serializeStructuredTable(r.table) });
  else out.ops.push({ ok: false, code: r.code });
}

for (const text of input.blocks) {
  out.blocks.push(lib.findStructuredBlocks(text).map((b) => b.content));
}

for (const src of input.convert) {
  const t = lib.parseGfm(src);
  if (!t) {
    out.convert.push({ ok: false, message: "GFM_NOT_PARSED" });
    continue;
  }
  const r = lib.fromMarkdownTable(t);
  out.convert.push(r.ok ? { ok: true, canonical: lib.serializeStructuredTable(r.table) } : { ok: false, message: r.message });
}

process.stdout.write(JSON.stringify(out));
