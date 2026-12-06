import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useRef, useState } from "react";
import { describe, expect, it } from "vitest";
import { MarkdownToolbar } from "../components/MarkdownToolbar";
import { SessionContext } from "../lib/session";
import { findStructuredBlocks, parseStructuredTable, serializeStructuredTable } from "../lib/structuredTable";
import { session } from "./fixtures";

/*
 * M12-G4 «Таблица с объединением ячеек» in the Markdown toolbar (components/StructuredTableDialog.tsx,
 * docs/ADR_M12_STRUCTURED_TABLES.md). With STRUCTURED_TABLES_ENABLED off nothing differs from the GFM editor; on, a
 * ```skh-table block opens the structured editor (select adjacent cells, «Объединить» / «Разъединить» with the reason
 * when disabled, undo / redo), and a GFM table converts only after the person sees «было / станет». Synthetic data.
 */

const V1 = [
  '{"schema":"skh-table/1","rows":3,"columns":3,"cells":[',
  '{"id":"h1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Параметр"},',
  '{"id":"h2","r":0,"c":2,"rowspan":1,"colspan":1,"header":true,"text":"Значение"},',
  '{"id":"a","r":1,"c":0,"rowspan":2,"colspan":1,"text":"Модуль A"},',
  '{"id":"b","r":1,"c":1,"rowspan":1,"colspan":1,"text":"Частота"},',
  '{"id":"c","r":1,"c":2,"rowspan":1,"colspan":1,"text":"Ежедневно"},',
  '{"id":"d","r":2,"c":1,"rowspan":1,"colspan":1,"text":"Идентификатор"},',
  '{"id":"e","r":2,"c":2,"rowspan":1,"colspan":1,"text":"process_id"}',
  "]}",
].join("\n");
const GFM = "| Поле | Описание |\n| :--- | ---: |\n| id | Ключ **записи** |\n| a \\| b | `x` |";
const BLOCK = `\`\`\`skh-table\n${V1}\n\`\`\``;
const DOC = `# Документ\n\nВступление.\n\n${GFM}\n\nМежду таблицами.\n\n${BLOCK}\n\nПосле таблиц.\n`;

function Harness({ initial, enabled = true }: { initial: string; enabled?: boolean }) {
  const [value, setValue] = useState(initial);
  const ref = useRef<HTMLTextAreaElement>(null);
  return (
    <SessionContext.Provider value={{ ...session, features: { ...session.features, structured_tables: enabled } }}>
      <MarkdownToolbar textareaRef={ref} value={value} onChange={setValue} />
      <label htmlFor="body">Текст</label>
      <textarea id="body" ref={ref} value={value} onChange={(event) => setValue(event.target.value)} />
    </SessionContext.Provider>
  );
}

const body = () => screen.getByRole("textbox", { name: "Текст" }) as HTMLTextAreaElement;
const dialog = () => screen.getByRole("dialog");
const button = (name: string | RegExp) => within(dialog()).getByRole("button", { name });
const cell = (name: RegExp) => within(dialog()).getByRole("gridcell", { name });
const cells = () => within(dialog()).getAllByRole("gridcell");
const description = (element: HTMLElement) =>
  (element.getAttribute("aria-describedby") ?? "")
    .split(" ")
    .map((id) => document.getElementById(id)?.textContent ?? "")
    .join(" ");

function caretAt(position: number) {
  act(() => {
    body().focus();
    body().setSelectionRange(position, position);
  });
}

async function openAt(text: string, user = userEvent.setup()) {
  caretAt(body().value.indexOf(text));
  await user.click(screen.getByRole("button", { name: "Таблица" }));
  return dialog();
}

/** The one skh-table block of the text, as a canonical string. */
function blockOf(text: string): string {
  const [block] = findStructuredBlocks(text);
  const parsed = parseStructuredTable(block?.content ?? "");
  if (!parsed.ok) throw new Error(parsed.message);
  return serializeStructuredTable(parsed.table);
}

describe("flag off (M12-G4-12): nothing changes", () => {
  it("the GFM editor offers no merge and no conversion; a skh-table block is not opened as a table", async () => {
    const user = userEvent.setup();
    render(<Harness initial={DOC} enabled={false} />);
    const box = await openAt("| id", user);
    expect(box).toHaveAccessibleName("Редактирование таблицы");
    expect(within(box).queryByRole("button", { name: /Преобразовать/ })).toBeNull();
    expect(within(box).queryByRole("button", { name: "Объединить" })).toBeNull();
    expect(within(box).getByText(/Объединять ячейки нельзя/)).toBeInTheDocument();
    await user.click(button("Отмена"));

    const other = await openAt("Модуль A", user);
    expect(other).toHaveAccessibleName("Новая таблица"); // the GFM editor, exactly as before M12-G4
    expect(within(other).queryByRole("grid")).toBeNull();
    await user.click(button("Отмена"));
    expect(body().value).toBe(DOC);
  });
});

describe("flag on: the structured editor", () => {
  it("merges two adjacent cells chosen with the mouse; the summary says the size and the text (M12-G4-05)", async () => {
    const user = userEvent.setup();
    render(<Harness initial={DOC} />);
    const box = await openAt("Модуль A", user);
    expect(box).toHaveAccessibleName("Таблица с объединением ячеек");
    expect(cells()).toHaveLength(7);

    await user.click(cell(/^Строка 2, столбец 2:/));
    expect(button("Объединить")).toBeDisabled();
    expect(description(button("Объединить"))).toMatch(/выделите соседние ячейки/);
    await user.keyboard("{Shift>}");
    await user.click(cell(/^Строка 3, столбец 2:/));
    await user.keyboard("{/Shift}");
    expect(button("Объединить")).toBeEnabled();
    expect(description(button("Объединить"))).toMatch(
      /Объединить 2 ячейки в одну ячейку 2 × 1 .*Текст станет: «Частота Идентификатор».*вернутся при «Разъединить»/,
    );

    await user.click(button("Объединить"));
    expect(cells()).toHaveLength(6);
    expect(cell(/^Строка 2, столбец 2, объединена 2 × 1: Частота Идентификатор$/)).toBeInTheDocument();
    expect(description(button("Разъединить"))).toMatch(/вернёт 2 ячейки с исходными текстами: «Частота», «Идентификатор»/);

    await user.click(button("Обновить таблицу"));
    const text = body().value;
    // M12-G4-01: everything outside the block — the GFM table included — is byte for byte the same
    const [block] = findStructuredBlocks(text);
    expect(text.slice(0, block?.start)).toBe(DOC.slice(0, DOC.indexOf(BLOCK)));
    expect(text.slice(block?.end)).toBe(DOC.slice(DOC.indexOf(BLOCK) + BLOCK.length));
    expect(text).toContain(GFM);
    const merged = parseStructuredTable(block?.content ?? "");
    expect(merged.ok && merged.table.cells.find((c) => c.id === "m1")?.mergedFrom.map((o) => o.text)).toEqual([
      "Частота",
      "Идентификатор",
    ]);
  });

  it("selects with the keyboard; Enter goes to the cell text", async () => {
    const user = userEvent.setup();
    render(<Harness initial={DOC} />);
    await openAt("Модуль A", user);
    await user.click(cell(/^Строка 2, столбец 2:/));
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    expect(within(dialog()).getAllByRole("gridcell", { selected: true }).map((c) => c.dataset.cellId)).toEqual(["b", "c"]);
    expect(button("Объединить")).toBeEnabled();
    await user.keyboard("{ArrowDown}");
    expect(cell(/^Строка 3, столбец 3:/)).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(within(dialog()).getByRole("textbox", { name: /Текст ячейки — строка 3, столбец 3/ })).toHaveFocus();
  });

  it("a header with a body cell, or one plain cell, cannot be merged / unmerged — and says why", async () => {
    const user = userEvent.setup();
    render(<Harness initial={DOC} />);
    await openAt("Модуль A", user);
    await user.click(cell(/^Строка 1, столбец 3, заголовок:/));
    await user.keyboard("{Shift>}");
    await user.click(cell(/^Строка 2, столбец 3:/));
    await user.keyboard("{/Shift}");
    expect(button("Объединить")).toBeDisabled();
    expect(description(button("Объединить"))).toMatch(/Объединить нельзя: нельзя объединить ячейки заголовка с обычными/);
    await user.click(cell(/^Строка 2, столбец 3:/));
    expect(button("Разъединить")).toBeDisabled();
    expect(description(button("Разъединить"))).toMatch(/Разъединить можно объединённую ячейку/);
  });

  it("unmerge restores the original cells; save → reopen → unmerge gives back the original block (M12-G4-05)", async () => {
    const user = userEvent.setup();
    render(<Harness initial={DOC} />);
    await openAt("Модуль A", user);
    await user.click(cell(/^Строка 2, столбец 2:/));
    await user.keyboard("{Shift>}");
    await user.click(cell(/^Строка 2, столбец 3:/));
    await user.keyboard("{/Shift}");
    await user.click(button("Объединить"));
    await user.click(button("Обновить таблицу"));
    expect(blockOf(body().value)).not.toBe(V1);

    await openAt("Частота Ежедневно", user); // reopen the saved block
    await user.click(cell(/объединена 1 × 2: Частота Ежедневно$/));
    await user.click(button("Разъединить"));
    expect(cell(/^Строка 2, столбец 2: Частота$/)).toBeInTheDocument();
    expect(cell(/^Строка 2, столбец 3: Ежедневно$/)).toBeInTheDocument();
    await user.click(button("Обновить таблицу"));
    expect(blockOf(body().value)).toBe(V1);
    expect(body().value).toBe(DOC);
  });

  it("undo / redo keep the dialog's history; typing into one cell is one step (M12-G4-06)", async () => {
    const user = userEvent.setup();
    render(<Harness initial={DOC} />);
    await openAt("Модуль A", user);
    expect(button("Отменить")).toBeDisabled();
    await user.click(cell(/^Строка 2, столбец 2:/));
    await user.keyboard("{Shift>}{ArrowDown}{/Shift}");
    await user.click(button("Объединить"));
    expect(cells()).toHaveLength(6);
    await user.click(button("Отменить"));
    expect(cells()).toHaveLength(7);
    await user.click(button("Повторить"));
    expect(cells()).toHaveLength(6);

    const field = within(dialog()).getByRole("textbox", { name: /Текст ячейки/ });
    await user.clear(field);
    await user.type(field, "Новый текст");
    expect(cell(/объединена 2 × 1: Новый текст$/)).toBeInTheDocument();
    await user.keyboard("{Control>}z{/Control}");
    expect(cell(/объединена 2 × 1: Частота Идентификатор$/)).toBeInTheDocument(); // the whole typing, one step
    await user.keyboard("{Control>}z{/Control}");
    expect(cells()).toHaveLength(7); // and the merge before it
    await user.keyboard("{Control>}{Shift>}z{/Shift}{/Control}");
    expect(cells()).toHaveLength(6);
    expect(button("Повторить")).toBeEnabled();
  });

  it("after editing a merged text, unmerge says what it restores and offers to keep the new text", async () => {
    const user = userEvent.setup();
    render(<Harness initial={DOC} />);
    await openAt("Модуль A", user);
    await user.click(cell(/^Строка 2, столбец 2:/));
    await user.keyboard("{Shift>}{ArrowDown}{/Shift}");
    await user.click(button("Объединить"));
    expect(within(dialog()).queryByRole("button", { name: "Разъединить, оставив текст" })).toBeNull();
    const field = within(dialog()).getByRole("textbox", { name: /Текст ячейки/ });
    await user.clear(field);
    await user.type(field, "Частота и ключ");
    expect(description(button("Разъединить"))).toMatch(
      /Текст ячейки изменён после объединения.*исходными текстами \(«Частота», «Идентификатор»\) — новый текст пропадёт/,
    );

    await user.click(button("Разъединить"));
    expect(cell(/^Строка 2, столбец 2: Частота$/)).toBeInTheDocument();
    await user.click(button("Отменить"));
    await user.click(cell(/объединена 2 × 1: Частота и ключ$/));
    await user.click(button("Разъединить, оставив текст"));
    expect(cell(/^Строка 2, столбец 2: Частота и ключ$/)).toBeInTheDocument();
    expect(cell(/^Строка 3, столбец 2: пусто$/)).toBeInTheDocument();
  });

  it("a table the server would refuse is not written: «Обновить таблицу» is disabled and says why (G4 review F2)", async () => {
    const user = userEvent.setup();
    render(<Harness initial={DOC} />);
    await openAt("Модуль A", user);
    await user.click(cell(/^Строка 2, столбец 3:/));
    const field = within(dialog()).getByRole("textbox", { name: /Текст ячейки/ });
    await user.clear(field);
    await user.click(field);
    await user.paste("x".repeat(1001));
    const apply = button("Обновить таблицу");
    expect(apply).toBeDisabled();
    expect(description(apply)).toMatch(/длиннее 1000 символов/);
    await user.click(button("Отменить"));
    await user.click(button("Отменить"));
    expect(button("Обновить таблицу")).toBeEnabled();
  });

  it("«Отмена» leaves the text untouched", async () => {
    const user = userEvent.setup();
    render(<Harness initial={DOC} />);
    await openAt("Модуль A", user);
    await user.click(cell(/^Строка 2, столбец 2:/));
    await user.keyboard("{Shift>}{ArrowDown}{/Shift}");
    await user.click(button("Объединить"));
    await user.click(button("Отмена"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(body().value).toBe(DOC);
  });

  it("a block the editor cannot read is not opened; the reason is shown", async () => {
    const user = userEvent.setup();
    const broken = DOC.replace('"rowspan":2', '"rowspan":0');
    render(<Harness initial={broken} />);
    const box = await openAt("Модуль A", user);
    expect(box).toHaveAccessibleName("Таблицу нельзя открыть в редакторе");
    expect(box).toHaveTextContent(/rowspan — целое число от 1 до 20/);
    await user.click(button("Закрыть"));
    expect(body().value).toBe(broken);
  });
});

describe("flag on: GFM → table with merged cells, only on an explicit choice", () => {
  it("shows before / after; «Отмена» keeps the GFM table byte for byte; «Преобразовать» then merge replaces it", async () => {
    const user = userEvent.setup();
    const doc = `# Документ\n\nВступление.\n\n${GFM}\n\nПосле таблицы.\n`;
    render(<Harness initial={doc} />);
    await openAt("| id", user);
    await user.click(button("Преобразовать в таблицу с объединением…"));
    const box = dialog();
    expect(box).toHaveAccessibleName("Преобразование таблицы");
    expect(within(box).getByText("Было: таблица Markdown").nextElementSibling?.textContent).toBe(GFM);
    expect(within(box).getByText("Станет: блок skh-table").parentElement).toHaveTextContent(/```skh-table/);
    await user.click(button("Отмена"));
    expect(body().value).toBe(doc);

    await openAt("| id", user);
    await user.click(button("Преобразовать в таблицу с объединением…"));
    await user.click(button("Преобразовать"));
    expect(cells()).toHaveLength(6);
    await user.click(cell(/^Строка 1, столбец 1, заголовок: Поле$/));
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    await user.click(button("Объединить"));
    await user.click(button("Обновить таблицу"));
    const text = body().value;
    expect(text).not.toContain(GFM);
    expect(text.startsWith("# Документ\n\nВступление.\n\n```skh-table\n")).toBe(true);
    expect(text.endsWith("\n```\n\nПосле таблицы.\n")).toBe(true);
    const block = parseStructuredTable(findStructuredBlocks(text)[0]?.content ?? "");
    expect(block.ok && block.table.cells.map((c) => c.text)).toEqual(["Поле Описание", "id", "Ключ **записи**", "a | b", "`x`"]);
  });

  it("a table that cannot be converted without loss says why and offers no conversion", async () => {
    const user = userEvent.setup();
    const header = Array.from({ length: 21 }, (_, i) => `c${i}`);
    const wide = `| ${header.join(" | ")} |\n| ${header.map(() => "---").join(" | ")} |`;
    render(<Harness initial={`# Д\n\n${wide}\n`} />);
    await openAt("| c0", user);
    const convert = button("Преобразовать в таблицу с объединением…");
    expect(convert).toBeDisabled();
    expect(description(convert)).toMatch(/Преобразовать нельзя: В таблице 21 столбцов.*не больше 20/);
  });

  it("a new table can be built as GFM and inserted as a table with merged cells", async () => {
    const user = userEvent.setup();
    render(<Harness initial="Абзац." />);
    caretAt(6);
    await user.click(screen.getByRole("button", { name: "Таблица" }));
    await user.click(button("Преобразовать в таблицу с объединением…"));
    await user.click(button("Преобразовать"));
    await user.click(button("Вставить таблицу"));
    const text = body().value;
    expect(text.startsWith("Абзац.\n\n```skh-table\n")).toBe(true);
    expect(findStructuredBlocks(text)).toHaveLength(1);
  });
});
