import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderRoutes } from "./helpers";
import { ROUTES, URL_BATCH, item, batch, base, batchRoute, detail } from "./onboardingFixtures";

/* M8 «Массовый импорт», audit DEF-51 (M8 part): numbers agree with their nouns, every batch state reads as a sentence,
 * and «Принять» says that the value still has to be saved. */

afterEach(() => vi.restoreAllMocks());

describe("DEF-51 (M8) — Russian wording", () => {
  it("recent batches and row remarks agree with their numbers", async () => {
    mockApi([
      ...base.filter((r) => String(r.path) !== String(/\/api\/onboarding\/batches$/)),
      {
        path: /\/api\/onboarding\/batches$/,
        body: [
          { batch_id: "1".repeat(32), state: "parsed", created_at: "2026-11-28T10:00:00Z", expires_at: "2026-12-01T10:00:00Z", file_count: 2, counts: {} },
          { batch_id: "2".repeat(32), state: "confirmed", created_at: "2026-11-28T11:00:00Z", expires_at: "2026-12-01T10:00:00Z", file_count: 21, counts: {} },
          { batch_id: "3".repeat(32), state: "review", created_at: "2026-11-28T12:00:00Z", expires_at: "2026-12-01T10:00:00Z", file_count: 5, counts: {} },
        ],
      },
    ]);
    renderRoutes("/documents/onboarding", ROUTES);
    expect(await screen.findByText(/— 2 файла, разобран$/)).toBeInTheDocument();
    expect(screen.getByText(/— 21 файл, черновики созданы$/)).toBeInTheDocument();
    expect(screen.getByText(/— 5 файлов, на проверке$/)).toBeInTheDocument();
  });

  it("the batch summary is a sentence for every state; remarks are «1 ошибка, 2 предупреждения»", async () => {
    mockApi([...base, batchRoute(batch([item({ errors: 1, warnings: 2 }), item({ item_id: "bbbbbbbbbbbbbbbb", display_name: "b.md", path: "b.md", warnings: 5 })], { state: "confirmed" }))]);
    renderRoutes(URL_BATCH, ROUTES);
    expect(await screen.findByText(/Черновики по пакету созданы\. Пакет хранится до/)).toBeInTheDocument();
    expect(screen.queryByText(/Пакет черновики/)).not.toBeInTheDocument();
    expect(screen.getByText("1 ошибка, 2 предупреждения")).toBeInTheDocument();
    expect(screen.getByText("5 предупреждений")).toBeInTheDocument();
  });

  it("an expired batch reads as a sentence", async () => {
    mockApi([...base, batchRoute(batch([item({})], { state: "expired" }))]);
    renderRoutes(URL_BATCH, ROUTES);
    expect(await screen.findByText("Пакет закрыт — срок хранения истёк: изменить его нельзя.")).toBeInTheDocument();
    expect(screen.queryByText(/Пакет срок/)).not.toBeInTheDocument();
  });

  it("«Принять» says the accepted suggestion is only in the form until «Сохранить решения»", async () => {
    const suggestion = { field: "owner", value: "data-team", origin: "model" as const, confidence: 0.6, evidence: [], needs_review: true, note: "" };
    mockApi([...base, batchRoute(batch([item({})])), { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ fields: [suggestion] }) }]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "profile.md" }));
    const panel = await screen.findByRole("region", { name: "Файл profile.md" });
    await userEvent.click(await within(panel).findByRole("button", { name: "Принять" }));
    expect(within(panel).getByRole("status")).toHaveTextContent("Значение подставлено в поле «Владелец»: нажмите «Сохранить решения», чтобы записать его.");
  });
});
