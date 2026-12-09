import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { WorkflowLink, WorkflowResult } from "../api/types";
import { WorkflowPanel } from "../components/WorkflowPanel";
import { FACT_SOURCE_SHORT, FACT_SOURCE_TITLE } from "../lib/systemFacts";
import { researchAnswer } from "./m13Fixtures";

/* M14 (ADR-M14-01): a graph link names its declaration and how far it is confirmed; a path is a chain of declared links,
   not causality; a data flow S → I → T is a server conclusion from two declared links, not a link of the graph; links
   the reader lost during the answer are dropped and counted. An M13 link (no edge id) reads as before. */

const base = researchAnswer.workflow as WorkflowResult;

function edge(over: Partial<WorkflowLink>): WorkflowLink {
  return {
    source: "ent:integration:INT-ARIS-CAT",
    target: "ent:system:SYS-ARIS",
    relation: "reads_from",
    declared: true,
    via: ["entity_relations[0]"],
    direction: "path",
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
    path: 1,
    ...over,
  };
}

function show(result: WorkflowResult) {
  render(
    <MemoryRouter>
      <WorkflowPanel result={result} question="Как данные из ARIS попадают в Catalog?" />
    </MemoryRouter>,
  );
  return screen.getByRole("region", { name: "Связи" });
}

describe("M14 graph links in the assistant result", () => {
  it("shows a path as declared links with their declaration, eligibility and data direction — not causality", () => {
    const links = show({
      ...base,
      links: [
        edge({}),
        edge({
          edge_id: "rel:2",
          target: "ent:system:SYS-CAT",
          target_label: "Data Catalog",
          relation: "writes_to",
          label: "записывает в",
          eligibility: "declared_unapproved",
          flow_from: "ent:integration:INT-ARIS-CAT",
          flow_to: "ent:system:SYS-CAT",
        }),
      ],
    });
    expect(links).toHaveTextContent("Путь 1 — цепочка объявленных связей, не причинность");
    expect(links).toHaveTextContent("«ARIS → Catalog» — читает из → «ARIS»");
    expect(links).toHaveTextContent("подтверждена");
    expect(links).toHaveTextContent("объявлена в неутверждённом документе");
    expect(links).toHaveTextContent("данные: «ARIS» → «ARIS → Catalog»");
    const declared = within(links).getAllByRole("link", { name: "DEMO-INT-001" });
    expect(declared[0]).toHaveAttribute("href", "/documents/DEMO-INT-001");
  });

  it("shows derived flows as a server conclusion and says how many links were dropped", () => {
    const links = show({
      ...base,
      links: [edge({ direction: "flow", path: null })],
      derived_flows: [
        {
          source: "ent:system:SYS-ARIS",
          via: "ent:integration:INT-ARIS-CAT",
          target: "ent:system:SYS-CAT",
          source_label: "ARIS",
          via_label: "ARIS → Catalog",
          target_label: "Data Catalog",
          edge_ids: ["rel:1", "rel:2"],
          eligibility: "verified",
          derived: true,
        },
      ],
      dropped_links: 2,
    });
    expect(links).toHaveTextContent("Потоки данных — вывод сервера из двух объявленных связей, а не связь графа");
    expect(links).toHaveTextContent("«ARIS» → «ARIS → Catalog» → «Data Catalog»");
    expect(links).toHaveTextContent("Не показано 2 связи: доступ к их источникам изменился во время ответа.");
  });

  it("counts the links an exclusive document frame left out, even when none is left", () => {
    const links = show({ ...base, links: [], derived_flows: [], out_of_scope_links: 3 });
    expect(links).toHaveTextContent("Вне заданной рамки документов не показано: 3 связи.");
    expect(links).not.toHaveTextContent("доступ к их источникам изменился");
  });

  it("keeps an M13 link (no edge id) exactly as before", () => {
    const links = show({
      ...base,
      links: [
        {
          source: "DEMO-INT-001",
          target: "DEMO-SRC-007",
          relation: "produces",
          declared: true,
          via: ["typed"],
          direction: "out",
          status: "approved",
          evidence_id: null,
        },
      ],
    });
    expect(links).toHaveTextContent("DEMO-INT-001 → DEMO-SRC-007 — объявленная связь «produces», утверждён");
    expect(links).not.toHaveTextContent("Путь");
  });

  it("names the entity graph as a system source", () => {
    expect(FACT_SOURCE_TITLE.skh_entity_graph).toBe("По данным графа сущностей SKH");
    expect(FACT_SOURCE_SHORT.skh_entity_graph).toBe("граф сущностей SKH");
  });
});
