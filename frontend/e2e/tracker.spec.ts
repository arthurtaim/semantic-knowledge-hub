import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/*
 * M11-A «Внешний трекер» in the browser against an offline stack with TRACKER_SYNC=fake (e2e/tracker-stack.sh):
 * only the synthetic «Тестовый трекер A/B» (FAKE_ONLY, in-process). Selected only with E2E_TRACKER=1 (project
 * «tracker»). Passing here is NOT evidence about any real tracker. Every test makes its own project.
 *
 * - an operator connects a project, approves the synthetic profile, previews the first synchronisation (nothing is
 *   pre-selected), confirms ONE task and sees it synchronised (status, task-card label);
 * - a mapping failure (a title over the tracker's limit) is visible as a typed conflict and resolved by «Повторить»
 *   after the title is fixed;
 * - a workflow block (a status the tracker's process cannot reach) is visible and dismissed;
 * - through the public (read-only) gateway the panel is not offered and the operator API answers 403.
 */

const HEADERS = { "X-SKH-Client": "e2e" };

async function call<T>(request: APIRequestContext, method: string, path: string, data?: unknown): Promise<T> {
  const response = await request.fetch(path, { method, headers: HEADERS, data });
  expect(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`).toBeTruthy();
  return (await response.json()) as T;
}

async function createProject(request: APIRequestContext, prefix: string): Promise<string> {
  const key = `${prefix}${Date.now().toString(36).toUpperCase().slice(-5)}${Math.floor(Math.random() * 10)}`.slice(0, 10);
  await call(request, "POST", "/api/projects", { key, title: `E2E ${key} (синтетический)` });
  return key;
}

type Task = { id: string; key: string };

async function createTask(request: APIRequestContext, key: string, body: Record<string, unknown>): Promise<Task> {
  return call<Task>(request, "POST", `/api/projects/${key}/tasks`, body);
}

/** The operator flow through the API (for scenarios that are about what happens AFTER the binding is active). */
async function bindViaApi(request: APIRequestContext, key: string, adapter: "fake_a" | "fake_b"): Promise<string> {
  const connection = await call<{ id: string }>(request, "POST", "/api/tracker/connections", { adapter_id: adapter });
  const found = await call<{ spaces: { id: string; unit_types: { id: string }[] }[] }>(
    request,
    "GET",
    `/api/tracker/connections/${connection.id}/discovery`,
  );
  const space = found.spaces[0];
  const binding = await call<{ id: string }>(request, "POST", "/api/tracker/bindings", {
    connection_id: connection.id,
    project_id: key,
    remote_space_id: space.id,
    create_unit_type_id: space.unit_types[0].id,
  });
  const profile = await call<{ id: string }>(request, "POST", `/api/tracker/bindings/${binding.id}/profiles`, {
    unit_type_id: space.unit_types[0].id,
    template: true,
  });
  await call(request, "POST", `/api/tracker/profiles/${profile.id}/approve`);
  const preview = await call<{ preview_id: string; fingerprint: string }>(
    request,
    "POST",
    `/api/tracker/bindings/${binding.id}/initial-sync/preview`,
    {},
  );
  await call(request, "POST", `/api/tracker/bindings/${binding.id}/initial-sync/apply`, {
    preview_id: preview.preview_id,
    fingerprint: preview.fingerprint,
  });
  return connection.id;
}

async function openPanel(page: Page, key: string): Promise<void> {
  await page.goto(`/projects/${key}`);
  await page.getByRole("button", { name: "Внешний трекер" }).click();
  const panel = page.locator("#tracker-panel");
  await expect(panel.getByText("FAKE_ONLY")).toBeVisible();
  await expect(panel.getByText(/не подключён/)).toBeVisible();
}

test.describe("«Внешний трекер» (FAKE_ONLY)", () => {
  test("connect, preview with nothing pre-selected, confirm one task, see it synchronised", async ({ page }) => {
    const key = await createProject(page.request, "TRA");
    const chosen = await createTask(page.request, key, { title: "Экспортировать в тестовый трекер" });
    const other = await createTask(page.request, key, { title: "Остаётся только в SKH" });
    await openPanel(page, key);
    const panel = page.locator("#tracker-panel");

    await panel.getByLabel("Тестовый трекер A").check();
    await panel.getByRole("button", { name: "Создать подключение" }).click();
    await panel.getByRole("button", { name: "Создать привязку" }).click();
    await panel.getByRole("button", { name: "Использовать синтетический профиль" }).click();
    await expect(panel.getByText("Ошибок нет.")).toBeVisible();
    await panel.getByRole("button", { name: "Одобрить профиль" }).click();
    await panel.getByRole("button", { name: "Предпросмотр первой синхронизации" }).click();

    const boxes = panel.getByRole("checkbox", { name: /^Выбрать:/ });
    await expect(boxes).toHaveCount(2);
    for (const box of await boxes.all()) await expect(box).not.toBeChecked(); // nothing is pre-selected
    await panel.getByRole("checkbox", { name: new RegExp(`^Выбрать: ${chosen.key}`) }).check();
    await panel.getByRole("button", { name: "Подтвердить первую синхронизацию" }).click();

    await expect(panel.getByText("работает")).toBeVisible();
    await panel.getByRole("button", { name: "Синхронизировать сейчас" }).click();
    await expect.poll(async () => (await call<unknown[]>(page.request, "GET", `/api/tasks/${chosen.id}/tracker`)).length).toBe(1);
    expect(await call<unknown[]>(page.request, "GET", `/api/tasks/${other.id}/tracker`)).toEqual([]); // not selected → not exported
    await expect(panel).not.toContainText("SberTrack");

    await page.goto(`/tasks/${chosen.key}`);
    await expect(page.getByText(/Тестовый трекер A: ALPHA-\d+/)).toBeVisible();
  });

  test("a mapping failure is a visible conflict and «Повторить» sends the fixed task", async ({ page }) => {
    const key = await createProject(page.request, "TRB");
    const connection = await bindViaApi(page.request, key, "fake_b");
    const task = await createTask(page.request, key, { title: "Я".repeat(111) }); // over the tracker's 110
    await call(page.request, "POST", `/api/tracker/connections/${connection}/sync`);
    await openPanel(page, key);
    const panel = page.locator("#tracker-panel");
    await expect(panel.getByText("Не проходит проверку")).toBeVisible();
    expect(await call<unknown[]>(page.request, "GET", `/api/tasks/${task.id}/tracker`)).toEqual([]); // nothing went out

    const current = await call<{ version: number }>(page.request, "GET", `/api/tasks/${task.id}`);
    await call(page.request, "PATCH", `/api/tasks/${task.id}`, { expected_version: current.version, title: "Короткое название" });
    await panel.getByRole("button", { name: "Повторить" }).click();
    await panel.getByRole("button", { name: "Синхронизировать сейчас" }).click();
    await expect(panel.getByText("Открытых конфликтов нет.")).toBeVisible();
    await expect.poll(async () => (await call<unknown[]>(page.request, "GET", `/api/tasks/${task.id}/tracker`)).length).toBe(1);
  });

  test("a workflow block is visible and can be dismissed", async ({ page }) => {
    const key = await createProject(page.request, "TRC");
    const connection = await bindViaApi(page.request, key, "fake_b");
    await createTask(page.request, key, { title: "Сразу готово", status: "done" });
    // the first tick creates the task in the tracker's initial state; the status step is its own outbox item
    // (ADR §12.11, audit round 4, P1) and is planned — here refused by the workflow — on the next tick
    await call(page.request, "POST", `/api/tracker/connections/${connection}/sync`);
    await call(page.request, "POST", `/api/tracker/connections/${connection}/sync`);
    await openPanel(page, key);
    const panel = page.locator("#tracker-panel");
    await expect(panel.getByText("Переход запрещён процессом трекера")).toBeVisible();
    await panel.getByRole("button", { name: "Оставить как есть" }).click();
    await expect(panel.getByText("Открытых конфликтов нет.")).toBeVisible();
  });
});

test.describe("read-only through the public gateway", () => {
  test.use({ extraHTTPHeaders: { "X-SKH-Exposure": "public" } });

  test("the panel is not offered and the operator API refuses", async ({ page, playwright }) => {
    // the operator (loopback, no gateway marker) prepares the project; the PAGE comes through the public gateway
    const operator = await playwright.request.newContext({ baseURL: "http://127.0.0.1:5177", extraHTTPHeaders: HEADERS });
    const key = await createProject(operator, "TRR");
    await page.goto(`/projects/${key}`);
    await expect(page.getByText(/Только просмотр|только для просмотра/i).first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Внешний трекер" })).toHaveCount(0);
    const refused = await page.request.post("/api/tracker/connections", { headers: HEADERS, data: { adapter_id: "fake_a" } });
    expect(refused.status()).toBe(403);
    const status = await call<{ can_manage: boolean; real_tracker_connected: boolean }>(page.request, "GET", "/api/tracker/status");
    expect(status.can_manage).toBe(false);
    expect(status.real_tracker_connected).toBe(false);
    await operator.dispose();
  });
});
