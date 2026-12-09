import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { DocStatus, EvidenceItem, WorkflowResult } from "../api/types";
import { WorkflowPanel } from "../components/WorkflowPanel";
import { StatusMark } from "../components/ui/StatusMark";
import { docStatusLabel, STATUS_LABEL } from "../lib/labels";
import { researchAnswer } from "./m13Fixtures";

/* M13.1 R3 / DEF-M13-007: a person never reads a raw status value (approved, draft, in_review, deprecated) in the M13
   result — one mapping (lib/labels.ts STATUS_LABEL) in every place: quotes, comparison, links, scope. The API keeps the
   machine values. DEF-M13-001 is kept: a quote of a non-approved document still says so, in words. */

const RAW = /(?<![\w-])(approved|draft|in_review|deprecated)(?![\w-])/;

const quote = (id: string, status: DocStatus, kind: EvidenceItem["kind"] = "verified_fact"): EvidenceItem => ({
  id,
  kind,
  step_id: "s1",
  statement: `Цитата ${id}`,
  document_id: `SYN-${id}`,
  title: `Документ ${id}`,
  status,
  importance: "t2",
  revision: "sha256:c9c90a567f9dae7d",
  section: "Частота",
  section_anchor: null,
  quote: `Для SYN-DATASET определена загрузка ${id}.`,
  premises: [],
});

const base = researchAnswer.workflow as WorkflowResult;

function result(evidence: EvidenceItem[]): WorkflowResult {
  return {
    ...base,
    evidence,
    conflicts: [
      {
        classification: "possible",
        subject: "SYN-DATASET",
        predicate: "frequency",
        evidence_ids: evidence.map((e) => e.id),
        explanation: "Значения расходятся.",
        resolution: "Нужно решение человека.",
      },
    ],
    links: (["approved", "draft", "in_review", "deprecated"] as const).map((status, n) => ({
      source: "SYN-A",
      target: `SYN-T${n}`,
      relation: "depends_on",
      declared: n === 0,
      via: ["frontmatter"],
      direction: "out" as const,
      status,
    })),
    scope: {
      checked: "документы базы SKH, доступные вам, в статусе «утверждён», «черновик» (поколение индекса g2)",
      not_checked: ["Confluence"],
      statuses: ["approved", "draft"],
      generation: "g2",
    },
  };
}

function show(evidence: EvidenceItem[]) {
  render(
    <MemoryRouter>
      <WorkflowPanel result={result(evidence)} question="Сравни частоту SYN-DATASET" />
    </MemoryRouter>,
  );
  return screen.getByRole("region", { name: "Результат ассистента" });
}

describe("M13.1 R3: status labels", () => {
  it("one mapping covers every document status, in the owner's wording", () => {
    expect(STATUS_LABEL).toEqual({
      approved: "Утверждён",
      draft: "Черновик",
      in_review: "На рассмотрении",
      deprecated: "Устаревший",
    });
    expect(docStatusLabel("in_review")).toBe("На рассмотрении");
    expect(docStatusLabel("something_else")).toBe("Статус неизвестен");
    expect(docStatusLabel(null)).toBe("Статус неизвестен");
  });

  it.each(["approved", "draft", "in_review", "deprecated"] as const)("the status mark of %s is in words", (status) => {
    render(<StatusMark status={status} />);
    expect(screen.getByText(STATUS_LABEL[status])).toBeInTheDocument();
  });

  it("quotes, comparison, links and scope show no raw status", () => {
    const panel = show([
      quote("E1", "approved"),
      quote("E2", "draft", "unapproved_quote"),
      quote("E3", "in_review", "unapproved_quote"),
      quote("E4", "deprecated", "unapproved_quote"),
    ]);
    expect(panel.textContent ?? "").not.toMatch(RAW);
    const links = within(panel).getByRole("region", { name: "Связи" });
    expect(links).toHaveTextContent("утверждён");
    expect(links).toHaveTextContent("на рассмотрении");
    expect(links).toHaveTextContent("устаревший");
  });

  it("approved + draft: the draft quote is still marked as not approved, the approved one is not", () => {
    const panel = show([quote("E1", "approved"), quote("E2", "draft", "unapproved_quote")]);
    const comparison = within(panel).getByRole("region", { name: "Сравнение утверждений" });
    const figures = within(comparison).getAllByRole("figure");
    const approved = figures.find((f) => f.textContent?.includes("SYN-E1"));
    const draft = figures.find((f) => f.textContent?.includes("SYN-E2"));
    expect(approved).toHaveTextContent("утверждён");
    expect(approved).not.toHaveTextContent("не утверждённое знание");
    expect(draft).toHaveTextContent("Черновик — не утверждённое знание");
  });

  it("deprecated and in_review quotes say so in words", () => {
    const panel = show([quote("E3", "in_review", "unapproved_quote"), quote("E4", "deprecated", "unapproved_quote")]);
    expect(panel).toHaveTextContent("На рассмотрении — не утверждённое знание");
    expect(panel).toHaveTextContent("Устаревший документ — не утверждённое знание");
  });

  it("the comparison with its status labels is reachable with the keyboard", async () => {
    show([quote("E1", "approved"), quote("E2", "draft", "unapproved_quote")]);
    const comparison = screen.getByRole("region", { name: "Сравнение утверждений" });
    for (let i = 0; i < 10 && document.activeElement !== comparison; i += 1) await userEvent.tab();
    expect(comparison).toHaveFocus();
    expect(comparison).toHaveTextContent("Черновик — не утверждённое знание");
  });
});
