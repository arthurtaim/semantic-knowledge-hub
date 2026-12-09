import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EntityGraphPage } from "../pages/EntityGraphPage";
import css from "../styles/app.css?raw";
import type { EntityDetail } from "../api/types";
import { ARIS, DRAFTED, FAR, FLOW, OLD, detail, edge, evidence, hypothesis, near, page, summary } from "./entityReviewFixtures";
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

describe("DEF-20 a hypothesis to a permitted entity outside the neighbourhood is drawn", () => {
  it("adds the other end as a node (one batch read with the reader's rights); a hidden one is drawn unnamed", async () => {
    const TO_FAR = hypothesis({
      id: "e".repeat(32),
      object: { label: "Дальний справочник", kind: "dataset", resolution: "resolved", entity_id: FAR.id, candidates: [], proposed_key: null },
    });
    const FROM_HIDDEN = hypothesis({
      id: "f".repeat(32),
      subject: { label: "INT-SECRET", kind: "integration", resolution: "resolved", entity_id: "ent:integration:INT-SECRET", candidates: [], proposed_key: null },
      predicate: "reads_from",
      predicate_label: "читает из",
      object: { label: "ARIS", kind: "system", resolution: "resolved", entity_id: ARIS.id, candidates: [], proposed_key: null },
    });
    const NOT_TOUCHING = hypothesis({
      id: "a".repeat(32),
      subject: { label: "X", kind: "integration", resolution: "resolved", entity_id: "ent:integration:INT-X", candidates: [], proposed_key: null },
      object: { label: "Дальний справочник", kind: "dataset", resolution: "resolved", entity_id: FAR.id, candidates: [], proposed_key: null },
    });
    const calls = mockApi([
      { path: /\/api\/relationship-discovery\/candidates/, body: { items: [TO_FAR, FROM_HIDDEN, NOT_TOUCHING], total: 3, counts: {} } },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors`), body: near([FLOW, ARIS], [edge("r-ok", FLOW, ARIS, "reads_from", "verified", "читает из")]) },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}(\\?|$)`), body: detail(FLOW) },
      // one batch for every end outside the neighbourhood; the entity the reader may not see is simply absent
      { path: /\/api\/entity-graph\/entities\?.*ids=/, body: page([FAR]) },
      { path: /\/api\/entity-graph\/entities/, body: page([FLOW, ARIS]) },
    ]);
    renderRoutes(`/graph/entities?entity=${enc(FLOW.id)}`, ROUTES);
    expect(await screen.findByRole("group", { name: /Схема графа: 2 узла, 1 связь/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: /Показать гипотезы/ }));
    await waitFor(() => expect(document.querySelector(`[data-node-id="${FAR.id}"]`)).not.toBeNull());
    const far = document.querySelector(`[data-node-id="${FAR.id}"]`);
    expect(far?.getAttribute("aria-label")).toMatch(/^Дальний справочник\. Датасет/);
    expect(document.querySelector(`[data-edge-id="hyp:${"e".repeat(32)}"]`)).toHaveClass("graph-edge--hypothesis");
    // a hypothesis between two entities outside the neighbourhood is not this map's business
    expect(document.querySelector(`[data-edge-id="hyp:${"a".repeat(32)}"]`)).toBeNull();
    expect(calls.some((c) => c.url.includes("INT-X"))).toBe(false);
    // the entity the reader may not see is drawn without a name: «скрытая сущность», its id nowhere in the page
    expect(await screen.findByRole("group", { name: /Схема графа: 4 узла, 3 связи/ })).toBeInTheDocument();
    const hiddenEdge = document.querySelector(`[data-edge-id="hyp:${"f".repeat(32)}"]`);
    expect(hiddenEdge).toHaveClass("graph-edge--hypothesis");
    const hiddenNode = document.querySelector(`[data-node-id="hyp:hidden:${"f".repeat(32)}:subject"]`);
    expect(hiddenNode?.getAttribute("aria-label")).toMatch(/^скрытая сущность\. .*недоступна вам или вне фильтра статуса/);
    expect(document.body.innerHTML).not.toContain("INT-SECRET");
    expect(screen.getByText(/Гипотез к скрытым сущностям: 1/)).toBeInTheDocument();
    // one batch request, no request per entity
    const batch = calls.filter((c) => c.url.includes("ids="));
    expect(batch).toHaveLength(1);
    expect(decodeURIComponent(batch[0]!.url)).toContain(`ids=${FAR.id},ent:integration:INT-SECRET`);
    expect(calls.some((c) => /\/entities\/ent%3A/.test(c.url) && !c.url.includes(enc(FLOW.id)))).toBe(false);
  });
});

describe("DEF-24 the entity page filters by relation type", () => {
  const CAT = summary({ id: "ent:system:SYS-CAT", kind: "system", kind_label: "Система", key: "SYS-CAT", name: "Data Catalog", degree: 1 });
  const RELATIONS: EntityDetail["relations"] = [
    { id: "r1", predicate: "reads_from", predicate_label: "читает из", direction: "out", other: ARIS, status: "verified", evidence: [evidence()] },
    { id: "r2", predicate: "writes_to", predicate_label: "записывает в", direction: "out", other: CAT, status: "verified", evidence: [evidence()] },
  ];
  const ALL = near([FLOW, ARIS, CAT], [edge("r1", FLOW, ARIS, "reads_from", "verified", "читает из"), edge("r2", FLOW, CAT, "writes_to", "verified", "записывает в")]);
  const WRITES = near([FLOW, CAT], [edge("r2", FLOW, CAT, "writes_to", "verified", "записывает в")]);
  const READ_HYP = hypothesis({ id: "1".repeat(32), predicate: "reads_from", predicate_label: "читает из", object: { label: "SYS-NEW", kind: "system", resolution: "new", entity_id: null, candidates: [], proposed_key: "SYS-NEW" } });
  const WRITE_HYP = hypothesis({ id: "2".repeat(32) });

  it("asks the server for one relation type: the map, the relations, the hypotheses and the path follow it", async () => {
    const calls = mockApi([
      { path: /\/api\/relationship-discovery\/candidates/, body: { items: [READ_HYP, WRITE_HYP], total: 2, counts: {} } },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors\\?.*predicate=writes_to`), body: WRITES },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors`), body: ALL },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}(\\?|$)`), body: detail(FLOW, RELATIONS) },
      { path: /\/api\/entity-graph\/path/, body: { found: false, nodes: [], edges: [], generation: "g7" } },
      { path: /\/api\/entity-graph\/entities/, body: page([FLOW, ARIS, CAT]) },
    ]);
    renderRoutes(`/graph/entities?entity=${enc(FLOW.id)}`, ROUTES);
    expect(await screen.findByRole("group", { name: /Схема графа: 3 узла, 2 связи/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: /Показать гипотезы/ }));
    expect(await screen.findByRole("group", { name: /Схема графа: 5 узлов, 4 связи/ })).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText("Тип связи"), "writes_to");
    expect(await screen.findByRole("group", { name: /Схема графа: 3 узла, 2 связи/ })).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes("/neighbors") && c.url.includes("predicate=writes_to"))).toBe(true);
    expect(document.querySelector(`[data-edge-id="hyp:${"2".repeat(32)}"]`)).not.toBeNull();
    expect(document.querySelector(`[data-edge-id="hyp:${"1".repeat(32)}"]`)).toBeNull();
    const panel = screen.getByRole("region", { name: "Сущность ARIS → Catalog" });
    expect(within(panel).getByRole("listitem", { name: /записывает в Data Catalog/ })).toBeInTheDocument();
    expect(within(panel).queryByRole("listitem", { name: /читает из ARIS/ })).toBeNull();
    expect(screen.getByText(/Только сущности со связью «записывает в» и только такие связи/)).toBeInTheDocument();

    await userEvent.selectOptions(within(panel).getByLabelText("Сущность назначения"), CAT.id);
    await userEvent.click(within(panel).getByRole("button", { name: "Найти путь" }));
    await waitFor(() => expect(calls.some((c) => c.url.includes("/api/entity-graph/path") && c.url.includes("predicate=writes_to"))).toBe(true));
  });

  it("a relation type in the link is applied on arrival; an unknown one is ignored", async () => {
    const calls = mockApi([
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors`), body: WRITES },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}(\\?|$)`), body: detail(FLOW, RELATIONS) },
      { path: /\/api\/entity-graph\/entities/, body: page([FLOW, ARIS, CAT]) },
    ]);
    const first = renderRoutes(`/graph/entities?entity=${enc(FLOW.id)}&predicate=writes_to`, ROUTES);
    expect(await screen.findByLabelText("Тип связи")).toHaveValue("writes_to");
    await waitFor(() => expect(calls.some((c) => c.url.includes("predicate=writes_to"))).toBe(true));
    first.unmount();
    vi.restoreAllMocks();
    const again = mockApi([
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors`), body: ALL },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}(\\?|$)`), body: detail(FLOW, RELATIONS) },
      { path: /\/api\/entity-graph\/entities/, body: page([FLOW, ARIS, CAT]) },
    ]);
    renderRoutes(`/graph/entities?entity=${enc(FLOW.id)}&predicate=drop_table`, ROUTES);
    await waitFor(() => expect(again.some((c) => c.url.includes("/neighbors"))).toBe(true));
    expect(again.some((c) => c.url.includes("predicate="))).toBe(false);
  });
});

describe("DEF-24 the entity list follows the relation type", () => {
  it("asks the list, its next pages and the path search for entities with such a relation", async () => {
    const CAT = summary({ id: "ent:system:SYS-CAT", kind: "system", kind_label: "Система", key: "SYS-CAT", name: "Data Catalog", degree: 1 });
    const calls = mockApi([
      { path: /\/api\/entity-graph\/entities\?.*cursor=c1/, body: page([ARIS], 3) },
      { path: /\/api\/entity-graph\/entities\?.*predicate=writes_to/, body: { ...page([FLOW, CAT], 3), next_cursor: "c1" } },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors`), body: near([FLOW, CAT], [edge("r2", FLOW, CAT, "writes_to", "verified", "записывает в")]) },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}(\\?|$)`), body: detail(FLOW) },
      { path: /\/api\/entity-graph\/entities/, body: page([FLOW, ARIS, CAT]) },
    ]);
    renderRoutes(`/graph/entities?entity=${enc(FLOW.id)}`, ROUTES);
    const list = await screen.findByRole("list", { name: "Сущности" });
    expect(within(list).getAllByRole("button")).toHaveLength(3);
    await userEvent.selectOptions(screen.getByLabelText("Тип связи"), "writes_to");
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(2));
    expect(calls.filter((c) => /\/entities\?/.test(c.url)).at(-1)?.url).toContain("predicate=writes_to");
    await userEvent.click(screen.getByRole("button", { name: "Показать ещё" }));
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(3));
    expect(calls.find((c) => c.url.includes("cursor=c1"))?.url).toContain("predicate=writes_to");
    const panel = screen.getByRole("region", { name: "Сущность ARIS → Catalog" });
    await userEvent.type(within(panel).getByLabelText("Найти сущность назначения"), "Data");
    await waitFor(() => expect(calls.some((c) => c.url.includes("q=Data") && c.url.includes("predicate=writes_to"))).toBe(true));
  });
});

describe("DEF-22 the path target is searched beyond the loaded page", () => {
  it("finds any entity by name, key or alias on the server and builds the path to it", async () => {
    const calls = mockApi([
      { path: /\/api\/entity-graph\/entities\?.*q=%D0%94%D0%B0%D0%BB/, body: page([FAR], 1) },
      { path: /\/api\/entity-graph\/entities\?.*q=%D0%A1/, body: { ...page([FAR, ARIS], 45), next_cursor: "c2" } },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors`), body: near([FLOW, ARIS], [edge("r-ok", FLOW, ARIS, "reads_from", "verified", "читает из")]) },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}(\\?|$)`), body: detail(FLOW) },
      { path: /\/api\/entity-graph\/path/, body: { found: true, nodes: [FLOW, ARIS, FAR], edges: [edge("p1", FLOW, ARIS, "reads_from", "verified", "читает из"), edge("p2", ARIS, FAR, "writes_to", "verified", "записывает в")], generation: "g7" } },
      { path: /\/api\/entity-graph\/entities/, body: page([FLOW, ARIS], 267) },
    ]);
    renderRoutes(`/graph/entities?entity=${enc(FLOW.id)}&status=all`, ROUTES);
    const panel = await screen.findByRole("region", { name: "Сущность ARIS → Catalog" });
    const select = within(panel).getByLabelText("Сущность назначения");
    // without a search: the loaded page only, and the reader is told to search for the rest
    expect(within(select).queryByRole("option", { name: /Дальний справочник/ })).toBeNull();

    await userEvent.type(within(panel).getByLabelText("Найти сущность назначения"), "С");
    expect(await within(panel).findByText(/Показаны первые 2 из 45/)).toBeInTheDocument();

    await userEvent.type(within(panel).getByLabelText("Найти сущность назначения"), "{backspace}Дал");
    expect(await within(select).findByRole("option", { name: /Дальний справочник/ })).toBeInTheDocument();
    const search = calls.filter((c) => c.url.includes("q=%D0%94%D0%B0%D0%BB")).at(-1)!;
    expect(search.url).toContain("status=all");
    expect(search.url).toContain("limit=");

    await userEvent.selectOptions(select, FAR.id);
    await userEvent.click(within(panel).getByRole("button", { name: "Найти путь" }));
    expect(await within(panel).findByRole("list", { name: "Путь" })).toHaveTextContent("ARIS — записывает в → Дальний справочник");
    const pathCall = calls.find((c) => c.url.includes("/api/entity-graph/path"))!;
    expect(pathCall.url).toContain(`target=${enc(FAR.id)}`);
  });
});

describe("DEF-52 the entity map has room: the legend is never clipped, the controls never cover the map at 1360 px", () => {
  /** The rule for `selector` inside the media block that starts with `media` (or at top level when null). */
  function ruleIn(media: string | null, selector: string): string {
    const from = media ? css.indexOf(media) : 0;
    if (from < 0) throw new Error(`no ${media}`);
    const start = css.indexOf(`${selector} {`, from);
    if (start < 0) throw new Error(`no rule ${selector}`);
    return css.slice(start, css.indexOf("}", start));
  }

  it("puts the inspector under a wide map until the window is wide enough for three columns", () => {
    const base = cssRule(".entity-graph__layout");
    expect(base).toMatch(/grid-template-areas:\s*"list map"\s*"list inspector"/);
    const tracks = (/grid-template-columns:\s*([^;]+);/.exec(base)?.[1] ?? "").replace(/\([^)]*\)/g, "()").trim().split(/\s+/);
    expect(tracks).toHaveLength(2); // two columns, not three
    const wide = ruleIn("@media (min-width: 1680px)", ".entity-graph__layout");
    expect(wide).toMatch(/grid-template-areas:\s*"list map inspector"/);
    expect(cssRule(".entity-graph__bar")).toMatch(/flex-wrap:\s*wrap/);
  });

  it("draws the legend under the canvas, not over it", async () => {
    mockApi([
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors`), body: near([FLOW, ARIS], [edge("r-ok", FLOW, ARIS, "reads_from", "verified", "читает из")]) },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}(\\?|$)`), body: detail(FLOW) },
      { path: /\/api\/entity-graph\/entities/, body: page([FLOW, ARIS]) },
    ]);
    renderRoutes(`/graph/entities?entity=${enc(FLOW.id)}`, ROUTES);
    const legend = await screen.findByRole("list", { name: "Условные обозначения карты" });
    expect(legend.closest(".graph-canvas")).toBeNull();
    expect(legend.closest(".entity-graph__map")).not.toBeNull();
  });
});

describe("DEF-51 Russian wording on the entity page", () => {
  it("an incoming relation reads «читает из этой сущности»; a document status is in Russian", async () => {
    const HUB = summary({ id: "ent:system:SYS-HUB", kind: "system", kind_label: "Система", key: "SYS-HUB", name: "Центральная шина", degree: 3 });
    const RELATIONS: EntityDetail["relations"] = [
      { id: "i1", predicate: "reads_from", predicate_label: "читает из", direction: "in", other: FLOW, status: "verified", evidence: [evidence()] },
      { id: "i2", predicate: "writes_to", predicate_label: "записывает в", direction: "in", other: ARIS, status: "deprecated", evidence: [evidence({ status: "deprecated" })] },
      { id: "i3", predicate: "applies_to", predicate_label: "применяется к", direction: "in", other: OLD, status: "verified", evidence: [evidence()] },
    ];
    mockApi([
      { path: new RegExp(`/api/entity-graph/entities/${enc(HUB.id)}/neighbors`), body: near([HUB, FLOW], [edge("i1", FLOW, HUB, "reads_from", "verified", "читает из")]) },
      { path: new RegExp(`/api/entity-graph/entities/${enc(HUB.id)}(\\?|$)`), body: detail(HUB, RELATIONS) },
      { path: /\/api\/entity-graph\/entities/, body: page([HUB, FLOW]) },
    ]);
    renderRoutes(`/graph/entities?entity=${enc(HUB.id)}&status=all`, ROUTES);
    const panel = await screen.findByRole("region", { name: "Сущность Центральная шина" });
    expect(panel).toHaveTextContent("ARIS → Catalog читает из этой сущности");
    expect(panel).toHaveTextContent("ARIS записывает в эту сущность");
    expect(panel).toHaveTextContent("Старая шина применяется к этой сущности");
    expect(panel).not.toHaveTextContent(/из эту сущность|к эту сущность/);
    expect(panel).toHaveTextContent("документ: устаревший");
    expect(panel).not.toHaveTextContent("документ: deprecated");
    expect(screen.getByRole("checkbox", { name: "Показать гипотезы (не подтверждены)" })).toBeInTheDocument();
  });
});

describe("DEF-16 a verified relation another approved document denies is flagged on the relation", () => {
  it("shows the warning under the contradicted relation with both documents, and among the entity's remarks", async () => {
    const CAT = summary({ id: "ent:system:SYS-CAT", kind: "system", kind_label: "Система", key: "SYS-CAT", name: "Data Catalog", degree: 1 });
    const MESSAGE =
      "Связь INT-ARIS-CAT «reads_from» SYS-ARIS подтверждена документом DEMO-INT-001, но утверждённый документ DEMO-DENY её отрицает: «Поток не читает ARIS». Граф не выбирает сторону: исправьте один из документов.";
    const DETAIL: EntityDetail = {
      ...detail(FLOW, [
        { id: "r1", predicate: "reads_from", predicate_label: "читает из", direction: "out", other: ARIS, status: "verified", evidence: [evidence()] },
        { id: "r2", predicate: "writes_to", predicate_label: "записывает в", direction: "out", other: CAT, status: "verified", evidence: [evidence()] },
      ]),
      diagnostics: [
        { code: "entity_relation_contradicted", severity: "warning", message: MESSAGE, document_id: "DEMO-DENY", document_title: "Опровержение потока", field: null, label: "r1", candidates: [FLOW.id, ARIS.id] },
      ],
    };
    mockApi([
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}/neighbors`), body: near([FLOW, ARIS, CAT], [edge("r1", FLOW, ARIS, "reads_from", "verified", "читает из"), edge("r2", FLOW, CAT, "writes_to", "verified", "записывает в")]) },
      { path: new RegExp(`/api/entity-graph/entities/${enc(FLOW.id)}(\\?|$)`), body: DETAIL },
      { path: /\/api\/entity-graph\/entities/, body: page([FLOW, ARIS, CAT]) },
    ]);
    renderRoutes(`/graph/entities?entity=${enc(FLOW.id)}`, ROUTES);
    const panel = await screen.findByRole("region", { name: "Сущность ARIS → Catalog" });
    const contradicted = within(panel).getByRole("listitem", { name: /читает из ARIS/ });
    const note = within(contradicted).getByRole("note");
    expect(note).toHaveTextContent(`Оспаривается: ${MESSAGE}`);
    expect(note).toHaveTextContent("DEMO-INT-001");
    expect(within(note).getByRole("link", { name: "Опровержение потока" })).toHaveAttribute("href", "/documents/DEMO-DENY");
    expect(within(within(panel).getByRole("listitem", { name: /записывает в Data Catalog/ })).queryByRole("note")).toBeNull();
    const remarks = within(panel).getByRole("list", { name: "Замечания" });
    expect(within(remarks).getByRole("listitem")).toHaveTextContent(`Предупреждение: ${MESSAGE}`);
    // on the map the contradicted edge says so in its tooltip
    expect(document.querySelector('[data-edge-id="r1"] title')?.textContent).toMatch(/оспаривается документом DEMO-DENY/);
    expect(document.querySelector('[data-edge-id="r2"] title')?.textContent).not.toMatch(/оспаривается/);
  });
});
