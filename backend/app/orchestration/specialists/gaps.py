"""knowledge_gaps: what is missing, ambiguous or not checked IN THE VISIBLE BASE — never «absent in the bank».

Sources (no new detectors where M12 has one; nothing ranked by importance; no model):

- the documents of the question: ids named in it, the documents chosen with «@», then the research step's documents;
- M12 rules over them, reused as-is (`quality_review`): template sections missing or empty and the «Требует
  уточнения» placeholder (`template_sections/1`; a document without a template binding → completeness «not
  checked»), unresolved links (`links/1`, the target id is not repeated: a hidden and a missing document look alike);
- explicit statements of a gap in an approved document («… не определён», «… неизвестно», «… не указан») that share a
  term with the question (any such statement of a document the question names);
- drafts on the topic in the reader's snapshot: excluded from grounding and reported as «not checked» — a draft is
  neither confirmation nor proof of absence;
- the question's own scope words: Confluence and «the whole bank» are «not checked» here, said out loud.

Conflicting and ambiguous gaps come from the A2 claim analysis (the engine turns real / possible conflicts into gaps
for this skill). Every quote is a candidate the validator re-checks against the reader's current snapshot. A fix is at
most a suggested next step (a coauthor draft a person runs); nothing is written.
"""

from __future__ import annotations

import re

from app.domain.models import DocStatus, DocumentRecord
from app.domain.templates import PLACEHOLDER
from app.domain.workflow import NextAction
from app.orchestration.plan import PlannedStep
from app.orchestration.specialists import Candidate, Excluded, GapDraft, StepContext, StepOutput
from app.orchestration.specialists.research import DOC_ID_RE, _score, question_terms
from app.services.assistant import MIN_QUOTE_CHARS
from app.services.prepared_text import prepare, prepared
from app.services.quality_review import _broken, _sections

MAX_DOCUMENTS = 4  # documents examined for gaps (named first)
MAX_GAPS_PER_DOCUMENT = 3
MAX_DRAFTS = 2
UNDEFINED_RE = re.compile(
    r"не\s+определ[её]н\w*|неизвестн\w*|не\s+указан\w*|не\s+описан\w*|не\s+задан\w*|не\s+установлен\w*",
    re.IGNORECASE,
)
CONFLUENCE_RE = re.compile(r"confluence|конфлюенс", re.IGNORECASE)
BANK_RE = re.compile(r"\bбанк\w*|организаци\w*|компани\w*", re.IGNORECASE)
NOT_GROUNDING = (DocStatus.draft, DocStatus.in_review)


def _focus(ctx: StepContext, out: StepOutput) -> tuple[list[DocumentRecord], set[str]]:
    """(documents to examine, ids the reader named or chose)."""
    named: list[str] = []
    for word in dict.fromkeys(DOC_ID_RE.findall(ctx.question)):
        doc = ctx.doc(word)
        if doc is not None:
            named.append(doc.id)
        elif ctx.snapshot.get(word) is None and re.fullmatch(r"[A-Z]+-[A-Z]+-\d{3}", word):
            out.unknowns.append(f"Документ {word} не найден в доступном вам каталоге.")
    named += [d.id for d in ctx.documents if d.status == DocStatus.approved]
    found = [c.document_id for output in ctx.prior.values() for c in output.candidates]
    docs: list[DocumentRecord] = []
    for doc_id in dict.fromkeys([*named, *found]):
        doc = ctx.doc(doc_id)
        if doc is not None and doc.status == DocStatus.approved:
            docs.append(doc)
    return docs[:MAX_DOCUMENTS], set(named)


def _quote(ctx: StepContext, out: StepOutput, step: PlannedStep, doc: DocumentRecord, text: str) -> list[str]:
    if len(text) < MIN_QUOTE_CHARS:
        return []
    for candidate in out.candidates:
        if candidate.document_id == doc.id and candidate.quote == text:
            return [candidate.key]
    if not ctx.budget.add_source(doc.id):
        return []
    key = f"{step.id}:gap:{len(out.candidates) + 1}"
    out.candidates.append(Candidate(key, doc.id, text, text))
    return [key]


def _section_of(doc: DocumentRecord, text: str) -> str | None:
    return next((s.heading for s in doc.sections if text in s.text), None)


def _document_gaps(
    ctx: StepContext, out: StepOutput, step: PlannedStep, doc: DocumentRecord, explicit: bool, terms: set[str]
) -> None:
    registry = ctx.services.get("templates")
    found: list[GapDraft] = []
    quoted: set[str] = set()
    if (
        explicit and registry is not None
    ):  # template completeness only for a document the reader named or chose
        notes: list[str] = []
        for finding in _sections(doc, registry, notes):
            evidence = finding.evidence[0] if finding.evidence else None
            quote = (
                evidence.quote
                if evidence is not None and evidence.verified_quote and evidence.quote
                else None
            )
            keys = _quote(ctx, out, step, doc, quote) if quote else []
            if quote:
                quoted.add(quote)
            topic = f"раздел «{evidence.section}»" if evidence and evidence.section else "заполнение разделов"
            found.append(GapDraft("missing_in_visible_kb", topic, finding.statement, doc.id, keys))
        for note in notes:
            found.append(GapDraft("not_checked", "полнота разделов по шаблону", note, doc.id))
    for section in prepared(doc).sections:
        for sentence in section.sentences:
            if sentence in quoted or not (UNDEFINED_RE.search(sentence) or PLACEHOLDER in sentence):
                continue
            if not explicit and _score(f"{section.heading} {sentence}", terms) == 0:
                continue
            keys = _quote(ctx, out, step, doc, sentence)
            if keys:
                quoted.add(sentence)
                found.append(
                    GapDraft(
                        "missing_in_visible_kb",
                        f"раздел «{section.heading}»",
                        "Документ сам говорит, что сведения не определены.",
                        doc.id,
                        keys,
                    )
                )
    for finding in _broken(ctx.snapshot, doc):
        if finding.code and finding.code.startswith("wikilink_missing"):
            found.append(
                GapDraft(
                    "missing_in_visible_kb",
                    "ссылка на документ",
                    "В документе есть ссылка на документ, который не найден среди доступных вам документов.",
                    doc.id,
                )
            )
    out.gaps += found[:MAX_GAPS_PER_DOCUMENT]
    if len(found) > MAX_GAPS_PER_DOCUMENT:
        out.notes.append(f"У {doc.id} показаны первые {MAX_GAPS_PER_DOCUMENT} пробела.")


def _drafts(ctx: StepContext, out: StepOutput, terms: set[str]) -> None:
    """Drafts on the topic: named and excluded — not confirmation, and not proof that nothing exists."""
    scored = [
        (score, doc)
        for doc in ctx.snapshot.ordered()
        if doc.status in NOT_GROUNDING and (score := _score(f"{doc.title} {doc.body}", terms)) >= 2
    ]
    for _score_value, doc in sorted(scored, key=lambda pair: -pair[0])[:MAX_DRAFTS]:
        if all(x.document_id != doc.id for x in out.excluded):
            out.excluded.append(
                Excluded(
                    doc.id, doc.title, doc.status.value, "черновик: не утверждён, подтверждением не является"
                )
            )
        out.gaps.append(
            GapDraft(
                "not_checked",
                "черновик по теме",
                "По теме есть черновик: его утверждения не проверены ревью и не являются подтверждением; пока он не "
                "утверждён, вопрос остаётся непроверенным (а не «сведений нет»).",
                doc.id,
            )
        )


def _scope_words(ctx: StepContext, out: StepOutput) -> None:
    if CONFLUENCE_RE.search(ctx.question):
        out.gaps.append(
            GapDraft(
                "not_checked",
                "Confluence",
                "Confluence в этом процессе не запрашивался: отсутствие в доступной базе SKH не означает отсутствия в "
                "Confluence.",
            )
        )
    if BANK_RE.search(ctx.question):
        out.gaps.append(
            GapDraft(
                "not_checked",
                "другие системы банка",
                "Проверена только доступная вам база SKH; утверждать, что сведений нет во всём банке, нельзя.",
            )
        )


async def knowledge_gaps(ctx: StepContext, step: PlannedStep) -> StepOutput:
    out = StepOutput()
    terms = question_terms(ctx.question)
    docs, named = _focus(ctx, out)
    await prepare(docs)  # off the event loop (PF-03)
    for doc in docs:
        _document_gaps(ctx, out, step, doc, doc.id in named, terms)
    _drafts(ctx, out, terms)
    _scope_words(ctx, out)
    targets = list(dict.fromkeys(g.document_id for g in out.gaps if g.document_id and ctx.doc(g.document_id)))
    if any(g.category == "missing_in_visible_kb" for g in out.gaps):
        out.next_actions.append(
            NextAction(
                kind="run_skill",
                label="Подготовить черновик, восполняющий пробел, навыком «Соавтор» (предложение; применяет человек)",
                target="coauthor_outline",
            )
        )
    for doc_id in targets[:2]:
        out.next_actions.append(
            NextAction(kind="ask_owner", label=f"Уточнить у владельца {doc_id}", target=doc_id)
        )
    if not out.gaps and not out.unknowns:
        out.unknowns.append(
            "Пробелов в найденных документах по вопросу не выявлено (проверена только доступная база)."
        )
    return out
