import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CandidatePage, RelationCandidate } from "../api/types";
import { RelationshipDiscoveryPage } from "../pages/RelationshipDiscoveryPage";
import { hypothesis } from "./entityReviewFixtures";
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
