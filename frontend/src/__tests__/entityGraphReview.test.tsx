import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EntityGraphPage } from "../pages/EntityGraphPage";
import css from "../styles/app.css?raw";
import { ARIS, DRAFTED, FLOW, OLD, detail, edge, hypothesis, near, page } from "./entityReviewFixtures";
import { mockApi, renderRoutes } from "./helpers";

/* M8–M10 audit remediation of the entity map (DEF-20, DEF-21, DEF-22, DEF-24, DEF-51, DEF-52): a hypothesis is never
 * drawn or described like a declared relation, reaches permitted entities outside the neighbourhood, the path target is
 * searched on the server, the map filters by relation type, and the inspector speaks correct Russian. */

afterEach(() => vi.restoreAllMocks());

const ROUTES = { "/graph/entities": <EntityGraphPage /> };
const enc = encodeURIComponent;

const edgeEl = (id: string) => document.querySelector<SVGPathElement>(`[data-edge-id="${id}"]`);
const edgeTitle = (id: string) => edgeEl(id)?.querySelector("title")?.textContent ?? "";
const classesOf = (id: string) => (edgeEl(id)?.getAttribute("class") ?? "").split(/\s+/).filter((c) => c && !c.startsWith("is-"));

function cssRule(selector: string): string {
  const start = css.indexOf(`\n${selector} {`);
  if (start < 0) throw new Error(`no rule ${selector}`);
  return css.slice(start, css.indexOf("}", start));
}
const dashOf = (selector: string) => /stroke-dasharray:\s*([^;]+);/.exec(cssRule(selector))?.[1]?.trim() ?? "";

describe("DEF-21 a hypothesis is drawn, described and voiced unlike a declared or deprecated relation", () => {
  it("gives the four kinds of edge their own class, dash, tooltip and a legend", async () => {
    const EDGES = [
      edge("r-ok", FLOW, ARIS, "reads_from", "verified", "читает из"),
      edge("r-old", FLOW, OLD, "reads_from", "deprecated", "читает из"),
      edge("r-draft", FLOW, DRAFTED, "writes_to", "declared", "записывает в"),
    ];
    mockApi([
      { path: /\/api\/relationship-discovery\/candidates/, body: { items: [hypothesis({})], total: 1, counts: {} } },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors`), body: near([FLOW, ARIS, OLD, DRAFTED], EDGES) },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}(\\?|$)`), body: detail(FLOW) },
      { path: /\/api\/entity-graph\/entities/, body: page([FLOW, ARIS]) },
    ]);
    renderRoutes(`/graph/entities?entity=${enc(FLOW.id)}&status=all`, ROUTES);
    expect(await screen.findByRole("group", { name: /Схема графа: 4 узла, 3 связи/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: /Показать гипотезы/ }));
    expect(await screen.findByRole("group", { name: /Схема графа: 5 узлов, 4 связи/ })).toBeInTheDocument();

    const hyp = `hyp:${"d".repeat(32)}`;
    expect(classesOf(hyp)).toContain("graph-edge--hypothesis");
    expect(classesOf("r-draft")).toContain("graph-edge--declared");
    expect(classesOf("r-old")).toContain("graph-edge--deprecated");
    expect(classesOf("r-ok")).not.toContain("graph-edge--hypothesis");
    const sets = [hyp, "r-draft", "r-old", "r-ok"].map((id) => classesOf(id).sort().join(" "));
    expect(new Set(sets).size).toBe(4);

    // the words: a hypothesis is never «объявлено в неутверждённом или устаревшем документе»
    expect(edgeTitle(hyp)).toMatch(/Гипотеза из «Связей на проверке»/);
    expect(edgeTitle(hyp)).not.toMatch(/объявлено/i);
    expect(edgeTitle("r-draft")).toMatch(/объявлено в неутверждённом документе/);
    expect(edgeTitle("r-draft")).not.toMatch(/устаревшем/);
    expect(edgeTitle("r-old")).toMatch(/устаревшем документе/);
    expect(edgeTitle("r-ok")).toMatch(/Подтверждённая связь/);

    // the hypothesis node is voiced as a hypothesis, not as «Черновик»
    const node = document.querySelector('[data-node-id^="hyp:"]');
    expect(node?.getAttribute("aria-label")).toMatch(/гипотеза/);
    expect(node?.getAttribute("aria-label")).not.toMatch(/Черновик/);
    expect(node).toHaveClass("graph-node--hypothesis");

    // the dash patterns differ in the stylesheet
    const dashes = [dashOf(".graph-edge--hypothesis"), dashOf(".graph-edge--declared"), dashOf(".graph-edge--deprecated")];
    expect(dashes.every(Boolean)).toBe(true);
    expect(new Set(dashes).size).toBe(3);

    // an accessible legend names every style shown
    const legend = screen.getByRole("list", { name: "Условные обозначения карты" });
    for (const text of [/Подтверждённая связь/, /Объявлена в неутверждённом документе/, /Объявлена в устаревшем документе/, /Гипотеза из «Связей на проверке»/]) {
      expect(within(legend).getByText(text)).toBeInTheDocument();
    }
  });

  it("the legend shows only what the map can draw", async () => {
    mockApi([
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors`), body: near([FLOW, ARIS], [edge("r-ok", FLOW, ARIS, "reads_from", "verified", "читает из")]) },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}(\\?|$)`), body: detail(FLOW) },
      { path: /\/api\/entity-graph\/entities/, body: page([FLOW, ARIS]) },
    ]);
    renderRoutes(`/graph/entities?entity=${enc(FLOW.id)}`, ROUTES);
    const legend = await screen.findByRole("list", { name: "Условные обозначения карты" });
    expect(within(legend).getByText(/Подтверждённая связь/)).toBeInTheDocument();
    expect(within(legend).queryByText(/Гипотеза/)).toBeNull();
    expect(within(legend).queryByText(/неутверждённом/)).toBeNull();
  });
});
