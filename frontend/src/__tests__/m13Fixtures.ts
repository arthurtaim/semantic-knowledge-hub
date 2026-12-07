import type { AskResponse, AssistantSkill, EvidenceItem, WorkflowResult, WorkflowTrace } from "../api/types";
import { supportedAnswer } from "./fixtures";

/* M13 «Ассистент 2.0» answers, trimmed from real mock responses of the synthetic M13 corpus (fixtures/m13/). */

const fact = (id: string, documentId: string, title: string, quote: string, section: string): EvidenceItem => ({
  id,
  kind: "verified_fact",
  step_id: "s1",
  statement: quote,
  document_id: documentId,
  title,
  status: "approved",
  importance: "t2",
  revision: "sha256:c9c90a567f9dae7d",
  section,
  section_anchor: null,
  quote,
  premises: [],
});

const trace = (skill: string, steps: WorkflowTrace["steps"], extra: Partial<WorkflowTrace> = {}): WorkflowTrace => ({
  operation_id: "wf-5890631efe2b",
  skill_id: skill,
  skill_version: "1.0",
  instructions_sha: "295f19c725b0",
  plan_source: "default",
  plan_rejected: null,
  generation: "g2",
  steps,
  tool_calls: steps.reduce((n, s) => n + s.tool_calls, 0),
  model_calls: 1,
  duration_ms: 7,
  tokens: "not_reported",
  limits: { max_steps: 4, max_tool_calls: 10, wall_seconds: 45 },
  ...extra,
});

const scope = {
  checked: "документы базы SKH, доступные вам, в статусе «утверждён» (поколение индекса g2)",
  not_checked: ["Confluence", "GitLab вне опубликованного снимка базы", "документы, недоступные вам", "другие системы банка"],
  statuses: ["approved"],
  generation: "g2",
};

const workflow = (extra: Partial<WorkflowResult>): WorkflowResult => ({
  skill_id: "research_compare",
  skill_version: "1.0",
  state: "completed",
  steps: [],
  evidence: [],
  claims: [],
  conflicts: [],
  gaps: [],
  links: [],
  outline: null,
  next_actions: [],
  scope,
  dropped_evidence: 0,
  tool_calls: 0,
  trace: null,
  ...extra,
});

const m13Answer = (answer: string, result: WorkflowResult, extra: Partial<AskResponse> = {}): AskResponse => ({
  ...supportedAnswer,
  answer,
  confidence: "partial",
  skill: { id: result.skill_id, name: "Навык M13", access: "read" },
  workflow: result,
  ...extra,
});

const E4 = fact("E4", "SYN-INT-001", "Поток SYN-SOURCE в каталог SYN-CAT", "Для SYN-DATASET определена загрузка: ежедневно в 06:00 UTC.", "Частота");
const E6 = fact(
  "E6",
  "SYN-DEC-001",
  "Решение о расписании демонстрационного потока",
  "Для SYN-DATASET согласован режим обновления: еженедельно по понедельникам в 06:00 UTC.",
  "Решение",
);
const E9 = fact(
  "E9",
  "SYN-CND-001",
  "Отрицания и условия в техническом тексте",
  "Если изменение будет утверждено, то SYN-DATASET будет обновляться каждый час.",
  "Условие",
);

export const researchAnswer = m13Answer(
  "Проверенные факты (дословно из документов):\n[1] «Для SYN-DATASET определена загрузка: ежедневно в 06:00 UTC.»",
  workflow({
    state: "completed_partial",
    steps: [
      { id: "s1", task: "research", goal: "утверждённые источники", depends_on: [], state: "partial", tool_calls: 4, tools: ["knowledge_search", "catalog_query"], sources: 6, duration_ms: 12, note: "Показаны первые 10 цитат." },
    ],
    evidence: [E4, E6, E9],
    conflicts: [
      {
        classification: "real",
        subject: "SYN-DATASET",
        predicate: "frequency",
        evidence_ids: ["E4", "E6"],
        explanation: "SYN-DATASET — частота: «ежедневно» (SYN-INT-001), «еженедельно» (SYN-DEC-001).",
        resolution: "Нужно решение человека: важность документа (T1–T4) не определяет, какое утверждение верно.",
      },
      {
        classification: "possible",
        subject: "SYN-DATASET",
        predicate: "frequency",
        evidence_ids: ["E4", "E9"],
        explanation: "«ежечасно» (SYN-CND-001) — только при условии.",
        resolution: "Нужно решение человека: важность документа (T1–T4) не определяет, какое утверждение верно.",
      },
    ],
    tool_calls: 4,
    trace: trace("research_compare", [
      { code: "plan", state: "default", duration_ms: 0, tool_calls: 0, tools: [], model_calls: 0, sources: 0 },
      { code: "s1", state: "partial", duration_ms: 12, tool_calls: 4, tools: ["knowledge_search", "catalog_query"], model_calls: 0, sources: 6 },
      { code: "validate", state: "ok", duration_ms: 1, tool_calls: 0, tools: [], model_calls: 0, sources: 3 },
      { code: "compose", state: "ok", duration_ms: 0, tool_calls: 0, tools: [], model_calls: 1, sources: 0 },
    ]),
  }),
);

const G1 = fact(
  "E1",
  "SYN-DATA-001",
  "Паспорт набора SYN-DATASET",
  "Правило обработки NULL для payload_text не определено.",
  "Правило отсутствующих значений",
);

const D2: EvidenceItem = {
  ...fact("E10", "SYN-DRF-002", "Черновик расписания SYN-DATASET", "Для SYN-DATASET определена загрузка: каждый час.", "Частота"),
  kind: "unapproved_quote",
  status: "draft",
};

/** DEF-M13-001: the reader allowed drafts — a draft quote is shown with its status, never as approved knowledge. */
export const draftAnswer = m13Answer(
  "Проверенные факты (дословно из документов): …",
  workflow({
    evidence: [E4, D2],
    conflicts: [
      {
        classification: "possible",
        subject: "SYN-DATASET",
        predicate: "frequency",
        evidence_ids: ["E4", "E10"],
        explanation: "«ежечасно» (SYN-DRF-002) — источник в статусе draft — не подтверждение.",
        resolution: "Нужно решение человека: важность документа (T1–T4) не определяет, какое утверждение верно.",
      },
    ],
  }),
  { warnings: ["Среди цитируемых источников есть неутверждённые документы (draft / in_review)."] },
);

export const gapsAnswer = m13Answer(
  "Пробелы (в доступной вам базе SKH): …",
  workflow({
    skill_id: "gap_audit",
    steps: [
      { id: "s1", task: "research", goal: "утверждённые источники по теме", depends_on: [], state: "completed", tool_calls: 2, tools: ["knowledge_search"], sources: 4, duration_ms: 3 },
      { id: "s2", task: "knowledge_gaps", goal: "чего не хватает", depends_on: ["s1"], state: "completed", tool_calls: 0, tools: [], sources: 1, duration_ms: 1 },
    ],
    evidence: [G1],
    gaps: [
      { category: "missing_in_visible_kb", topic: "раздел «Правило отсутствующих значений»", explanation: "Документ сам говорит, что сведения не определены.", document_id: "SYN-DATA-001", evidence_ids: ["E1"] },
      { category: "not_checked", topic: "Confluence", explanation: "Confluence в этом процессе не запрашивался.", document_id: null, evidence_ids: [] },
      { category: "not_checked", topic: "черновик по теме", explanation: "По теме есть черновик: подтверждением не является.", document_id: "SYN-DRF-001", evidence_ids: [] },
    ],
    next_actions: [
      { kind: "run_skill", label: "Подготовить черновик, восполняющий пробел, навыком «Соавтор» (предложение; применяет человек)", target: "coauthor_outline" },
      { kind: "ask_owner", label: "Уточнить у владельца SYN-DATA-001", target: "SYN-DATA-001" },
    ],
    tool_calls: 2,
    trace: trace("gap_audit", [
      { code: "plan", state: "default", duration_ms: 0, tool_calls: 0, tools: [], model_calls: 0, sources: 0 },
      { code: "s1", state: "completed", duration_ms: 3, tool_calls: 2, tools: ["knowledge_search"], model_calls: 0, sources: 4 },
      { code: "s2", state: "completed", duration_ms: 1, tool_calls: 0, tools: [], model_calls: 0, sources: 1 },
      { code: "validate", state: "ok", duration_ms: 1, tool_calls: 0, tools: [], model_calls: 0, sources: 1 },
      { code: "compose", state: "ok", duration_ms: 0, tool_calls: 0, tools: [], model_calls: 1, sources: 0 },
    ]),
  }),
  { skill: { id: "gap_audit", name: "Найти пробелы", access: "read" } },
);

export const coauthorAnswer = m13Answer(
  "План документа по шаблону «integration» v2.",
  workflow({
    skill_id: "coauthor_outline",
    evidence: [fact("E7", "SYN-INT-001", "Поток SYN-SOURCE в каталог SYN-CAT", "Интеграция SYN-INT-001 передаёт объект SYN-DATASET в SYN-CAT.", "Описание")],
    outline: {
      template_id: "integration",
      template_version: 2,
      title: "Интеграция SYN-INT-001",
      sections: [
        { heading: "Назначение", required: true, state: "evidenced", evidence_ids: ["E7"], missing: [] },
        { heading: "Ошибки", required: true, state: "missing", evidence_ids: [], missing: ["заполнит автор: типовые ошибки и порядок их обработки"] },
      ],
    },
    next_actions: [{ kind: "open_proposal", label: "Открыть предложение черновика и принять нужные пункты (решение за человеком)", target: "AIP-97e5e0d54e3544df" }],
  }),
  { skill: { id: "coauthor_outline", name: "Соавтор: план документа", access: "draft" } },
);

export const graphAnswer = m13Answer(
  "Связи SYN-SYS-001.",
  workflow({
    skill_id: "explain_graph",
    links: [
      { source: "SYN-SYS-001", target: "SYN-ARC-001", relation: "references", declared: false, via: ["inline"], direction: "out", status: "approved", evidence_id: null },
      { source: "SYN-INT-001", target: "SYN-SYS-001", relation: "depends_on", declared: true, via: ["typed"], direction: "in", status: "approved", evidence_id: null },
    ],
  }),
  { skill: { id: "explain_graph", name: "Объяснить связи", access: "read" } },
);

export const budgetAnswer = m13Answer(
  "Проверено частично.",
  workflow({
    state: "budget_exhausted",
    evidence: [E4],
    steps: [
      { id: "s1", task: "research", goal: "источники", depends_on: [], state: "completed", tool_calls: 3, tools: ["knowledge_search"], sources: 3, duration_ms: 44_000 },
      { id: "s2", task: "knowledge_gaps", goal: "пробелы", depends_on: ["s1"], state: "cancelled", tool_calls: 0, tools: [], sources: 0, duration_ms: 0, note: "Бюджет времени исчерпан." },
    ],
  }),
);

export const staleAnswer = m13Answer(
  "Документ изменился во время анализа.",
  workflow({ state: "stale_snapshot", evidence: [] }),
  { confidence: "insufficient_evidence" },
);

const m13Skill = (id: string, name: string, access: AssistantSkill["access"]): AssistantSkill => ({
  id,
  name,
  description: name,
  access,
  requires: { document: false, selection: false, attachment: false },
  prompt_optional: false,
  available: true,
  unavailable_reason: null,
});

export const m13Skills: AssistantSkill[] = [
  m13Skill("answer", "Ответ по базе знаний", "read"),
  m13Skill("gap_audit", "Найти пробелы", "read"),
  m13Skill("coauthor_outline", "Соавтор: план документа", "draft"),
];
