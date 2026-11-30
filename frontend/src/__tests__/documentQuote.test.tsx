import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DocumentDetail } from "../api/types";
import { DocumentPage } from "../pages/DocumentPage";
import { EntityGraphPage } from "../pages/EntityGraphPage";
import { ARIS, FLOW, detail, evidence, near, edge, page } from "./entityReviewFixtures";
import { arisDetail } from "./fixtures";
import { memoryStorage, mockApi, renderAt, renderRoutes } from "./helpers";

/* DEF-23: an evidence link opens the document at the quoted passage (section + the exact occurrence of the quote),
 * not at its top; the document page marks the passage, or says the quote is not in this revision. */

beforeEach(() => vi.stubGlobal("localStorage", memoryStorage()));
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const enc = encodeURIComponent;
const QUOTE = "Поток только читает ARIS";
const MARKDOWN = [
  "# Поток ARIS",
  "",
  "## Обзор",
  "",
  `${QUOTE} и пишет журнал.`,
  "",
  "## Источник и получатель",
  "",
  `${QUOTE} и только пишет в каталог.`,
  "",
  "Поле `model_code` пишется   в каталог каждую ночь.",
  "",
].join("\n");
const AT = MARKDOWN.lastIndexOf(QUOTE);

const DOC: DocumentDetail = {
  ...arisDetail,
  content_markdown: MARKDOWN,
  content_html:
    '<h1 id="поток-aris">Поток ARIS</h1><h2 id="обзор">Обзор</h2>' +
    `<p id="first">${QUOTE} и пишет журнал.</p>` +
    '<h2 id="источник-и-получатель">Источник и получатель</h2>' +
    `<p id="second">${QUOTE} и только пишет в каталог.</p>` +
    '<p id="third">Поле <code>model_code</code> пишется в каталог каждую ночь.</p>',
  sections: [
    { heading: "Поток ARIS", anchor: "поток-aris", level: 1, text: "" },
    { heading: "Обзор", anchor: "обзор", level: 2, text: "" },
    { heading: "Источник и получатель", anchor: "источник-и-получатель", level: 2, text: "" },
  ],
};

function openDocument(search: string) {
  mockApi([
    { path: "/api/documents/SEM-INT-ARIS-001", body: DOC },
    { path: "/api/drafts?document_id=SEM-INT-ARIS-001", body: { items: [], total: 0 } },
  ]);
  renderAt(`/documents/SEM-INT-ARIS-001${search}`, "/documents/:id", <DocumentPage />);
}

const quoteLink = (quote: string, section: string | null, at: number | null) =>
  `?${new URLSearchParams({ quote, ...(section ? { section } : {}), ...(at !== null ? { at: String(at) } : {}) }).toString()}`;

describe("DEF-23 the document page opens at the quoted passage", () => {
  it("marks the exact occurrence the offset points to, not the first one", async () => {
    openDocument(quoteLink(QUOTE, "Источник и получатель", AT));
    await screen.findByRole("heading", { level: 1, name: "ARIS integration — questions for discovery" });
    await waitFor(() => expect(document.getElementById("second")).toHaveClass("is-targeted"));
    expect(document.getElementById("first")).not.toHaveClass("is-targeted");
  });

  it("without an offset, the first occurrence inside the named section", async () => {
    openDocument(quoteLink(QUOTE, "Источник и получатель", null));
    await waitFor(() => expect(document.getElementById("second")).toHaveClass("is-targeted"));
    expect(document.getElementById("first")).not.toHaveClass("is-targeted");
  });

  it("finds a quote across inline markup and spacing of the Markdown source", async () => {
    openDocument(quoteLink("Поле `model_code` пишется   в каталог", null, null));
    await waitFor(() => expect(document.getElementById("third")).toHaveClass("is-targeted"));
  });

  it("says so when this revision no longer holds the quote, and opens its section", async () => {
    openDocument(quoteLink("Такой фразы в документе нет", "Источник и получатель", 3));
    expect(await screen.findByText(/Цитата не найдена в этой ревизии документа/)).toBeInTheDocument();
    expect(screen.getByText(/раздел «Источник и получатель»/)).toBeInTheDocument();
    expect(document.querySelector(".is-targeted")?.id).toBe("источник-и-получатель");
  });

  it("an ordinary link opens the document as before", async () => {
    openDocument("");
    await screen.findByRole("heading", { level: 1, name: "ARIS integration — questions for discovery" });
    expect(document.querySelector(".prose .is-targeted")).toBeNull();
    expect(screen.queryByText(/Цитата не найдена/)).toBeNull();
  });
});

describe("DEF-23 entity evidence links carry the quote, its section and offset", () => {
  it("links each relation's evidence to the passage", async () => {
    const ev = evidence({ excerpt: QUOTE, section: "Источник и получатель", start_offset: AT, end_offset: AT + QUOTE.length });
    mockApi([
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors`), body: near([FLOW, ARIS], [edge("r1", FLOW, ARIS, "reads_from", "verified", "читает из")]) },
      {
        path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}(\\?|$)`),
        body: detail(FLOW, [{ id: "r1", predicate: "reads_from", predicate_label: "читает из", direction: "out", other: ARIS, status: "verified", evidence: [ev] }]),
      },
      { path: /\/api\/entity-graph\/entities/, body: page([FLOW, ARIS]) },
    ]);
    renderRoutes(`/graph/entities?entity=${enc(FLOW.id)}`, { "/graph/entities": <EntityGraphPage /> });
    const panel = await screen.findByRole("region", { name: "Сущность ARIS → Catalog" });
    const relation = within(panel).getByRole("listitem", { name: /читает из ARIS/ });
    const href = within(relation).getByRole("link", { name: /ARIS → Catalog: обзор потока/ }).getAttribute("href") ?? "";
    const url = new URL(href, "http://x");
    expect(url.pathname).toBe("/documents/DEMO-INT-001");
    expect(url.searchParams.get("quote")).toBe(QUOTE);
    expect(url.searchParams.get("section")).toBe("Источник и получатель");
    expect(url.searchParams.get("at")).toBe(String(AT));
  });

  it("a declaration without a quote links to the document itself", async () => {
    const ev = evidence({ excerpt: null, section: null, start_offset: null, end_offset: null });
    mockApi([
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors`), body: near([FLOW, ARIS], [edge("r1", FLOW, ARIS, "reads_from", "verified", "читает из")]) },
      {
        path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}(\\?|$)`),
        body: detail(FLOW, [{ id: "r1", predicate: "reads_from", predicate_label: "читает из", direction: "out", other: ARIS, status: "verified", evidence: [ev] }]),
      },
      { path: /\/api\/entity-graph\/entities/, body: page([FLOW, ARIS]) },
    ]);
    renderRoutes(`/graph/entities?entity=${enc(FLOW.id)}`, { "/graph/entities": <EntityGraphPage /> });
    const panel = await screen.findByRole("region", { name: "Сущность ARIS → Catalog" });
    const relation = within(panel).getByRole("listitem", { name: /читает из ARIS/ });
    expect(within(relation).getByRole("link", { name: /ARIS → Catalog: обзор потока/ })).toHaveAttribute("href", "/documents/DEMO-INT-001");
  });
});
