import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useRef, useState } from "react";
import { describe, expect, it } from "vitest";
import { MarkdownToolbar } from "../components/MarkdownToolbar";
import { findTableAt, parseTable } from "../lib/markdownTable";

/*
 * The table editor of the Markdown toolbar (components/TableEditorDialog.tsx): «Таблица» edits the GFM table under
 * the caret or inserts a new one; a grid of fields, buttons for the current cell, alignment per column. Merged cells
 * are not offered (GFM has none).
 */

function Harness({ initial }: { initial: string }) {
  const [value, setValue] = useState(initial);
  const ref = useRef<HTMLTextAreaElement>(null);
  return (
    <>
      <MarkdownToolbar textareaRef={ref} value={value} onChange={setValue} />
      <label htmlFor="body">Текст</label>
      <textarea id="body" ref={ref} value={value} onChange={(event) => setValue(event.target.value)} />
    </>
  );
}

const body = () => screen.getByRole("textbox", { name: "Текст" }) as HTMLTextAreaElement;
const dialog = () => screen.getByRole("dialog");
const cell = (name: string) => within(dialog()).getByRole("textbox", { name }) as HTMLInputElement;
const button = (name: string) => within(dialog()).getByRole("button", { name });

function caretAt(position: number) {
  act(() => {
    body().focus();
    body().setSelectionRange(position, position);
  });
}

async function openTable() {
  await userEvent.click(screen.getByRole("button", { name: "Таблица" }));
  return dialog();
}

const EXISTING = "| Поле | Описание |\n| :--- | ---: |\n| id | Ключ **записи** |\n| a \\| b | `x` |";
const DOC = `# Документ\n\nВступление.\n\n${EXISTING}\n\nПосле таблицы.\n`;

describe("Table editor: a new table", () => {
  it("opens with a header and 2 rows × 3 columns and inserts the table at the caret, the caret after it", async () => {
    render(<Harness initial="Абзац." />);
    caretAt(6);
    const box = await openTable();
    expect(box).toHaveAccessibleName("Новая таблица");
    expect(box).toHaveAttribute("aria-modal", "true");
    expect(cell("Заголовок, столбец 1")).toHaveValue("Столбец 1");
    expect(cell("Заголовок, столбец 3")).toHaveValue("Столбец 3");
    expect(within(box).getAllByRole("textbox")).toHaveLength(9);
    await waitFor(() => expect(cell("Заголовок, столбец 1")).toHaveFocus());

    await userEvent.clear(cell("Заголовок, столбец 1"));
    await userEvent.type(cell("Заголовок, столбец 1"), "Поле");
    await userEvent.type(cell("Строка 1, столбец 1"), "id");
    await userEvent.type(cell("Строка 2, столбец 3"), "a | b");
    await userEvent.click(button("Вставить таблицу"));

    expect(screen.queryByRole("dialog")).toBeNull();
    const text = body().value;
    expect(text.startsWith("Абзац.\n\n| Поле")).toBe(true);
    const table = findTableAt(text, text.indexOf("| Поле"));
    expect(table?.table).toEqual({
      header: ["Поле", "Столбец 2", "Столбец 3"],
      rows: [
        ["id", "", ""],
        ["", "", "a | b"],
      ],
      align: [null, null, null],
    });
    expect(text).toContain("a \\| b");
    expect(body()).toHaveFocus();
    expect(body().selectionStart).toBe(table?.end);
    expect(body().selectionEnd).toBe(table?.end);
  });

  it("adds and deletes rows and columns around the current cell; impossible actions are disabled", async () => {
    render(<Harness initial="" />);
    await openTable();
    // on the header row: no row above it, and it cannot be deleted
    await userEvent.click(cell("Заголовок, столбец 2"));
    expect(button("Строка выше")).toBeDisabled();
    expect(button("Удалить строку")).toBeDisabled();
    expect(button("Строка ниже")).toBeEnabled();

    await userEvent.type(cell("Строка 1, столбец 2"), "x");
    await userEvent.click(button("Строка выше"));
    expect(cell("Строка 2, столбец 2")).toHaveValue("x");
    await waitFor(() => expect(cell("Строка 1, столбец 2")).toHaveFocus()); // the new row
    await userEvent.click(button("Строка ниже"));
    expect(within(dialog()).getAllByRole("textbox")).toHaveLength(3 * 5);
    await waitFor(() => expect(cell("Строка 2, столбец 2")).toHaveFocus());
    await userEvent.click(button("Удалить строку"));
    expect(within(dialog()).getAllByRole("textbox")).toHaveLength(3 * 4);
    expect(cell("Строка 2, столбец 2")).toHaveValue("x");

    await userEvent.click(cell("Строка 2, столбец 2"));
    await userEvent.click(button("Столбец справа"));
    expect(cell("Заголовок, столбец 3")).toHaveValue("");
    expect(cell("Заголовок, столбец 4")).toHaveValue("Столбец 3");
    await waitFor(() => expect(cell("Строка 2, столбец 3")).toHaveFocus());
    await userEvent.click(button("Столбец слева"));
    expect(within(dialog()).getAllByRole("textbox")).toHaveLength(5 * 4);
    for (let i = 0; i < 4; i += 1) await userEvent.click(button("Удалить столбец"));
    expect(within(dialog()).getAllByRole("textbox")).toHaveLength(4); // one column: header + 3 rows
    expect(button("Удалить столбец")).toBeDisabled();
  });

  it("aligns the current column (aria-pressed) and writes the delimiter", async () => {
    render(<Harness initial="" />);
    await openTable();
    await userEvent.click(cell("Строка 1, столбец 2"));
    const group = within(dialog()).getByRole("group", { name: "Выравнивание столбца 2" });
    const center = within(group).getByRole("button", { name: "По центру" });
    expect(center).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(center);
    expect(center).toHaveAttribute("aria-pressed", "true");
    expect(within(group).getByRole("button", { name: "По левому краю" })).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(cell("Строка 1, столбец 3"));
    await userEvent.click(within(dialog()).getByRole("button", { name: "По правому краю" }));
    await userEvent.click(button("Вставить таблицу"));
    expect(parseTable(body().value)?.align).toEqual([null, "center", "right"]);
    expect(body().value.split("\n")[1]).toMatch(/^\| -+ \| :-+: \| -+: \|$/);
  });

  it("shows no merge buttons, only the note that GFM has no merged cells", async () => {
    render(<Harness initial="" />);
    const box = await openTable();
    expect(within(box).queryByRole("button", { name: /Объедин|Разделить|Разъедин/ })).toBeNull();
    expect(
      within(box).getByText(/Объединять ячейки нельзя: документы SKH хранятся в Markdown \(GFM\), а он объединение не поддерживает\. Подробнее — docs\/DOCUMENT_TABLES\.md\./),
    ).toBeInTheDocument();
  });
});

describe("Table editor: an existing table", () => {
  it("opens the table under the caret with all its cells and updates exactly its range", async () => {
    render(<Harness initial={DOC} />);
    caretAt(DOC.indexOf("Ключ"));
    const box = await openTable();
    expect(box).toHaveAccessibleName("Редактирование таблицы");
    expect(cell("Заголовок, столбец 1")).toHaveValue("Поле");
    expect(cell("Строка 1, столбец 2")).toHaveValue("Ключ **записи**");
    expect(cell("Строка 2, столбец 1")).toHaveValue("a | b");
    expect(cell("Строка 2, столбец 2")).toHaveValue("`x`");
    await userEvent.click(cell("Строка 1, столбец 2"));
    expect(within(dialog()).getByRole("button", { name: "По правому краю" })).toHaveAttribute("aria-pressed", "true");

    await userEvent.clear(cell("Строка 1, столбец 1"));
    await userEvent.type(cell("Строка 1, столбец 1"), "key");
    await userEvent.click(button("Обновить таблицу"));

    const text = body().value;
    expect(text.startsWith("# Документ\n\nВступление.\n\n| ")).toBe(true);
    expect(text.endsWith("\n\nПосле таблицы.\n")).toBe(true);
    expect(findTableAt(text, text.indexOf("key"))?.table).toEqual({
      header: ["Поле", "Описание"],
      rows: [
        ["key", "Ключ **записи**"],
        ["a | b", "`x`"],
      ],
      align: ["left", "right"],
    });
    const end = findTableAt(text, text.indexOf("key"))?.end;
    expect(body()).toHaveFocus();
    expect(body().selectionStart).toBe(end);
  });

  it("«Отмена» and Esc change nothing and return to the caret", async () => {
    render(<Harness initial={DOC} />);
    const caret = DOC.indexOf("Ключ");
    caretAt(caret);
    await openTable();
    await userEvent.clear(cell("Строка 1, столбец 1"));
    await userEvent.type(cell("Строка 1, столбец 1"), "изменено");
    await userEvent.click(button("Отмена"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(body()).toHaveValue(DOC);
    expect(body()).toHaveFocus();
    expect(body().selectionStart).toBe(caret);

    await openTable();
    await userEvent.type(cell("Строка 1, столбец 1"), "!");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(body()).toHaveValue(DOC);
  });

  it("inserts a new table when the caret is outside any table", async () => {
    render(<Harness initial={DOC} />);
    caretAt(DOC.indexOf("После"));
    const box = await openTable();
    expect(box).toHaveAccessibleName("Новая таблица");
    await userEvent.click(button("Вставить таблицу"));
    expect(body().value).toContain(EXISTING); // the old table is untouched
    expect(body().value.match(/\| Столбец 1/g)).toHaveLength(1);
  });
});
