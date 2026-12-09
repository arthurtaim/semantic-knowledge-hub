import { expect, test, type Locator, type Page } from "@playwright/test";

/*
 * Voice dictation (docs/SPEECH_TO_TEXT.md) on its own offline stack (E2E_DICTATION=1, e2e/dictation-stack.sh):
 * STT_ADAPTER=web_speech, on-device only. The browser's SpeechRecognition is a scripted fake installed before the app
 * loads (it "hears" one fixed phrase), AI_PROVIDER=mock answers. No real speech recognition and no microphone is
 * involved. The text always lands in the field; only «Отправить» sends it, and no audio route exists on the server.
 */

const PHRASE = "Какие ограничения у интеграции ARIS и кто владелец Semantic Layer?";

interface SpeechProbe {
  availability: string;
  checks: { langs: string[]; processLocally: boolean }[];
  created: { lang: string; continuous: boolean; interimResults: boolean; processLocally: boolean; aborted: boolean }[];
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript((phrase: string) => {
    const probe = { availability: "available", checks: [] as unknown[], created: [] as unknown[] };
    (window as unknown as { __speech: typeof probe }).__speech = probe;
    type Handler = ((event?: unknown) => void) | null;
    class FakeRecognition {
      lang = "";
      continuous = false;
      interimResults = true;
      maxAlternatives = 0;
      processLocally = false;
      aborted = false;
      onstart: Handler = null;
      onaudiostart: Handler = null;
      onresult: Handler = null;
      onerror: Handler = null;
      onend: Handler = null;
      constructor() {
        probe.created.push(this);
      }
      static available(options: unknown) {
        probe.checks.push(options);
        return Promise.resolve(probe.availability);
      }
      static install() {
        return Promise.resolve(true);
      }
      start() {
        setTimeout(() => {
          this.onstart?.();
          this.onaudiostart?.();
        }, 50);
      }
      stop() {
        setTimeout(() => {
          this.onresult?.({ resultIndex: 0, results: [Object.assign([{ transcript: phrase, confidence: 0.9 }], { isFinal: true })] });
          this.onend?.();
        }, 150);
      }
      abort() {
        this.aborted = true;
        setTimeout(() => this.onend?.(), 0);
      }
    }
    // Chrome 139+ exposes `processLocally` as an IDL attribute on the PROTOTYPE, and the adapter looks for it there
    // (src/lib/webSpeech.ts canRecogniseLocally, 74fab7f); a class field alone lives on the instance only.
    Object.defineProperty(FakeRecognition.prototype, "processLocally", { configurable: true, writable: true, value: false });
    Object.defineProperty(window, "SpeechRecognition", { configurable: true, writable: true, value: FakeRecognition });
  }, PHRASE);
});

function watch(page: Page): string[] {
  const problems: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") problems.push(msg.text());
  });
  page.on("pageerror", (err) => problems.push(String(err)));
  return problems;
}

/** Counts this page's POST requests: ask requests, and anything else (dictation must send none). */
function count(page: Page): { ask: number; other: string[] } {
  const seen = { ask: 0, other: [] as string[] };
  page.on("request", (request) => {
    if (request.method() !== "POST") return;
    if (/\/api\/assistant\/ask(\/stream)?$/.test(request.url())) seen.ask += 1;
    else seen.other.push(request.url());
  });
  return seen;
}

const probe = (page: Page) => page.evaluate(() => (window as unknown as { __speech: SpeechProbe }).__speech);

/** Microphone → «Идёт запись» (focus on «Завершить») → «Завершить». */
async function dictate(page: Page, scope: Locator | Page = page, shot?: string) {
  await scope.getByRole("button", { name: "Диктовать вопрос голосом" }).click();
  const recording = scope.getByRole("group", { name: "Голосовой ввод" });
  await expect(recording).toContainText("Идёт запись");
  const finish = recording.getByRole("button", { name: "Завершить" });
  await expect(finish).toBeFocused();
  await page.waitForTimeout(1200);
  if (shot) await page.screenshot({ path: `test-results/${shot}.png` });
  await finish.click();
}

async function noOverflow(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

test("V-01 home: on-device recognition, the text lands in the field, nothing is sent until «Отправить»", async ({ page }) => {
  const problems = watch(page);
  const seen = count(page);
  await page.goto("/");
  const field = page.getByRole("textbox", { name: "Вопрос" });
  await field.fill("Уточнение:");
  await dictate(page, page, "dictation-home-recording");
  await expect(field).toHaveValue(`Уточнение: ${PHRASE}`);
  await expect(field).toBeFocused();
  const speech = await probe(page);
  expect(speech.checks).toEqual([{ langs: ["ru-RU"], processLocally: true }]);
  expect(speech.created).toHaveLength(1);
  expect(speech.created[0]).toMatchObject({ lang: "ru-RU", continuous: true, interimResults: false, processLocally: true });
  await page.waitForTimeout(500);
  expect(seen).toEqual({ ask: 0, other: [] });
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
  const requestsBefore = seen.other.length;
  await page.getByRole("button", { name: "Диктовать вопрос голосом" }).click();
  await expect(page.getByRole("button", { name: "Завершить" })).toBeVisible();
  await page.getByRole("button", { name: "Отменить запись" }).click();
  await expect(page.getByRole("button", { name: "Диктовать вопрос голосом" })).toBeVisible();
  await expect(field).toHaveValue("И ещё");
  expect((await probe(page)).created[0]?.aborted).toBe(true);

  await dictate(page);
  await expect(field).toHaveValue(`И ещё ${PHRASE}`);
  expect(seen.ask).toBe(1); // only the first question
  expect(seen.other.slice(requestsBefore)).toEqual([]); // the dictation itself sent nothing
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

test("V-04 without on-device recognition and without the cloud permission nothing starts", async ({ page, request }) => {
  const seen = count(page);
  await page.goto("/");
  const session = await (await request.get("/api/session")).json();
  expect(session.features.speech_to_text).toEqual({ adapter: "web_speech", allow_cloud: false });
  await page.evaluate(() => {
    (window as unknown as { __speech: SpeechProbe }).__speech.availability = "unavailable";
  });
  await page.getByRole("button", { name: "Диктовать вопрос голосом" }).click();
  await expect(page.getByRole("alert")).toContainText("облачное распознавание не разрешено");
  expect((await probe(page)).created).toHaveLength(0);
  await expect(page.getByRole("textbox", { name: "Вопрос" })).toHaveValue("");
  expect(seen.other).toEqual([]);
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
  await page.waitForTimeout(1200);
  await recording.getByRole("button", { name: "Завершить" }).click();
  await expect(field).toHaveValue(PHRASE);
  await noOverflow(page);
  await page.getByRole("button", { name: "Отправить" }).click();
  await expect(page).toHaveURL(/\/ask\?c=conv-[0-9a-f]{24}$/);
  await expect(page.locator(".answer").first()).toBeVisible();
  expect(problems).toEqual([]);
});
