import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ActualityView, Citation, DocumentActuality, DocumentDetail, DocumentTree, DocumentTreeEntry } from "../api/types";
import { ActualityMark } from "../components/Actuality";
import { AnswerSources } from "../components/AnswerSources";
import { ACTUALITY_LABEL, commentProblem, MIN_COMMENT_CHARS } from "../lib/actuality";
import { actualityOptions, matchesFilters, readFilters } from "../lib/docsTable";
import { indexTree } from "../lib/docTree";
import { forgetDocumentTree } from "../lib/useDocumentTree";
import { DocumentPage } from "../pages/DocumentPage";
import { arisDetail } from "./fixtures";
import { memoryStorage, mockApi, renderRoutes, type MockRoute, type RecordedCall } from "./helpers";

/*
 * «Актуальность» (docs/DOCUMENT_ACTUALITY.md): the analyst's assessment of a document, changed right in the document
 * window — the request is a PUT of the assessment only (never a proposal), a comment is required for «Требует
 * уточнения» and «Неактуален», a stale version is a conflict, the history is visible, and lists show a quiet mark.
 */

beforeEach(() => {
  vi.stubGlobal("localStorage", memoryStorage());
  forgetDocumentTree();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const COMMENT = "Раздел 3 описывает старую витрину, уточнить у владельца.";

function actuality(patch: Partial<DocumentActuality> = {}): DocumentActuality {
  return {
    status: "unreviewed",
    comment: null,
    author: null,
    author_name: null,
    updated_at: null,
    assessed_revision: null,
    previous_revision: false,
    version: 0,
    ...patch,
  };
}

const OUTDATED = actuality({
  status: "outdated",
  comment: COMMENT,
  author: "analyst",
  author_name: "Аналитик Анна",
  updated_at: "2026-12-08T10:00:00Z",
  assessed_revision: "sha256:old",
  previous_revision: true,
  version: 3,
});

const doc: DocumentDetail = { ...arisDetail, status: "approved", revision: "sha256:rev", actuality: actuality() };

function view(patch: Partial<ActualityView> = {}): ActualityView {
  return { document_id: doc.id, revision: doc.revision, actuality: actuality(), history: [], can_assess: true, ...patch };
}

const routes = (d: DocumentDetail = doc, extra: MockRoute[] = []): MockRoute[] => [
  ...extra,
  { path: `/api/documents/${d.id}`, body: d },
  { path: `/api/drafts?document_id=${d.id}`, body: { items: [], total: 0 } },
];
const DOC_ROUTES = { "/documents/:id": <DocumentPage /> };
const puts = (calls: RecordedCall[]) => calls.filter((c) => c.method === "PUT" && c.url === `/api/documents/${doc.id}/actuality`);

async function openDialog() {
  await userEvent.click(await screen.findByRole("button", { name: /^Актуальность: Не оценён/ }));
  return screen.findByRole("dialog", { name: "Актуальность документа" });
}

describe("the rule of the comment", () => {
  it("is required for «Требует уточнения» and «Неактуален» only", () => {
    expect(commentProblem("outdated", "")).toMatch(/нужен комментарий/);
    expect(commentProblem("needs_clarification", "   коротко ")).toMatch(/нужен комментарий/);
    expect(commentProblem("needs_clarification", "x".repeat(MIN_COMMENT_CHARS))).toBeNull();
    expect(commentProblem("current", "")).toBeNull();
    expect(commentProblem("unreviewed", "")).toBeNull();
  });
});

describe("«Актуальность» in the document window", () => {
  it("shows the status in the header and saves a new one directly — a PUT of the assessment, no proposal", async () => {
    const saved = actuality({ status: "needs_clarification", comment: COMMENT, author: "local-demo-user", author_name: "Демо", updated_at: "2026-12-08T12:00:00Z", assessed_revision: doc.revision, version: 1 });
    const calls = mockApi(
      routes(doc, [
        { path: `/api/documents/${doc.id}/actuality`, body: view() },
        { method: "PUT", path: `/api/documents/${doc.id}/actuality`, body: saved },
      ]),
    );
    renderRoutes(`/documents/${doc.id}`, DOC_ROUTES);
    const dialog = await openDialog();
    await userEvent.click(within(dialog).getByRole("radio", { name: /Требует уточнения/ }));
    // without a comment nothing is sent
    await userEvent.click(within(dialog).getByRole("button", { name: "Сохранить оценку" }));
    expect(within(dialog).getByText(/нужен комментарий/)).toBeInTheDocument();
    expect(puts(calls)).toHaveLength(0);
    await userEvent.type(within(dialog).getByRole("textbox", { name: "Комментарий аналитика" }), COMMENT);
    await userEvent.click(within(dialog).getByRole("button", { name: "Сохранить оценку" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Актуальность документа" })).toBeNull());
    expect(puts(calls).map((c) => c.body)).toEqual([
      { status: "needs_clarification", comment: COMMENT, revision: doc.revision, expected_version: 0 },
    ]);
    expect(calls.some((c) => c.method === "POST")).toBe(false); // no proposal, no MR
    // the page shows the new assessment at once: the header mark and the notice with the comment
    expect(screen.getByRole("button", { name: /^Актуальность: Требует уточнения/ })).toBeInTheDocument();
    expect(screen.getByText(/Аналитик отметил документ как «Требует уточнения»/)).toBeInTheDocument();
    expect(screen.getByText(COMMENT)).toBeInTheDocument();
  });

  it("a conflict with a newer assessment is explained and offers to show it; nothing is overwritten", async () => {
    const newer = actuality({ status: "current", author: "other", author_name: "Другой аналитик", updated_at: "2026-12-08T12:00:00Z", assessed_revision: doc.revision, version: 1 });
    let reads = 0;
    const calls = mockApi(
      routes(doc, [
        // the first read is the state the analyst started from; after the conflict the server has a newer one
        { path: `/api/documents/${doc.id}/actuality`, body: () => (reads++ === 0 ? view() : view({ actuality: newer })) },
        {
          method: "PUT",
          path: `/api/documents/${doc.id}/actuality`,
          status: 409,
          body: { code: "actuality_conflict", message: "Оценку актуальности уже изменил другой пользователь.", request_id: "t" },
        },
      ]),
    );
    renderRoutes(`/documents/${doc.id}`, DOC_ROUTES);
    const dialog = await openDialog();
    await userEvent.click(within(dialog).getByRole("radio", { name: /^Неактуален/ }));
    await userEvent.type(within(dialog).getByRole("textbox", { name: "Комментарий аналитика" }), COMMENT);
    await userEvent.click(within(dialog).getByRole("button", { name: "Сохранить оценку" }));
    expect(await within(dialog).findByText("Оценку уже изменил другой пользователь")).toBeInTheDocument();
    expect(puts(calls)).toHaveLength(1);
    // «Показать новую оценку»: the newer assessment is shown, the analyst's choice and comment are kept in the form
    await userEvent.click(within(dialog).getByRole("button", { name: "Показать новую оценку" }));
    expect(await within(dialog).findByText(/Другой аналитик/)).toBeInTheDocument();
    expect(within(dialog).getByRole("textbox", { name: "Комментарий аналитика" })).toHaveValue(COMMENT);
    expect(within(dialog).getByRole("radio", { name: /^Неактуален/ })).toBeChecked();
    expect(puts(calls)).toHaveLength(1);
  });

  it("assesses the revision the reader has open, not a newer one the server synced meanwhile", async () => {
    const calls = mockApi(
      routes(doc, [
        { path: `/api/documents/${doc.id}/actuality`, body: view({ revision: "sha256:newer" }) },
        { method: "PUT", path: `/api/documents/${doc.id}/actuality`, status: 409, body: { code: "revision_conflict", message: "Документ изменился.", request_id: "t" } },
      ]),
    );
    renderRoutes(`/documents/${doc.id}`, DOC_ROUTES);
    const dialog = await openDialog();
    await userEvent.click(within(dialog).getByRole("radio", { name: /^Актуален/ }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Сохранить оценку" }));
    expect(await within(dialog).findByText("Документ обновился")).toBeInTheDocument();
    expect(puts(calls).map((c) => (c.body as { revision: string }).revision)).toEqual([doc.revision]);
    expect(within(dialog).getByRole("button", { name: "Обновить документ" })).toBeInTheDocument();
  });

  it("counts the comment in characters, as the server does (an emoji is one character)", () => {
    expect(commentProblem("outdated", "🙂".repeat(MIN_COMMENT_CHARS - 1))).toMatch(/нужен комментарий/);
    expect(commentProblem("outdated", "🙂".repeat(MIN_COMMENT_CHARS))).toBeNull();
  });

  it("shows the assessment of an earlier revision, its author, comment and history", async () => {
    const assessed: DocumentDetail = { ...doc, actuality: OUTDATED };
    mockApi(
      routes(assessed, [
        {
          path: `/api/documents/${doc.id}/actuality`,
          body: view({
            actuality: OUTDATED,
            history: [
              { status: "outdated", previous_status: "current", comment: COMMENT, author: "analyst", author_name: "Аналитик Анна", at: "2026-12-08T10:00:00Z", assessed_revision: "sha256:old" },
              { status: "current", previous_status: "unreviewed", comment: null, author: "analyst", author_name: "Аналитик Анна", at: "2026-12-01T10:00:00Z", assessed_revision: "sha256:old" },
            ],
          }),
        },
      ]),
    );
    renderRoutes(`/documents/${doc.id}`, DOC_ROUTES);
    const notice = await screen.findByText(/Аналитик отметил документ как «Неактуален»/);
    expect(notice.closest(".notice")).toHaveTextContent("Аналитик Анна");
    expect(notice.closest(".notice")).toHaveTextContent("Оценка дана более ранней ревизии");
    await userEvent.click(screen.getByRole("button", { name: /^Актуальность: Неактуален/ }));
    const dialog = await screen.findByRole("dialog", { name: "Актуальность документа" });
    expect(dialog).toHaveTextContent("Оценка дана более ранней ревизии");
    const history = within(dialog).getByRole("list");
    expect(within(history).getAllByRole("listitem")).toHaveLength(2);
    expect(history).toHaveTextContent("было: Актуален");
    expect(history).toHaveTextContent(COMMENT);
  });

  it("a reader without the right sees the assessment but cannot change it", async () => {
    mockApi(routes(doc, [{ path: `/api/documents/${doc.id}/actuality`, body: view({ can_assess: false }) }]));
    renderRoutes(`/documents/${doc.id}`, DOC_ROUTES);
    const dialog = await openDialog();
    expect(within(dialog).getByText(/может пользователь с правом оценки/)).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Сохранить оценку" })).toBeNull();
    expect(within(dialog).queryByRole("radio")).toBeNull();
  });

  it("the history tab lists the changes of the assessment", async () => {
    mockApi(
      routes(doc, [
        {
          path: `/api/documents/${doc.id}/actuality`,
          body: view({ history: [{ status: "current", previous_status: "unreviewed", comment: null, author: "analyst", author_name: "Аналитик Анна", at: "2026-12-01T10:00:00Z", assessed_revision: "sha256:rev" }] }),
        },
      ]),
    );
    renderRoutes(`/documents/${doc.id}`, DOC_ROUTES);
    await userEvent.click(await screen.findByRole("tab", { name: "История" }));
    const section = await screen.findByRole("region", { name: "История актуальности" });
    expect(await within(section).findByText(/Аналитик Анна/)).toBeInTheDocument();
  });

  it("a save in the dialog refreshes «История актуальности» on the open tab", async () => {
    const event = { status: "current" as const, previous_status: "unreviewed" as const, comment: null, author: "local-demo-user", author_name: "Демо", at: "2026-12-08T12:00:00Z", assessed_revision: doc.revision };
    const saved = actuality({ status: "current", author: "local-demo-user", author_name: "Демо", updated_at: event.at, assessed_revision: doc.revision, version: 1 });
    let stored = false;
    mockApi(
      routes(doc, [
        { path: `/api/documents/${doc.id}/actuality`, body: () => (stored ? view({ actuality: saved, history: [event] }) : view()) },
        {
          method: "PUT",
          path: `/api/documents/${doc.id}/actuality`,
          body: () => {
            stored = true;
            return saved;
          },
        },
      ]),
    );
    renderRoutes(`/documents/${doc.id}`, DOC_ROUTES);
    await userEvent.click(await screen.findByRole("tab", { name: "История" }));
    const section = await screen.findByRole("region", { name: "История актуальности" });
    expect(within(section).queryByRole("listitem")).toBeNull();
    const dialog = await openDialog();
    await userEvent.click(within(dialog).getByRole("radio", { name: /^Актуален/ }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Сохранить оценку" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Актуальность документа" })).toBeNull());
    const refreshed = await screen.findByRole("region", { name: "История актуальности" });
    expect(await within(refreshed).findAllByRole("listitem")).toHaveLength(1);
  });
});

describe("lists and sources", () => {
  const entry = (status: DocumentActuality["status"]): DocumentTreeEntry => ({
    title: status,
    type: "process",
    status: "approved",
    review_state: "ok",
    reviewed_at: null,
    owner: "team",
    owner_missing: false,
    summary: null,
    systems: [],
    link_count: 0,
    is_demo: true,
    source: "local",
    index_state: "current",
    group: null,
    attention: false,
    actuality: actuality({ status }),
  });

  it("the table filters by the analyst's assessment and counts each status", () => {
    const tree: DocumentTree = {
      sections: [{ key: "process", label: "Процессы", count: 3, attention: 0, groups: [], doc_ids: ["A", "B", "C"] }],
      documents: { A: entry("outdated"), B: entry("current"), C: { ...entry("unreviewed"), actuality: undefined } },
    } as unknown as DocumentTree;
    const filters = readFilters(new URLSearchParams("actuality=outdated,unreviewed"));
    expect(["A", "B", "C"].filter((id) => matchesFilters(tree.documents[id] as DocumentTreeEntry, filters))).toEqual(["A", "C"]);
    expect(actualityOptions(indexTree(tree)).map((o) => [o.label, o.count])).toEqual([
      [ACTUALITY_LABEL.unreviewed, 1],
      [ACTUALITY_LABEL.current, 1],
      [ACTUALITY_LABEL.needs_clarification, 0],
      [ACTUALITY_LABEL.outdated, 1],
    ]);
  });

  it("a list mark stays quiet for «Не оценён»", () => {
    const { container } = render(<ActualityMark actuality={actuality()} hideUnreviewed />);
    expect(container).toBeEmptyDOMElement();
    render(<ActualityMark actuality={OUTDATED} hideUnreviewed />);
    expect(screen.getByText("Неактуален")).toBeInTheDocument();
    expect(screen.getByText(/прежняя ревизия/)).toBeInTheDocument();
  });

  it("a cited source shows the analyst's assessment and comment", () => {
    const citation = {
      ref: 1,
      source_type: "local",
      document_id: doc.id,
      title: doc.title,
      source_uri: "local://x.md",
      revision: doc.revision,
      status: "approved",
      section: null,
      section_anchor: null,
      excerpt: "Цитата из документа.",
      retrieved_at: "2026-12-08T10:00:00Z",
      is_demo: true,
      app_path: `/documents/${doc.id}`,
      actuality: { status: "outdated", label: "Неактуален", comment: COMMENT, assessed_revision: doc.revision, previous_revision: false },
    } as Citation;
    render(
      <AnswerSourcesHarness citation={citation} />,
    );
    expect(screen.getByText("Неактуален")).toBeInTheDocument();
    expect(screen.getByText(`Комментарий аналитика: ${COMMENT}`)).toBeInTheDocument();
  });
});

function AnswerSourcesHarness({ citation }: { citation: Citation }) {
  const answer = {
    answer: "Ответ [1].",
    confidence: "supported",
    citations: [citation],
    warnings: [],
    excluded_sources: [],
    mode: "mock",
  } as unknown as Parameters<typeof AnswerSources>[0]["answer"];
  return (
    <MemoryRouterWrapper>
      <AnswerSources answer={answer} labels={new Map([[1, "1"]])} turnNo={1} />
    </MemoryRouterWrapper>
  );
}


function MemoryRouterWrapper({ children }: { children: ReactNode }) {
  return <MemoryRouter>{children}</MemoryRouter>;
}
