"""coauthor_outline: template + pinned version → outline → evidence per section → what is missing → a draft PROPOSAL.

The proposal is the existing one (`AiWorkflowService.propose`, kind `draft_from_prompt`): the template is chosen and its
version pinned by that service, the draft text comes from the existing authoring pipeline (only approved sources, quotes
verified), sections without evidence stay «Требует уточнения». M13 adds three things:

- the approved sources found by the research step go into the draft as `related_ids` (the proposal relies on them);
- `pin_sources=True`: an Accept after any source document changed is refused as stale (409);
- a server-derived idempotency key (`keys.py`): the same request twice shows the open proposal instead of a second one
  (M13.1 R1: also after a cancelled request, a crash or a lost HTTP response; parallel twins make one proposal).

The proposal only SUGGESTS: owner, status, importance (T1–T4), typed relations and the GitLab destination are never set
by it; a person accepts the items they want, and the draft then goes through the usual review and MR.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from app.domain.models import DocStatus
from app.domain.template_match import recommend_templates
from app.domain.workflow import NextAction, OutlineInfo, OutlineSection
from app.errors import ApiError
from app.orchestration.keys import PENDING, ProposalKeyStore, request_key
from app.orchestration.plan import PlannedStep
from app.orchestration.specialists import Candidate, StepContext, StepOutput
from app.orchestration.specialists.research import DOC_ID_RE
from app.services.ai_workflows import (
    OPEN_STATUSES,
    AiProposal,
    AiWorkflowService,
    ProposalRequest,
    section_text,
)
from app.services.assistant import MIN_QUOTE_CHARS, quote_is_verbatim
from app.services.authoring import template_hints

logger = logging.getLogger("skh.orchestration")
MAX_SOURCES = 10
DRAFT_MARGIN_SECONDS = (
    3.0  # left for validation and the answer after the draft (at most 20 % of what remains)
)
OPEN_STATES = OPEN_STATUSES
REPEAT_NOTE = "Повтор того же запроса: показано уже подготовленное предложение, новое не создано."


def _sources(ctx: StepContext) -> list[str]:
    ids = [d.id for d in ctx.documents]
    ids += DOC_ID_RE.findall(ctx.question)
    ids += [c.document_id for output in ctx.prior.values() for c in output.candidates]
    out: list[str] = []
    for doc_id in dict.fromkeys(ids):
        doc = ctx.doc(doc_id)
        if doc is not None and doc.status == DocStatus.approved:
            out.append(doc.id)
    return out[:MAX_SOURCES]


async def _open_proposal(
    ctx: StepContext,
    workflows: AiWorkflowService,
    keys: ProposalKeyStore,
    key: str,
    sources: list[str],
    out: StepOutput,
) -> AiProposal | None:
    """The open proposal of this request, or a new one (M13.1 R1: safe at every cancellation point, see `keys.py`).

    1. A proposal saved under this key (by an earlier attempt whose answer was lost or cancelled) is returned.
    2. Otherwise the request takes the lease; a parallel twin holding it is told the proposal is being prepared.
    3. The proposal is saved with its key in one insert; binding the lease afterwards is best effort, never awaited.
    """
    actor = ctx.user.user_id
    found = await asyncio.to_thread(workflows.find_open, ctx.user, key)
    if found is not None:
        out.notes.append(REPEAT_NOTE)
        return found
    owner = uuid.uuid4().hex
    state = await keys.reserve_async(actor, key, owner)
    if state is not None and state != PENDING:  # a key bound to a proposal (M13 rows, or a bound lease)
        try:
            bound: AiProposal | None = workflows.get(ctx.user, state)
        except ApiError:
            bound = None
        if bound is not None and bound.status in OPEN_STATES:
            out.notes.append(REPEAT_NOTE)
            return bound
        state = await keys.reserve_async(actor, key, owner, replace=state)  # only if still bound to THAT one
    if state is not None:
        found = await asyncio.to_thread(
            workflows.find_open, ctx.user, key
        )  # the twin may have finished meanwhile
        if found is not None:
            out.notes.append(REPEAT_NOTE)
            return found
        out.partial = True
        out.notes.append("Такое же предложение уже готовится: повторите запрос немного позже.")
        return None
    request = ProposalRequest(kind="draft_from_prompt", prompt=ctx.question[:2000], related_ids=sources)
    try:
        proposal = await workflows.propose(ctx.user, request, pin_sources=True, request_key=key)
    except ApiError as exc:
        keys.release_later(actor, key, owner)
        out.partial = True
        out.notes.append(f"Предложение черновика не подготовлено: {exc.message}")
        return None
    except BaseException:
        # cancelled or failed before or after the save: the lease is freed in the background (an await here could
        # itself be cancelled); a proposal already saved keeps its key and is found by the next identical request
        keys.release_later(actor, key, owner)
        raise
    keys.bind_later(actor, key, owner, proposal.id)
    return proposal


def _expected_template(registry: Any, question: str) -> Any:
    """The template the draft service will choose for this request (the same deterministic matcher, the same input):
    the outline exists even when the draft itself does not fit the process budget."""
    active = {t.id: t for t in registry.active().values() if t.listed and t.status == "active"}
    ranked = recommend_templates(f"\n{question[:2000].strip()}", active, limit=1)
    return active[ranked[0].template_id] if ranked else None


def _outline(
    ctx: StepContext,
    step: PlannedStep,
    out: StepOutput,
    template: Any,
    sources: list[str],
    title: str,
    body: str = "",
    evidence: list[Any] | None = None,
) -> OutlineInfo:
    hints = dict(template_hints(template))
    sections: list[OutlineSection] = []
    headings = [(h, True) for h in template.sections] + [(h, False) for h in template.optional_sections]
    for heading, required in headings:
        text = section_text(body, heading) or ""
        keys_for: list[str] = []
        off_topic: list[str] = []
        for n, item in enumerate(evidence or [], 1):
            if len(item.quote) < MIN_QUOTE_CHARS or not quote_is_verbatim(item.quote, text):
                continue
            if item.document_id not in sources:  # quoted by the draft, but not a source the research found
                off_topic.append(item.document_id)
                continue
            candidate_key = f"{step.id}:ev:{n}"
            if all(c.key != candidate_key for c in out.candidates):
                out.candidates.append(Candidate(candidate_key, item.document_id, item.quote, item.quote))
            keys_for.append(candidate_key)
        hint = (hints.get(heading) or "нет подтверждённых сведений в доступных документах").rstrip(". ")
        missing = [] if keys_for else [f"заполнит автор: {hint}"]
        if off_topic and not keys_for:
            missing.append(
                "в черновике есть цитата из "
                + ", ".join(dict.fromkeys(off_topic))
                + ", но исследование не нашло этот документ по теме — проверьте её"
            )
        sections.append(
            OutlineSection(
                heading=heading,
                required=required,
                state="evidenced" if keys_for else "missing",
                evidence_ids=keys_for,
                missing=missing,
            )
        )
    return OutlineInfo(
        template_id=template.id, template_version=template.version, title=title[:300], sections=sections
    )


async def coauthor_outline(ctx: StepContext, step: PlannedStep) -> StepOutput:
    out = StepOutput()
    workflows: Any = ctx.services.get("workflows")
    keys: Any = ctx.services.get("proposal_keys")
    registry: Any = ctx.services.get("templates")
    can_propose: Any = ctx.services.get("can_propose")
    if workflows is None or keys is None or registry is None:
        out.partial = True
        out.notes.append("Соавтор недоступен в этой конфигурации.")
        return out
    if not (callable(can_propose) and can_propose(ctx.user)):
        out.partial = True
        out.unknowns.append("У вас нет права создавать предложения черновиков: черновик не подготовлен.")
        return out
    key = request_key(
        skill="coauthor_outline",
        version=ctx.skill_version,
        question=ctx.question,
        documents=[d.id for d in ctx.documents],
        generation=ctx.generation,
    )
    sources = _sources(ctx)
    expected = _expected_template(registry, ctx.question)
    title = ctx.question.split(".")[0].strip()
    # the draft is one model call of the shared budget and must end before the process deadline, leaving time to
    # validate and compose; otherwise the reader gets the template outline without a draft (honestly partial)
    remaining = ctx.budget.remaining()
    timeout = remaining - min(DRAFT_MARGIN_SECONDS, remaining * 0.2)
    proposal: AiProposal | None = None
    if timeout <= 0 or not ctx.budget.take_model_call():
        out.partial = True
        out.notes.append("Черновик не подготовлен: бюджет процесса исчерпан. Показан план по шаблону.")
    else:
        try:
            proposal = await asyncio.wait_for(
                _open_proposal(ctx, workflows, keys, key, sources, out), timeout
            )
        except TimeoutError:
            out.partial = True
            out.notes.append(
                "Черновик не успел подготовиться за время процесса: показан план по шаблону без доказательств. "
                "Повторите запрос позже."
            )
    if proposal is None:
        if expected is not None:
            out.outline = _outline(ctx, step, out, expected, sources, title)
            out.next_actions.append(
                NextAction(
                    kind="run_skill",
                    label="Повторить запрос, чтобы подготовить черновик",
                    target="coauthor_outline",
                )
            )
        return out
    out.proposal_id = proposal.id
    template = registry.get(proposal.base.template_id, proposal.base.template_version)
    draft = next((i for i in proposal.items if i.kind == "draft"), None)
    if template is None or draft is None or not isinstance(draft.proposed, dict):
        out.partial = True
        out.notes.append(
            "Предложение подготовлено без плана разделов: откройте его, чтобы проверить черновик."
        )
        out.next_actions.append(
            NextAction(kind="open_proposal", label="Открыть предложение черновика", target=proposal.id)
        )
        return out
    out.outline = _outline(
        ctx,
        step,
        out,
        template,
        sources,
        str(draft.proposed.get("title") or ""),
        str(draft.proposed.get("body") or ""),
        list(draft.evidence),
    )
    sections = out.outline.sections
    out.next_actions.append(
        NextAction(
            kind="open_proposal",
            label="Открыть предложение черновика и принять нужные пункты (решение за человеком)",
            target=proposal.id,
        )
    )
    if any(s.state == "missing" for s in sections):
        out.next_actions.append(
            NextAction(kind="add_source", label="Добавить источники для разделов без доказательств")
        )
    return out
