import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { OnboardingItem } from "../api/types";
import { mockApi, renderRoutes } from "./helpers";
import { ROUTES, URL_BATCH, item, batch, detail, base, batchRoute } from "./onboardingFixtures";

/* M8 «Массовый импорт», audit DEF-15: a template for the group and exclusion of the group are the ordinary per-file
 * PATCH with each file's revision — stale files are reported, UPDATE files keep their fields, nothing is created. */

afterEach(() => vi.restoreAllMocks());

describe("DEF-15 — bulk operations over the selected files", () => {
  const files = [
    item({}),
    item({ item_id: "bbbbbbbbbbbbbbbb", path: "второй.md", display_name: "второй.md", revision: 3 }),
    item({ item_id: "cccccccccccccccc", path: "update.md", display_name: "update.md", proposed_operation: "update", revision: 2, existing_doc: { document_id: "SEM-STD-001", title: "Стандарт", revision: "r1", status: "approved" } }),
  ];

  it("a template for the group: one PATCH per file with its own revision; UPDATE and stale files are reported, nothing is created", async () => {
    let gets = 0;
    const calls = mockApi([
      ...base,
      batchRoute(() => {
        gets += 1;
        return batch(files);
      }),
      { method: "PATCH", path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ template_id: "glossary", revision: 2 }) },
      { method: "PATCH", path: /\/items\/bbbbbbbbbbbbbbbb$/, status: 409, body: { code: "stale_revision", message: "Файл уже изменили в другой вкладке: обновите страницу.", request_id: "t" } },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "Выбрать готовые (3)" }));
    const group = screen.getByRole("group", { name: "Действия с выбранными файлами" });
    await userEvent.selectOptions(within(group).getByLabelText("Шаблон для выбранных"), "glossary");
    const apply = within(group).getByRole("button", { name: "Назначить шаблон (3)" });
    await userEvent.click(apply);
    const status = await screen.findByText(/Шаблон «Глоссарий» назначен: 1 файлу/);
    expect(status).toHaveTextContent("пропущено (изменение существующего документа): 1");
    expect(status).toHaveTextContent("не изменено: 1 — второй.md: Файл уже изменили в другой вкладке");
    const patches = calls.filter((c) => c.method === "PATCH");
    expect(patches.map((c) => [c.url.slice(-16), c.body])).toEqual([
      ["aaaaaaaaaaaaaaaa", { expected_revision: 1, fields: { template_id: "glossary" } }],
      ["bbbbbbbbbbbbbbbb", { expected_revision: 3, fields: { template_id: "glossary" } }],
    ]);
    expect(calls.some((c) => /\/(confirm|preview)$/.test(c.url))).toBe(false);
    await waitFor(() => expect(gets).toBe(2)); // the batch is reloaded once after the group
    expect(apply).toHaveFocus();
  });

  it("exclude the selected files: excluded files leave the selection after the reload", async () => {
    let current = batch(files);
    const calls = mockApi([
      ...base,
      batchRoute(() => current),
      {
        method: "PATCH",
        path: /\/items\/[0-9a-f]{16}$/,
        respond: () => {
          current = batch(files.map((f) => ({ ...f, excluded: true, status: "skipped" as const, revision: f.revision + 1 })));
          return new Response(JSON.stringify(detail({ excluded: true })), { status: 200, headers: { "Content-Type": "application/json" } });
        },
      },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("checkbox", { name: "Выбрать «profile.md»" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Выбрать «второй.md»" }));
    await userEvent.click(screen.getByRole("button", { name: "Исключить выбранные (2)" }));
    expect(await screen.findByText(/Исключено из импорта: 2 файла/)).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "PATCH").map((c) => c.body)).toEqual([
      { expected_revision: 1, excluded: true },
      { expected_revision: 3, excluded: true },
    ]);
    await waitFor(() => expect(screen.getByText("Выбрано: 0")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Исключить выбранные (0)" })).toHaveAttribute("aria-disabled", "true");
  });

  it("an open inspector of a changed file reloads it (its revision moved), keeping focus on the bulk button", async () => {
    let revision = 1;
    const calls = mockApi([
      ...base,
      batchRoute(() => batch([item({ revision }), files[1] as OnboardingItem])),
      { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: () => detail({ revision }) },
      {
        method: "PATCH",
        path: /\/items\/[0-9a-f]{16}$/,
        respond: () => {
          revision = 2;
          return new Response(JSON.stringify(detail({ revision: 2 })), { status: 200, headers: { "Content-Type": "application/json" } });
        },
      },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "profile.md" }));
    const panel = await screen.findByRole("region", { name: "Файл profile.md" });
    await within(panel).findByRole("button", { name: "Сохранить решения" });
    await userEvent.click(screen.getByRole("checkbox", { name: "Выбрать «profile.md»" }));
    await userEvent.selectOptions(screen.getByLabelText("Шаблон для выбранных"), "glossary");
    const apply = screen.getByRole("button", { name: "Назначить шаблон (1)" });
    await userEvent.click(apply);
    await screen.findByText(/Шаблон «Глоссарий» назначен: 1 файлу/);
    await waitFor(() => expect(calls.filter((c) => c.method === "GET" && /\/items\/aaaaaaaaaaaaaaaa$/.test(c.url))).toHaveLength(2));
    await within(screen.getByRole("region", { name: "Файл profile.md" })).findByRole("button", { name: "Сохранить решения" });
    expect(apply).toHaveFocus();
  });

  it("a 100-file group is applied file by file with progress", async () => {
    const many = Array.from({ length: 100 }, (_, n) => item({ item_id: n.toString(16).padStart(16, "0"), path: `файл-${n + 1}.md`, display_name: `файл-${n + 1}.md`, revision: n + 1 }));
    const calls = mockApi([...base, batchRoute(batch(many)), { method: "PATCH", path: /\/items\/[0-9a-f]{16}$/, body: detail() }]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "Выбрать готовые (100)" }));
    await userEvent.selectOptions(screen.getByLabelText("Шаблон для выбранных"), "dataset");
    await userEvent.click(screen.getByRole("button", { name: "Назначить шаблон (100)" }));
    expect(await screen.findByText(/Шаблон «Датасет» назначен: 100 файлам/)).toBeInTheDocument();
    const patches = calls.filter((c) => c.method === "PATCH");
    expect(patches).toHaveLength(100);
    expect((patches[99]?.body as { expected_revision: number }).expected_revision).toBe(100);
  });
});
