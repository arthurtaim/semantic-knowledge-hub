import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { DecisionHistory, SessionResponse } from "../api/types";
import { DocumentPage } from "../pages/DocumentPage";
import { arisDetail, session } from "./fixtures";
import { mockApi, renderAt } from "./helpers";

/*
 * M12-G5 «История решений» (docs/DECISION_HISTORY.md) on the «История» tab: the merge request of the current revision
 * only when the server verified it, «неизвестно» for who merged it, replacements only from a declared
 * relations: supersedes, linked decisions with the link that ties them — and an honest empty state.
 */

const on: SessionResponse = { ...session, features: { ...session.features, decision_history: true } };
const DOC = "SEM-INT-ARIS-001";
const doc = (id: string, overrides: Partial<DecisionHistory["events"][number]["document"]> = {}) => ({
  id,
  title: `Документ ${id}`,
  status: "approved" as const,
  type: "decision" as const,
  revision: `sha256:${id.toLowerCase().replace(/[^a-z0-9]/g, "")}00000000`,
  app_path: `/documents/${id}`,
  stale: false,
  ...overrides,
});

const BASE: DecisionHistory = {
  mode: "read_only",
  algorithm: "decision_history/1",
  document_id: DOC,
  document_title: "ARIS integration",
  document_status: "approved",
  document_type: "integration",
  source: "gitlab",
  revision: "sha256:df6c505c42a7e51e",
  generation: "g7",
  source_stale: false,
  current_revision: {
    revision: "sha256:df6c505c42a7e51e",
    revision_date: "2026-12-03T09:00:00Z",
    state: "verified_merge_request",
    merge_request_url: "https://gitlab.example/semantic/knowledge/-/merge_requests/7",
    proposal_id: "a".repeat(32),
    proposed_by: "alice",
    approved_by: null,
    merge_synced_at: "2026-12-03T09:05:00Z",
    note: "GitLab подтверждает, что эта ревизия получена через этот MR, и её текст в точности совпадает с текстом предложения.",
  },
  events: [
    {
      kind: "supersedes",
      document: doc("SEM-INT-OLD-001", { type: "integration", status: "deprecated" }),
      direction: "outgoing",
      links: [{ direction: "outgoing", relation: "supersedes", via: ["typed"], lines: [], excerpts: [] }],
      supersedes_confirmed: true,
      evidence_eligible: true,
      merge_request_url: null,
      proposed_by: null,
      why: "Этот документ явно объявляет замену (relations: supersedes).",
    },
    {
      kind: "related_decision",
      document: doc("SEM-DEC-005", { title: "ADR — контракт A → B" }),
      direction: "incoming",
      links: [{ direction: "incoming", relation: "references", via: ["inline", "related_ids"], lines: [30], excerpts: ["Документы [[SEM-INT-ARIS-001]] описывают обмен."] }],
      supersedes_confirmed: false,
      evidence_eligible: true,
      merge_request_url: "https://gitlab.example/semantic/knowledge/-/merge_requests/5",
      proposed_by: "bob",
      why: "Решение (ADR) связано с этим документом объявленной ссылкой.",
    },
  ],
  summary: { decisions: 1, supersedes: 1, superseded_by: 0 },
  notes: ["Ссылка (WikiLink, related_ids) не доказывает, что одно решение заменяет другое: замена — только явное relations: supersedes в документе."],
  warnings: [],
};

function routes(body: DecisionHistory | null, status = 200) {
  return [
    { path: `/api/documents/${DOC}`, body: arisDetail },
    { path: `/api/drafts?document_id=${DOC}`, body: { items: [], total: 0 } },
    ...(body ? [{ path: `/api/documents/${DOC}/decisions`, body, status }] : []),
  ];
}

async function openHistory() {
  await userEvent.click(await screen.findByRole("tab", { name: "История" }));
  return screen.findByRole("region", { name: "История решений" });
}

describe("«История решений»", () => {
  it("names the verified MR of the current revision, its proposer, and «неизвестно» for who merged it", async () => {
    mockApi(routes(BASE));
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openHistory();
    const current = await within(section).findByRole("region", { name: "MR текущей ревизии" });
    expect(within(current).getByRole("link", { name: "Открыть MR" })).toHaveAttribute(
      "href",
      "https://gitlab.example/semantic/knowledge/-/merge_requests/7",
    );
    expect(within(current).getByText("alice")).toBeInTheDocument();
    expect(within(current).getByText("неизвестно")).toBeInTheDocument();
    expect(within(current).getByText(/в точности совпадает/)).toBeInTheDocument();
  });

  it("shows a declared replacement and a linked decision with the link that ties them", async () => {
    mockApi(routes(BASE));
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openHistory();
    const replaces = await within(section).findByRole("region", { name: "Заменяет" });
    expect(within(replaces).getByRole("link", { name: /SEM-INT-OLD-001/ })).toHaveAttribute("href", "/documents/SEM-INT-OLD-001");
    expect(within(replaces).getByText(/relations: supersedes/)).toBeInTheDocument();
    const decisions = within(section).getByRole("region", { name: "Связанные решения (ADR)" });
    const items = within(decisions).getAllByRole("listitem").filter((li) => li.classList.contains("decision-event"));
    expect(items).toHaveLength(1);
    const adr = items[0] as HTMLElement;
    expect(within(adr).getByRole("link", { name: /SEM-DEC-005/ })).toHaveAttribute("href", "/documents/SEM-DEC-005");
    expect(within(adr).getByText(/ADR ссылается на этот документ: WikiLink \(строка 30\), related_ids/)).toBeInTheDocument();
    expect(within(adr).getByText(/Документы \[\[SEM-INT-ARIS-001\]\] описывают обмен/)).toBeInTheDocument();
    expect(within(adr).getByRole("link", { name: "MR текущей ревизии ADR" })).toHaveAttribute(
      "href",
      "https://gitlab.example/semantic/knowledge/-/merge_requests/5",
    );
    expect(within(section).getByText(/не доказывает, что одно решение заменяет другое/)).toBeInTheDocument();
  });

  it("says when the MR could not be confirmed and when there are no decisions — nothing invented", async () => {
    mockApi(
      routes({
        ...BASE,
        current_revision: {
          ...BASE.current_revision,
          state: "not_verified",
          merge_request_url: null,
          proposal_id: null,
          proposed_by: null,
          merge_synced_at: null,
          note: "Для этой ревизии не удалось подтвердить связь с MR.",
        },
        events: [],
        summary: { decisions: 0, supersedes: 0, superseded_by: 0 },
        notes: [],
      }),
    );
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openHistory();
    expect(await within(section).findByText("Для этой ревизии не удалось подтвердить связь с MR.")).toBeInTheDocument();
    expect(within(section).queryByRole("link", { name: "Открыть MR" })).toBeNull();
    expect(within(section).getByText("Нет связанных решений.")).toBeInTheDocument();
  });

  it("warns that a stale source is not current and never calls its revision current", async () => {
    mockApi(routes({ ...BASE, source_stale: true, warnings: ["Индекс этого документа не обновлялся после последней синхронизации."] }));
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openHistory();
    expect(await within(section).findByText(/не обновлялся после последней синхронизации/)).toBeInTheDocument();
    expect(within(section).getByRole("region", { name: "MR последней прочитанной ревизии" })).toBeInTheDocument();
    expect(within(section).queryByRole("region", { name: "MR текущей ревизии" })).toBeNull();
  });

  it("marks a declaration of an unapproved document as no evidence", async () => {
    const draftAdr = {
      ...BASE.events[1]!,
      document: doc("SEM-DEC-098", { title: "Черновик ADR", status: "draft" }),
      evidence_eligible: false,
      merge_request_url: null,
      proposed_by: null,
      why: "Объявлено в документе со статусом «Черновик»: пока он не утверждён, это не подтверждение.",
    };
    mockApi(routes({ ...BASE, events: [...BASE.events, draftAdr] }));
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openHistory();
    const decisions = await within(section).findByRole("region", { name: "Связанные решения (ADR)" });
    const draft = within(decisions)
      .getAllByRole("listitem")
      .find((li) => li.classList.contains("decision-event") && li.textContent?.includes("SEM-DEC-098")) as HTMLElement;
    expect(within(draft).getByText("Не утверждено — не подтверждение")).toBeInTheDocument();
    expect(within(draft).getByText(/пока он не утверждён, это не подтверждение/)).toBeInTheDocument();
    const approved = within(decisions)
      .getAllByRole("listitem")
      .find((li) => li.classList.contains("decision-event") && li.textContent?.includes("SEM-DEC-005")) as HTMLElement;
    expect(within(approved).queryByText("Не утверждено — не подтверждение")).toBeNull();
  });

  it("says when an ADR's MR is not confirmed and when its index is stale", async () => {
    const unconfirmed = { ...BASE.events[1]!, merge_request_url: null, proposed_by: null };
    const stale = {
      ...BASE.events[1]!,
      document: doc("SEM-DEC-006", { title: "ADR с устаревшим индексом", stale: true }),
      merge_request_url: null,
      proposed_by: null,
    };
    mockApi(routes({ ...BASE, events: [BASE.events[0]!, unconfirmed, stale] }));
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openHistory();
    const decisions = await within(section).findByRole("region", { name: "Связанные решения (ADR)" });
    expect(within(decisions).getByText("MR текущей ревизии ADR не подтверждён.")).toBeInTheDocument();
    expect(within(decisions).getByText("Индекс ADR устарел: MR его текущей ревизии не показывается.")).toBeInTheDocument();
  });

  it("is absent when the stand switched it off", async () => {
    mockApi(routes(null));
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, session);
    await userEvent.click(await screen.findByRole("tab", { name: "История" }));
    expect(await screen.findByText("К этому документу предложений изменений не было.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "История решений" })).toBeNull();
  });
});
