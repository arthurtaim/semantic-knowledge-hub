import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DocumentDetail, DocumentImportance, DocumentTree, DocumentTreeEntry } from "../api/types";
import { IMPORTANCE_REQUIRED_TEXT } from "../components/DocumentEditor";
import { fieldsFromBlank, fieldsFromProposal, toMetadata } from "../lib/authoring";
import { importanceOptions, matchesFilters, parseSort, readFilters, sortIdsBy } from "../lib/docsTable";
import { indexTree } from "../lib/docTree";
import { IMPORTANCE_LEVELS, importanceLabel, importanceMeaning, importanceRank, importanceShort } from "../lib/importance";
import { forgetDocumentTree } from "../lib/useDocumentTree";
import { DocumentCreatePage } from "../pages/DocumentCreatePage";
import { DocumentPage } from "../pages/DocumentPage";
import { ExplorerPage } from "../pages/ExplorerPage";
import { ProposalDetailPage } from "../pages/ProposalDetailPage";
import demo from "./docsTreeDemo.json";
import {
  arisDetail,
  checkResponse,
  facets,
  NEW_DOC_ID,
  newDocumentProposal,
  proposal,
  rankedDocumentProposal,
  templates,
} from "./fixtures";
import { memoryStorage, mockApi, mockViewport, renderRoutes, type MockRoute, type RecordedCall } from "./helpers";
import { base as onboardingBase, batch, batchRoute, detail, item, ROUTES as ONBOARDING, URL_BATCH } from "./onboardingFixtures";

/*
 * Document importance tiers (docs/DOCUMENT_SCHEMA.md «importance»): the editor's «Уровень важности» with its
 * explanations, save and restore, the review prompt of a NEW document, the card and the metadata panel, the catalog's
 * filter and «По важности», the «Изменить важность» dialog (preview, proposal, version conflict) and the narrow screen.
 */

const location = () => screen.getByTestId("location").textContent ?? "";
const CREATE = { "/documents/new": <DocumentCreatePage />, "/proposals/:id": <p>Страница предложения</p> };

beforeEach(() => {
  vi.stubGlobal("localStorage", memoryStorage());
  forgetDocumentTree();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const posts = (calls: RecordedCall[], url: string, method = "POST") => calls.filter((c) => c.method === method && c.url === url);

describe("lib/importance", () => {
  it("has the four levels with Russian names and explanations, and «Не определён» last in the order", () => {
    expect(Object.values(IMPORTANCE_LEVELS).map((l) => `${l.code} — ${l.name}`)).toEqual([
      "T1 — Опорный",
      "T2 — Значимый",
      "T3 — Рабочий",
      "T4 — Справочный",
    ]);
    expect(importanceShort("t2")).toBe("T2 · Значимый");
    expect(importanceShort(null)).toBe("Важность не определена");
    expect(importanceLabel(undefined)).toBe("Не определён");
    expect(importanceMeaning("t1")).toBe("T1 — Опорный: Основополагающий документ: ключевые определения, принципы, архитектура.");
    expect(([null, "t3", "t1", "t4", "t2"] as (DocumentImportance | null)[]).sort((a, b) => importanceRank(a) - importanceRank(b))).toEqual([
      "t1",
      "t2",
      "t3",
      "t4",
      null,
    ]);
  });

  it("is sent only when chosen and restored only from the four exact values", () => {
    const blank = fieldsFromBlank("Заметки", "guide");
    expect(blank.importance).toBeNull();
    expect("importance" in toMetadata(blank)).toBe(false); // no `importance: null` is ever written
    expect(toMetadata({ ...blank, importance: "t3" }).importance).toBe("t3");
    expect(fieldsFromProposal(rankedDocumentProposal("t4"))?.importance).toBe("t4");
    const invalid = newDocumentProposal();
    invalid.new_document = { ...invalid.new_document!, metadata: { ...invalid.new_document!.metadata, importance: "T2" } };
    expect(fieldsFromProposal(invalid)?.importance).toBeNull();
  });
});

// --- the editor ----------------------------------------------------------------------------------------------------

function editorRoutes(extra: MockRoute[] = []): MockRoute[] {
  return [
    ...extra,
    { path: /^\/api\/authoring\/templates(\?include_hidden=true)?$/, body: templates },
    { method: "POST", path: "/api/authoring/check", body: checkResponse() },
  ];
}

async function openManualEditor() {
  await userEvent.click(await screen.findByRole("radio", { name: /Архитектура/ }));
  await userEvent.click(screen.getByRole("button", { name: "Открыть редактор" }));
  return screen.findByRole("textbox", { name: /^Название/ });
}

describe("Editor: «Уровень важности»", () => {
  it("starts undefined, offers the five choices and explains the chosen level and every level", async () => {
    mockApi(editorRoutes());
    renderRoutes("/documents/new", CREATE);
    await openManualEditor();
    const select = screen.getByRole("combobox", { name: "Уровень важности" });
    expect(select).toHaveValue("");
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Не определён",
      "T1 — Опорный",
      "T2 — Значимый",
      "T3 — Рабочий",
      "T4 — Справочный",
    ]);
    expect(select).toHaveAccessibleDescription(/Уровень не выбран\. Черновик можно сохранить и так/);
    await userEvent.selectOptions(select, "t2");
    expect(select).toHaveAccessibleDescription("T2 — Значимый: Существенная спецификация, контракт или решение.");
    await userEvent.click(screen.getByText("Что означают уровни"));
    const help = screen.getByText("Что означают уровни").closest("details") as HTMLElement;
    for (const level of Object.values(IMPORTANCE_LEVELS)) expect(help).toHaveTextContent(level.meaning);
    expect(help).toHaveTextContent("ни шаблон, ни ИИ его не назначают");
  });

  it("saves the chosen level with the draft and leaves it out when none is chosen", async () => {
    const calls = mockApi(editorRoutes([{ method: "POST", path: "/api/authoring/drafts", status: 201, body: rankedDocumentProposal("t2") }]));
    renderRoutes("/documents/new", CREATE);
    const title = await openManualEditor();
    await userEvent.type(title, "Витрина метрик");
    await userEvent.type(screen.getByRole("textbox", { name: /Причина \/ цель/ }), "Описать витрину");
    const lastCheck = () => posts(calls, "/api/authoring/check").at(-1)?.body as { metadata: Record<string, unknown> } | undefined;
    await waitFor(() => expect(lastCheck()).toBeTruthy(), { timeout: 2000 });
    expect("importance" in (lastCheck()?.metadata ?? {})).toBe(false); // nothing chosen: no level is sent
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Уровень важности" }), "t2");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить черновик" }));
    await waitFor(() => expect(posts(calls, "/api/authoring/drafts")).toHaveLength(1));
    const sent = posts(calls, "/api/authoring/drafts")[0]?.body as { metadata: Record<string, unknown> };
    expect(sent.metadata.importance).toBe("t2");
  });

  it("restores the level of a stored draft", async () => {
    mockApi(editorRoutes([{ path: `/api/drafts/${NEW_DOC_ID}`, body: rankedDocumentProposal("t3") }]));
    renderRoutes(`/documents/new?draft=${NEW_DOC_ID}`, CREATE);
    expect(await screen.findByRole("combobox", { name: "Уровень важности" })).toHaveValue("t3");
  });

  it("asks for a level when a NEW document is sent to review without one — nothing is sent", async () => {
    const calls = mockApi(editorRoutes([{ path: `/api/drafts/${NEW_DOC_ID}`, body: newDocumentProposal() }]));
    renderRoutes(`/documents/new?draft=${NEW_DOC_ID}`, CREATE);
    await screen.findByRole("textbox", { name: /^Название/ });
    expect(screen.getByText(/Перед отправкой на ревью выберите уровень важности/)).toBeInTheDocument();
    const submit = screen.getByRole("button", { name: "Отправить на ревью" });
    await waitFor(() => expect(submit).toBeEnabled());
    await userEvent.click(submit);
    const select = screen.getByRole("combobox", { name: "Уровень важности" });
    expect(await screen.findByText(IMPORTANCE_REQUIRED_TEXT)).toBeInTheDocument();
    await waitFor(() => expect(select).toHaveFocus());
    expect(select).toHaveAttribute("aria-invalid", "true");
    expect(calls.some((c) => c.url.endsWith("/mark-ready"))).toBe(false);
    expect(calls.some((c) => c.method === "PUT")).toBe(false); // a draft is saved only on «Сохранить черновик»
  });

  it("the proposal page names the missing level and keeps «Готово к ревью» closed until it is chosen", async () => {
    mockApi([{ path: `/api/drafts/${NEW_DOC_ID}`, body: newDocumentProposal({ importance: null, importance_required: true }) }]);
    renderRoutes(`/proposals/${NEW_DOC_ID}`, { "/proposals/:id": <ProposalDetailPage /> });
    expect(await screen.findByText("Выберите уровень важности.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Выбрать уровень в редакторе черновика" })).toHaveAttribute(
      "href",
      `/documents/new?draft=${NEW_DOC_ID}`,
    );
    const ready = screen.getByRole("button", { name: "Отметить «Готово к ревью»" });
    expect(ready).toBeDisabled();
    expect(ready).toHaveAccessibleDescription(/станет доступно, когда у документа будет уровень важности/);
  });
});

// --- the document card, the metadata panel and «Изменить важность» ---------------------------------------------------

const ranked: DocumentDetail = { ...arisDetail, importance: "t3" };
const docRoutes = (doc: DocumentDetail = ranked, extra: MockRoute[] = []): MockRoute[] => [
  ...extra,
  { path: `/api/documents/${doc.id}`, body: doc },
  { path: `/api/drafts?document_id=${doc.id}`, body: { items: [], total: 0 } },
];
const DOC_ROUTES = { "/documents/:id": <DocumentPage />, "/proposals/:id": <p>Страница предложения</p> };

async function openDialog() {
  await userEvent.click(await screen.findByRole("button", { name: "Ещё" }));
  await userEvent.click(screen.getByRole("menuitem", { name: /Изменить важность/ }));
  return screen.getByRole("dialog", { name: "Изменить важность" });
}

describe("Document card and metadata panel", () => {
  it("shows «T3 · Рабочий» apart from the status, with the meaning as a tooltip", async () => {
    mockApi(docRoutes());
    renderRoutes(`/documents/${ranked.id}`, DOC_ROUTES);
    const props = (await screen.findByText("Важность", { selector: ".doc-props dt" })).nextElementSibling as HTMLElement;
    const mark = within(props).getByText("T3 · Рабочий");
    expect(mark).toHaveAttribute("title", "T3 — Рабочий: Документ для текущей операционной или технической работы.");
    expect(mark).not.toHaveClass("status-mark");
    expect(screen.getByText("Черновик", { selector: ".status-mark" })).not.toHaveTextContent("T3");
  });

  it("«Сведения» explain the level and offer «Изменить важность»", async () => {
    mockApi(docRoutes());
    renderRoutes(`/documents/${ranked.id}`, DOC_ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "Все сведения" }));
    const details = screen.getByRole("complementary", { name: "Сведения о документе" });
    const row = within(details).getByText("Важность", { selector: "dt" }).nextElementSibling as HTMLElement;
    expect(row).toHaveTextContent("T3 · Рабочий");
    expect(row).toHaveTextContent("Это не статус, не приоритет и не достоверность.");
    await userEvent.click(within(row).getByRole("button", { name: "Изменить важность" }));
    expect(screen.getByRole("dialog", { name: "Изменить важность" })).toBeInTheDocument();
  });
});

describe("«Изменить важность»", () => {
  it("shows the current level, previews Было / Стало / Причина and creates a change proposal", async () => {
    const created = proposal({ id: "d".repeat(32), document_id: ranked.id, importance: "t1" });
    const calls = mockApi(docRoutes(ranked, [{ method: "POST", path: `/api/documents/${ranked.id}/importance`, status: 201, body: created }]));
    renderRoutes(`/documents/${ranked.id}`, DOC_ROUTES);
    const dialog = await openDialog();
    expect(within(dialog).getByText("Текущий уровень").nextElementSibling).toHaveTextContent("T3 — Рабочий");
    const create = within(dialog).getByRole("button", { name: "Создать предложение изменения" });
    expect(create).toBeDisabled(); // nothing changes yet
    await userEvent.selectOptions(within(dialog).getByRole("combobox", { name: "Новый уровень" }), "t1");
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Причина/ }), "Документ стал опорным");
    const preview = within(dialog).getByRole("region", { name: "Изменение метаданных" });
    expect(within(preview).getByText("Было:").nextElementSibling).toHaveTextContent("T3 — Рабочий");
    expect(within(preview).getByText("Стало:").nextElementSibling).toHaveTextContent("T1 — Опорный");
    expect(within(preview).getByText("Причина:").nextElementSibling).toHaveTextContent("Документ стал опорным");
    await userEvent.click(create);
    await waitFor(() => expect(location()).toBe(`/proposals/${created.id}`));
    expect(posts(calls, `/api/documents/${ranked.id}/importance`)[0]?.body).toEqual({
      importance: "t1",
      reason: "Документ стал опорным",
      base_revision: ranked.revision,
    });
  });

  it("asks for a reason and can clear the level («Не определён»)", async () => {
    const calls = mockApi(docRoutes());
    renderRoutes(`/documents/${ranked.id}`, DOC_ROUTES);
    const dialog = await openDialog();
    await userEvent.selectOptions(within(dialog).getByRole("combobox", { name: "Новый уровень" }), "");
    expect(within(dialog).getByText("Стало:").nextElementSibling).toHaveTextContent("Не определён");
    await userEvent.click(within(dialog).getByRole("button", { name: "Создать предложение изменения" }));
    expect(within(dialog).getByText("Укажите причину — не короче 3 символов.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("a version conflict names it, writes nothing and offers «Обновить документ» — then works on the new revision", async () => {
    let reads = 0;
    const conflict = {
      code: "revision_conflict",
      message: "Документ изменился после того, как вы его открыли: важность не изменена.",
      request_id: "r",
      details: { current_revision: "sha256:new" },
    };
    const calls = mockApi([
      { method: "POST", path: `/api/documents/${ranked.id}/importance`, status: 409, body: conflict },
      {
        path: `/api/documents/${ranked.id}`,
        body: () => {
          reads += 1;
          return reads === 1 ? ranked : { ...ranked, revision: "sha256:new" };
        },
      },
      { path: `/api/drafts?document_id=${ranked.id}`, body: { items: [], total: 0 } },
    ]);
    renderRoutes(`/documents/${ranked.id}`, DOC_ROUTES);
    const dialog = await openDialog();
    await userEvent.selectOptions(within(dialog).getByRole("combobox", { name: "Новый уровень" }), "t2");
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Причина/ }), "Контракт интеграции");
    await userEvent.click(within(dialog).getByRole("button", { name: "Создать предложение изменения" }));
    expect(await within(dialog).findByText("Конфликт версий: документ изменился")).toBeInTheDocument();
    expect(within(dialog).getByText(/Ничего не записано/)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Создать предложение изменения" })).toBeDisabled();
    expect(location()).toBe(`/documents/${ranked.id}`);
    await userEvent.click(within(dialog).getByRole("button", { name: "Обновить документ" }));
    await waitFor(() => expect(reads).toBe(2));
    const again = screen.getByRole("dialog", { name: "Изменить важность" });
    await waitFor(() => expect(within(again).queryByText("Конфликт версий: документ изменился")).toBeNull());
    expect(within(again).getByRole("combobox", { name: "Новый уровень" })).toHaveValue("t2"); // the choice is kept
    await userEvent.click(within(again).getByRole("button", { name: "Создать предложение изменения" }));
    await waitFor(() => expect(posts(calls, `/api/documents/${ranked.id}/importance`)).toHaveLength(2));
    expect((posts(calls, `/api/documents/${ranked.id}/importance`)[1]?.body as { base_revision: string }).base_revision).toBe("sha256:new");
  });
});

// --- the catalog: filter, «По важности», narrow screen ----------------------------------------------------------------

const LEVELS: Record<string, DocumentImportance> = {
  "SEM-ARCH-001": "t1",
  "SEM-GLOSS-001": "t1",
  "SEM-DOM-001": "t2",
  "DEMO-INT-001": "t3",
  "SEM-STD-001": "t4",
};
const base = demo as DocumentTree;
const rankedTree: DocumentTree = {
  ...base,
  documents: Object.fromEntries(
    Object.entries(base.documents).map(([id, entry]) => [id, { ...entry, importance: LEVELS[id] ?? null }]),
  ) as Record<string, DocumentTreeEntry>,
};

function renderTable(path = "/documents?view=table") {
  const calls = mockApi([
    { path: "/api/documents/tree", body: rankedTree },
    { path: "/api/knowledge/facets", body: facets },
  ]);
  return { calls, ...renderRoutes(path, { "/documents": <ExplorerPage />, "/documents/:id": <p>Страница документа</p> }) };
}

const table = () => screen.getByRole("table");
const ids = () =>
  within(table())
    .getAllByRole("link")
    .filter((link) => link.classList.contains("docs-table__title"))
    .map((link) => link.getAttribute("href")?.replace("/documents/", ""));

describe("Catalog: importance", () => {
  it("lib: the filter keeps the chosen levels and «Не определён»; «По важности» puts undefined last both ways", () => {
    const docs = rankedTree.documents;
    const filters = readFilters(new URLSearchParams("importance=t1,none"));
    expect(matchesFilters(docs["SEM-ARCH-001"] as DocumentTreeEntry, filters)).toBe(true);
    expect(matchesFilters(docs["SEM-DOM-001"] as DocumentTreeEntry, filters)).toBe(false);
    expect(matchesFilters(docs["SEM-OVERVIEW-001"] as DocumentTreeEntry, filters)).toBe(true);
    const all = Object.keys(docs);
    const asc = sortIdsBy(all, docs, parseSort("importance")).map((id) => docs[id]?.importance ?? null);
    expect(asc.slice(0, 5)).toEqual(["t1", "t1", "t2", "t3", "t4"]);
    expect(asc.slice(5).every((v) => v === null)).toBe(true);
    const desc = sortIdsBy(all, docs, parseSort("-importance")).map((id) => docs[id]?.importance ?? null);
    expect(desc.slice(0, 5)).toEqual(["t4", "t3", "t2", "t1", "t1"]);
    expect(desc.slice(5).every((v) => v === null)).toBe(true);
    expect(importanceOptions(indexTree(rankedTree)).map((o) => `${o.label}: ${o.count}`)).toEqual([
      "T1 — Опорный: 2",
      "T2 — Значимый: 1",
      "T3 — Рабочий: 1",
      "T4 — Справочный: 1",
      `Не определён: ${base.total - 5}`,
    ]);
  });

  it("shows the level in a column, filters by it (counts of the visible base) and sorts «По важности»", async () => {
    renderTable();
    await screen.findByRole("table");
    const row = within(table()).getByRole("link", { name: "Semantic Layer — demonstration architecture" }).closest("tr") as HTMLElement;
    expect(within(row).getByText("T1 · Опорный")).toHaveAttribute("title", expect.stringContaining("Основополагающий"));
    const panel = screen.getByRole("group", { name: "Фильтры" });
    await userEvent.click(within(panel).getByRole("button", { name: "Важность" }));
    const menu = screen.getByRole("menu", { name: "Важность" });
    expect(within(menu).getAllByRole("menuitemcheckbox").map((i) => i.textContent)).toEqual([
      "T1 — Опорный2",
      "T2 — Значимый1",
      "T3 — Рабочий1",
      "T4 — Справочный1",
      `Не определён${base.total - 5}`,
    ]);
    await userEvent.click(within(menu).getByRole("menuitemcheckbox", { name: /T1 — Опорный/ }));
    expect(location()).toBe("/documents?view=table&importance=t1");
    expect(ids().sort()).toEqual(["SEM-ARCH-001", "SEM-GLOSS-001"]);
    expect(screen.getByText(`2 из ${base.total}`)).toBeInTheDocument();
  });

  it("«По важности» from the header: T1 → T4, then «Не определён»; the default order is unchanged", async () => {
    renderTable();
    await screen.findByRole("table");
    const defaultOrder = ids();
    expect(screen.getByRole("columnheader", { name: /^Проверен/ })).toHaveAttribute("aria-sort", "ascending");
    await userEvent.click(within(screen.getByRole("columnheader", { name: /^Важность/ })).getByRole("button"));
    expect(location()).toBe("/documents?view=table&sort=importance");
    const levels = ids().map((id) => rankedTree.documents[id as string]?.importance ?? null);
    expect(levels.slice(0, 5)).toEqual(["t1", "t1", "t2", "t3", "t4"]);
    expect(levels.slice(5).every((v) => v === null)).toBe(true);
    expect(defaultOrder).not.toEqual(ids());
  });

  it("on a phone: the level on the cards, the filter and «По важности» in the sheet", async () => {
    mockViewport(375);
    renderTable();
    const card = (await screen.findByRole("link", { name: "Semantic Layer — demonstration architecture" })).closest("li") as HTMLElement;
    expect(within(card).getByText("Важность: T1 · Опорный")).toHaveClass("visually-hidden");
    expect(within(card).getByText("T1")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^Фильтры/ }));
    const sheet = await screen.findByRole("group", { name: "Важность" });
    expect(within(sheet).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "T1 — Опорный2",
      "T2 — Значимый1",
      "T3 — Рабочий1",
      "T4 — Справочный1",
      `Не определён${base.total - 5}`,
    ]);
    const sorting = screen.getByRole("group", { name: "Сортировка" });
    await userEvent.click(within(sorting).getByRole("button", { name: "По важности: T1 → T4" }));
    expect(location()).toContain("sort=importance");
  });
});

// --- M8 «Массовый импорт»: the item card ---------------------------------------------------------------------------

describe("Import card: the level of a file", () => {
  it("shows the file's level, lets the person change it and sends it as the person's decision", async () => {
    const own = item({ importance: "t2" });
    const fields = [
      { field: "title", value: "Synthetic dataset profile", origin: "frontmatter" as const, confidence: null, evidence: [], needs_review: false, note: "" },
      { field: "importance", value: "t2", origin: "frontmatter" as const, confidence: null, evidence: [], needs_review: false, note: "" },
    ];
    const calls = mockApi([
      ...onboardingBase,
      batchRoute(batch([own])),
      { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ ...own, fields }) },
      { method: "PATCH", path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ ...own, importance: "t1", revision: 2, fields }) },
    ]);
    renderRoutes(URL_BATCH, ONBOARDING);
    const row = (await screen.findByRole("button", { name: "profile.md" })).closest("tr") as HTMLElement;
    expect(within(row).getByText("Важность: T2 · Значимый")).toBeInTheDocument();
    await userEvent.click(within(row).getByRole("button", { name: "profile.md" }));
    const select = await screen.findByRole("combobox", { name: "Уровень важности" });
    expect(select).toHaveValue("t2");
    expect(select).toHaveAccessibleDescription(/T2 — Значимый: Существенная спецификация.*ни импорт, ни ИИ его не назначают/);
    await userEvent.selectOptions(select, "t1");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить решения" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(1));
    expect((calls.find((c) => c.method === "PATCH")?.body as { fields: Record<string, unknown> }).fields).toEqual({ importance: "t1" });
  });

  it("an invalid level in the file needs a choice — «Не определён» is sent as one", async () => {
    const bad = item({ importance: null, errors: 1 });
    const calls = mockApi([
      ...onboardingBase,
      batchRoute(batch([bad])),
      {
        path: /\/items\/aaaaaaaaaaaaaaaa$/,
        body: detail({
          ...bad,
          diagnostics: [{ severity: "error", code: "invalid_importance", message: "Поле `importance` — одно из значений: t1, t2, t3, t4.", field: "importance" }],
        }),
      },
      { method: "PATCH", path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ ...bad, revision: 2 }) },
    ]);
    renderRoutes(URL_BATCH, ONBOARDING);
    await userEvent.click(await screen.findByRole("button", { name: "profile.md" }));
    expect(await screen.findByRole("combobox", { name: "Уровень важности" })).toHaveValue("");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить решения" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(1));
    expect((calls.find((c) => c.method === "PATCH")?.body as { fields: Record<string, unknown> }).fields).toEqual({ importance: null });
  });
});
