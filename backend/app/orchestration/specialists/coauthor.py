"""coauthor_outline: template + pinned version → outline → evidence per section → what is missing → a draft PROPOSAL.

The proposal is the existing one (`AiWorkflowService.propose`, kind `draft_from_prompt`): the template is chosen and its
version pinned by that service, the draft text comes from the existing authoring pipeline (only approved sources, quotes
verified), sections without evidence stay «Требует уточнения». M13 adds three things:

- the approved sources found by the research step go into the draft as `related_ids` (the proposal relies on them);
- `pin_sources=True`: an Accept after any source document changed is refused as stale (409);
- a server-derived idempotency key (`keys.py`): the same request twice shows the open proposal instead of a second one.

The proposal only SUGGESTS: owner, status, importance (T1–T4), typed relations and the GitLab destination are never set
by it; a person accepts the items they want, and the draft then goes through the usual review and MR.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.domain.models import DocStatus
from app.domain.workflow import NextAction, OutlineInfo, OutlineSection
from app.errors import ApiError
from app.orchestration.keys import PENDING, ProposalKeyStore, request_key
from app.orchestration.plan import PlannedStep
from app.orchestration.specialists import Candidate, StepContext, StepOutput
from app.orchestration.specialists.research import DOC_ID_RE
from app.services.ai_workflows import AiProposal, AiWorkflowService, ProposalRequest, section_text
from app.services.assistant import MIN_QUOTE_CHARS, quote_is_verbatim
from app.services.authoring import template_hints

logger = logging.getLogger("skh.orchestration")
MAX_SOURCES = 10
OPEN_STATES = ("suggested", "partially_applied")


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
    actor = ctx.user.user_id
    existing = await asyncio.to_thread(keys.reserve, actor, key)
    if existing == PENDING:
        out.partial = True
        out.notes.append("Такое же предложение уже готовится: повторите запрос немного позже.")
        return None
    if existing is not None:
        try:
            proposal: AiProposal | None = workflows.get(ctx.user, existing)
        except ApiError:
            proposal = None
        if proposal is not None and proposal.status in OPEN_STATES:
            out.notes.append(
                "Повтор того же запроса: показано уже подготовленное предложение, новое не создано."
            )
            return proposal
        await asyncio.to_thread(keys.take_over, actor, key)
    request = ProposalRequest(kind="draft_from_prompt", prompt=ctx.question[:2000], related_ids=sources)
    try:
        proposal = await workflows.propose(ctx.user, request, pin_sources=True)
    except ApiError as exc:
        await asyncio.to_thread(keys.release, actor, key)
        out.partial = True
        out.notes.append(f"Предложение черновика не подготовлено: {exc.message}")
        return None
    except (
        BaseException
    ):  # cancelled or failed: nothing bound, the key is free again. One short local write, not
        keys.release(actor, key)  # awaited: an await here could itself be cancelled and leave the reservation
        raise
    await asyncio.to_thread(keys.bind, actor, key, proposal.id)
    return proposal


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
    proposal = await _open_proposal(ctx, workflows, keys, key, sources, out)
    if proposal is None:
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
    body = str(draft.proposed.get("body") or "")
    hints = dict(template_hints(template))
    sections: list[OutlineSection] = []
    headings = [(h, True) for h in template.sections] + [(h, False) for h in template.optional_sections]
    for heading, required in headings:
        text = section_text(body, heading) or ""
        keys_for: list[str] = []
        off_topic: list[str] = []
        for n, evidence in enumerate(draft.evidence, 1):
            if len(evidence.quote) < MIN_QUOTE_CHARS or not quote_is_verbatim(evidence.quote, text):
                continue
            if (
                evidence.document_id not in sources
            ):  # quoted by the draft, but not a source the research found
                off_topic.append(evidence.document_id)
                continue
            candidate_key = f"{step.id}:ev:{n}"
            if all(c.key != candidate_key for c in out.candidates):
                out.candidates.append(
                    Candidate(candidate_key, evidence.document_id, evidence.quote, evidence.quote)
                )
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
    out.outline = OutlineInfo(
        template_id=template.id,
        template_version=template.version,
        title=str(draft.proposed.get("title") or "")[:300],
        sections=sections,
    )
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
