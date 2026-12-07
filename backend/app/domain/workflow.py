"""M13 «Ассистент 2.0» — typed contracts of a workflow (docs/ADR_M13_ORCHESTRATION.md, docs/M13_AI_ASSISTANT.md).

Pure data (imported by `app.domain.models`; must not import it back). Two families:

- the PLAN a model may propose (`WorkflowPlanDraft`): strict, `extra="forbid"`, bounded. A principal, tenant, ACL,
  scope, URL or tool outside the skill's allowlist is not a field — such a plan is refused before anything runs;
- the RESULT the server returns (`WorkflowResult`, additive `AskResponse.workflow`): every fact is a verbatim quote
  re-checked in the reader's snapshot; everything else is labelled `inference`, `unknown`, `not_checked` or
  `conflict`. The answer text is composed by the server from these items, never taken from a model.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

TaskType = Literal["research", "graph_analysis", "knowledge_gaps", "coauthor_outline"]
TASK_TYPES: tuple[TaskType, ...] = ("research", "graph_analysis", "knowledge_gaps", "coauthor_outline")
WorkflowState = Literal[
    "completed",
    "completed_partial",
    "insufficient_evidence",
    "budget_exhausted",
    "cancelled",
    "stale_snapshot",
    "tool_error",
    "model_unavailable",
]
StepState = Literal["completed", "partial", "failed", "skipped", "cancelled"]
EvidenceKind = Literal["verified_fact", "unapproved_quote", "inference", "unknown", "not_checked", "conflict"]
# Kinds that carry a verbatim, server-checked quote. `verified_fact` — of an APPROVED document (approved knowledge);
# `unapproved_quote` — of a draft / in_review / deprecated document the reader explicitly allowed (DEF-M13-001): the
# quote is verbatim, the document is not approved knowledge.
QUOTE_KINDS: frozenset[str] = frozenset({"verified_fact", "unapproved_quote"})
ConflictClass = Literal["real", "possible", "insufficient_evidence"]
GapCategory = Literal["missing_in_visible_kb", "ambiguous", "conflicting", "not_checked"]
PlanSource = Literal["model", "default"]
StepId = Annotated[str, Field(pattern=r"^s[1-9]$")]


# --- the plan (model input, strictly validated) -----------------------------------------------------------------------


class PlanStepDraft(BaseModel):
    """One step a model may propose. Nothing else: no tools, no principal, no nested steps (delegation depth 1)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: StepId
    task: TaskType
    goal: str = Field(
        min_length=3, max_length=300
    )  # data: also an extra phrasing for the SAME authorized search
    depends_on: list[StepId] = Field(default_factory=list, max_length=3)


class WorkflowPlanDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    steps: list[PlanStepDraft] = Field(
        min_length=1, max_length=8
    )  # the skill's limit (≤ 4) is checked after parsing


# --- the result (server output) ---------------------------------------------------------------------------------------


class WorkflowStepInfo(BaseModel):
    """A step of the plan as it ran (no payloads, no quotes)."""

    id: str
    task: TaskType
    goal: str
    depends_on: list[str] = Field(default_factory=list)
    state: StepState = "skipped"
    tool_calls: int = 0
    tools: list[str] = Field(
        default_factory=list
    )  # A6: names of the read-only tools the step used (no arguments)
    sources: int = 0
    duration_ms: int = 0
    note: str | None = None  # a short server note («бюджет исчерпан», «инструмент недоступен»)


class EvidenceItem(BaseModel):
    """One piece of evidence. `verified_fact`: a verbatim quote (≥ 12 characters) of an APPROVED document the reader
    may see, at `revision`. `unapproved_quote`: the same check, for a draft / in_review / deprecated document the
    reader explicitly allowed — never approved knowledge; `status` says which. Other kinds carry `statement` and point
    at their premises (`premises`)."""

    id: str  # E1, E2, …
    kind: EvidenceKind
    step_id: str
    statement: str = Field(max_length=600)
    document_id: str | None = None
    title: str | None = None
    status: str | None = None
    importance: str | None = None  # shown, never used to rank truth (T1–T4 is not a measure of correctness)
    revision: str | None = None
    section: str | None = None
    section_anchor: str | None = None
    quote: str | None = None
    premises: list[str] = Field(default_factory=list)


class ClaimInfo(BaseModel):
    """A typed claim the server read from a verified quote (predicate «frequency» etc.).

    `document_id` is where the quote comes from, `subject` what the claim is about — never derived from the source
    document alone. `subject` is None when the quote does not say unambiguously what the value is about: `candidates`
    lists the identifiers it could be about and the claim is never a side of a conflict. `mentions` are identifiers the
    clause names only as the object of a relation word («вместо», «противоречит», «согласно» …) — never the subject."""

    subject: str | None
    predicate: str
    value: str | None = None
    negated: bool = False
    conditional: bool = False
    evidence_id: str
    document_id: str
    candidates: list[str] = Field(default_factory=list)
    mentions: list[str] = Field(default_factory=list)


class ConflictItem(BaseModel):
    classification: ConflictClass
    subject: str
    predicate: str
    evidence_ids: list[str]
    explanation: str
    resolution: str = (
        "Нужно решение человека: важность документа (T1–T4) не определяет, какое утверждение верно."
    )


class GapItem(BaseModel):
    category: GapCategory
    topic: str
    explanation: str
    document_id: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class OutlineSection(BaseModel):
    heading: str
    required: bool = False
    state: Literal["evidenced", "partial", "missing"] = "missing"
    evidence_ids: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)  # what the author still has to provide (never invented)


class OutlineInfo(BaseModel):
    template_id: str
    template_version: int
    title: str
    sections: list[OutlineSection] = Field(default_factory=list)


class NextAction(BaseModel):
    kind: Literal["open_document", "open_proposal", "ask_owner", "add_source", "check_external", "run_skill"]
    label: str
    target: str | None = None


class ScopeStatement(BaseModel):
    """What WAS checked (the reader's visible SKH base, statuses, generation) — and what was not (Confluence, GitLab
    outside the snapshot, the bank at large). «Not found here» never means «does not exist»."""

    checked: str
    not_checked: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    generation: str | None = None


class TraceStepInfo(BaseModel):
    code: str  # plan | s1 | s2 | validate | compose | propose
    state: str
    duration_ms: int
    tool_calls: int = 0
    tools: list[str] = Field(default_factory=list)  # A6: tool names only
    model_calls: int = 0
    sources: int = 0


class WorkflowTrace(BaseModel):
    """Redacted trace: ids, codes, counts, durations and states only — no question, prompt, document text, quote,
    secret or id of a hidden document. Tokens only if a provider reports them (none does today)."""

    operation_id: str
    skill_id: str
    skill_version: str
    instructions_sha: str | None = None  # A5: which instruction text of the skill ran (sha256, 12 hex)
    plan_source: PlanSource
    plan_rejected: str | None = None  # why a model plan was refused (a code, e.g. `unknown_field`)
    generation: str | None = None  # short hash of the index generation
    steps: list[TraceStepInfo] = Field(default_factory=list)
    tool_calls: int = 0
    model_calls: int = 0
    duration_ms: int = 0
    tokens: str = "not_reported"
    limits: dict[str, float] = Field(default_factory=dict)


class LinkInfo(BaseModel):
    """A link of the reader's knowledge graph (a server fact, provenance in `AskResponse.system_facts`).

    `declared` is True only for a typed business relation people declared in metadata (depends_on, consumes, …);
    a WikiLink or `related_ids` is a `references` link and never proves a dependency."""

    source: str
    target: str
    relation: str
    declared: bool
    via: list[str] = Field(default_factory=list)  # inline (WikiLink) | related_ids | typed
    direction: Literal["in", "out", "path"] = "out"  # relative to the document the question is about
    status: str | None = None  # status of the other end
    evidence_id: str | None = None  # a verified quote that shows the link, if one is long enough


class WorkflowResult(BaseModel):
    skill_id: str
    skill_version: str
    state: WorkflowState
    steps: list[WorkflowStepInfo] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    claims: list[ClaimInfo] = Field(default_factory=list)
    conflicts: list[ConflictItem] = Field(default_factory=list)
    gaps: list[GapItem] = Field(default_factory=list)
    links: list[LinkInfo] = Field(default_factory=list)
    outline: OutlineInfo | None = None
    next_actions: list[NextAction] = Field(default_factory=list)
    scope: ScopeStatement | None = None
    dropped_evidence: int = (
        0  # candidate quotes the validator refused (not verbatim, hidden, ineligible, stale)
    )
    # M13.1 R4: verified quotes left out as not supporting a conclusion about the question (orchestration/focus.py);
    # not shown as evidence; the model gets only the sections of the quotes that stay (a sentence left out can still be
    # part of such a section — it is then cited verbatim or not at all)
    unfocused_evidence: int = 0
    tool_calls: int = 0
    trace: WorkflowTrace | None = None
