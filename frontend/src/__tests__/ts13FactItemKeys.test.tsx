import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AskResponse, SystemFact } from "../api/types";
import { SystemFacts } from "../components/SystemFacts";
import { supportedAnswer } from "./fixtures";
import { renderAt } from "./helpers";

/*
 * M14.1 TS-13 (inherited from M13, present in the base): two links to the same document — e.g. «consumes» and
 * «produces» — are two items of one fact with the same kind and id. Each is shown, and React never sees two children
 * with one key (a console error on the stand, §15.4 «no React-key errors»).
 */

const links: SystemFact = {
  ref: "F1",
  tool: "graph_inspect",
  operation: "links",
  label: "Связи документа DEMO-INT-004",
  value: 2,
  unit: "relations",
  effective_filters: {},
  definition: null,
  access_scope: "visible_to_request_context",
  source: "skh_knowledge_graph",
  generation: "g3",
  as_of: "2026-12-10T09:00:00Z",
  items: [
    { id: "DEMO-SRC-003", title: "Источник ARIS", kind: "relation", status: "approved", detail: "consumes", app_path: null },
    { id: "DEMO-SRC-003", title: "Источник ARIS", kind: "relation", status: "approved", detail: "depends_on", app_path: null },
  ],
  truncated: false,
  breakdown: null,
};

afterEach(() => vi.restoreAllMocks());

describe("TS-13: items of one fact that share kind and id", () => {
  it("are both shown without a duplicate-key error", () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const answer: AskResponse = { ...supportedAnswer, citations: [], system_facts: [links] };
    renderAt("/", "/", <SystemFacts answer={answer} labels={new Map()} turnNo={1} />);
    const items = screen.getByRole("list", { name: "Объекты: Связи документа DEMO-INT-004" });
    expect(within(items).getAllByRole("listitem")).toHaveLength(2);
    expect(within(items).getByText("consumes")).toBeInTheDocument();
    expect(within(items).getByText("depends_on")).toBeInTheDocument();
    const keyErrors = errors.mock.calls.filter((call) => String(call[0]).includes("same key"));
    expect(keyErrors).toEqual([]);
  });
});
