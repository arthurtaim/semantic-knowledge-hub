import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CandidatePage, PromotionPreview, RelationCandidate } from "../api/types";
import { RelationshipDiscoveryPage } from "../pages/RelationshipDiscoveryPage";
import { hypothesis, summary } from "./entityReviewFixtures";
import { mockApi, renderRoutes } from "./helpers";

/* M8–M10 audit remediation of «Связи на проверке» (DEF-33, DEF-34, DEF-35, DEF-51): the preview is exactly what is
 * submitted, a card names the entity a name resolved to, every card carries its own source revision. */

afterEach(() => vi.restoreAllMocks());

const ROUTES = { "/graph/discovery": <RelationshipDiscoveryPage /> };

const BASE = [
  { path: /\/api\/relationship-discovery\/status$/, body: { model_available: false, schema_version: 1, limits: {}, note: null } },
  { path: /\/api\/relationship-discovery\/runs$/, body: [] },
];

function list(items: RelationCandidate[]): CandidatePage {
  const counts: Record<string, number> = {};
  for (const item of items) counts[item.review_state] = (counts[item.review_state] ?? 0) + 1;
  return { items, total: items.length, counts };
}

describe("DEF-51 Russian wording on «Связи на проверке»", () => {
  it("agrees numbers with nouns: ambiguous names and supporting documents", async () => {
    const FIVE = hypothesis({
      id: "5".repeat(32),
      source_doc_id: "DEMO-RD-A",
      supporting_documents: 5,
      object: { label: "STAGE", kind: "system", resolution: "ambiguous", entity_id: null, candidates: ["a", "b", "c", "d", "e"].map((k) => `ent:system:STAGE-${k.toUpperCase()}`), proposed_key: null },
    });
    const TWENTY_ONE = hypothesis({ id: "6".repeat(32), source_doc_id: "DEMO-RD-B", supporting_documents: 21 });
    mockApi([...BASE, { path: /\/api\/relationship-discovery\/candidates/, body: list([FIVE, TWENTY_ONE]) }]);
    renderRoutes("/graph/discovery", ROUTES);
    const five = await screen.findByRole("article", { name: /записывает в STAGE/ });
    expect(five).toHaveTextContent("«STAGE» неоднозначно: подходят 5 сущностей — выберите одну");
    expect(five).toHaveTextContent("подтверждается в 5 документах");
    expect(five).not.toHaveTextContent(/5 сущности|5 документа\b/);
    const twentyOne = screen.getByRole("region", { name: /DEMO-RD-B/ });
    expect(within(twentyOne).getByRole("article")).toHaveTextContent("подтверждается в 21 документе");
  });
});

describe("DEF-33 drafts are created only for the selection a fresh preview showed", () => {
  const A = hypothesis({ id: "a".repeat(32), source_doc_id: "DEMO-RD-A", review_state: "accepted_for_submission", revision: 2 });
  const B = hypothesis({
    id: "b".repeat(32),
    source_doc_id: "DEMO-RD-A",
    review_state: "accepted_for_submission",
    revision: 2,
    subject: { label: "RULE-B", kind: "constraint", resolution: "new", entity_id: null, candidates: [], proposed_key: "RULE-B" },
    predicate: "applies_to",
    predicate_label: "применяется к",
  });
  const plan = (ids: string[], fingerprint: string): PromotionPreview => ({
    documents: [
      {
        document_id: "DEMO-RD-A",
        document_title: "Поток A",
        base_revision: "sha256:aaa",
        valid: true,
        issues: [],
        diff: ids.map((id, n) => ({ kind: "add" as const, old_no: null, new_no: 9 + n, text: `  - relation ${id.slice(0, 4)}` })),
        impact: { new_entities: [], new_relations: [] },
        candidate_ids: ids,
      },
    ],
    fingerprint,
    note: `Проверено: ${ids.length}`,
  });

  it("preview A, select B: no draft button until B is previewed; the submit carries exactly the fresh preview", async () => {
    const calls = mockApi([
      ...BASE,
      { path: /\/api\/relationship-discovery\/candidates\?/, body: list([A, B]) },
      {
        method: "POST",
        path: /preview-promotion$/,
        body: () => (calls.filter((c) => c.url.endsWith("preview-promotion")).length === 1 ? plan([A.id], "1".repeat(64)) : plan([A.id, B.id], "2".repeat(64))),
      },
      { method: "POST", path: /\/submit$/, body: { proposals: [{ id: "p1", document_id: "DEMO-RD-A", status: "draft" }], candidates: [], note: "ok" } },
    ]);
    renderRoutes("/graph/discovery?state=accepted_for_submission", ROUTES);
    await userEvent.click(await screen.findByRole("checkbox", { name: /Отправить: INT-ARIS-CAT/ }));
    await userEvent.click(screen.getByRole("button", { name: "Проверить отправку (1)" }));
    expect(await screen.findByRole("button", { name: "Создать черновики (1)" })).toBeEnabled();

    await userEvent.click(screen.getByRole("checkbox", { name: /Отправить: RULE-B/ }));
    expect(screen.queryByRole("button", { name: /Создать черновики/ })).toBeNull();
    expect(screen.queryByText("Проверено: 1")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Проверить отправку (2)" }));
    await userEvent.click(await screen.findByRole("button", { name: "Создать черновики (2)" }));
    await screen.findByRole("link", { name: /черновик DEMO-RD-A/ });
    const submits = calls.filter((c) => c.method === "POST" && c.url.endsWith("/submit"));
    expect(submits).toHaveLength(1);
    expect(submits[0]?.body).toMatchObject({ candidate_ids: [A.id, B.id], preview_fingerprint: "2".repeat(64) });
  });

  it("a preview that answers after the selection changed is thrown away", async () => {
    let answer!: (r: Response) => void;
    const calls = mockApi([
      ...BASE,
      { path: /\/api\/relationship-discovery\/candidates\?/, body: list([A, B]) },
      { method: "POST", path: /preview-promotion$/, respond: () => new Promise<Response>((resolve) => (answer = resolve)) },
    ]);
    renderRoutes("/graph/discovery?state=accepted_for_submission", ROUTES);
    await userEvent.click(await screen.findByRole("checkbox", { name: /Отправить: INT-ARIS-CAT/ }));
    await userEvent.click(screen.getByRole("button", { name: "Проверить отправку (1)" }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("preview-promotion"))).toBe(true));
    await userEvent.click(screen.getByRole("checkbox", { name: /Отправить: RULE-B/ }));
    await act(async () => {
      answer(new Response(JSON.stringify(plan([A.id], "1".repeat(64))), { status: 200, headers: { "Content-Type": "application/json" } }));
    });
    expect(screen.queryByText("Проверено: 1")).toBeNull();
    expect(screen.queryByRole("button", { name: /Создать черновики/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Проверить отправку (2)" })).toBeEnabled();
  });

  it("a reload that shows a previewed candidate changed drops the preview; one no longer accepted leaves the selection", async () => {
    let round = 0;
    mockApi([
      ...BASE,
      { path: /\/api\/relationship-discovery\/candidates\?state=accepted_for_submission/, body: list([A, B]) },
      // «Все»: someone else edited A meanwhile (revision 3) and B went stale
      { path: /\/api\/relationship-discovery\/candidates\?state=all/, body: () => (round += 1) && list([{ ...A, revision: 3 }, { ...B, review_state: "stale" }]) },
      { method: "POST", path: /preview-promotion$/, body: plan([A.id], "1".repeat(64)) },
    ]);
    renderRoutes("/graph/discovery?state=accepted_for_submission", ROUTES);
    await userEvent.click(await screen.findByRole("checkbox", { name: /Отправить: INT-ARIS-CAT/ }));
    await userEvent.click(screen.getByRole("checkbox", { name: /Отправить: RULE-B/ }));
    await userEvent.click(screen.getByRole("button", { name: "Проверить отправку (2)" }));
    expect(await screen.findByRole("button", { name: /Создать черновики/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Все" }));
    await waitFor(() => expect(round).toBeGreaterThan(0));
    await waitFor(() => expect(screen.queryByRole("button", { name: /Создать черновики/ })).toBeNull());
    expect(screen.getByRole("button", { name: "Проверить отправку (1)" })).toBeEnabled();
  });
});

describe("DEF-34 a card shows the entity each name resolved to", () => {
  const ARIS_STAGE = summary({ id: "ent:system:SYS-STAGE-ARIS", kind: "system", kind_label: "Система", key: "SYS-STAGE-ARIS", name: "STAGE", scope: "SYS-ARIS" });
  const CATIA_STAGE = summary({ id: "ent:system:SYS-STAGE-CATIA", kind: "system", kind_label: "Система", key: "SYS-STAGE-CATIA", name: "STAGE", scope: "SYS-CATIA" });
  const RESOLVED = hypothesis({
    id: "7".repeat(32),
    subject: { label: "INT-AUD-D3", kind: "integration", resolution: "new", entity_id: null, candidates: [], proposed_key: "INT-AUD-D3" },
    predicate: "reads_from",
    predicate_label: "читает из",
    object: { label: "STAGE", kind: "system", resolution: "resolved", entity_id: ARIS_STAGE.id, candidates: [], proposed_key: null, entity_name: "STAGE", entity_scope: "SYS-ARIS" },
  });
  const AMBIGUOUS = hypothesis({
    id: "8".repeat(32),
    source_doc_id: "DEMO-RD-B",
    object: {
      label: "STAGE",
      kind: "system",
      resolution: "ambiguous",
      entity_id: null,
      candidates: [ARIS_STAGE.id, CATIA_STAGE.id],
      proposed_key: null,
      candidate_entities: [
        { id: ARIS_STAGE.id, name: "STAGE", scope: "SYS-ARIS", kind: "system" },
        { id: CATIA_STAGE.id, name: "STAGE", scope: "SYS-CATIA", kind: "system" },
      ],
    },
  });

  it("names the resolved entity and the options of an ambiguous name from the candidate itself — no extra requests", async () => {
    const calls = mockApi([...BASE, { path: /\/api\/relationship-discovery\/candidates/, body: list([RESOLVED, AMBIGUOUS]) }]);
    renderRoutes("/graph/discovery", ROUTES);
    const card = await screen.findByRole("article", { name: /INT-AUD-D3 читает из STAGE/ });
    const link = within(card).getByRole("link", { name: "STAGE" });
    expect(link).toHaveAttribute("href", `/graph/entities?entity=${encodeURIComponent(ARIS_STAGE.id)}`);
    expect(card).toHaveTextContent("«STAGE» → STAGE · SYS-STAGE-ARIS · Система · область SYS-ARIS");

    const ambiguous = screen.getByRole("article", { name: /INT-ARIS-CAT записывает в STAGE/ });
    const select = within(ambiguous).getByLabelText("Какая сущность «STAGE»");
    expect(within(select).getByRole("option", { name: "STAGE · SYS-STAGE-CATIA · область SYS-CATIA" })).toHaveValue(CATIA_STAGE.id);
    expect(within(select).getByRole("option", { name: "STAGE · SYS-STAGE-ARIS · область SYS-ARIS" })).toHaveValue(ARIS_STAGE.id);
    expect(calls.some((c) => c.url.includes("/api/entity-graph/"))).toBe(false);
  });

  it("an end the reader's graph does not name is «скрытая сущность» — never its key or name", async () => {
    const UNNAMED = hypothesis({
      id: "9".repeat(32),
      source_doc_id: "DEMO-RD-C",
      object: { label: "Шина", kind: "system", resolution: "resolved", entity_id: "ent:system:SYS-SECRET-BUS", candidates: [], proposed_key: null },
    });
    const PARTLY = hypothesis({
      id: "a".repeat(32),
      source_doc_id: "DEMO-RD-D",
      object: { ...AMBIGUOUS.object, candidate_entities: [{ id: ARIS_STAGE.id, name: "STAGE", scope: "SYS-ARIS", kind: "system" }] },
    });
    mockApi([...BASE, { path: /\/api\/relationship-discovery\/candidates/, body: list([UNNAMED, PARTLY]) }]);
    renderRoutes("/graph/discovery", ROUTES);
    const card = await screen.findByRole("article", { name: /INT-ARIS-CAT записывает в Шина/ });
    expect(card).toHaveTextContent("«Шина» → скрытая сущность");
    expect(card).not.toHaveTextContent("SYS-SECRET-BUS");
    const select = within(screen.getByRole("region", { name: /DEMO-RD-D/ })).getByLabelText("Какая сущность «STAGE»");
    expect(within(select).getByRole("option", { name: "скрытая сущность" })).toBeInTheDocument();
    expect(select).not.toHaveTextContent("SYS-STAGE-CATIA");
  });
});

describe("DEF-35 every card carries its own source revision; a stale one says what to do", () => {
  const FRESH = hypothesis({ id: "9".repeat(32), source_doc_id: "DEMO-RD-C", source_title: "Поток C", source_revision: "sha256:new1112222", current_source_revision: "sha256:new1112222", section: "Потоки", excerpt: "INT-ARIS-CAT writes into DATASET-NEW every week.", start_offset: 40 });
  const STALE = hypothesis({
    id: "0".repeat(32),
    source_doc_id: "DEMO-RD-C",
    source_title: "Поток C",
    source_revision: "sha256:old0003333",
    current_source_revision: "sha256:new1112222",
    review_state: "stale",
    section: "Потоки",
    excerpt: "INT-ARIS-CAT writes into DATASET-NEW every week.",
    start_offset: 12,
  });

  it("shows the revision a candidate was found in, marks the stale one and links each quote", async () => {
    mockApi([...BASE, { path: /\/api\/relationship-discovery\/candidates/, body: list([STALE, FRESH]) }]);
    renderRoutes("/graph/discovery?state=all", ROUTES);
    const group = await screen.findByRole("region", { name: /DEMO-RD-C/ });
    // the header names the document only: a single revision there would be wrong for one of the cards
    expect(within(group).getByRole("heading", { level: 2 })).not.toHaveTextContent(/ревизия/);
    const [stale, fresh] = within(group).getAllByRole("article");
    expect(stale).toHaveTextContent("Найдено в ревизии old0003333");
    expect(stale).toHaveTextContent("Устарела: документ изменился после поиска (сейчас ревизия new1112222)");
    expect(stale).toHaveTextContent(/запустите «Найти связи» заново/);
    expect(within(stale!).queryByRole("button", { name: "Принять" })).toBeNull();
    expect(fresh).toHaveTextContent("Найдено в ревизии new1112222");
    expect(fresh).not.toHaveTextContent(/Устарела/);
    const href = new URL(within(fresh!).getByRole("link", { name: "Открыть цитату в документе" }).getAttribute("href") ?? "", "http://x");
    expect(href.pathname).toBe("/documents/DEMO-RD-C");
    expect(href.searchParams.get("quote")).toBe(FRESH.excerpt);
    expect(href.searchParams.get("at")).toBe("40");
  });

  it("a candidate whose document moved on is marked stale even before the server says so", async () => {
    const MOVED = { ...FRESH, id: "c".repeat(32), current_source_revision: "sha256:next4444" };
    mockApi([...BASE, { path: /\/api\/relationship-discovery\/candidates/, body: list([MOVED]) }]);
    renderRoutes("/graph/discovery", ROUTES);
    const card = await screen.findByRole("article");
    expect(card).toHaveTextContent("Устарела: документ изменился после поиска (сейчас ревизия next4444)");
    expect(within(card).queryByRole("button", { name: "Принять" })).toBeNull();
  });
});

describe("DEF-45 a candidate whose draft ended without merge asks for a new decision", () => {
  const REJECTED_DRAFT = hypothesis({ id: "d".repeat(32), review_state: "draft_rejected", revision: 4, proposal_id: "p-old" });

  it("is labelled «Черновик отклонён», says how the draft ended and offers the decisions again — never a silent «принят»", async () => {
    const calls = mockApi([
      ...BASE,
      { path: /\/api\/relationship-discovery\/candidates\?/, body: list([REJECTED_DRAFT]) },
      { path: /\/api\/relationship-discovery\/candidates$/, body: list([REJECTED_DRAFT]) },
      {
        path: new RegExp(`/api/relationship-discovery/candidates/${"d".repeat(32)}$`),
        body: {
          ...REJECTED_DRAFT,
          events: [
            { action: "submit", actor: "demo", reason: null, request_id: "r1", source_revision: "sha256:aaa", created_at: 1, before: {}, after: { review_state: "submitted" } },
            { action: "draft_rejected", actor: "reviewer", reason: "Связь описана неверно", request_id: null, source_revision: "sha256:aaa", created_at: 2, before: {}, after: { review_state: "draft_rejected", draft_outcome: "merge_request_closed", proposal_id: "p-old" } },
          ],
        },
      },
      { method: "POST", path: /\/review$/, body: { ...REJECTED_DRAFT, review_state: "accepted_for_submission", revision: 5, events: [] } },
    ]);
    renderRoutes("/graph/discovery", ROUTES);
    const card = await screen.findByRole("article", { name: /INT-ARIS-CAT записывает в DATASET-NEW/ });
    expect(within(card).getByText("Черновик отклонён")).toBeInTheDocument();
    expect(card).not.toHaveTextContent(/Принята/);
    expect(within(card).queryByRole("checkbox")).toBeNull();
    expect(await within(card).findByText(/MR закрыт в GitLab/)).toBeInTheDocument();
    expect(card).toHaveTextContent("«Связь описана неверно»");
    expect(within(card).getByRole("link", { name: "Закрытый черновик" })).toHaveAttribute("href", "/proposals/p-old");
    expect(within(card).getByRole("button", { name: "Нужно больше данных" })).toBeEnabled();
    expect(within(card).getByRole("button", { name: "Отклонить" })).toBeDisabled();
    await userEvent.click(within(card).getByRole("button", { name: "Принять заново" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ action: "accept", expected_source_revision: "sha256:aaa", expected_revision: 4 });
  });
});

describe("DEF-30 conflicts are shown by kind; a reason is required only when a conflict requires it", () => {
  const NEGATION = { kind: "negation" as const, source_doc_id: "DEMO-RD-N", excerpt: "INT-ARIS-CAT does not write into DATASET-NEW.", start_offset: 5, end_offset: 50, requires_reason: true, message: "Документ DEMO-RD-N отрицает эту связь." };
  const OPPOSITE = { kind: "opposite_direction" as const, source_doc_id: "DEMO-RD-O", excerpt: "INT-ARIS-CAT reads from DATASET-NEW.", start_offset: null, end_offset: null, requires_reason: true, message: "Документ DEMO-RD-O описывает поток в обратном направлении: INT-ARIS-CAT читает из DATASET-NEW." };
  const COMPETING = { kind: "competing_constraint" as const, source_doc_id: "DEMO-RD-K", excerpt: "RULE-K applies to DATASET-NEW.", start_offset: 3, end_offset: 30, requires_reason: false, message: "Документ DEMO-RD-K применяет к DATASET-NEW другое ограничение — RULE-K: проверьте, что они не исключают друг друга." };

  it("names each kind with its message and asks for a reason before accepting a contradicted relation", async () => {
    const C = hypothesis({ id: "1".repeat(32), conflicts: [NEGATION, OPPOSITE, COMPETING] });
    const calls = mockApi([
      ...BASE,
      { path: /\/api\/relationship-discovery\/candidates/, body: list([C]) },
      { method: "POST", path: /\/review$/, body: { ...C, review_state: "accepted_for_submission", revision: 2, events: [] } },
    ]);
    renderRoutes("/graph/discovery", ROUTES);
    const card = await screen.findByRole("article");
    const conflicts = within(card).getByRole("list", { name: "Противоречия" });
    const items = within(conflicts).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Отрицается: Документ DEMO-RD-N отрицает эту связь.");
    expect(items[1]).toHaveTextContent("Обратное направление: Документ DEMO-RD-O описывает поток в обратном направлении");
    expect(items[2]).toHaveTextContent("Другое ограничение (предупреждение): Документ DEMO-RD-K применяет к DATASET-NEW другое ограничение");
    expect(items[2]).toHaveClass("candidate__conflict--warning");
    expect(within(items[0]!).getByRole("link", { name: /DEMO-RD-N/ }).getAttribute("href")).toContain("/documents/DEMO-RD-N?quote=");
    // the opposite statement has no quote offsets: the link still opens the quote (searched as text)
    expect(within(items[1]!).getByRole("link", { name: /DEMO-RD-O/ }).getAttribute("href")).toContain("/documents/DEMO-RD-O?quote=");
    expect(within(card).getByRole("button", { name: "Принять" })).toBeDisabled();
    expect(card).toHaveTextContent("Чтобы принять, нужен комментарий: связи противоречит другой документ.");
    await userEvent.type(within(card).getByLabelText("Комментарий к решению"), "Обратный поток описан в устаревшем разделе");
    await userEvent.click(within(card).getByRole("button", { name: "Принять" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ action: "accept", reason: "Обратный поток описан в устаревшем разделе" });
  });

  it("a competing constraint is a warning only: accept needs no reason", async () => {
    const C = hypothesis({ id: "2".repeat(32), conflicts: [COMPETING] });
    mockApi([...BASE, { path: /\/api\/relationship-discovery\/candidates/, body: list([C]) }]);
    renderRoutes("/graph/discovery", ROUTES);
    const card = await screen.findByRole("article");
    expect(within(card).getByRole("listitem")).toHaveTextContent("Другое ограничение (предупреждение)");
    expect(within(card).getByRole("button", { name: "Принять" })).toBeEnabled();
    expect(card).not.toHaveTextContent("Чтобы принять, нужен комментарий");
  });
});

describe("DEF-44 a rejection needs a non-blank reason — in the page and on the server", () => {
  it("keeps «Отклонить» disabled for a blank comment and shows the server's 422 on the card", async () => {
    const C = hypothesis({ id: "3".repeat(32) });
    const calls = mockApi([
      ...BASE,
      { path: /\/api\/relationship-discovery\/candidates/, body: list([C]) },
      {
        method: "POST",
        path: /\/review$/,
        status: 422,
        body: { code: "rejection_reason_required", message: "Укажите причину отклонения: она попадёт в журнал, а гипотеза больше не появится.", request_id: "t" },
      },
    ]);
    renderRoutes("/graph/discovery", ROUTES);
    const card = await screen.findByRole("article");
    const reject = within(card).getByRole("button", { name: "Отклонить" });
    expect(reject).toBeDisabled();
    expect(reject).toHaveAccessibleDescription("Отклонить можно только с комментарием: он попадёт в журнал.");
    await userEvent.type(within(card).getByLabelText("Комментарий к решению"), "   ");
    expect(reject).toBeDisabled();
    await userEvent.clear(within(card).getByLabelText("Комментарий к решению"));
    await userEvent.type(within(card).getByLabelText("Комментарий к решению"), "Дубль связи из DEMO-RD-B");
    await userEvent.click(reject);
    expect(await within(card).findByRole("alert")).toHaveTextContent("Укажите причину отклонения: она попадёт в журнал");
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ action: "reject", reason: "Дубль связи из DEMO-RD-B" });
  });
});

describe("DEF-31 a run says honestly what read the documents", () => {
  const RUN = {
    id: "r".repeat(32),
    actor: "demo",
    mode: "model" as const,
    state: "completed" as const,
    created_at: 1,
    started_at: 1,
    finished_at: 2,
    documents_total: 12,
    documents_done: 12,
    candidates: 4,
    negatives: 1,
    unsupported: 2,
    suppressed: 1,
    already_verified: 0,
    superseded: 1,
    model_calls: 3,
    documents_model: 3,
    documents_rules_only: 8,
    documents_failed: 1,
    model_provider: "mock",
    model_version: "m1",
    prompt_version: "skh-relations/2",
    note: "Модель проверила 3 из 12 документов: исчерпан лимит 3 вызовов модели за прогон, остальные 9 — только по правилам. Ошибка в DEMO-RD-X.",
  };

  it("shows the model / rules-only / failed counters and the run's own note for the last run", async () => {
    mockApi([
      { path: /\/api\/relationship-discovery\/status$/, body: { model_available: true, schema_version: 2, limits: {}, note: null } },
      { path: /\/api\/relationship-discovery\/runs$/, body: [RUN] },
      { path: /\/api\/relationship-discovery\/candidates/, body: list([]) },
    ]);
    renderRoutes("/graph/discovery", ROUTES);
    const runs = await screen.findByRole("region", { name: "Поиск связей" });
    const summary = await within(runs).findByText(/Последний прогон/);
    const block = summary.closest(".discovery__run") as HTMLElement;
    expect(block).toHaveTextContent("Последний прогон: готово — документов 12 из 12, новых гипотез 4");
    expect(block).toHaveTextContent("Проверила модель: 3 из 12 · только правила: 8 · с ошибкой: 1");
    expect(block).toHaveTextContent("отброшено без опоры 2, ранее отклонённых не показано 1, уже исправленных человеком не создано 1");
    expect(block).toHaveTextContent(RUN.note);
    expect(block.querySelector(".discovery__run-failed")).not.toBeNull();
  });

  it("a rules-only run says so instead of implying a model", async () => {
    const RULES = { ...RUN, mode: "rules" as const, documents_model: 0, documents_rules_only: 12, documents_failed: 0, note: null, model_calls: 0 };
    mockApi([
      { path: /\/api\/relationship-discovery\/status$/, body: { model_available: false, schema_version: 2, limits: {}, note: null } },
      { path: /\/api\/relationship-discovery\/runs$/, body: [RULES] },
      { path: /\/api\/relationship-discovery\/candidates/, body: list([]) },
    ]);
    renderRoutes("/graph/discovery", ROUTES);
    const summary = await screen.findByText(/Последний прогон/);
    const block = summary.closest(".discovery__run") as HTMLElement;
    expect(block).toHaveTextContent("Проверила модель: 0 из 12 · только правила: 12");
    expect(block).not.toHaveTextContent("с ошибкой");
  });
});
