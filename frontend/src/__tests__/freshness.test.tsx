import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DocumentDetail, DocumentFreshness, DocumentTree, DocumentTreeEntry, SessionResponse } from "../api/types";
import { COLUMN_REM, FLAG_LABEL, matchesFilters, needsReview, parseSort, readFilters, reasonOptions, sortIdsBy, sortValue } from "../lib/docsTable";
import { indexTree } from "../lib/docTree";
import {
  canConfirmFreshness,
  FRESHNESS_REASON_LABEL,
  FRESHNESS_STATE_LABEL,
  REVIEW_REASON_FILTERS,
  STATUS_NOT_AUTOMATIC,
  utcToday,
} from "../lib/freshness";
import { forgetDocumentTree } from "../lib/useDocumentTree";
import { DocumentPage } from "../pages/DocumentPage";
import { ExplorerPage } from "../pages/ExplorerPage";
import demo from "./docsTreeDemo.json";
import { arisDetail, facets, proposal, session } from "./fixtures";
import { memoryStorage, mockApi, renderRoutes, type MockRoute, type RecordedCall } from "./helpers";

/*
 * M12-G1 «Актуальность» (docs/DOCUMENT_FRESHNESS.md): the labels of the server's evaluation, «Требует проверки» and
 * its reasons in the catalog, «Следующая проверка», the «Актуальность» block of «Сведения» and «Предложить
 * подтверждение актуальности» — a change proposal of ONLY `reviewed_at`, never a direct write.
 */

const location = () => screen.getByTestId("location").textContent ?? "";
const posts = (calls: RecordedCall[], url: string) => calls.filter((c) => c.method === "POST" && c.url === url);

beforeEach(() => {
  vi.stubGlobal("localStorage", memoryStorage());
  forgetDocumentTree();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function freshness(patch: Partial<DocumentFreshness> = {}): DocumentFreshness {
  return {
    state: "current",
    reasons: [],
    needs_review: false,
    reviewed_at: "2026-10-01",
    next_review_at: "2027-03-30",
    interval_days: 180,
    deadline_basis: "importance",
    policy_version: "freshness_policy/1",
    source_revision: "sha256:rev",
    evaluated_on: "2026-12-04",
    ...patch,
  };
}

const OVERDUE = freshness({
  state: "overdue_for_review",
  reasons: ["review_deadline_passed"],
  needs_review: true,
  reviewed_at: "2026-03-01",
  next_review_at: "2026-05-30",
  interval_days: 90,
});

describe("lib/freshness", () => {
  it("names every state and reason of the server in Russian", () => {
    expect(Object.keys(FRESHNESS_STATE_LABEL).sort()).toEqual(
      [
        "current",
        "deprecated_document",
        "needs_classification",
        "never_reviewed",
        "not_applicable",
        "overdue_for_review",
        "review_date_invalid",
        "source_stale",
      ].sort(),
    );
    expect(FRESHNESS_STATE_LABEL.overdue_for_review).toBe("Срок проверки истёк");
    expect(FRESHNESS_STATE_LABEL.deprecated_document).toBe("Устарел по жизненному циклу");
    expect(FRESHNESS_REASON_LABEL.owner_missing).toBe("Нет владельца");
    expect(FRESHNESS_REASON_LABEL.importance_missing).toBe("Нет уровня важности");
    expect(FRESHNESS_REASON_LABEL.source_stale).toBe("Индекс временно устарел");
    expect(STATUS_NOT_AUTOMATIC).toBe("Статус утверждения не меняется автоматически.");
  });

  it("offers the catalog reasons of the pack, «Давно не проверялся» covering both overdue reasons", () => {
    expect(REVIEW_REASON_FILTERS.map((r) => r.label)).toEqual([
      "Давно не проверялся",
      "Не проверялся",
      "Дата проверки в будущем",
      "Нет уровня важности",
      "Нет владельца",
      "Индекс временно устарел",
    ]);
    expect(REVIEW_REASON_FILTERS[0]?.reasons).toEqual(["review_deadline_passed", "review_older_than_general_limit"]);
  });

  it("takes today on the UTC calendar whatever the local zone", () => {
    expect(utcToday(new Date("2026-12-04T23:30:00-05:00"))).toBe("2026-12-05");
    expect(utcToday(new Date("2026-12-05T02:30:00+03:00"))).toBe("2026-12-04");
  });

  it("confirms only an approved document or one in review", () => {
    expect(canConfirmFreshness({ status: "approved", freshness: OVERDUE })).toBe(true);
    expect(canConfirmFreshness({ status: "in_review", freshness: OVERDUE })).toBe(true);
    expect(canConfirmFreshness({ status: "draft", freshness: freshness({ state: "not_applicable" }) })).toBe(false);
    expect(canConfirmFreshness({ status: "deprecated", freshness: freshness({ state: "deprecated_document" }) })).toBe(false);
    expect(canConfirmFreshness({ status: "approved", freshness: null })).toBe(false); // the feature is off
  });
});

// --- the catalog -------------------------------------------------------------------------------------------------------

const base = demo as DocumentTree;
const FRESH: Record<string, DocumentFreshness> = {
  "SEM-ARCH-001": OVERDUE,
  "SEM-GLOSS-001": freshness({ state: "never_reviewed", reasons: ["review_date_missing", "owner_missing"], needs_review: true, reviewed_at: null, next_review_at: null }),
  "SEM-DOM-001": freshness({ state: "needs_classification", reasons: ["importance_missing"], next_review_at: null, interval_days: null, deadline_basis: null }),
  "DEMO-INT-001": freshness({ next_review_at: "2027-01-15" }),
  "SEM-STD-001": freshness({ state: "source_stale", reasons: ["source_stale"], next_review_at: "2026-12-20" }),
};
const freshTree: DocumentTree = {
  ...base,
  documents: Object.fromEntries(
    Object.entries(base.documents).map(([id, entry]) => [id, { ...entry, freshness: FRESH[id] ?? freshness({ state: "not_applicable", next_review_at: null }) }]),
  ),
};
const freshIndex = indexTree(freshTree);
const entry = (id: string) => freshTree.documents[id] as DocumentTreeEntry;
const ids = (filter: string) =>
  Object.keys(freshTree.documents)
    .filter((id) => matchesFilters(entry(id), readFilters(new URLSearchParams(filter))))
    .sort();

/** The room the table's min-width leaves «Название» (rem): min-width minus the fixed widths of the other columns. */
function minTitleRem(table: HTMLElement): number {
  const min = Number.parseFloat(table.style.minWidth);
  const fixed = [...table.querySelectorAll("col")]
    .map((col) => col.className.replace("docs-table__col-", ""))
    .filter((key) => key !== "title")
    .reduce((sum, key) => sum + (COLUMN_REM[key as keyof typeof COLUMN_REM] ?? 0), 0);
  return min - fixed;
}

describe("«Требует проверки» and its reasons in the catalog", () => {
  it("is the server's needs_review when the backend evaluates freshness, else the legacy review state", () => {
    expect(FLAG_LABEL.needs_review).toBe("Требует проверки");
    expect(needsReview(entry("SEM-ARCH-001"))).toBe(true);
    // the legacy review_state says stale, the server says: deprecated by the lifecycle — not a review need
    expect(needsReview({ review_state: "stale", freshness: freshness({ state: "deprecated_document", reasons: ["status_deprecated"] }) })).toBe(false);
    expect(needsReview({ review_state: "stale" })).toBe(true); // an older backend: the legacy rule
    expect(ids("flag=needs_review")).toEqual(["SEM-ARCH-001", "SEM-GLOSS-001"]);
  });

  it("filters by reason without flagging every unclassified document", () => {
    expect(ids("reason=owner")).toEqual(["SEM-GLOSS-001"]);
    expect(ids("reason=importance")).toEqual(["SEM-DOM-001"]);
    expect(ids("reason=index")).toEqual(["SEM-STD-001"]);
    expect(ids("reason=overdue,never")).toEqual(["SEM-ARCH-001", "SEM-GLOSS-001"]);
    expect(ids("reason=bogus")).toEqual([]);
    const options = reasonOptions(freshIndex);
    expect(options.map((o) => [o.label, o.count])).toEqual([
      ["Давно не проверялся", 1],
      ["Не проверялся", 1],
      ["Дата проверки в будущем", 0],
      ["Нет уровня важности", 1],
      ["Нет владельца", 1],
      ["Индекс временно устарел", 1],
    ]);
    // an older backend (no freshness): no reasons to offer
    expect(reasonOptions(indexTree(base))).toEqual([]);
  });

  it("sorts by «Следующая проверка»: the earliest deadline first, documents without one last in both directions", () => {
    const sort = parseSort("next_review");
    expect(sort).toEqual({ key: "next_review", dir: "asc" });
    expect(sortValue(sort)).toBe("next_review");
    const all = Object.keys(freshTree.documents);
    const asc = sortIdsBy(all, freshTree.documents, sort);
    expect(asc.slice(0, 3)).toEqual(["SEM-ARCH-001", "SEM-STD-001", "DEMO-INT-001"]);
    const desc = sortIdsBy(all, freshTree.documents, { key: "next_review", dir: "desc" });
    expect(desc.slice(0, 3)).toEqual(["DEMO-INT-001", "SEM-STD-001", "SEM-ARCH-001"]);
    expect(entry(desc[desc.length - 1] as string).freshness?.next_review_at).toBeNull();
  });

  it("offers the reasons in the «Состояние» menu and a «Следующая проверка» column sorted from the URL", async () => {
    mockApi([
      { path: "/api/documents/tree", body: freshTree },
      { path: "/api/knowledge/facets", body: facets },
    ]);
    renderRoutes("/documents?view=table&sort=next_review", { "/documents": <ExplorerPage /> });
    const header = await screen.findByRole("columnheader", { name: /Следующая проверка/ });
    expect(header).toHaveAttribute("aria-sort", "ascending");
    // the deadline view keeps «Название» readable: «Раздел» and «Системы» step aside until the reader shows them, and
    // the table never squeezes the title below its minimum (it scrolls sideways instead)
    expect(screen.getAllByRole("columnheader").map((h) => h.textContent?.replace(/[↑↓]/g, "").trim())).toEqual([
      "Название",
      "Состояние",
      "Владелец",
      "Важность",
      "Проверен",
      "Следующая проверка",
      "Связи",
    ]);
    expect(minTitleRem(screen.getByRole("table"))).toBeGreaterThanOrEqual(16);
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0] as HTMLElement).getByRole("link")).toHaveTextContent("Semantic Layer — demonstration architecture");
    expect(rows[0]).toHaveTextContent("30 мая 2026");
    await userEvent.click(screen.getByRole("button", { name: "Состояние: все" }));
    const menu = screen.getByRole("menu", { name: "Состояние" });
    expect(within(menu).getByRole("group", { name: "Почему нужна проверка" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitemcheckbox", { name: /Требует проверки/ })).toBeInTheDocument();
    await userEvent.click(within(menu).getByRole("menuitemcheckbox", { name: /Нет владельца/ }));
    expect(location()).toBe("/documents?view=table&sort=next_review&reason=owner");
  });

  it("a column choice made in the deadline view remembers only that choice, not the view's own layout", async () => {
    mockApi([
      { path: "/api/documents/tree", body: freshTree },
      { path: "/api/knowledge/facets", body: facets },
    ]);
    const first = renderRoutes("/documents?view=table&sort=next_review", { "/documents": <ExplorerPage /> });
    await screen.findByRole("columnheader", { name: /Следующая проверка/ });
    await userEvent.click(screen.getByRole("button", { name: "Колонки" }));
    const menu = screen.getByRole("menu", { name: "Колонки" });
    // the column the table is sorted by cannot be hidden while it is sorted by it
    expect(within(menu).getByRole("menuitemcheckbox", { name: /Следующая проверка/ })).toHaveAttribute("aria-disabled", "true");
    await userEvent.click(within(menu).getByRole("menuitemcheckbox", { name: "Связи" }));
    expect(JSON.parse(localStorage.getItem("skh.documents.columns") ?? "null")).toEqual(["links"]);
    first.unmount();
    // back on the default sort: «Раздел» and «Системы» are there again, «Следующая проверка» is hidden as by default
    renderRoutes("/documents?view=table", { "/documents": <ExplorerPage /> });
    await screen.findByRole("table");
    expect(screen.getAllByRole("columnheader").map((h) => h.textContent?.replace(/[↑↓]/g, "").trim())).toEqual([
      "Название",
      "Раздел",
      "Состояние",
      "Владелец",
      "Важность",
      "Системы",
      "Проверен",
    ]);
  });

  it("shows «Следующая проверка» from «Колонки» and keeps it shown on the next visit", async () => {
    mockApi([
      { path: "/api/documents/tree", body: freshTree },
      { path: "/api/knowledge/facets", body: facets },
    ]);
    const first = renderRoutes("/documents?view=table", { "/documents": <ExplorerPage /> });
    await screen.findByRole("table");
    expect(screen.queryByRole("columnheader", { name: /Следующая проверка/ })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Колонки" }));
    await userEvent.click(within(screen.getByRole("menu", { name: "Колонки" })).getByRole("menuitemcheckbox", { name: /Следующая проверка/ }));
    expect(JSON.parse(localStorage.getItem("skh.documents.columns") ?? "null")).toEqual(["+next_review"]);
    first.unmount();
    renderRoutes("/documents?view=table", { "/documents": <ExplorerPage /> });
    expect(await screen.findByRole("columnheader", { name: /Следующая проверка/ })).toBeInTheDocument();
  });
});

// --- the document page --------------------------------------------------------------------------------------------------

const approved: DocumentDetail = {
  ...arisDetail,
  status: "approved",
  importance: "t1",
  reviewed_at: "2026-03-01",
  review_state: "stale",
  revision: "sha256:rev",
  freshness: OVERDUE,
};
const docRoutes = (doc: DocumentDetail = approved, extra: MockRoute[] = []): MockRoute[] => [
  ...extra,
  { path: `/api/documents/${doc.id}`, body: doc },
  { path: `/api/drafts?document_id=${doc.id}`, body: { items: [], total: 0 } },
];
const DOC_ROUTES = { "/documents/:id": <DocumentPage />, "/proposals/:id": <p>Страница предложения</p> };
const CONFIRM = "Предложить подтверждение актуальности";

async function openConfirm() {
  await userEvent.click(await screen.findByRole("button", { name: "Ещё" }));
  await userEvent.click(screen.getByRole("menuitem", { name: new RegExp(CONFIRM) }));
  return screen.getByRole("dialog", { name: "Подтвердить актуальность" });
}

describe("«Актуальность» in «Сведения о документе»", () => {
  it("shows the human review, the next deadline by the level, the revision and that the status does not change", async () => {
    mockApi(docRoutes());
    renderRoutes(`/documents/${approved.id}`, DOC_ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "Все сведения" }));
    const details = screen.getByRole("complementary", { name: "Сведения о документе" });
    const block = within(details).getByRole("region", { name: "Актуальность" });
    const row = (name: string) => within(block).getByText(name, { selector: "dt" }).nextElementSibling as HTMLElement;
    expect(row("Состояние")).toHaveTextContent("Срок проверки истёк");
    expect(row("Последняя проверка человеком")).toHaveTextContent("1 марта 2026");
    expect(row("Следующая проверка")).toHaveTextContent("30 мая 2026 г.");
    expect(row("Следующая проверка")).toHaveTextContent("T1: каждые 90 дней");
    expect(row("Оценка")).toHaveTextContent("ревизия sha256:r");
    expect(row("Оценка")).toHaveTextContent("freshness_policy/1");
    expect(block).toHaveTextContent(STATUS_NOT_AUTOMATIC);
    expect(block).toHaveTextContent(
      "Этот документ требует повторной проверки по принятой политике. Это не означает, что он автоматически стал неутверждённым.",
    );
    // the status is still what the document states
    expect(screen.getAllByText("Утверждён", { selector: ".status-mark" }).length).toBeGreaterThan(0);
    await userEvent.click(within(block).getByRole("button", { name: CONFIRM }));
    expect(screen.getByRole("dialog", { name: "Подтвердить актуальность" })).toBeInTheDocument();
  });

  it("an unclassified document says why there is no deadline instead of inventing one", async () => {
    const unclassified: DocumentDetail = {
      ...approved,
      importance: null,
      reviewed_at: "2026-11-01",
      review_state: "ok",
      freshness: freshness({ state: "needs_classification", reasons: ["importance_missing"], reviewed_at: "2026-11-01", next_review_at: null, interval_days: null, deadline_basis: null }),
    };
    mockApi(docRoutes(unclassified));
    renderRoutes(`/documents/${unclassified.id}`, DOC_ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "Все сведения" }));
    const block = screen.getByRole("region", { name: "Актуальность" });
    expect(within(block).getByText("Следующая проверка", { selector: "dt" }).nextElementSibling).toHaveTextContent(
      "Не рассчитана: у документа нет уровня важности",
    );
    expect(block).not.toHaveTextContent("требует повторной проверки");
  });

  it("is absent and offers no confirmation when the stand switched freshness off", async () => {
    const off: SessionResponse = { ...session, features: { ...session.features, freshness: false } };
    mockApi(docRoutes({ ...approved, freshness: null }));
    renderRoutes(`/documents/${approved.id}`, DOC_ROUTES, off);
    await userEvent.click(await screen.findByRole("button", { name: "Все сведения" }));
    expect(screen.queryByRole("region", { name: "Актуальность" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Ещё" }));
    expect(screen.queryByRole("menuitem", { name: new RegExp(CONFIRM) })).toBeNull();
  });

  it("a draft has no confirmation: it is edited directly", async () => {
    mockApi(docRoutes({ ...approved, status: "draft", freshness: freshness({ state: "not_applicable", reasons: [], next_review_at: null }) }));
    renderRoutes(`/documents/${approved.id}`, DOC_ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "Ещё" }));
    expect(screen.queryByRole("menuitem", { name: new RegExp(CONFIRM) })).toBeNull();
  });
});

describe("«Подтвердить актуальность»", () => {
  it("previews the one-line change and creates a change proposal on the revision that was read", async () => {
    const created = proposal({ id: "f".repeat(32), document_id: approved.id });
    const url = `/api/documents/${approved.id}/freshness/confirm`;
    const calls = mockApi(docRoutes(approved, [{ method: "POST", path: url, status: 201, body: created }]));
    renderRoutes(`/documents/${approved.id}`, DOC_ROUTES);
    const dialog = await openConfirm();
    expect(dialog).toHaveTextContent("меняется только поле «Проверен» (reviewed_at)");
    expect(dialog).toHaveTextContent(STATUS_NOT_AUTOMATIC);
    const date = within(dialog).getByLabelText(/Дата проверки/) as HTMLInputElement;
    expect(date.value).toBe(utcToday());
    expect(date.max).toBe(utcToday());
    fireEvent.change(date, { target: { value: "2026-12-01" } });
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Что вы проверили/ }), "Перечитал архитектуру целиком");
    const preview = within(dialog).getByRole("region", { name: "Изменение метаданных" });
    expect(within(preview).getByText("Было:").nextElementSibling).toHaveTextContent("1 марта 2026");
    expect(within(preview).getByText("Стало:").nextElementSibling).toHaveTextContent("1 декабря 2026");
    await userEvent.click(within(dialog).getByRole("button", { name: "Создать предложение изменения" }));
    await waitFor(() => expect(location()).toBe(`/proposals/${created.id}`));
    expect(posts(calls, url)[0]?.body).toEqual({
      base_revision: "sha256:rev",
      policy_version: "freshness_policy/1",
      reviewed_at: "2026-12-01",
      reason: "Перечитал архитектуру целиком",
    });
  });

  it("refuses a future date and an unchanged date before sending anything", async () => {
    const calls = mockApi(docRoutes());
    renderRoutes(`/documents/${approved.id}`, DOC_ROUTES);
    const dialog = await openConfirm();
    const date = within(dialog).getByLabelText(/Дата проверки/);
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Что вы проверили/ }), "Проверено");
    fireEvent.change(date, { target: { value: "2999-01-01" } });
    await userEvent.click(within(dialog).getByRole("button", { name: "Создать предложение изменения" }));
    expect(within(dialog).getByText(/Дата проверки не может быть позже сегодняшней/)).toBeInTheDocument();
    fireEvent.change(date, { target: { value: "2026-03-01" } });
    await userEvent.click(within(dialog).getByRole("button", { name: "Создать предложение изменения" }));
    expect(within(dialog).getByText(/Эта дата уже указана в документе/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("a revision race names it, writes nothing and works on the new revision after «Обновить документ»", async () => {
    let reads = 0;
    const url = `/api/documents/${approved.id}/freshness/confirm`;
    const conflict = { code: "revision_conflict", message: "Документ изменился после того, как вы его открыли.", request_id: "r", details: {} };
    const calls = mockApi([
      { method: "POST", path: url, status: 409, body: conflict },
      {
        path: `/api/documents/${approved.id}`,
        body: () => {
          reads += 1;
          return reads === 1 ? approved : { ...approved, revision: "sha256:new", freshness: { ...OVERDUE, source_revision: "sha256:new" } };
        },
      },
      { path: `/api/drafts?document_id=${approved.id}`, body: { items: [], total: 0 } },
    ]);
    renderRoutes(`/documents/${approved.id}`, DOC_ROUTES);
    const dialog = await openConfirm();
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Что вы проверили/ }), "Перечитал");
    await userEvent.click(within(dialog).getByRole("button", { name: "Создать предложение изменения" }));
    expect(await within(dialog).findByText("Конфликт версий: документ изменился")).toBeInTheDocument();
    expect(within(dialog).getByText(/Ничего не записано/)).toBeInTheDocument();
    expect(location()).toBe(`/documents/${approved.id}`);
    await userEvent.click(within(dialog).getByRole("button", { name: "Обновить документ" }));
    await waitFor(() => expect(reads).toBe(2));
    const again = screen.getByRole("dialog", { name: "Подтвердить актуальность" });
    await waitFor(() => expect(within(again).queryByText("Конфликт версий: документ изменился")).toBeNull());
    await userEvent.click(within(again).getByRole("button", { name: "Создать предложение изменения" }));
    await waitFor(() => expect(posts(calls, url)).toHaveLength(2));
    expect((posts(calls, url)[1]?.body as { base_revision: string }).base_revision).toBe("sha256:new");
  });

  it("a changed policy is a conflict too: reload and check the deadlines again", async () => {
    const url = `/api/documents/${approved.id}/freshness/confirm`;
    const changed = { code: "freshness_policy_changed", message: "Правила актуальности изменились.", request_id: "r", details: {} };
    mockApi(docRoutes(approved, [{ method: "POST", path: url, status: 409, body: changed }]));
    renderRoutes(`/documents/${approved.id}`, DOC_ROUTES);
    const dialog = await openConfirm();
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Что вы проверили/ }), "Перечитал");
    await userEvent.click(within(dialog).getByRole("button", { name: "Создать предложение изменения" }));
    expect(await within(dialog).findByText("Правила актуальности изменились")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Обновить документ" })).toBeInTheDocument();
  });
});
