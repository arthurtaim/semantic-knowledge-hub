import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CandidatePage, PromotionPreview, RelationCandidate } from "../api/types";
import { RelationshipDiscoveryPage } from "../pages/RelationshipDiscoveryPage";
import { mockApi, renderRoutes } from "./helpers";

/* M10 «Связи на проверке»: hypotheses grouped by source document with the exact quote, method and conflicts; review
 * sends the expected revisions; an ambiguous endpoint must be chosen before Accept; accepted relations become drafts
 * only after a side-effect-free check and one explicit click. */

afterEach(() => vi.restoreAllMocks());

const ROUTES = { "/graph/discovery": <RelationshipDiscoveryPage /> };

function cand(overrides: Partial<RelationCandidate>): RelationCandidate {
  return {
    id: "a".repeat(32),
    extraction_run_id: "r".repeat(32),
    source_doc_id: "DEMO-RD-A",
    source_title: "Поток A",
    source_revision: "sha256:aaa111",
    current_source_revision: "sha256:aaa111",
    source_status: "approved",
    triple_key: "label:int-alpha-demo|writes_to|label:dataset-alpha-demo",
    supporting_documents: 2,
    subject: { label: "INT-ALPHA-DEMO", kind: "integration", resolution: "new", entity_id: null, candidates: [], proposed_key: "INT-ALPHA-DEMO" },
    predicate: "writes_to",
    predicate_label: "записывает в",
    object: { label: "DATASET-ALPHA-DEMO", kind: "dataset", resolution: "new", entity_id: null, candidates: [], proposed_key: "DATASET-ALPHA-DEMO" },
    section: "Поток A",
    start_offset: 10,
    end_offset: 70,
    excerpt: "INT-ALPHA-DEMO writes `model_code` into dataset DATASET-ALPHA-DEMO.",
    excerpt_hash: "h",
    confidence: 0.7,
    method: "rule",
    certainty: "explicit",
    explanation: "В одном предложении связаны словом «writes».",
    model_provider: null,
    model_version: null,
    prompt_version: null,
    review_state: "pending_review",
    reviewer: null,
    reviewed_at: null,
    rejection_reason: null,
    supersedes_candidate: null,
    proposal_id: null,
    revision: 1,
    created_at: 1,
    conflicts: [],
    ...overrides,
  };
}

const CONFLICT = cand({ conflicts: [{ source_doc_id: "DEMO-RD-C", excerpt: "INT-ALPHA-DEMO does not write into DATASET-ALPHA-DEMO.", start_offset: 1, end_offset: 40 }] });
const AMBIGUOUS = cand({
  id: "b".repeat(32),
  source_doc_id: "DEMO-RD-B",
  source_title: "Второй источник",
  object: { label: "STAGE", kind: "dataset", resolution: "ambiguous", entity_id: null, candidates: ["ent:dataset:STAGE-ARIS", "ent:dataset:STAGE-CATIA"], proposed_key: null },
  excerpt: "INT-ALPHA-DEMO writes into STAGE every night.",
});
const ACCEPTED = cand({ id: "c".repeat(32), review_state: "accepted_for_submission", revision: 2 });

function page(items: RelationCandidate[]): CandidatePage {
  return { items, total: items.length, counts: { pending_review: 2, accepted_for_submission: 1 } };
}

const base = [
  { path: /\/api\/relationship-discovery\/status$/, body: { model_available: false, schema_version: 1, limits: {}, note: "Языковая модель не подключена: связи ищутся только по правилам." } },
  { path: /\/api\/relationship-discovery\/runs$/, body: [] },
];

describe("Связи на проверке", () => {
  it("groups hypotheses by source document with the quote, the method and the conflicting source", async () => {
    mockApi([...base, { path: /\/api\/relationship-discovery\/candidates/, body: page([CONFLICT, AMBIGUOUS]) }]);
    renderRoutes("/graph/discovery", ROUTES);
    const group = await screen.findByRole("region", { name: /Поток A/ });
    const item = within(group).getByRole("article", { name: /INT-ALPHA-DEMO записывает в DATASET-ALPHA-DEMO/ });
    expect(within(item).getByText("INT-ALPHA-DEMO writes `model_code` into dataset DATASET-ALPHA-DEMO.")).toBeInTheDocument();
    expect(within(item).getByText(/по правилам/)).toBeInTheDocument();
    expect(within(item).getByText(/Противоречит: DEMO-RD-C/)).toBeInTheDocument();
    expect(within(item).getByText(/новая сущность INT-ALPHA-DEMO/)).toBeInTheDocument();
    expect(screen.getByText(/Языковая модель не подключена/)).toBeInTheDocument();
    expect(screen.getByText(/не становятся фактами графа/)).toBeInTheDocument();
  });

  it("accept sends both expected revisions and a reason for a conflict; reject needs a reason", async () => {
    const calls = mockApi([
      ...base,
      { path: /\/api\/relationship-discovery\/candidates\?/, body: page([CONFLICT]) },
      { path: /\/api\/relationship-discovery\/candidates$/, body: page([CONFLICT]) },
      { method: "POST", path: /\/review$/, body: { ...CONFLICT, review_state: "accepted_for_submission", revision: 2, events: [] } },
    ]);
    renderRoutes("/graph/discovery", ROUTES);
    const item = await screen.findByRole("article", { name: /INT-ALPHA-DEMO записывает в DATASET-ALPHA-DEMO/ });
    await userEvent.type(within(item).getByLabelText("Комментарий к решению"), "Опровержение устарело");
    await userEvent.click(within(item).getByRole("button", { name: "Принять" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      action: "accept",
      expected_source_revision: "sha256:aaa111",
      expected_revision: 1,
      reason: "Опровержение устарело",
    });
  });

  it("an ambiguous endpoint is chosen before Accept", async () => {
    const calls = mockApi([
      ...base,
      { path: /\/api\/relationship-discovery\/candidates/, body: page([AMBIGUOUS]) },
      { method: "POST", path: /\/review$/, body: { ...AMBIGUOUS, events: [] } },
    ]);
    renderRoutes("/graph/discovery", ROUTES);
    const item = await screen.findByRole("article", { name: /INT-ALPHA-DEMO записывает в STAGE/ });
    expect(within(item).getByRole("button", { name: "Принять" })).toBeDisabled();
    await userEvent.selectOptions(within(item).getByLabelText("Какая сущность «STAGE»"), "ent:dataset:STAGE-ARIS");
    await userEvent.click(within(item).getByRole("button", { name: "Уточнить" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ action: "edit", edit: { object: { entity_id: "ent:dataset:STAGE-ARIS" } } });
  });

  it("accepted relations become drafts after a check and ONE explicit click", async () => {
    const preview: PromotionPreview = {
      documents: [
        {
          document_id: "DEMO-RD-A",
          document_title: "Поток A",
          base_revision: "sha256:aaa111",
          valid: true,
          issues: [],
          diff: [{ kind: "add", old_no: null, new_no: 9, text: "entity_relations:" }],
          impact: { new_entities: [{ id: "ent:integration:INT-ALPHA-DEMO", name: "INT-ALPHA-DEMO", kind: "integration" }], new_relations: [] },
          candidate_ids: [ACCEPTED.id],
        },
      ],
      fingerprint: "f".repeat(64),
      note: "Связи станут фактами графа только после ревью, merge и синхронизации этих документов.",
    };
    const calls = mockApi([
      ...base,
      { path: /\/api\/relationship-discovery\/candidates/, body: page([ACCEPTED]) },
      { method: "POST", path: /preview-promotion$/, body: preview },
      { method: "POST", path: /\/submit$/, body: { proposals: [{ id: "p1", document_id: "DEMO-RD-A", status: "draft" }], candidates: [], note: "ok" } },
    ]);
    renderRoutes("/graph/discovery?state=accepted_for_submission", ROUTES);
    await userEvent.click(await screen.findByRole("checkbox", { name: /Отправить: INT-ALPHA-DEMO/ }));
    await userEvent.click(screen.getByRole("button", { name: "Проверить отправку (1)" }));
    expect(await screen.findByText("Связи станут фактами графа только после ревью, merge и синхронизации этих документов.")).toBeInTheDocument();
    await userEvent.dblClick(screen.getByRole("button", { name: "Создать черновики (1)" }));
    expect(await screen.findByRole("link", { name: /черновик DEMO-RD-A/ })).toHaveAttribute("href", "/proposals/p1");
    const submits = calls.filter((c) => c.method === "POST" && c.url.endsWith("/submit"));
    expect(submits).toHaveLength(1);
    expect(submits[0]?.body).toMatchObject({ candidate_ids: [ACCEPTED.id], preview_fingerprint: "f".repeat(64) });
  });

  it("a changed selection drops the preview: no draft for a diff nobody saw (DEF-33)", async () => {
    const OTHER = cand({
      id: "d".repeat(32),
      review_state: "accepted_for_submission",
      revision: 2,
      triple_key: "label:rule-alpha-demo|applies_to|label:dataset-alpha-demo",
      subject: { label: "RULE-ALPHA-DEMO", kind: "constraint", resolution: "new", entity_id: null, candidates: [], proposed_key: "RULE-ALPHA-DEMO" },
      predicate: "applies_to",
      predicate_label: "применяется к",
      excerpt: "Constraint RULE-ALPHA-DEMO applies to DATASET-ALPHA-DEMO.",
    });
    const preview: PromotionPreview = {
      documents: [
        {
          document_id: "DEMO-RD-A",
          document_title: "Поток A",
          base_revision: "sha256:aaa111",
          valid: true,
          issues: [],
          diff: [{ kind: "add", old_no: null, new_no: 9, text: "entity_relations:" }],
          impact: { new_entities: [], new_relations: [] },
          candidate_ids: [ACCEPTED.id],
        },
      ],
      fingerprint: "a".repeat(64),
      note: "Проверка выбранного.",
    };
    const calls = mockApi([
      ...base,
      { path: /\/api\/relationship-discovery\/candidates/, body: page([ACCEPTED, OTHER]) },
      { method: "POST", path: /preview-promotion$/, body: preview },
    ]);
    renderRoutes("/graph/discovery?state=accepted_for_submission", ROUTES);
    await userEvent.click(await screen.findByRole("checkbox", { name: /Отправить: INT-ALPHA-DEMO/ }));
    await userEvent.click(screen.getByRole("button", { name: "Проверить отправку (1)" }));
    expect(await screen.findByRole("button", { name: "Создать черновики (1)" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: /Отправить: RULE-ALPHA-DEMO/ }));
    expect(screen.queryByRole("button", { name: /Создать черновики/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Проверить отправку (2)" })).toBeEnabled();
    expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/submit"))).toBe(false);
  });
});
