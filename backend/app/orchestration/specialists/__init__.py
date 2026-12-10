"""Specialists: bounded server operations, one per task type. A specialist reads ONLY through `StepContext.call` (the
`SystemToolExecutor` with the skill's read-only allowlist and the workflow's pinned reader snapshot, counted against
the shared budget) and through `StepContext.doc` (the same pinned snapshot, eligible statuses only). It returns
CANDIDATE evidence; nothing it returns is a fact until the validator re-checks the quote."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.assistant_tools import ToolArgumentError, validate_call
from app.domain.models import AskRequest, DocStatus, DocumentRecord, SystemFact, UserContext
from app.domain.workflow import ConflictClass, GapCategory, NextAction, OutlineInfo, StepReason
from app.orchestration.limits import Budget, WorkflowLimits
from app.orchestration.plan import PlannedStep
from app.services.assistant_tools import (
    SystemToolExecutor,
    ToolContext,
    ToolFailure,
    ToolResult,
    failure_result,
)

logger = logging.getLogger("skh.orchestration")


@dataclass
class Candidate:
    """A quote a specialist wants to use as a fact. `key` lets claims / conflicts / gaps refer to it."""

    key: str
    document_id: str
    quote: str
    statement: str = ""


@dataclass
class ClaimDraft:
    subject: str
    predicate: str
    value: str | None
    candidate_key: str
    negated: bool = False
    conditional: bool = False


@dataclass
class ConflictDraft:
    classification: ConflictClass
    subject: str
    predicate: str
    candidate_keys: list[str]
    explanation: str


@dataclass
class GapDraft:
    category: GapCategory
    topic: str
    explanation: str
    document_id: str | None = None
    candidate_keys: list[str] = field(default_factory=list)


@dataclass
class LinkDraft:
    source: str
    target: str
    relation: str
    via: list[str]
    direction: str  # in | out | path | flow
    status: str | None = None
    candidate_key: str | None = None
    # M14 (additive): the stored edge as `graph_inspect` returned it
    graph: str = "document"
    edge_id: str | None = None
    label: str | None = None
    source_label: str | None = None
    target_label: str | None = None
    eligibility: str | None = None
    declared_in: list[str] = field(default_factory=list)
    revisions: list[str] = field(default_factory=list)
    flow: tuple[str, str] | None = None
    path: int | None = None
    named_by: list[str] = field(default_factory=list)  # documents that gave the entity names shown
    path_id: str | None = None  # M14.1: the path (`PathDraft.path_id`) this link is an edge of


@dataclass
class PathDraft:
    """M14.1 (order §9.2): a found path — its edges are the step's `links` with this `path_id`, in walk order."""

    path_id: str
    graph: str
    meaning: str  # data_flow | dependency | connected
    asked_from: str
    asked_to: str
    reverse: bool
    nodes: list[str]
    edge_ids: list[str]
    traversal: list[str]
    eligibility: str
    truncation: list[str] = field(default_factory=list)
    found: int | None = None
    shown: int = 1


@dataclass
class FlowDraft:
    """M14: a derived data flow source → via → target (two declared edges of one integration)."""

    source: str
    via: str
    target: str
    edge_ids: list[str]
    eligibility: str
    labels: dict[str, str] = field(default_factory=dict)
    named_by: list[str] = field(default_factory=list)


@dataclass
class Excluded:
    document_id: str
    title: str
    status: str
    reason: str


@dataclass
class StepOutput:
    candidates: list[Candidate] = field(default_factory=list)
    claims: list[ClaimDraft] = field(default_factory=list)
    conflicts: list[ConflictDraft] = field(default_factory=list)
    gaps: list[GapDraft] = field(default_factory=list)
    inferences: list[tuple[str, list[str]]] = field(default_factory=list)  # (statement, candidate keys)
    unknowns: list[str] = field(default_factory=list)  # what was looked for and not found (server text)
    excluded: list[Excluded] = field(default_factory=list)
    links: list[LinkDraft] = field(default_factory=list)
    flows: list[FlowDraft] = field(default_factory=list)  # M14
    paths: list[PathDraft] = field(default_factory=list)  # M14.1
    facts: list[SystemFact] = field(
        default_factory=list
    )  # server facts of the tools (graph), shown as provenance
    outline: OutlineInfo | None = None  # section evidence_ids are CANDIDATE keys until the engine maps them
    next_actions: list[NextAction] = field(default_factory=list)
    proposal_id: str | None = None
    notes: list[str] = field(default_factory=list)
    partial: bool = False
    reasons: list[StepReason] = field(
        default_factory=list
    )  # M14.1 ER-09: why the step searched / looked up more
    # M14 (review P2-1): entity name shown in free text (unknowns) -> the documents that gave it; a name whose document
    # the reader lost or that changed before the answer leaves takes the text that shows it along
    names: dict[str, set[str]] = field(default_factory=dict)


@dataclass
class StepContext:
    user: UserContext
    request: AskRequest
    question: str
    documents: tuple[DocumentRecord, ...]  # the documents the reader chose («@»), already visible
    snapshot: KnowledgeSnapshot  # pinned for the whole workflow
    tool_context: ToolContext
    executor: SystemToolExecutor
    budget: Budget
    limits: WorkflowLimits
    services: dict[str, Any]  # read-only services a specialist may use (graph, templates, workflows, …)
    prior: dict[str, StepOutput] = field(default_factory=dict)  # outputs of the steps this one depends on
    generation: str = ""  # index generation label of the pinned snapshot
    skill_version: str = ""
    # M14.1 (order §10.2): the checked question frame steers the steps — direction, time, aspects, focus; the
    # documents it EXCLUDES are absent for every step (not quoted, not a link end or declaration, not searched)
    frame: Any = None
    calls: int = 0
    refused: int = 0
    tools: list[str] = field(default_factory=list)  # names of the tools called (trace; no arguments)
    _cids: list[int] = field(default_factory=lambda: [1])

    async def call(self, tool: str, arguments: dict[str, Any]) -> ToolResult | None:
        """One read-only tool call through the executor. None: the workflow's call budget is spent (not made)."""
        operation = str(arguments.get("operation") or "-")[:40]
        try:
            name, args = validate_call(tool, arguments, self.executor.available(self.tool_context))
        except ToolArgumentError as exc:
            return failure_result(tool[:64], operation, ToolFailure(exc.code, exc.code, exc.message))
        if not self.budget.take_call():
            self.refused += 1
            return None
        self.calls += 1
        if name not in self.tools:
            self.tools.append(name)
        timeout = max(min(self.limits.tool_timeout_seconds, self.budget.remaining()), 0.001)
        try:
            result = await asyncio.wait_for(
                self.executor.execute(
                    self.tool_context, name, args, fact_ref=f"F{self.calls}", cid_start=self._cids[0]
                ),
                timeout,
            )
        except TimeoutError:
            return failure_result(
                name, operation, ToolFailure("timeout", "timeout", "Инструмент не ответил вовремя.")
            )
        except Exception as exc:  # never a payload or a traceback
            logger.error("workflow tool %s failed: %s", name, type(exc).__name__)
            return failure_result(
                name, operation, ToolFailure("error", "internal_error", "Ошибка инструмента.")
            )
        self._cids[0] += len(result.passages)
        return result

    @property
    def excluded(self) -> frozenset[str]:
        """The documents the reader excluded in the question («кроме X», «не используя X») — M14.1 ER-01."""
        return frozenset(self.frame.excluded) if self.frame is not None else frozenset()

    def doc(self, document_id: str) -> DocumentRecord | None:
        """A document of the pinned reader snapshot in an eligible status; None otherwise (hidden = absent). A document
        the reader excluded is absent too: no step uses it, in no form."""
        doc = self.snapshot.get(document_id)
        if doc is None or doc.status not in self.tool_context.allowed_statuses or doc.id in self.excluded:
            return None
        return doc

    def visible_ineligible(self, document_id: str) -> DocumentRecord | None:
        """A document the reader CAN see but that is not eligible as evidence here (draft, deprecated, …). An excluded
        document is neither: the reader left it out, its status is no reason."""
        doc = self.snapshot.get(document_id)
        if doc is None or doc.id in self.excluded:
            return None
        return doc if doc.status not in self.tool_context.allowed_statuses else None

    @property
    def approved_only(self) -> bool:
        return self.tool_context.allowed_statuses == frozenset({DocStatus.approved})


Specialist = Callable[[StepContext, PlannedStep], Awaitable[StepOutput]]


async def not_available(ctx: StepContext, step: PlannedStep) -> StepOutput:
    """A task type whose specialist is not part of this build: the step is skipped, honestly."""
    return StepOutput(notes=["Этот шаг пока недоступен."], partial=True)


def build_specialists() -> dict[str, Specialist]:
    from app.orchestration.specialists.coauthor import coauthor_outline
    from app.orchestration.specialists.gaps import knowledge_gaps
    from app.orchestration.specialists.graph import graph_analysis
    from app.orchestration.specialists.research import research

    return {
        "research": research,
        "graph_analysis": graph_analysis,
        "knowledge_gaps": knowledge_gaps,
        "coauthor_outline": coauthor_outline,
    }
