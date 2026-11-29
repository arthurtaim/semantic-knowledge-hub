import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { OnboardingItem } from "../api/types";
import { mockApi, renderRoutes } from "./helpers";
import { ROUTES, URL_BATCH, item, batch, detail, base, batchRoute } from "./onboardingFixtures";

/* M8 «Массовый импорт», audit DEF-15: «Повторить разбор» for files the server marks `retryable` — one file from its
 * inspector or the selected group — goes to POST …/reparse with each file's expected revision; stale and
 * not-retryable files are named; a re-parsed file is never preselected and no draft is created. */

afterEach(() => vi.restoreAllMocks());

const timeout = [{ severity: "error" as const, code: "analysis_timeout", message: "Разбор файла занял больше 20 с: файл исключён.", field: null }];
const failed = (id: string, name: string, revision: number, retryable = true): OnboardingItem =>
  item({ item_id: id, path: name, display_name: name, parse_status: "invalid", status: "invalid", proposed_operation: "skip", errors: 1, revision, retryable });
const OK = item({});
const F1 = failed("1111111111111111", "отчёт-1.pdf", 3);
const F2 = failed("2222222222222222", "отчёт-2.pdf", 5);
const DEAD = failed("3333333333333333", "битый.pdf", 1, false);
const parsedAgain = (f: OnboardingItem): OnboardingItem => ({ ...f, parse_status: "parsed", status: "parsed", proposed_operation: "create", errors: 0, retryable: false, revision: f.revision + 1 });
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("DEF-15 — «Повторить разбор»", () => {
  it("the selected retryable files go to /reparse with their revisions; a re-parsed file is not preselected; no draft", async () => {
    let current = batch([OK, F1, F2, DEAD]);
    const calls = mockApi([
      ...base,
      batchRoute(() => current),
      {
        method: "POST",
        path: /\/reparse$/,
        respond: () => {
          current = batch([OK, parsedAgain(F1), F2, DEAD]);
          return json(current);
        },
      },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    expect(await screen.findByRole("checkbox", { name: "Выбрать «битый.pdf»" })).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: "Выбрать «отчёт-1.pdf»" })).toBeEnabled();
    await userEvent.click(screen.getByRole("checkbox", { name: "Выбрать «profile.md»" }));
    await userEvent.click(screen.getByRole("button", { name: "Выбрать для повтора разбора (2)" }));
    expect(screen.getByText("Выбрано: 3 (к повтору разбора: 2)")).toBeInTheDocument();
    // a failed file never counts as a file for drafts
    expect(screen.getByRole("button", { name: "Проверить выбор (1)" })).toBeEnabled();
    const retry = screen.getByRole("button", { name: "Повторить разбор (2)" });
    await userEvent.click(retry);
    const status = await screen.findByText(/Разбор повторён: разобрано 1 из 2/);
    expect(status).toHaveTextContent("снова с ошибкой: «отчёт-2.pdf» — см. диагностику файла");
    expect(status).toHaveTextContent("Черновики не созданы");
    const posts = calls.filter((c) => c.method === "POST");
    expect(posts.map((c) => [c.url.replace(/.*\/batches\/[0-9a-f]+/, ""), c.body])).toEqual([
      ["/reparse", { item_ids: ["1111111111111111", "2222222222222222"], expected_revisions: { "1111111111111111": 3, "2222222222222222": 5 } }],
    ]);
    // nothing preselected: the re-parsed file is now selectable for drafts but not ticked
    expect(screen.getByRole("checkbox", { name: "Выбрать «отчёт-1.pdf»" })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Выбрать «profile.md»" })).toBeChecked();
    expect(screen.getByText("Выбрано: 1")).toBeInTheDocument();
    expect(retry).toHaveFocus();
  });

  it("a stale file and a file that cannot be retried are reported by name; the batch is reloaded", async () => {
    let answer = json({ code: "stale_revision", message: "Файл уже изменили: обновите страницу.", request_id: "t", details: { item_id: "1111111111111111", current_revision: 4 } }, 409);
    let gets = 0;
    mockApi([
      ...base,
      batchRoute(() => {
        gets += 1;
        return batch([OK, F1, F2]);
      }),
      { method: "POST", path: /\/reparse$/, respond: () => answer },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "Выбрать для повтора разбора (2)" }));
    await userEvent.click(screen.getByRole("button", { name: "Повторить разбор (2)" }));
    expect(await screen.findByText(/Разбор не повторён: «отчёт-1.pdf» уже изменили/)).toHaveTextContent("Список обновлён — повторите.");
    expect(gets).toBe(2);
    answer = json({ code: "item_not_retryable", message: "Повторить разбор этого файла нельзя…", request_id: "t", details: { item_id: "2222222222222222" } }, 422);
    await userEvent.click(screen.getByRole("button", { name: "Выбрать для повтора разбора (2)" }));
    await userEvent.click(screen.getByRole("button", { name: "Повторить разбор (2)" }));
    expect(await screen.findByText(/Повторить разбор «отчёт-2.pdf» нельзя/)).toHaveTextContent("Исправьте файл и загрузите его заново.");
    answer = json({ code: "onboarding_busy", message: "Сервер сейчас разбирает другие пакеты: повторите загрузку через минуту.", request_id: "t", details: { retryable: true } }, 503);
    await userEvent.click(screen.getByRole("button", { name: "Выбрать для повтора разбора (2)" }));
    await userEvent.click(screen.getByRole("button", { name: "Повторить разбор (2)" }));
    expect(await screen.findByText(/Сервер сейчас разбирает другие пакеты: повторите разбор через минуту/)).toBeInTheDocument();
  });

  it("one file from its inspector: parsed again, the panel reloads it and keeps focus", async () => {
    let current = batch([OK, F1]);
    let reparsed = false;
    let release: (() => void) | null = null;
    const calls = mockApi([
      ...base,
      batchRoute(() => current),
      {
        path: /\/items\/1111111111111111$/,
        // the panel's reload after the retry is held, to see what the panel shows meanwhile
        respond: () =>
          reparsed
            ? new Promise<Response>((resolve) => {
                release = () => resolve(json(detail({ ...parsedAgain(F1) })));
              })
            : json(detail({ ...F1, diagnostics: timeout, body_preview: "", preview_html: "" })),
      },
      {
        method: "POST",
        path: /\/reparse$/,
        respond: () => {
          current = batch([OK, parsedAgain(F1)]);
          reparsed = true;
          return json(current);
        },
      },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "отчёт-1.pdf" }));
    const panel = await screen.findByRole("region", { name: "Файл отчёт-1.pdf" });
    expect(within(panel).getByText(/Разбор файла занял больше 20 с/)).toBeInTheDocument();
    await userEvent.click(within(panel).getByRole("button", { name: "Повторить разбор" }));
    const outcome = await within(panel).findByText(/Разбор повторён: разобрано 1 из 1/);
    expect(calls.find((c) => c.url.endsWith("/reparse"))?.body).toEqual({ item_ids: ["1111111111111111"], expected_revisions: { "1111111111111111": 3 } });
    await waitFor(() => expect(release).not.toBeNull());
    expect(outcome).toBeInTheDocument(); // while the panel reloads, the outcome stays visible
    (release as (() => void) | null)?.(); // TS does not see the assignment made inside the mock
    expect(await within(panel).findByRole("button", { name: "Сохранить решения" })).toBeInTheDocument();
    expect(outcome).toBeInTheDocument(); // one status slot: the reload neither hides nor replaces the message
    await waitFor(() => expect(panel.contains(document.activeElement)).toBe(true));
    expect(within(panel).queryByRole("button", { name: "Повторить разбор" })).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Выбрать «отчёт-1.pdf»" })).not.toBeChecked();
  });

  it("a file the server does not mark retryable has no «Повторить разбор»", async () => {
    mockApi([...base, batchRoute(batch([DEAD])), { path: /\/items\/3333333333333333$/, body: detail({ ...DEAD, diagnostics: timeout }) }]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "битый.pdf" }));
    const panel = await screen.findByRole("region", { name: "Файл битый.pdf" });
    await within(panel).findByText(/Разбор файла занял/);
    expect(within(panel).queryByRole("button", { name: "Повторить разбор" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Повторить разбор \(/ })).not.toBeInTheDocument();
  });
});
