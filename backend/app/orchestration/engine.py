"""WorkflowOrchestrator: runs an explicit M13 skill as a bounded, verifiable process.

plan (model proposal validated, or the skill's default) → steps by dependency level (≤ 2 at once, one pinned reader
snapshot, the skill's read-only tools, one shared budget) → validator (every quote re-checked; a document changed
meanwhile is stale) → optional narrative of the existing answer pipeline over the VERIFIED passages only (no retrieval
of its own, no tools) → the server's typed answer. NDJSON events in between; closing the stream cancels the steps.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import AsyncGenerator, Callable
from typing import TYPE_CHECKING, Any, cast

from app.adapters.ai.base import AIProviderError, AnswerReviewRequest, ContextPassage, WorkflowPlanRequest
from app.adapters.knowledge.base import KnowledgeSnapshot
from app.config import Settings
from app.domain.models import AskResponse, DocStatus, ExcludedSource, ProposalRef, SystemFact, UserContext
from app.domain.profiles import ProfileInfo
from app.domain.status_labels import status_label
from app.domain.workflow import (
    QUOTE_KINDS,
    ClaimInfo,
    ConflictItem,
    DerivedFlowInfo,
    EvidenceItem,
    GapItem,
    LinkInfo,
    NarrativeReview,
    NextAction,
    OutlineInfo,
    OutlineSection,
    PathInfo,
    ScopeStatement,
    TraceStepInfo,
    WorkflowResult,
    WorkflowState,
    WorkflowStepInfo,
    WorkflowTrace,
)
from app.errors import ApiError
from app.orchestration import narrative
from app.orchestration.claims import PREDICATE_LABEL, analyse, uncovered
from app.orchestration.compose import STATE_NOTES, compose
from app.orchestration.evidence_map import apply_frame, consistent_flows, map_claims
from app.orchestration.focus import apply_focus, question_focus
from app.orchestration.frame import QuestionFrame, checked_frame, question_excluded, rule_frame
from app.orchestration.graph_check import (
    forget_lost,
    graph_now,
    names_lost,
    needs_entities,
    recheck_facts,
    recheck_links,
    settle_paths,
)
from app.orchestration.limits import PLAN_TIMEOUT_SECONDS, Budget, WorkflowLimits
from app.orchestration.plan import PlannedStep, PlanRejected, default_plan, levels, plan_frame, validate_plan
from app.orchestration.skills import RuntimeSkill, runtime_skill
from app.orchestration.specialists import Specialist, StepContext, StepOutput, build_specialists
from app.orchestration.validator import Verified, verify
from app.services import semantic_profiles as profiles
from app.services.assistant import AskExtras, AssistantService, prepare_passage_text
from app.services.assistant_tools import SystemToolExecutor, ToolContext
from app.services.dependencies import Dependencies
from app.services.knowledge import KnowledgeService
from app.services.prepared_text import lay_out, prepare

if TYPE_CHECKING:
    from app.services.skills import AskPlan

logger = logging.getLogger("skh.orchestration")
# M14 (owner decision O-2): skills that plan with the model under M14 only to get the question frame
FRAME_PLANNING_SKILLS = frozenset({"explain_graph"})

# The worker runs one request at a time (CLAUDE_WORKER_MAX_CONCURRENCY=1): «busy» is not «unavailable» — the reader can
# repeat the request in a minute. The code stays in the trace (`plan_rejected`), never in the text (M13.1 R6.5).
MODEL_BUSY = "Модель занята другим запросом"


def _model_note(exc: AIProviderError) -> str:
    return f"{MODEL_BUSY}." if exc.code == "ai_busy" else f"Модель недоступна ({exc.code})."


NOT_CHECKED = [
    "Confluence",
    "GitLab вне опубликованного снимка базы",
    "документы, недоступные вам",
    "другие системы банка",
]
SYNTHESIS_SECTION_CHARS = 1_200
MIN_SYNTHESIS_SECONDS = 1.0
# M14.1 ER-02: the answer review is skipped (the text is marked unchecked) below this
MIN_REVIEW_SECONDS = 2.0
REVIEW_TIMEOUT_SECONDS = 15.0
REVIEW_MAX_CHARS = 6_000


def workflow_reads(plan: AskPlan, outputs: dict[str, StepOutput], profile_docs: set[str]) -> Dependencies:
    """M14.1 SEC-03: every document the workflow READ so far — each tool result, counted or shown (`plan.read`), the
    chosen documents, each candidate quote's document, the documents that gave a shown name, the manifests of the
    profiles the plan or the answer used."""
    deps = Dependencies()
    deps.add(plan.read)
    deps.documents.update(d.id for d in plan.documents)
    for output in outputs.values():
        deps.documents.update(c.document_id for c in output.candidates)
        for named in output.names.values():
            deps.documents.update(named)
    deps.documents.update(profile_docs)
    return deps


def reads_lost(deps: Dependencies, current: KnowledgeSnapshot) -> bool:
    """A document the workflow read is no longer in the reader's snapshot (or the read set cannot be trusted)."""
    return deps.documents_hidden(lambda doc_id: current.get(doc_id) is not None)


def allowed_statuses(include_drafts: bool, include_deprecated: bool) -> frozenset[DocStatus]:
    allowed = {DocStatus.approved}
    if include_drafts:
        allowed |= {DocStatus.draft, DocStatus.in_review}
    if include_deprecated:
        allowed.add(DocStatus.deprecated)
    return frozenset(allowed)


class WorkflowOrchestrator:
    def __init__(
        self,
        *,
        assistant: AssistantService,
        knowledge: KnowledgeService,
        executor: SystemToolExecutor,
        settings: Settings,
        services: dict[str, Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._assistant = assistant
        self._knowledge = knowledge
        self._executor = executor
        self._services = services or {}
        self._clock = clock
        self.limits = WorkflowLimits.from_settings(settings)
        self.specialists: dict[str, Specialist] = build_specialists()
        # Operator / test override of a skill's default plan: skill id -> ((id, task[, depends_on]), …)
        self.default_plans: dict[str, tuple[tuple[Any, ...], ...]] = {}

    @property
    def provider(self) -> Any:
        return self._assistant.provider

    def now(self) -> float:
        """The orchestrator's monotonic clock: a workflow's deadline starts at this value (M13.1 R2)."""
        return self._clock()

    async def timed_snapshot(self, user: UserContext, started: float) -> KnowledgeSnapshot:
        """The reader's snapshot of a workflow, taken inside its wall budget: a repository that does not answer
        before the deadline ends the request (504) instead of starting a workflow with no time left."""
        left = self.limits.wall_seconds - (self._clock() - started)
        try:
            async with asyncio.timeout(max(left, 0.001)):
                return await self._knowledge.snapshot(user)
        except TimeoutError:
            logger.warning(
                "workflow snapshot did not answer within the budget (%.1f s)", self.limits.wall_seconds
            )
            # M14.1 PF-04: the cause is not known — a slow repository or a server busy with other requests
            raise ApiError(
                504,
                "workflow_timeout",
                "Не удалось начать ответ за время процесса: база знаний отвечала медленно или сервер был занят. "
                "Повторите запрос позже.",
            ) from None

    def budget_contract(self) -> dict[str, float]:
        """The effective ceilings of every M13 workflow (stricter-of, ADR §2.2) as published in a skill descriptor."""
        return {
            "max_steps": self.limits.max_steps,
            "max_tool_calls": self.limits.max_tool_calls,
            "max_model_rounds": self.limits.max_model_rounds,
            "max_parallel": self.limits.max_parallel,
            "max_depth": self.limits.max_depth,
            "wall_seconds": self.limits.wall_seconds,
        }

    # --- plan ------------------------------------------------------------------------------------------------------
    def _default(self, skill: RuntimeSkill) -> tuple[PlannedStep, ...]:
        override = self.default_plans.get(skill.id)
        if not override:
            return default_plan(skill)
        return tuple(
            PlannedStep(str(s[0]), s[1], skill.default_plan[0].goal, tuple(s[2]) if len(s) > 2 else ())
            for s in override
        )

    @property
    def m14(self) -> bool:
        """M14 graph evidence is on (the container sets it only together with M13)."""
        return bool(self._services.get("m14"))

    async def _current(
        self, user: UserContext, budget: Budget, operation_id: str
    ) -> KnowledgeSnapshot | None:
        """The reader's snapshot NOW, within the reserve up to the deadline itself (never beyond it); None in time."""
        try:
            async with asyncio.timeout(max(budget.hard_remaining(), 0.001)):
                return await self._knowledge.snapshot(user)
        except TimeoutError:
            logger.warning(
                "workflow re-check snapshot did not answer before the deadline op=%s", operation_id
            )
            return None

    def _withheld(
        self,
        skill: RuntimeSkill,
        plan: AskPlan,
        snapshot: KnowledgeSnapshot,
        generation: str,
        operation_id: str,
        budget: Budget,
    ) -> list[dict[str, Any]]:
        """M14.1 SEC-03: a document the workflow read was lost before the answer was final. The answer is withheld
        whole and is the same whatever was lost and whatever was read: no step, count, trace, fact, quote or
        warning — only the neutral reason (world N never read it; the worlds must not be told apart)."""
        result = WorkflowResult(skill_id=skill.id, skill_version=skill.version, state="sources_changed")
        response = compose(
            result,
            snapshot=snapshot,
            synthesis=None,
            system_facts=[],
            excluded=[],
            unknowns=[],
            notes=[],
            skill=plan.skill_ref,
            mode=self.provider.mode,
            instructions_version=self._assistant.instructions_version,
            generation=generation,
            actuality=self._knowledge.source_actuality,
        )
        # the neutral reason is the whole answer («insufficient evidence» would be a claim about the base)
        response = response.model_copy(update={"answer": STATE_NOTES["sources_changed"], "warnings": []})
        logger.info(  # codes and counts only, server-side
            "workflow withheld skill=%s op=%s reason=sources_changed tool_calls=%d model_calls=%d ms=%d",
            skill.id,
            operation_id,
            budget.tool_calls,
            budget.model_calls,
            budget.elapsed_ms(),
        )
        return [
            {"type": "workflow_completed", "state": result.state},
            {"type": "status", "stage": "validating"},
            {"type": "final", "response": response.model_dump(mode="json")},
        ]

    async def _found_profiles(
        self,
        question: str,
        snapshot: KnowledgeSnapshot,
        generation: str,
        allowed: frozenset[str],
        excluded: frozenset[str] = frozenset(),
    ) -> list[ProfileInfo]:
        store = self._services.get("profiles")
        egraphs = self._services.get("entity_graph")
        if store is None or egraphs is None or not self.m14:
            return []
        try:  # M14.1 GR-09: no profile stands on an older generation's projection
            egraph = await egraphs.current_for(snapshot, generation)
        except ApiError:
            return []
        found = [
            await store.fetch(s, snapshot, egraph, allowed)
            for s in profiles.mentioned(question, egraph, snapshot, allowed, store.scopes)
        ]
        # M14.1 ER-01: a profile that stands on a source the question excludes is not used at all
        return [p for p in found if p is not None and not _stands_on(p, excluded)]

    async def _profile_notes(
        self,
        question: str,
        snapshot: KnowledgeSnapshot,
        generation: str,
        allowed: frozenset[str],
        read: set[str] | None = None,
        excluded: frozenset[str] = frozenset(),
    ) -> tuple[str, ...]:
        """M14.E1: one bounded note per profile the question names (purpose and boundary leads) for the plan call;
        `read` gets every document those profiles read (M14.1 SEC-03: the plan stands on them)."""
        store = self._services.get("profiles")
        egraphs = self._services.get("entity_graph")
        if store is None or egraphs is None or not self.m14:
            return ()
        try:  # M14.1 GR-09
            egraph = await egraphs.current_for(snapshot, generation)
        except ApiError:
            return ()
        notes: list[str] = []
        for subject in profiles.mentioned(question, egraph, snapshot, allowed, store.scopes):
            profile = await store.fetch(subject, snapshot, egraph, allowed)
            if profile is None:
                continue
            if read is not None:
                read.update(entry.document_id for entry in profile.manifest)
            if _stands_on(profile, excluded):
                continue  # M14.1 ER-01: the plan call never sees what an excluded source says
            # the leads go to the model: neutralised like every retrieved passage (an instruction in a source is data)
            # M14.1 SM-01: only what a current source asserts — an outdated or unclear purpose is not a plan hint
            leads = [
                prepare_passage_text(c.text)[0]
                for c in profile.claims
                if c.aspect in ("purpose", "boundary") and c.modality == "asserted"
            ]
            notes.append(f"{profile.label}: " + " / ".join(leads)[: profiles.NOTE_CHARS])
        return tuple(notes)

    @property
    def m14_evidence(self) -> bool:
        """M14 evidence reasoning (frame, T20, claim mapping) is on: M14 on and not the B_graph ablation."""
        return self.m14 and bool(self._services.get("m14_evidence", True))

    async def _plan(
        self, skill: RuntimeSkill, plan: AskPlan, budget: Budget, notes: tuple[str, ...] = ()
    ) -> tuple[tuple[PlannedStep, ...], str, str | None, int, object | None]:
        """(steps, plan source, why a model plan was refused, duration ms, the model's frame object or None)."""
        started = self._clock()
        provider = self.provider
        # M14 (O-2): explain_graph plans with the model too, so the question frame comes from the same call
        planning = skill.model_planning or (self.m14_evidence and skill.id in FRAME_PLANNING_SKILLS)
        if not (planning and getattr(provider, "supports_workflow_planning", False)):
            return self._default(skill), "default", None, 0, None
        request = WorkflowPlanRequest(
            question=plan.request.question,
            skill_id=skill.id,
            skill_name=skill.name,
            skill_instructions=skill.instructions,
            allowed_tasks=skill.allowed_tasks,
            default_plan=tuple((s.id, s.task, s.goal, s.depends_on) for s in skill.default_plan),
            max_steps=self.limits.max_steps,
            chosen=tuple((d.id, d.title) for d in plan.documents),
            frame=self.m14_evidence,
            profile_notes=notes,
        )
        rejected: str | None = None
        for attempt in range(1 + self.limits.repairs):
            if not budget.take_model_call():
                rejected = rejected or "budget"
                break
            try:
                async with asyncio.timeout(max(min(PLAN_TIMEOUT_SECONDS, budget.remaining() / 2), 0.001)):
                    raw = await provider.plan_workflow(request, max_chars=4_000)
                steps = validate_plan(raw, skill, self.limits, allow_frame=self.m14_evidence)
                frame_raw = plan_frame(raw) if self.m14_evidence else None
                return steps, "model", None, int((self._clock() - started) * 1000), frame_raw
            except PlanRejected as exc:
                rejected = exc.code
                if exc.code != "invalid_json" or attempt >= self.limits.repairs:
                    break
                request = WorkflowPlanRequest(**{**request.__dict__, "repair": exc.message})
            except TimeoutError:
                rejected = "timeout"
                break
            except AIProviderError as exc:
                rejected = f"model_unavailable:{exc.code}"[:60]
                break
        logger.info("workflow plan refused skill=%s code=%s", skill.id, rejected)
        return self._default(skill), "default", rejected, int((self._clock() - started) * 1000), None

    # --- steps -----------------------------------------------------------------------------------------------------
    async def _run_level(
        self,
        level: list[PlannedStep],
        contexts: dict[str, StepContext],
        infos: dict[str, WorkflowStepInfo],
        outputs: dict[str, StepOutput],
        budget: Budget,
    ) -> bool:
        """Runs the steps of one level concurrently; False when the wall budget ran out (unfinished steps cancelled)."""
        started = {s.id: self._clock() for s in level}

        async def one(step: PlannedStep) -> None:
            specialist = self.specialists.get(step.task)
            if specialist is None:
                infos[step.id].state, infos[step.id].note = "skipped", "Нет исполнителя для этой задачи."
                return
            try:
                outputs[step.id] = await specialist(contexts[step.id], step)
            except AIProviderError as exc:
                infos[step.id].state, infos[step.id].note = "failed", _model_note(exc)
            except ApiError as exc:
                infos[step.id].state, infos[step.id].note = "failed", exc.message[:200]
            finally:
                infos[step.id].duration_ms = int((self._clock() - started[step.id]) * 1000)

        timed_out = False
        try:
            async with asyncio.timeout(max(budget.remaining(), 0.001)), asyncio.TaskGroup() as group:
                for step in level:
                    group.create_task(one(step))
        except TimeoutError:
            timed_out = True
        for step in level:
            info, ctx = infos[step.id], contexts[step.id]
            info.tool_calls = ctx.calls
            info.tools = list(ctx.tools)
            output = outputs.get(step.id)
            if output is not None:
                info.sources = len({c.document_id for c in output.candidates})
                info.reasons = list(dict.fromkeys(output.reasons))
                info.state = "partial" if (output.partial or ctx.refused) else "completed"
                if output.notes and info.note is None:
                    info.note = output.notes[0][:200]
            elif info.state == "skipped" and timed_out:
                info.state, info.note = "cancelled", "Бюджет времени исчерпан."
                info.duration_ms = int((self._clock() - started[step.id]) * 1000)
        return not timed_out

    # --- run -------------------------------------------------------------------------------------------------------
    async def run(self, user: UserContext, plan: AskPlan) -> AskResponse:
        final: dict[str, Any] | None = None
        async with contextlib.aclosing(self.run_stream(user, plan)) as events:
            async for event in events:
                if event["type"] == "final":
                    final = event["response"]
                elif event["type"] == "error":
                    raise ApiError(int(event.get("status") or 502), str(event["code"]), str(event["message"]))
        assert final is not None
        return AskResponse.model_validate(final)

    async def run_stream(self, user: UserContext, plan: AskPlan) -> AsyncGenerator[dict[str, Any], None]:
        """The workflow as stream events. A cancel (the reader pressed «Остановить» or left) is logged with codes and
        counts only — never the question — and propagates: nothing is saved."""
        budget = Budget(self.limits, self._clock, started_at=plan.started)
        operation_id = f"wf-{uuid.uuid4().hex[:12]}"
        stream = self._run(user, plan, budget, operation_id)
        try:
            async with contextlib.aclosing(stream):
                async for event in stream:
                    yield event
        except (asyncio.CancelledError, GeneratorExit):
            logger.info(
                "workflow cancelled skill=%s op=%s tool_calls=%d model_calls=%d ms=%d",
                plan.skill.id,
                operation_id,
                budget.tool_calls,
                budget.model_calls,
                budget.elapsed_ms(),
            )
            raise

    async def _run(
        self, user: UserContext, plan: AskPlan, budget: Budget, operation_id: str
    ) -> AsyncGenerator[dict[str, Any], None]:
        skill = runtime_skill(plan.skill.id)
        allowed = allowed_statuses(plan.request.include_drafts, plan.request.include_deprecated)
        snapshot = plan.snapshot
        tool_context = ToolContext(
            user=user,
            allowed_statuses=allowed,
            can_propose=False,
            allowed_tools=frozenset(skill.allowed_tools),
            pinned=snapshot,
            read=plan.read,
        )
        generation = self._knowledge.generation_label(snapshot)
        trace_steps: list[TraceStepInfo] = []
        yield {"type": "status", "stage": "retrieving"}
        statuses = frozenset(s.value for s in allowed)
        profile_docs: set[str] = set()  # M14.1 SEC-03: what the profiles given to the plan read
        cue_excluded = (
            question_excluded(plan.request.question, snapshot) if self.m14_evidence else frozenset()
        )
        profile_notes = await self._profile_notes(
            plan.request.question, snapshot, generation, statuses, read=profile_docs, excluded=cue_excluded
        )
        steps, plan_source, rejected, plan_ms, frame_raw = await self._plan(
            skill, plan, budget, profile_notes
        )
        chosen_ids = [d.id for d in plan.documents]
        frame = (
            (
                checked_frame(frame_raw, snapshot, chosen_ids)
                or rule_frame(plan.request.question, snapshot, chosen_ids)
            ).with_question(plan.request.question, snapshot)
            if self.m14_evidence
            else None
        )
        trace_steps.append(
            TraceStepInfo(code="plan", state=plan_source, duration_ms=plan_ms, model_calls=budget.model_calls)
        )
        infos = {
            s.id: WorkflowStepInfo(id=s.id, task=s.task, goal=s.goal, depends_on=list(s.depends_on))
            for s in steps
        }
        yield {
            "type": "workflow_started",
            "workflow": {
                "operation_id": operation_id,
                "skill_id": skill.id,
                "skill_version": skill.version,
                "plan_source": plan_source,
                "plan": [i.model_dump(include={"id", "task", "goal", "depends_on"}) for i in infos.values()],
                "limits": self.limits.describe(),
            },
        }
        outputs: dict[str, StepOutput] = {}
        contexts = {
            s.id: StepContext(
                user=user,
                request=plan.request,
                question=plan.request.question,
                documents=plan.documents,
                snapshot=snapshot,
                tool_context=tool_context,
                executor=self._executor,
                budget=budget,
                limits=self.limits,
                services=self._services,
                generation=generation,
                skill_version=skill.version,
                frame=frame,
            )
            for s in steps
        }
        state: WorkflowState | None = None
        lost = False
        for level in levels(steps, self.limits.max_parallel):
            if budget.remaining() <= 0:
                state = "budget_exhausted"
                break
            for step in level:
                contexts[step.id].prior = {d: outputs[d] for d in step.depends_on if d in outputs}
                yield {"type": "step_started", "step": {"id": step.id, "task": step.task}}
            in_time = await self._run_level(level, contexts, infos, outputs, budget)
            # M14.1 SEC-03: nothing is shown once a document read so far is lost — not even a step state
            now = await self._current(user, budget, operation_id)
            if now is not None and reads_lost(workflow_reads(plan, outputs, profile_docs), now):
                lost = True
                break
            for step in level:
                info = infos[step.id]
                kind = "step_completed" if info.state in ("completed", "partial") else "step_failed"
                # the live event carries no counts (SEC-03): the result's steps have them once the answer stands
                yield {"type": kind, "step": {"id": step.id, "task": step.task, "state": info.state}}
                trace_steps.append(
                    TraceStepInfo(
                        code=step.id,
                        state=info.state,
                        duration_ms=info.duration_ms,
                        tool_calls=info.tool_calls,
                        tools=info.tools,
                        sources=info.sources,
                        reasons=info.reasons,
                    )
                )
            if not in_time:
                state = "budget_exhausted"
                break
        for info in infos.values():
            if info.state == "skipped" and state == "budget_exhausted":
                info.state, info.note = "cancelled", info.note or "Бюджет времени исчерпан."

        validate_started = self._clock()
        ordered = [(s.id, c) for s in steps if s.id in outputs for c in outputs[s.id].candidates]
        current = None if lost else await self._current(user, budget, operation_id)
        excluded_ids = frozenset(frame.excluded) if frame is not None else frozenset()
        found_profiles = (
            []
            if lost
            else await self._found_profiles(
                plan.request.question, snapshot, generation, statuses, excluded_ids
            )
        )
        profile_docs.update(e.document_id for p in found_profiles for e in p.manifest)
        if lost or (current is not None and reads_lost(workflow_reads(plan, outputs, profile_docs), current)):
            for event in self._withheld(skill, plan, snapshot, generation, operation_id, budget):
                yield event
            return
        if current is None:  # nothing could be re-checked: no quote is presented as verified
            verified = Verified(dropped=len(ordered))
            state = "budget_exhausted"
            unchecked_note = (
                "Источники не успели пройти повторную проверку до конца времени процесса: цитаты не показаны."
            )
        else:
            await prepare(snapshot.get(c.document_id) for _step, c in ordered)  # off the event loop (PF-03)
            verified = verify(ordered, snapshot, current, allowed)
            unchecked_note = None
        yield {
            "type": "evidence_checked",
            "kept": len(verified.items),
            "dropped": verified.dropped,
            "stale": verified.stale,
        }
        trace_steps.append(
            TraceStepInfo(
                code="validate",
                state="stale" if verified.stale else "ok",
                duration_ms=int((self._clock() - validate_started) * 1000),
                sources=len({e.document_id for e in verified.items}),
            )
        )
        result = self._assemble(skill, steps, infos, outputs, verified, allowed, generation, budget)
        result.state = state or self._state(infos, verified, outputs, declarations_answer=self.m14)
        step_facts = [
            f
            for s in steps
            if s.id in outputs
            for f in outputs[s.id].facts
            if not _fact_stands_on(
                f, excluded_ids
            )  # M14.1 ER-01: a count over an excluded source is not shown
        ]
        # M14 T33: links, derived flows and graph facts are re-checked against what the reader sees NOW
        graph_seen = await graph_now(
            snapshot,
            current,
            entity_graph=self._services.get("entity_graph"),
            generation=generation,
            entities=needs_entities(result, step_facts),
            seconds=budget.hard_remaining(),
        )
        recheck_links(result, graph_seen)
        self._compare(result, verified, negation_conflicts=self.m14_evidence)
        if skill.gaps_from_conflicts:
            self._conflict_gaps(result)
        forget_lost(
            result, graph_seen
        )  # M14.1 SEC-07: nothing names a document the reader lost while this ran
        # M13.1 R4: only the quotes that support a conclusion about the question are shown and given to the model
        # (a skill whose own first step is graph_analysis — explain_graph — is about links whatever the wording)
        about_links = skill.default_plan[0].task == "graph_analysis"
        focus = question_focus(
            plan.request.question,
            snapshot,
            (d.id for d in plan.documents),
            links=about_links,
            subject_documents=self.m14_evidence,
        )
        apply_focus(result, focus, snapshot)
        settle_paths(result)  # a path left out by focus goes whole
        if frame is not None:  # M14: the frame narrows the answer (BL-Q1), then every claim gets its mapping
            apply_frame(result, frame)
            consistent_flows(result)
            map_claims(result, frame)
            self._evidence_support(result, snapshot)
            result.frame = frame.describe()
        result.profiles = [
            p for p in found_profiles if profiles.still_visible(p, current, self._knowledge.actuality_store)
        ]
        # only a profile whose input the reader still sees but that CHANGED is counted: a lost input withheld the whole
        # answer above (M14.1 SEC-03), so the count stands on admitted documents only
        result.suppressed_profiles = len(found_profiles) - len(result.profiles)
        focused = [e for e in result.evidence if e.kind in QUOTE_KINDS]
        if (
            (verified.items or self.m14)  # M14: links answered alone, then the re-check / frame took them all
            and not focused
            and not result.gaps
            and not result.links
            and result.outline is None
            and result.state
            == "completed"  # a step cut by the budget / deadline stays «partial»: that is the reason
        ):
            result.state = (
                "insufficient_evidence"  # verified sentences, none about the question: said, not padded
            )

        synthesis: AskResponse | None = None
        notes: list[str] = [unchecked_note] if unchecked_note else []
        # what a cut step tells the reader («the draft did not make it in time: ask again») reaches the answer, not only
        # the trace (M13.1, live GOLD-022)
        notes += [n for s in steps if s.id in outputs and outputs[s.id].partial for n in outputs[s.id].notes]
        if focused and result.state not in ("budget_exhausted", "stale_snapshot"):
            synthesis_started = self._clock()
            synthesis, note = await self._synthesize(user, plan, focused, snapshot, budget)
            if note:
                notes.append(note)
            trace_steps.append(
                TraceStepInfo(
                    code="compose",
                    state="ok" if synthesis is not None else "server_only",
                    duration_ms=int((self._clock() - synthesis_started) * 1000),
                    model_calls=1 if synthesis is not None or note else 0,
                )
            )
            # M14.1 ER-02: the model's text against the quotes
            if synthesis is not None and self.m14_evidence:
                review_started = self._clock()
                reviewed = await self._check_narrative(
                    plan, synthesis, focused, result, budget, excluded_ids, frame
                )
                if result.narrative is not None:
                    trace_steps.append(
                        TraceStepInfo(
                            code="review",
                            state=f"{result.narrative.state}/{result.narrative.review}",
                            duration_ms=int((self._clock() - review_started) * 1000),
                            model_calls=1 if reviewed else 0,
                        )
                    )
        result.trace = WorkflowTrace(
            operation_id=operation_id,
            skill_id=skill.id,
            skill_version=skill.version,
            instructions_sha=skill.instructions_sha,
            plan_source=plan_source,
            plan_rejected=rejected,
            generation=generation,
            steps=trace_steps,
            tool_calls=budget.tool_calls,
            model_calls=budget.model_calls,
            duration_ms=budget.elapsed_ms(),
            limits=self.limits.describe(),
        )
        # M14.1 SEC-07: an excluded source (its id and title are shown) the reader lost while the workflow ran is not
        # named — world N never had it
        excluded = [x for x in self._excluded(outputs, steps) if graph_seen.visible(x.document_id)]
        unknowns = [u for s in steps if s.id in outputs for u in outputs[s.id].unknowns]
        # M14 (review P2-1): a text that shows an entity name whose document the reader lost (or that changed) goes
        stale = graph_seen.stale_names(
            name_docs for s in steps if s.id in outputs for name_docs in outputs[s.id].names.items()
        )
        if stale:
            unknowns = [u for u in unknowns if not any(name in u for name in stale)]
            notes = [n for n in notes if not any(name in n for name in stale)]
        unknowns = [u for u in unknowns if not names_lost(u, graph_seen)]  # SEC-07
        notes = [n for n in notes if not names_lost(n, graph_seen)]
        if skill.report_uncovered:
            read = [
                d
                for i in dict.fromkeys(c.document_id for _s, c in ordered)
                if (d := snapshot.get(i)) is not None
            ]
            unknowns += uncovered(
                plan.request.question,
                verified.items,
                read,
                snapshot,
                aspects=frame.aspects if frame is not None else (),
                subjects=frame.subjects if frame is not None else (),
            )
        if excluded_ids:
            # the reader named these sources: saying they were left out tells nothing new — only the ones the reader
            # still sees are named (SEC-07)
            if names := ", ".join(sorted(x for x in excluded_ids if graph_seen.visible(x))):
                notes.append(f"Не использовались по вашему запросу: {names}.")
            if result.state == "insufficient_evidence" or not (
                any(e.kind in QUOTE_KINDS for e in result.evidence) or result.links
            ):
                unknowns.append(
                    "Разрешённых доказательств недостаточно: источники, которые вы исключили, не использовались."
                )
        facts = [
            f.model_copy(update={"ref": f"F{n}"})
            for n, f in enumerate(recheck_facts(step_facts, graph_seen), 1)
        ]
        # the layout of the cited documents' excerpts is built off the event loop (PF-03), within the deadline (PF-04)
        laid_out = await lay_out(
            (d.body for i in verified.items if (d := snapshot.get(i.document_id or "")) is not None),
            within=budget.hard_remaining(),
        )
        response = compose(
            result,
            snapshot=snapshot,
            system_facts=facts,
            synthesis=synthesis,
            excluded=excluded,
            unknowns=unknowns,
            notes=notes,
            skill=plan.skill_ref,
            mode=self.provider.mode,
            instructions_version=self._assistant.instructions_version,
            generation=generation,
            actuality=self._knowledge.source_actuality,
            laid_out=laid_out.__contains__,
        )
        response.proposal = await self._proposal_ref(user, outputs)
        logger.info(
            "workflow done skill=%s state=%s steps=%d tool_calls=%d model_calls=%d evidence=%d dropped=%d "
            "unfocused=%d ms=%d",
            skill.id,
            result.state,
            len(steps),
            budget.tool_calls,
            budget.model_calls,
            len(verified.items),
            verified.dropped,
            result.unfocused_evidence,
            budget.elapsed_ms(),
        )
        yield {"type": "workflow_completed", "state": result.state}
        yield {"type": "status", "stage": "validating"}
        yield {"type": "final", "response": response.model_dump(mode="json")}

    # --- assembly --------------------------------------------------------------------------------------------------
    @staticmethod
    def _state(
        infos: dict[str, WorkflowStepInfo],
        verified: Verified,
        outputs: dict[str, StepOutput],
        *,
        declarations_answer: bool = False,
    ) -> WorkflowState:
        """`declarations_answer` (M14): a shown declared link answers like a quote does — a graph claim is a claim of
        its declaration (ADR-M14-01 §2.7), and `quote:` is optional in `entity_relations`."""
        if verified.stale:
            return "stale_snapshot"
        states = {i.state for i in infos.values()}
        if "failed" in states and not verified.items:
            return "tool_error"
        if not verified.items and not any(
            o.gaps or o.outline or (declarations_answer and o.links) for o in outputs.values()
        ):
            # M13.1: a step cut by the budget or the deadline (the draft did not make it in time) — the reason is the
            # cut, said as such, not «no sources»
            return "completed_partial" if states & {"partial", "cancelled"} else "insufficient_evidence"
        if states - {"completed"}:
            return "completed_partial"
        return "completed"

    def _assemble(
        self,
        skill: RuntimeSkill,
        steps: tuple[PlannedStep, ...],
        infos: dict[str, WorkflowStepInfo],
        outputs: dict[str, StepOutput],
        verified: Verified,
        allowed: frozenset[DocStatus],
        generation: str,
        budget: Budget,
    ) -> WorkflowResult:
        evidence: list[EvidenceItem] = list(verified.items)
        claims: list[ClaimInfo] = []
        conflicts: list[ConflictItem] = []
        gaps: list[GapItem] = []
        links: list[LinkInfo] = []
        flows: list[DerivedFlowInfo] = []
        paths: list[PathInfo] = []  # M14.1: one numbering across the steps — never two «Путь 1» (GR-02)
        path_number: dict[str, int] = {}
        next_actions: list[NextAction] = []
        outline = None
        for step in steps:
            output = outputs.get(step.id)
            if output is None:
                continue
            for claim in output.claims:
                evidence_id = verified.by_key.get(claim.candidate_key)
                if evidence_id is None:
                    continue
                doc_id = next(e.document_id for e in evidence if e.id == evidence_id) or ""
                claims.append(
                    ClaimInfo(
                        subject=claim.subject,
                        predicate=claim.predicate,
                        value=claim.value,
                        negated=claim.negated,
                        conditional=claim.conditional,
                        evidence_id=evidence_id,
                        document_id=doc_id,
                    )
                )
            for conflict in output.conflicts:
                ids = [verified.by_key[k] for k in conflict.candidate_keys if k in verified.by_key]
                classification = conflict.classification
                if classification == "real" and len(ids) < 2:
                    classification = "insufficient_evidence"  # a side was not verified: no «real» conflict
                conflicts.append(
                    ConflictItem(
                        classification=classification,
                        subject=conflict.subject,
                        predicate=conflict.predicate,
                        evidence_ids=ids,
                        explanation=conflict.explanation,
                    )
                )
            for gap in output.gaps:
                gaps.append(
                    GapItem(
                        category=gap.category,
                        topic=gap.topic,
                        explanation=gap.explanation,
                        document_id=gap.document_id,
                        evidence_ids=[verified.by_key[k] for k in gap.candidate_keys if k in verified.by_key],
                    )
                )
            for path in output.paths:
                if path.path_id in path_number:
                    continue
                path_number[path.path_id] = len(paths) + 1
                paths.append(
                    PathInfo(
                        path_id=path.path_id,
                        number=path_number[path.path_id],
                        graph=cast(Any, path.graph),
                        meaning=cast(Any, path.meaning),
                        asked_from=path.asked_from,
                        asked_to=path.asked_to,
                        reverse=path.reverse,
                        nodes=list(path.nodes),
                        edge_ids=list(path.edge_ids),
                        traversal=cast(Any, list(path.traversal)),
                        eligibility=cast(Any, path.eligibility),
                        confirmed=path.eligibility == "verified",
                        truncation=list(path.truncation),
                        found=path.found,
                        shown=path.shown,
                    )
                )
            for link in output.links:
                links.append(
                    LinkInfo(
                        source=link.source,
                        target=link.target,
                        relation=link.relation,
                        declared=link.relation != "references",
                        via=link.via,
                        direction=cast(Any, link.direction),
                        status=link.status,
                        evidence_id=verified.by_key.get(link.candidate_key) if link.candidate_key else None,
                        graph=cast(Any, link.graph),
                        edge_id=link.edge_id,
                        label=link.label,
                        source_label=link.source_label,
                        target_label=link.target_label,
                        eligibility=cast(Any, link.eligibility),
                        declared_in=list(link.declared_in),
                        revisions=list(link.revisions),
                        flow_from=link.flow[0] if link.flow else None,
                        flow_to=link.flow[1] if link.flow else None,
                        path=path_number.get(link.path_id) if link.path_id else link.path,
                        path_id=link.path_id,
                        named_by=list(link.named_by),
                    )
                )
            for flow in output.flows:
                flows.append(
                    DerivedFlowInfo(
                        source=flow.source,
                        via=flow.via,
                        target=flow.target,
                        source_label=flow.labels.get(flow.source),
                        via_label=flow.labels.get(flow.via),
                        target_label=flow.labels.get(flow.target),
                        edge_ids=list(flow.edge_ids),
                        eligibility=cast(Any, flow.eligibility),
                        named_by=list(flow.named_by),
                    )
                )
            for statement, keys in output.inferences:
                premises = [verified.by_key[k] for k in keys if k in verified.by_key]
                if premises:
                    evidence.append(
                        EvidenceItem(
                            id=f"E{len(evidence) + 1}",
                            kind="inference",
                            step_id=step.id,
                            statement=statement,
                            premises=premises,
                        )
                    )
            if output.outline is not None:
                outline = self._outline(output.outline, verified)
            next_actions += output.next_actions
        statuses = sorted(s.value for s in allowed)
        return WorkflowResult(
            skill_id=skill.id,
            skill_version=skill.version,
            state="completed",
            steps=list(infos.values()),
            evidence=evidence,
            claims=claims,
            conflicts=conflicts,
            gaps=gaps,
            links=links,
            paths=paths,
            derived_flows=flows,
            outline=outline,
            next_actions=next_actions,
            scope=ScopeStatement(
                checked=(
                    "документы базы SKH, доступные вам, в статусе "
                    + ", ".join(f"«{status_label(s, lower=True)}»" for s in statuses)
                    + f" (поколение индекса {generation})"
                ),
                not_checked=[*NOT_CHECKED, *skill.not_checked],
                statuses=statuses,
                generation=generation,
            ),
            dropped_evidence=verified.dropped,
            tool_calls=budget.tool_calls,
        )

    async def _proposal_ref(self, user: UserContext, outputs: dict[str, StepOutput]) -> ProposalRef | None:
        """The draft proposal a step prepared, as the existing proposal card shows it (Accept / Reject by a person).
        Visibility is re-checked at the end of the workflow (PRE-05): a proposal whose source the reader lost while the
        workflow ran is not offered — its graph link would name the hidden document."""
        workflows = self._services.get("workflows")
        proposal_id = next((o.proposal_id for o in outputs.values() if o.proposal_id), None)
        if proposal_id is None or workflows is None:
            return None
        try:
            proposal = await workflows.read(user, proposal_id)
        except ApiError:
            return None
        if proposal.withheld:
            return None
        return ProposalRef(
            id=proposal.id, kind=proposal.kind, status=proposal.status, graph_link=proposal.graph_link
        )

    @staticmethod
    def _outline(draft: OutlineInfo, verified: Verified) -> OutlineInfo:
        """Section evidence: candidate keys → verified evidence ids; a section whose quotes all failed is missing."""
        sections: list[OutlineSection] = []
        for section in draft.sections:
            ids = [verified.by_key[k] for k in section.evidence_ids if k in verified.by_key]
            missing = list(section.missing)
            if section.evidence_ids and not ids:
                missing.append("цитата не прошла проверку по вашему снимку базы")
            sections.append(
                section.model_copy(
                    update={
                        "evidence_ids": ids,
                        "state": "evidenced" if ids else "missing",
                        "missing": missing,
                    }
                )
            )
        return draft.model_copy(update={"sections": sections})

    @staticmethod
    def _compare(result: WorkflowResult, verified: Verified, *, negation_conflicts: bool = False) -> None:
        """Typed claims of the verified facts and the conflicts between them (claims.py); each conflict's inference
        cites its premises. Specialists' own conflicts stay; an identical one is not repeated."""
        claims, conflicts, inferences = analyse(verified.items, negation_conflicts=negation_conflicts)
        result.claims += claims
        seen = {(c.subject.casefold(), c.predicate, tuple(sorted(c.evidence_ids))) for c in result.conflicts}
        for conflict in conflicts:
            key = (conflict.subject.casefold(), conflict.predicate, tuple(sorted(conflict.evidence_ids)))
            if key not in seen:
                seen.add(key)
                result.conflicts.append(conflict)
        for statement, premises in inferences:
            result.evidence.append(
                EvidenceItem(
                    id=f"E{len(result.evidence) + 1}",
                    kind="inference",
                    step_id="server",
                    statement=statement,
                    premises=premises,
                )
            )

    def _evidence_support(self, result: WorkflowResult, snapshot: KnowledgeSnapshot) -> None:
        """M14: the kind of support of each item and the analyst's «Актуальность» of the quoted revision — a separate
        field, never folded into the status."""
        for item in result.evidence:
            if item.kind in QUOTE_KINDS:
                item.support = "verbatim"
                doc = snapshot.get(item.document_id or "")
                actuality = self._knowledge.source_actuality(doc) if doc is not None else None
                if actuality is not None and actuality.assessed_revision == item.revision:
                    item.actuality = str(actuality.status)
            elif item.kind == "inference":
                item.support = "inference"

    @staticmethod
    def _conflict_gaps(result: WorkflowResult) -> None:
        """A4: a real conflict is a «conflicting» gap (both quotes), a possible one an «ambiguous» gap — no winner."""
        for conflict in result.conflicts:
            if conflict.classification not in ("real", "possible") or len(conflict.evidence_ids) < 2:
                continue
            label = PREDICATE_LABEL.get(conflict.predicate, conflict.predicate)
            result.gaps.append(
                GapItem(
                    category="conflicting" if conflict.classification == "real" else "ambiguous",
                    topic=f"{conflict.subject} · {label}",
                    explanation=(
                        "утверждения утверждённых документов расходятся; какое верно, решает человек (подробности — в "
                        "«Сравнении утверждений»)."
                        if conflict.classification == "real"
                        else "одно из значений — условие или неутверждённый текст, а не установленный факт "
                        "(подробности — в «Сравнении утверждений»)."
                    ),
                    evidence_ids=list(conflict.evidence_ids),
                )
            )

    @staticmethod
    def _excluded(outputs: dict[str, StepOutput], steps: tuple[PlannedStep, ...]) -> list[ExcludedSource]:
        out: dict[str, ExcludedSource] = {}
        for step in steps:
            for x in outputs[step.id].excluded if step.id in outputs else []:
                if x.document_id not in out:
                    out[x.document_id] = ExcludedSource(
                        document_id=x.document_id, title=x.title, status=cast(Any, x.status), reason=x.reason
                    )
        return list(out.values())

    async def _check_narrative(
        self,
        plan: AskPlan,
        synthesis: AskResponse,
        items: list[EvidenceItem],
        result: WorkflowResult,
        budget: Budget,
        excluded: frozenset[str] = frozenset(),
        frame: QuestionFrame | None = None,
    ) -> bool:
        """M14.1 ER-02: the model-written text against the verified quotes (orchestration/narrative.py) — the server
        settles what it can; ONE structured review call only for the sentences it could not settle, when the provider
        offers it and the budget allows. Returns whether the review call ran. F-141-02: the verified set is the
        workflow's quotes plus the answer's own citations of those documents (never an excluded one). M14 final: the
        call runs only on a sign of risk (`narrative.review_risks`); without one the sentences stay unchecked."""
        if synthesis.confidence == "insufficient_evidence" or not synthesis.citations:
            return False  # the model's text is not shown (compose)
        items = narrative.verified_evidence(items, list(synthesis.citations), excluded)
        sentences = narrative.check(synthesis.answer, list(synthesis.citations), items)
        if not sentences:
            return False
        asked = [s for s in sentences if s.kind == "claim" and s.verdict == "unchecked"][
            : narrative.MAX_REVIEW_SENTENCES
        ]
        risks = narrative.review_risks(
            sentences,
            items,
            list(synthesis.citations),
            conflicts=bool(result.conflicts),
            conditions=bool(frame.conditions) if frame is not None else False,
            time=frame.time if frame is not None else "current",
            environment=frame.environment if frame is not None else "any",
        )
        review: NarrativeReview = "not_needed"
        ran = False
        provider = self.provider
        if asked:
            if not risks:
                review = "skipped"
            elif (
                not getattr(provider, "supports_answer_review", False)
                or budget.remaining() < MIN_REVIEW_SECONDS
                or not budget.take_model_call()
            ):
                review = "unavailable"
            else:
                ran = True
                quotes = narrative.review_quotes(items, asked)
                request = AnswerReviewRequest(
                    question=plan.request.question[:300],
                    sentences=tuple((f"S{n}", s.text) for n, s in enumerate(asked, 1)),
                    quotes=tuple((q, d, t) for q, _e, d, t in quotes),
                )
                try:
                    async with asyncio.timeout(max(min(REVIEW_TIMEOUT_SECONDS, budget.remaining()), 0.001)):
                        raw = await provider.review_answer(request, max_chars=REVIEW_MAX_CHARS)
                    conflicts = narrative.apply_review(raw, sentences, asked, quotes, items)
                except (TimeoutError, AIProviderError) as exc:
                    logger.info("workflow answer review unavailable code=%s", getattr(exc, "code", "timeout"))
                    conflicts = None
                review = "failed" if conflicts is None else "done"
                known = {tuple(sorted(c.evidence_ids)) for c in result.conflicts}
                result.conflicts += [c for c in conflicts or [] if tuple(sorted(c.evidence_ids)) not in known]
        result.narrative = narrative.summary(sentences, review, risks)
        return ran

    async def _synthesize(
        self,
        user: UserContext,
        plan: AskPlan,
        items: list[EvidenceItem],
        snapshot: KnowledgeSnapshot,
        budget: Budget,
    ) -> tuple[AskResponse | None, str | None]:
        """The existing answer pipeline over the verified sections only (no retrieval, no tools, one model call)."""
        if budget.remaining() < MIN_SYNTHESIS_SECONDS or not budget.take_model_call():
            return None, None
        passages: list[ContextPassage] = []
        seen: set[tuple[str, str | None]] = set()
        total = 0
        for item in items:
            doc = snapshot.get(item.document_id or "")
            if doc is None or (doc.id, item.section_anchor) in seen:
                continue
            section = next((s for s in doc.sections if s.anchor == item.section_anchor), None)
            text = prepare_passage_text(section.text if section else item.quote or "")[0][
                :SYNTHESIS_SECTION_CHARS
            ]
            if total + len(text) > self.limits.context_chars:
                break
            seen.add((doc.id, item.section_anchor))
            total += len(text)
            passages.append(
                ContextPassage(
                    cid=f"C{len(passages) + 1}",
                    document_id=doc.id,
                    title=doc.title,
                    section=item.section,
                    section_anchor=item.section_anchor,
                    status=doc.status,
                    source_type=doc.source,
                    source_uri=doc.source_uri,
                    revision=doc.revision,
                    text=text,
                    is_demo=doc.is_demo,
                )
            )
        try:
            async with asyncio.timeout(budget.remaining()):
                response = await self._assistant.ask(
                    user,
                    plan.request,
                    AskExtras(context=tuple(passages), retrieval=False, skill=plan.skill_ref, read=plan.read),
                )
        except TimeoutError:
            return None, "Модель не успела в бюджет времени: ответ составлен сервером."
        except AIProviderError as exc:
            logger.info("workflow synthesis unavailable code=%s", exc.code)
            if exc.code == "ai_busy":
                return None, (
                    f"{MODEL_BUSY}: ответ составлен сервером по проверенным фрагментам. Повторите запрос позже, "
                    "чтобы получить ответ модели."
                )
            return None, "Модель недоступна: ответ составлен сервером по проверенным фрагментам."
        return response, None


def _stands_on(profile: ProfileInfo, excluded: frozenset[str]) -> bool:
    return bool(excluded) and any(entry.document_id in excluded for entry in profile.manifest)


def _fact_stands_on(fact: SystemFact, excluded: frozenset[str]) -> bool:
    """A server fact computed over a source the question excludes (its declared dependencies, the documents that
    named its entities, any alternative it could stand on)."""
    if not excluded:
        return False
    docs = {*(fact.depends_on or []), *fact.named_by, *(d for group in fact.depends_any for d in group)}
    return not docs.isdisjoint(excluded)
