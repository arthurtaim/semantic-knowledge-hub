import { describe, expect, it } from "vitest";
import vectorsSource from "../../../fixtures/m12_governance/tables/vectors.json?raw";
import { parseTable } from "../lib/markdownTable";
import {
  MAX_BLOCK_BYTES,
  MAX_NESTING,
  MAX_COLUMNS,
  MAX_GRID_CELLS,
  MAX_ROWS,
  MAX_SPAN,
  MAX_TEXT_CHARS,
  appendColumn,
  appendRow,
  blockProblem,
  findStructuredBlockAt,
  findStructuredBlocks,
  fromMarkdownTable,
  mergeCells,
  mergedTextEdited,
  parseStructuredTable,
  replaceStructuredBlock,
  selectionOf,
  serializeStructuredTable,
  setCellText,
  structuredBlock,
  unmergeCell,
  type StructuredTable,
} from "../lib/structuredTable";

/*
 * The frontend model of `skh-table/1` (docs/ADR_M12_STRUCTURED_TABLES.md) mirrors the server's validator, canonical
 * serialization and merge / unmerge: the vectors in fixtures/m12_governance/tables/vectors.json are shared with
 * backend/tests/test_structured_table.py, so both give exactly the same results. Synthetic data only.
 */

interface Step {
  op: "merge" | "unmerge" | "set_text";
  ids?: string[];
  id?: string;
  keep_text?: boolean;
  text?: string;
}
interface Vectors {
  limits: Record<string, number>;
  valid: { name: string; source: string; canonical: string }[];
  invalid: { name: string; source: string; code: string; message?: string }[];
  operations: { name: string; source: string; steps: Step[]; result?: string; error?: string }[];
}
const vectors = JSON.parse(vectorsSource) as Vectors;

function parsed(source: string): StructuredTable {
  const result = parseStructuredTable(source);
  if (!result.ok) throw new Error(`${result.code}: ${result.message}`);
  return result.table;
}

describe("skh-table/1: the shared vectors", () => {
  it("has the same limits as the server", () => {
    expect(vectors.limits).toEqual({
      max_span: MAX_SPAN,
      max_rows: MAX_ROWS,
      max_columns: MAX_COLUMNS,
      max_grid_cells: MAX_GRID_CELLS,
      max_text_chars: MAX_TEXT_CHARS,
      max_block_bytes: MAX_BLOCK_BYTES,
      max_nesting: MAX_NESTING,
    });
  });

  it.each(vectors.valid.map((c) => [c.name, c] as const))("valid %s → its canonical form, a fixed point", (_, c) => {
    expect(serializeStructuredTable(parsed(c.source))).toBe(c.canonical);
    expect(serializeStructuredTable(parsed(c.canonical))).toBe(c.canonical);
  });

  it.each(vectors.invalid.map((c) => [c.name, c] as const))("invalid %s → its code and a Russian message", (_, c) => {
    const result = parseStructuredTable(c.source);
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.code).toBe(c.code);
    expect(result.message).toMatch(/[а-я]/i);
    // DEF-M12-002/021: an echoed value is escaped and cut exactly as on the server
    if (c.message !== undefined) expect(result.message).toBe(c.message);
  });

  it.each(vectors.operations.map((c) => [c.name, c] as const))("operation %s", (_, c) => {
    let table = parsed(c.source);
    for (const step of c.steps) {
      if (step.op === "set_text") {
        table = setCellText(table, step.id as string, step.text as string);
        continue;
      }
      const result = step.op === "merge" ? mergeCells(table, step.ids as string[]) : unmergeCell(table, step.id as string, step.keep_text ?? false);
      if (!result.ok) {
        expect(c.error).toBe(result.code);
        expect(result.message).toMatch(/[а-я]/i);
        return;
      }
      table = result.table;
    }
    expect(c.error).toBeUndefined();
    expect(serializeStructuredTable(table)).toBe(c.result);
    expect(parseStructuredTable(serializeStructuredTable(table)).ok).toBe(true);
  });

  it("refuses a block over the byte limit before parsing it", () => {
    const source = `{"schema":"skh-table/1","rows":1,"columns":1,"cells":[${" ".repeat(MAX_BLOCK_BYTES)}]}`;
    const result = parseStructuredTable(source);
    expect(result.ok ? "" : result.code).toBe("too_large");
  });
});

const V1 = vectors.valid.find((c) => c.name === "fixture_one_line")?.canonical as string;
const T3 = vectors.operations.find((c) => c.name === "merge_block_skips_empty_text")?.source as string;

describe("skh-table/1: merge and unmerge never lose text (M12-G4-05)", () => {
  it("merge keeps the originals; unmerge restores texts and coordinates byte for byte", () => {
    const table = parsed(V1);
    const merged = mergeCells(table, ["b", "c", "d", "e"]);
    expect(merged.ok).toBe(true);
    if (!merged.ok) return;
    const cell = merged.table.cells.find((c) => c.id === "m1");
    expect(cell && [cell.r, cell.c, cell.rowspan, cell.colspan]).toEqual([1, 1, 2, 2]);
    expect(cell?.text).toBe("Частота Ежедневно Идентификатор process_id");
    expect(cell?.mergedFrom.map((o) => [o.id, o.r, o.c, o.text])).toEqual([
      ["b", 1, 1, "Частота"],
      ["c", 1, 2, "Ежедневно"],
      ["d", 2, 1, "Идентификатор"],
      ["e", 2, 2, "process_id"],
    ]);
    expect(cell && mergedTextEdited(cell)).toBe(false);
    const back = unmergeCell(merged.table, "m1");
    expect(back.ok && serializeStructuredTable(back.table)).toBe(V1);
  });

  it("an edited merged text is reported, restored originals or kept text are an explicit choice", () => {
    const merged = mergeCells(parsed(T3), ["p", "q", "s", "t"]);
    if (!merged.ok) throw new Error(merged.message);
    const edited = setCellText(merged.table, "m1", "новый текст");
    const cell = edited.cells.find((c) => c.id === "m1");
    expect(cell && mergedTextEdited(cell)).toBe(true);
    const restored = unmergeCell(edited, "m1");
    expect(restored.ok && serializeStructuredTable(restored.table)).toBe(T3);
    const kept = unmergeCell(edited, "m1", true);
    expect(kept.ok && kept.table.cells.slice(0, 4).map((c) => c.text)).toEqual(["новый текст", "", "", ""]);
  });

  it("operations are pure", () => {
    const table = parsed(V1);
    mergeCells(table, ["b", "d"]);
    unmergeCell(table, "a");
    setCellText(table, "b", "другое");
    expect(serializeStructuredTable(table)).toBe(V1);
  });

  it("refuses a merge over 20 rows", () => {
    const cells = Array.from({ length: 21 }, (_, r) => ({ id: `r${r}`, r, c: 0, rowspan: 1, colspan: 1, text: String(r) }));
    const table = parsed(JSON.stringify({ schema: "skh-table/1", rows: 21, columns: 1, cells }));
    const over = mergeCells(table, cells.map((c) => c.id));
    expect(over.ok ? "" : over.code).toBe("span_limit");
    expect(mergeCells(table, cells.slice(0, 20).map((c) => c.id)).ok).toBe(true);
  });
});

describe("skh-table/1: selection of adjacent cells", () => {
  it("grows a rectangle until it holds every cell it touches", () => {
    const table = parsed(V1); // «a» spans rows 2–3 of column 1
    const selection = selectionOf(table, { r: 1, c: 0 }, { r: 1, c: 1 });
    expect(selection.rect).toEqual({ top: 1, left: 0, bottom: 3, right: 2 });
    expect(selection.cells.map((c) => c.id)).toEqual(["a", "b", "d"]);
    const header = selectionOf(table, { r: 0, c: 1 }, { r: 0, c: 2 });
    expect(header.cells.map((c) => c.id)).toEqual(["h1", "h2"]);
  });

  it("appends a row or a column of empty cells with fresh ids", () => {
    const table = parsed(V1);
    const row = appendRow(table);
    expect(row.ok && [row.table.rows, row.table.cells.slice(-3).map((c) => [c.id, c.r, c.c, c.text])]).toEqual([
      4,
      [
        ["c1", 3, 0, ""],
        ["c2", 3, 1, ""],
        ["c3", 3, 2, ""],
      ],
    ]);
    const column = appendColumn(table);
    expect(column.ok && column.table.columns).toBe(4);
    expect(column.ok && parseStructuredTable(serializeStructuredTable(column.table)).ok).toBe(true);
  });
});

describe("skh-table/1 in Markdown text", () => {
  const doc = (block: string) => `# Документ\n\nАбзац.\n\n${block}\n\nПосле.\n`;

  it("finds a block only under a fence whose first info word is exactly skh-table (M12-G4-02)", () => {
    const text = [
      "```skh-table",
      V1,
      "```",
      "",
      "```json",
      V1,
      "```",
      "",
      "~~~skh-table extra",
      V1,
      "~~~",
      "",
      "    ```skh-table",
      "",
      "```SKH-TABLE",
      V1,
      "```",
    ].join("\n");
    const blocks = findStructuredBlocks(text);
    expect(blocks.map((b) => [b.fence, b.info])).toEqual([
      ["```", "skh-table"],
      ["~~~", "skh-table extra"],
    ]);
    expect(blocks[0]?.content).toBe(`${V1}\n`);
    expect(text.slice(blocks[0]?.start, blocks[0]?.end)).toBe(`\`\`\`skh-table\n${V1}\n\`\`\``);
  });

  it("the block under the caret; a GFM table or prose is not one", () => {
    const text = doc(structuredBlock(parsed(V1)));
    const at = text.indexOf("Модуль A");
    expect(findStructuredBlockAt(text, at)?.content).toBe(`${V1}\n`);
    expect(findStructuredBlockAt(text, text.indexOf("Абзац"))).toBeNull();
  });

  it("an unclosed fence runs to the end of the text, as the server parses it", () => {
    const text = `# Д\n\n\`\`\`skh-table\n${V1}\n`;
    const [block] = findStructuredBlocks(text);
    expect(block?.end).toBe(text.length);
    expect(block?.closed).toBe(false);
  });

  it("replacing a block changes only its lines and keeps its fence and indentation (M12-G4-01)", () => {
    const gfm = "| Поле | Описание |\n| :--- | ---: |\n| id | Ключ **записи** |";
    const text = `# Д\n\n${gfm}\n\n- пункт\n\n  ~~~~skh-table\n  ${V1.replace(/\n/g, "\n  ")}\n  ~~~~\n\nКонец.\n`;
    const [block] = findStructuredBlocks(text);
    if (!block) throw new Error("no block");
    const merged = mergeCells(parsed(block.content), ["b", "d"]);
    if (!merged.ok) throw new Error(merged.message);
    const next = replaceStructuredBlock(text, block, merged.table);
    expect(next.startsWith(`# Д\n\n${gfm}\n\n- пункт\n\n  ~~~~skh-table\n  {"schema"`)).toBe(true);
    expect(next.endsWith("\n  ]}\n  ~~~~\n\nКонец.\n")).toBe(true);
    const [again] = findStructuredBlocks(next);
    expect(again && serializeStructuredTable(parsed(again.content))).toBe(serializeStructuredTable(merged.table));
  });
});

describe("GFM → skh-table conversion", () => {
  it("keeps every text, the header row and the column alignment", () => {
    const gfm = parseTable("| Поле | Описание |\n| :--- | ---: |\n| id | Ключ **записи** |\n| a \\| b | `x` |");
    if (!gfm) throw new Error("no table");
    const result = fromMarkdownTable(gfm);
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(serializeStructuredTable(result.table)).toBe(
      [
        '{"schema":"skh-table/1","rows":3,"columns":2,"cells":[',
        '{"id":"r0c0","r":0,"c":0,"rowspan":1,"colspan":1,"header":true,"align":"left","text":"Поле"},',
        '{"id":"r0c1","r":0,"c":1,"rowspan":1,"colspan":1,"header":true,"align":"right","text":"Описание"},',
        '{"id":"r1c0","r":1,"c":0,"rowspan":1,"colspan":1,"align":"left","text":"id"},',
        '{"id":"r1c1","r":1,"c":1,"rowspan":1,"colspan":1,"align":"right","text":"Ключ **записи**"},',
        '{"id":"r2c0","r":2,"c":0,"rowspan":1,"colspan":1,"align":"left","text":"a | b"},',
        '{"id":"r2c1","r":2,"c":1,"rowspan":1,"colspan":1,"align":"right","text":"`x`"}',
        "]}",
      ].join("\n"),
    );
  });

  it("explains why a table cannot be converted without loss", () => {
    const wide = { header: Array.from({ length: 21 }, (_, i) => `c${i}`), rows: [], align: Array.from({ length: 21 }, () => null) };
    const result = fromMarkdownTable(wide);
    expect(result.ok ? "" : result.message).toMatch(/21 столб.*не больше 20/);
    const tab = fromMarkdownTable({ header: ["a\tb"], rows: [], align: [null] });
    expect(tab.ok ? "" : tab.message).toMatch(/табуляц/);
  });

  it("refuses a table whose block would be larger than 64 KB — never writes a block the server rejects (G4 review F2)", () => {
    const header = Array.from({ length: 10 }, (_, c) => `Поле ${c}`);
    const rows = Array.from({ length: 110 }, (_, r) => header.map((_, c) => `v${r}-${c}`));
    const result = fromMarkdownTable({ header, rows, align: header.map(() => null) });
    expect(result.ok ? "" : result.message).toMatch(/64 КБ/);
  });

  it("refuses a table with a WikiLink in a cell: the link and its backlink would be lost (G4 review F3)", () => {
    const result = fromMarkdownTable({ header: ["Документ", "Роль"], rows: [["[[SEM-ARCH-001]]", "архитектура"]], align: [null, null] });
    expect(result.ok ? "" : result.message).toMatch(/WikiLink.*\[\[SEM-ARCH-001\]\]/);
  });
});

describe("skh-table/1: every editor operation keeps the block within the format (G4 review F2)", () => {
  /** A 10-column table grown with «Строка в конец» until the next row would not fit. */
  function nearTheLimit(): StructuredTable {
    const header = Array.from({ length: 10 }, (_, c) => `Поле ${c}`.padEnd(40, "."));
    const start = fromMarkdownTable({ header, rows: [header.map((h) => h.replace("Поле", "Знач"))], align: header.map(() => null) });
    if (!start.ok) throw new Error(start.message);
    let table = start.table;
    for (;;) {
      const next = appendRow(table);
      if (!next.ok) {
        expect(next.code).toBe("too_large");
        expect(next.message).toMatch(/64 КБ/);
        return table;
      }
      expect(parseStructuredTable(serializeStructuredTable(next.table)).ok).toBe(true);
      table = next.table;
    }
  }

  it("«Строка в конец» / «Столбец в конец» stop before the block would be larger than 64 KB", () => {
    const table = nearTheLimit();
    expect(table.rows).toBeLessThan(MAX_ROWS); // the byte limit is reached long before the row limit
    const column = appendColumn(table);
    expect(column.ok ? "" : column.message).toMatch(/64 КБ/);
  });

  it("«Объединить» refuses a merge whose kept originals would push the block past 64 KB", () => {
    // the largest 10-column GFM table of 40-character texts that still converts: less than one such row (~1 KB) is left
    const header = Array.from({ length: 10 }, (_, c) => `Поле ${c}`);
    const convert = (n: number) =>
      fromMarkdownTable({
        header,
        rows: Array.from({ length: n }, (_, r) => header.map((_, c) => `${r}-${c}`.padEnd(40, "x"))),
        align: header.map(() => null),
      });
    let n = 1;
    while (convert(n + 1).ok) n += 1;
    const full = convert(n);
    if (!full.ok) throw new Error(full.message);
    // three rows of 10 texts merged: the merged text (~1.2 K characters) is added, the originals are kept
    const ids = full.table.cells.filter((c) => c.r >= 1 && c.r <= 3).map((c) => c.id);
    const merged = mergeCells(full.table, ids);
    expect(merged.ok ? "" : merged.message).toMatch(/64 КБ/);
  });

  it("names the problem of a table the dialog holds — a cell text over the limit", () => {
    const table = parsed(V1);
    expect(blockProblem(table)).toBeNull();
    expect(blockProblem(setCellText(table, "b", "x".repeat(MAX_TEXT_CHARS + 1)))).toMatch(/длиннее 1000 символов/);
  });
});
