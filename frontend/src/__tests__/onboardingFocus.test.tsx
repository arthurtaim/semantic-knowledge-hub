import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderRoutes } from "./helpers";
import { BATCH, ROUTES, URL_BATCH, item, batch, detail, base, batchRoute } from "./onboardingFixtures";

/* M8 «Массовый импорт», audit DEF-12/13/14: created drafts keep their links after a reload (stored outcomes), focus
 * follows the inspector and every action, and risky markup is named to the reviewer. */

afterEach(() => vi.restoreAllMocks());

describe("DEF-12 — links to the created drafts survive a reload", () => {
  const created = item({ status: "draft_created", outcome: { state: "draft_created", proposal_id: "p7", document_id: "SEM-DOC-077", operation: "create", code: null, message: null } });
  const failed = item({
    item_id: "bbbbbbbbbbbbbbbb",
    path: "broken.md",
    display_name: "broken.md",
    status: "draft_failed",
    outcome: { state: "draft_failed", proposal_id: null, document_id: null, operation: "create", code: "draft_invalid", message: "Черновик не прошёл проверку полей: title." },
  });

  it("the row, the results block and the inspector link the draft from the stored outcome", async () => {
    mockApi([
      ...base,
      batchRoute(batch([created, failed], { state: "partially_confirmed" })),
      { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ status: "draft_created", outcome: created.outcome }) },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    const row = (await screen.findByRole("button", { name: "profile.md" })).closest("tr") as HTMLElement;
    expect(within(row).getByRole("link", { name: "черновик SEM-DOC-077" })).toHaveAttribute("href", "/proposals/p7");
    const results = screen.getByRole("region", { name: "Результат создания черновиков" });
    expect(within(results).getByRole("link", { name: "черновик SEM-DOC-077" })).toHaveAttribute("href", "/proposals/p7");
    expect(within(results).getByText("broken.md").closest("li")).toHaveTextContent("broken.md: не создан — Черновик не прошёл проверку полей: title.");
    // honest labels: a draft, not canonical knowledge
    expect(within(results).getByText(/в базе знаний они появятся после merge и синхронизации/)).toBeInTheDocument();
    await userEvent.click(within(row).getByRole("button", { name: "profile.md" }));
    const panel = await screen.findByRole("region", { name: "Файл profile.md" });
    expect(await within(panel).findByRole("link", { name: "черновик SEM-DOC-077" })).toHaveAttribute("href", "/proposals/p7");
  });

  it("a fresh confirm and the stored outcomes are listed once per file", async () => {
    const plain = item({});
    let current = batch([plain]);
    mockApi([
      ...base,
      batchRoute(() => current),
      { method: "POST", path: /\/preview$/, body: { batch_id: BATCH, revision: 1, fingerprint: "f".repeat(64), planned: [{ item_id: "aaaaaaaaaaaaaaaa", path: "profile.md", operation: "create", document_id: null, title: "T", template_id: "dataset", related_ids: [], errors: [] }], blocked: [], skipped: [], creates: 1, updates: 0, index_unchanged: true } },
      {
        method: "POST",
        path: /\/confirm$/,
        respond: () => {
          current = batch([created], { state: "confirmed" });
          return new Response(JSON.stringify({ batch_id: BATCH, state: "confirmed", outcomes: { aaaaaaaaaaaaaaaa: created.outcome }, created: 1, failed: 0, replayed: false }), { status: 200, headers: { "Content-Type": "application/json" } });
        },
      },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("checkbox", { name: "Выбрать «profile.md»" }));
    await userEvent.click(screen.getByRole("button", { name: "Проверить выбор (1)" }));
    await userEvent.click(await screen.findByRole("button", { name: "Создать черновики (1)" }));
    const results = await screen.findByRole("region", { name: "Результат создания черновиков" });
    await waitFor(() => expect(screen.getAllByRole("link", { name: "черновик SEM-DOC-077" })).toHaveLength(2)); // row + results
    expect(within(results).getAllByRole("link", { name: "черновик SEM-DOC-077" })).toHaveLength(1);
    expect(within(results).getByRole("status")).toHaveTextContent("Создано черновиков: 1.");
  });
});

describe("DEF-13 — focus follows the inspector and every action", () => {
  const three = [item({}), item({ item_id: "bbbbbbbbbbbbbbbb", path: "second.md", display_name: "second.md", revision: 4 })];

  it("opening a file moves focus into its inspector; «Закрыть» and Escape return it to the file's row", async () => {
    mockApi([...base, batchRoute(batch(three)), { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail() }]);
    renderRoutes(URL_BATCH, ROUTES);
    const open = await screen.findByRole("button", { name: "profile.md" });
    await userEvent.click(open);
    const panel = await screen.findByRole("region", { name: "Файл profile.md" });
    await waitFor(() => expect(panel.contains(document.activeElement)).toBe(true));
    await userEvent.click(within(panel).getByRole("button", { name: "Закрыть" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "profile.md" })).toHaveFocus());
    await userEvent.keyboard("{Enter}");
    const again = await screen.findByRole("region", { name: "Файл profile.md" });
    await waitFor(() => expect(again.contains(document.activeElement)).toBe(true));
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("region", { name: "Файл profile.md" })).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "profile.md" })).toHaveFocus();
  });

  it("after «Сохранить решения» focus stays on the inspector, never on <body>", async () => {
    let release: () => void = () => undefined;
    mockApi([
      ...base,
      batchRoute(batch(three)),
      { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail() },
      {
        method: "PATCH",
        path: /\/items\/aaaaaaaaaaaaaaaa$/,
        respond: () =>
          new Promise<Response>((resolve) => {
            release = () => resolve(new Response(JSON.stringify(detail({ revision: 2 })), { status: 200, headers: { "Content-Type": "application/json" } }));
          }),
      },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "profile.md" }));
    const panel = await screen.findByRole("region", { name: "Файл profile.md" });
    const save = await within(panel).findByRole("button", { name: "Сохранить решения" });
    await userEvent.click(save);
    expect(save).toHaveFocus(); // still focused while saving (busy is aria-disabled, not disabled)
    expect(save).toHaveAttribute("aria-disabled", "true");
    release();
    expect(await within(panel).findByText(/Решения сохранены/)).toBeInTheDocument();
    expect(save).toHaveFocus();
    expect(save).not.toHaveAttribute("aria-disabled", "true");
  });

  it("«Проверить выбор» → the plan, «Изменить выбор» → back, «Создать черновики» → the result", async () => {
    mockApi([
      ...base,
      batchRoute(batch(three)),
      { method: "POST", path: /\/preview$/, body: { batch_id: BATCH, revision: 1, fingerprint: "f".repeat(64), planned: [{ item_id: "aaaaaaaaaaaaaaaa", path: "profile.md", operation: "create", document_id: null, title: "T", template_id: "dataset", related_ids: [], errors: [] }], blocked: [], skipped: [], creates: 1, updates: 0, index_unchanged: true } },
      { method: "POST", path: /\/confirm$/, body: { batch_id: BATCH, state: "confirmed", outcomes: { aaaaaaaaaaaaaaaa: { state: "draft_created", proposal_id: "p1", document_id: "SEM-DOC-010", operation: "create", code: null, message: null } }, created: 1, failed: 0, replayed: false } },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("checkbox", { name: "Выбрать «profile.md»" }));
    await userEvent.click(screen.getByRole("button", { name: "Проверить выбор (1)" }));
    const plan = await screen.findByRole("region", { name: "План создания черновиков" });
    await waitFor(() => expect(plan).toHaveFocus());
    await userEvent.click(within(plan).getByRole("button", { name: "Изменить выбор" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Проверить выбор (1)" })).toHaveFocus());
    await userEvent.keyboard("{Enter}");
    const plan2 = await screen.findByRole("region", { name: "План создания черновиков" });
    await userEvent.click(within(plan2).getByRole("button", { name: "Создать черновики (1)" }));
    const results = await screen.findByRole("region", { name: "Результат создания черновиков" });
    await waitFor(() => expect(results).toHaveFocus());
  });

  it("«Снять выбор» and the cancel confirmation keep focus on a sensible control", async () => {
    mockApi([...base, batchRoute(batch(three))]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "Выбрать готовые (2)" }));
    await userEvent.click(screen.getByRole("button", { name: "Снять выбор" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Выбрать готовые (2)" })).toHaveFocus());
    await userEvent.click(screen.getByRole("button", { name: "Отменить пакет…" }));
    const keep = await screen.findByRole("button", { name: "Не отменять" });
    await waitFor(() => expect(keep).toHaveFocus());
    expect(screen.getByRole("group", { name: /Отменить пакет\?/ })).toBeInTheDocument();
    await userEvent.click(keep);
    await waitFor(() => expect(screen.getByRole("button", { name: "Отменить пакет…" })).toHaveFocus());
  });

  it("works with 100 Cyrillic file names: the last file's inspector gets focus at once", async () => {
    const many = Array.from({ length: 100 }, (_, n) => item({ item_id: n.toString(16).padStart(16, "0"), path: `документ-${String(n + 1).padStart(3, "0")}.md`, display_name: `документ-${String(n + 1).padStart(3, "0")}.md` }));
    mockApi([...base, batchRoute(batch(many)), { path: /\/items\/[0-9a-f]{16}$/, body: detail({ ...many[99], path: "документ-100.md", display_name: "документ-100.md" }) }]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "документ-100.md" }));
    const panel = await screen.findByRole("region", { name: "Файл документ-100.md" });
    await waitFor(() => expect(panel.contains(document.activeElement)).toBe(true));
    await userEvent.tab();
    expect(panel.contains(document.activeElement)).toBe(true); // the next Tab is inside the inspector, not row 1
  });
});

describe("DEF-14 — risky markup is named to the reviewer", () => {
  const RISKY = "# Риск\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(2)>\n\n[x](javascript:alert(3))\n\n<iframe src=\"x\"></iframe>\n";

  it("(older backend without `risky_markup`) the inspector scans the text: neutralised in the preview, kept in the draft", async () => {
    mockApi([...base, batchRoute(batch([item({ path: "risk.md", display_name: "risk.md" })])), { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ path: "risk.md", display_name: "risk.md", body_preview: RISKY, preview_html: "<h1>Риск</h1><p>x</p>" }) }]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "risk.md" }));
    const panel = await screen.findByRole("region", { name: "Файл risk.md" });
    const notice = await within(panel).findByRole("note", { name: "Опасная разметка" });
    expect(notice).toHaveClass("notice");
    expect(notice).toHaveTextContent(/скрипты/);
    expect(notice).toHaveTextContent(/обработчики событий/);
    expect(notice).toHaveTextContent(/javascript:/);
    expect(notice).toHaveTextContent(/встроенные фреймы/);
    expect(notice).toHaveTextContent(/В предпросмотре она обезврежена и не выполняется/);
    expect(notice).toHaveTextContent(/в черновик текст файла попадёт как есть/);
  });

  it("plain text gets no warning, and a server diagnostic of the same kind is not repeated", async () => {
    mockApi([
      ...base,
      batchRoute(batch([item({}), item({ item_id: "bbbbbbbbbbbbbbbb", path: "risk.md", display_name: "risk.md" })])),
      { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ body_preview: "Таблица: a < b и b > c, без разметки." }) },
      { path: /\/items\/bbbbbbbbbbbbbbbb$/, body: detail({ path: "risk.md", display_name: "risk.md", body_preview: RISKY, diagnostics: [{ severity: "warning", code: "risky_markup", message: "В файле есть скрипт.", field: null }] }) },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "profile.md" }));
    const panel = await screen.findByRole("region", { name: "Файл profile.md" });
    await within(panel).findByRole("button", { name: "Сохранить решения" });
    expect(within(panel).queryByRole("note", { name: "Опасная разметка" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "risk.md" }));
    const risky = await screen.findByRole("region", { name: "Файл risk.md" });
    expect(await within(risky).findByText(/В файле есть скрипт/)).toBeInTheDocument();
    expect(within(risky).queryByRole("note", { name: "Опасная разметка" })).not.toBeInTheDocument();
  });

  const SERVER_MESSAGE = "В файле опасная разметка: <script>. В предпросмотре она обезврежена (показана как текст или удалена), но останется в тексте черновика — проверьте файл перед импортом.";

  it("the row marks a file the server flags `risky_markup`; the inspector shows the server diagnostic, not a second notice", async () => {
    mockApi([
      ...base,
      batchRoute(batch([item({ path: "risk.md", display_name: "risk.md", warnings: 1, risky_markup: true }), item({ item_id: "bbbbbbbbbbbbbbbb", path: "clean.md", display_name: "clean.md", risky_markup: false })])),
      { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ path: "risk.md", display_name: "risk.md", risky_markup: true, body_preview: RISKY, diagnostics: [{ severity: "warning", code: "risky_markup", message: SERVER_MESSAGE, field: null }] }) },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    const row = (await screen.findByRole("button", { name: "risk.md" })).closest("tr") as HTMLElement;
    expect(within(row).getByText("опасная разметка")).toHaveClass("onb-risky");
    expect(within(row).getByText(/1 предупреждение/)).toBeInTheDocument();
    const clean = screen.getByRole("button", { name: "clean.md" }).closest("tr") as HTMLElement;
    expect(within(clean).queryByText("опасная разметка")).not.toBeInTheDocument();
    await userEvent.click(within(row).getByRole("button", { name: "risk.md" }));
    const panel = await screen.findByRole("region", { name: "Файл risk.md" });
    expect(await within(panel).findByText(/останется в тексте черновика/)).toBeInTheDocument();
    expect(within(panel).queryByRole("note", { name: "Опасная разметка" })).not.toBeInTheDocument();
  });

  it("`risky_markup: false` from the server (whole text checked) wins over the client scan of the preview", async () => {
    mockApi([
      ...base,
      batchRoute(batch([item({ path: "risk.md", display_name: "risk.md", risky_markup: false })])),
      { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ path: "risk.md", display_name: "risk.md", risky_markup: false, body_preview: "Пример кода: `<b>жирный</b>`." }) },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "risk.md" }));
    const panel = await screen.findByRole("region", { name: "Файл risk.md" });
    await within(panel).findByRole("button", { name: "Сохранить решения" });
    expect(within(panel).queryByRole("note", { name: "Опасная разметка" })).not.toBeInTheDocument();
    expect(screen.queryByText("опасная разметка")).not.toBeInTheDocument();
  });
});
