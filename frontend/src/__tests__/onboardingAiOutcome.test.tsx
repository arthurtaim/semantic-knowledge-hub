import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { OnboardingAiUsage, OnboardingSuggestOutcome } from "../api/types";
import { mockApi, renderRoutes } from "./helpers";
import { ROUTES, URL_BATCH, item, batch, base, batchRoute } from "./onboardingFixtures";

/* M8 «Подсказки ИИ для выбранных» (Greenfield diagnosis 2026-12-11): the message says what really happened — files
 * done, already done, failed and not sent, summed over the portions of 10; a provider stop (rate limit, authorization,
 * unavailable) ends the run: the next portion is never sent, and the reason says it can be continued later. */

afterEach(() => vi.restoreAllMocks());

const FILES = Array.from({ length: 12 }, (_, n) =>
  item({ item_id: (n + 1).toString(16).padStart(16, "0"), path: `packet_${n + 1}.md`, display_name: `packet_${n + 1}.md` }),
);
const STOP = "Лимит запросов модели исчерпан. Обработка остановлена: следующие файлы модели не отправлялись. Продолжите позже — файлы с готовыми подсказками повторно не отправляются.";
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const answer = (outcome: Partial<OnboardingSuggestOutcome>, usage: OnboardingAiUsage) => ({
  batch_id: "x",
  revision: 2,
  states: {},
  note: null,
  outcome: { done: 0, already_done: 0, failed: 0, not_sent: 0, calls: 0, stop_code: null, reason: null, ...outcome },
  usage,
});

function stage(answers: ReturnType<typeof answer>[]) {
  const calls = mockApi([
    ...base,
    batchRoute(batch(FILES, { ai_available: true })),
    { method: "POST", path: /\/suggest$/, respond: () => json(answers.shift()) },
  ]);
  return () => calls.filter((c) => c.method === "POST" && c.url.endsWith("/suggest"));
}

async function suggestAll() {
  renderRoutes(URL_BATCH, ROUTES);
  await userEvent.click(await screen.findByRole("button", { name: "Выбрать готовые (12)" }));
  await userEvent.click(screen.getByRole("button", { name: "Подсказки ИИ для выбранных" }));
}

describe("«Подсказки ИИ для выбранных» — the real result", () => {
  it("a rate limit in the first portion stops the run: the second portion is never sent, the counts are honest", async () => {
    const posts = stage([
      answer(
        { done: 3, failed: 1, not_sent: 6, calls: 4, stop_code: "ai_rate_limited", reason: STOP },
        { documents_done: 3, documents_limit: 100, calls: 4, failures: 1, retries: 0 },
      ),
    ]);
    await suggestAll();
    const status = await screen.findByText(/Подсказки ИИ, выбрано 12:/);
    expect(status).toHaveTextContent("Подсказки ИИ, выбрано 12: готово 3, ошибка 1, не отправлено 8.");
    expect(status).toHaveTextContent(STOP);
    expect(status).toHaveTextContent("Лимит пакета: 3 из 100; вызовов модели 4, с ошибкой 1, повторных 0.");
    expect(status).not.toHaveTextContent("готовы:");
    expect(posts()).toHaveLength(1);
    expect((posts()[0]?.body as { item_ids: string[] }).item_ids).toHaveLength(10);
  });

  it("an error of one file does not stop the run; files done earlier are named, not sent again", async () => {
    const posts = stage([
      answer({ done: 8, already_done: 2, calls: 8 }, { documents_done: 10, documents_limit: 100, calls: 12, failures: 2, retries: 2 }),
      answer({ done: 1, failed: 1, calls: 2 }, { documents_done: 11, documents_limit: 100, calls: 14, failures: 3, retries: 2 }),
    ]);
    await suggestAll();
    const status = await screen.findByText(/Подсказки ИИ, выбрано 12:/);
    expect(status).toHaveTextContent(
      "Подсказки ИИ, выбрано 12: готово 9, уже были готовы 2 (повторно не отправлялись), ошибка 1.",
    );
    expect(status).toHaveTextContent("Для файлов с ошибкой остаются подсказки по правилам; их можно отправить модели ещё раз.");
    expect(status).toHaveTextContent("Лимит пакета: 11 из 100; вызовов модели 14, с ошибкой 3, повторных 2.");
    expect(posts()).toHaveLength(2);
  });

  it("every file answered: done, and nothing about errors", async () => {
    stage([
      answer({ done: 10, calls: 10 }, { documents_done: 10, documents_limit: 100, calls: 10, failures: 0, retries: 0 }),
      answer({ done: 2, calls: 2 }, { documents_done: 12, documents_limit: 100, calls: 12, failures: 0, retries: 0 }),
    ]);
    await suggestAll();
    const status = await screen.findByText(/Подсказки ИИ, выбрано 12:/);
    expect(status).toHaveTextContent("Подсказки ИИ, выбрано 12: готово 12. Откройте файл, чтобы принять нужные.");
    expect(status).not.toHaveTextContent(/ошибка \d|Для файлов с ошибкой|не отправлено/);
    expect(status).toHaveTextContent("Лимит пакета: 12 из 100; вызовов модели 12, с ошибкой 0, повторных 0.");
  });
});
