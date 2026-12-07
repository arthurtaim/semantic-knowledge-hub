import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { shotsDir } from "./shots";

/*
 * M12-G2 «Влияние изменений» (docs/DOCUMENT_IMPACT.md) end to end on the integration_mock stack (@gitlab: the loopback
 * GitLab TEST DOUBLE). Pack scenario B on synthetic documents made in this run: an integration says «ежедневно», an
 * architecture links to it with a WikiLink and «ежедневное обновление», a dataset lists it in related_ids, a task is
 * linked to it. A change proposal «ежедневно → еженедельно» → «Посмотреть влияние»: the architecture may require a
 * review (with the quote), the dataset is only related, the task is listed; nothing is written (no draft, no MR); a
 * moved document gives no stale preview. Screenshots: reports/m12/g2-impact/screenshots/. Passing against the double
 * is NOT evidence about a real GitLab.
 */
const GITLAB = "http://127.0.0.1:8929";
const HEADERS = { "X-SKH-Client": "e2e" };
const SHOTS = shotsDir("../reports/m12/g2-impact/screenshots");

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
  const detail = ready.ok() ? "" : JSON.stringify((await (await page.request.get(`/api/drafts/${draftId}`, { headers: HEADERS })).json()).validation ?? {});
  expect(ready.ok(), `${await ready.text()} ${detail}`).toBeTruthy();
  const submitted = await call<{ merge_request: { iid: number } }>(page.request, "POST", `/api/drafts/${draftId}/submit`);
  expect((await request.post(`${GITLAB}/__mock__/merge-requests/${submitted.merge_request.iid}/merge`)).ok()).toBeTruthy();
  expect((await call<{ status: string }>(page.request, "POST", `/api/drafts/${draftId}/refresh-status`)).status).toBe("merged");
}

async function createApproved(page: Page, request: APIRequestContext, metadata: Record<string, unknown>, body: string, skeleton: string) {
  const draft = await call<{ id: string }>(page.request, "POST", "/api/authoring/drafts", {
    template_id: "architecture",
    metadata: { owner: "semantic-team", status: "approved", ...metadata },
    body: `${body}\n\n${skeleton}`,
    reason: "E2E: синтетический документ для предпросмотра влияния",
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

const weekly = (raw: string) => raw.replace("Модуль A ежедневно передаёт", "Модуль A еженедельно передаёт");

test("@gitlab impact: «ежедневно → еженедельно» → «Посмотреть влияние» → quote, related, task → read-only → stale 409", async ({ page, request }) => {
  await request.post(`${GITLAB}/__mock__/reset`);
  const integration = uniqueId("SEM-IMI");
  const architecture = uniqueId("SEM-IMA");
  const dataset = uniqueId("SEM-IMD");
  const templates = await call<{ id: string; skeleton: string }[]>(page.request, "GET", "/api/authoring/templates");
  const skeleton = templates.find((t) => t.id === "architecture")?.skeleton ?? "";

  // setup: three approved synthetic documents (ordinary merged changes) and a task linked to the integration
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
  await createApproved(
    page,
    request,
    { id: dataset, title: `Набор DATASET-DEMO ${dataset}`, importance: "t2", related_ids: [integration] },
    "# Набор DATASET-DEMO\n\nАтрибуты набора: process_id, loaded_at.",
    skeleton,
  );
  const key = `IMP${Date.now().toString(36).toUpperCase().slice(-5)}`.slice(0, 10);
  await call(page.request, "POST", "/api/projects", { key, title: `E2E ${key} (синтетический)` });
  const task = await call<{ key: string }>(page.request, "POST", `/api/projects/${key}/tasks`, { title: "Сверить периодичность передачи" });
  await call(page.request, "POST", `/api/tasks/${task.key}/links`, { document_id: integration, relation: "implements" });

  // the change proposal, then the preview — on request only
  const draftId = await proposeChange(page, integration, weekly);
  const mrsBefore = await mergeRequestCount(request);
  const draftsBefore = (await call<{ total: number }>(page.request, "GET", "/api/drafts")).total;
  await page.goto(`/proposals/${draftId}`);
  const section = page.getByRole("region", { name: "Влияние изменений" });
  await expect(section).toBeVisible();
  await section.getByRole("button", { name: "Посмотреть влияние" }).click();
  await expect(section.getByText("Изменение может затронуть: 2 видимых документа, 0 сущностей и 1 задачу")).toBeVisible();
  await expect(section.getByText("Возможно затронутые документы — проверьте контекст и источники.")).toBeVisible();
  const changed = section.getByRole("region", { name: "Связи изменены" });
  await expect(changed.getByText("Текст — раздел «Общее описание»")).toBeVisible();
  const attention = section.getByRole("region", { name: "Связано, требует внимания" });
  const arch = attention.locator(".impact-item").filter({ hasText: architecture });
  await expect(arch.getByText("Может потребовать проверки")).toBeVisible();
  await expect(arch.getByText(/ежедневное обновление метаданных/)).toBeVisible();
  await expect(arch.getByText(/раздел «Принцип актуализации»/)).toBeVisible();
  await expect(arch.getByRole("link", { name: new RegExp(architecture) })).toHaveAttribute("href", `/documents/${architecture}`);
  const data = attention.locator(".impact-item").filter({ hasText: dataset });
  await expect(data.getByText("Связано", { exact: true })).toBeVisible();
  await expect(data.getByText(/related_ids/).first()).toBeAttached();
  await expect(section.getByRole("region", { name: "Задачи" }).getByRole("link", { name: new RegExp(task.key) })).toBeVisible();
  await section.scrollIntoViewIfNeeded();
  await section.screenshot({ path: `${SHOTS}/01-proposal-impact.png`, animations: "disabled" });
  await arch.getByText(/^Доказательства/).click();
  await expect(arch.getByText(/WikiLink в тексте, строка/)).toBeVisible();
  await arch.screenshot({ path: `${SHOTS}/02-impact-evidence.png`, animations: "disabled" });

  // read-only: no draft, no MR, the document unchanged
  expect(await mergeRequestCount(request)).toBe(mrsBefore);
  expect((await call<{ total: number }>(page.request, "GET", "/api/drafts")).total).toBe(draftsBefore);
  const still = await call<{ raw: string }>(page.request, "GET", `/api/documents/${integration}`);
  expect(still.raw).toContain("Модуль A ежедневно передаёт");

  // another person's change of the integration is merged: the open proposal gets no stale preview
  await mergeThroughApi(page, request, await proposeChange(page, integration, (raw) => `${raw.trimEnd()}\n\nУточнение другого автора.\n`));
  await section.getByRole("button", { name: "Обновить" }).click();
  await expect(section.getByText(/Документ изменился после создания предложения/)).toBeVisible();
  await expect(section.getByText(/Изменение может затронуть/)).toHaveCount(0);
  await section.screenshot({ path: `${SHOTS}/03-impact-stale.png`, animations: "disabled" });

  // the narrow screen: a fresh proposal on the current revision
  const fresh = await proposeChange(page, integration, weekly);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/proposals/${fresh}`);
  const narrow = page.getByRole("region", { name: "Влияние изменений" });
  await narrow.getByRole("button", { name: "Посмотреть влияние" }).click();
  await expect(narrow.getByText(/Изменение может затронуть: 2 видимых документа/)).toBeVisible();
  await narrow.locator(".impact-item").first().scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SHOTS}/04-mobile-impact.png`, animations: "disabled" });
});
