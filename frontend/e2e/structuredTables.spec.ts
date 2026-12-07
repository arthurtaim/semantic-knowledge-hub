import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { shotsDir } from "./shots";

/*
 * M12-G4 structured tables (docs/ADR_M12_STRUCTURED_TABLES.md) end to end.
 * - @gitlab: the integration_mock stack (e2e/gitlab-stack.sh sets STRUCTURED_TABLES_ENABLED=true) with the loopback
 *   GitLab TEST DOUBLE (:8929) and the Confluence Data Center REST TEST DOUBLE (:8931): a GFM table is converted only
 *   on an explicit choice, cells are merged, the block survives save → reload → reopen → unmerge / undo / redo →
 *   review → MR → merge (double) → sync, renders with rowspan / colspan, is found by its cell text and is published
 *   to Confluence (double) with the same spans; an invalid block is a descriptive error that blocks the review.
 * - untagged (desktop, the offline demo stack with the flag at its default OFF): nothing changes — the block is code,
 *   the GFM editor offers no merge.
 * Synthetic data only. Passing against the doubles is NOT evidence about a real GitLab or Confluence.
 */
const GITLAB = "http://127.0.0.1:8929";
const CONFLUENCE = "http://127.0.0.1:8931";
const HEADERS = { "X-SKH-Client": "e2e" };
const SHOTS = shotsDir("../reports/m12/g4-tables/screenshots");

const GFM = [
  "| Сводка | выгрузки |",
  "| --- | --- |",
  "| Синтетический модуль | Частота: ежедневно |",
  "| Резервный модуль | Ключ: `demo_key` |",
  "",
].join("\n");

// The canonical block of GFM after «Преобразовать» and both merges (docs/ADR_M12_STRUCTURED_TABLES.md §5).
const MERGED_BLOCK = [
  "```skh-table",
  '{"schema":"skh-table/1","rows":3,"columns":2,"cells":[',
  '{"id":"m1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Сводка выгрузки","merged_from":[' +
    '{"id":"r0c0","r":0,"c":0,"rowspan":1,"colspan":1,"header":true,"text":"Сводка"},' +
    '{"id":"r0c1","r":0,"c":1,"rowspan":1,"colspan":1,"header":true,"text":"выгрузки"}]},',
  '{"id":"m2","r":1,"c":0,"rowspan":2,"colspan":1,"text":"Синтетический модуль Резервный модуль","merged_from":[' +
    '{"id":"r1c0","r":1,"c":0,"rowspan":1,"colspan":1,"text":"Синтетический модуль"},' +
    '{"id":"r2c0","r":2,"c":0,"rowspan":1,"colspan":1,"text":"Резервный модуль"}]},',
  '{"id":"r1c1","r":1,"c":1,"rowspan":1,"colspan":1,"text":"Частота: ежедневно"},',
  '{"id":"r2c1","r":2,"c":1,"rowspan":1,"colspan":1,"text":"Ключ: `demo_key`"}',
  "]}",
  "```",
].join("\n");

function uniqueId(prefix: string): string {
  return `${prefix}-${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 90 + 10)}`;
}

async function setSelection(field: Locator, start: number, end = start): Promise<void> {
  await field.evaluate(
    (el: HTMLTextAreaElement, [s, e]) => {
      el.focus();
      el.setSelectionRange(s, e);
    },
    [start, end] as const,
  );
}

const toolbarTable = (page: Page) =>
  page.getByRole("group", { name: "Форматирование Markdown" }).getByRole("button", { name: "Таблица" });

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

/** The editor of a NEW document (manual, «Архитектура»), with the fields a review needs. */
async function newDocument(page: Page, id: string, title: string): Promise<Locator> {
  await page.goto("/documents/new");
  await page.getByRole("radio", { name: "Вручную" }).check({ force: true });
  await page.getByRole("radio", { name: /Архитектура/ }).check({ force: true });
  await page.getByRole("button", { name: "Открыть редактор" }).click();
  await page.getByLabel(/^Название/).fill(title);
  await page.getByText("Дополнительно", { exact: true }).click();
  await page.getByLabel(/Задать ID вручную/).check();
  await page.getByLabel(/^ID документа/).fill(id);
  await page.getByLabel(/^Владелец/).fill("semantic-team");
  await page.getByLabel(/^Причина \/ цель документа/).fill("E2E: таблица с объединёнными ячейками");
  await page.getByLabel("Уровень важности").selectOption("t3");
  return page.getByLabel(/^Текст в формате Markdown/);
}

async function structuredTablesOn(page: Page): Promise<boolean> {
  const session = await (await page.request.get("/api/session", { headers: HEADERS })).json();
  return session.features?.structured_tables === true;
}

test("@gitlab M12-G4 GFM → convert → merge → save → reopen → unmerge/undo → review → MR → merge → sync → table, search, Confluence", async ({ page, request }) => {
  await request.post(`${GITLAB}/__mock__/reset`);
  await request.post(`${CONFLUENCE}/__mock__/reset`);
  expect(await structuredTablesOn(page), "e2e/gitlab-stack.sh must set STRUCTURED_TABLES_ENABLED=true").toBe(true);
  const id = uniqueId("SEM-TBL");
  const title = `Сводка выгрузки ${id}`;

  const body = await newDocument(page, id, title);
  const start = (await body.inputValue()).trimEnd();
  await body.fill(`${start}\n\n${GFM}`);
  const withGfm = await body.inputValue();

  // M12-G4-01: the GFM editor opens the GFM table as before; converting is an explicit choice with «было / станет»
  await setSelection(body, withGfm.indexOf("Синтетический модуль"));
  await toolbarTable(page).click();
  const gfmDialog = page.getByRole("dialog", { name: "Редактирование таблицы" });
  await expect(gfmDialog).toBeVisible();
  await gfmDialog.getByRole("button", { name: "Преобразовать в таблицу с объединением…" }).click();
  const dialog = page.getByRole("dialog", { name: "Преобразование таблицы" });
  await expect(dialog.getByText("Было: таблица Markdown")).toBeVisible();
  await expect(dialog.getByText("Станет: блок skh-table")).toBeVisible();
  await dialog.screenshot({ path: `${SHOTS}/01-convert-dialog.png`, animations: "disabled" });
  await dialog.getByRole("button", { name: "Преобразовать", exact: true }).click();

  // M12-G4-05: merge the header row and two body cells; the text of every merged cell is kept
  const cell = (name: RegExp) => dialog.getByRole("gridcell", { name });
  await cell(/^Строка 1, столбец 1, заголовок: Сводка$/).click();
  await cell(/^Строка 1, столбец 2, заголовок: выгрузки$/).click({ modifiers: ["Shift"] });
  await dialog.getByRole("button", { name: "Объединить", exact: true }).click();
  await expect(cell(/^Строка 1, столбец 1, заголовок, объединена 1 × 2: Сводка выгрузки$/)).toBeVisible();
  await cell(/^Строка 2, столбец 1: Синтетический модуль$/).click();
  await cell(/^Строка 3, столбец 1: Резервный модуль$/).click({ modifiers: ["Shift"] });
  await expect(dialog.getByRole("button", { name: "Объединить", exact: true })).toBeEnabled();
  await dialog.getByRole("button", { name: "Объединить", exact: true }).click();
  await expect(cell(/^Строка 2, столбец 1, объединена 2 × 1: Синтетический модуль Резервный модуль$/)).toBeVisible();
  await dialog.screenshot({ path: `${SHOTS}/02-editor-merged.png`, animations: "disabled" });
  await dialog.getByRole("button", { name: "Обновить таблицу" }).click();
  await expect(dialog).toHaveCount(0);

  const written = await body.inputValue();
  expect(written).toBe(`${start}\n\n${MERGED_BLOCK}\n`); // only the table changed, into the canonical block
  const preview = page.locator(".authoring__prose");
  await expect(preview.locator('th[colspan="2"]')).toHaveText("Сводка выгрузки");
  await expect(preview.locator('td[rowspan="2"]')).toHaveText("Синтетический модуль Резервный модуль");
  await expect(preview).not.toContainText("merged_from");

  // save → reload → the same text; reopen the block: unmerge restores, undo / redo, «Отмена» changes nothing
  await page.getByRole("button", { name: "Сохранить черновик" }).click();
  await expect(page).toHaveURL(/draft=[0-9a-f]{32}/);
  await expect(page.getByText(/Черновик сохранён в/)).toBeVisible();
  await page.reload();
  await expect(body).toHaveValue(written);
  await setSelection(body, written.indexOf("Частота: ежедневно"));
  await toolbarTable(page).click();
  const reopened = page.getByRole("dialog", { name: "Таблица с объединением ячеек" });
  await expect(reopened).toBeVisible();
  const again = (name: RegExp) => reopened.getByRole("gridcell", { name });
  await expect(reopened.getByRole("gridcell")).toHaveCount(4);
  await again(/^Строка 2, столбец 1, объединена 2 × 1: /).click();
  await reopened.getByRole("button", { name: "Разъединить", exact: true }).click();
  await expect(again(/^Строка 2, столбец 1: Синтетический модуль$/)).toBeVisible();
  await expect(again(/^Строка 3, столбец 1: Резервный модуль$/)).toBeVisible();
  await reopened.getByRole("button", { name: "Отменить" }).click(); // M12-G4-06
  await expect(again(/^Строка 2, столбец 1, объединена 2 × 1: Синтетический модуль Резервный модуль$/)).toBeVisible();
  await reopened.getByRole("button", { name: "Повторить" }).click();
  await expect(again(/^Строка 3, столбец 1: Резервный модуль$/)).toBeVisible();
  await reopened.getByRole("button", { name: "Отмена", exact: true }).click();
  await expect(reopened).toHaveCount(0);
  await expect(body).toHaveValue(written);

  // review → GitLab MR → merge (double) → sync: the reviewed text reaches the knowledge base byte for byte
  await page.getByRole("button", { name: "Отправить на ревью" }).click();
  await expect(page).toHaveURL(/\/proposals\/[0-9a-f]{32}$/);
  expect((await page.request.get(`/api/documents/${id}`, { headers: HEADERS })).status()).toBe(404); // not knowledge yet
  await submitMergeAndSync(page, request);
  const doc = await (await page.request.get(`/api/documents/${id}`, { headers: HEADERS })).json();
  expect(doc.raw).toContain(`\n${MERGED_BLOCK}\n`); // M12-G4-07

  // the document page: spans from the validated integers; the JSON is never shown
  await page.goto(`/documents/${id}`);
  const prose = page.locator(".doc-text .prose");
  await expect(prose.locator('th[colspan="2"]')).toHaveText("Сводка выгрузки");
  await expect(prose.locator('td[rowspan="2"]')).toHaveText("Синтетический модуль Резервный модуль");
  await expect(prose.locator("td code")).toHaveText("demo_key");
  await expect(prose).not.toContainText('"schema"');
  await prose.locator("table").first().scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SHOTS}/03-document-table.png`, animations: "disabled" });

  // M12-G4-08: found by the cell text, never by the JSON keys
  const hits = async (q: string) =>
    ((await (await page.request.get(`/api/search?q=${encodeURIComponent(q)}`, { headers: HEADERS })).json()).items as { id: string }[]).map((h) => h.id);
  expect(await hits("Резервный модуль")).toContain(id);
  expect(await hits("merged_from")).not.toContain(id);

  // the narrow screen: the same spans
  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload();
  await expect(prose.locator('td[rowspan="2"]')).toHaveText("Синтетический модуль Резервный модуль");
  await prose.locator("table").first().scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SHOTS}/06-mobile-document-table.png`, animations: "disabled" });
});

test("@gitlab M12-G4 an approved document publishes its merged cells to Confluence (double) with the same spans", async ({ page, request }) => {
  await request.post(`${GITLAB}/__mock__/reset`);
  await request.post(`${CONFLUENCE}/__mock__/reset`);
  expect(await structuredTablesOn(page), "e2e/gitlab-stack.sh must set STRUCTURED_TABLES_ENABLED=true").toBe(true);
  const id = uniqueId("SEM-TBLP");
  const title = `Публикация таблицы ${Date.now().toString(36)}`;

  // setup through the API (the UI path is the test above): an approved document with the block, merged in the double
  const templates = await (await page.request.get("/api/authoring/templates", { headers: HEADERS })).json();
  const skeleton = templates.find((t: { id: string }) => t.id === "architecture").skeleton as string;
  const draft = await page.request.post("/api/authoring/drafts", {
    headers: HEADERS,
    data: {
      template_id: "architecture",
      metadata: { id, title, owner: "semantic-team", status: "approved", importance: "t3" },
      body: `# ${title}\n\nСинтетический документ с таблицей.\n\n${skeleton}\n\n${MERGED_BLOCK}\n`,
      reason: "E2E: публикация таблицы с объединёнными ячейками",
    },
  });
  expect(draft.status()).toBe(201);
  const draftId = (await draft.json()).id as string;
  expect((await page.request.post(`/api/drafts/${draftId}/mark-ready`, { headers: HEADERS })).ok()).toBeTruthy();
  const submitted = await page.request.post(`/api/drafts/${draftId}/submit`, { headers: HEADERS });
  expect(submitted.ok()).toBeTruthy();
  expect((await request.post(`${GITLAB}/__mock__/merge-requests/${(await submitted.json()).merge_request.iid}/merge`)).ok()).toBeTruthy();
  expect((await (await page.request.post(`/api/drafts/${draftId}/refresh-status`, { headers: HEADERS })).json()).status).toBe("merged");

  // M12-G4-10: the dry-run shows the same spans; publishing writes them to the double
  await page.goto(`/documents/${id}`);
  await page.getByRole("tab", { name: "История" }).click();
  const block = page.locator("#publication");
  await expect(block.getByRole("heading", { name: "Публикация в Confluence" })).toBeVisible();
  await block.getByRole("link", { name: "Открыть предпросмотр" }).click();
  await expect(page).toHaveURL(/\/publications\/[0-9a-f]{32}$/);
  const content = page.getByRole("table", { name: "Содержимое новой страницы" });
  await expect(content).toContainText('<th colspan="2">Сводка выгрузки</th>');
  await expect(content).toContainText('<td rowspan="2">Синтетический модуль Резервный модуль</td>');
  await page.screenshot({ path: `${SHOTS}/05-confluence-preview.png`, animations: "disabled" });
  await page.getByRole("button", { name: "Опубликовать в Confluence" }).click();
  await expect(page.getByText("Опубликовано в Confluence").first()).toBeVisible();
  const state = (await (await request.get(`${CONFLUENCE}/__mock__/state`)).json()) as { pages: { title: string; storage: string }[] };
  const published = state.pages.filter((p) => p.title === title);
  expect(published).toHaveLength(1);
  const storage = published[0]?.storage ?? "";
  expect(storage).toContain('<th colspan="2">Сводка выгрузки</th>');
  expect(storage).toContain('<td rowspan="2">Синтетический модуль Резервный модуль</td>');
  expect(storage).toContain("<code>demo_key</code>");
  expect(storage).not.toContain("merged_from");
});

test("@gitlab M12-G4 an invalid block: a descriptive message, no table in the preview, the review answers 422", async ({ page }) => {
  expect(await structuredTablesOn(page), "e2e/gitlab-stack.sh must set STRUCTURED_TABLES_ENABLED=true").toBe(true);
  const id = uniqueId("SEM-TBLX");
  const body = await newDocument(page, id, `Неверная таблица ${id}`);
  const broken = MERGED_BLOCK.replace('"rowspan":2', '"rowspan":0');
  await body.fill(`${(await body.inputValue()).trimEnd()}\n\n${broken}\n`);

  // M12-G4-04: the message names the block, the cell and the bounds; the preview shows the code, not a table
  await expect(
    page.getByText("Таблица skh-table № 1: ячейка «m2»: rowspan — целое число от 1 до 20 (сейчас 0).").first(),
  ).toBeVisible();
  const preview = page.locator(".authoring__prose");
  await expect(preview.locator(".md-table-error")).toContainText("Таблица skh-table № 1 не показана");
  await expect(preview.locator("table")).toHaveCount(0);
  await preview.locator(".md-table-error").scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SHOTS}/04-invalid-block.png`, animations: "disabled" });

  // the editor does not open a block it cannot read without loss
  await setSelection(body, (await body.inputValue()).indexOf("Частота: ежедневно"));
  await toolbarTable(page).click();
  const refusal = page.getByRole("dialog", { name: "Таблицу нельзя открыть в редакторе" });
  await expect(refusal).toContainText("rowspan — целое число от 1 до 20");
  await refusal.getByRole("button", { name: "Закрыть", exact: true }).click();

  // M12-G4-03: the draft is stored as typed; «Готово к ревью» answers 422
  await page.getByRole("button", { name: "Сохранить черновик" }).click();
  await expect(page).toHaveURL(/draft=[0-9a-f]{32}/);
  const draftId = new URL(page.url()).searchParams.get("draft") ?? "";
  const stored = await (await page.request.get(`/api/drafts/${draftId}`, { headers: HEADERS })).json();
  expect(stored.proposed_content).toContain(broken);
  expect(stored.validation.some((i: { code: string }) => i.code === "structured_table_invalid")).toBe(true);
  const ready = await page.request.post(`/api/drafts/${draftId}/mark-ready`, { headers: HEADERS });
  expect(ready.status()).toBe(422);
});

test("M12-G4-12 with the flag off (the default) nothing changes: the block is code, the GFM editor offers no merge", async ({ page }) => {
  test.skip(await structuredTablesOn(page), "this stand enables STRUCTURED_TABLES_ENABLED");
  await page.goto("/documents/new");
  await page.getByLabel(/^Название/).fill("Флаг выключен");
  await page.getByRole("button", { name: "Начать писать" }).click();
  const body = page.getByLabel(/^Текст в формате Markdown/);
  await body.fill(`# Флаг выключен\n\n${GFM}\n${MERGED_BLOCK}\n`);
  const preview = page.locator(".authoring__prose");
  await expect(preview.locator("pre code.language-skh-table")).toContainText('"schema":"skh-table/1"');
  await expect(preview.locator("td[rowspan], th[colspan]")).toHaveCount(0);

  await setSelection(body, (await body.inputValue()).indexOf("Частота: ежедневно"));
  await toolbarTable(page).click();
  const gfm = page.getByRole("dialog", { name: "Редактирование таблицы" });
  await expect(gfm).toBeVisible();
  await expect(gfm.getByText(/Объединять ячейки нельзя/)).toBeVisible();
  await expect(gfm.getByRole("button", { name: /Преобразовать/ })).toHaveCount(0);
  await gfm.getByRole("button", { name: "Отмена", exact: true }).click();

  // the caret in the block: the GFM editor creates a NEW table — it never reads the JSON as a table
  await setSelection(body, (await body.inputValue()).indexOf('"schema"'));
  await toolbarTable(page).click();
  await expect(page.getByRole("dialog", { name: "Новая таблица" })).toBeVisible();
  await page.getByRole("dialog", { name: "Новая таблица" }).getByRole("button", { name: "Отмена", exact: true }).click();
});
