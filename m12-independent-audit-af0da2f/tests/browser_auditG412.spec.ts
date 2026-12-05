import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/*
 * INDEPENDENT AUDIT (M12) — G4-12 with STRUCTURED_TABLES_ENABLED=false, in a DISPOSABLE checkout whose copy of
 * e2e/gitlab-stack.sh exports `false` instead of `true` (the only change to test infrastructure; the application code
 * is the unmodified tip af0da2f). Loopback GitLab TEST DOUBLE only; synthetic documents AUD-G412-*.
 */
const GITLAB = "http://127.0.0.1:8929";
const HEADERS = { "X-SKH-Client": "e2e" };
const SHOTS = "/Users/arturtaim/skh-m12-independent-audit/2026-12-04-af0da2f/evidence/browser";

const BLOCK = [
  "```skh-table",
  '{"schema":"skh-table/1","rows":2,"columns":2,"cells":[',
  '{"id":"m1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Сводка аудита","merged_from":[' +
    '{"id":"r0c0","r":0,"c":0,"rowspan":1,"colspan":1,"header":true,"text":"Сводка"},' +
    '{"id":"r0c1","r":0,"c":1,"rowspan":1,"colspan":1,"header":true,"text":"аудита"}]},',
  '{"id":"r1c0","r":1,"c":0,"rowspan":1,"colspan":1,"text":"Ячейка А"},',
  '{"id":"r1c1","r":1,"c":1,"rowspan":1,"colspan":1,"text":"Ячейка Б"}',
  "]}",
  "```",
].join("\n");

const GFM = [
  "| Поле | Значение |",
  "| :--- | ---: |",
  "| Ссылка | [[SEM-ARCH-001]] |",
  "| Код | `aud_key` |",
].join("\n");

const DOC_A = [
  "---",
  "id: AUD-G412-A",
  "title: Аудит G4-12 документ А",
  "type: process",
  "status: approved",
  "owner: aud-team",
  "tags: [demo]",
  "reviewed_at: 2026-11-02",
  "synthetic: true",
  "x_audit_unknown_key: 'сохранить как есть'  # комментарий YAML",
  "---",
  "",
  "# Документ А",
  "",
  "Абзац для правки.",
  "",
  GFM,
  "",
  BLOCK,
  "",
  "Последний абзац со ссылкой [[SEM-ARCH-001|архитектура]].",
  "",
].join("\n");

function hostileDoc(id: string, block: string): string {
  return `---\nid: ${id}\ntitle: Аудит ${id}\ntype: process\nstatus: approved\nowner: aud-team\ntags: [demo]\nreviewed_at: 2026-11-02\nsynthetic: true\n---\n\n# ${id}\n\nТекст до блока.\n\n${block}\n\nТекст после блока.\n`;
}

const BAD_JSON = "```skh-table\n{\"schema\":\"skh-table/1\",\"rows\":2,\"columns\":2,\"cells\":[{\"id\":\"a\",\n```";
const BAD_SPAN =
  '```skh-table\n{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"m2","r":0,"c":0,"rowspan":0,"colspan":1,"text":"x"}]}\n```';
const DEEP = "```skh-table\n" + "[".repeat(3000) + "]".repeat(3000) + "\n```";
const XSS =
  '```skh-table\n{"schema":"skh-table/1","rows":1,"columns":2,"cells":[' +
  '{"id":"r0c0","r":0,"c":0,"rowspan":1,"colspan":1,"text":"<img src=x onerror=alert(1)>"},' +
  '{"id":"r0c1","r":0,"c":1,"rowspan":1,"colspan":1,"text":"[клик](javascript:alert(2))"}]}\n```';

async function commit(request: APIRequestContext, path: string, content: string): Promise<void> {
  const r = await request.post(`${GITLAB}/__mock__/commit`, { data: { branch: "main", path, content, message: `audit ${path}` } });
  expect(r.ok(), path).toBeTruthy();
}

function watch(page: Page): string[] {
  const problems: string[] = [];
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  page.on("dialog", async (d) => {
    problems.push(`dialog: ${d.message()}`);
    await d.dismiss();
  });
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(`console: ${m.text()}`);
  });
  return problems;
}

const toolbarTable = (page: Page) =>
  page.getByRole("group", { name: "Форматирование Markdown" }).getByRole("button", { name: "Таблица" });

async function caret(page: Page, field: ReturnType<Page["getByLabel"]>, at: number): Promise<void> {
  await field.evaluate((el: HTMLTextAreaElement, s: number) => {
    el.focus();
    el.setSelectionRange(s, s);
  }, at);
}

test("@gitlab AUD-G4-12a the server reports the flag OFF", async ({ page }) => {
  const session = await (await page.request.get("/api/session", { headers: HEADERS })).json();
  expect(session.features?.structured_tables).toBe(false);
});

test("@gitlab AUD-G4-12b flag OFF: block is code, GFM editor offers no merge, edit → MR → merge → sync keeps every other byte", async ({ page, request }) => {
  test.setTimeout(120_000);
  const problems = watch(page);
  await request.post(`${GITLAB}/__mock__/reset`);
  await commit(request, "docs/AUD-G412-A.md", DOC_A);

  // the document page: the block is a code block, no spans; the GFM table is a table with its WikiLink
  await page.goto("/documents/AUD-G412-A");
  const prose = page.locator(".doc-body, .prose, article").first();
  await expect(page.locator("pre code.language-skh-table")).toContainText('"schema":"skh-table/1"');
  await expect(page.locator("td[rowspan], th[colspan]")).toHaveCount(0);
  await expect(page.locator("table").first()).toContainText("Ссылка");
  await expect(page.locator('table a[href="/documents/SEM-ARCH-001"]').first()).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/g412b-01-document-flag-off.png`, fullPage: true });
  void prose;

  const before = await (await page.request.get("/api/documents/AUD-G412-A", { headers: HEADERS })).json();
  expect(before.raw).toBe(DOC_A);

  // the proposal editor: the GFM table dialog offers no merge / convert; the caret in the block → a NEW table
  await page.goto("/proposals/new?document=AUD-G412-A");
  const editor = page.getByLabel(/Текст документа/);
  await expect(editor).toBeVisible();
  const v0 = await editor.inputValue();
  expect(v0).toBe(DOC_A);
  const hasToolbar = (await toolbarTable(page).count()) > 0;
  test.info().annotations.push({ type: "proposal-editor-toolbar", description: String(hasToolbar) });
  if (hasToolbar) {
    await caret(page, editor, v0.indexOf("aud_key"));
    await toolbarTable(page).click();
    const gfm = page.getByRole("dialog", { name: "Редактирование таблицы" });
    await expect(gfm).toBeVisible();
    await expect(gfm.getByRole("button", { name: /Преобразовать/ })).toHaveCount(0);
    await expect(gfm.getByRole("button", { name: /^Объединить/ })).toHaveCount(0);
    await gfm.screenshot({ path: `${SHOTS}/g412b-02-gfm-dialog-flag-off.png` });
    await gfm.getByRole("button", { name: "Отмена", exact: true }).click();
    await caret(page, editor, v0.indexOf('"schema"'));
    await toolbarTable(page).click();
    await expect(page.getByRole("dialog", { name: "Таблица с объединением ячеек" })).toHaveCount(0);
    const anyDialog = page.getByRole("dialog");
    await expect(anyDialog).toHaveCount(1);
    test.info().annotations.push({ type: "caret-in-block-dialog", description: (await anyDialog.getAttribute("aria-label")) ?? (await anyDialog.innerText()).slice(0, 60) });
    await anyDialog.getByRole("button", { name: "Отмена", exact: true }).click();
    await expect(editor).toHaveValue(DOC_A); // cancelling dialogs changes nothing
  }

  // an ordinary edit of ONE paragraph → proposal → ready → GitLab MR → merge (double) → status → synced
  await editor.fill(v0.replace("Абзац для правки.", "Абзац после правки аудитора."));
  await page.getByLabel("Причина изменения", { exact: true }).fill("Аудит G4-12: правка абзаца при выключенном флаге");
  await page.getByRole("button", { name: "Создать предложение" }).click();
  await expect(page.getByRole("heading", { name: "Этапы предложения" })).toBeVisible();
  await page.getByRole("button", { name: "Отметить «Готово к ревью»" }).click();
  await expect(page.getByText(/отмечено «Готово к ревью»/)).toBeVisible();
  await page.getByRole("button", { name: "Отправить в GitLab" }).click();
  await expect(page.getByRole("link", { name: "Открыть Merge Request в GitLab" })).toBeVisible();
  const st = (await (await request.get(`${GITLAB}/__mock__/state`)).json()) as {
    merge_requests: { iid: number }[];
    protected_write_attempts: number;
  };
  expect(st.protected_write_attempts).toBe(0);
  const iid = st.merge_requests[st.merge_requests.length - 1].iid;
  // not knowledge before the human merge
  expect((await (await page.request.get("/api/documents/AUD-G412-A", { headers: HEADERS })).json()).raw).toBe(DOC_A);
  expect((await request.post(`${GITLAB}/__mock__/merge-requests/${iid}/merge`)).ok()).toBeTruthy();
  await page.getByRole("button", { name: "Проверить статус в GitLab" }).click();
  await expect(page.getByText("GitLab подтвердил merge.")).toBeVisible();

  const after = await (await page.request.get("/api/documents/AUD-G412-A", { headers: HEADERS })).json();
  expect(after.raw).toBe(DOC_A.replace("Абзац для правки.", "Абзац после правки аудитора."));
  await page.goto("/documents/AUD-G412-A");
  await expect(page.getByText("Абзац после правки аудитора.")).toBeVisible();
  await expect(page.locator("pre code.language-skh-table")).toContainText('"schema":"skh-table/1"');
  await expect(page.locator("td[rowspan], th[colspan]")).toHaveCount(0);
  // the WikiLink in the GFM table still produces a backlink on the target
  const links = await (await page.request.get("/api/documents/SEM-ARCH-001/links", { headers: HEADERS })).json();
  test.info().annotations.push({ type: "backlinks-SEM-ARCH-001", description: JSON.stringify(links).slice(0, 400) });
  expect(JSON.stringify(links)).toContain("AUD-G412-A");
  await page.screenshot({ path: `${SHOTS}/g412b-03-after-merge-sync.png`, fullPage: true });
  expect(problems, problems.join("\n")).toEqual([]);
});

test("@gitlab AUD-G4-12c flag OFF: malformed / deep / hostile blocks never break the catalog or other documents", async ({ page, request }) => {
  test.setTimeout(90_000);
  const problems = watch(page);
  await request.post(`${GITLAB}/__mock__/reset`);
  await commit(request, "docs/AUD-G412-BADJSON.md", hostileDoc("AUD-G412-BADJSON", BAD_JSON));
  await commit(request, "docs/AUD-G412-BADSPAN.md", hostileDoc("AUD-G412-BADSPAN", BAD_SPAN));
  await commit(request, "docs/AUD-G412-DEEP.md", hostileDoc("AUD-G412-DEEP", DEEP));
  await commit(request, "docs/AUD-G412-XSS.md", hostileDoc("AUD-G412-XSS", XSS));

  const list = await page.request.get("/api/documents?limit=500", { headers: HEADERS });
  expect(list.status()).toBe(200);
  const ids = JSON.stringify(await list.json());
  for (const id of ["AUD-G412-BADJSON", "AUD-G412-BADSPAN", "AUD-G412-DEEP", "AUD-G412-XSS", "SEM-ARCH-001"]) {
    expect(ids, id).toContain(id);
  }
  await page.goto("/documents");
  await expect(page.getByText(/Ошибка|Что-то пошло не так/)).toHaveCount(0);
  await page.screenshot({ path: `${SHOTS}/g412c-01-catalog.png`, fullPage: true });

  for (const id of ["AUD-G412-BADJSON", "AUD-G412-BADSPAN", "AUD-G412-DEEP", "AUD-G412-XSS"]) {
    await page.goto(`/documents/${id}`);
    await expect(page.getByText("Текст после блока.")).toBeVisible();
    await expect(page.locator("pre code.language-skh-table")).toHaveCount(1);
    await expect(page.locator("td[rowspan], th[colspan], table")).toHaveCount(0);
    await expect(page.locator("img[onerror], a[href^='javascript:']")).toHaveCount(0);
    await page.screenshot({ path: `${SHOTS}/g412c-02-${id}.png`, fullPage: true });
  }
  const search = await page.request.get(`/api/search?q=${encodeURIComponent("Текст после блока")}`, { headers: HEADERS });
  expect(search.status()).toBe(200);
  await page.goto("/documents/SEM-ARCH-001");
  await expect(page.locator("h1").first()).toBeVisible();
  expect(problems, problems.join("\n")).toEqual([]);
});
