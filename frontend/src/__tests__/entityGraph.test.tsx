import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { EntityDetail, EntityPage, EntitySubgraph, EntitySummary } from "../api/types";
import { EntityGraphPage } from "../pages/EntityGraphPage";
import { mockApi, renderRoutes } from "./helpers";

/* M9 «Предметные сущности»: entities by kind (paged), an inspector with typed relations and their evidence (quote,
 * document, revision), verified only by default, unconfirmed ones only on request, and a neighbourhood on the map. */

afterEach(() => vi.restoreAllMocks());

const ROUTES = { "/graph/entities": <EntityGraphPage /> };

function summary(overrides: Partial<EntitySummary>): EntitySummary {
  return {
    id: "ent:integration:INT-ARIS-CAT",
    kind: "integration",
    kind_label: "Интеграция",
    key: "INT-ARIS-CAT",
    name: "ARIS → Catalog",
    aliases: [],
    status: "verified",
    degree: 2,
    sources: 1,
    synthetic: true,
    scope: null,
    ...overrides,
  };
}

const ARIS = summary({ id: "ent:system:SYS-ARIS", kind: "system", kind_label: "Система", key: "SYS-ARIS", name: "ARIS", degree: 1 });
const FLOW = summary({});
const CAT = summary({ id: "ent:system:SYS-CAT", kind: "system", kind_label: "Система", key: "SYS-CAT", name: "Data Catalog", degree: 1 });

function page(items: EntitySummary[], next: string | null = null): EntityPage {
  return { items, total: 4, next_cursor: next, generation: "g7", stale: false, fingerprint: "f", ontology_version: "skh-entities/1" };
}

const EVIDENCE = {
  document_id: "DEMO-INT-001",
  document_title: "ARIS → Catalog: обзор потока",
  revision: "sha256:1a2b3c4d5e6f7a8b",
  status: "approved",
  field: "entity_relations[1]",
  path: "integrations/DEMO-INT-001.md",
  section: "Источник и получатель",
  start_offset: 10,
  end_offset: 60,
  excerpt: "Поток только читает ARIS и только пишет в каталог",
  snippet_hash: "h",
  url: "/documents/DEMO-INT-001",
};

const DETAIL: EntityDetail = {
  ...FLOW,
  description: null,
  provenance: [{ ...EVIDENCE, field: "entities[0]", excerpt: "ARIS → Catalog" }],
  relations: [
    { id: "r1", predicate: "reads_from", predicate_label: "читает из", direction: "out", other: ARIS, status: "verified", evidence: [EVIDENCE] },
    { id: "r2", predicate: "writes_to", predicate_label: "записывает в", direction: "out", other: CAT, status: "verified", evidence: [EVIDENCE] },
  ],
  documents: [{ id: "DEMO-INT-001", title: "ARIS → Catalog: обзор потока", status: "approved", revision: "sha256:1a2b", url: "/documents/DEMO-INT-001" }],
  diagnostics: [],
  generation: "g7",
  stale: false,
  ontology_version: "skh-entities/1",
};

const NEAR: EntitySubgraph = {
  nodes: [FLOW, ARIS, CAT],
  edges: [
    { id: "r1", source: FLOW.id, target: ARIS.id, predicate: "reads_from", predicate_label: "читает из", status: "verified", evidence: [EVIDENCE] },
    { id: "r2", source: FLOW.id, target: CAT.id, predicate: "writes_to", predicate_label: "записывает в", status: "verified", evidence: [EVIDENCE] },
  ],
  focus: FLOW.id,
  total_nodes: 3,
  partial: false,
  next_cursor: null,
  generation: "g7",
  stale: false,
};

describe("Предметные сущности", () => {
  it("lists verified entities by kind and pages with the server cursor", async () => {
    const calls = mockApi([
      { path: /\/api\/entity-graph\/entities\?.*cursor=c1/, body: page([summary({ id: "ent:constraint:RULE-1", kind: "constraint", kind_label: "Ограничение / правило", key: "RULE-1", name: "Правило" })]) },
      { path: /\/api\/entity-graph\/entities/, body: page([ARIS, CAT, FLOW], "c1") },
    ]);
    renderRoutes("/graph/entities", ROUTES);
    const list = await screen.findByRole("list", { name: "Сущности" });
    expect(within(list).getAllByRole("button").map((b) => b.textContent)).toEqual([
      expect.stringContaining("ARIS"),
      expect.stringContaining("Data Catalog"),
      expect.stringContaining("ARIS → Catalog"),
    ]);
    expect(screen.getByText(/Показаны только подтверждённые/)).toBeInTheDocument();
    expect(calls[0]?.url).not.toContain("status=");
    await userEvent.click(screen.getByRole("button", { name: "Показать ещё" }));
    expect(await within(list).findByText("Правило")).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes("cursor=c1"))).toBe(true);
  });

  it("shows unconfirmed entities only on request", async () => {
    const calls = mockApi([{ path: /\/api\/entity-graph\/entities/, body: page([FLOW]) }]);
    renderRoutes("/graph/entities", ROUTES);
    await screen.findByRole("list", { name: "Сущности" });
    await userEvent.click(screen.getByRole("checkbox", { name: /неутверждённые и устаревшие/ }));
    await waitFor(() => expect(calls.some((c) => c.url.includes("status=all"))).toBe(true));
  });

  it("opens an entity: typed relations with the exact quote, document and revision; the neighbourhood on the map", async () => {
    mockApi([
      { path: /\/api\/entity-graph\/entities\/ent%3Aintegration%3AINT-ARIS-CAT\/neighbors/, body: NEAR },
      { path: /\/api\/entity-graph\/entities\/ent%3Aintegration%3AINT-ARIS-CAT(\?|$)/, body: DETAIL },
      { path: /\/api\/entity-graph\/entities/, body: page([ARIS, CAT, FLOW]) },
    ]);
    renderRoutes(`/graph/entities?entity=${encodeURIComponent(FLOW.id)}`, ROUTES);
    const panel = await screen.findByRole("region", { name: "Сущность ARIS → Catalog" });
    expect(within(panel).getByText("Подтверждено")).toBeInTheDocument();
    const writes = within(panel).getByRole("listitem", { name: /записывает в Data Catalog/ });
    expect(within(writes).getByText("Поток только читает ARIS и только пишет в каталог")).toBeInTheDocument();
    // the evidence opens the document at the quote, not at its top (DEF-23)
    const href = new URL(within(writes).getByRole("link", { name: /ARIS → Catalog: обзор потока/ }).getAttribute("href") ?? "", "http://x");
    expect(href.pathname).toBe("/documents/DEMO-INT-001");
    expect(href.searchParams.get("quote")).toBe("Поток только читает ARIS и только пишет в каталог");
    expect(href.searchParams.get("section")).toBe("Источник и получатель");
    expect(href.searchParams.get("at")).toBe("10");
    expect(within(writes).getByText(/ревизия 1a2b3c4d5e…/)).toBeInTheDocument();
    expect(await screen.findByRole("group", { name: /Схема графа: 3 узла, 2 связи/ })).toBeInTheDocument();
  });

  it("names the approving merge request in the evidence only when the server matched it exactly (DEF-19)", async () => {
    const approved = { ...EVIDENCE, merge_request_url: "https://gitlab.example.test/skh/knowledge/-/merge_requests/7", merge_proposal_id: "p-7" };
    const unsafe = { ...EVIDENCE, document_title: "Другой документ", merge_request_url: "javascript:alert(1)", merge_proposal_id: null };
    const detail: EntityDetail = {
      ...DETAIL,
      relations: [
        { ...DETAIL.relations[0]!, evidence: [EVIDENCE] },
        { ...DETAIL.relations[1]!, evidence: [approved, unsafe] },
      ],
    };
    mockApi([
      { path: /\/api\/entity-graph\/entities\/ent%3Aintegration%3AINT-ARIS-CAT\/neighbors/, body: NEAR },
      { path: /\/api\/entity-graph\/entities\/ent%3Aintegration%3AINT-ARIS-CAT(\?|$)/, body: detail },
      { path: /\/api\/entity-graph\/entities/, body: page([ARIS, CAT, FLOW]) },
    ]);
    renderRoutes(`/graph/entities?entity=${encodeURIComponent(FLOW.id)}`, ROUTES);
    const panel = await screen.findByRole("region", { name: "Сущность ARIS → Catalog" });
    const writes = within(panel).getByRole("listitem", { name: /записывает в Data Catalog/ });
    const mr = within(writes).getByRole("link", { name: "утверждено в MR" });
    expect(mr).toHaveAttribute("href", "https://gitlab.example.test/skh/knowledge/-/merge_requests/7");
    expect(mr).toHaveAttribute("rel", expect.stringContaining("noopener"));
    expect(within(writes).getByRole("link", { name: "черновик" })).toHaveAttribute("href", "/drafts/p-7");
    expect(within(writes).getAllByRole("link", { name: "утверждено в MR" })).toHaveLength(1);
    const reads = within(panel).getByRole("listitem", { name: /читает из ARIS/ });
    expect(within(reads).queryByText(/утверждено в MR/)).toBeNull();
  });

  it("hypotheses are an opt-in dashed overlay, never part of the verified neighbourhood", async () => {
    const hypothesis = {
      id: "d".repeat(32), source_doc_id: "DEMO-INT-001", source_title: "ARIS → Catalog", source_revision: "r", current_source_revision: "r",
      source_status: "approved", triple_key: "t", supporting_documents: 1, extraction_run_id: "r".repeat(32),
      subject: { label: "INT-ARIS-CAT", kind: "integration", resolution: "resolved", entity_id: FLOW.id, candidates: [], proposed_key: null },
      predicate: "writes_to", predicate_label: "записывает в",
      object: { label: "DATASET-NEW", kind: "dataset", resolution: "new", entity_id: null, candidates: [], proposed_key: "DATASET-NEW" },
      section: null, start_offset: 0, end_offset: 10, excerpt: "q", excerpt_hash: "h", confidence: 0.7, method: "rule", certainty: "explicit",
      explanation: "e", model_provider: null, model_version: null, prompt_version: null, review_state: "pending_review", reviewer: null,
      reviewed_at: null, rejection_reason: null, supersedes_candidate: null, proposal_id: null, revision: 1, created_at: 1, conflicts: [],
    };
    const calls = mockApi([
      { path: /\/api\/relationship-discovery\/candidates/, body: { items: [hypothesis], total: 1, counts: {} } },
      { path: /\/api\/entity-graph\/entities\/ent%3Aintegration%3AINT-ARIS-CAT\/neighbors/, body: NEAR },
      { path: /\/api\/entity-graph\/entities\/ent%3Aintegration%3AINT-ARIS-CAT(\?|$)/, body: DETAIL },
      { path: /\/api\/entity-graph\/entities/, body: page([ARIS, CAT, FLOW]) },
    ]);
    renderRoutes(`/graph/entities?entity=${encodeURIComponent(FLOW.id)}`, ROUTES);
    expect(await screen.findByRole("group", { name: /Схема графа: 3 узла, 2 связи/ })).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes("relationship-discovery"))).toBe(false); // opt-in
    await userEvent.click(screen.getByRole("checkbox", { name: /Показать гипотезы/ }));
    expect(await screen.findByRole("group", { name: /Схема графа: 4 узла, 3 связи/ })).toBeInTheDocument();
    // the bar's «Пунктир — гипотеза…» became the map's legend (DEF-21): a hypothesis has its own style there
    expect(within(screen.getByRole("list", { name: "Условные обозначения карты" })).getByText(/Гипотеза из «Связей на проверке»/)).toBeInTheDocument();
    expect(document.querySelector(`[data-edge-id="hyp:${"d".repeat(32)}"]`)).toHaveClass("graph-edge--hypothesis");
  });

  it("an unknown or hidden entity says so without details", async () => {
    mockApi([
      { path: /\/api\/entity-graph\/entities\/ent%3Asystem%3ASYS-NOPE/, status: 404, body: { code: "entity_not_found", message: "Сущность не найдена.", request_id: "t" } },
      { path: /\/api\/entity-graph\/entities/, body: page([]) },
    ]);
    renderRoutes(`/graph/entities?entity=${encodeURIComponent("ent:system:SYS-NOPE")}`, ROUTES);
    expect(await screen.findByText(/Сущность не найдена или недоступна/)).toBeInTheDocument();
  });
});
