import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AskResponse, AskStreamEvent } from "../api/types";
import { AskPage } from "../pages/AskPage";
import { supportedAnswer } from "./fixtures";
import { mockApi, ndjsonStream, renderAt, type MockRoute, type RecordedCall } from "./helpers";
import { budgetAnswer, coauthorAnswer, draftAnswer, gapsAnswer, graphAnswer, m13Skills, researchAnswer, staleAnswer } from "./m13Fixtures";

/* M13-A6: the workflow of an M13 skill in the dialog — what was done (stages), what was found (verified quotes,
   comparison, gaps, outline, links), what was checked and what not, and how — the assistant's result, never
   approved knowledge (docs/M13_AI_ASSISTANT.md §6). */

const STREAM = "/api/assistant/ask/stream";
const posts = (calls: RecordedCall[]) => calls.filter((c) => c.method === "POST" && c.url === STREAM);

function answerRoute(response: AskResponse): MockRoute {
  return {
    method: "POST",
    path: STREAM,
    respond: (init) => {
      const stream = ndjsonStream();
      const result = stream.respond(init);
      stream.push({ type: "final", response } satisfies AskStreamEvent);
      stream.close();
      return result;
    },
  };
}

async function ask(question: string) {
  await userEvent.type(screen.getByLabelText("Вопрос"), question);
  await userEvent.click(screen.getByRole("button", { name: "Отправить" }));
}

async function showAnswer(response: AskResponse, routes: MockRoute[] = []) {
  const calls = mockApi([answerRoute(response), ...routes]);
  renderAt("/ask", "/ask", <AskPage />);
  await ask("Каких правил не хватает для payload_text?");
  const result = await screen.findByRole("region", { name: "Результат ассистента" });
  return { calls, result };
}

describe("M13 workflow in the dialog", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows the steps of the workflow as a track: done, current, then the quote check", async () => {
    const stream = ndjsonStream();
    mockApi([{ method: "POST", path: STREAM, respond: (init) => stream.respond(init) }]);
    renderAt("/ask", "/ask", <AskPage />);
    await ask("Каких правил не хватает для payload_text?");
    stream.push(
      { type: "status", stage: "retrieving" },
      {
        type: "workflow_started",
        workflow: {
          operation_id: "wf-1",
          skill_id: "gap_audit",
          skill_version: "1.0",
          plan_source: "default",
          plan: [
            { id: "s1", task: "research", goal: "источники", depends_on: [] },
            { id: "s2", task: "knowledge_gaps", goal: "пробелы", depends_on: ["s1"] },
          ],
          limits: {},
        },
      },
      { type: "step_started", step: { id: "s1", task: "research" } },
    );
    const track = await screen.findByRole("list", { name: "Этапы процесса" });
    expect(within(track).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Ищу источники",
      "Ищу пробелы",
      "Проверяю цитаты",
    ]);
    expect(within(track).getByText("Ищу источники")).toHaveAttribute("aria-current", "step");
    stream.push(
      { type: "step_completed", step: { id: "s1", task: "research", state: "completed" } },
      { type: "step_started", step: { id: "s2", task: "knowledge_gaps" } },
    );
    await waitFor(() => expect(within(track).getByText("Ищу пробелы")).toHaveAttribute("aria-current", "step"));
    const progress = track.parentElement as HTMLElement;
    expect(within(progress).getByRole("status")).toHaveTextContent("Ищу пробелы");
    stream.push({ type: "evidence_checked", kept: 6, dropped: 1, stale: false });
    await waitFor(() => expect(within(track).getByText("Проверяю цитаты")).toHaveAttribute("aria-current", "step"));
    expect(within(progress).getByRole("status")).toHaveTextContent("Цитаты сверены с документами: 6 подтверждено, 1 отклонено");
    stream.push({ type: "final", response: gapsAnswer });
    stream.close();
    expect(await screen.findByRole("region", { name: "Результат ассистента" })).toBeInTheDocument();
  });

  it("says the result is the assistant's, not approved knowledge, and compares statements in a scrollable table", async () => {
    const { result } = await showAnswer(researchAnswer);
    expect(result).toHaveTextContent("Это результат ассистента, а не утверждённое знание");
    expect(within(result).getByRole("status")).toHaveTextContent("Результат неполный");
    const comparison = within(result).getByRole("region", { name: "Сравнение утверждений" });
    expect(comparison).toHaveAttribute("tabindex", "0");
    const rows = within(comparison).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("Противоречие");
    expect(rows[0]).toHaveTextContent("ежедневно в 06:00 UTC");
    expect(rows[0]).toHaveTextContent("SYN-INT-001");
    expect(rows[0]).toHaveTextContent("еженедельно по понедельникам");
    expect(rows[0]).toHaveTextContent("SYN-DEC-001");
    expect(rows[1]).toHaveTextContent("Возможное противоречие");
    expect(comparison).toHaveTextContent("важность документа (T1–T4) не определяет, какое утверждение верно");
  });

  it("groups the gaps of the visible base and offers a draft only on the reader's click — never sends it", async () => {
    const { calls, result } = await showAnswer(gapsAnswer, [{ path: "/api/assistant/skills", body: m13Skills }]);
    const gaps = within(result).getByRole("region", { name: "Пробелы в доступной вам базе SKH" });
    expect(gaps).toHaveTextContent("«нет здесь» не означает «нет в банке»");
    const missing = within(gaps).getByRole("list", { name: "Не найдено в доступной базе" });
    expect(missing).toHaveTextContent("Правило отсутствующих значений");
    expect(missing).toHaveTextContent("Правило обработки NULL для payload_text не определено.");
    const notChecked = within(gaps).getByRole("list", { name: "Не проверялось" });
    expect(within(notChecked).getAllByRole("listitem")).toHaveLength(2);
    expect(posts(calls)).toHaveLength(1);
    await userEvent.click(within(result).getByRole("button", { name: "Создать черновик навыком «Соавтор»" }));
    expect(posts(calls)).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Убрать навык «Соавтор: план документа»" })).toBeInTheDocument();
    expect(screen.getByLabelText("Вопрос")).toHaveValue("Каких правил не хватает для payload_text?");
  });

  it("names what was checked and what was not", async () => {
    const { result } = await showAnswer(gapsAnswer);
    const scope = within(result).getByRole("region", { name: "Область проверки" });
    expect(scope).toHaveTextContent("документы базы SKH, доступные вам");
    expect(scope).toHaveTextContent("Не проверялось: Confluence, GitLab вне опубликованного снимка базы");
  });

  it("explains how the answer was obtained: steps, tools, time and counts — tokens only if reported", async () => {
    const { result } = await showAnswer(gapsAnswer);
    await userEvent.click(within(result).getByText("Как получен ответ"));
    const steps = within(result).getByRole("list", { name: "Шаги процесса" });
    const items = within(steps).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Поиск источников");
    expect(items[0]).toHaveTextContent("выполнено");
    expect(items[0]).toHaveTextContent("поиск по базе");
    expect(items[0]).toHaveTextContent("источников: 4");
    expect(items[1]).toHaveTextContent("Поиск пробелов");
    expect(result).toHaveTextContent("Навык gap_audit, версия 1.0, план навыка по умолчанию");
    expect(result).toHaveTextContent("Вызовов инструментов: 2, вызовов модели: 1, 7 мс");
    expect(result).toHaveTextContent("Токены: провайдер не сообщает");
  });

  it("shows the outline of a coauthor draft with what is evidenced and what the author still writes", async () => {
    const { result } = await showAnswer(coauthorAnswer);
    const outline = within(result).getByRole("region", { name: "План документа" });
    expect(outline).toHaveTextContent("Шаблон integration, версия 2");
    const sections = within(outline).getAllByRole("listitem");
    expect(sections[0]).toHaveTextContent("Назначение");
    expect(sections[0]).toHaveTextContent("есть доказательства");
    expect(sections[0]).toHaveTextContent("Интеграция SYN-INT-001 передаёт объект SYN-DATASET в SYN-CAT.");
    expect(sections[1]).toHaveTextContent("нет доказательств");
    expect(sections[1]).toHaveTextContent("заполнит автор: типовые ошибки");
  });

  it("keeps a reference apart from a declared dependency", async () => {
    const { result } = await showAnswer(graphAnswer);
    const links = within(result).getByRole("region", { name: "Связи" });
    const items = within(links).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("SYN-SYS-001 → SYN-ARC-001");
    expect(items[0]).toHaveTextContent("ссылка, не зависимость");
    expect(items[1]).toHaveTextContent("объявленная связь");
  });

  it("says plainly when the time budget ran out and what was not checked", async () => {
    const { result } = await showAnswer(budgetAnswer);
    expect(within(result).getByRole("status")).toHaveTextContent(
      "Бюджет времени исчерпан: проверено источников — 3, остальное не проверялось",
    );
  });

  it("marks a quote of a draft the reader allowed as a draft, not approved knowledge (DEF-M13-001)", async () => {
    const { result } = await showAnswer(draftAnswer);
    const [row] = within(within(result).getByRole("region", { name: "Сравнение утверждений" })).getAllByRole("row").slice(1);
    if (!row) throw new Error("no comparison row");
    expect(row).toHaveTextContent("SYN-DRF-002");
    expect(row).toHaveTextContent("Черновик — не утверждённое знание");
    const approved = within(row).getByText("SYN-INT-001").closest("figure") as HTMLElement;
    expect(approved).not.toHaveTextContent("не утверждённое знание");
  });

  it("does not present quotes of a changed document as facts", async () => {
    const { result } = await showAnswer(staleAnswer);
    expect(within(result).getByRole("status")).toHaveTextContent("Документ изменился во время анализа — обновите анализ");
  });

  it("shows nothing of the kind for an ordinary answer", async () => {
    mockApi([answerRoute(supportedAnswer)]);
    renderAt("/ask", "/ask", <AskPage />);
    await ask("Какие слои?");
    expect((await screen.findAllByText(/This local demonstration models/)).length).toBeGreaterThan(0);
    expect(screen.queryByRole("region", { name: "Результат ассистента" })).toBeNull();
  });
});
