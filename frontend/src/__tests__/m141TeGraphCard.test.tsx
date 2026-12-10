import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { DerivedFlow, WorkflowLink, WorkflowResult } from "../api/types";
import { WorkflowPanel } from "../components/WorkflowPanel";
import { researchAnswer } from "./m13Fixtures";

/* M14.1 independent test pass (T11 UI2, T51): what the reader sees of a graph answer — a derived flow standing on a
   link from an unapproved document is labelled as unconfirmed knowledge, a confirmed one is not; a declared link names
   its declaring document, how far it is confirmed, and the revision of the declaration it was checked at.
   Negative control for T11: manual mutation M10 (the eligibility mark of a flow removed in WorkflowPanel.tsx) — recorded
   in the matrix. */

const base = researchAnswer.workflow as WorkflowResult;
const REVISION = "sha256:4f1c9a77d2e05b31";

function link(over: Partial<WorkflowLink>): WorkflowLink {
  return {
    source: "ent:integration:INT-TEX-A",
    target: "ent:system:SYS-TEX-A",
    relation: "reads_from",
    declared: true,
    via: ["entity_relations[0]"],
    direction: "flow",
    status: null,
    evidence_id: null,
    graph: "entity",
    edge_id: "rel:tex-1",
    label: "читает из",
    source_label: "Касса в хранилище",
    target_label: "Касса",
    eligibility: "verified",
    declared_in: ["TEX-INT-001"],
    revisions: [REVISION],
    flow_from: "ent:system:SYS-TEX-A",
    flow_to: "ent:integration:INT-TEX-A",
    path: null,
    ...over,
  };
}

function flow(over: Partial<DerivedFlow>): DerivedFlow {
  return {
    source: "ent:system:SYS-TEX-A",
    via: "ent:integration:INT-TEX-A",
    target: "ent:system:SYS-TEX-B",
    source_label: "Касса",
    via_label: "Касса в хранилище",
    target_label: "Хранилище",
    edge_ids: ["rel:tex-1", "rel:tex-2"],
    eligibility: "verified",
    derived: true,
    ...over,
  };
}

function show(result: WorkflowResult) {
  render(
    <MemoryRouter>
      <WorkflowPanel result={result} question="Куда Касса передаёт данные?" />
    </MemoryRouter>,
  );
  return screen.getByRole("region", { name: "Связи" });
}

function flowItem(region: HTMLElement, label: string): HTMLElement {
  const item = within(region)
    .getAllByRole("listitem")
    .find((li) => (li.textContent ?? "").includes(label));
  if (!item) throw new Error(`no list item with ${label}`);
  return item;
}

describe("M14.1 TE: derived flows by eligibility (T11 UI2)", () => {
  it("labels a flow over an unapproved declaration as unconfirmed and leaves a confirmed flow unlabelled", () => {
    const region = show({
      ...base,
      links: [link({}), link({ edge_id: "rel:tex-2", eligibility: "declared_unapproved", declared_in: ["TEX-INT-009"] })],
      derived_flows: [
        flow({ eligibility: "declared_unapproved" }),
        flow({ target: "ent:system:SYS-TEX-C", target_label: "Отчётность", edge_ids: ["rel:tex-1", "rel:tex-3"] }),
      ],
    });
    const unconfirmed = flowItem(region, "«Касса» → «Касса в хранилище» → «Хранилище»");
    const confirmed = flowItem(region, "«Касса» → «Касса в хранилище» → «Отчётность»");
    expect(unconfirmed).toHaveTextContent("не подтверждённое знание");
    expect(confirmed).not.toHaveTextContent("не подтверждённое знание");
    expect(confirmed).not.toHaveTextContent("неутверждённ");
  });

  it("labels a flow over a declaration of a deprecated document as historical", () => {
    const region = show({ ...base, links: [link({})], derived_flows: [flow({ eligibility: "historical" })] });
    expect(flowItem(region, "«Хранилище»")).toHaveTextContent("историческая");
  });
});

describe("M14.1 TE: the declaration behind a link (T51)", () => {
  it("names the declaring document as a link to it and says the link is confirmed", () => {
    const region = show({ ...base, links: [link({})], derived_flows: [] });
    const item = flowItem(region, "«Касса в хранилище» — читает из → «Касса»");
    expect(within(item).getByRole("link", { name: "TEX-INT-001" })).toHaveAttribute("href", "/documents/TEX-INT-001");
    expect(item).toHaveTextContent("подтверждена: объявлена в утверждённом документе");
  });

  // T51 (product gap, UI): the card of a declared link never shows the revision of the declaration it was checked at
  // (`revisions` is in the response, WorkflowPanel does not render it). Expected to FAIL until the revision is shown.
  it.fails("shows the revision of the declaration the link was checked at", () => {
    const region = show({ ...base, links: [link({})], derived_flows: [] });
    const item = flowItem(region, "«Касса в хранилище» — читает из → «Касса»");
    expect(item.textContent ?? "").toContain(REVISION.slice("sha256:".length, "sha256:".length + 8));
  });
});
