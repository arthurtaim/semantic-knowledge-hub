import { expect, test, type Page } from "@playwright/test";
import { shotsDir } from "./shots";

/*
 * M13.1 R6.4: what the M13-A6 browser run (e2e/m13.spec.ts) left uncovered, on the same offline stack (E2E_M13=1,
 * e2e/m13-stack.sh: M13_ORCHESTRATION_ENABLED=true, the synthetic M13 corpus, the MOCK provider). Passing here is not
 * evidence about a real model. Screenshots go to their own folder (test-results/m13-1/) and never replace the M13 ones.
 *
 * - keyboard only: «/» opens the skill list in the question field, ↑/↓ move, Esc closes without choosing, Enter
 *   chooses; the workflow runs; every quote names its document (a link) and its status;
 * - `ai_busy`: the worker's one slot is taken. The stack has no Claude worker, so the browser answers the stream with
 *   the event the worker chain sends (backend/tests/test_m131_r6_worker_concurrency.py proves that chain); the reader
 *   sees a Russian alert, no raw code; «Повторить запрос» is reachable by keyboard and re-sends the SAME skill and
 *   question once; nothing is stored;
 * - a server error inside the stream: the error title, the message, the request code, a retry that works;
 * - a skill error that a retry cannot fix offers no retry;
 * - @mobile 390 px: the busy alert and the gap audit fit the screen.
 */

const HEADERS = { "X-SKH-Client": "e2e" };
const STREAM = /\/api\/assistant\/ask\/stream/;
const SHOTS = shotsDir("test-results/m13-1");
const COMPARE = "Какая частота обновления SYN-DATASET указана в разных документах?";
const BUSY = {
  type: "error",
  code: "ai_busy",
  status: 429,
  message: "Claude Code уже обрабатывает запрос. Повторите через минуту.",
};

type AskBody = { question?: string; skill_id?: string };

async function proposals(page: Page): Promise<number> {
  const response = await page.request.get("/api/ai/proposals", { headers: HEADERS });
  expect(response.ok()).toBeTruthy();
  return ((await response.json()) as unknown[]).length;
}

function ndjson(...events: object[]): string {
  return `${events.map((event) => JSON.stringify(event)).join("\n")}\n`;
}

/** Answers the first stream request with `events`; every later one reaches the real backend. Records each body. */
async function failFirst(page: Page, events: object[], headers: Record<string, string> = {}): Promise<AskBody[]> {
  const bodies: AskBody[] = [];
  await page.route(STREAM, async (route) => {
    bodies.push((route.request().postDataJSON() ?? {}) as AskBody);
    if (bodies.length === 1) {
      await route.fulfill({ status: 200, contentType: "application/x-ndjson", headers, body: ndjson(...events) });
    } else {
      await route.continue();
    }
  });
  return bodies;
}

async function askWithSkill(page: Page, skill: string, question: string) {
  await page.goto("/ask");
  await page.getByRole("button", { name: "Навык", exact: true }).click();
  await page.getByRole("option", { name: new RegExp(skill) }).click();
  const field = page.getByRole("textbox", { name: "Вопрос" });
  await field.fill(question);
  await field.press("Enter");
}

async function noPageScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

test.describe("M13.1 assistant in the browser (mock provider)", () => {
  test("keyboard only: «/» picks a skill, the workflow runs, every quote names its document and status", async ({ page }) => {
    await page.goto("/ask");
    const field = page.getByRole("textbox", { name: "Вопрос" });
    await field.focus();
    await page.keyboard.type("/");
    const list = page.getByRole("listbox");
    await expect(list).toBeVisible();
    const count = await list.getByRole("option").count();
    expect(count).toBeGreaterThan(1);
    await page.keyboard.press("Escape"); // closes without choosing
    await expect(list).toBeHidden();
    await expect(page.getByRole("button", { name: /^Убрать навык/ })).toHaveCount(0);

    await field.fill("");
    await page.keyboard.type("/");
    await expect(list).toBeVisible();
    const activeName = async () => {
      const id = await field.getAttribute("aria-activedescendant");
      return id ? ((await page.locator(`[id="${id}"]`).textContent()) ?? "") : "";
    };
    const first = await activeName();
    await page.keyboard.press("ArrowDown");
    expect(await activeName()).not.toBe(first);
    await page.keyboard.press("ArrowUp");
    expect(await activeName()).toBe(first);
    await page.keyboard.type("иссл"); // the list narrows to the research skill; Enter takes the active option
    await expect(list.getByRole("option")).toHaveCount(1);
    expect(await activeName()).toContain("Исследовать и сравнить");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("button", { name: "Убрать навык «Исследовать и сравнить»" })).toBeVisible();
    await expect(field).toBeFocused();
    await page.keyboard.type(COMPARE);
    await page.keyboard.press("Enter");

    const result = page.getByRole("region", { name: "Результат ассистента" }).last();
    await expect(result).toBeVisible({ timeout: 20_000 });
    const quotes = result.locator("figure.workflow__quote");
    expect(await quotes.count()).toBeGreaterThan(0);
    for (const caption of await quotes.locator("figcaption").all()) {
      await expect(caption.getByRole("link")).toHaveAttribute("href", /^\/documents\/SYN-[A-Z]+-\d{3}/);
      await expect(caption).toContainText(/утверждён|черновик|на рассмотрении|устаревший/i);
    }
    await result.getByRole("region", { name: "Сравнение утверждений" }).screenshot({ path: `${SHOTS}/keyboard-research.png` });
  });

  test("ai_busy: a Russian alert, no raw code; the keyboard retry re-sends the same skill once; nothing is stored", async ({ page }) => {
    const before = await proposals(page);
    const bodies = await failFirst(page, [BUSY]);
    await askWithSkill(page, "Найти пробелы", "Каких правил не хватает для payload_text?");

    const alert = page.locator(".turn__conflict[role=alert]");
    await expect(alert).toBeVisible();
    await expect(alert).toContainText("Ассистент занят другим запросом");
    await expect(alert).toContainText("Повторите через минуту");
    await expect(alert).not.toContainText("ai_busy");
    await expect(page.getByRole("region", { name: "Результат ассистента" })).toHaveCount(0);
    await alert.screenshot({ path: `${SHOTS}/ai-busy.png` });
    expect(bodies).toHaveLength(1); // the browser did not retry behind the reader's back

    const retry = alert.getByRole("button", { name: "Повторить запрос" });
    await retry.focus();
    await page.keyboard.press("Shift+Tab"); // in the Tab order, not only focusable by script
    await page.keyboard.press("Tab");
    await expect(retry).toBeFocused();
    await page.keyboard.press("Enter");

    const result = page.getByRole("region", { name: "Результат ассистента" }).last();
    await expect(result).toBeVisible({ timeout: 20_000 });
    await expect(result.getByRole("region", { name: "Пробелы в доступной вам базе SKH" })).toBeVisible();
    expect(bodies).toHaveLength(2);
    expect(bodies[1]?.skill_id).toBe(bodies[0]?.skill_id);
    expect(bodies[1]?.skill_id).toBeTruthy();
    expect(bodies[1]?.question).toBe(bodies[0]?.question);
    expect(await proposals(page)).toBe(before); // a gap audit writes nothing, busy or not
  });

  test("a server error inside the stream: title, message, request code and a retry that answers", async ({ page }) => {
    const bodies = await failFirst(
      page,
      [
        { type: "status", stage: "retrieving" },
        { type: "error", code: "internal_error", status: 500, message: "Не удалось получить ответ ассистента." },
      ],
      { "X-Request-ID": "e2e-m131-500" },
    );
    await askWithSkill(page, "Исследовать и сравнить", COMPARE);

    const alert = page.locator(".feedback--error[role=alert]");
    await expect(alert).toBeVisible();
    await expect(alert).toContainText("Не удалось выполнить запрос");
    await expect(alert).toContainText("Не удалось получить ответ ассистента.");
    await expect(alert).toContainText("Код запроса: e2e-m131-500");
    await expect(alert).not.toContainText("internal_error");
    await alert.screenshot({ path: `${SHOTS}/server-error.png` });

    await alert.getByRole("button", { name: "Повторить запрос" }).click();
    const result = page.getByRole("region", { name: "Результат ассистента" }).last();
    await expect(result).toBeVisible({ timeout: 20_000 });
    await expect(result.getByRole("region", { name: "Сравнение утверждений" })).toContainText("SYN-INT-001");
    expect(bodies).toHaveLength(2);
    expect(bodies[1]?.skill_id).toBe(bodies[0]?.skill_id);
  });

  test("a skill error a retry cannot fix offers no retry", async ({ page }) => {
    await failFirst(page, [
      { type: "error", code: "skill_unavailable", status: 422, message: "Навык недоступен в этом режиме." },
    ]);
    await askWithSkill(page, "Исследовать и сравнить", COMPARE);
    const alert = page.locator(".feedback--error[role=alert]");
    await expect(alert).toBeVisible();
    await expect(alert).toContainText("Навык недоступен в этом режиме");
    await expect(alert.getByRole("button", { name: "Повторить запрос" })).toHaveCount(0);
  });

  test("@mobile 390 px: the busy alert and the gap audit fit the screen", async ({ page }) => {
    await failFirst(page, [BUSY]);
    await askWithSkill(page, "Найти пробелы", "Каких правил не хватает для payload_text?");
    const alert = page.locator(".turn__conflict[role=alert]");
    await expect(alert).toBeVisible();
    await noPageScroll(page);
    const retry = alert.getByRole("button", { name: "Повторить запрос" });
    const box = await retry.boundingBox();
    expect(box).not.toBeNull();
    expect((box?.x ?? -1) >= 0 && (box?.x ?? 0) + (box?.width ?? 0) <= 390).toBe(true);
    await page.screenshot({ path: `${SHOTS}/mobile-ai-busy.png`, fullPage: true });

    await retry.click();
    const result = page.getByRole("region", { name: "Результат ассистента" }).last();
    await expect(result).toBeVisible({ timeout: 20_000 });
    await expect(result.getByRole("region", { name: "Пробелы в доступной вам базе SKH" })).toBeVisible();
    await noPageScroll(page);
    await page.screenshot({ path: `${SHOTS}/mobile-gap-audit.png`, fullPage: true });
  });
});
