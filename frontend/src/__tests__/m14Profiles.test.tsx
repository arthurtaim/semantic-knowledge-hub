import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { SemanticProfile, WorkflowResult } from "../api/types";
import { WorkflowPanel } from "../components/WorkflowPanel";
import { researchAnswer } from "./m13Fixtures";

/* M14.E1 (docs/m14/09 §5): a semantic profile is DERIVED knowledge — shown in a collapsed section, labelled as such,
   never as a citation; every claim names its source document (a link) or says it has none (a gap, a contrast);
   hypotheses and experimental signals are marked; a profile suppressed during the answer is only counted. */

const base = researchAnswer.workflow as WorkflowResult;

const ARIS: SemanticProfile = {
  profile_id: "derived:system:SYS-ARIS",
  kind: "system",
  subject_ref: "ent:system:SYS-ARIS",
  label: "ARIS",
  state: "incomplete",
  algorithm: "extractive/1",
  schema_version: 1,
  artifact_revision: "abc",
  experimental: false,
  derived: true,
  claims: [
    {
      claim_id: "p1",
      aspect: "purpose",
      text: "репозиторий моделей бизнес-процессов",
      modality: "asserted",
      source: { kind: "quote", document_id: "DEMO-SRC-002", revision: "r1", section: "Назначение", edge_id: null, declared_in: [] },
      experimental: false,
    },
    {
      claim_id: "p2",
      aspect: "typical_relation",
      text: "ARIS → Catalog — читает из — ARIS",
      modality: "historical",
      source: { kind: "edge", document_id: null, revision: null, section: null, edge_id: "rel:1", declared_in: ["DEMO-INT-018"] },
      experimental: false,
    },
    {
      claim_id: "p3",
      aspect: "tag_signal",
      text: "Метки документов: aris",
      modality: "hypothesis",
      source: { kind: "metadata", document_id: "DEMO-SRC-002", revision: "r1", section: null, edge_id: null, declared_in: [] },
      experimental: true,
    },
    { claim_id: "p4", aspect: "gap", text: "В доступных документах не найдено: boundary.", modality: "unknown", source: null, experimental: false },
  ],
  gaps: ["boundary"],
  manifest: [{ document_id: "DEMO-SRC-002", revision: "r1" }],
};

function show(result: WorkflowResult) {
  render(
    <MemoryRouter>
      <WorkflowPanel result={result} question="Кто читает данные из ARIS?" />
    </MemoryRouter>,
  );
}

describe("M14.E1 semantic profiles in the answer", () => {
  it("shows a collapsed «производное знание» section, never a citation, with sources, modality and gaps", async () => {
    show({ ...base, profiles: [ARIS], suppressed_profiles: 0 });
    const section = screen.getByRole("region", { name: "Паспорта — производное знание" });
    expect(section).toHaveTextContent("не доказательство и не цитата");
    const details = section.querySelector("details") as HTMLElement;
    expect(details).not.toHaveAttribute("open");
    await userEvent.click(within(section).getByText(/ARIS/, { selector: "summary" }));
    expect(within(section).getByText("репозиторий моделей бизнес-процессов")).toBeInTheDocument();
    expect(within(section).getAllByRole("link", { name: "DEMO-SRC-002" })[0]).toHaveAttribute("href", "/documents/DEMO-SRC-002");
    expect(section).toHaveTextContent("историческое");
    expect(section).toHaveTextContent("гипотеза · экспериментальный признак");
    expect(section).toHaveTextContent("неполный");
    expect(section).toHaveTextContent("Не найдено в доступных документах: границы");
  });

  it("counts a profile suppressed during the answer and shows nothing of it", () => {
    show({ ...base, profiles: [], suppressed_profiles: 1 });
    const section = screen.getByRole("region", { name: "Паспорта — производное знание" });
    // M14.1: a lost input withholds the whole answer (SEC-03) — the count means a changed revision or assessment
    expect(section).toHaveTextContent(
      "Паспорт не показан: его документы-источники или их оценка актуальности изменились во время ответа.",
    );
    expect(section).not.toHaveTextContent("доступ");
  });

  it("counts several suppressed profiles with the same meaning", () => {
    show({ ...base, profiles: [], suppressed_profiles: 2 });
    const section = screen.getByRole("region", { name: "Паспорта — производное знание" });
    expect(section).toHaveTextContent(
      "Не показано паспортов: 2 — их документы-источники или их оценка актуальности изменились во время ответа.",
    );
  });

  it("an answer without profiles has no such section", () => {
    show(base);
    expect(screen.queryByRole("region", { name: "Паспорта — производное знание" })).toBeNull();
  });
});
