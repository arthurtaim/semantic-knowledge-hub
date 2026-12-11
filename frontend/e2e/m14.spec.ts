import { readFileSync, rmSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, test, type Locator, type Page } from "@playwright/test";

/*
 * M14.1 TS-10 / order §15.4 — M14 «Graph Intelligence» in the browser, selected only when E2E_M14=1 (playwright.config.ts
 * «m14» / «m14-mobile»). Two OFFLINE stacks started by the config (mock AI, synthetic corpora only): «on»
 * (e2e/m14-stack.sh, :8017 → Vite :5182: M13 + M14 graph evidence + semantic profiles + voice dictation) and «off»
 * (e2e/m14-off-stack.sh, :8018 → Vite :5183: the same corpora, every M14 flag off). Passing here is NOT evidence about a real model: the mock chooses no tools of its
 * own; what is checked is what the server computes and what the interface shows of it.
 *
 * Scenarios (§15.4): a graph answer; a multi-step path; data flow vs mere connectivity; hypotheses vs confirmed
 * relations; a conflict; a document-scope restriction; truncation; absence of evidence; going to the primary source;
 * revoked access; the stored history; the actuality of a passport; the flag switched off; compatibility with voice
 * dictation, the editor, the ordinary assistant and an existing skill; desktop and mobile. Every test fails on any
 * console error or uncaught page error (React-key errors included).
 */

const HEADERS = { "X-SKH-Client": "e2e" };
const OFF_URL = "http://127.0.0.1:5183";
// the E2E-only synthetic document (four parallel flows Альфа → Бета) inside the «on» stack's own workspace
const E2E_DOC = fileURLToPath(new URL("../../workspace/e2e-m14-on/knowledge/E2E-M14-001.md", import.meta.url));

const problems = new WeakMap<Page, string[]>();

test.beforeEach(async ({ page }) => {
  const seen: string[] = [];
  problems.set(page, seen);
  page.on("console", (msg) => {
    if (msg.type() === "error") seen.push(msg.text());
  });
  page.on("pageerror", (err) => seen.push(String(err)));
});

test.afterEach(async ({ page }) => {
  expect(problems.get(page) ?? [], "console errors and uncaught page errors").toEqual([]);
});

async function chooseSkill(page: Page, name: string) {
  await page.getByRole("button", { name: "Навык", exact: true }).click();
  await page.getByRole("option", { name: new RegExp(name) }).click();
}

async function withDrafts(page: Page) {
  await page.getByRole("button", { name: /^Где искать:/ }).click();
  await page.getByRole("checkbox", { name: "Черновики и документы на ревью" }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: /^Где искать: .*с черновиками/ })).toBeVisible();
}

/** Ask on /ask (a fresh dialog) with an optional skill; returns the LAST assistant result. */
async function ask(page: Page, skill: string | null, question: string, opts: { drafts?: boolean } = {}): Promise<Locator> {
  await page.goto("/ask");
  if (skill) await chooseSkill(page, skill);
  if (opts.drafts) await withDrafts(page);
  const field = page.getByRole("textbox", { name: "Вопрос" });
  await field.fill(question);
  await field.press("Enter");
  const result = page.getByRole("region", { name: "Результат ассистента" }).last();
  await expect(result).toBeVisible({ timeout: 30_000 });
  return result;
}

const links = (result: Locator) => result.getByRole("region", { name: "Связи" });

async function sync(page: Page) {
  const response = await page.request.post("/api/index/sync", { headers: HEADERS });
  expect(response.ok(), await response.text()).toBeTruthy();
}

async function noPageWideScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

test.describe("M14 graph evidence (flags on, mock provider)", () => {
  test("a graph answer: eligibility, the declaring document, data direction, flows apart from links, a collapsed passport, the primary source", async ({
    page,
  }) => {
    const result = await ask(page, "Объяснить связи", "Кто отправляет данные в Data Catalog?");
    const region = links(result);
    await expect(region).toContainText("«ARIS → Catalog» — записывает в → «Data Catalog»");
    await expect(region).toContainText("подтверждена: объявлена в утверждённом документе");
    await expect(region).toContainText("данные: «ARIS» → «ARIS → Catalog»");
    // a derived data flow is the server's conclusion from two declared links, not a link of the graph
    await expect(region).toContainText("Потоки данных — вывод сервера из двух объявленных связей, а не связь графа");
    await expect(region).toContainText("«ARIS» → «ARIS → Catalog» → «Data Catalog»");
    await expect(region).not.toContainText(/declared_unapproved|verified|historical|reads_from|writes_to/);

    const passports = result.getByRole("region", { name: "Паспорта — производное знание" });
    await expect(passports).toContainText("не доказательство и не цитата");
    await expect(passports.locator("details").first()).not.toHaveAttribute("open", /.*/);
    await result.screenshot({ path: "test-results/m14-graph-answer.png" });

    // the declaring document is the primary source: one click away
    const declaring = region.getByRole("link", { name: "DEMO-INT-001" }).first();
    await expect(declaring).toHaveAttribute("href", "/documents/DEMO-INT-001");
    await declaring.click();
    await expect(page).toHaveURL(/\/documents\/DEMO-INT-001$/);
    await expect(page.getByRole("heading", { level: 1 })).toContainText("ARIS → Catalog");
  });

  test("a multi-step path; data flow vs connectivity; a truncated set of paths says how many were found", async ({ page }) => {
    const path = links(await ask(page, "Объяснить связи", "Как данные из ARIS попадают в Catalog?"));
    await expect(path).toContainText(
      "Путь 1 · граф сущностей · поток данных: из «ARIS» в «Data Catalog» · подтверждён — цепочка объявленных связей, не причинность",
    );
    await expect(path).toContainText("«ARIS → Catalog» — читает из → «ARIS»");
    await expect(path).toContainText("«ARIS → Catalog» — записывает в → «Data Catalog»");

    // a chain of document references is connectivity, never a data flow or a dependency
    const connected = links(
      await ask(page, "Объяснить связи", "Как показание, которое абонент ввёл в личном кабинете, доходит до начислений?"),
    );
    await expect(connected).toContainText("граф документов · связность");
    await expect(connected).toContainText("не поток данных и не зависимость");
    await expect(connected).not.toContainText("поток данных: из");

    // four equal shortest paths, three shown: the count is said, a fourth is not invented
    const cut = links(await ask(page, "Объяснить связи", "Как данные из Альфа-учёт попадают в Бета-витрина?"));
    await expect(cut).toContainText("показаны 3 из 4");
    await expect(cut).toContainText("Путь 3 · граф сущностей");
    await expect(cut).not.toContainText("Путь 4");
    await cut.screenshot({ path: "test-results/m14-truncated-paths.png" });
  });

  test("hypotheses stay apart from confirmed relations; a document scope leaves the rest out and counts it", async ({ page }) => {
    const mixed = await ask(page, "Объяснить связи", "Какие правила применяются к потоку ARIS → Catalog?", { drafts: true });
    const region = links(mixed);
    await expect(region).toContainText(
      "«Ежечасное обновление ARIS (проект)» — применяется к → «ARIS → Catalog» · объявлена в неутверждённом документе — не подтверждённое знание · объявлено в DEMO-INT-017",
    );
    await expect(region).toContainText(
      "«Валидация записей ARIS» — применяется к → «ARIS → Catalog» · подтверждена: объявлена в утверждённом документе",
    );
    await expect(mixed.getByRole("region", { name: "Область проверки" })).toContainText("«черновик»");

    const scoped = await ask(page, "Объяснить связи", "Кто отправляет данные в Data Catalog? Ответь только по DEMO-INT-004.");
    const inScope = links(scoped);
    await expect(inScope).toContainText("объявлено в DEMO-INT-004");
    await expect(inScope).not.toContainText("DEMO-INT-001");
    await expect(inScope).toContainText(/Вне заданной рамки документов не показано: \d+ связ/);
  });

  test("a conflict shows both sides and leaves the decision to people; a missing path is «not found here», not «absent»", async ({
    page,
  }) => {
    const compared = await ask(
      page,
      "Исследовать и сравнить",
      "Какая частота обновления SYN-DATASET указана в SYN-INT-001 и в SYN-DEC-001?",
    );
    const table = compared.getByRole("region", { name: "Сравнение утверждений" });
    await expect(table).toContainText("Противоречие");
    await expect(table).toContainText("SYN-INT-001");
    await expect(table).toContainText("SYN-DEC-001");
    await expect(compared).toContainText("Нужно решение человека");

    const none = await ask(page, "Объяснить связи", "Есть ли путь данных от Бета-витрина к Data Catalog?");
    await expect(links(none)).toHaveCount(0);
    const text = page.locator(".answer__text").last();
    await expect(text).toContainText("пути между «Бета-витрина» и «Data Catalog» не найдено");
    await expect(text).toContainText("Это не значит, что связи нет вне базы SKH");
  });

  test("the stored history restores the graph answer; when its source is no longer visible, the answer is withheld", async ({
    page,
  }) => {
    let asks = 0;
    page.on("request", (request) => {
      if (request.method() === "POST" && /\/api\/assistant\/ask(\/stream)?$/.test(request.url())) asks += 1;
    });
    await ask(page, "Объяснить связи", "Как данные из Альфа-учёт попадают в Бета-витрина?");
    await expect(page).toHaveURL(/\/ask\?c=conv-[0-9a-f]{24}$/);
    const dialog = page.url();
    expect(asks).toBe(1);

    await page.reload();
    await expect(links(page.getByRole("region", { name: "Результат ассистента" }).last())).toContainText("показаны 3 из 4");
    expect(asks).toBe(1); // restored from the server's history, not asked again

    const original = readFileSync(E2E_DOC, "utf-8");
    try {
      // A status change is not a loss of access: the history re-checks what the reader can SEE (docs/API_CONTRACTS.md,
      // conversation history), so the stored answer stays, with the note that the base has changed since (M14.1: the
      // first version of this test expected «draft» to withhold it — the E2E stack has no ACL to revoke).
      writeFileSync(E2E_DOC, original.replace(/^status: approved$/m, "status: draft"));
      await sync(page);
      await page.goto(dialog);
      await expect(page.getByText(/Ответ дан по поколению g\d+; база с тех пор обновлена/)).toBeVisible();
      expect(asks).toBe(1);

      // the source leaves the reader's snapshot (deleted — the single-user stack's form of a revoked view)
      rmSync(E2E_DOC);
      await sync(page);
      await page.goto(dialog);
      await expect(page.getByText("Ответ скрыт: часть его источников вам сейчас недоступна.")).toBeVisible();
      await expect(page.getByRole("region", { name: "Связи" })).toHaveCount(0);
      await expect(page.locator("main")).not.toContainText("E2E-M14-001");
      await expect(page.locator("main")).not.toContainText("Поток Альфа → Бета");
      expect(asks).toBe(1);
    } finally {
      writeFileSync(E2E_DOC, original);
      await sync(page);
    }
  });

  test("a passport follows the analysts' «Актуальность»: an outdated source turns its section historical", async ({ page }) => {
    const source = "DEMO-SRC-007";
    const view = (await (await page.request.get(`/api/documents/${source}/actuality`, { headers: HEADERS })).json()) as {
      revision: string;
      actuality: { version: number };
    };
    const openPassport = async () => {
      const result = await ask(page, "Объяснить связи", "Кто отправляет данные в Data Catalog?");
      const passport = result
        .getByRole("region", { name: "Паспорта — производное знание" })
        .locator("details")
        .filter({ hasText: "Data Catalog" })
        .first();
      await passport.locator("summary").click();
      return passport.getByRole("listitem").filter({ hasText: source }).first();
    };

    const before = await openPassport();
    await expect(before).not.toContainText("источник отмечен аналитиком как неактуальный");

    const put = (status: string, comment: string | null, version: number) =>
      page.request.put(`/api/documents/${source}/actuality`, {
        headers: HEADERS,
        data: { status, comment, revision: view.revision, expected_version: version },
      });
    const changed = await put("outdated", "E2E: источник устарел", view.actuality.version);
    expect(changed.ok(), await changed.text()).toBeTruthy();
    try {
      const after = await openPassport();
      await expect(after).toContainText("историческое");
      await expect(after).toContainText("источник отмечен аналитиком как неактуальный");
    } finally {
      const now = (await (await page.request.get(`/api/documents/${source}/actuality`, { headers: HEADERS })).json()) as {
        actuality: { version: number };
      };
      expect((await put("current", null, now.actuality.version)).ok()).toBeTruthy();
    }
  });

  test("compatibility: the ordinary assistant, an existing skill, voice dictation and the editor", async ({ page }) => {
    // the ordinary assistant: no skill → the ordinary answer, no workflow block
    await page.goto("/ask");
    const field = page.getByRole("textbox", { name: "Вопрос" });
    await field.fill("Как часто запускается поток ARIS → Catalog?");
    await field.press("Enter");
    await expect(page.locator(".answer__text").first()).toBeVisible({ timeout: 30_000 });
    await expect(page.getByRole("region", { name: "Результат ассистента" })).toHaveCount(0);

    // an existing M13 skill keeps its result
    const gaps = await ask(page, "Найти пробелы", "Каких правил не хватает для payload_text?");
    await expect(gaps.getByRole("region", { name: "Пробелы в доступной вам базе SKH" })).toContainText(
      "«нет здесь» не означает «нет в банке»",
    );

    // voice dictation (a scripted on-device fake, as in dictation.spec.ts): the text lands in the field, nothing is sent
    await page.addInitScript(() => {
      type Handler = ((event?: unknown) => void) | null;
      class FakeRecognition {
        lang = "";
        continuous = false;
        interimResults = true;
        maxAlternatives = 0;
        onstart: Handler = null;
        onaudiostart: Handler = null;
        onresult: Handler = null;
        onerror: Handler = null;
        onend: Handler = null;
        static available() {
          return Promise.resolve("available");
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
            const transcript = "Кто отправляет данные в Data Catalog";
            this.onresult?.({ resultIndex: 0, results: [Object.assign([{ transcript, confidence: 0.9 }], { isFinal: true })] });
            this.onend?.();
          }, 150);
        }
        abort() {
          setTimeout(() => this.onend?.(), 0);
        }
      }
      Object.defineProperty(FakeRecognition.prototype, "processLocally", { configurable: true, writable: true, value: false });
      Object.defineProperty(window, "SpeechRecognition", { configurable: true, writable: true, value: FakeRecognition });
    });
    let sent = 0;
    page.on("request", (request) => {
      if (request.method() === "POST" && /\/api\/assistant\/ask(\/stream)?$/.test(request.url())) sent += 1;
    });
    await page.goto("/ask");
    await chooseSkill(page, "Объяснить связи");
    await page.getByRole("button", { name: "Диктовать вопрос голосом" }).click();
    const recording = page.getByRole("group", { name: "Голосовой ввод" });
    await expect(recording).toContainText("Идёт запись");
    await page.waitForTimeout(600);
    await recording.getByRole("button", { name: "Завершить" }).click();
    const spoken = page.getByRole("textbox", { name: "Вопрос" });
    await expect(spoken).toHaveValue(/Кто отправляет данные в Data Catalog/);
    expect(sent).toBe(0);
    await spoken.press("Enter");
    const dictated = page.getByRole("region", { name: "Результат ассистента" }).last();
    await expect(links(dictated)).toContainText("подтверждена: объявлена в утверждённом документе", { timeout: 30_000 });
    expect(sent).toBe(1);

    // the editor opens an existing document in the same form as a new one
    await page.goto("/documents/DEMO-INT-001");
    await page.getByRole("link", { name: "Редактировать" }).click();
    await expect(page).toHaveURL(/\/documents\/DEMO-INT-001\/edit$/);
    await expect(page.getByRole("heading", { name: "Редактирование документа" })).toBeVisible();
    await expect(page.getByRole("textbox", { name: /^ID документа/ })).toHaveValue("DEMO-INT-001");
  });

  test("@mobile 390 px: a graph answer and a path fit the screen; the passport stays collapsed", async ({ page }) => {
    const result = await ask(page, "Объяснить связи", "Кто отправляет данные в Data Catalog?");
    await expect(links(result)).toContainText("подтверждена: объявлена в утверждённом документе");
    await expect(result.getByRole("region", { name: "Паспорта — производное знание" }).locator("details").first()).not.toHaveAttribute(
      "open",
      /.*/,
    );
    await noPageWideScroll(page);
    const path = links(await ask(page, "Объяснить связи", "Как данные из Альфа-учёт попадают в Бета-витрина?"));
    await expect(path).toContainText("показаны 3 из 4");
    await noPageWideScroll(page);
    await page.screenshot({ path: "test-results/m14-mobile-paths.png", fullPage: true });
  });
});

test.describe("M14 flags off (the same corpora)", () => {
  test.use({ baseURL: OFF_URL });

  test("the graph question keeps the M13 answer: no entity links, no derived flows, no passports", async ({ page }) => {
    const result = await ask(page, "Объяснить связи", "Кто отправляет данные в Data Catalog?");
    await expect(result).not.toContainText("подтверждена: объявлена в утверждённом документе");
    await expect(result).not.toContainText("Потоки данных — вывод сервера");
    await expect(result.getByRole("region", { name: "Паспорта — производное знание" })).toHaveCount(0);
    const profiles = await page.request.get("/api/semantic-profiles", { headers: HEADERS });
    expect(profiles.status()).toBe(503);
    expect(((await profiles.json()) as { code: string }).code).toBe("feature_disabled");
  });
});
