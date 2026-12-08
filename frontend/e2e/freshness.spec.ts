import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { shotsDir } from "./shots";

/*
 * M12-G1 «Актуальность» (docs/DOCUMENT_FRESHNESS.md) end to end on the integration_mock stack (@gitlab: the loopback
 * GitLab TEST DOUBLE, a backend in INTEGRATION_PROFILE=integration_mock): a T1 document reviewed 120 days ago is
 * «Требует проверки» in the catalog, its «Сведения» explain the deadline, a revision race on «Подтвердить
 * актуальность» is a 409 that writes nothing, and the confirmation is an ordinary change proposal of ONLY
 * `reviewed_at` that reaches the knowledge base through MR → merge (double) → sync. Screenshots of the new UI are
 * taken in this run (synthetic data only) into reports/m12/g1-freshness/screenshots/. Passing against the double is
 * NOT evidence about a real GitLab.
 */
const GITLAB = "http://127.0.0.1:8929";
const HEADERS = { "X-SKH-Client": "e2e" };
const SHOTS = shotsDir("../reports/m12/g1-freshness/screenshots");

/** A UTC calendar day relative to today (the day the server evaluates on). */
const isoDay = (offsetDays: number) => new Date(Date.now() + offsetDays * 86_400_000).toISOString().slice(0, 10);

function uniqueId(prefix: string): string {
  return `${prefix}-${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 90 + 10)}`;
}

async function lastMergeRequest(request: APIRequestContext): Promise<number> {
  const state = (await (await request.get(`${GITLAB}/__mock__/state`)).json()) as { merge_requests: { iid: number }[] };
  const iid = state.merge_requests[state.merge_requests.length - 1]?.iid;
  expect(iid).toBeTruthy();
  return iid as number;
}

/** A change proposal through the API: ready → MR → merge in the double → refresh (the setup and «another person»). */
async function mergeThroughApi(page: Page, request: APIRequestContext, draftId: string): Promise<void> {
  const ready = await page.request.post(`/api/drafts/${draftId}/mark-ready`, { headers: HEADERS });
  const detail = ready.ok() ? "" : JSON.stringify((await (await page.request.get(`/api/drafts/${draftId}`, { headers: HEADERS })).json()).validation ?? {});
  expect(ready.ok(), `${await ready.text()} ${detail}`).toBeTruthy();
  const submitted = await page.request.post(`/api/drafts/${draftId}/submit`, { headers: HEADERS });
  expect(submitted.ok()).toBeTruthy();
  const iid = (await submitted.json()).merge_request.iid as number;
  expect((await request.post(`${GITLAB}/__mock__/merge-requests/${iid}/merge`)).ok()).toBeTruthy();
  expect((await (await page.request.post(`/api/drafts/${draftId}/refresh-status`, { headers: HEADERS })).json()).status).toBe("merged");
}

async function editThroughApi(page: Page, request: APIRequestContext, id: string, edit: (raw: string) => string, reason: string) {
  const doc = await (await page.request.get(`/api/documents/${id}`, { headers: HEADERS })).json();
  const created = await page.request.post("/api/drafts", {
    headers: HEADERS,
    data: { document_id: id, base_revision: doc.revision, proposed_content: edit(doc.raw as string), reason },
  });
  expect(created.status()).toBe(201);
  await mergeThroughApi(page, request, (await created.json()).id as string);
}

test("@gitlab freshness: T1 overdue → «Требует проверки» → «Актуальность» → 409 race → confirm → MR → merge → sync → current", async ({ page, request }) => {
  await request.post(`${GITLAB}/__mock__/reset`);
  const id = uniqueId("SEM-FRS");
  const title = `Архитектура витрины ${id}`;
  const oldReview = isoDay(-120); // T1: every 90 days — overdue for 30 days
  const today = isoDay(0);

  // setup: an approved T1 document, then its review date 120 days ago (two ordinary merged changes)
  const templates = await (await page.request.get("/api/authoring/templates", { headers: HEADERS })).json();
  const skeleton = templates.find((t: { id: string }) => t.id === "architecture").skeleton as string;
  const draft = await page.request.post("/api/authoring/drafts", {
    headers: HEADERS,
    data: {
      template_id: "architecture",
      metadata: { id, title, owner: "semantic-team", status: "approved", importance: "t1" },
      body: `# ${title}\n\nСинтетический документ для проверки актуальности.\n\n${skeleton}`,
      reason: "E2E: документ T1 для проверки актуальности",
    },
  });
  expect(draft.status()).toBe(201);
  await mergeThroughApi(page, request, (await draft.json()).id as string);
  await editThroughApi(page, request, id, (raw) => raw.replace(/\nreviewed_at:[^\n]*\n/, `\nreviewed_at: ${oldReview}\n`), "E2E: дата проверки 120 дней назад");
  const overdue = await (await page.request.get(`/api/documents/${id}`, { headers: HEADERS })).json();
  expect(overdue.reviewed_at).toBe(oldReview);
  expect(overdue.freshness).toMatchObject({ state: "overdue_for_review", reasons: ["review_deadline_passed"], needs_review: true, interval_days: 90 });

  // the catalog: «Требует проверки», sorted by «Следующая проверка» — the overdue deadline is shown and flagged
  await page.goto("/documents?view=table&flag=needs_review&sort=next_review");
  await expect(page.getByRole("columnheader", { name: /Следующая проверка/ })).toHaveAttribute("aria-sort", "ascending");
  const row = page.getByRole("row", { name: new RegExp(title) });
  await expect(row).toBeVisible();
  await expect(row.locator(".docs-table__review--warn").last()).toBeVisible();
  await page.locator(".docs-table-view").screenshot({ path: `${SHOTS}/01-catalog-needs-review.png`, animations: "disabled" });
  await page.getByRole("button", { name: /^Состояние:/ }).click();
  const reasons = page.getByRole("group", { name: "Почему нужна проверка" });
  await expect(reasons.getByRole("menuitemcheckbox", { name: /Давно не проверялся/ })).toBeVisible();
  await page.getByRole("menu", { name: "Состояние" }).screenshot({ path: `${SHOTS}/02-catalog-reasons-menu.png`, animations: "disabled" });
  await page.keyboard.press("Escape");

  // the document: «Актуальность» in «Сведения» — the human review, the deadline by the level, the status unchanged
  await page.goto(`/documents/${id}`);
  await page.getByRole("button", { name: "Все сведения" }).click();
  const block = page.getByRole("region", { name: "Плановая проверка" });
  await expect(block).toContainText("Срок проверки истёк");
  await expect(block).toContainText("T1: каждые 90 дней");
  await expect(block).toContainText("Статус утверждения не меняется автоматически.");
  await expect(block).toContainText("Это не означает, что он автоматически стал неутверждённым.");
  await block.evaluate((element) => element.scrollIntoView({ block: "start" }));
  await block.screenshot({ path: `${SHOTS}/03-document-freshness.png`, animations: "disabled" });

  // the race: the dialog is open on revision A, another person's change is merged (revision B) — 409, nothing written
  await page.getByRole("button", { name: "Ещё" }).click();
  await page.getByRole("menuitem", { name: /Предложить подтверждение проверки/ }).click();
  const dialog = page.getByRole("dialog", { name: "Подтвердить проверку" });
  await expect(dialog.getByLabel(/Дата проверки/)).toHaveValue(today);
  await dialog.getByRole("textbox", { name: /Что вы проверили/ }).fill("Перечитал документ целиком, расхождений нет");
  const preview = dialog.getByRole("region", { name: "Изменение метаданных" });
  await expect(preview).toContainText("Причина:Перечитал документ целиком, расхождений нет");
  await dialog.screenshot({ path: `${SHOTS}/04-confirm-dialog.png`, animations: "disabled" });
  await editThroughApi(page, request, id, (raw) => `${raw.trimEnd()}\n\nУточнение другого автора.\n`, "E2E: параллельное изменение");
  const draftsBefore = (await (await page.request.get(`/api/drafts?document_id=${id}`, { headers: HEADERS })).json()).total as number;
  await dialog.getByRole("button", { name: "Создать предложение изменения" }).click();
  await expect(dialog.getByText("Конфликт версий: документ изменился")).toBeVisible();
  await expect(dialog.getByText(/Ничего не записано/)).toBeVisible();
  expect((await (await page.request.get(`/api/drafts?document_id=${id}`, { headers: HEADERS })).json()).total).toBe(draftsBefore);
  await dialog.screenshot({ path: `${SHOTS}/05-confirm-conflict.png`, animations: "disabled" });
  await dialog.getByRole("button", { name: "Обновить документ" }).click();
  await expect(dialog.getByText("Конфликт версий: документ изменился")).toHaveCount(0);

  // the confirmation on the new revision: an ordinary change proposal of ONLY reviewed_at
  const before = await (await page.request.get(`/api/documents/${id}`, { headers: HEADERS })).json();
  await dialog.getByRole("button", { name: "Создать предложение изменения" }).click();
  await expect(page).toHaveURL(/\/proposals\/[0-9a-f]{32}$/);
  const proposalId = page.url().split("/").pop() ?? "";
  const change = await (await page.request.get(`/api/drafts/${proposalId}`, { headers: HEADERS })).json();
  expect(change.operation).toBe("update");
  expect(change.base_revision).toBe(before.revision);
  expect(
    change.diff.lines.filter((l: { kind: string }) => l.kind === "add" || l.kind === "remove").map((l: { kind: string; text: string }) => `${l.kind}:${l.text}`),
  ).toEqual([`remove:reviewed_at: ${oldReview}`, `add:reviewed_at: ${today}`]);
  expect(change.reason).toContain(`Подтверждение актуальности: проверено ${today} (было ${oldReview})`);
  // not knowledge before the human merge: the document keeps its old review date and its status
  const unchanged = await (await page.request.get(`/api/documents/${id}`, { headers: HEADERS })).json();
  expect([unchanged.reviewed_at, unchanged.status, unchanged.freshness.state]).toEqual([oldReview, "approved", "overdue_for_review"]);
  await page.getByRole("button", { name: "Отметить «Готово к ревью»" }).click();
  await expect(page.getByText(/отмечено «Готово к ревью»/)).toBeVisible();
  await page.getByRole("button", { name: "Отправить в GitLab" }).click();
  await expect(page.getByRole("link", { name: "Открыть Merge Request в GitLab" })).toBeVisible();
  expect((await request.post(`${GITLAB}/__mock__/merge-requests/${await lastMergeRequest(request)}/merge`)).ok()).toBeTruthy();
  await page.getByRole("button", { name: "Проверить статус в GitLab" }).click();
  await expect(page.getByText("GitLab подтвердил merge.")).toBeVisible();
  await expect(page.getByText(/Синхронизировано с базой знаний/)).toBeVisible();

  // after merge + sync: current, out of «Требует проверки», same status and level
  const after = await (await page.request.get(`/api/documents/${id}`, { headers: HEADERS })).json();
  expect([after.reviewed_at, after.status, after.importance, after.freshness.state, after.freshness.needs_review]).toEqual([today, "approved", "t1", "current", false]);
  await page.goto("/documents?view=table&flag=needs_review");
  await expect(page.locator(".docs-table-view")).toBeVisible();
  await expect(page.getByRole("row", { name: new RegExp(title) })).toHaveCount(0);

  // the narrow screen: «Актуальность» in the details sheet and the reasons in the filter sheet
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/documents/${id}`);
  await page.getByRole("button", { name: "Все сведения" }).click();
  const narrowBlock = page.getByRole("region", { name: "Плановая проверка" });
  await expect(narrowBlock).toContainText("Проверка в срок");
  await narrowBlock.evaluate((element) => element.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: `${SHOTS}/06-mobile-document-freshness.png`, animations: "disabled" });
  await page.goto("/documents?view=table&reason=overdue,never");
  await page.getByRole("button", { name: /^Фильтры/ }).click();
  const group = page.getByRole("group", { name: /почему нужна проверка/i });
  await expect(group).toBeVisible();
  await group.evaluate((element) => element.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: `${SHOTS}/07-mobile-filter-sheet.png`, animations: "disabled" });
});
