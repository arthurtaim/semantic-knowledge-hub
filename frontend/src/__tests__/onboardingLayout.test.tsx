import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderRoutes } from "./helpers";
import { ROUTES, URL_BATCH, item, batch, base, batchRoute, cssRule, detail } from "./onboardingFixtures";

/* M8 «Массовый импорт», audit DEF-10/DEF-11: a long name without spaces never widens the table; the visually hidden
 * file inputs precede their visible labels, which carry the keyboard focus ring.
 * Semantic import (2026-12-11): `overflow-wrap: anywhere` broke ordinary words letter by letter (every column could
 * shrink to one character). Now the columns keep a minimum width, words wrap only at their ends (`break-word`), a long
 * name ends with an ellipsis and the full text is in the `title`; the table and the open card scroll on their own. */

afterEach(() => vi.restoreAllMocks());

const LONG = "Очень_длинное_название_документа_о_передаче_метаданных_между_системами_учебной_модели_и_каталогом_данных_окончательная_версия_2026.md";

describe("DEF-10 — a long file name without spaces", () => {
  it("stays inside the «Файл» column (ellipsis + title) instead of pushing the other columns out of view", async () => {
    mockApi([...base, batchRoute(batch([item({ display_name: LONG, path: `папка/${LONG}` }), item({ item_id: "bbbbbbbbbbbbbbbb", display_name: "short.md", path: "short.md" })]))]);
    renderRoutes(URL_BATCH, ROUTES);
    const button = await screen.findByRole("button", { name: LONG });
    expect(button).toHaveClass("onb-file");
    expect(button.closest("td")).toHaveClass("onb-col-file");
    expect(within(button.closest("td") as HTMLElement).getByText(`папка/${LONG}`)).toHaveClass("onb-file__path");
    // the whole name stays readable: in the title (and the file card); the cell ends it with an ellipsis
    expect(button).toHaveAttribute("title", LONG);
    expect(within(button.closest("td") as HTMLElement).getByText(`папка/${LONG}`)).toHaveAttribute("title", `папка/${LONG}`);
    for (const selector of [".onb-file", ".onb-file__path"]) {
      expect(cssRule(selector)).toMatch(/max-width:\s*\d/);
      expect(cssRule(selector)).toMatch(/text-overflow:\s*ellipsis/);
      expect(cssRule(selector)).toMatch(/white-space:\s*nowrap/);
      expect(cssRule(selector)).toMatch(/overflow:\s*hidden/);
    }
    // ordinary words are never broken letter by letter: minimum widths and break-word, no `anywhere` left
    expect(cssRule(".onb-col-file")).toMatch(/min-width:/);
    expect(cssRule(".onb-col-file")).toMatch(/overflow-wrap:\s*break-word/);
    expect(cssRule(".onb-col-id")).toMatch(/min-width:/);
    expect(cssRule(".onb-col-id")).toMatch(/overflow-wrap:\s*break-word/);
    for (const selector of [".onb-file", ".onb-file__path", ".onb-col-file", ".onb-col-id"]) expect(cssRule(selector)).not.toMatch(/anywhere/);
    // a document ID / template without spaces cannot widen the table either
    expect(cssRule(".onb-id")).toMatch(/text-overflow:\s*ellipsis/);
    expect(screen.getAllByRole("cell").filter((c) => c.classList.contains("onb-col-id"))).toHaveLength(4); // type/template + ID, two rows
  });
});

describe("the table and the open file card", () => {
  it("scroll on their own; «Шире» widens the card; the preview opens full screen", async () => {
    mockApi([...base, batchRoute(batch([item({})])), { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail() }]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "profile.md" }));
    const panel = await screen.findByRole("region", { name: "Файл profile.md" });
    expect(cssRule(".onb-layout--open > .onb-table-wrap,\n.onb-layout--open > .onb-inspector")).toMatch(/max-height:[^;]+;\s*overflow:\s*auto/);
    const layout = panel.parentElement as HTMLElement;
    expect(layout).toHaveClass("onb-layout--open");
    expect(layout).not.toHaveClass("onb-layout--wide");
    await userEvent.click(within(panel).getByRole("button", { name: "Шире" }));
    expect(layout).toHaveClass("onb-layout--wide");
    expect(within(panel).getByRole("button", { name: "Уже" })).toHaveAttribute("aria-pressed", "true");
    expect(cssRule(".onb-layout--wide")).toMatch(/grid-template-columns:\s*minmax\(0, 0\.8fr\) minmax\(0, 1\.6fr\)/);
    await userEvent.click(within(panel).getByRole("button", { name: "Во весь экран" }));
    const dialog = await screen.findByRole("dialog", { name: "Предпросмотр: profile.md" });
    expect(within(dialog).getByText("Синтетический текст.")).toBeInTheDocument();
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
