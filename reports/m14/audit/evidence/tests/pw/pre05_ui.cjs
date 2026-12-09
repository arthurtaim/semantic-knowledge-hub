const { chromium } = require("playwright");
(async () => {
  const OUT = "<audit-evidence>/tests/e2e-out/shots"; const res = [];
  const b = await chromium.launch(); const ctx = await b.newContext({ viewport: { width: 1360, height: 900 }, locale: "ru-RU" });
  const p = await ctx.newPage(); const errs = []; p.on("console", m => { if (m.type() === "error") errs.push(m.text()); });
  try {
    await p.goto("http://127.0.0.1:18201/proposals"); await p.waitForLoadState("networkidle");
    const t = await p.locator("main").innerText();
    res.push({ name: "list: neutral withheld message", ok: t.includes("Исходный документ черновика больше недоступен вам") });
    res.push({ name: "list: no hidden id/title", ok: !t.includes("DEMO-SEM-010") && !t.includes("Dependency Graph") });
    await p.screenshot({ path: OUT + "/pre05-drafts-list.png", fullPage: true });
    await p.goto("http://127.0.0.1:18201/proposals/d4b4bf6ed09745ed9d589af28ca3419f"); await p.waitForLoadState("networkidle");
    const d = await p.locator("main").innerText();
    res.push({ name: "detail: withheld, no id/title", ok: d.includes("недоступ") && !d.includes("DEMO-SEM-010") && !d.includes("Dependency Graph"), detail: d.slice(0, 400) });
    res.push({ name: "detail: no link to /documents/", ok: (await p.locator('a[href="/documents/"]').count()) === 0 });
    await p.screenshot({ path: OUT + "/pre05-draft-detail.png", fullPage: true });
  } catch (e) { res.push({ name: "EXCEPTION", ok: false, detail: String(e).slice(0, 800) }); }
  res.push({ name: "console errors", ok: errs.length === 0, detail: errs.slice(0, 3) });
  await b.close(); require("fs").writeFileSync(OUT + "/../pre05_ui_results.json", JSON.stringify(res, null, 1)); console.log(JSON.stringify(res, null, 1));
})();
