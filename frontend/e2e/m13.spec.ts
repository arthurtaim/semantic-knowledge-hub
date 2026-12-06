import { expect, test, type Page } from "@playwright/test";

/*
 * M13-A6 «Ассистент 2.0» in the browser (docs/M13_AI_ASSISTANT.md §6), selected only when E2E_M13=1
 * (playwright.config.ts «m13» / «m13-mobile»): an offline backend with M13_ORCHESTRATION_ENABLED=true over the synthetic
 * M13 corpus and the MOCK provider (e2e/m13-stack.sh). Passing here is not evidence about a real model. Every write is
 * read back through the API (an independent oracle), never trusted from the UI.
 *
 * - a gap audit: the stages, the gaps of the visible base, scope, «Как получен ответ»; «Создать черновик» only fills
 *   the composer → the reader sends → the coauthor outline + the existing proposal card → Accept creates ONE draft
 *   (status applied / partially_applied — only the items the reader kept checked);
 *   a replayed Accept is 409 `ai_proposal_closed`;
 * - a comparison: the table of statements, reachable by keyboard;
 * - cancel: «Отменить» stops a coauthor request — no second request, no proposal is stored;
 * - an ordinary question: the old answer, no workflow block;
 * - @mobile 390 px: no page-wide horizontal scroll; the comparison table scrolls inside its own focusable region.
 */

const HEADERS = { "X-SKH-Client": "e2e" };

async function proposals(page: Page): Promise<{ id: string; status: string }[]> {
  const response = await page.request.get("/api/ai/proposals", { headers: HEADERS });
  expect(response.ok()).toBeTruthy();
  return (await response.json()) as { id: string; status: string }[];
}

async function chooseSkill(page: Page, name: string) {
  await page.getByRole("button", { name: "Навык", exact: true }).click();
  await page.getByRole("option", { name: new RegExp(name) }).click();
}

async function ask(page: Page, skill: string | null, question: string) {
  await page.goto("/ask");
  if (skill) await chooseSkill(page, skill);
  const field = page.getByRole("textbox", { name: "Вопрос" });
  await field.fill(question);
  await field.press("Enter");
}

test.describe("M13 assistant workflows (mock provider)", () => {
  test("a gap audit, then a draft the reader starts, accepts once, and cannot accept twice", async ({ page }) => {
    const before = (await proposals(page)).length;
    await ask(page, "Найти пробелы", "Каких правил не хватает для payload_text?");
    const result = page.getByRole("region", { name: "Результат ассистента" }).last();
    await expect(result).toBeVisible({ timeout: 20_000 });
    await expect(result).toContainText("Это результат ассистента, а не утверждённое знание");
    const gaps = result.getByRole("region", { name: "Пробелы в доступной вам базе SKH" });
    await expect(gaps).toContainText("«нет здесь» не означает «нет в банке»");
    await expect(gaps.getByRole("list", { name: "Не найдено в доступной базе" })).toContainText("SYN-DATA-001");
    await expect(result.getByRole("region", { name: "Область проверки" })).toContainText("Не проверялось: Confluence");
    const how = result.getByText("Как получен ответ"); // keyboard only: focus + Enter opens <details>
    await how.focus();
    await page.keyboard.press("Enter");
    await expect(result.getByRole("list", { name: "Шаги процесса" })).toContainText("поиск по базе");
    await result.screenshot({ path: "test-results/m13-gap-audit.png" });
    expect((await proposals(page)).length).toBe(before); // the audit wrote nothing

    await result.getByRole("button", { name: "Создать черновик навыком «Соавтор»" }).focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("button", { name: "Убрать навык «Соавтор: план документа»" })).toBeVisible();
    expect((await proposals(page)).length).toBe(before); // nothing is sent before the reader sends it
    await page.getByRole("textbox", { name: "Вопрос" }).press("Enter");

    const outline = page.getByRole("region", { name: "План документа" }).last();
    await expect(outline).toBeVisible({ timeout: 20_000 });
    await expect(outline).toContainText(/Шаблон \w+, версия \d+/);
    await outline.screenshot({ path: "test-results/m13-coauthor-outline.png" });
    const stored = await proposals(page);
    expect(stored.length).toBe(before + 1);
    const created = stored.find((p) => p.status === "suggested");
    expect(created).toBeTruthy();

    const card = page.getByRole("region", { name: /^Предложение ИИ:/ }).last();
    await card.getByRole("button", { name: "Открыть предложение" }).click();
    await card.getByRole("button", { name: /^Создать черновик/ }).click();
    await expect(card).toContainText("Создан черновик");
    const draftLink = card.getByRole("link", { name: "Открыть черновик" });
    await expect(draftLink).toHaveAttribute("href", /^\/documents\/new\?draft=[^&]+$/);
    const accepted = (await (await page.request.get(`/api/ai/proposals/${created?.id}`, { headers: HEADERS })).json()) as {
      status: string;
      result_draft_id: string | null;
      applied_items: string[];
    };
    expect(["applied", "partially_applied"]).toContain(accepted.status); // the reader's checked items only
    expect(accepted.result_draft_id).toBeTruthy();
    await expect(draftLink).toHaveAttribute("href", `/documents/new?draft=${encodeURIComponent(accepted.result_draft_id ?? "")}`);
    expect((await proposals(page)).length).toBe(before + 1); // one proposal, one draft — nothing else was stored

    const replay = await page.request.post(`/api/ai/proposals/${created?.id}/accept`, { headers: HEADERS, data: { item_ids: accepted.applied_items } });
    expect(replay.status()).toBe(409);
    expect(((await replay.json()) as { code: string }).code).toBe("ai_proposal_closed");
  });

  test("a comparison of statements is a table the keyboard reaches", async ({ page }) => {
    await ask(page, "Исследовать и сравнить", "Какая частота обновления SYN-DATASET указана в разных документах?");
    const result = page.getByRole("region", { name: "Результат ассистента" }).last();
    await expect(result).toBeVisible({ timeout: 20_000 });
    const table = result.getByRole("region", { name: "Сравнение утверждений" });
    await expect(table).toContainText("Противоречие");
    await expect(table).toContainText("SYN-INT-001");
    await expect(table).toContainText("SYN-DEC-001");
    await table.focus();
    await expect(table).toBeFocused();
    await page.keyboard.press("Shift+Tab"); // the region sits in the Tab order, not only focusable by script
    await page.keyboard.press("Tab");
    await expect(table).toBeFocused();
    await result.screenshot({ path: "test-results/m13-comparison.png" });
  });

  test("«Отменить» stops a coauthor request, sends nothing more and stores nothing", async ({ page }) => {
    const before = (await proposals(page)).length;
    let streams = 0;
    // The request is held in the browser and never reaches the server: only the cancel can end it.
    await page.route(/\/api\/assistant\/ask\/stream/, async (route) => {
      streams += 1;
      await new Promise((resolve) => setTimeout(resolve, 3_000));
      await route.abort().catch(() => undefined);
    });
    await ask(page, "Соавтор", "Предложи план интеграционного документа по SYN-INT-001.");
    await expect.poll(() => streams).toBe(1);
    await page.getByRole("button", { name: "Отменить" }).click();
    await expect(page.getByText(/Запрос отменён/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Отправить" })).toBeVisible();
    await page.waitForTimeout(3_500);
    expect(streams).toBe(1); // the cancel did not send the restored question again
    expect((await proposals(page)).length).toBe(before);
  });

  test("an ordinary question keeps the ordinary answer", async ({ page }) => {
    await ask(page, null, "Как часто обновляется SYN-DATASET?");
    await expect(page.locator(".answer__text").first()).toBeVisible({ timeout: 20_000 });
    await expect(page.getByRole("region", { name: "Результат ассистента" })).toHaveCount(0);
  });

  test("@mobile 390 px: the result fits; the comparison scrolls inside its own region", async ({ page }) => {
    await ask(page, "Исследовать и сравнить", "Какая частота обновления SYN-DATASET указана в разных документах?");
    const result = page.getByRole("region", { name: "Результат ассистента" }).last();
    await expect(result).toBeVisible({ timeout: 20_000 });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow).toBeLessThanOrEqual(0);
    const table = result.getByRole("region", { name: "Сравнение утверждений" });
    const scrolls = await table.evaluate((el) => el.scrollWidth > el.clientWidth);
    expect(scrolls).toBe(true);
    await table.focus();
    await expect(table).toBeFocused();
    await page.screenshot({ path: "test-results/m13-mobile-comparison.png", fullPage: true });
  });
});
