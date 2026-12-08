import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/*
 * The unified editor for an EXISTING document (docs/UNIFIED_DOCUMENT_EDITOR.md) end to end on the integration_mock
 * stack (@gitlab: the loopback GitLab TEST DOUBLE, a backend in INTEGRATION_PROFILE=integration_mock): «Редактировать» →
 * the form of «Новый документ» filled from the file → «Сохранить черновик» (a change draft linked to the base revision,
 * resumable after a reload) → «Отправить на ревью» → MR → merge in the double → sync. Only the edited lines change:
 * typed relations, an unknown key and a comment in the YAML stay byte for byte. Passing against the double is NOT
 * evidence about a real GitLab.
 */
const GITLAB = "http://127.0.0.1:8929";
const HEADERS = { "X-SKH-Client": "e2e" };
const HIDDEN = '# служебное поле команды: форма его не трогает\nrelations:\n  depends_on: [SEM-ARCH-001]\nx_team_custom: {keep: "as is"}\n';

function uniqueId(prefix: string): string {
  return `${prefix}-${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 90 + 10)}`;
}

/** A proposal through the API: ready → MR → merge in the double → refresh (the setup). */
async function mergeThroughApi(page: Page, request: APIRequestContext, draftId: string): Promise<void> {
  const ready = await page.request.post(`/api/drafts/${draftId}/mark-ready`, { headers: HEADERS });
  expect(ready.ok(), await ready.text()).toBeTruthy();
  const submitted = await page.request.post(`/api/drafts/${draftId}/submit`, { headers: HEADERS });
  expect(submitted.ok(), await submitted.text()).toBeTruthy();
  const iid = (await submitted.json()).merge_request.iid as number;
  expect((await request.post(`${GITLAB}/__mock__/merge-requests/${iid}/merge`)).ok()).toBeTruthy();
  expect((await (await page.request.post(`/api/drafts/${draftId}/refresh-status`, { headers: HEADERS })).json()).status).toBe("merged");
}

async function documentOf(page: Page, id: string): Promise<{ revision: string; raw: string; title: string }> {
  return (await (await page.request.get(`/api/documents/${id}`, { headers: HEADERS })).json()) as {
    revision: string;
    raw: string;
    title: string;
  };
}

test("@gitlab unified editor: «Редактировать» → form → draft (resumable) → review → MR → merge; hidden YAML kept", async ({
  page,
  request,
}) => {
  await request.post(`${GITLAB}/__mock__/reset`);
  const id = uniqueId("SEM-UED");
  const title = `Витрина клиентов ${id}`;

  // setup: an approved document whose YAML holds what the form does not show (relations, an unknown key, a comment)
  const templates = await (await page.request.get("/api/authoring/templates", { headers: HEADERS })).json();
  const skeleton = templates.find((t: { id: string }) => t.id === "architecture").skeleton as string;
  const created = await page.request.post("/api/authoring/drafts", {
    headers: HEADERS,
    data: {
      template_id: "architecture",
      metadata: { id, title, owner: "semantic-team", status: "approved", importance: "t3" },
      body: `# ${title}\n\nСинтетический документ для проверки единого редактора.\n\n${skeleton}`,
      reason: "E2E: документ для единого редактора",
    },
  });
  expect(created.status()).toBe(201);
  await mergeThroughApi(page, request, (await created.json()).id as string);
  const first = await documentOf(page, id);
  const closing = first.raw.indexOf("\n---", 4) + 1;
  const withHidden = first.raw.slice(0, closing) + HIDDEN + first.raw.slice(closing);
  const hidden = await page.request.post("/api/drafts", {
    headers: HEADERS,
    data: { document_id: id, base_revision: first.revision, proposed_content: withHidden, reason: "E2E: служебные поля" },
  });
  expect(hidden.status(), await hidden.text()).toBe(201);
  await mergeThroughApi(page, request, (await hidden.json()).id as string);
  const before = await documentOf(page, id);
  expect(before.raw).toContain(HIDDEN);

  // the document window: «Редактировать» opens the same form as «Новый документ», filled from the file
  await page.goto(`/documents/${id}`);
  await page.getByRole("link", { name: "Редактировать" }).click();
  await expect(page).toHaveURL(new RegExp(`/documents/${id}/edit$`));
  await expect(page.getByRole("heading", { name: "Редактирование документа" })).toBeVisible();
  const titleBox = page.getByRole("textbox", { name: /^Название/ });
  await expect(titleBox).toHaveValue(title);
  await expect(page.getByRole("textbox", { name: /^ID документа/ })).toHaveValue(id);
  await expect(page.getByRole("textbox", { name: /^ID документа/ })).toHaveAttribute("readonly", "");

  const newTitle = `${title} (уточнено)`;
  await titleBox.fill(newTitle);
  const body = page.getByRole("textbox", { name: /Markdown/ });
  await body.fill(`${await body.inputValue()}\nСтрока из единого редактора.\n`);
  await page.getByRole("textbox", { name: /^Причина изменения/ }).fill("E2E: единый редактор");
  await page.getByRole("button", { name: "Сохранить черновик" }).click();
  await expect(page).toHaveURL(new RegExp(`/documents/${id}/edit\\?draft=[0-9a-f]{32}$`));
  const draftId = new URL(page.url()).searchParams.get("draft") ?? "";

  // the draft lives on the server: a reload resumes it in the same form
  await page.reload();
  await expect(page.getByRole("textbox", { name: /^Название/ })).toHaveValue(newTitle);
  await expect(page.getByRole("textbox", { name: /^Причина изменения/ })).toHaveValue("E2E: единый редактор");

  // only the edited lines change: the title line and the new body line; the hidden YAML stays byte for byte
  const stored = (await (await page.request.get(`/api/drafts/${draftId}`, { headers: HEADERS })).json()) as {
    operation: string;
    base_revision: string;
    proposed_content: string;
    diff: { lines: { kind: string; text: string }[] };
  };
  expect([stored.operation, stored.base_revision]).toEqual(["update", before.revision]);
  expect(stored.proposed_content).toContain(HIDDEN);
  const changed = stored.diff.lines
    .filter((l) => (l.kind === "add" || l.kind === "remove") && l.text.trim() !== "")
    .map((l) => l.text);
  // the title line, the body heading that repeated the title (the form keeps them together) and the new line
  expect(changed).toEqual([
    `title: ${title}`,
    `title: ${newTitle}`,
    `# ${title}`,
    `# ${newTitle}`,
    "Строка из единого редактора.",
  ]);

  // review → MR in the double → merge → the knowledge base has the change and still the hidden YAML
  await page.getByRole("button", { name: "Отправить на ревью" }).click();
  await expect(page).toHaveURL(new RegExp(`/proposals/${draftId}$`));
  await expect(page.getByRole("table", { name: "Изменения построчно" })).toContainText("Строка из единого редактора.");
  await page.getByRole("button", { name: "Отправить в GitLab" }).click();
  await expect(page.getByRole("heading", { name: "Merge Request в GitLab" })).toBeVisible();
  const state = await (await request.get(`${GITLAB}/__mock__/state`)).json();
  const iid = state.merge_requests.at(-1).iid as number;
  expect((await request.post(`${GITLAB}/__mock__/merge-requests/${iid}/merge`)).ok()).toBeTruthy();
  await page.getByRole("button", { name: "Проверить статус в GitLab" }).click();
  await expect(page.getByText("GitLab подтвердил merge.")).toBeVisible();

  const after = await documentOf(page, id);
  expect(after.title).toBe(newTitle);
  expect(after.raw).toContain(HIDDEN);
  expect(after.revision).not.toBe(before.revision);
  await page.goto(`/documents/${id}`);
  await expect(page.getByText("Строка из единого редактора.")).toBeVisible();
});
