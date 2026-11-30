import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderRoutes } from "./helpers";
import { ROUTES, URL_BATCH, item, batch, base, batchRoute, cssRule } from "./onboardingFixtures";

/* M8 «Массовый импорт», audit DEF-10/DEF-11: a long name without spaces wraps inside its column; the visually hidden
 * file inputs precede their visible labels, which carry the keyboard focus ring. */

afterEach(() => vi.restoreAllMocks());

const LONG = "Очень_длинное_название_документа_о_передаче_метаданных_между_системами_учебной_модели_и_каталогом_данных_окончательная_версия_2026.md";

describe("DEF-10 — a long file name without spaces", () => {
  it("wraps inside the «Файл» column instead of pushing the other columns out of view", async () => {
    mockApi([...base, batchRoute(batch([item({ display_name: LONG, path: `папка/${LONG}` }), item({ item_id: "bbbbbbbbbbbbbbbb", display_name: "short.md", path: "short.md" })]))]);
    renderRoutes(URL_BATCH, ROUTES);
    const button = await screen.findByRole("button", { name: LONG });
    expect(button).toHaveClass("onb-file");
    expect(button.closest("td")).toHaveClass("onb-col-file");
    expect(within(button.closest("td") as HTMLElement).getByText(`папка/${LONG}`)).toHaveClass("onb-file__path");
    // the whole name stays readable (wrapped, not cut) and every cell of the column may break anywhere
    expect(cssRule(".onb-file")).toMatch(/overflow-wrap:\s*anywhere/);
    expect(cssRule(".onb-file__path")).toMatch(/overflow-wrap:\s*anywhere/);
    expect(cssRule(".onb-col-file")).toMatch(/overflow-wrap:\s*anywhere/);
    expect(cssRule(".onb-col-file")).toMatch(/min-width:/);
    // a document ID / template without spaces cannot widen the table either
    expect(cssRule(".onb-col-id")).toMatch(/overflow-wrap:\s*anywhere/);
    expect(screen.getAllByRole("cell").filter((c) => c.classList.contains("onb-col-id"))).toHaveLength(4); // type/template + ID, two rows
  });
});

describe("DEF-11 — keyboard focus on the upload step", () => {
  it("the visually hidden file inputs precede their visible labels, which show the focus ring", async () => {
    mockApi(base);
    renderRoutes("/documents/onboarding", ROUTES);
    const files = await screen.findByLabelText("Выбрать файлы или ZIP");
    const folder = screen.getByLabelText("Выбрать папку");
    expect(files.nextElementSibling).toBe(document.querySelector('label[for="onb-files"]'));
    expect(folder.nextElementSibling).toBe(document.querySelector('label[for="onb-folder"]'));
    expect(files).toHaveClass("onb-pick");
    expect(folder).toHaveClass("onb-pick");
    expect(cssRule(".onb-pick:focus-visible + .button")).toMatch(/outline:\s*2px solid var\(--accent\)/);
    expect(cssRule(".onb-drop:focus-within")).toMatch(/border-color:\s*var\(--accent\)/);
    // the input itself is reachable from the keyboard (Tab) and keeps its native Space/Enter behaviour
    await userEvent.tab();
    while (document.activeElement !== files && document.activeElement !== document.body) await userEvent.tab();
    expect(files).toHaveFocus();
  });
});
