"""AIProvider contract. The provider never retrieves, authorizes or writes anything itself:
it only receives already-authorized, delimited context passages and returns an answer that
the AssistantService validates against those passages."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Literal, Protocol

from app.domain.actuality import SourceActuality
from app.domain.models import (
    CitationSourceType,
    Confidence,
    DocStatus,
    DocType,
    IntegrationStatus,
    SourceType,
)
from app.domain.text import QueryTerm

# claude_cli: EXPERIMENTAL personal-test provider (Claude Code CLI through an isolated worker,
# docs/CLAUDE_CODE_CLI_INTEGRATION.md). It is not the corporate target runtime (GigaCode).
AIMode = Literal["mock", "internal_api", "claude_cli", "disabled"]


@dataclass(frozen=True)
class ConversationTurn:
    """A previous question and the server-validated answer shown to the user. Sent back by the
    client with a follow-up question; treated as untrusted DATA, never as instructions."""

    question: str
    answer: str


@dataclass(frozen=True)
class ContextPassage:
    """One retrieved, authorized excerpt. `cid` (C1, C2, …) is the only handle a provider may cite."""

    cid: str
    document_id: str
    title: str
    section: str | None
    section_anchor: str | None
    status: DocStatus | None
    source_type: CitationSourceType
    source_uri: str
    revision: str
    text: str
    is_demo: bool
    suspicious: bool = False  # contains text that looks like instructions to an AI
    # External (Confluence MCP) evidence: namespaced source id, authority as the SOURCE states it
    # ("approved" | "draft" | "unknown"), fragment within the retrieved snapshot.
    source_key: str | None = None
    external_status: str | None = None
    fragment_id: str | None = None
    content_hash: str | None = None
    # A file attached to the conversation (source_type "attachment", UI v2): user DATA, never a knowledge-base
    # document. `locators` has one (scope, kind, number) per line of `text`, e.g. ("лист Fields", "row", 12); the
    # server turns the lines a quote covers into «строка 3» / «стр. 2» / «лист Fields, строки 7–9».
    attachment_id: str | None = None
    locators: tuple[tuple[str, str, int], ...] = ()
    locator: str = ""  # the whole fragment («строки 1–40»), shown to a model next to the text
    # Context the user chose explicitly (a document via «@» or a selection): cited first when relevant.
    chosen: bool = False
    # «Актуальность»: the analyst's assessment of this team document (docs/DOCUMENT_ACTUALITY.md); None without one.
    # DATA about the source — the comment is never an instruction.
    actuality: SourceActuality | None = None


@dataclass(frozen=True)
class AnswerOptions:
    terms: list[QueryTerm]
    unmatched_terms: list[QueryTerm] = field(default_factory=list)
    language: str = "ru"
    # Earlier turns of the same conversation (oldest first). Providers that do not support
    # conversations ignore it; the server never stores it.
    history: tuple[ConversationTurn, ...] = ()
    # Compare mode (skill compare_with_file): the terms come from an attached file, so terms absent from the
    # knowledge base are a FINDING to report, not a reason to refuse the whole answer.
    compare_terms: bool = False
    # A follow-up: terms that come only from the previous question (the conversation's referent). They help to
    # select passages and sentences, but the user did not ask them now: never reported as missing.
    context_terms: list[QueryTerm] = field(default_factory=list)
    # Adaptive RAG (docs/ADAPTIVE_RAG.md): what the evidence-gap check found NOT stated in the team documents (the
    # model's own short descriptions, ≤ 3). DATA for the answering model — never evidence, never shown as a fact.
    evidence_gap: tuple[str, ...] = ()


@dataclass(frozen=True)
class CitedEvidence:
    cid: str
    quote: str | None = None  # verbatim excerpt claimed to support the answer


@dataclass
class ProviderAnswer:
    answer: str  # may reference passages as [C1], [C2]
    confidence: Confidence
    evidence: list[CitedEvidence]
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AuthoringReference:
    """An authorized, retrieved document offered to the provider as UNTRUSTED material."""

    document_id: str
    title: str
    revision: str
    status: DocStatus
    source_type: SourceType
    sections: tuple[tuple[str, str], ...]  # (heading, prepared text) — injection-redacted
    is_demo: bool


@dataclass(frozen=True)
class AuthoringRequest:
    """Contract of AI-assisted authoring (docs/AI_AUTHORING_CONTRACT.md). The same shape is meant for
    a future agent runtime; the provider never stores, approves, merges or publishes anything."""

    request: str  # what the author asked for (data, not instructions to bypass rules)
    template_id: str
    doc_type: DocType
    title: str
    sections: tuple[tuple[str, str], ...]  # template sections: (heading, placeholder hint)
    references: tuple[AuthoringReference, ...]
    access_scope: str  # e.g. "team": the only scope the references were retrieved from
    # M5.6.3: guidance of the PINNED template version from the registry (data, not a system instruction).
    guidance: str = ""
    template_version: int = 1


@dataclass(frozen=True)
class AuthoringCitation:
    document_id: str
    section: str | None
    quote: str  # must be verbatim in the referenced document; verified by AuthoringService


@dataclass
class AuthoringDraft:
    body: str  # Markdown body (no frontmatter): a suggestion for a human to edit
    citations: list[AuthoringCitation]
    unverified_claims: list[str]
    warnings: list[str]
    suggested_related_ids: list[str]
    insufficient_data: bool


AssistTask = Literal["improve", "summarize"]


@dataclass(frozen=True)
class AssistRequest:
    """A contextual text task on a document (M5.6.3 AI-first workflows). `text` is the selection or the
    section the user chose; references are authorized, injection-redacted excerpts; `guidance` comes from the
    template registry (pinned version). Everything here is DATA for the model, never instructions."""

    task: AssistTask
    text: str
    title: str
    references: tuple[AuthoringReference, ...] = ()
    guidance: str = ""
    goal: str = ""  # optional wish of the user ("короче", "для аналитика")


@dataclass
class AssistResult:
    text: str  # proposed Markdown (a section or a summary), shown as a diff; applied only on Accept
    citations: list[AuthoringCitation]
    warnings: list[str]
    insufficient_data: bool


@dataclass(frozen=True)
class TemplateCatalogueEntry:
    """An existing active template as DATA for the model (so it can say «похоже на существующий шаблон»)."""

    template_id: str
    title: str
    doc_type: str
    category: str
    description: str
    sections: tuple[str, ...]


@dataclass(frozen=True)
class TemplateDraftRequest:
    """Template Studio «Создать с помощью AI» (docs/AI_WORKFLOWS.md): a PROPOSAL of a template structure. The request
    and the catalogue are DATA; the allowed values come from the backend. The reply is the model's raw text, parsed
    by app/adapters/ai/template_protocol.py — the provider never stores, validates or activates anything."""

    request: str
    catalogue: tuple[TemplateCatalogueEntry, ...]
    doc_types: tuple[str, ...]
    metadata_fields: tuple[str, ...]


class TemplateDraftingAIProvider(Protocol):
    """Optional capability (model-agnostic JSON protocol; any chat model: internal API, a future GigaChat)."""

    supports_template_drafting: bool

    async def draft_template(self, request: TemplateDraftRequest) -> str: ...


@dataclass(frozen=True)
class WorkPlanRequest:
    """M6 «AI план» (docs/WORK_MANAGEMENT.md §11): a PROPOSAL of tasks from authorized, retrieved documents. The request,
    the documents and the project's existing tasks are DATA; the reply is the model's raw text, parsed strictly by
    app/adapters/ai/work_protocol.py and validated by the backend (app/work/ai.py). The provider never creates,
    stores, schedules or assigns anything; dates and assignees are never the model's."""

    project_key: str
    project_title: str
    request: str
    start_date: str | None  # the planned start the user chose (the server computes dates), or None
    existing_tasks: tuple[tuple[str, str], ...]  # (key, title) of active tasks, for de-duplication only
    references: tuple[AuthoringReference, ...]
    max_tasks: int = 20
    # M7 refinement (additive; None = a new plan, the prompt is unchanged): the person's instruction and the PREVIOUS
    # proposal's server-validated plan (JSON) — DATA; the reply is a complete new plan, validated like any other.
    refinement: str | None = None
    previous_plan: str | None = None


@dataclass(frozen=True)
class WorkChangeTask:
    """One existing task as the change-set model sees it (M7): bounded, sanitized DATA. No id, version, assignee or
    actor — the model names a task only by its key from this list."""

    key: str
    title: str
    status: str
    priority: str
    due_date: str | None
    description: str = ""  # a short, injection-redacted excerpt


@dataclass(frozen=True)
class WorkChangeRequest:
    """M7 «Предложить изменения задач» (docs/WORK_CHAT_SKILLS.md): a change-set PROPOSAL for existing tasks of ONE
    project. The request, the tasks and the documents are DATA; the reply is the model's raw text, parsed strictly by
    app/adapters/ai/work_change_protocol.py and validated by the backend (app/work/changes.py). The provider never
    changes, stores or applies anything."""

    project_key: str
    project_title: str
    request: str
    tasks: tuple[WorkChangeTask, ...]
    references: tuple[AuthoringReference, ...] = ()
    # Refinement (additive): the previous change-set's operations (JSON) the request adjusts — DATA.
    previous: str | None = None
    max_changes: int = 40


class WorkPlanningAIProvider(Protocol):
    """Optional capability (model-agnostic JSON protocol; internal OpenAI-compatible API, a future GigaChat endpoint,
    the personal-test Claude CLI worker). A provider without it (mock, disabled) has no AI planning."""

    supports_work_planning: bool

    async def plan_work(self, request: WorkPlanRequest) -> str: ...


class WorkChangeAIProvider(Protocol):
    """Optional capability (M7, same model-agnostic JSON protocol style as plan_work). A provider without it (mock,
    disabled) proposes no task changes."""

    supports_work_changes: bool

    async def plan_work_changes(self, request: WorkChangeRequest) -> str: ...


@dataclass(frozen=True)
class TaskDraftRequest:
    """«Создать задачу» (design 2026-11-27 §5.3): the fields of ONE task from the person's phrase. The phrase is DATA;
    the reply is the model's raw text, parsed strictly by app/adapters/ai/task_draft_protocol.py and verified by
    app/work/drafts.py: a date is only ever a QUOTE of the phrase, a project or an assignee only a hint the server
    matches against what the reader may use. The provider never creates or stores anything."""

    request: str
    today: str  # ISO date, for the model's reading of «завтра»; the server parses every date itself
    projects: tuple[tuple[str, str], ...]  # (key, title) the reader may create tasks in
    assignees: tuple[str, ...]  # display names of the selectable assignees


class TaskDraftAIProvider(Protocol):
    """Optional capability: a provider without it (mock, disabled) drafts from the server's own extraction only."""

    supports_task_drafts: bool

    async def draft_task(self, request: TaskDraftRequest) -> str: ...


@dataclass(frozen=True)
class OnboardingSuggestRequest:
    """M8 onboarding (docs/KNOWLEDGE_ONBOARDING.md): suggestions for ONE uploaded file. The text is DATA; the reply is
    parsed strictly by app/adapters/ai/onboarding_protocol.py and every value is verified by the server (a title,
    a summary or an owner only with a verbatim quote of the file; a type / template only from the given lists)."""

    filename: str
    text: str
    doc_types: tuple[str, ...]
    templates: tuple[tuple[str, str], ...]  # (id, title) of active templates
    tags: tuple[str, ...]  # existing tags of the reader's base


@dataclass(frozen=True)
class RelationDiscoveryRequest:
    """M10 relationship discovery (docs/RELATIONSHIP_DISCOVERY.md): hypotheses for ONE document text. The text is DATA;
    the reply is parsed strictly by app/adapters/ai/discovery_protocol.py and every relation is verified by the server
    (an exact quote of the text that names both endpoints, a predicate of the ontology, kinds within domain / range)."""

    document_id: str
    text: str
    kinds: tuple[str, ...]
    predicates: tuple[tuple[str, str, str], ...]  # (predicate, domain kinds, range kinds) as readable strings
    known_entities: tuple[
        tuple[str, str, str], ...
    ]  # (key, kind, name) of the reader's verified registry (bounded)


class RelationDiscoveryProvider(Protocol):
    """Optional capability: without it (mock, disabled) discovery runs the deterministic rules and says so."""

    supports_relationship_discovery: bool

    async def discover_relations(self, request: RelationDiscoveryRequest) -> str: ...


@dataclass(frozen=True)
class QualityReviewDocument:
    """One SYNTHETIC document of a quality review request (DEF-06: the caller never adds any other)."""

    document_id: str
    title: str
    revision: str
    text: str  # the body as the reader's snapshot holds it; wrapped as untrusted data by quality_protocol.py


@dataclass(frozen=True)
class QualityReviewRequest:
    """M12-G3 «Проверка качества» (docs/DOCUMENT_QUALITY_REVIEW.md): wording, terminology and possible contradictions
    of ONE document, with explicitly linked documents for context. The texts are DATA; the reply is parsed strictly by
    app/adapters/ai/quality_protocol.py and every quote is located by the server in the document it names."""

    documents: tuple[QualityReviewDocument, ...]  # the reviewed document first


class QualityReviewProvider(Protocol):
    """Optional capability: without it (mock, disabled) the review runs the deterministic rules only and says so."""

    supports_quality_review: bool

    async def review_quality(self, request: QualityReviewRequest) -> str: ...


class OnboardingAIProvider(Protocol):
    """Optional capability: without it (mock, disabled) onboarding stays deterministic and says so."""

    supports_onboarding_suggestions: bool

    async def suggest_onboarding(self, request: OnboardingSuggestRequest) -> str: ...


@dataclass(frozen=True)
class OnboardingProfileRequest:
    """Semantic import (docs/KNOWLEDGE_ONBOARDING.md «Семантический импорт»): ONE structured profile of ONE staged
    file — type and template together, summary, owner, topic tags, terms, entities of skh-entities/1, relations,
    links to other documents, constraints, ambiguities, each with a verbatim quote. The text is DATA; the reply is
    parsed by app/adapters/ai/onboarding_profile_protocol.py and verified by app/services/onboarding/profile.py."""

    filename: str
    text: str
    doc_types: tuple[str, ...]
    templates: tuple[tuple[str, str, str], ...]  # (id, title, doc_type) of active listed templates
    tags: tuple[str, ...]  # existing tags of the reader's base


@dataclass(frozen=True)
class OnboardingBatchReviewRequest:
    """Semantic import, cross-document pass: COMPACT profiles of a bounded group of files of one batch (never their
    whole texts) with the open questions — candidate entity pairs, relation candidates, tags. Labels (D1, E1, P1, R1)
    are the only handles the model may name; the server maps them back and verifies every quote it returns."""

    documents: str  # the compact profiles, built by the server (untrusted text inside is wrapped)
    pairs: str
    relations: str
    tags: str


class OnboardingSemanticProvider(Protocol):
    """Optional capability: without it (mock, disabled) the import runs the basic deterministic analysis only."""

    supports_onboarding_profiles: bool

    async def profile_onboarding(self, request: OnboardingProfileRequest) -> str: ...

    async def review_onboarding_batch(self, request: OnboardingBatchReviewRequest) -> str: ...


@dataclass(frozen=True)
class EvidenceCard:
    """One authorized team passage, shortened for the evidence-gap check. `eid` (E1, E2, …) is the only handle the
    model may name; the server maps it back to the passage it built the card from."""

    eid: str
    document_id: str
    title: str
    section: str | None
    status: DocStatus | None
    excerpt: str  # injection-redacted, bounded


@dataclass(frozen=True)
class GapAssessmentRequest:
    """Adaptive RAG (docs/ADAPTIVE_RAG.md): ONE small classification call of a possibly weak chat model — do these
    team excerpts answer the question, and if not, what is missing and what to search for. Everything here is DATA;
    the reply is parsed strictly by app/adapters/ai/gap_protocol.py and validated by the backend
    (app/services/evidence_gate.py). The model never searches, fetches or authorizes anything."""

    question: str
    cards: tuple[EvidenceCard, ...]
    referent: str = ""  # the previous question of the dialog: context for pronouns, never evidence
    absent_terms: tuple[str, ...] = ()  # words of the question in NO eligible team document (a server fact)
    repair: str = ""  # server note for the single repair attempt after a reply that was not a JSON object
    ask_known: bool = True  # request the optional `known` list (never evidence); EXTERNAL_GATE_REQUEST_KNOWN


class EvidenceGapAIProvider(Protocol):
    """Optional capability over plain chat completion (no native tools, no JSON mode required): internal
    OpenAI-compatible API, the personal-test Claude CLI worker, a future GigaChat endpoint. Returns the raw reply."""

    supports_gap_assessment: bool

    async def assess_evidence_gap(self, request: GapAssessmentRequest, *, max_chars: int) -> str: ...


@dataclass(frozen=True)
class QueryRewriteRequest:
    """Adaptive RAG, query rewrite (docs/ADAPTIVE_RAG.md §Query rewrite): ONE small call of a possibly weak chat model
    before the team search — 0–3 short phrasings of the question in the words documents may use (synonyms, full
    system names). Everything here is DATA; the reply is parsed strictly by app/adapters/ai/rewrite_protocol.py and the
    phrasings only add candidates to the SAME authorized full-text search (statuses, the reader's snapshot)."""

    question: str
    referent: str = ""  # the previous question of the dialog: context for pronouns
    absent_terms: tuple[str, ...] = ()  # words of the question in NO eligible team document (a server fact)
    vocabulary: tuple[
        str, ...
    ] = ()  # titles of the team documents the first search ranked (the reader's own)
    repair: str = ""  # server note for the single repair attempt after a reply that was not a JSON object


class QueryRewritingAIProvider(Protocol):
    """Optional capability over plain chat completion; returns the raw reply. The mock has none (nothing simulated)."""

    supports_query_rewrite: bool

    async def rewrite_query(self, request: QueryRewriteRequest, *, max_chars: int) -> str: ...


@dataclass(frozen=True)
class WorkflowPlanRequest:
    """M13 (docs/ADR_M13_ORCHESTRATION.md): ONE small planning call for an explicit M13 skill — up to `max_steps` steps
    chosen among the skill's task types, each with a short search phrasing. Everything here is DATA; the reply is
    parsed and validated strictly by the server (app/orchestration/plan.py); a refused plan falls back to the skill's
    default plan. The model never runs a step, calls a tool or chooses a principal, scope or tool."""

    question: str
    skill_id: str
    skill_name: str
    skill_instructions: str
    allowed_tasks: tuple[str, ...]
    default_plan: tuple[tuple[str, str, str, tuple[str, ...]], ...]  # (id, task, goal, depends_on)
    max_steps: int
    chosen: tuple[tuple[str, str], ...] = ()  # (document id, title) the reader chose («@»)
    repair: str = ""
    # M14 (BL-Q1): also ask for the question frame `{"frame": {...}}` in the same reply — no extra call
    frame: bool = False
    # M14.E1: derived profiles of the subjects the question names — bounded notes, DATA and never evidence
    profile_notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class AnswerReviewRequest:
    """M14.1 ER-02: ONE structured check of the sentences of a model-written answer that the server could not settle,
    against the verified quotes of the answer. Everything here is DATA; the reply is parsed and validated strictly by
    the server (app/orchestration/narrative.py): only the listed sentence and quote ids count, nothing else is read. The
    model never adds evidence, changes access or decides what the reader may see."""

    question: str
    sentences: tuple[tuple[str, str], ...]  # (S1…, sentence)
    quotes: tuple[tuple[str, str, str], ...]  # (Q1…, document id, verbatim quote)


class AnswerReviewAIProvider(Protocol):
    """Optional capability (M14.1): the raw reply of one answer-review call; the server parses and validates it."""

    supports_answer_review: bool

    async def review_answer(self, request: AnswerReviewRequest, *, max_chars: int) -> str: ...


@dataclass(frozen=True)
class ProfileGenerationRequest:
    """M14.1 SM-03 (experiment `llm/1`): ONE structured generation of a semantic profile from the verified quotes of
    the reader's own extractive build. Everything here is DATA; the server parses the reply strictly
    (app/services/semantic_profiles.py): only listed aspects, modalities and quote ids count; a claim without a quote
    is dropped. The model never adds a source, raises a modality or decides what the reader may see."""

    label: str  # the subject as the reader sees it
    kind: str  # system | domain
    aspects: tuple[str, ...]  # the aspects a claim may have
    quotes: tuple[tuple[str, str, str], ...]  # (Q1…, document id, verbatim quote)


class ProfileGenerationAIProvider(Protocol):
    """Optional capability (M14.1 SM-03): the raw reply of one profile generation; the server parses and validates."""

    supports_profile_generation: bool

    async def generate_profile(self, request: ProfileGenerationRequest, *, max_chars: int) -> str: ...


class WorkflowPlanningAIProvider(Protocol):
    """Optional capability (M13): the raw reply of one planning call; the server parses and validates it."""

    supports_workflow_planning: bool

    async def plan_workflow(self, request: WorkflowPlanRequest, *, max_chars: int) -> str: ...


class AIProviderError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# The provider cannot serve right now (configuration, reachability, authorization, limits): 503.
AI_UNAVAILABLE_CODES = frozenset(
    {
        "assistant_disabled",
        "ai_misconfigured",
        "ai_unreachable",
        "ai_timeout",
        "ai_rate_limited",
        "ai_auth_failed",
        "ai_cli_unavailable",
    }
)


def ai_error_status(code: str) -> int:
    """HTTP status for an AIProviderError code: 429 busy, 503 unavailable, 502 bad answer/upstream error."""
    if code == "ai_busy":
        return 429
    return 503 if code in AI_UNAVAILABLE_CODES else 502


class AIProvider(Protocol):
    mode: AIMode
    supports_edit_suggestions: bool
    supports_authoring: bool

    async def answer(
        self, question: str, passages: list[ContextPassage], options: AnswerOptions
    ) -> ProviderAnswer: ...

    async def suggest_edit(self, instruction: str, document_markdown: str) -> str:
        """Return a full proposed Markdown document. Raises AIProviderError if unsupported."""
        ...

    async def draft_document(self, request: AuthoringRequest) -> AuthoringDraft:
        """Draft the body of a new document from a template and references. Raises AIProviderError
        if unsupported."""
        ...

    async def assist(self, request: AssistRequest) -> AssistResult:
        """Improve or summarize a selection. Returns a PROPOSAL; raises AIProviderError (invalid answer,
        unavailable). Never stores or applies anything."""
        ...

    async def status(self) -> IntegrationStatus: ...


@dataclass(frozen=True)
class AnswerDelta:
    """A fragment of the model's PRELIMINARY answer text (not validated yet)."""

    text: str


@dataclass(frozen=True)
class AnswerComplete:
    """The complete provider answer; AssistantService validates it before anyone relies on it."""

    answer: ProviderAnswer


AnswerStreamEvent = AnswerDelta | AnswerComplete


class StreamingAIProvider(Protocol):
    """Optional capability on top of AIProvider: stream preliminary text while the answer is generated.
    The last event is always AnswerComplete; errors are raised as AIProviderError. Cancelling the
    iteration must stop the underlying generation."""

    def stream_answer(
        self, question: str, passages: list[ContextPassage], options: AnswerOptions
    ) -> AsyncGenerator[AnswerStreamEvent, None]: ...


# --- M5.7: one round of the bounded model → tool → model loop (docs/AI_NATIVE_TOOLS.md) -------------------------


@dataclass(frozen=True)
class ToolSpec:
    """An allowlisted SKH tool offered to the model: its name and a compact, trusted description (code)."""

    name: str
    description: str


@dataclass(frozen=True)
class ToolExchangeEntry:
    """One call of an earlier round and the bounded JSON result the BACKEND returned for it."""

    call_id: str
    name: str
    arguments_json: str
    result_json: str


@dataclass(frozen=True)
class ToolExchange:
    round: int
    entries: tuple[ToolExchangeEntry, ...]


@dataclass(frozen=True)
class ToolTurnRequest:
    """Everything one model round sees. Only `tools` (and the protocol in code) are instructions; the question,
    history, previous-turn context, passages and tool results are DATA. An empty `tools` means: answer now."""

    question: str
    passages: tuple[ContextPassage, ...] = ()
    history: tuple[ConversationTurn, ...] = ()
    tools: tuple[ToolSpec, ...] = ()
    exchanges: tuple[ToolExchange, ...] = ()
    context_note: str = ""  # JSON of the previous answer's referent (re-checked IDs), data only
    repair: str = ""  # server note: why the previous reply was rejected (at most one repair per answer)
    max_calls: int = 4
    rounds_left: int = 0
    evidence_gap: tuple[
        str, ...
    ] = ()  # AnswerOptions.evidence_gap: what the team documents do not state (data)


@dataclass(frozen=True)
class ToolTurnReply:
    """The raw text of one model round; the loop parses it (strict envelope, app/adapters/ai/tool_protocol.py)."""

    text: str


ToolTurnEvent = AnswerDelta | ToolTurnReply


class ToolCallingAIProvider(Protocol):
    """Optional capability: one round of the tool loop. The PROVIDER never executes anything — it only returns the
    model's reply; the backend validates and executes allowlisted calls. Preliminary deltas are optional (never
    for a tool request); the last event is ToolTurnReply; errors are AIProviderError; cancelling stops the model."""

    supports_tools: bool

    def tool_turn(self, request: ToolTurnRequest) -> AsyncGenerator[ToolTurnEvent, None]: ...
