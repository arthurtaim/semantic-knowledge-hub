import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { WorkflowResult } from "../api/types";
import { WorkflowPanel } from "../components/WorkflowPanel";
import { researchAnswer } from "./m13Fixtures";

/* M13.1 R4 / QUALITY-01: the server leaves out verified quotes that support no conclusion about the question. They are
   not shown — and not hidden either: «Как получен ответ» says how many were left out. */

const base = researchAnswer.workflow as WorkflowResult;

function show(result: WorkflowResult) {
  render(
    <MemoryRouter>
      <WorkflowPanel result={result} question="Процитируй точную частоту из SYN-INT-001." />
    </MemoryRouter>,
  );
  return screen.getByRole("region", { name: "Результат ассистента" });
}

describe("M13.1 R4: the evidence focus is stated", () => {
  it("says how many verified quotes were left out as not about the question", async () => {
    const panel = show({ ...base, unfocused_evidence: 5 });
    await userEvent.click(within(panel).getByText("Как получен ответ"));
    expect(panel).toHaveTextContent("Не показано как не относящееся к вопросу: 5 цитат.");
  });

  it("says nothing when every verified quote is shown (and for an older answer without the field)", async () => {
    const panel = show({ ...base, unfocused_evidence: 0 });
    await userEvent.click(within(panel).getByText("Как получен ответ"));
    expect(panel).not.toHaveTextContent("не относящееся к вопросу");
  });
});
