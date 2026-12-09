"""graph_analysis: how the documents of the question are linked — typed relations declared by people and `references`
links (WikiLink / related_ids) SEPARATELY, backlinks, a path between two documents, and what links do not prove.

Focus: documents named by id in the question, the documents the reader chose («@»), otherwise the search hits whose
titles match the question. Reads only through `graph_inspect` / `knowledge_search` (the skill's allowlist, the shared
budget; both compute from the reader's snapshot, a hidden document is absent) and the pinned snapshot. A link is a
graph FACT (its provenance is the tool's system fact); the sentence that shows it — a sentence of the source naming
the target, or of the target naming the source — is a candidate quote the validator re-checks.
"""

from __future__ import annotations

import re

from app.domain.models import DocumentRecord
from app.orchestration.plan import PlannedStep
from app.orchestration.specialists import Candidate, LinkDraft, StepContext, StepOutput
from app.orchestration.specialists.research import (
    DOC_ID_RE,
    _score,
    best_quotes,
    question_terms,
    sentences,
)
from app.services.assistant import MIN_QUOTE_CHARS

MAX_FOCUS = 2
MAX_LINKS = 12
SEARCH_LIMIT = 6


def _mentioning(doc: DocumentRecord, other_id: str) -> str | None:
    wanted = re.compile(rf"(?<![\w-]){re.escape(other_id)}(?![\w-])")
    for section in doc.sections:
        for sentence in sentences(section.text):
            if len(sentence) >= MIN_QUOTE_CHARS and wanted.search(sentence):
                return sentence
    return None


async def _focus(ctx: StepContext, out: StepOutput) -> list[DocumentRecord]:
    focus: list[DocumentRecord] = []
    for word in dict.fromkeys(DOC_ID_RE.findall(ctx.question)):
        doc = ctx.snapshot.get(word)
        if doc is not None:
            focus.append(doc)
        elif re.fullmatch(r"[A-Z]+-[A-Z]+-\d{3}", word):
            out.unknowns.append(f"Документ {word} не найден в доступном вам каталоге.")
    for doc in ctx.documents:
        if all(d.id != doc.id for d in focus):
            focus.append(doc)
    if focus:
        return focus[:MAX_FOCUS]
    result = await ctx.call(
        "knowledge_search", {"operation": "search", "query": ctx.question[:300], "limit": SEARCH_LIMIT}
    )
    if result is None:
        out.partial = True
        out.notes.append("Бюджет вызовов исчерпан: документы для связей не выбраны.")
        return []
    if result.outcome != "ok":
        out.notes.append("Поиск по базе недоступен.")
        return []
    hits = [d for i in dict.fromkeys(p.document_id for p in result.passages) if (d := ctx.snapshot.get(i))]
    terms = question_terms(ctx.question)
    titled = sorted(
        (d for d in hits if _score(d.title, terms) > 0), key=lambda d: -_score(d.title, terms)
    )  # stable: search order among equal title matches
    return titled[:MAX_FOCUS] if titled else hits[:1]


def _link(row: dict[str, object], direction: str) -> LinkDraft:
    via = row.get("declared_via") or row.get("provenance") or []
    return LinkDraft(
        source=str(row.get("from")),
        target=str(row.get("to")),
        relation=str(row.get("relation") or "references"),
        via=[str(v) for v in via] if isinstance(via, list) else [],
        direction=direction,
        status=str(row["status"]) if row.get("status") else None,
    )


async def graph_analysis(ctx: StepContext, step: PlannedStep) -> StepOutput:
    out = StepOutput()
    focus = await _focus(ctx, out)
    if not focus:
        if not out.partial:
            out.unknowns.append(
                "Документы, связи которых нужно объяснить, в доступном вам каталоге не найдены."
            )
        return out
    links: list[LinkDraft] = []
    if len(focus) == 2:
        a, b = focus
        result = await ctx.call(
            "graph_inspect", {"operation": "path", "document_id": a.id, "target_id": b.id}
        )
        if result is None:
            out.partial = True
            out.notes.append("Бюджет вызовов исчерпан: путь не проверен.")
        elif result.outcome == "ok":
            if result.fact is not None:
                out.facts.append(result.fact)
            if result.payload.get("path_found"):
                links += [_link(e, "path") for e in result.payload.get("edges") or [] if isinstance(e, dict)]
            elif result.payload.get("search_truncated"):  # T31: a cut search is not «no link»
                out.partial = True
                out.unknowns.append(
                    f"Поиск пути между {a.id} и {b.id} остановлен на пределе обхода: связь не найдена в пределах "
                    "обхода, но и её отсутствие не установлено."
                )
            else:
                out.unknowns.append(f"Связи между {a.id} и {b.id} в доступном графе (до 4 шагов) не найдено.")
    else:
        doc = focus[0]
        result = await ctx.call(
            "graph_inspect",
            {"operation": "links", "document_id": doc.id, "direction": "both", "limit": MAX_LINKS},
        )
        if result is None:
            out.partial = True
            out.notes.append("Бюджет вызовов исчерпан: связи не проверены.")
        elif result.outcome == "ok":
            if result.fact is not None:
                out.facts.append(result.fact)
            for row in result.payload.get("links") or []:
                if isinstance(row, dict):
                    links.append(_link(row, str(row.get("direction") or "out")))
            if not links:
                out.unknowns.append(f"У документа {doc.id} в доступном графе нет связей.")
    seen: set[tuple[str, str, str]] = set()
    for n, link in enumerate(links[:MAX_LINKS], 1):
        key = (link.source, link.target, link.relation)
        if key in seen:
            continue
        seen.add(key)
        quote, quoted_id = None, None
        source, target = ctx.doc(link.source), ctx.doc(link.target)
        if source is not None and (quote := _mentioning(source, link.target)):
            quoted_id = source.id
        elif target is not None and (quote := _mentioning(target, link.source)):
            quoted_id = target.id
        if quote and quoted_id and ctx.budget.add_source(quoted_id):
            link.candidate_key = f"{step.id}:link:{n}"
            out.candidates.append(Candidate(link.candidate_key, quoted_id, quote, quote))
        out.links.append(link)
    terms = question_terms(ctx.question)
    for doc in focus:
        eligible = ctx.doc(doc.id)
        if eligible is None or not ctx.budget.add_source(eligible.id):
            continue
        for k, quote in enumerate(best_quotes(eligible, terms, 1, named=True), 1):
            if all(c.quote != quote for c in out.candidates):
                out.candidates.append(Candidate(f"{step.id}:{eligible.id}:{k}", eligible.id, quote, quote))
    return out
