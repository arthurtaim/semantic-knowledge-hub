import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/*
 * «Актуальность» — the analyst's assessment (docs/DOCUMENT_ACTUALITY.md) end to end on the integration_mock stack
 * (@gitlab: the loopback GitLab TEST DOUBLE, a backend in INTEGRATION_PROFILE=integration_mock). The assessment is
 * saved straight from the document window — no proposal, no MR, the revision and the status stay — a comment is
 * required for «Неактуален», another person's newer assessment is a 409 that overwrites nothing, the catalog filters
 * by it, and a new revision (MR → merge in the double → sync) keeps it, marked as given to an earlier revision.
 * Passing against the double is NOT evidence about a real GitLab.
 */
const GITLAB = "http://127.0.0.1:8929";
const HEADERS = { "X-SKH-Client": "e2e" };

function uniqueId(prefix: string): string {
  return `${prefix}-${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 90 + 10)}`;
}

/** A change proposal through the API: ready → MR → merge in the double → refresh (the setup and «another person»). */
async function mergeThroughApi(page: Page, request: APIRequestContext, draftId: string): Promise<void> {
  const ready = await page.request.post(`/api/drafts/${draftId}/mark-ready`, { headers: HEADERS });
  expect(ready.ok(), await ready.text()).toBeTruthy();
  const submitted = await page.request.post(`/api/drafts/${draftId}/submit`, { headers: HEADERS });
  expect(submitted.ok()).toBeTruthy();
  const iid = (await submitted.json()).merge_request.iid as number;
  expect((await request.post(`${GITLAB}/__mock__/merge-requests/${iid}/merge`)).ok()).toBeTruthy();
  expect((await (await page.request.post(`/api/drafts/${draftId}/refresh-status`, { headers: HEADERS })).json()).status).toBe("merged");
}

async function documentOf(page: Page, id: string) {
  return (await (await page.request.get(`/api/documents/${id}`, { headers: HEADERS })).json()) as {
    revision: string;
    status: string;
    raw: string;
    actuality: { status: string; version: number; previous_revision: boolean; comment: string | null };
  };
}

async function draftsOf(page: Page, id: string): Promise<number> {
  return (await (await page.request.get(`/api/drafts?document_id=${id}`, { headers: HEADERS })).json()).total as number;
}

test("@gitlab actuality: assess in the document window without an MR → comment required → conflict → filter → new revision keeps it", async ({ page, request }) => {
  await request.post(`${GITLAB}/__mock__/reset`);
  const id = uniqueId("SEM-ACT");
  const title = `Витрина клиентов ${id}`;

  // setup: an approved document merged through the double
  const templates = await (await page.request.get("/api/authoring/templates", { headers: HEADERS })).json();
  const skeleton = templates.find((t: { id: string }) => t.id === "architecture").skeleton as string;
  const created = await page.request.post("/api/authoring/drafts", {
    headers: HEADERS,
    data: {
      template_id: "architecture",
      metadata: { id, title, owner: "semantic-team", status: "approved", importance: "t3" },
      body: `# ${title}\n\nСинтетический документ для проверки оценки актуальности.\n\n${skeleton}`,
      reason: "E2E: документ для оценки актуальности",
    },
  });
  expect(created.status()).toBe(201);
  await mergeThroughApi(page, request, (await created.json()).id as string);
  const before = await documentOf(page, id);
  expect(before.actuality).toMatchObject({ status: "unreviewed", version: 0, previous_revision: false });
  const draftsBefore = await draftsOf(page, id);

  // the document window: «Не оценён» under the title, the dialog from it
  await page.goto(`/documents/${id}`);
  await page.getByRole("button", { name: /^Актуальность: Не оценён/ }).click();
  const dialog = page.getByRole("dialog", { name: "Актуальность документа" });
  await expect(dialog).toContainText("без предложения изменения и ревью в GitLab");

  // «Требует уточнения» without a comment: the dialog explains and sends nothing
  await dialog.getByRole("radio", { name: /^Требует уточнения/ }).check();
  await dialog.getByRole("button", { name: "Сохранить оценку" }).click();
  await expect(dialog.getByText(/Для статуса «Требует уточнения» нужен комментарий/)).toBeVisible();
  expect((await documentOf(page, id)).actuality.version).toBe(0);

  // another person assesses meanwhile: saving this dialog is a conflict that overwrites nothing
  const other = await page.request.put(`/api/documents/${id}/actuality`, {
    headers: HEADERS,
    data: { status: "current", comment: null, revision: before.revision, expected_version: 0 },
  });
  expect(other.ok(), await other.text()).toBeTruthy();
  await dialog.getByRole("textbox", { name: "Комментарий аналитика" }).fill("Раздел 2 описывает старую схему, уточнить у владельца.");
  await dialog.getByRole("button", { name: "Сохранить оценку" }).click();
  await expect(dialog.getByText("Оценку уже изменил другой пользователь")).toBeVisible();
  expect((await documentOf(page, id)).actuality).toMatchObject({ status: "current", version: 1 });
  await dialog.getByRole("button", { name: "Показать новую оценку" }).click();
  // the newer assessment is shown; the analyst's own choice and comment stay in the form
  await expect(dialog.locator(".actuality-form__current")).toContainText("Актуален");
  await expect(dialog.getByRole("radio", { name: /^Требует уточнения/ })).toBeChecked();
  await expect(dialog.getByRole("textbox", { name: "Комментарий аналитика" })).toHaveValue(
    "Раздел 2 описывает старую схему, уточнить у владельца.",
  );

  // «Неактуален» with a comment: saved at once, shown under the title
  const comment = "Витрина переехала в новый слой, документ описывает прежнюю схему.";
  await dialog.getByRole("radio", { name: /^Неактуален/ }).check();
  await dialog.getByRole("textbox", { name: "Комментарий аналитика" }).fill(comment);
  await dialog.getByRole("button", { name: "Сохранить оценку" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Актуальность: Неактуален/ })).toBeVisible();
  await expect(page.getByText(comment).first()).toBeVisible(); // the notice under the header

  // nothing went through GitLab: the same revision and status, no proposal for the document
  const after = await documentOf(page, id);
  expect([after.revision, after.status]).toEqual([before.revision, "approved"]);
  expect(after.actuality).toMatchObject({ status: "outdated", comment, version: 2, previous_revision: false });
  expect(await draftsOf(page, id)).toBe(draftsBefore);

  // the catalog: the «Актуальность» filter in the address and the mark in the row
  await page.goto("/documents?view=table&actuality=outdated");
  const row = page.getByRole("row", { name: new RegExp(title) });
  await expect(row).toContainText("Неактуален");
  await page.goto("/documents?view=table&actuality=current");
  await expect(page.getByRole("row", { name: new RegExp(title) })).toHaveCount(0);

  // a new revision (another change merged through the double): the assessment stays, marked as given earlier
  const edit = await page.request.post("/api/drafts", {
    headers: HEADERS,
    data: {
      document_id: id,
      base_revision: after.revision,
      proposed_content: `${after.raw.trimEnd()}\n\nУточнение другого автора.\n`,
      reason: "E2E: новая ревизия после оценки",
    },
  });
  expect(edit.status()).toBe(201);
  await mergeThroughApi(page, request, (await edit.json()).id as string);
  const next = await documentOf(page, id);
  expect(next.revision).not.toBe(before.revision);
  expect(next.actuality).toMatchObject({ status: "outdated", comment, previous_revision: true });

  await page.goto(`/documents/${id}`);
  await expect(page.getByText(/Оценка дана более ранней ревизии документа/).first()).toBeVisible();
  await page.getByRole("tab", { name: "История" }).click();
  const history = page.getByRole("region", { name: "История актуальности" });
  await expect(history).toContainText("Неактуален");
  await expect(history).toContainText("Актуален");
  await expect(history).toContainText(comment);
});
