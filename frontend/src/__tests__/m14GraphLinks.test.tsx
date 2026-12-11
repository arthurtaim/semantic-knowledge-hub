import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { WorkflowLink, WorkflowPath, WorkflowResult } from "../api/types";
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
    // M14.1: a lost document withholds the whole answer (SEC-03) — the count means changed sources or no re-check
    expect(links).toHaveTextContent(
      "Не показано 2 связи: их документы-источники изменились во время ответа или их не удалось перепроверить.",
    );
    expect(links).not.toHaveTextContent("доступ");
  });

  it("counts the links an exclusive document frame left out, even when none is left", () => {
    const links = show({ ...base, links: [], derived_flows: [], out_of_scope_links: 3 });
    expect(links).toHaveTextContent("Вне заданной рамки документов не показано: 3 связи.");
    expect(links).not.toHaveTextContent("изменились во время ответа");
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

/* M14.1 (order §9.2; GR-01, GR-02, GR-03, GR-10, GR-11, GR-16): a path is a typed object — its heading names the graph,
   the meaning and direction, the admission and how much the search cut; paths of two graphs are never one «Путь 1»; a
   reference is never «подтверждена»; a path that lost an edge is said to be broken. */
function path(over: Partial<WorkflowPath>): WorkflowPath {
  return {
    path_id: "path:a",
    number: 1,
    graph: "entity",
    meaning: "data_flow",
    asked_from: "ent:system:SYS-ARIS",
    asked_to: "ent:system:SYS-CAT",
    reverse: false,
    nodes: ["ent:system:SYS-ARIS", "ent:integration:INT-ARIS-CAT", "ent:system:SYS-CAT"],
    edge_ids: ["rel:1", "rel:2"],
    traversal: ["in", "out"],
    eligibility: "verified",
    confirmed: true,
    complete: true,
    truncation: [],
    found: 1,
    shown: 1,
    ...over,
  };
}

describe("M14.1 typed paths in the assistant result", () => {
  const flowLinks = [
    edge({ path_id: "path:a" }),
    edge({
      edge_id: "rel:2",
      target: "ent:system:SYS-CAT",
      target_label: "Data Catalog",
      relation: "writes_to",
      label: "записывает в",
      flow_from: "ent:integration:INT-ARIS-CAT",
      flow_to: "ent:system:SYS-CAT",
      path_id: "path:a",
    }),
  ];
  const docLink = edge({
    source: "DEMO-ARC-001",
    target: "DEMO-SRC-001",
    source_label: null,
    target_label: null,
    relation: "references",
    declared: false,
    graph: "document",
    edge_id: "edge:ref",
    label: null,
    flow_from: null,
    flow_to: null,
    declared_in: ["DEMO-ARC-001"],
    path: 2,
    path_id: "path:b",
  });

  it("heads each path with its graph, meaning and admission — two graphs never share «Путь 1»", () => {
    const links = show({
      ...base,
      links: [...flowLinks, docLink],
      paths: [
        path({}),
        path({
          path_id: "path:b",
          number: 2,
          graph: "document",
          meaning: "connected",
          nodes: ["DEMO-ARC-001", "DEMO-SRC-001"],
          edge_ids: ["edge:ref"],
          traversal: ["out"],
        }),
      ],
    });
    const headings = within(links)
      .getAllByRole("listitem")
      .filter((item) => item.className.includes("workflow__path-heading"))
      .map((item) => item.textContent ?? "");
    expect(headings).toHaveLength(2);
    expect(headings[0]).toContain("Путь 1 · граф сущностей · поток данных: из «ARIS» в «Data Catalog» · подтверждён");
    expect(headings[1]).toContain("Путь 2 · граф документов · связность");
    expect(headings[1]).not.toContain("поток данных:");
    expect(headings[1]).not.toContain("подтверждён");
  });

  it("never labels a reference as confirmed", () => {
    const links = show({ ...base, links: [docLink], paths: [] });
    expect(links).toHaveTextContent("ссылка из утверждённого документа");
    expect(links).not.toHaveTextContent("подтверждена");
  });

  it("names a reverse flow, an unconfirmed path and a cut list", () => {
    const links = show({
      ...base,
      links: flowLinks,
      paths: [
        path({ reverse: true, confirmed: false, eligibility: "declared_unapproved", found: 5, shown: 3 }),
      ],
    });
    expect(links).toHaveTextContent("поток данных в обратном направлении");
    expect(links).toHaveTextContent("не подтверждён: есть связь из неутверждённого документа");
    expect(links).toHaveTextContent("показаны 3 из 5");
  });

  it("says a path that lost an edge is not confirmed whole", () => {
    const links = show({
      ...base,
      links: [edge({ direction: "out", path: null, path_id: null })],
      paths: [path({ complete: false, confirmed: false })],
    });
    expect(links).toHaveTextContent("Путь 1 (граф сущностей) не подтверждён целиком");
    expect(
      within(links)
        .getAllByRole("listitem")
        .filter((item) => item.className.includes("workflow__path-heading")),
    ).toHaveLength(0);
  });
});
