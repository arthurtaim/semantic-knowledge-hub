import { expect, test, type Locator, type Page } from "@playwright/test";

/*
 * The document editor's usability fixes on the offline demo stack (synthetic data, drafts only — nothing becomes
 * approved knowledge): «Описание» and «Причина / цель документа» are growing multi-line fields with «Развернуть»;
 * the Markdown workspace has «Текст» / «Текст и просмотр» / «Просмотр» with a draggable splitter and panes that
 * scroll on their own; «Развернуть редактор» covers the window; «Таблица» edits GFM tables in a dialog.
 * Untagged: desktop (1360 × 900). @mobile: a phone (Pixel 7).
 */

const LAYOUT_KEY = "skh.documentEditor.layout";

function unique(prefix: string): string {
  return `${prefix} ${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 90 + 10)}`;
}

/** «Пустой документ»: a title — and straight into the editor. */
async function startBlank(page: Page, title: string): Promise<Locator> {
  await page.goto("/documents/new");
  await expect(page.getByRole("heading", { level: 2, name: "Пустой документ" })).toBeVisible();
  await page.getByLabel(/^Название/).fill(title);
  await page.getByRole("button", { name: "Начать писать" }).click();
  const body = page.getByLabel(/^Текст в формате Markdown/);
  await expect(body).toHaveValue(`# ${title}\n\n`);
  return body;
}

async function box(locator: Locator) {
  const result = await locator.boundingBox();
  expect(result, "the element has a box").not.toBeNull();
  return result as { x: number; y: number; width: number; height: number };
}

async function setSelection(field: Locator, start: number, end = start): Promise<void> {
  await field.evaluate(
    (el: HTMLTextAreaElement, [s, e]) => {
      el.focus();
      el.setSelectionRange(s, e);
    },
    [start, end] as const,
  );
}

const selectionOf = (field: Locator) =>
  field.evaluate((el: HTMLTextAreaElement) => [el.selectionStart, el.selectionEnd] as [number, number]);

const views = (page: Page) => page.getByRole("group", { name: "Вид редактора" });

/** Picks a view the way a person does: a click on the visible segment (the radio itself is visually hidden). */
async function chooseView(page: Page, name: "Текст" | "Текст и просмотр" | "Просмотр"): Promise<void> {
  await views(page).locator(".segmented__option").filter({ hasText: new RegExp(`^${name}$`) }).click();
  await expect(views(page).getByRole("radio", { name, exact: true })).toBeChecked();
}
const preview = (page: Page) => page.locator(".authoring__preview");
const prose = (page: Page) => page.locator(".authoring__prose");

test("DE-01 long description and reason: multi-line, growing, opened in a large dialog and back with the caret", async ({ page }) => {
  await startBlank(page, unique("Длинные поля"));
  const summary = page.getByRole("textbox", { name: "Описание", exact: true });
  const reason = page.getByLabel(/^Причина \/ цель документа/);
  const startHeight = (await box(summary)).height;

  const longSummary = Array.from({ length: 18 }, (_, i) => `Предложение ${i + 1} описания витрины клиентских метрик.`).join(" ");
  await summary.fill(longSummary);
  await expect(summary).toHaveValue(longSummary);
  const grown = await box(summary);
  expect(grown.height).toBeGreaterThan(startHeight);
  // the field is as wide as its column and inside the window
  const column = await box(page.locator(".field", { has: summary }));
  expect(Math.abs(grown.width - column.width)).toBeLessThanOrEqual(1);
  expect(grown.x + grown.width).toBeLessThanOrEqual(1360);

  // longer than 12 lines: the height stops growing and the field scrolls inside itself
  const longReason = Array.from({ length: 30 }, (_, i) => `${i + 1}. Нужно описать источник, расписание и проверки качества.`).join("\n");
  await reason.fill(longReason);
  await expect(reason).toHaveValue(longReason);
  const metrics = await reason.evaluate((el: HTMLTextAreaElement) => ({
    height: el.getBoundingClientRect().height,
    scrollHeight: el.scrollHeight,
    clientHeight: el.clientHeight,
    overflowY: getComputedStyle(el).overflowY,
    resize: getComputedStyle(el).resize,
  }));
  expect(metrics.height).toBeLessThan(320);
  expect(metrics.scrollHeight).toBeGreaterThan(metrics.clientHeight);
  expect(metrics.overflowY).toBe("auto");
  expect(metrics.resize).toBe("vertical");

  // «Развернуть»: the same text, the caret where it was
  await setSelection(reason, 10, 25);
  await page.getByRole("button", { name: "Развернуть поле «Причина / цель документа»" }).click();
  const dialog = page.getByRole("dialog", { name: "Причина / цель документа" });
  await expect(dialog).toBeVisible();
  const dialogBox = await box(dialog);
  expect(dialogBox.width).toBeGreaterThan(1360 * 0.7);
  expect(dialogBox.height).toBeGreaterThan(900 * 0.6);
  const big = dialog.getByRole("textbox");
  await expect(big).toBeFocused();
  await expect(big).toHaveValue(longReason);
  expect(await selectionOf(big)).toEqual([10, 25]);

  await page.keyboard.press("End");
  await page.keyboard.type(" ДОБАВЛЕНО");
  const [caret] = await selectionOf(big);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(reason).toBeFocused();
  await expect(reason).toHaveValue(/ДОБАВЛЕНО/);
  expect(await selectionOf(reason)).toEqual([caret, caret]);
});

test("DE-02 three views keep the text and selection; the choice is remembered", async ({ page }) => {
  const body = await startBlank(page, unique("Три вида"));
  await body.fill("# Три вида\n\nПервый абзац текста.\n\nВторой абзац.\n");
  await expect(prose(page)).toContainText("Второй абзац");

  // 1360 px wide: side by side by default
  await expect(views(page).getByRole("radio", { name: "Текст и просмотр", exact: true })).toBeChecked();
  const source = await box(body);
  const side = await box(preview(page));
  expect(side.x).toBeGreaterThan(source.x + source.width);
  const panes = await box(page.locator(".authoring__panes"));

  await setSelection(body, 13, 18);
  await chooseView(page, "Текст");
  await expect(preview(page)).toBeHidden();
  await expect(body).toBeVisible();
  expect((await box(body)).width).toBeGreaterThan(panes.width * 0.95);

  await chooseView(page, "Просмотр");
  await expect(body).toBeHidden();
  await expect(prose(page)).toBeVisible();
  expect((await box(prose(page))).width).toBeGreaterThan(panes.width * 0.95);

  await chooseView(page, "Текст и просмотр");
  await expect(body).toBeVisible();
  await expect(body).toHaveValue("# Три вида\n\nПервый абзац текста.\n\nВторой абзац.\n");
  expect(await selectionOf(body)).toEqual([13, 18]);

  await chooseView(page, "Просмотр");
  expect(JSON.parse((await page.evaluate((key) => localStorage.getItem(key), LAYOUT_KEY)) ?? "{}")).toMatchObject({ mode: "preview" });
  // another editor in this browser opens in the remembered view
  const second = await page.context().newPage();
  await startBlank(second, unique("Запомненный вид"));
  await expect(views(second).getByRole("radio", { name: "Просмотр", exact: true })).toBeChecked();
  await expect(second.getByLabel(/^Текст в формате Markdown/)).toBeHidden();
  await second.close();
});

test("DE-03 dragging the splitter changes the widths of the panes", async ({ page }) => {
  const body = await startBlank(page, unique("Разделитель"));
  // the mouse works inside the window: bring the workspace up under the page toolbar
  await page.locator(".authoring__workspace").evaluate((el) => el.scrollIntoView({ block: "start" }));
  const splitter = page.getByRole("separator", { name: "Граница между текстом и просмотром" });
  await expect(splitter).toHaveAttribute("aria-valuenow", "50");
  const before = { source: (await box(body)).width, preview: (await box(preview(page))).width };
  expect(Math.abs(before.source - before.preview)).toBeLessThan(40);

  const handle = await box(splitter);
  const x = handle.x + handle.width / 2;
  const y = handle.y + handle.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x - 120, y, { steps: 4 });
  await page.mouse.move(x - 200, y + 150, { steps: 4 }); // the capture keeps the drag off the handle
  await page.mouse.up();
  const after = { source: (await box(body)).width, preview: (await box(preview(page))).width };
  expect(before.source - after.source).toBeGreaterThan(160);
  expect(before.source - after.source).toBeLessThan(240);
  expect(after.preview - before.preview).toBeGreaterThan(160);
  const dragged = Number(await splitter.getAttribute("aria-valuenow"));
  expect(dragged).toBeLessThan(35);
  expect(dragged).toBeGreaterThanOrEqual(20);

  // far beyond the left edge: clamped at 20 %
  await page.mouse.move(x - 200, y);
  await page.mouse.down();
  await page.mouse.move(0, y, { steps: 4 });
  await page.mouse.up();
  await expect(splitter).toHaveAttribute("aria-valuenow", "20");

  await splitter.focus();
  await page.keyboard.press("ArrowRight");
  await expect(splitter).toHaveAttribute("aria-valuenow", "25");
  await splitter.dblclick();
  await expect(splitter).toHaveAttribute("aria-valuenow", "50");
  expect(JSON.parse((await page.evaluate((key) => localStorage.getItem(key), LAYOUT_KEY)) ?? "{}")).toMatchObject({ ratio: 50 });
});

test("DE-04 the panes scroll independently; text wraps, a wide table and code scroll in their own box", async ({ page }) => {
  const body = await startBlank(page, unique("Прокрутка"));
  const lines = Array.from({ length: 120 }, (_, i) => `Абзац ${i + 1}: обычный текст, который переносится по словам.`).join("\n\n");
  const table =
    "| Колонка А | Колонка Б | Колонка В | Колонка Г | Колонка Д | Колонка Е | Колонка Ж |\n|---|---|---|---|---|---|---|\n| " +
    Array(7).fill("значение_без_пробелов_которое_не_переносится").join(" | ") +
    " |";
  const text = `# Прокрутка\n\n${"оченьдлинноесловобезпробелов".repeat(12)}\n\n${table}\n\n\`\`\`\n${"код ".repeat(80)}\n\`\`\`\n\n${lines}\n`;
  await body.fill(text);
  await expect(prose(page)).toContainText("Абзац 120");

  const panes = await box(page.locator(".authoring__panes"));
  expect(panes.height).toBeLessThanOrEqual(900);
  const scrollY = await page.evaluate(() => window.scrollY);
  const state = () =>
    page.evaluate(() => {
      const area = document.querySelector<HTMLTextAreaElement>("#doc-body") as HTMLTextAreaElement;
      const frame = document.querySelector<HTMLElement>(".authoring__prose") as HTMLElement;
      return { text: area.scrollTop, preview: frame.scrollTop, window: window.scrollY };
    });
  await body.evaluate((el: HTMLTextAreaElement) => {
    el.scrollTop = el.scrollHeight;
  });
  let now = await state();
  expect(now.text).toBeGreaterThan(500);
  expect(now.preview).toBe(0);
  expect(now.window).toBe(scrollY);
  await prose(page).evaluate((el) => {
    el.scrollTop = 700;
  });
  now = await state();
  expect(now.preview).toBeGreaterThan(500);
  expect(now.text).toBeGreaterThan(500);
  expect(now.window).toBe(scrollY);

  const widths = await page.evaluate(() => {
    const frame = document.querySelector<HTMLElement>(".authoring__prose") as HTMLElement;
    const tableEl = frame.querySelector("table") as HTMLElement;
    const pre = frame.querySelector("pre") as HTMLElement;
    return {
      frame: [frame.scrollWidth, frame.clientWidth],
      table: [tableEl.scrollWidth, tableEl.clientWidth],
      pre: [pre.scrollWidth, pre.clientWidth],
      page: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  expect(widths.frame[0]).toBeLessThanOrEqual((widths.frame[1] as number) + 1); // ordinary text wraps
  expect(widths.table[0]).toBeGreaterThan(widths.table[1] as number); // the table scrolls in its own box
  expect(widths.pre[0]).toBeGreaterThan(widths.pre[1] as number);
  expect(widths.page).toBeLessThanOrEqual(0);
});

test("DE-05 «Развернуть редактор» covers the window, keeps the text and returns with Esc", async ({ page }) => {
  const body = await startBlank(page, unique("Развёрнутый"));
  await body.fill("# Развёрнутый\n\nТекст до.\n");
  const workspace = page.locator(".authoring__workspace");
  await page.getByRole("button", { name: "Развернуть редактор" }).click();
  await expect(page.getByRole("dialog", { name: "Текст документа" })).toBeVisible();
  const covered = await box(workspace);
  expect(covered).toMatchObject({ x: 0, y: 0, width: 1360, height: 900 });
  const onTop = await page.evaluate(() =>
    [
      [10, 10],
      [10, 890],
      [1350, 450],
      [680, 30],
    ].every(([x, y]) => document.elementFromPoint(x as number, y as number)?.closest(".authoring__workspace") !== null),
  );
  expect(onTop).toBe(true);
  expect(await page.evaluate(() => getComputedStyle(document.documentElement).overflow)).toBe("hidden");
  await expect(page.getByRole("button", { name: "Свернуть редактор" })).toBeFocused();

  await setSelection(body, (await body.inputValue()).length);
  await page.keyboard.type("Набрано в развёрнутом виде.");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Текст документа" })).toHaveCount(0);
  expect((await box(workspace)).x).toBeGreaterThan(200); // back in the page, next to the sidebar
  await expect(body).toHaveValue("# Развёрнутый\n\nТекст до.\nНабрано в развёрнутом виде.");
  expect(await page.evaluate(() => getComputedStyle(document.documentElement).overflow)).not.toBe("hidden");
});

test("DE-06 a table built in the dialog is saved, survives a reload and opens again with its cells", async ({ page }) => {
  const title = unique("Таблица");
  const body = await startBlank(page, title);
  await setSelection(body, (await body.inputValue()).length);
  await page.getByRole("group", { name: "Форматирование Markdown" }).getByRole("button", { name: "Таблица" }).click();
  let dialog = page.getByRole("dialog", { name: "Новая таблица" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText(/Объединять ячейки нельзя/)).toBeVisible();
  const cell = (name: string) => dialog.getByRole("textbox", { name, exact: true });
  await expect(cell("Заголовок, столбец 1")).toBeFocused();
  for (const [name, value] of [
    ["Заголовок, столбец 1", "Поле"],
    ["Заголовок, столбец 2", "Тип"],
    ["Заголовок, столбец 3", "Описание"],
    ["Строка 1, столбец 1", "id"],
    ["Строка 1, столбец 2", "string"],
    ["Строка 1, столбец 3", "Ключ **записи**"],
    ["Строка 2, столбец 1", "a | b"],
    ["Строка 2, столбец 2", "int"],
    ["Строка 2, столбец 3", "Пример"],
  ] as const) {
    await cell(name).fill(value);
  }
  await cell("Строка 1, столбец 2").click();
  await dialog.getByRole("button", { name: "Столбец справа" }).click();
  await expect(cell("Строка 1, столбец 3")).toBeFocused();
  await cell("Заголовок, столбец 3").fill("Обязательное");
  await cell("Строка 1, столбец 3").fill("да");
  await dialog.getByRole("button", { name: "По центру" }).click();
  await expect(dialog.getByRole("button", { name: "По центру" })).toHaveAttribute("aria-pressed", "true");
  await dialog.getByRole("button", { name: "Вставить таблицу" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(body).toBeFocused();

  const written = await body.inputValue();
  expect(written).toContain("| Поле ");
  expect(written).toContain("a \\| b");
  expect(written).toMatch(/\| :-+: \|/);
  expect(written.startsWith(`# ${title}\n\n| Поле`)).toBe(true);
  await expect(prose(page).locator("table")).toContainText("Обязательное");
  await expect(prose(page).locator("table strong")).toHaveText("записи");

  await page.getByLabel(/^Причина \/ цель документа/).fill("E2E: таблица из диалога");
  await page.getByRole("button", { name: "Сохранить черновик" }).click();
  await expect(page).toHaveURL(/draft=[0-9a-f]{32}/);
  await expect(page.getByText(/Черновик сохранён в/)).toBeVisible();

  await page.reload();
  await expect(body).toHaveValue(written);
  await setSelection(body, written.indexOf("Ключ"));
  await page.getByRole("group", { name: "Форматирование Markdown" }).getByRole("button", { name: "Таблица" }).click();
  dialog = page.getByRole("dialog", { name: "Редактирование таблицы" });
  await expect(dialog).toBeVisible();
  await expect(cell("Заголовок, столбец 1")).toHaveValue("Поле");
  await expect(cell("Заголовок, столбец 3")).toHaveValue("Обязательное");
  await expect(cell("Заголовок, столбец 4")).toHaveValue("Описание");
  await expect(cell("Строка 1, столбец 4")).toHaveValue("Ключ **записи**");
  await expect(cell("Строка 2, столбец 1")).toHaveValue("a | b");
  await expect(cell("Строка 2, столбец 4")).toHaveValue("Пример");
  await cell("Строка 1, столбец 3").click();
  await expect(dialog.getByRole("button", { name: "По центру" })).toHaveAttribute("aria-pressed", "true");
  await cell("Строка 2, столбец 3").fill("нет");
  await dialog.getByRole("button", { name: "Обновить таблицу" }).click();
  await expect(dialog).toHaveCount(0);
  const updated = await body.inputValue();
  expect(updated).toContain("| нет ");
  expect(updated.match(/\| Поле/g)).toHaveLength(1); // the same table, updated in place
  expect(updated).toContain("Ключ **записи**");
});

test("@mobile DE-07 on a phone: full-width fields, no split, «Текст» / «Просмотр», a full-screen field dialog", async ({ page }) => {
  // a split remembered on a wide screen falls back to «Текст» here
  await page.goto("/documents/new");
  await page.evaluate((key) => localStorage.setItem(key, JSON.stringify({ mode: "split", ratio: 30 })), LAYOUT_KEY);
  const body = await startBlank(page, unique("Телефон"));
  const width = await page.evaluate(() => window.innerWidth);

  for (const field of [page.getByRole("textbox", { name: "Описание", exact: true }), page.getByLabel(/^Причина \/ цель документа/)]) {
    await field.fill("Длинный текст поля, который должен переноситься по ширине экрана телефона. ".repeat(6));
    const own = await box(field);
    const column = await box(page.locator(".field", { has: field }));
    expect(Math.abs(own.width - column.width)).toBeLessThanOrEqual(1);
    expect(own.x + own.width).toBeLessThanOrEqual(width);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);

  const radios = views(page).getByRole("radio");
  await expect(radios).toHaveCount(2);
  await expect(views(page).getByRole("radio", { name: "Текст и просмотр", exact: true })).toHaveCount(0);
  await expect(views(page).getByRole("radio", { name: "Текст", exact: true })).toBeChecked();
  await expect(page.getByRole("separator")).toHaveCount(0);

  await body.fill("# Телефон\n\nАбзац для просмотра.\n");
  await chooseView(page, "Просмотр");
  await expect(body).toBeHidden();
  await expect(prose(page)).toContainText("Абзац для просмотра");
  await chooseView(page, "Текст");
  await expect(body).toBeVisible();
  await expect(body).toHaveValue("# Телефон\n\nАбзац для просмотра.\n");

  await page.getByRole("button", { name: "Развернуть поле «Описание»" }).click();
  const dialog = page.getByRole("dialog", { name: "Описание" });
  await expect(dialog).toBeVisible();
  const full = await box(dialog);
  expect(full.width).toBeGreaterThanOrEqual(width - 1);
  await dialog.getByRole("button", { name: "Готово" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "Описание", exact: true })).toBeFocused();
});
