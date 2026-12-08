import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { QualityFinding, QualityReview, QualityReviewState, SessionResponse } from "../api/types";
import { DocumentPage } from "../pages/DocumentPage";
import { ProposalDetailPage } from "../pages/ProposalDetailPage";
import { arisDetail, proposal, session } from "./fixtures";
import { mockApi, renderAt, renderRoutes } from "./helpers";

/*
 * M12-G3 «Проверка качества» (docs/DOCUMENT_QUALITY_REVIEW.md): the reviewer PROPOSES findings — by rule or, when a
 * model is available for a synthetic document, by the model with server-verified quotes — and a person decides each
 * one. Nothing is written to the document: a fix is an ordinary draft and MR. A rules-only review never looks like AI.
 */

const DOC = arisDetail.id;
const REV = arisDetail.revision;
const DRAFT = "a".repeat(32);
const on: SessionResponse = { ...session, features: { ...session.features, quality_review: true } };
const onBoth: SessionResponse = { ...session, features: { ...session.features, quality_review: true, impact_preview: true } };

const finding = (overrides: Partial<QualityFinding>): QualityFinding => ({
  id: "QF-000000000001",
  category: "broken_reference",
  severity: "warning",
  origin: "rules",
  rule: "links/1",
  code: "wikilink_missing",
  status: "pending_human_review",
  evidence_state: "verified",
  hypothesis: false,
  statement: "Ссылка [[SEM-NONE-404]] ведёт на документ, который не найден среди доступных вам документов.",
  evidence: [
    {
      document_id: DOC,
      title: arisDetail.title,
      status: "approved",
      revision: REV,
      quote: "Строка про обмен: см. [[SEM-NONE-404]].",
      section: "Связи",
      line: 12,
      field: null,
      verified_quote: true,
    },
  ],
  template: null,
  impact: null,
  confidence: null,
  decided_by: null,
  decided_at: null,
  automatically_applied: false,
  sources: [],
  ...overrides,
});

const SECTION = finding({
  id: "QF-000000000002",
  category: "incomplete_section",
  code: "template_section_missing",
  rule: "template_sections/1",
  statement: "Нет обязательного раздела «Маппинг» шаблона «Интеграция» v1.",
  evidence: [{ ...finding({}).evidence[0]!, quote: null, line: null, section: "Маппинг", verified_quote: false }],
  template: { id: "integration", version: 1, pinned: true },
});

const review = (overrides: Partial<QualityReview> = {}): QualityReview => {
  const findings = overrides.findings ?? [finding({}), SECTION];
  return {
    review_id: "r".repeat(32),
    policy_version: "quality_review/1",
    target: "document",
    target_id: DOC,
    document_id: DOC,
    document_title: arisDetail.title,
    reviewed_revision: REV,
    generation: "g7",
    scope: "linked",
    requested_mode: "rules",
    mode: "rules_only",
    degraded: false,
    degradation: null,
    model_id: null,
    prompt_version: null,
    status: findings.length ? "completed_with_findings" : "completed_no_findings",
    stale: false,
    created_at: "2026-12-04T09:00:00Z",
    created_by: "local-demo-user",
    findings,
    summary: { total: findings.length, errors: 0, warnings: findings.length, suggestions: 0, decided: 0 },
    model_rejected: {},
    model_context: [],
    notes: [],
    note_sources: {},
    warnings: [],
    changes_written: 0,
    approved_documents_modified: 0,
    ...overrides,
  };
};

const state = (overrides: Partial<QualityReviewState> = {}): QualityReviewState => ({
  target: "document",
  target_id: DOC,
  document_id: DOC,
  current_revision: REV,
  model: { available: false, reason: "Языковая модель не подключена (режим mock) — доступна только проверка по правилам." },
  modes: ["rules"],
  latest: null,
  ...overrides,
});

function documentRoutes(extra: Parameters<typeof mockApi>[0] = []) {
  return [
    { path: `/api/documents/${DOC}`, body: arisDetail },
    { path: `/api/drafts?document_id=${DOC}`, body: { items: [], total: 0 } },
    ...extra,
  ];
}

async function openQuality() {
  await userEvent.click(await screen.findByRole("tab", { name: "Проверка качества" }));
  return screen.findByRole("region", { name: "Проверка качества" });
}

describe("«Проверка качества» on a document", () => {
  it("without a model it is a rules-only review, said as such; the AI mode is unavailable with its reason", async () => {
    const calls = mockApi(
      documentRoutes([
        { path: `/api/documents/${DOC}/quality-review`, body: state() },
        { method: "POST", path: `/api/documents/${DOC}/quality-review`, body: review() },
      ]),
    );
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openQuality();
    const ai = await within(section).findByRole("radio", { name: "Расширенная (с ИИ)" });
    expect(ai).toBeDisabled();
    expect(within(section).getByText(/Языковая модель не подключена/)).toBeInTheDocument();
    expect(within(section).getByRole("radio", { name: "Быстрая (правила)" })).toBeChecked();
    await userEvent.click(within(section).getByRole("button", { name: "Проверить" }));
    expect(await within(section).findByText("Проверка по правилам")).toBeInTheDocument();
    expect(within(section).queryByText(/ИИ —/)).toBeNull();
    const post = calls.find((c) => c.method === "POST");
    expect(post?.body).toEqual({ base_revision: REV, mode: "rules", scope: "linked" });

    const items = within(section).getAllByRole("listitem").filter((li) => li.classList.contains("quality-finding"));
    expect(items).toHaveLength(2);
    const broken = items[0] as HTMLElement;
    expect(within(broken).getByText("Битая ссылка")).toBeInTheDocument();
    expect(within(broken).getByText("Правило")).toBeInTheDocument();
    expect(within(broken).getByText("Ждёт решения человека")).toBeInTheDocument();
    expect(within(broken).getByText("Строка про обмен: см. [[SEM-NONE-404]].")).toBeInTheDocument();
    expect(within(broken).getByRole("link", { name: "Открыть цитату" }).getAttribute("href")).toContain(`/documents/${DOC}?`);
    const missing = items[1] as HTMLElement;
    expect(within(missing).getByText("Неполный раздел")).toBeInTheDocument();
    expect(within(missing).getByText("Шаблон integration v1 — версия закреплена в документе")).toBeInTheDocument();
    expect(within(section).getByText(/Замечания ничего не меняют в документе/)).toBeInTheDocument();
    expect(within(section).getByRole("link", { name: "Исправить в черновике" })).toHaveAttribute(
      "href",
      `/documents/${DOC}/edit`,
    );
  });

  it("a person decides a finding; only the decision is sent", async () => {
    const decided = review({
      findings: [{ ...finding({}), status: "rejected", decided_by: "local-demo-user", decided_at: "2026-12-04T09:01:00Z" }, SECTION],
    });
    const calls = mockApi(
      documentRoutes([
        { path: `/api/documents/${DOC}/quality-review`, body: state({ latest: review() }) },
        { method: "POST", path: `/api/quality-reviews/${"r".repeat(32)}/findings/QF-000000000001/decision`, body: decided },
      ]),
    );
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openQuality();
    const first = (await within(section).findAllByRole("listitem")).find((li) => li.classList.contains("quality-finding")) as HTMLElement;
    await userEvent.click(within(first).getByRole("button", { name: "Отклонить" }));
    expect(await within(first).findByText("Отклонено")).toBeInTheDocument();
    expect(within(first).getByText(/local-demo-user/)).toBeInTheDocument();
    const writes = calls.filter((c) => c.method !== "GET");
    expect(writes).toHaveLength(1);
    expect(writes[0]?.body).toEqual({ decision: "rejected" });
  });

  it("a stale review says so and takes no decisions", async () => {
    mockApi(documentRoutes([{ path: `/api/documents/${DOC}/quality-review`, body: state({ latest: review({ stale: true }) }) }]));
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openQuality();
    expect(await within(section).findByText(/Документ изменился после проверки/)).toBeInTheDocument();
    for (const button of within(section).getAllByRole("button", { name: "Подтвердить" })) expect(button).toBeDisabled();
  });

  it("a 409 on a decision marks the review stale", async () => {
    mockApi(
      documentRoutes([
        { path: `/api/documents/${DOC}/quality-review`, body: state({ latest: review() }) },
        {
          method: "POST",
          path: /\/decision$/,
          status: 409,
          body: {
            code: "quality_review_stale",
            message: "Документ изменился после проверки: решение по замечанию не сохраняется. Запустите проверку заново.",
            request_id: "t",
          },
        },
      ]),
    );
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openQuality();
    const first = (await within(section).findAllByRole("listitem")).find((li) => li.classList.contains("quality-finding")) as HTMLElement;
    await userEvent.click(within(first).getByRole("button", { name: "Подтвердить" }));
    expect(await within(section).findByText(/решение по замечанию не сохраняется/)).toBeInTheDocument();
    for (const button of within(section).getAllByRole("button", { name: "Подтвердить" })) expect(button).toBeDisabled();
  });

  it("model findings are labelled as model suggestions with the model's estimate; hypotheses and thin evidence are said", async () => {
    const ai = review({
      requested_mode: "ai",
      mode: "rules_and_ai",
      model_id: "scripted-quality",
      prompt_version: "skh-quality/1",
      model_rejected: { quote_not_found: 2 },
      findings: [
        finding({ id: "QF-0000000000a1", category: "unclear_definition", severity: "suggestion", origin: "ai", rule: "model", confidence: 0.62, statement: "Уточните, что означает «Время обработки»." }),
        finding({ id: "QF-0000000000a2", category: "possible_contradiction", severity: "suggestion", origin: "ai", rule: "model", hypothesis: true, evidence_state: "insufficient_evidence", statement: "Расходится периодичность — недостаточно доказательств." }),
      ],
    });
    mockApi(
      documentRoutes([
        { path: `/api/documents/${DOC}/quality-review`, body: state({ model: { available: true, reason: null }, modes: ["rules", "ai"] }) },
        { method: "POST", path: `/api/documents/${DOC}/quality-review`, body: ai },
      ]),
    );
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openQuality();
    await userEvent.click(await within(section).findByRole("radio", { name: "Расширенная (с ИИ)" }));
    await userEvent.click(within(section).getByRole("button", { name: "Проверить" }));
    expect(await within(section).findByText("Проверка по правилам и ИИ · модель scripted-quality")).toBeInTheDocument();
    const items = within(section).getAllByRole("listitem").filter((li) => li.classList.contains("quality-finding"));
    expect(within(items[0] as HTMLElement).getByText("ИИ — предложение модели")).toBeInTheDocument();
    expect(within(items[0] as HTMLElement).getByText("Оценка модели: 62%")).toBeInTheDocument();
    expect(within(items[1] as HTMLElement).getByText("Гипотеза")).toBeInTheDocument();
    expect(within(items[1] as HTMLElement).getByText("Недостаточно доказательств")).toBeInTheDocument();
    expect(within(section).getByText("Отброшено замечаний модели без проверенной цитаты: 2.")).toBeInTheDocument();
  });

  it("a run that fell back to the rules says why", async () => {
    mockApi(
      documentRoutes([
        { path: `/api/documents/${DOC}/quality-review`, body: state({ model: { available: true, reason: null }, modes: ["rules", "ai"] }) },
        {
          method: "POST",
          path: `/api/documents/${DOC}/quality-review`,
          body: review({ requested_mode: "ai", degraded: true, degradation: "model_failed", warnings: ["Модель не ответила или ответила не по формату — показана проверка по правилам."] }),
        },
      ]),
    );
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openQuality();
    await userEvent.click(await within(section).findByRole("radio", { name: "Расширенная (с ИИ)" }));
    await userEvent.click(within(section).getByRole("button", { name: "Проверить" }));
    expect(await within(section).findByText(/Модель не ответила или ответила не по формату/)).toBeInTheDocument();
    expect(within(section).getByText("Проверка по правилам")).toBeInTheDocument();
  });

  it("quotes and statements are text, never markup", async () => {
    const hostile = '<img src=x onerror="alert(1)"> <script>alert(2)</script>';
    mockApi(
      documentRoutes([
        {
          path: `/api/documents/${DOC}/quality-review`,
          body: state({ latest: review({ findings: [finding({ statement: hostile, evidence: [{ ...finding({}).evidence[0]!, quote: hostile }] })] }) }),
        },
      ]),
    );
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openQuality();
    expect((await within(section).findAllByText(hostile)).length).toBe(2);
    expect(section.querySelector("img, script")).toBeNull();
  });

  it("«Открыть цитату» of the document itself switches to «Текст», where the quote is shown", async () => {
    mockApi(documentRoutes([{ path: `/api/documents/${DOC}/quality-review`, body: state({ latest: review() }) }]));
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openQuality();
    await userEvent.click(within(section).getAllByRole("link", { name: "Открыть цитату" })[0]!);
    expect(await screen.findByRole("tab", { name: "Текст" })).toHaveAttribute("aria-selected", "true");
  });

  it("names the documents the model read next to this one", async () => {
    const ai = review({ mode: "rules_and_ai", requested_mode: "ai", model_id: "scripted-quality", model_context: ["SEM-ARCH-001"] });
    mockApi(documentRoutes([{ path: `/api/documents/${DOC}/quality-review`, body: state({ latest: ai }) }]));
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, on);
    const section = await openQuality();
    expect(within(section).getByText("Модель прочитала, кроме этого документа: SEM-ARCH-001.")).toBeInTheDocument();
  });

  it("a link to #doc-quality on a stand without the feature opens «Текст», never the raw Markdown", async () => {
    mockApi(documentRoutes());
    renderAt(`/documents/${DOC}#doc-quality`, "/documents/:id", <DocumentPage />, session);
    expect(await screen.findByRole("tab", { name: "Текст" })).toHaveAttribute("aria-selected", "true");
    expect(document.querySelector(".raw-source")).toBeNull();
  });

  it("is absent when the stand switched it off", async () => {
    mockApi(documentRoutes());
    renderAt(`/documents/${DOC}`, "/documents/:id", <DocumentPage />, session);
    await screen.findByRole("tab", { name: "Текст" });
    expect(screen.queryByRole("tab", { name: "Проверка качества" })).toBeNull();
  });
});

describe("«Проверка качества» on a change proposal", () => {
  it("reviews the proposal's text; a fix continues the same draft; the impact finding points to «Влияние изменений»", async () => {
    const impact = finding({
      id: "QF-0000000000b1",
      category: "possible_impact",
      severity: "suggestion",
      rule: "impact_preview/1",
      code: "may_require_review",
      statement: "Изменение может потребовать проверки связанных объектов: 1.",
      evidence: [],
      impact: { draft_id: DRAFT, may_require_review: 1, snapshot_fingerprint: "f".repeat(64) },
    });
    const proposed = finding({
      id: "QF-0000000000b2",
      category: "possible_contradiction",
      rule: "frequency_mismatch/1",
      statement: "Периодичность для DATASET-DEMO расходится.",
      evidence: [
        { ...finding({}).evidence[0]!, revision: "sha256:" + "1".repeat(64), quote: "Модуль A еженедельно передаёт метаданные." },
        { ...finding({}).evidence[0]!, document_id: "SEM-ARCH-001", title: "Архитектура", revision: "sha256:arch", quote: "ежедневное обновление" },
      ],
    });
    mockApi([
      { path: `/api/drafts/${DRAFT}`, body: proposal() },
      {
        path: `/api/drafts/${DRAFT}/quality-review`,
        body: state({ target: "draft", target_id: DRAFT, current_revision: "sha256:" + "1".repeat(64) }),
      },
      {
        method: "POST",
        path: `/api/drafts/${DRAFT}/quality-review`,
        body: review({ target: "draft", target_id: DRAFT, reviewed_revision: "sha256:" + "1".repeat(64), findings: [proposed, impact] }),
      },
    ]);
    renderRoutes(`/proposals/${DRAFT}`, { "/proposals/:id": <ProposalDetailPage /> }, onBoth);
    const section = await screen.findByRole("region", { name: "Проверка качества" });
    await userEvent.click(await within(section).findByRole("button", { name: "Проверить" }));
    const items = (await within(section).findAllByRole("listitem")).filter((li) => li.classList.contains("quality-finding"));
    const contradiction = items[0] as HTMLElement;
    // the proposal's own quote is from its text, not from the document: no «Открыть цитату» for it
    expect(within(contradiction).getAllByRole("link", { name: "Открыть цитату" })).toHaveLength(1);
    expect(within(contradiction).getByText("цитата из текста предложения")).toBeInTheDocument();
    expect(within(items[1] as HTMLElement).getByRole("link", { name: "Открыть «Влияние изменений»" })).toHaveAttribute("href", "#impact-title");
    expect(within(section).getByRole("link", { name: "Исправить в черновике" })).toHaveAttribute("href", `/documents/SEM-INT-ARIS-001/edit?draft=${DRAFT}`);
  });

  it("a proposal of a NEW document is fixed in the new-document editor", async () => {
    mockApi([
      { path: `/api/drafts/${DRAFT}`, body: { ...proposal(), operation: "create" } },
      { path: `/api/drafts/${DRAFT}/quality-review`, body: state({ target: "draft", target_id: DRAFT }) },
    ]);
    renderRoutes(`/proposals/${DRAFT}`, { "/proposals/:id": <ProposalDetailPage /> }, onBoth);
    const section = await screen.findByRole("region", { name: "Проверка качества" });
    expect(await within(section).findByRole("link", { name: "Исправить в черновике" })).toHaveAttribute(
      "href",
      `/documents/new?draft=${DRAFT}`,
    );
  });
});
