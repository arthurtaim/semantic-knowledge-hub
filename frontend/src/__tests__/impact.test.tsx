import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { ImpactAffectedItem, ImpactChange, ImpactPreview, SessionResponse } from "../api/types";
import { describeChange, evidenceText, IMPACT_COPY, impactSummary } from "../lib/impact";
import { ProposalDetailPage } from "../pages/ProposalDetailPage";
import { proposal, session } from "./fixtures";
import { mockApi, renderRoutes } from "./helpers";

/*
 * M12-G2 «Влияние изменений» (docs/DOCUMENT_IMPACT.md): «Посмотреть влияние» on a change proposal reads the server's
 * read-only preview and shows what may be affected — the structural changes («Связи изменены»), the visible documents,
 * entities and tasks («Связано, требует внимания»), each with «Почему показано», the source revision and the quote.
 */

const ID = "a".repeat(32);
const on: SessionResponse = { ...session, features: { ...session.features, impact_preview: true } };
const ROUTES = { "/proposals/:id": <ProposalDetailPage /> };

const change = (overrides: Partial<ImpactChange>): ImpactChange => ({ kind: "text_change", remaining_sources: [], provenance: [], ...overrides });

const ARCH: ImpactAffectedItem = {
  kind: "document",
  id: "SEM-ARCH-001",
  title: "Демонстрационная архитектура обмена метаданными",
  status: "approved",
  type: "architecture",
  revision: "sha256:arch000000000001",
  source_revision: "sha256:arch000000000001",
  depth: 1,
  via: null,
  evidence_kind: "wikilink_backlink",
  evidence: [
    {
      kind: "wikilink_backlink",
      source_document_id: "SEM-ARCH-001",
      source_revision: "sha256:arch000000000001",
      field: "body",
      location: "body:11",
      relation: "references",
      line: 11,
      excerpt: "Подробный интерфейс описан в [[SEM-INT-002|спецификации интеграции]].",
    },
    {
      kind: "related_ids",
      source_document_id: "SEM-ARCH-001",
      source_revision: "sha256:arch000000000001",
      field: "related_ids",
      location: "related_ids",
      relation: "references",
      line: null,
      excerpt: null,
    },
  ],
  label: "may_require_review",
  why: "Упоминает «ежедневно» — изменение убирает это из документа SEM-INT-002.",
  quotes: [
    {
      term: "ежедневно",
      text: "В текущем примере ежедневное обновление метаданных является целевым проектным правилом для набора DATASET-DEMO.",
      section: "Принцип актуализации",
    },
  ],
  app_path: "/documents/SEM-ARCH-001",
};
const DATA: ImpactAffectedItem = {
  ...ARCH,
  id: "SEM-DATA-003",
  title: "Демонстрационный набор данных DATASET-DEMO",
  revision: "sha256:data000000000003",
  source_revision: "sha256:data000000000003",
  evidence_kind: "related_ids",
  evidence: [{ ...ARCH.evidence[1]!, source_document_id: "SEM-DATA-003", source_revision: "sha256:data000000000003" }],
  label: "related_only",
  why: "Ссылается на изменяемый документ: related_ids. Изменённого текста не упоминает — показано как связанное.",
  quotes: [],
  app_path: "/documents/SEM-DATA-003",
};

const PREVIEW: ImpactPreview = {
  mode: "read_only_preview",
  algorithm: "impact/1",
  document_id: "SEM-INT-ARIS-001",
  document_title: "ARIS integration — questions for discovery",
  operation: "update",
  base_revision: "sha256:df6c505c42a7e51e",
  proposed_revision: "sha256:" + "b".repeat(64),
  depth: 1,
  generation: "g3",
  snapshot_fingerprint: "c".repeat(64),
  source_stale: false,
  entities_state: "available",
  tasks_state: "available",
  truncated: false,
  limit: 200,
  summary: { documents: 2, entities: 0, tasks: 1, may_require_review: 1 },
  changes: [
    change({
      kind: "text_change",
      section: "Общее описание",
      before: "Модуль A ежедневно передаёт метаданные набора DATASET-DEMO в модуль B.",
      after: "Модуль A еженедельно передаёт метаданные набора DATASET-DEMO в модуль B.",
    }),
    change({ kind: "link_added", via: "wikilink", relation: "references", target_id: "SEM-NONE-404", target_found: false, note: "не найден среди доступных" }),
  ],
  potentially_affected: [ARCH, DATA],
  visible_task_links: [
    {
      link_id: "l1",
      relation: "implements",
      state: "current",
      revision_at_link: "sha256:df6c505c42a7e51e",
      task_id: "t1",
      task_key: "VIS-1",
      title: "Сверить интеграцию",
      status: "todo",
      project_id: "p1",
      project_key: "VIS",
      project_title: "Проект VIS",
      app_path: "/tasks/VIS-1",
    },
  ],
  warnings: ["Только явно видимые связи; скрытые документы не учитываются и не перечисляются."],
  side_effects: { drafts_created: 0, tasks_modified: 0, gitlab_writes: 0 },
};

describe("lib/impact", () => {
  it("says the counts in Russian, only of what the reader can see", () => {
    expect(impactSummary(PREVIEW.summary)).toBe("Изменение может затронуть: 2 видимых документа, 0 сущностей и 1 задачу");
    expect(impactSummary({ documents: 1, entities: 5, tasks: 2, may_require_review: 0 })).toBe(
      "Изменение может затронуть: 1 видимый документ, 5 сущностей и 2 задачи",
    );
    expect(IMPACT_COPY).toBe("Возможно затронутые документы — проверьте контекст и источники.");
  });

  it("describes a link to a hidden or missing document the same way", () => {
    expect(describeChange(PREVIEW.changes[1]!).title).toBe("Добавлена ссылка (WikiLink) на SEM-NONE-404 — не найден среди доступных");
    expect(describeChange(change({ kind: "field_changed", field: "importance", before: "t2", after: "t1" })).title).toBe("Поле «importance»: t2 → t1");
    expect(
      describeChange(change({ kind: "entity_relation_source_removed", subject: "INT-A", predicate: "reads_from", object: "SYS-B", remaining_sources: ["DOC-2"] })).title,
    ).toBe("Связь INT-A читает из SYS-B остаётся: подтверждена также в DOC-2");
  });

  it("names entity kinds, predicates and statuses in Russian, never the raw identifiers", () => {
    expect(describeChange(change({ kind: "entity_added", entity_id: "ent:integration:INT-A", entity_kind: "integration", name: "Поток" })).title).toBe(
      "Новая сущность «Поток» (Интеграция)",
    );
    expect(describeChange(change({ kind: "entity_relation_removed", subject: "INT-A", predicate: "writes_to", object: "DS-B" })).title).toBe(
      "Связь INT-A записывает в DS-B исчезнет из графа",
    );
    expect(
      evidenceText({
        kind: "entity_reference",
        source_document_id: "DOC-2",
        source_revision: "sha256:doc2000000000000",
        field: "entity_relations[0]",
        location: "entity_relations[0]",
        relation: "reads_from",
        line: null,
        excerpt: null,
      }),
    ).toBe("Объявление связи сущностей «читает из», entity_relations[0] · DOC-2, ревизия sha256:doc20000");
  });
});

describe("«Посмотреть влияние» on a change proposal", () => {
  it("reads the preview on demand and shows why each document is listed, with its revision and quote", async () => {
    const calls = mockApi([
      { path: `/api/drafts/${ID}`, body: proposal() },
      { path: `/api/drafts/${ID}/impact`, body: PREVIEW },
    ]);
    renderRoutes(`/proposals/${ID}`, ROUTES, on);
    const section = await screen.findByRole("region", { name: "Влияние изменений" });
    expect(calls.some((c) => c.url.includes("/impact"))).toBe(false); // nothing is computed before the person asks
    await userEvent.click(within(section).getByRole("button", { name: "Посмотреть влияние" }));
    expect(await within(section).findByText("Изменение может затронуть: 2 видимых документа, 0 сущностей и 1 задачу")).toBeInTheDocument();
    expect(within(section).getByText(IMPACT_COPY)).toBeInTheDocument();
    expect(within(section).getByText(/Предпросмотр ничего не изменил/)).toBeInTheDocument();

    const changed = within(section).getByRole("region", { name: "Связи изменены" });
    expect(within(changed).getByText("Текст — раздел «Общее описание»")).toBeInTheDocument();
    expect(within(changed).getByText(/еженедельно передаёт/)).toBeInTheDocument();
    expect(within(changed).getByText(/SEM-NONE-404 — не найден среди доступных/)).toBeInTheDocument();

    const attention = within(section).getByRole("region", { name: "Связано, требует внимания" });
    const items = within(attention).getAllByRole("listitem").filter((li) => li.classList.contains("impact-item"));
    expect(items).toHaveLength(2);
    const arch = items[0] as HTMLElement;
    expect(within(arch).getByText("Может потребовать проверки")).toBeInTheDocument();
    expect(within(arch).getByRole("link", { name: /SEM-ARCH-001/ })).toHaveAttribute("href", "/documents/SEM-ARCH-001");
    expect(within(arch).getByText(/Почему показано/)).toBeInTheDocument();
    expect(within(arch).getByText(ARCH.why)).toBeInTheDocument();
    expect(within(arch).getByText(/ежедневное обновление метаданных/)).toBeInTheDocument();
    expect(within(arch).getByText(/Принцип актуализации/)).toBeInTheDocument();
    expect(within(arch).getAllByText(/sha256:arch0000/).length).toBeGreaterThan(0); // the source revision
    expect(within(arch).getByText(/WikiLink в тексте, строка 11/)).toBeInTheDocument();
    expect(within(items[1] as HTMLElement).getByText("Связано")).toBeInTheDocument();
    const tasks = within(section).getByRole("region", { name: "Задачи" });
    expect(within(tasks).getByRole("link", { name: /VIS-1/ })).toHaveAttribute("href", "/tasks/VIS-1");
  });

  it("asks for the second hop only when the person chooses it", async () => {
    const calls = mockApi([
      { path: `/api/drafts/${ID}`, body: proposal() },
      { path: `/api/drafts/${ID}/impact?depth=2`, body: { ...PREVIEW, depth: 2 } },
    ]);
    renderRoutes(`/proposals/${ID}`, ROUTES, on);
    const section = await screen.findByRole("region", { name: "Влияние изменений" });
    await userEvent.click(within(section).getByRole("checkbox", { name: /вторые связи/ }));
    await userEvent.click(within(section).getByRole("button", { name: "Посмотреть влияние" }));
    await within(section).findByText(/Изменение может затронуть/);
    expect(calls.filter((c) => c.url.includes("/impact")).map((c) => c.url)).toEqual([`/api/drafts/${ID}/impact?depth=2`]);
  });

  it("shows an entity with its kind and status in Russian", async () => {
    const entity: ImpactAffectedItem = {
      ...DATA,
      kind: "entity",
      id: "ent:integration:INT-A",
      title: "Поток A",
      status: "declared",
      type: "integration",
      revision: null,
      evidence_kind: "entity_declaration",
      label: "may_require_review",
      why: "Сущность объявлена только в этом документе: после изменения её не будет в графе.",
      app_path: "/graph/entities?entity=ent%3Aintegration%3AINT-A",
    };
    mockApi([
      { path: `/api/drafts/${ID}`, body: proposal() },
      { path: `/api/drafts/${ID}/impact`, body: { ...PREVIEW, potentially_affected: [entity] } },
    ]);
    renderRoutes(`/proposals/${ID}`, ROUTES, on);
    const section = await screen.findByRole("region", { name: "Влияние изменений" });
    await userEvent.click(within(section).getByRole("button", { name: "Посмотреть влияние" }));
    expect(await within(section).findByText(/сущность · Интеграция · Объявлено, не утверждено/)).toBeInTheDocument();
    expect(within(section).queryByText(/· integration|declared/)).toBeNull(); // the id itself stays as written
  });

  it("a changed depth drops the shown result: no preview of the other depth stays on screen", async () => {
    mockApi([
      { path: `/api/drafts/${ID}`, body: proposal() },
      { path: `/api/drafts/${ID}/impact`, body: PREVIEW },
    ]);
    renderRoutes(`/proposals/${ID}`, ROUTES, on);
    const section = await screen.findByRole("region", { name: "Влияние изменений" });
    await userEvent.click(within(section).getByRole("button", { name: "Посмотреть влияние" }));
    await within(section).findByText(/Изменение может затронуть/);
    await userEvent.click(within(section).getByRole("checkbox", { name: /вторые связи/ }));
    expect(within(section).queryByText(/Изменение может затронуть/)).toBeNull();
    expect(within(section).getByRole("button", { name: "Посмотреть влияние" })).toBeInTheDocument();
  });

  it("a moved document is named; nothing stale is shown", async () => {
    mockApi([
      { path: `/api/drafts/${ID}`, body: proposal() },
      {
        path: `/api/drafts/${ID}/impact`,
        status: 409,
        body: { code: "impact_stale_revision", message: "Документ изменился после того, как вы открыли его", details: { current_revision: "x" } },
      },
    ]);
    renderRoutes(`/proposals/${ID}`, ROUTES, on);
    const section = await screen.findByRole("region", { name: "Влияние изменений" });
    await userEvent.click(within(section).getByRole("button", { name: "Посмотреть влияние" }));
    expect(await within(section).findByText(/Документ изменился после создания предложения/)).toBeInTheDocument();
    expect(within(section).queryByText(/Изменение может затронуть/)).toBeNull();
  });

  it("is absent when the stand switched it off and on a settled proposal", async () => {
    mockApi([{ path: `/api/drafts/${ID}`, body: proposal() }]);
    const off = renderRoutes(`/proposals/${ID}`, ROUTES, session);
    await screen.findByRole("table", { name: "Изменения построчно" });
    expect(screen.queryByRole("region", { name: "Влияние изменений" })).toBeNull();
    off.unmount();
    mockApi([{ path: `/api/drafts/${ID}`, body: proposal({ status: "merged", can_mark_ready: false }) }]);
    renderRoutes(`/proposals/${ID}`, ROUTES, on);
    await screen.findByRole("table", { name: "Изменения построчно" });
    expect(screen.queryByRole("region", { name: "Влияние изменений" })).toBeNull();
  });
});
