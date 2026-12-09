// Auditor's one-shot Playwright drive of the M14 UI on the auditor's own offline stack (:18201 -> :18200).
const { chromium } = require("playwright");
const OUT = process.argv[2];
const BASE = "http://127.0.0.1:18201";
const results = [];
function check(name, ok, detail) { results.push({ name, ok: !!ok, detail: detail ?? null }); }

async function ask(page, question) {
  await page.goto(BASE + "/ask");
  await page.getByRole("button", { name: "Навык", exact: true }).click();
  await page.getByRole("option", { name: /Объяснить связи/ }).click();
  const field = page.getByRole("textbox", { name: "Вопрос" });
  await field.fill(question);
  await field.press("Enter");
  const result = page.getByRole("region", { name: "Результат ассистента" }).last();
  await result.waitFor({ state: "visible", timeout: 30000 });
  return result;
}

(async () => {
  const browser = await chromium.launch();
  try {
    // --- desktop: one entity -> links with eligibility, declaring docs, data direction, derived flows, profiles
    const ctx = await browser.newContext({ viewport: { width: 1360, height: 900 }, locale: "ru-RU" });
    const page = await ctx.newPage();
    const consoleErrors = [];
    page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
    const r1 = await ask(page, "Кто отправляет данные в Data Catalog?");
    const links = r1.getByRole("region", { name: "Связи" });
    await links.waitFor({ timeout: 15000 });
    const linksText = await links.innerText();
    check("links: eligibility label (RU)", linksText.includes("подтверждена: объявлена в утверждённом документе"));
    check("links: declaring document link", (await links.getByRole("link", { name: "DEMO-INT-001" }).first().getAttribute("href")) === "/documents/DEMO-INT-001");
    check("links: data direction S -> I", linksText.includes("данные: «ARIS» → «ARIS → Catalog»"), linksText.slice(0, 400));
    check("links: derived flows labelled as server conclusion", linksText.includes("Потоки данных — вывод сервера из двух объявленных связей"));
    check("links: derived flow ARIS -> INT -> Catalog", linksText.includes("«ARIS» → «ARIS → Catalog» → «Data Catalog»"));
    check("links: no raw eligibility code", !/declared_unapproved|historical|verified/.test(linksText));
    const prof = r1.getByRole("region", { name: "Паспорта — производное знание" });
    const profVisible = await prof.count();
    check("profiles: section present", profVisible > 0);
    if (profVisible) {
      const pt = await prof.innerText();
      check("profiles: labelled not evidence", pt.includes("не доказательство и не цитата"));
      const details = prof.locator("details").first();
      check("profiles: collapsed by default", (await details.getAttribute("open")) === null);
    }
    await r1.screenshot({ path: `${OUT}/desktop-one-entity.png` });
    await links.screenshot({ path: `${OUT}/desktop-links-region.png` });

    // follow a declaring-document link (T51 «переход к цитате/документу»)
    await links.getByRole("link", { name: "DEMO-INT-001" }).first().click();
    await page.waitForURL(/\/documents\/DEMO-INT-001/, { timeout: 15000 });
    check("links: declaring-document link navigates", /\/documents\/DEMO-INT-001/.test(page.url()), page.url());
    await page.screenshot({ path: `${OUT}/desktop-declaring-doc.png` });

    // --- desktop: two entities -> numbered path, «не причинность»
    const r2 = await ask(page, "Как данные из ARIS попадают в Catalog?");
    const l2 = r2.getByRole("region", { name: "Связи" });
    await l2.waitFor({ timeout: 15000 });
    const t2 = await l2.innerText();
    check("path: numbered heading, not causality", t2.includes("Путь 1 — цепочка объявленных связей, не причинность"), t2.slice(0, 300));
    await r2.screenshot({ path: `${OUT}/desktop-path.png` });

    // --- desktop: exclusive scope -> out-of-scope counter
    const r3 = await ask(page, "Кто отправляет данные в Data Catalog? Ответь только по DEMO-INT-004.");
    const l3 = r3.getByRole("region", { name: "Связи" });
    await l3.waitFor({ timeout: 15000 });
    const t3 = await l3.innerText();
    check("scope: out-of-scope counter shown", /Вне заданной рамки документов не показано: \d+/.test(t3), t3.slice(-300));
    await l3.screenshot({ path: `${OUT}/desktop-out-of-scope.png` });
    check("console: no errors", consoleErrors.length === 0, consoleErrors.slice(0, 5));
    await ctx.close();

    // --- mobile 390 px
    const mctx = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, locale: "ru-RU" });
    const mpage = await mctx.newPage();
    const m1 = await ask(mpage, "Кто отправляет данные в Data Catalog?");
    await m1.getByRole("region", { name: "Связи" }).waitFor({ timeout: 15000 });
    const overflow = await mpage.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    check("mobile: no page-wide horizontal scroll", overflow <= 1, { overflow });
    await mpage.screenshot({ path: `${OUT}/mobile-one-entity.png`, fullPage: true });
    await mctx.close();
  } catch (e) {
    results.push({ name: "EXCEPTION", ok: false, detail: String(e && e.stack || e).slice(0, 1500) });
  } finally {
    await browser.close();
    require("fs").writeFileSync(`${OUT}/ui_results.json`, JSON.stringify(results, null, 1));
    console.log(JSON.stringify(results, null, 1));
  }
})();
