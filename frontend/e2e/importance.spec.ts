import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { shotsDir } from "./shots";

/*
 * Document importance tiers (docs/DOCUMENT_SCHEMA.md «importance») end to end on the integration_mock stack
 * (@gitlab: the loopback GitLab TEST DOUBLE, a backend in INTEGRATION_PROFILE=integration_mock): the level is a
 * person's choice saved with the draft, a NEW document goes to review only with one, it reaches the knowledge base
 * only through the MR → merge (double) → sync, and «Изменить важность» is an ordinary change proposal. The screenshots
 * of the new UI are taken in this run (synthetic data only) into reports/document-importance-tiers/screenshots/.
 * Passing against the double is NOT evidence about a real GitLab.
 */
const GITLAB = "http://127.0.0.1:8929";
const HEADERS = { "X-SKH-Client": "e2e" };
const SHOTS = shotsDir("../reports/document-importance-tiers/screenshots");

function uniqueId(prefix: string): string {
  return `${prefix}-${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 90 + 10)}`;
}

async function lastMergeRequest(request: APIRequestContext): Promise<number> {
  const state = (await (await request.get(`${GITLAB}/__mock__/state`)).json()) as { merge_requests: { iid: number }[] };
  const iid = state.merge_requests[state.merge_requests.length - 1]?.iid;
  expect(iid).toBeTruthy();
  return iid as number;
}

/** «Отправить в GitLab» → merge in the double → «Проверить статус в GitLab» → merged and synced. */
async function submitMergeAndSync(page: Page, request: APIRequestContext): Promise<void> {
  await page.getByRole("button", { name: "Отправить в GitLab" }).click();
  await expect(page.getByRole("link", { name: "Открыть Merge Request в GitLab" })).toBeVisible();
  const iid = await lastMergeRequest(request);
  expect((await request.post(`${GITLAB}/__mock__/merge-requests/${iid}/merge`)).ok()).toBeTruthy();
  await page.getByRole("button", { name: "Проверить статус в GitLab" }).click();
  await expect(page.getByText("GitLab подтвердил merge.")).toBeVisible();
  await expect(page.getByText(/Синхронизировано с базой знаний/)).toBeVisible();
}

test("@gitlab importance: new document → T2 → save → reopen → review → GitLab MR → merge → sync → T2 in the catalog", async ({ page, request }) => {
  await request.post(`${GITLAB}/__mock__/reset`);
  const id = uniqueId("SEM-IMP");
  const title = `Контракт витрины ${id}`;

  // the editor: a NEW document starts without a level
  await page.goto("/documents/new");
  await page.getByRole("radio", { name: "Вручную" }).check({ force: true });
  await page.getByRole("radio", { name: /Архитектура/ }).check({ force: true });
  await page.getByRole("button", { name: "Открыть редактор" }).click();
  await page.getByLabel(/^Название/).fill(title);
  await page.getByText("Дополнительно", { exact: true }).click();
  await page.getByLabel(/Задать ID вручную/).check();
  await page.getByLabel(/^ID документа/).fill(id);
  await page.getByLabel(/^Владелец/).fill("semantic-team");
  await page.getByLabel(/^Причина \/ цель документа/).fill("E2E: уровень важности нового документа");
  const level = page.getByLabel("Уровень важности");
  await expect(level).toHaveValue("");

  // «Отправить на ревью» without a level: the editor asks for one and sends nothing
  await page.getByRole("button", { name: "Сохранить черновик" }).click();
  await expect(page).toHaveURL(/draft=[0-9a-f]{32}/);
  await page.getByRole("button", { name: "Отправить на ревью" }).click();
  await expect(page.getByText(/Выберите уровень важности: без него новый документ нельзя отправить на ревью/)).toBeVisible();
  await expect(level).toBeFocused();
  await expect(page).toHaveURL(/\/documents\/new\?draft=/);

  // choose T2 with its explanation, save
  await level.selectOption("t2");
  await expect(page.getByText("T2 — Значимый: Существенная спецификация, контракт или решение.")).toBeVisible();
  await page.getByText("Что означают уровни").click();
  await expect(page.getByText("Основополагающий документ: ключевые определения, принципы, архитектура.")).toBeVisible();
  await page.getByRole("button", { name: "Сохранить черновик" }).click();
  await expect(page.getByText(/Черновик сохранён в/)).toBeVisible();
  // the field with its explanations, in the middle of the window (clear of the sticky toolbar)
  const field = page.locator(".field", { has: page.getByLabel("Уровень важности") });
  await field.evaluate((element) => element.scrollIntoView({ block: "center" }));
  await field.screenshot({ path: `${SHOTS}/01-editor-importance-field.png`, animations: "disabled" });

  // reopen: the level is restored from the stored draft
  await page.reload();
  await expect(page.getByLabel("Уровень важности")).toHaveValue("t2");
  const draftId = new URL(page.url()).searchParams.get("draft") ?? "";
  const stored = await (await page.request.get(`/api/drafts/${draftId}`, { headers: HEADERS })).json();
  expect(stored.proposed_content).toContain("\nimportance: t2\n");
  expect(stored.importance_required).toBe(false);

  // review → GitLab MR → merge in the double → sync
  await page.getByRole("button", { name: "Отправить на ревью" }).click();
  await expect(page).toHaveURL(new RegExp(`/proposals/${draftId}$`));
  await expect(page.locator(".inline-meta")).toContainText("T2 · Значимый");
  expect((await page.request.get(`/api/documents/${id}`, { headers: HEADERS })).status()).toBe(404); // not knowledge yet
  await submitMergeAndSync(page, request);

  // the document card: the level next to the main facts, apart from the status
  await page.goto(`/documents/${id}`);
  const props = page.locator(".doc-props");
  await expect(props).toContainText("Важность");
  await expect(props.getByText("T2 · Значимый")).toHaveAttribute("title", /Существенная спецификация/);
  await page.locator(".doc-head").screenshot({ path: `${SHOTS}/02-document-card.png`, animations: "disabled" });

  // the catalog: the level in the table, the filter (T2 + «Не определён») and «По важности»
  await page.goto("/documents?view=table&importance=t2,none&sort=importance");
  const row = page.getByRole("row", { name: new RegExp(title) });
  await expect(row).toContainText("T2 · Значимый");
  await expect(page.getByRole("button", { name: /^Важность: T2 — Значимый, Не определён/ })).toBeVisible();
  await expect(page.getByRole("columnheader", { name: /^Важность/ })).toHaveAttribute("aria-sort", "ascending");
  const firstTitle = page.locator(".docs-table__title").first();
  await expect(firstTitle).toHaveText(title); // T2 first, then the documents without a level
  await page.locator(".docs-table-view").screenshot({ path: `${SHOTS}/03-catalog-filter-and-sort.png`, animations: "disabled" });
});

test("@gitlab importance: change T2 → T1 through «Изменить важность» → MR → merge → sync → T1 shown", async ({ page, request }) => {
  await request.post(`${GITLAB}/__mock__/reset`);
  const id = uniqueId("SEM-IMP");
  const title = `Глоссарий слоя ${id}`;

  // setup through the API: a new document with T2, merged through the double (the UI path is the test above)
  const templates = await (await page.request.get("/api/authoring/templates", { headers: HEADERS })).json();
  const skeleton = templates.find((t: { id: string }) => t.id === "architecture").skeleton as string;
  const draft = await page.request.post("/api/authoring/drafts", {
    headers: HEADERS,
    data: {
      template_id: "architecture",
      metadata: { id, title, owner: "semantic-team", status: "approved", importance: "t2" },
      body: `# ${title}\n\nСинтетический документ для проверки уровня важности.\n\n${skeleton}`,
      reason: "E2E: документ с уровнем T2",
    },
  });
  expect(draft.status()).toBe(201);
  const draftId = (await draft.json()).id as string;
  expect((await page.request.post(`/api/drafts/${draftId}/mark-ready`, { headers: HEADERS })).ok()).toBeTruthy();
  const submitted = await page.request.post(`/api/drafts/${draftId}/submit`, { headers: HEADERS });
  expect(submitted.ok()).toBeTruthy();
  expect((await request.post(`${GITLAB}/__mock__/merge-requests/${(await submitted.json()).merge_request.iid}/merge`)).ok()).toBeTruthy();
  expect((await (await page.request.post(`/api/drafts/${draftId}/refresh-status`, { headers: HEADERS })).json()).status).toBe("merged");

  // «Изменить важность»: current level → T1 → reason → preview → a change proposal
  await page.goto(`/documents/${id}`);
  await expect(page.locator(".doc-props").getByText("T2 · Значимый")).toBeVisible();
  const before = await (await page.request.get(`/api/documents/${id}`, { headers: HEADERS })).json();
  await page.getByRole("button", { name: "Ещё" }).click();
  await page.getByRole("menuitem", { name: /Изменить важность/ }).click();
  const dialog = page.getByRole("dialog", { name: "Изменить важность" });
  await expect(dialog.locator(".importance-dialog__current")).toContainText("T2 — Значимый");
  await dialog.getByLabel("Новый уровень").selectOption("t1");
  await dialog.getByRole("textbox", { name: /^Причина/ }).fill("Глоссарий стал опорным для команды");
  const preview = dialog.getByRole("region", { name: "Изменение метаданных" });
  await expect(preview).toContainText("Было:T2 — Значимый");
  await expect(preview).toContainText("Стало:T1 — Опорный");
  await expect(preview).toContainText("Причина:Глоссарий стал опорным для команды");
  await dialog.screenshot({ path: `${SHOTS}/04-change-dialog-preview.png`, animations: "disabled" });
  await dialog.getByRole("button", { name: "Создать предложение изменения" }).click();

  // an ordinary change proposal: only the importance line changes; the document is unchanged until the merge
  await expect(page).toHaveURL(/\/proposals\/[0-9a-f]{32}$/);
  const proposalId = page.url().split("/").pop() ?? "";
  const change = await (await page.request.get(`/api/drafts/${proposalId}`, { headers: HEADERS })).json();
  expect(change.operation).toBe("update");
  expect(change.base_revision).toBe(before.revision);
  expect(
    change.diff.lines.filter((l: { kind: string }) => l.kind === "add" || l.kind === "remove").map((l: { kind: string; text: string }) => `${l.kind}:${l.text}`),
  ).toEqual(["remove:importance: t2", "add:importance: t1"]);
  expect(change.reason).toContain("Важность: T2 — Значимый → T1 — Опорный");
  expect((await (await page.request.get(`/api/documents/${id}`, { headers: HEADERS })).json()).importance).toBe("t2");
  await page.getByRole("button", { name: "Отметить «Готово к ревью»" }).click();
  await expect(page.getByText(/отмечено «Готово к ревью»/)).toBeVisible();
  await submitMergeAndSync(page, request);

  // after the merge and the sync: T1 on the card and in the catalog
  await page.goto(`/documents/${id}`);
  await expect(page.locator(".doc-props").getByText("T1 · Опорный")).toBeVisible();
  await page.goto("/documents?view=table&importance=t1");
  await expect(page.getByRole("row", { name: new RegExp(title) })).toContainText("T1 · Опорный");

  // the narrow screen: phone cards with the level, the filter sheet with «Важность» and «По важности»
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/documents?view=table&importance=t1,none&sort=importance");
  const card = page.locator(".docs-card", { hasText: title });
  await expect(card).toContainText("T1");
  await expect(page.locator(".docs-card").first()).toContainText(title); // T1 first, then «Не определён»
  await page.screenshot({ path: `${SHOTS}/05-narrow-catalog-cards.png`, animations: "disabled" });
  await page.getByRole("button", { name: /^Фильтры/ }).click();
  const group = page.getByRole("group", { name: "Важность" });
  await expect(group).toBeVisible();
  await expect(page.getByRole("button", { name: "По важности: T1 → T4" })).toBeVisible();
  await group.evaluate((element) => element.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: `${SHOTS}/06-narrow-filter-sheet.png`, animations: "disabled" });
});
