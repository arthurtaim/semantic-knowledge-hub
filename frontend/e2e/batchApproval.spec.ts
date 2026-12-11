import { expect, test, type APIRequestContext } from "@playwright/test";
import { shotsDir } from "./shots";

/*
 * Batch Knowledge Approval & GitLab Publication (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b): the ONE UI scenario of the
 * task — four interlinked SYNTHETIC documents, «Готовая документация», bulk importance with an exclusion (the excluded
 * file gets its level later, on its draft in the batch), the batch check, ONE approval, ONE MR in the isolated GitLab TEST DOUBLE (:8929), the merge there (the reviewer's step) and the
 * sync. No model calls. Passing against the double is not evidence about a real GitLab.
 */
const MOCK = "http://127.0.0.1:8929";
const HEADERS = { "X-SKH-Client": "e2e" };
const SHOTS = shotsDir("../docs/images");
// the sticky page toolbar would be painted over a panel taller than the viewport
const SHOT = { animations: "disabled" as const, style: ".page-toolbar { position: static !important; }" };

function doc(id: string, title: string, extra: string, body: string): string {
  return `---\nid: ${id}\ntitle: ${title}\ntype: guide\nstatus: draft\nowner: demo-team\n${extra}synthetic: true\n---\n# ${title}\n\n${body}\n`;
}

const FILES = {
  "flow.md": doc(
    "DEMO-E2EBAT-001",
    "Пакет E2E — поток загрузки",
    "tags: [batch-e2e, flow]\nrelations:\n  depends_on: [DEMO-E2EBAT-002]\nrelated_ids: [DEMO-E2EBAT-003]\n",
    "Синтетический поток загрузки; источник описан в [[DEMO-E2EBAT-002]].",
  ),
  "source.md": doc("DEMO-E2EBAT-002", "Пакет E2E — источник", "tags: [batch-e2e]\nrelated_ids: [DEMO-E2EBAT-001]\n", "Синтетический источник."),
  "glossary.md": doc("DEMO-E2EBAT-003", "Пакет E2E — словарь", "tags: [batch-e2e]\nimportance: t1\n", "Синтетический словарь пакета."),
  "notes.md": doc("DEMO-E2EBAT-004", "Пакет E2E — заметки", "tags: [batch-e2e, notes]\n", "Синтетические заметки сопровождения."),
};

async function mockState(request: APIRequestContext): Promise<{ branches: Record<string, string>; merge_requests: unknown[]; commits: number }> {
  const response = await request.get(`${MOCK}/__mock__/state`);
  expect(response.ok()).toBeTruthy();
  return (await response.json()) as { branches: Record<string, string>; merge_requests: unknown[]; commits: number };
}

test.beforeEach(async ({ request }) => {
  expect((await request.post(`${MOCK}/__mock__/reset`, { data: {} })).ok()).toBeTruthy();
});

test("@gitlab BATCH-01 import → bulk importance → one approval → ONE MR → merge → sync", async ({ page, request }) => {
  test.setTimeout(120_000);
  await page.goto("/documents/onboarding");
  await page.getByRole("checkbox", { name: /Готовая документация/ }).check();
  await page.setInputFiles(
    "#onb-files",
    Object.entries(FILES).map(([name, text]) => ({ name, mimeType: "text/markdown", buffer: Buffer.from(text) })),
  );
  await expect(page).toHaveURL(/batch=[0-9a-f]{32}/, { timeout: 30_000 });
  await expect(page.locator(".onb-table tbody tr")).toHaveCount(4);
  await expect(page.getByRole("checkbox", { name: /Готовая документация/ })).toBeChecked();

  // bulk importance: T2 for the files without a level, notes.md excluded by the person; glossary.md keeps its T1
  const importance = page.getByRole("region", { name: "Важность T1–T4" });
  await importance.getByLabel("Уровень").selectOption("t2");
  await importance.getByRole("button", { name: "Предпросмотр" }).click();
  const preview = page.getByRole("region", { name: "Предпросмотр назначения важности" });
  await expect(preview).toContainText("Подходит: 3 файла");
  await preview.getByRole("checkbox", { name: "Включить «notes.md»" }).uncheck();
  await expect(preview).toContainText("исключено вами: 1");
  await importance.screenshot({ path: `${SHOTS}/batch-approval-importance.png`, ...SHOT });
  await preview.getByRole("button", { name: "Назначить T2: 2 файла" }).click();
  await expect(page.getByText("Важность T2 назначена: 2 файла.")).toBeVisible();
  await expect(importance).toContainText("без уровня: 1"); // notes.md: its level is chosen later, in the batch

  // ordinary drafts first (the individual flow is kept), then ONE batch for them
  await page.getByRole("button", { name: /^Выбрать готовые/ }).click();
  await page.getByRole("button", { name: /^Проверить выбор/ }).click();
  await expect(page.getByRole("region", { name: "План создания черновиков" })).toContainText("новых документов со статусом approved — 4");
  await page.getByRole("button", { name: "Создать черновики (4)" }).click();
  await page.getByRole("button", { name: "Собрать пакет на согласование (4)" }).click();

  const batch = page.getByRole("region", { name: /^Пакет на согласование/ });
  const summary = batch.getByRole("region", { name: "Сводка проверки пакета" });
  await expect(summary).toContainText("Документов: 4 (новых 4, изменений 0)", { timeout: 30_000 });
  await expect(summary).toContainText("Блокирующих ошибок: 1"); // notes.md: a new document needs a level

  // the drafts already exist: the level of the draft without one is chosen in the batch (no re-upload)
  const edit = batch.getByRole("region", { name: "Важность и готовность документов пакета" });
  await edit.getByLabel("Уровень").selectOption("t4");
  await edit.getByRole("button", { name: "Предпросмотр важности" }).click();
  const editPreview = batch.getByRole("region", { name: "Предпросмотр изменения документов пакета" });
  await expect(editPreview).toContainText("Будет назначено T4: 1");
  await edit.screenshot({ path: `${SHOTS}/batch-approval-members.png`, ...SHOT });
  await editPreview.getByRole("button", { name: "Назначить T4: 1 документ" }).click();
  await expect(batch.getByText("Важность T4 назначена: 1 документ.")).toBeVisible();
  await expect(summary).toContainText("Блокирующих ошибок: 0");
  await expect(summary).toContainText("T4: 1");
  await expect(summary).toContainText("T1: 1");
  await expect(summary).toContainText("T2: 2");
  await batch.screenshot({ path: `${SHOTS}/batch-approval-check.png`, ...SHOT });

  const before = await mockState(request);
  await batch.getByRole("button", { name: "Согласовать пакет (4)" }).click();
  await expect(batch.getByText("Пакет согласован: 4 документа одним решением.")).toBeVisible();
  await batch.getByRole("button", { name: "Отправить в GitLab одним MR" }).click();
  await expect(batch.getByText(/Пакет отправлен в GitLab: один Merge Request/)).toBeVisible({ timeout: 30_000 });
  await expect(batch.getByRole("link", { name: /открыть в GitLab/ })).toHaveAttribute("href", `${MOCK}/skh-test/knowledge-base-MOCK/-/merge_requests/1`);
  const after = await mockState(request);
  expect(after.merge_requests).toHaveLength(1); // ONE MR for four documents
  expect(after.commits - before.commits).toBe(1); // ONE multi-file commit
  expect(Object.keys(after.branches).filter((b) => b.startsWith("kb/update/batch-"))).toHaveLength(1);
  await expect((await request.get("/api/documents/DEMO-E2EBAT-001", { headers: HEADERS })).status()).toBe(404); // an open MR is not knowledge
  await batch.screenshot({ path: `${SHOTS}/batch-approval-mr.png`, ...SHOT });

  // the reviewer merges in GitLab; the app learns it and syncs once
  expect((await request.post(`${MOCK}/__mock__/merge-requests/1/merge`, { data: {} })).ok()).toBeTruthy();
  await batch.getByRole("button", { name: "Обновить статус MR" }).click();
  await expect(batch.getByText(/Merge выполнен в GitLab, база синхронизирована/)).toBeVisible({ timeout: 30_000 });

  for (const id of ["DEMO-E2EBAT-001", "DEMO-E2EBAT-002", "DEMO-E2EBAT-003", "DEMO-E2EBAT-004"]) {
    const response = await request.get(`/api/documents/${id}`, { headers: HEADERS });
    expect(response.status(), id).toBe(200);
    expect(((await response.json()) as { status: string }).status, id).toBe("approved");
  }
  const neighbors = (await (await request.get("/api/graph/nodes/doc:DEMO-E2EBAT-001/neighbors", { headers: HEADERS })).json()) as {
    edges: { source: string; target: string; type: string }[];
  };
  expect(neighbors.edges).toContainEqual(expect.objectContaining({ source: "doc:DEMO-E2EBAT-001", type: "depends_on", target: "doc:DEMO-E2EBAT-002" }));
  await page.goto("/documents/DEMO-E2EBAT-001");
  await expect(page.getByRole("heading", { name: "Пакет E2E — поток загрузки" }).first()).toBeVisible();
});
