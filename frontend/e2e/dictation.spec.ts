import { expect, test, type Locator, type Page } from "@playwright/test";

/*
 * Voice dictation (docs/SPEECH_TO_TEXT.md) on its own offline stack (E2E_DICTATION=1, e2e/dictation-stack.sh):
 * STT_PROVIDER=mock returns one fixed synthetic phrase, AI_PROVIDER=mock answers, and Chromium records REAL
 * MediaRecorder audio from its fake microphone — so the server sees a genuine browser WebM, but no real speech and no
 * real STT service is involved. The text always lands in the field; only «Отправить» sends it.
 */

const PHRASE = "Какие ограничения у интеграции ARIS и кто владелец Semantic Layer?";

function watch(page: Page): string[] {
  const problems: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") problems.push(msg.text());
  });
  page.on("pageerror", (err) => problems.push(String(err)));
  return problems;
}

/** Counts this page's transcription and ask requests. */
function count(page: Page): { transcribe: number; ask: number } {
  const seen = { transcribe: 0, ask: 0 };
  page.on("request", (request) => {
    if (request.method() !== "POST") return;
    if (request.url().endsWith("/api/assistant/transcribe")) seen.transcribe += 1;
    if (/\/api\/assistant\/ask(\/stream)?$/.test(request.url())) seen.ask += 1;
  });
  return seen;
}

/** Records about a second and a half from the fake microphone, then «Завершить». */
async function dictate(page: Page, scope: Locator | Page = page, shot?: string) {
  await scope.getByRole("button", { name: "Диктовать вопрос голосом" }).click();
  const recording = scope.getByRole("group", { name: "Голосовой ввод" });
  await expect(recording).toContainText("Идёт запись");
  const finish = recording.getByRole("button", { name: "Завершить" });
  await expect(finish).toBeFocused();
  await page.waitForTimeout(1500);
  if (shot) await page.screenshot({ path: `test-results/${shot}.png` });
  await finish.click();
}

async function noOverflow(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

test("V-01 home: the dictated text lands in the field, is not sent by itself, and «Отправить» asks the assistant", async ({ page }) => {
  const problems = watch(page);
  const seen = count(page);
  await page.goto("/");
  const field = page.getByRole("textbox", { name: "Вопрос" });
  await field.fill("Уточнение:");
  await dictate(page, page, "dictation-home-recording");
  await expect(field).toHaveValue(`Уточнение: ${PHRASE}`);
  await expect(field).toBeFocused();
  expect(seen.transcribe).toBe(1);
  await page.waitForTimeout(500);
  expect(seen.ask).toBe(0);
  await expect(page).toHaveURL(/\/$/);

  await page.getByRole("button", { name: "Отправить" }).click();
  await expect(page).toHaveURL(/\/ask\?c=conv-[0-9a-f]{24}$/);
  const dialog = page.getByRole("region", { name: "Диалог", exact: true });
  await expect(dialog.getByText(`Уточнение: ${PHRASE}`, { exact: true })).toBeVisible();
  await expect(page.locator(".answer").first()).toBeVisible();
  expect(seen.ask).toBe(1);
  expect(problems).toEqual([]);
});

test("V-02 dialog page: dictation appends to the follow-up field; «Отменить запись» leaves it untouched", async ({ page }) => {
  const problems = watch(page);
  const seen = count(page);
  await page.goto("/");
  const home = page.getByRole("textbox", { name: "Вопрос" });
  await home.fill("Где хранится каноническая база знаний команды?");
  await home.press("Enter");
  await expect(page).toHaveURL(/\/ask\?c=conv-[0-9a-f]{24}$/);
  await expect(page.locator(".answer").first()).toBeVisible();

  const field = page.getByRole("textbox", { name: "Вопрос" });
  await field.fill("И ещё");
  await page.getByRole("button", { name: "Диктовать вопрос голосом" }).click();
  await page.getByRole("button", { name: "Отменить запись" }).click();
  await expect(page.getByRole("button", { name: "Диктовать вопрос голосом" })).toBeVisible();
  await expect(field).toHaveValue("И ещё");
  expect(seen.transcribe).toBe(0);

  await dictate(page);
  await expect(field).toHaveValue(`И ещё ${PHRASE}`);
  expect(seen.ask).toBe(1); // only the first question
  expect(problems).toEqual([]);
});

test("V-03 compact: the document's assistant panel takes the dictated question", async ({ page }) => {
  const problems = watch(page);
  await page.goto("/documents/SEM-ARCH-001");
  await page.getByRole("button", { name: "Ассистент", exact: true }).click();
  const panel = page.getByRole("complementary", { name: "Ассистент" });
  const field = panel.getByRole("textbox", { name: "Вопрос по документу" });
  await expect(field).toBeVisible();
  await dictate(page, panel, "dictation-compact-recording");
  await expect(field).toHaveValue(PHRASE);
  await field.press("Enter");
  await expect(panel.getByRole("region", { name: "Переписка" }).getByRole("region", { name: "Ассистент" })).toBeVisible();
  expect(problems).toEqual([]);
});

test("V-04 the session reports the mock STT, and the server refuses a non-audio file", async ({ page, request }) => {
  await page.goto("/");
  const session = await (await request.get("/api/session")).json();
  expect(session.features.speech_to_text).toMatchObject({ state: "ready", provider: "mock", max_seconds: 90 });
  const refused = await request.post("/api/assistant/transcribe", {
    headers: { "X-SKH-Client": "web" },
    multipart: { file: { name: "note.txt", mimeType: "text/plain", buffer: Buffer.from("not audio") } },
  });
  expect(refused.status()).toBe(415);
  expect((await refused.json()).code).toBe("unsupported_audio_format");
});

test("@mobile V-05 on a phone (390 px) the microphone, the recording row and the text fit", async ({ page }) => {
  const problems = watch(page);
  await page.goto("/");
  const field = page.getByRole("textbox", { name: "Вопрос" });
  const mic = page.getByRole("button", { name: "Диктовать вопрос голосом" });
  await expect(mic).toBeVisible();
  await noOverflow(page);
  await mic.click();
  const recording = page.getByRole("group", { name: "Голосовой ввод" });
  await expect(recording.getByRole("button", { name: "Завершить" })).toBeVisible();
  await expect(recording.getByRole("button", { name: "Отменить запись" })).toBeVisible();
  await noOverflow(page);
  await page.screenshot({ path: "test-results/dictation-mobile-recording.png" });
  await page.waitForTimeout(1500);
  await recording.getByRole("button", { name: "Завершить" }).click();
  await expect(field).toHaveValue(PHRASE);
  await noOverflow(page);
  await page.getByRole("button", { name: "Отправить" }).click();
  await expect(page).toHaveURL(/\/ask\?c=conv-[0-9a-f]{24}$/);
  await expect(page.locator(".answer").first()).toBeVisible();
  expect(problems).toEqual([]);
});
