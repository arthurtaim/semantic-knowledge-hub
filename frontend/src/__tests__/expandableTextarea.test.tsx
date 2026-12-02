import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ExpandableTextarea, type ExpandableTextareaProps } from "../components/ui/ExpandableTextarea";
import css from "../styles/app.css?raw";

/*
 * components/ui/ExpandableTextarea.tsx: a multi-line prose field that grows with its text (3 → 12 lines), then
 * scrolls; «Развернуть» opens the same text in a large dialog with the caret carried both ways.
 * jsdom has no layout: the content height (`scrollHeight`) is mocked and the line metrics are set inline.
 */

type HarnessProps = Partial<ExpandableTextareaProps> & { initial?: string; onSubmit?: () => void };

function Harness({ initial = "", onSubmit, ...props }: HarnessProps) {
  const [value, setValue] = useState(initial);
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit?.();
      }}
    >
      <label htmlFor="summary">Описание</label>
      <ExpandableTextarea id="summary" label="Описание" value={value} onValueChange={setValue} maxLength={1000} {...props} />
      <output data-testid="value">{value}</output>
      <button type="submit">Отправить</button>
    </form>
  );
}

const field = () => screen.getByRole("textbox", { name: "Описание" }) as HTMLTextAreaElement;
const LONG = Array.from({ length: 40 }, (_, i) => `Предложение номер ${i + 1} о назначении документа.`).join(" ");

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ExpandableTextarea", () => {
  it("is a multi-line field that keeps a long text in full and counts its length", async () => {
    const reason = "Причина:\n— первая строка;\n— " + LONG;
    render(<Harness initial={reason} maxLength={2000} />);
    expect(field().tagName).toBe("TEXTAREA");
    expect(field()).toHaveValue(reason);
    expect(screen.getByTestId("value").textContent).toBe(reason);
    expect(screen.getByText(`${reason.length} / 2000`, { exact: false })).toBeInTheDocument();

    await userEvent.clear(field());
    await userEvent.click(field());
    await userEvent.paste(LONG);
    expect(field()).toHaveValue(LONG);
    expect(LONG.length).toBeGreaterThan(1000 / 2);
  });

  it("keeps id, required, minLength, maxLength, aria-invalid, aria-describedby and the ref", () => {
    const ref = createRef<HTMLTextAreaElement>();
    render(
      <Harness
        ref={ref}
        required
        minLength={3}
        maxLength={2000}
        aria-invalid
        aria-describedby="summary-hint"
        placeholder="Зачем нужен документ"
      />,
    );
    const el = field();
    expect(ref.current).toBe(el);
    expect(el).toHaveAttribute("id", "summary");
    expect(el).toBeRequired();
    expect(el).toHaveAttribute("minlength", "3");
    expect(el).toHaveAttribute("maxlength", "2000");
    expect(el).toHaveAttribute("aria-invalid", "true");
    expect(el).toHaveAttribute("aria-describedby", "summary-hint");
    expect(el).toHaveAttribute("placeholder", "Зачем нужен документ");
  });

  it("makes Enter a line break, never a form submit", async () => {
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);
    await userEvent.type(field(), "Первая строка{Enter}Вторая строка");
    expect(field()).toHaveValue("Первая строка\nВторая строка");
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("grows with the text from 3 to 12 lines, then scrolls inside itself", () => {
    let content = 0;
    vi.spyOn(HTMLTextAreaElement.prototype, "scrollHeight", "get").mockImplementation(() => content);
    render(<Harness />);
    const el = field();
    Object.assign(el.style, { lineHeight: "20px", fontSize: "14px", paddingTop: "8px", paddingBottom: "8px", borderTopWidth: "1px", borderBottomWidth: "1px" });
    const type = (value: string, height: number) => {
      content = height;
      fireEvent.change(el, { target: { value } });
    };
    // 3 lines: 3 × 20 + 16 padding + 2 border = 78 px; 12 lines: 258 px
    type("a", 40);
    expect(el.style.height).toBe("78px");
    expect(el.style.minHeight).toBe("78px");
    expect(el.style.overflowY).toBe("hidden");
    type("a\nb\nc\nd\ne\nf", 150);
    expect(el.style.height).toBe("152px");
    expect(el.style.overflowY).toBe("hidden");
    type(LONG, 900);
    expect(el.style.height).toBe("258px");
    expect(el.style.overflowY).toBe("auto");
    // shorter again: shrinks back
    type("a\nb", 60);
    expect(el.style.height).toBe("78px");
  });

  it("keeps the height the author dragged it to (resize: vertical) and scrolls from then on", () => {
    let content = 0;
    vi.spyOn(HTMLTextAreaElement.prototype, "scrollHeight", "get").mockImplementation(() => content);
    render(<Harness />);
    const el = field();
    Object.assign(el.style, { lineHeight: "20px" });
    content = 100;
    fireEvent.change(el, { target: { value: "x" } });
    expect(el.style.height).toMatch(/^10\dpx$/); // the content plus the border
    el.style.height = "400px"; // what the browser sets while the author drags the corner
    content = 30;
    fireEvent.change(el, { target: { value: "y" } });
    expect(el.style.height).toBe("400px");
    expect(el.style.overflowY).toBe("auto");
    // the stylesheet offers the vertical drag on the field
    expect(css).toMatch(/\.expandable__field \{[^}]*resize: vertical;/);
  });

  it("opens the text in a large dialog at the field's caret, edits live and returns the caret", async () => {
    render(<Harness initial="Первая строка. Вторая строка." />);
    const inline = field();
    act(() => {
      inline.focus();
      inline.setSelectionRange(7, 13);
    });
    const expand = screen.getByRole("button", { name: "Развернуть поле «Описание»" });
    expect(expand).toHaveTextContent("Развернуть");
    await userEvent.click(expand);

    const dialog = screen.getByRole("dialog", { name: "Описание" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    const big = within(dialog).getByRole("textbox", { name: "Описание" }) as HTMLTextAreaElement;
    expect(big).toHaveValue("Первая строка. Вторая строка.");
    await waitFor(() => expect(big).toHaveFocus());
    expect([big.selectionStart, big.selectionEnd]).toEqual([7, 13]);

    // edits are live: the field outside has the same text at once
    fireEvent.change(big, { target: { value: "Первая строка. Вторая строка. Третья." } });
    expect(screen.getByTestId("value").textContent).toBe("Первая строка. Вторая строка. Третья.");
    act(() => big.setSelectionRange(30, 36));
    await userEvent.click(within(dialog).getByRole("button", { name: "Готово" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(inline).toHaveFocus();
    expect(inline).toHaveValue("Первая строка. Вторая строка. Третья.");
    expect([inline.selectionStart, inline.selectionEnd]).toEqual([30, 36]);
  });

  it("closes the dialog with Esc and the close button, keeping the text and the caret", async () => {
    render(<Harness initial="Текст причины" />);
    await userEvent.click(screen.getByRole("button", { name: "Развернуть поле «Описание»" }));
    let big = within(screen.getByRole("dialog")).getByRole("textbox") as HTMLTextAreaElement;
    await waitFor(() => expect(big).toHaveFocus());
    act(() => big.setSelectionRange(5, 5));
    await userEvent.keyboard(" изменения");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(field()).toHaveValue("Текст изменения причины");
    expect(field()).toHaveFocus();
    expect(field().selectionStart).toBe(15);

    await userEvent.click(screen.getByRole("button", { name: "Развернуть поле «Описание»" }));
    big = within(screen.getByRole("dialog")).getByRole("textbox") as HTMLTextAreaElement;
    expect(big.selectionStart).toBe(15);
    await userEvent.click(screen.getByRole("button", { name: "Закрыть: Описание" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(field()).toHaveFocus();
  });
});
