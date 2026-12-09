import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { DiscoveryRun } from "../api/types";
import { ProposalDetailPage } from "../pages/ProposalDetailPage";
import { ProposalsPage } from "../pages/ProposalsPage";
import { RelationshipDiscoveryPage } from "../pages/RelationshipDiscoveryPage";
import { proposal, proposalSummary } from "./fixtures";
import { mockApi, renderAt, renderRoutes } from "./helpers";

/* PRE-05 (M14): the server withholds what a reader created from a document they no longer see (the base of a draft,
 * a document of a discovery run). The UI names that neutrally — never an empty link, never «0 из 0» as if it were a
 * result, never a link to a document the reader cannot open. */

const DRAFT_WITHHELD =
  "Исходный документ черновика больше недоступен вам: содержание черновика скрыто.";
const RUN_WITHHELD =
  "Часть документов этого прогона больше недоступна вам: счётчики и примечание прогона скрыты.";
const ID = "a".repeat(32);

const WITHHELD = {
  document_id: "",
  document_title: "",
  reason: "",
  base_revision: "",
  additions: 0,
  deletions: 0,
  withheld: true,
  warnings: [DRAFT_WITHHELD],
};

describe("PRE-05 withheld drafts", () => {
  it("the list names a withheld draft neutrally and says why its content is hidden", async () => {
    mockApi([
      {
        path: "/api/drafts",
        body: { items: [proposalSummary(WITHHELD)], total: 1 },
      },
    ]);
    renderAt("/proposals", "/proposals", <ProposalsPage />);
    const links = await screen.findAllByRole("link", {
      name: "Исходный документ недоступен",
    });
    expect(links.length).toBeGreaterThan(0);
    for (const link of links)
      expect(link).toHaveAttribute("href", `/proposals/${ID}`);
    expect(screen.getAllByText(DRAFT_WITHHELD).length).toBeGreaterThan(0);
    expect(document.querySelector("code.doc-id:empty")).toBeNull();
  });

  it("the card of a withheld draft links to no document and shows the warning", async () => {
    mockApi([
      {
        path: `/api/drafts/${ID}`,
        body: proposal({
          ...WITHHELD,
          is_stale: true,
          can_submit: false,
          can_mark_ready: false,
        }),
      },
    ]);
    renderAt(`/proposals/${ID}`, "/proposals/:id", <ProposalDetailPage />);
    const heading = await screen.findByRole("heading", { level: 1 });
    expect(heading).toHaveTextContent("исходный документ недоступен");
    expect(within(heading).queryByRole("link")).toBeNull();
    expect(document.querySelector('a[href="/documents/"]')).toBeNull();
    expect(screen.getAllByText(DRAFT_WITHHELD).length).toBeGreaterThan(0);
  });
});

describe("PRE-05 withheld discovery runs", () => {
  const RUN: DiscoveryRun & { withheld: boolean } = {
    id: "r1",
    actor: "demo",
    mode: "rules",
    state: "completed",
    created_at: 1,
    started_at: 1,
    finished_at: 2,
    documents_total: 0,
    documents_done: 0,
    candidates: 0,
    negatives: 0,
    unsupported: 0,
    suppressed: 0,
    already_verified: 0,
    superseded: 0,
    model_calls: 0,
    documents_model: 0,
    documents_rules_only: 0,
    documents_failed: 0,
    model_provider: null,
    model_version: null,
    prompt_version: null,
    note: RUN_WITHHELD,
    withheld: true,
  };

  it("a withheld run shows its state and the server's note, not zero counts as a result", async () => {
    mockApi([
      {
        path: /\/api\/relationship-discovery\/status$/,
        body: {
          model_available: false,
          schema_version: 2,
          limits: {},
          note: null,
        },
      },
      { path: /\/api\/relationship-discovery\/runs$/, body: [RUN] },
      {
        path: /\/api\/relationship-discovery\/candidates/,
        body: { items: [], total: 0, counts: {} },
      },
    ]);
    renderRoutes("/graph/discovery", {
      "/graph/discovery": <RelationshipDiscoveryPage />,
    });
    const summary = await screen.findByText(/Последний прогон/);
    const block = summary.closest(".discovery__run") as HTMLElement;
    expect(block).toHaveTextContent("Последний прогон: готово");
    expect(block).toHaveTextContent(RUN_WITHHELD);
    expect(block).not.toHaveTextContent("из 0");
    expect(block).not.toHaveTextContent("Проверила модель");
  });
});
