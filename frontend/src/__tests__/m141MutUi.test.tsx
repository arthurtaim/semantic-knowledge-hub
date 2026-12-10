import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { DerivedFlow, SemanticProfile, WorkflowLink, WorkflowResult } from "../api/types";
import { WorkflowPanel } from "../components/WorkflowPanel";
import { researchAnswer } from "./m13Fixtures";

/* M14.1 mutation campaign, area UI (survivors UI1–UI6 of the auditor's set). What the reader is told about a graph link,
   a derived flow and a profile must match what the server's result says:
   - a link or a flow from an unapproved declaration is never called «подтверждена» and says it is unapproved (UI1, UI2);
   - the data direction follows flow_from → flow_to of THAT link (reads_from: system → integration) (UI3);
   - links the re-check left out are counted even when none is shown (UI4);
   - every link names the documents that declare it, as links to them (UI5);
   - a profile gap is said as a gap, never listed as a claim of the profile (UI6).
   Every check is an expect: a missing element fails as an assertion, never as a thrown query error. */

const base = researchAnswer.workflow as WorkflowResult;

function edge(over: Partial<WorkflowLink>): WorkflowLink {
  return {
    source: "ent:integration:INT-ARIS-CAT",
    target: "ent:system:SYS-ARIS",
    relation: "reads_from",
    declared: true,
    via: ["entity_relations[0]"],
    direction: "flow",
    status: null,
    evidence_id: null,
    graph: "entity",
    edge_id: "rel:1",
    label: "читает из",
    source_label: "ARIS → Catalog",
    target_label: "ARIS",
    eligibility: "verified",
    declared_in: ["DEMO-INT-001"],
    revisions: ["r1"],
    flow_from: "ent:system:SYS-ARIS",
    flow_to: "ent:integration:INT-ARIS-CAT",
    path: null,
    ...over,
  };
}

const WRITES = {
  edge_id: "rel:2",
  target: "ent:system:SYS-CAT",
  target_label: "Data Catalog",
  relation: "writes_to",
  label: "записывает в",
  declared_in: ["DEMO-INT-002"],
  flow_from: "ent:integration:INT-ARIS-CAT",
  flow_to: "ent:system:SYS-CAT",
} satisfies Partial<WorkflowLink>;

function flow(over: Partial<DerivedFlow>): DerivedFlow {
  return {
    source: "ent:system:SYS-ARIS",
    via: "ent:integration:INT-ARIS-CAT",
    target: "ent:system:SYS-CAT",
    source_label: "ARIS",
    via_label: "ARIS → Catalog",
    target_label: "Data Catalog",
    edge_ids: ["rel:1", "rel:2"],
    eligibility: "verified",
    derived: true,
    ...over,
  };
}

function show(result: WorkflowResult) {
  render(
    <MemoryRouter>
      <WorkflowPanel result={result} question="Как данные из ARIS попадают в Catalog?" />
    </MemoryRouter>,
  );
}

function linksRegion(): HTMLElement | null {
  return screen.queryByRole("region", { name: "Связи" });
}

/** The list item of the region whose text contains `marker` (undefined when there is none). */
function item(region: HTMLElement | null, marker: string): HTMLElement | undefined {
  if (!region) return undefined;
  return within(region)
    .queryAllByRole("listitem")
    .find((li) => (li.textContent ?? "").includes(marker));
}

describe("M14.1 mutation survivors: graph links, flows and profiles say what the server result says", () => {
  // UI1
  it("never calls a link from an unapproved declaration «подтверждена»", () => {
    show({ ...base, links: [edge({ eligibility: "declared_unapproved" })] });
    const link = item(linksRegion(), "«ARIS → Catalog» — читает из → «ARIS»");
    expect(link).toBeDefined();
    expect(link).not.toHaveTextContent(/подтверждена/);
    expect(link).toHaveTextContent("объявлена в неутверждённом документе — не подтверждённое знание");
  });

  it("control: a link from an approved declaration is «подтверждена»", () => {
    show({ ...base, links: [edge({})] });
    expect(item(linksRegion(), "«ARIS → Catalog» — читает из → «ARIS»")).toHaveTextContent(
      "подтверждена: объявлена в утверждённом документе",
    );
  });

  // UI2
  it.each([
    ["declared_unapproved", "объявлена в неутверждённом документе — не подтверждённое знание"],
    ["historical", "историческая: объявлена в устаревшем документе"],
  ] as const)("says a derived flow through a %s declaration is not confirmed", (eligibility, text) => {
    show({
      ...base,
      links: [edge({}), edge({ ...WRITES, eligibility })],
      derived_flows: [flow({ eligibility })],
    });
    const row = item(linksRegion(), "«ARIS» → «ARIS → Catalog» → «Data Catalog»");
    expect(row).toBeDefined();
    expect(row).toHaveTextContent(text);
  });

  it("control: a verified derived flow carries no admission label", () => {
    show({ ...base, links: [edge({}), edge(WRITES)], derived_flows: [flow({})] });
    const row = item(linksRegion(), "«ARIS» → «ARIS → Catalog» → «Data Catalog»");
    expect(row).toBeDefined();
    expect(row).not.toHaveTextContent("объявлена в");
    expect(row).not.toHaveTextContent("историческая");
  });

  // UI3
  it("shows the data direction of each link from its own flow_from to its flow_to", () => {
    show({ ...base, links: [edge({}), edge(WRITES)] });
    const reads = item(linksRegion(), "— читает из →");
    const writes = item(linksRegion(), "— записывает в →");
    expect(reads).toHaveTextContent("данные: «ARIS» → «ARIS → Catalog»");
    expect(reads).not.toHaveTextContent("данные: «ARIS → Catalog» → «ARIS»");
    expect(writes).toHaveTextContent("данные: «ARIS → Catalog» → «Data Catalog»");
    expect(writes).not.toHaveTextContent("данные: «Data Catalog» → «ARIS → Catalog»");
  });

  // UI4
  it("counts the links the re-check left out even when no link is left to show", () => {
    show({ ...base, links: [], derived_flows: [], paths: [], dropped_links: 2, out_of_scope_links: 0 });
    const region = linksRegion();
    expect(region).toBeInTheDocument();
    expect(region).toHaveTextContent("Не показано 2 связи"); // the reason's wording is not the invariant (6cb7d79)
  });

  // UI5
  it("names every document that declares a link, as a link to it", () => {
    show({ ...base, links: [edge({ declared_in: ["DEMO-INT-001", "DEMO-INT-013"] })] });
    const link = item(linksRegion(), "«ARIS → Catalog» — читает из → «ARIS»");
    expect(link).toHaveTextContent("объявлено в DEMO-INT-001, DEMO-INT-013");
    const anchors = link ? within(link).queryAllByRole("link") : [];
    expect(anchors.map((a) => [a.textContent, a.getAttribute("href")])).toEqual([
      ["DEMO-INT-001", "/documents/DEMO-INT-001"],
      ["DEMO-INT-013", "/documents/DEMO-INT-013"],
    ]);
  });

  // UI6
  it("says a profile gap once, as a gap — never as a claim of the profile", () => {
    const profile: SemanticProfile = {
      profile_id: "derived:system:SYS-ARIS",
      kind: "system",
      subject_ref: "ent:system:SYS-ARIS",
      label: "ARIS",
      state: "incomplete",
      algorithm: "extractive/1",
      schema_version: 1,
      artifact_revision: "abc",
      experimental: false,
      derived: true,
      claims: [
        {
          claim_id: "p1",
          aspect: "purpose",
          text: "репозиторий моделей бизнес-процессов",
          modality: "asserted",
          source: { kind: "quote", document_id: "DEMO-SRC-002", revision: "r1", section: "Назначение", edge_id: null, declared_in: [] },
          experimental: false,
        },
        { claim_id: "p2", aspect: "gap", text: "В доступных документах не найдено: boundary.", modality: "unknown", source: null, experimental: false },
      ],
      gaps: ["boundary"],
      manifest: [{ document_id: "DEMO-SRC-002", revision: "r1" }],
    };
    show({ ...base, profiles: [profile], suppressed_profiles: 0 });
    const section = screen.getByRole("region", { name: "Паспорта — производное знание" });
    const claims = within(section)
      .queryAllByRole("listitem")
      .map((li) => li.textContent ?? "");
    expect(claims).toEqual(["назначение: репозиторий моделей бизнес-процессов — DEMO-SRC-002"]);
    expect(section).toHaveTextContent("Не найдено в доступных документах: границы.");
  });
});
