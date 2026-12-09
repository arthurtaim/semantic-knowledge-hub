import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { shotsDir } from "./shots";

/*
 * M12-G5 «История решений» (docs/DECISION_HISTORY.md) end to end on the integration_mock stack (@gitlab: the loopback
 * GitLab TEST DOUBLE). Synthetic documents made in this run: an integration, and an ADR that links to it with a
 * WikiLink. Both reach the knowledge base through ordinary proposals merged in the double. The integration's «История»
 * names the MR of its current revision (strict match), «неизвестно» for who merged it, and the ADR with the link
 * that ties them; after another author commits directly to the file, the MR is no longer claimed. Screenshots:
 * reports/m12/g5-decisions/screenshots/. Passing against the double is NOT evidence about a real GitLab.
 */
const GITLAB = "http://127.0.0.1:8929";
const HEADERS = { "X-SKH-Client": "e2e" };
const SHOTS = shotsDir("../reports/m12/g5-decisions/screenshots");

function uniqueId(prefix: string): string {
  return `${prefix}-${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 90 + 10)}`;
}

async function call<T>(request: APIRequestContext, method: string, path: string, data?: unknown): Promise<T> {
  const response = await request.fetch(path, { method, headers: HEADERS, data });
  expect(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`).toBeTruthy();
  return (await response.json()) as T;
}

/** ready → MR → merge in the double → refresh: how a document reaches the knowledge base in this stack. */
async function mergeThroughApi(page: Page, request: APIRequestContext, draftId: string): Promise<string> {
  const ready = await page.request.post(`/api/drafts/${draftId}/mark-ready`, { headers: HEADERS });
  expect(ready.ok(), await ready.text()).toBeTruthy();
  const submitted = await call<{ merge_request: { iid: number; url: string } }>(page.request, "POST", `/api/drafts/${draftId}/submit`);
  expect((await request.post(`${GITLAB}/__mock__/merge-requests/${submitted.merge_request.iid}/merge`)).ok()).toBeTruthy();
  const detail = await call<{ status: string; merge_request: { url: string } }>(page.request, "POST", `/api/drafts/${draftId}/refresh-status`);
  expect(detail.status).toBe("merged");
  return detail.merge_request.url;
}

async function createApproved(
  page: Page,
  request: APIRequestContext,
  template: string,
  metadata: Record<string, unknown>,
  body: string,
): Promise<string> {
  const templates = await call<{ id: string; skeleton: string }[]>(page.request, "GET", "/api/authoring/templates");
  const skeleton = templates.find((t) => t.id === template)?.skeleton ?? "";
  const draft = await call<{ id: string }>(page.request, "POST", "/api/authoring/drafts", {
    template_id: template,
    metadata: { owner: "semantic-team", status: "approved", ...metadata },
    body: `${body}\n\n${skeleton}`,
    reason: "E2E: синтетический документ для истории решений",
  });
  return mergeThroughApi(page, request, draft.id);
}

test("@gitlab decisions: verified MR, «неизвестно» for the merger, the linked ADR → a direct commit is not claimed", async ({ page, request }) => {
  await request.post(`${GITLAB}/__mock__/reset`);
  const integration = uniqueId("SEM-DHI");
  const adr = uniqueId("SEM-DHA");
  const mrUrl = await createApproved(
    page,
    request,
    "architecture",
    { id: integration, title: `Интеграция A → B ${integration}`, importance: "t2" },
    "# Интеграция A → B\n\n## Общее описание\n\nМодуль A передаёт метаданные набора DATASET-DEMO в модуль B.",
  );
  await createApproved(
    page,
    request,
    "adr",
    { id: adr, title: `ADR — контракт A → B ${adr}`, importance: "t1" },
    `# ADR — контракт A → B\n\n## Решение\n\nПередавать метаданные через контракт; интерфейс описан в [[${integration}]].`,
  );

  await page.goto(`/documents/${integration}`);
  await page.getByRole("tab", { name: "История" }).click();
  const section = page.getByRole("region", { name: "История решений" });
  const current = section.getByRole("region", { name: "MR текущей ревизии" });
  await expect(current.getByRole("link", { name: "Открыть MR" })).toHaveAttribute("href", mrUrl);
  await expect(current.getByText("неизвестно")).toBeVisible();
  const decisions = section.getByRole("region", { name: "Связанные решения (ADR)" });
  const item = decisions.locator(".decision-event").filter({ hasText: adr });
  await expect(item.getByRole("link", { name: new RegExp(adr) })).toHaveAttribute("href", `/documents/${adr}`);
  await expect(item.getByText(/ADR ссылается на этот документ: WikiLink \(строка \d+\)/)).toBeVisible();
  await expect(item.getByText(new RegExp(`интерфейс описан в \\[\\[${integration}\\]\\]`))).toBeVisible();
  await expect(section.getByText(/не доказывает, что одно решение заменяет другое/)).toBeVisible();
  await section.scrollIntoViewIfNeeded();
  await section.screenshot({ path: `${SHOTS}/01-decision-history.png`, animations: "disabled" });

  // the ADR's own history: it is a decision; the integration is not a decision, so it is not listed as one
  await page.goto(`/documents/${adr}`);
  await page.getByRole("tab", { name: "История" }).click();
  const adrSection = page.getByRole("region", { name: "История решений" });
  await expect(adrSection.getByText(/Этот документ — решение \(ADR\)/)).toBeVisible();
  await expect(adrSection.getByText("Нет связанных решений.")).toBeVisible();

  // another author commits directly to the integration: the new revision is not the MR's — nothing is claimed
  const path = (await call<{ path: string }>(page.request, "GET", `/api/documents/${integration}`)).path;
  expect((await request.post(`${GITLAB}/__mock__/commit`, { data: { path } })).ok()).toBeTruthy();
  await page.goto(`/documents/${integration}`);
  await page.getByRole("tab", { name: "История" }).click();
  const after = page.getByRole("region", { name: "История решений" });
  await expect(after.getByText("Для этой ревизии не удалось подтвердить связь с MR.")).toBeVisible();
  await expect(after.getByRole("link", { name: "Открыть MR" })).toHaveCount(0);
  await after.screenshot({ path: `${SHOTS}/02-not-verified.png`, animations: "disabled" });

  // the narrow screen
  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload();
  await page.getByRole("tab", { name: "История" }).click();
  const narrow = page.getByRole("region", { name: "История решений" });
  await expect(narrow.locator(".decision-event").filter({ hasText: adr })).toBeVisible();
  await narrow.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SHOTS}/03-mobile-decision-history.png`, animations: "disabled" });
});
