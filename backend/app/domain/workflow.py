"""M13 «Ассистент 2.0» — typed contracts of a workflow (docs/ADR_M13_ORCHESTRATION.md, docs/M13_AI_ASSISTANT.md).

Pure data (imported by `app.domain.models`; must not import it back). Two families:

- the PLAN a model may propose (`WorkflowPlanDraft`): strict, `extra="forbid"`, bounded. A principal, tenant, ACL,
  scope, URL or tool outside the skill's allowlist is not a field — such a plan is refused before anything runs;
- the RESULT the server returns (`WorkflowResult`, additive `AskResponse.workflow`): every fact is a verbatim quote
  re-checked in the reader's snapshot; everything else is labelled `inference`, `unknown`, `not_checked` or
  `conflict`. The answer text is composed by the server from these items, never taken from a model.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.profiles import ProfileInfo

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
    # M14.1 SEC-03: a document the workflow READ was lost before the answer was final — the answer is withheld whole,
    # the same whatever was lost (no counters, no partial result)
    "sources_changed",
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
    # M14: the question frame the model may add (checked by `orchestration/frame.py`; an invalid frame is ignored — the
    # rules decide — it never refuses the plan)
    frame: dict[str, Any] | None = None


# --- the result (server output) ---------------------------------------------------------------------------------------


# M14.1 ER-09: why a step did more than its fixed sequence — codes only (no question text, no document id)
StepReason = Literal[
    "aspect_search",  # an asked aspect was not covered: one more authorized search for it
    "subject_expansion",  # the other statements about a claim's subject (a possible conflict's other side)
    "evidence_lookup",  # a graph link without a quote: its declaring document's sentence was looked up
    "entity_documents",  # the question asks which documents describe an entity
    "direction_filter",  # the question asks one data direction: the other one was left out
    "excluded_sources",  # the question excluded sources: they were used in no form
    "chain_walk",  # the question asks a multi-step path: derived flows were walked from the one resolved end
    "chain_extension",  # one step left a named subject unreached: the walk went a bounded round further
]


NarrativeVerdict = Literal["supported", "partial", "unsupported", "contradicted", "unchecked"]
# M14.1 §10.4: what a free semantic claim of the answer is about, as the answer review reads it (no typed edge)
NarrativeClaimKind = Literal[
    "purpose",
    "source",
    "target",
    "attribute",
    "composition",
    "format",
    "constraint",
    "condition",
    "integration",
    "relation",
    "state",
    "change",
    "frequency",
    "other",
]
NarrativeContext = Literal[
    "current", "historical", "planned", "test", "production", "conditional", "hypothesis"
]


class NarrativeSentenceInfo(BaseModel):
    """M14.1 ER-02: one sentence of the model-written text and what stands behind it. `checked_by`: «server» — the
    typed claims of the sentence compared with the claims of the verified quotes, or the sentence restates a cited
    quote; «model» — the structured answer review (the model interprets, the server checked only the structure: the
    sentence and the evidence ids exist); «none» — not checked. A model check is an interpretation, never a proof."""

    index: int
    text: str  # the sentence as the answer shows it (no citation markers), at most 300 characters
    # M14.1 F-141-02: only a «claim» is judged; a heading, a table row or a question is listed and never judged
    kind: Literal["claim", "heading", "question", "structure"] = "claim"
    verdict: NarrativeVerdict
    checked_by: Literal["server", "model", "none"] = "none"
    # verified evidence ids the sentence stands on; `citation:<n>` — the answer's own verified citation [n]
    evidence_ids: list[str] = Field(default_factory=list)
    support: Literal["any", "all"] | None = None  # any one of them / all of them together
    # §10.4: the kind and the context of the sentence's claim (the review's reading; the server's typed claims say
    # «frequency»); a free claim lives in the answer's evidence model only and never becomes a typed relation
    claim_kind: NarrativeClaimKind | None = None
    context: NarrativeContext | None = None


NarrativeReview = Literal["not_needed", "done", "unavailable", "failed", "skipped"]
# M14 final: the signs of risk that make the one review call worth its latency (owner decision: adaptive mode)
NarrativeRisk = Literal["conflict", "conditions", "time", "environment", "number"]


class NarrativeCheckInfo(BaseModel):
    """`checked`: every sentence is supported; `issues`: a sentence is contradicted / unsupported by the quotes;
    `unchecked`: a sentence could not be checked (no review available, or none was needed by the risk signs) — said
    in the answer. `review`: whether the one structured review call ran (only for sentences the server could not
    settle, within the budget); `skipped` — no sign of risk (`risks` empty), the sentences stay unchecked. `risks`
    (M14 final): the signs the server saw — a conflict among the quotes, a conditional, historical / planned or
    environment-bound question, a number no verified quote states."""

    state: Literal["checked", "issues", "unchecked"]
    review: NarrativeReview = "not_needed"
    sentences: list[NarrativeSentenceInfo] = Field(default_factory=list)
    risks: list[NarrativeRisk] = Field(default_factory=list)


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
    reasons: list[StepReason] = Field(default_factory=list)  # M14.1 ER-09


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
    # M14 (additive, set only with M14 on): the analyst's «Актуальность» of THIS revision — a separate assessment, never
    # the status (docs/DOCUMENT_ACTUALITY.md); and the kind of support the item is
    actuality: str | None = None  # state code of the assessment, when it applies to `revision`
    support: Literal["verbatim", "structured_declaration", "graph_edge", "inference"] | None = None


ClaimKind = Literal["direct", "derived", "uncertainty", "conflict", "hypothesis"]
# how a claim is backed (M14 claim–evidence mapping):
# direct — a verbatim verified quote states it; declaration — a structured declaration (a typed relation people
# declared in metadata) without a quote; derived — a server conclusion from several verified items (a data flow of two
# edges); partial — backed only in part (the subject is not unambiguous, or the source is not approved); hypothesis —
# a condition, a draft's declaration or a hypothesis; insufficient — a side the server could not verify
ClaimMapping = Literal["direct", "declaration", "derived", "partial", "hypothesis", "insufficient"]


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
    # M14 claim contract (additive; absent / default without M14). `evidence_id` stays: the first of `evidence_ids`, or
    # "" for a structured declaration without a quote.
    claim_id: str | None = None
    kind: ClaimKind | None = None
    object: str | None = None  # the other end of a relation claim
    polarity: Literal["affirmed", "negated", "unknown"] | None = None
    modality: Literal["actual", "conditional", "planned", "historical", "unknown"] | None = None
    mapping: ClaimMapping | None = None
    support: Literal["supported", "partial", "unsupported", "unknown"] | None = None
    # out_of_scope (M14.1 ER-11 / ER-04): outside the explicit frame of documents, or another environment / a plan
    # when the question asks about the current production state — shown as context, never the answer
    scope_relation: Literal["in_scope", "external_conflict", "historical_context", "out_of_scope"] | None = (
        None
    )
    evidence_ids: list[str] = Field(default_factory=list)
    derivation_edge_ids: list[str] = Field(default_factory=list)
    # M14.1 ER-04: the context the claim's own sentence states (a typed claim of the server)
    time: Literal["current", "historical", "planned"] | None = None
    environment: Literal["any", "production", "test"] | None = None
    quantified: bool = False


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
    reasons: list[StepReason] = Field(default_factory=list)  # M14.1 ER-09: why the step did more (codes only)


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
    direction: Literal["in", "out", "path", "flow"] = (
        "out"  # relative to the document / entity the question is about; flow: an edge of a derived data flow (M14)
    )
    status: str | None = None  # status of the other end
    evidence_id: str | None = None  # a verified quote that shows the link, if one is long enough
    # M14 (additive; absent / default on the M13 path): which graph, the stored edge, who declared it, how far it is
    # confirmed and which way the data goes. `declared_in` holds only documents the reader still sees.
    graph: Literal["document", "entity"] = "document"
    edge_id: str | None = None
    label: str | None = None  # the predicate in Russian («читает из»)
    source_label: str | None = None
    target_label: str | None = None
    eligibility: Literal["verified", "declared_unapproved", "historical"] | None = None
    declared_in: list[str] = Field(default_factory=list)
    revisions: list[str] = Field(default_factory=list)
    flow_from: str | None = None  # the direction of the data, when the predicate carries data
    flow_to: str | None = None
    path: int | None = None  # number of the path a `path` link belongs to (`PathInfo.number`)
    path_id: str | None = None  # M14.1 GR-02: the path (`PathInfo.path_id`) this link is an edge of
    # M14 (review P2-1): the documents whose declarations gave the entity names shown (`source_label`/`target_label`);
    # the link stands on them like on its declarations — re-checked before the answer, a dependency of a stored one
    named_by: list[str] = Field(default_factory=list)


class PathInfo(BaseModel):
    """M14.1 (order §9.2; GR-01, GR-02, GR-03, GR-10, GR-11): a found path as one typed object. Its edges are the
    `WorkflowResult.links` with this `path_id`, in walk order.

    `meaning` is what the path states — `data_flow` (every edge moves data the way the walk goes), `dependency` (every
    edge is `depends_on` along its arrow) or `connected` (anything else: a mixed or structural chain, a reference) —
    never merged across graphs or modes. `asked_from` / `asked_to` are the ends of the question; `reverse` says the path
    runs the other way (a data flow from `asked_to` to `asked_from`). `confirmed` only when every edge is declared in an
    approved document AND the path is whole: a path that lost an edge at the re-check is `complete=False` and its other
    edges are shown as standalone facts, never as a path. `found` / `shown` / `truncation` say how much the search cut."""

    path_id: str
    number: int
    graph: Literal["document", "entity"]
    meaning: Literal["data_flow", "dependency", "connected"]
    asked_from: str
    asked_to: str
    reverse: bool = False
    nodes: list[str] = Field(default_factory=list)
    edge_ids: list[str] = Field(default_factory=list)
    traversal: list[Literal["out", "in"]] = Field(default_factory=list)
    eligibility: Literal["verified", "declared_unapproved", "historical"] = "verified"
    confirmed: bool = True
    complete: bool = True
    truncation: list[str] = Field(default_factory=list)
    found: int | None = None  # shortest paths of this search (≥ shown)
    shown: int = 1


class DerivedFlowInfo(BaseModel):
    """M14: a data flow S → I → T the server DERIVES from two declared edges of one integration (I reads_from S,
    I writes_to T). It is a conclusion, not an edge of the graph; both edges are among `WorkflowResult.links`."""

    source: str
    via: str
    target: str
    source_label: str | None = None
    via_label: str | None = None
    target_label: str | None = None
    edge_ids: list[str] = Field(default_factory=list)
    eligibility: Literal["verified", "declared_unapproved", "historical"] = "verified"
    derived: Literal[True] = True
    named_by: list[str] = Field(
        default_factory=list
    )  # the documents that gave the three names shown (review P2-1)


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
    paths: list[PathInfo] = Field(default_factory=list)  # M14.1 GR-02: the found paths, each a typed object
    derived_flows: list[DerivedFlowInfo] = Field(default_factory=list)  # M14
    # M14.E1: derived semantic profiles of the subjects the question names — «производное знание», never citations;
    # a profile that lost an input during the answer is suppressed whole and only counted
    profiles: list[ProfileInfo] = Field(default_factory=list)
    suppressed_profiles: int = 0
    # M14 T33: links / flows whose declaration or end the reader no longer sees at the re-check (or that could not be
    # re-checked in time); they are not shown
    dropped_links: int = 0
    # M14: links left out because an EXCLUSIVE frame of documents («только по X») bounds the answer and they are declared
    # outside it — counted, never silently gone
    out_of_scope_links: int = 0
    frame: dict[str, Any] | None = None  # M14: the checked question frame (codes and counts, no text)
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
    # M14.1 ER-02: the model-written text checked against the verified quotes (None: no model text)
    narrative: NarrativeCheckInfo | None = None
    tool_calls: int = 0
    trace: WorkflowTrace | None = None
