import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { shotsDir } from "./shots";

/*
 * M12-G3 «Проверка качества» (docs/DOCUMENT_QUALITY_REVIEW.md) end to end on the integration_mock stack (@gitlab: the
 * loopback GitLab TEST DOUBLE, AI_PROVIDER=mock). Pack scenario on synthetic documents made in this run: an approved
 * architecture says the daily update of DATASET-DEMO is the target rule; a change proposal makes the integration
 * «еженедельно» and adds a WikiLink to a document that does not exist. «Проверить» (rules): a possible contradiction
 * with two exact quotes, a broken link, a possible impact pointing to «Влияние изменений»; the AI mode is unavailable
 * and says why; a person confirms a finding; nothing is written (no draft, no MR, the document unchanged); on the
 * document page a review becomes stale once the document moves. Screenshots: reports/m12/g3-reviewer/screenshots/.
 * Passing against the double is NOT evidence about a real GitLab or a live model.
 */
const GITLAB = "http://127.0.0.1:8929";
const HEADERS = { "X-SKH-Client": "e2e" };
const SHOTS = shotsDir("../reports/m12/g3-reviewer/screenshots");

function uniqueId(prefix: string): string {
  return `${prefix}-${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 90 + 10)}`;
}

async function call<T>(request: APIRequestContext, method: string, path: string, data?: unknown): Promise<T> {
  const response = await request.fetch(path, { method, headers: HEADERS, data });
  expect(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`).toBeTruthy();
  return (await response.json()) as T;
}

async function mergeRequestCount(request: APIRequestContext): Promise<number> {
  const state = (await (await request.get(`${GITLAB}/__mock__/state`)).json()) as { merge_requests: unknown[] };
  return state.merge_requests.length;
}

/** ready → MR → merge in the double → refresh: how a document reaches the knowledge base in this stack. */
async function mergeThroughApi(page: Page, request: APIRequestContext, draftId: string): Promise<void> {
  const ready = await page.request.post(`/api/drafts/${draftId}/mark-ready`, { headers: HEADERS });
  expect(ready.ok(), await ready.text()).toBeTruthy();
  const submitted = await call<{ merge_request: { iid: number } }>(page.request, "POST", `/api/drafts/${draftId}/submit`);
  expect((await request.post(`${GITLAB}/__mock__/merge-requests/${submitted.merge_request.iid}/merge`)).ok()).toBeTruthy();
  expect((await call<{ status: string }>(page.request, "POST", `/api/drafts/${draftId}/refresh-status`)).status).toBe("merged");
}

async function createApproved(page: Page, request: APIRequestContext, metadata: Record<string, unknown>, body: string, skeleton: string) {
  const draft = await call<{ id: string }>(page.request, "POST", "/api/authoring/drafts", {
    template_id: "architecture",
    metadata: { owner: "semantic-team", status: "approved", ...metadata },
    body: `${body}\n\n${skeleton}`,
    reason: "E2E: синтетический документ для проверки качества",
  });
  await mergeThroughApi(page, request, draft.id);
}

async function proposeChange(page: Page, id: string, edit: (raw: string) => string): Promise<string> {
  const doc = await call<{ revision: string; raw: string }>(page.request, "GET", `/api/documents/${id}`);
  const created = await call<{ id: string }>(page.request, "POST", "/api/drafts", {
    document_id: id,
    base_revision: doc.revision,
    proposed_content: edit(doc.raw),
    reason: "E2E: передача раз в неделю",
  });
  return created.id;
}

test("@gitlab quality: «Проверить» → contradiction with two quotes, broken link, impact → a person decides → read-only → stale", async ({ page, request }) => {
  await request.post(`${GITLAB}/__mock__/reset`);
  const integration = uniqueId("SEM-QRI");
  const architecture = uniqueId("SEM-QRA");
  const missing = uniqueId("SEM-NONE");
  const templates = await call<{ id: string; skeleton: string }[]>(page.request, "GET", "/api/authoring/templates");
  const skeleton = templates.find((t) => t.id === "architecture")?.skeleton ?? "";

  // setup: two approved synthetic documents (ordinary merged changes); the architecture links to the integration
  await createApproved(
    page,
    request,
    { id: integration, title: `Интеграция A → B ${integration}`, importance: "t2" },
    `# Интеграция A → B\n\n## Общее описание\n\nМодуль A ежедневно передаёт метаданные набора DATASET-DEMO в модуль B.`,
    skeleton,
  );
  await createApproved(
    page,
    request,
    { id: architecture, title: `Архитектура обмена ${architecture}`, importance: "t1" },
    `# Архитектура обмена\n\nПодробный интерфейс описан в [[${integration}|спецификации интеграции]].\n\n## Принцип актуализации\n\n` +
      "В текущем примере ежедневное обновление метаданных является целевым проектным правилом для набора DATASET-DEMO.",
    skeleton,
  );

  // the change proposal: «еженедельно» and a link to a document that does not exist
  const candidate = (raw: string) =>
    `${raw.replace("Модуль A ежедневно передаёт", "Модуль A еженедельно передаёт").trimEnd()}\n\nСм. также [[${missing}]].\n`;
  const draftId = await proposeChange(page, integration, candidate);
  const mrsBefore = await mergeRequestCount(request);
  const draftsBefore = (await call<{ total: number }>(page.request, "GET", "/api/drafts")).total;

  await page.goto(`/proposals/${draftId}`);
  const section = page.getByRole("region", { name: "Проверка качества" });
  await expect(section).toBeVisible();
  await expect(section.getByRole("radio", { name: "Быстрая (правила)" })).toBeChecked();
  await expect(section.getByRole("radio", { name: "Расширенная (с ИИ)" })).toBeDisabled();
  await expect(section.getByText(/QUALITY_REVIEW_MODEL_ENABLED=false/)).toBeVisible();
  await section.getByRole("button", { name: "Проверить" }).click();
  await expect(section.getByText("Проверка по правилам", { exact: true })).toBeVisible();

  const contradiction = section.locator(".quality-finding").filter({ hasText: "Возможное противоречие" });
  await expect(contradiction).toHaveCount(1);
  await expect(contradiction.getByText("Правило", { exact: true })).toBeVisible();
  await expect(contradiction.getByText("Модуль A еженедельно передаёт метаданные набора DATASET-DEMO в модуль B.")).toBeVisible();
  await expect(contradiction.getByText(/ежедневное обновление метаданных является целевым проектным правилом/)).toBeVisible();
  await expect(contradiction.getByText("цитата из текста предложения")).toBeVisible();
  await expect(contradiction.getByRole("link", { name: "Открыть цитату" })).toHaveAttribute("href", new RegExp(`/documents/${architecture}\\?`));
  await expect(contradiction.getByText("Ждёт решения человека")).toBeVisible();

  const broken = section.locator(".quality-finding").filter({ hasText: "Битая ссылка" });
  await expect(broken).toHaveCount(1);
  await expect(broken.getByText(/не найден среди доступных/)).toBeVisible();
  const impact = section.locator(".quality-finding").filter({ hasText: "Возможное влияние" });
  await expect(impact.getByRole("link", { name: "Открыть «Влияние изменений»" })).toHaveAttribute("href", "#impact-title");
  await expect(section.getByText(/Замечания ничего не меняют в документе/)).toBeVisible();
  await section.scrollIntoViewIfNeeded();
  await section.screenshot({ path: `${SHOTS}/01-proposal-quality.png`, animations: "disabled" });

  // a person decides; the decision is recorded and shown, nothing else changes
  await contradiction.getByRole("button", { name: "Подтвердить" }).click();
  await expect(contradiction.getByText("Проверено человеком")).toBeVisible();
  await expect(contradiction.getByRole("button", { name: "Подтвердить" })).toHaveAttribute("aria-pressed", "true");
  await broken.getByRole("button", { name: "Требует уточнения" }).click();
  await expect(broken.getByText("Требует уточнения", { exact: true }).first()).toBeVisible();
  await contradiction.screenshot({ path: `${SHOTS}/02-finding-decided.png`, animations: "disabled" });
  await expect(section.getByRole("link", { name: "Исправить в черновике" })).toHaveAttribute("href", `/documents/${integration}/edit?draft=${draftId}`);

  // read-only: no draft, no MR, the document unchanged; a reload shows the reader's latest review with decisions
  expect(await mergeRequestCount(request)).toBe(mrsBefore);
  expect((await call<{ total: number }>(page.request, "GET", "/api/drafts")).total).toBe(draftsBefore);
  const still = await call<{ raw: string }>(page.request, "GET", `/api/documents/${integration}`);
  expect(still.raw).toContain("Модуль A ежедневно передаёт");
  await page.reload();
  await expect(page.getByRole("region", { name: "Проверка качества" }).getByText("Проверено человеком")).toBeVisible();

  // the document page: its own tab; the approved text agrees with the architecture — no contradiction
  await page.goto(`/documents/${integration}`);
  await page.getByRole("tab", { name: "Проверка качества" }).click();
  const tab = page.getByRole("region", { name: "Проверка качества" });
  await tab.getByRole("button", { name: "Проверить" }).click();
  await expect(tab.getByText("Проверка по правилам", { exact: true })).toBeVisible();
  await expect(tab.locator(".quality-finding").filter({ hasText: "Возможное противоречие" })).toHaveCount(0);
  await expect(tab.getByRole("link", { name: "Исправить в черновике" })).toHaveAttribute("href", `/documents/${integration}/edit`);
  await tab.screenshot({ path: `${SHOTS}/03-document-quality.png`, animations: "disabled" });

  // another person's change of the integration is merged: the review is stale and takes no decisions
  await mergeThroughApi(page, request, await proposeChange(page, integration, (raw) => `${raw.trimEnd()}\n\nУточнение другого автора.\n`));
  await page.reload();
  await page.getByRole("tab", { name: "Проверка качества" }).click();
  const staleTab = page.getByRole("region", { name: "Проверка качества" });
  await expect(staleTab.getByText(/Документ изменился после проверки/)).toBeVisible();
  for (const button of await staleTab.locator(".quality-finding__actions button").all()) await expect(button).toBeDisabled();
  await staleTab.screenshot({ path: `${SHOTS}/04-document-stale.png`, animations: "disabled" });

  // the narrow screen: a fresh proposal on the current revision
  const fresh = await proposeChange(page, integration, candidate);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/proposals/${fresh}`);
  const narrow = page.getByRole("region", { name: "Проверка качества" });
  await narrow.getByRole("button", { name: "Проверить" }).click();
  await expect(narrow.locator(".quality-finding").filter({ hasText: "Возможное противоречие" })).toHaveCount(1);
  await narrow.locator(".quality-finding").first().scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SHOTS}/05-mobile-quality.png`, animations: "disabled" });
});
