import { describe, expect, it } from "vitest";
import { blockInsertion } from "../lib/markdownEdit";
import {
  emptyTable,
  findTableAt,
  findTables,
  insertColumn,
  insertRow,
  parseTable,
  removeColumn,
  removeRow,
  serializeTable,
  setCell,
  setColumnAlign,
  type MarkdownTable,
} from "../lib/markdownTable";

/*
 * GFM pipe tables in the Markdown source (lib/markdownTable.ts): the rules of the server's renderer (markdown-it
 * GFM tables) — header + delimiter with the same number of cells, `\|` inside a cell, rows until a blank line or
 * another block, nothing inside a fenced code block.
 */

const TABLE = "| Поле | Тип | Описание |\n| :--- | :---: | ---: |\n| id | `string` | Ключ **записи** |\n| a \\| b | int |  |";

describe("parse", () => {
  it("reads the header, body cells and the alignment of every column", () => {
    expect(parseTable(TABLE)).toEqual({
      header: ["Поле", "Тип", "Описание"],
      rows: [
        ["id", "`string`", "Ключ **записи**"],
        ["a | b", "int", ""],
      ],
      align: ["left", "center", "right"],
    });
  });

  it("reads a column without alignment as null and accepts tables without outer pipes", () => {
    expect(parseTable("a | b\n--- | ---:\n1 | 2")).toEqual({ header: ["a", "b"], rows: [["1", "2"]], align: [null, "right"] });
  });

  it("pads short rows and keeps extra cells by widening the table (no text is dropped)", () => {
    expect(parseTable("| a | b |\n| - | - |\n| 1 |\n| 1 | 2 | 3 |")).toEqual({
      header: ["a", "b", ""],
      rows: [
        ["1", "", ""],
        ["1", "2", "3"],
      ],
      align: [null, null, null],
    });
  });

  it("is not a table when the delimiter has another number of cells, or there is no delimiter", () => {
    expect(parseTable("| a | b |\n| --- |\n| 1 | 2 |")).toBeNull();
    expect(parseTable("| a | b |\n| 1 | 2 |")).toBeNull();
    expect(parseTable("a\n---")).toBeNull(); // a setext heading, not a table
  });

  it("ends the body at a blank line or another block; a line without pipes is still a row (GFM)", () => {
    const text = "| a |\n| - |\n| 1 |\nтекст\n## Раздел\n| b |";
    expect(findTables(text).map((t) => t.table.rows)).toEqual([[["1"], ["текст"]]]);
    expect(findTables("| a |\n| - |\n| 1 |\n\nабзац")[0]?.table.rows).toEqual([["1"]]);
    expect(findTables("| a |\n| - |\n| 1 |\n- пункт")[0]?.table.rows).toEqual([["1"]]);
  });

  it("ignores tables inside fenced code blocks and indented code", () => {
    expect(findTables("```\n| a |\n| - |\n```\n\n    | b |\n    | - |")).toEqual([]);
    expect(findTables("~~~md\n| a |\n| - |\n~~~\n| c |\n| - |")).toHaveLength(1);
  });
});

describe("serialize", () => {
  it("writes pipes, the delimiter with alignment and pads columns for readability", () => {
    const table: MarkdownTable = { header: ["Поле", "Тип"], rows: [["id", "int"]], align: ["center", "right"] };
    expect(serializeTable(table)).toBe("| Поле | Тип |\n| :--: | --: |\n| id   | int |");
  });

  it("escapes a pipe in a cell, turns line breaks into spaces and keeps inline Markdown verbatim", () => {
    const table: MarkdownTable = { header: ["x"], rows: [["a | b"], ["первая\nвторая"], ["**жирный** [[SEM-ARCH-001|Арх]]"]], align: [null] };
    const out = serializeTable(table);
    expect(out.split("\n")[2]).toBe(`| ${"a \\| b".padEnd(30)} |`);
    expect(out).toContain("| первая вторая ");
    expect(out).toContain("**жирный** [[SEM-ARCH-001\\|Арх]]");
    // read back: the same cells
    expect(parseTable(out)?.rows).toEqual([["a | b"], ["первая вторая"], ["**жирный** [[SEM-ARCH-001|Арх]]"]]);
  });

  it("round-trips an unchanged table: the same cells and alignments", () => {
    const parsed = parseTable(TABLE) as MarkdownTable;
    expect(parseTable(serializeTable(parsed))).toEqual(parsed);
    // a backslash before a pipe the author typed survives as well
    const tricky: MarkdownTable = { header: ["C:\\", "a\\|b"], rows: [["\\", "x"]], align: [null, "left"] };
    expect(parseTable(serializeTable(tricky))).toEqual(tricky);
  });

  it("does not pad a very long cell's column beyond 30 characters", () => {
    const long = "д".repeat(80);
    const out = serializeTable({ header: ["a"], rows: [[long], ["b"]], align: [null] });
    expect(out.split("\n")[3]).toBe(`| b${" ".repeat(29)} |`);
  });
});

describe("the table around the caret", () => {
  const text = `Вступление.\n\n${TABLE}\n\nМежду таблицами.\n\n| x | y |\n|---|---|\n| 1 | 2 |\n\nКонец.`;

  it("finds the table whose lines contain the caret, from the header start to the end of the last row", () => {
    const start = text.indexOf("| Поле");
    const location = findTableAt(text, text.indexOf("Ключ"));
    expect(location?.start).toBe(start);
    expect(location?.end).toBe(start + TABLE.length);
    expect(text.slice(location?.start, location?.end)).toBe(TABLE);
    // the edges belong to the table
    expect(findTableAt(text, start)?.start).toBe(start);
    expect(findTableAt(text, start + TABLE.length)?.start).toBe(start);
  });

  it("tells two tables apart and returns nothing outside them", () => {
    expect(findTableAt(text, text.indexOf("| 1 | 2"))?.table.header).toEqual(["x", "y"]);
    expect(findTableAt(text, text.indexOf("Между"))).toBeNull();
    expect(findTableAt(text, 0)).toBeNull();
    expect(findTableAt(text, text.length)).toBeNull();
    expect(findTables(text)).toHaveLength(2);
  });
});

describe("structure edits", () => {
  const base = emptyTable();

  it("starts a new table with a header and 2 rows × 3 columns", () => {
    expect(base.header).toEqual(["Столбец 1", "Столбец 2", "Столбец 3"]);
    expect(base.rows).toEqual([
      ["", "", ""],
      ["", "", ""],
    ]);
    expect(base.align).toEqual([null, null, null]);
  });

  it("adds and removes rows and columns; the header row and the last column stay", () => {
    const filled = setCell(setCell(base, -1, 0, "Имя"), 0, 1, "x");
    expect(insertRow(filled, 0).rows[1]).toEqual(["", "x", ""]);
    expect(insertRow(filled, 2).rows).toHaveLength(3);
    expect(removeRow(filled, 0).rows).toEqual([["", "", ""]]);
    expect(removeRow(filled, -1)).toBe(filled);
    const wider = setColumnAlign(insertColumn(filled, 1), 1, "center");
    expect(wider.header).toEqual(["Имя", "", "Столбец 2", "Столбец 3"]);
    expect(wider.align).toEqual([null, "center", null, null]);
    expect(removeColumn(wider, 0).header).toEqual(["", "Столбец 2", "Столбец 3"]);
    const single: MarkdownTable = { header: ["a"], rows: [["1"]], align: [null] };
    expect(removeColumn(single, 0)).toBe(single);
  });

  it("inserts a new table block with blank lines around it, the caret right after the table", () => {
    const block = "| a |\n| - |";
    const middle = blockInsertion("Абзац один.Абзац два.", 11, 11, block);
    expect(middle).toEqual({ at: 11, insert: `\n\n${block}\n\n`, caret: 11 + 2 + block.length });
    const end = blockInsertion("Текст\n", 6, 6, block);
    expect(end.insert).toBe(`\n${block}\n`);
  });
});
