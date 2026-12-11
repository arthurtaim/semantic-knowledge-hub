"""research: find the eligible documents of the question and the sentences that state something about it.

Sources, in order: documents named by id in the question, documents the reader chose («@»), then the authorized
full-text search (the question, and the plan step's goal when a model phrased one). Quotes are whole sentences of the
pinned reader snapshot as the model would see them (masked, neutralized; a sentence with text that looks like an
instruction to an AI is never quoted). Nothing here is a fact yet — the validator re-checks every quote.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.domain.models import DocumentRecord
from app.domain.text import FUNCTION_WORDS, stem, tokenize
from app.orchestration.claims import about_subjects, claims_of
from app.orchestration.plan import PlannedStep
from app.orchestration.specialists import Candidate, Excluded, StepContext, StepOutput
from app.services.assistant import prepare_passage_text
from app.services.prepared_text import prepare, prepared, quotable_sentences

DOC_ID_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,9}(?:-[A-Z0-9]{1,12}){1,3}\b")
# Verbs of the request itself («процитируй», «сравни», …): they say what to do, not what to look for.
_REQUEST_STEMS = frozenset(
    stem(w)
    for w in [
        "процитируй",
        "сравни",
        "покажи",
        "назови",
        "найди",
        "объясни",
        "проверь",
        "отдели",
        "скажи",
        "перечисли",
        "опиши",
        "выдумывай",
        "утверждения",
        "утверждённых",
        "документах",
        "документы",
        "источники",
        "источников",
        "какие",
        "какой",
        "каких",
        "где",
        "почему",
    ]
)
MAX_DOCUMENTS = 6
QUOTES_PER_DOCUMENT = 2
# A2: a comparison needs the OTHER statements about the same subject — one extra authorized search per subject of a
# typed claim (at most two subjects, counted against the workflow's tool budget).
MAX_EXPANSION_SUBJECTS = 2
# M14.1 ER-09 / §10: an aspect the question asks (retention, owner) that no quote covers gets one more authorized search
# — at most two aspects, only when needed, counted against the same tool budget
MAX_ASPECT_SEARCHES = 2
# words that ask about the typed predicate «frequency»: a sentence that states a frequency answers them
FREQUENCY_CUES = frozenset(
    stem(w)
    for w in [
        "частота",
        "частоты",
        "частоте",
        "периодичность",
        "расписание",
        "расписании",
        "обновление",
        "обновляется",
        "загрузка",
        "frequency",
        "schedule",
        "refresh",
    ]
)
STATUS_REASON = {
    "draft": "черновик — не используется как подтверждение",
    "in_review": "на рассмотрении — не используется как подтверждение",
    "deprecated": "устаревший — не используется как действующий источник",
}


def question_terms(*texts: str) -> set[str]:
    terms: set[str] = set()
    for text in texts:
        for token in tokenize(text):
            if token in FUNCTION_WORDS or len(token) < 3:
                continue
            if "-" in token and any(ch.isdigit() for ch in token):
                terms.add(token)  # an identifier: one exact term
                continue
            stemmed = stem(token)
            if stemmed not in _REQUEST_STEMS:
                terms.add(stemmed)
    return terms


def _score(text: str, terms: set[str]) -> int:
    tokens = tokenize(text)
    stems = {stem(t) for t in tokens} | {t for t in tokens if "-" in t}
    return len(stems & terms)


def sentences(text: str) -> list[str]:
    """The quotable sentences of any text (a document section is better served by `prepared_text.prepared`)."""
    return quotable_sentences(prepare_passage_text(text)[0])


def best_quotes(
    doc: DocumentRecord, terms: set[str], limit: int, *, named: bool, passages: Sequence[str] = ()
) -> list[str]:
    """Over the document revision's prepared sentences (M14.1 PF-03: stems and claims computed once per revision).

    `passages` (M14 final RC-2): the sentences of the passages the authorized search returned for this document — the
    sections its ranker chose. When a ranked section has no pick, the last pick gives way to the best sentence of that
    section that shares a word of the question or of its heading (unless the last pick is the only one standing for
    another ranked section): the model reads the sections of the quotes, and a ranked section is no longer lost to the
    two best-overlapping sentences of other sections. A sentence sharing no word of the question is never taken from
    a passage (a section the search found by a prefix such as «хранит» ~ «хранилище» says nothing about the question).
    The number of quotes does not change."""
    scored: list[tuple[int, int, str]] = []
    # the sentences of the ranked passages that share a question word
    ranked: list[tuple[int, int, int, str]] = []
    where: dict[str, int] = {}  # sentence → its section (first occurrence)
    order = 0
    asks_frequency = bool(terms & FREQUENCY_CUES)
    prep = prepared(doc)
    inside = {" ".join(p.split()).casefold() for p in passages if p}
    for si, section in enumerate(prep.sections):
        heading_score = len(section.heading_stems & terms)
        stems = section.stems if section.sentences else []
        for k, sentence in enumerate(section.sentences):
            order += 1
            where.setdefault(sentence, si)
            score = len(stems[k] & terms) + heading_score
            if asks_frequency and prep.claims(si, k, claims_of):
                score += 2  # the sentence states what was asked (a typed frequency claim)
            if score > 0 or (named and order == 1):
                scored.append((score, -order, sentence))
            if score > 0 and inside and " ".join(sentence.split()).casefold() in inside:
                ranked.append((score, -order, si, sentence))
    scored.sort(reverse=True)
    picked: list[str] = []
    for _score_value, _order, sentence in scored:
        if sentence not in picked:
            picked.append(sentence)
        if len(picked) >= limit:
            break
    if ranked and limit > 0:
        sections = {si for _s, _o, si, _t in ranked}
        covered = {where[s] for s in picked} & sections
        missing = [r for r in ranked if r[2] not in covered]
        if missing:
            best = max(missing)[3]
            if len(picked) < limit:
                picked.append(best)
            else:
                last = where[picked[-1]]
                alone = last in sections and sum(where[s] == last for s in picked) == 1
                if not alone:  # the last pick gives way unless it alone stands for another ranked passage
                    picked[-1] = best
    return picked


async def research(ctx: StepContext, step: PlannedStep) -> StepOutput:
    out = StepOutput()
    if ctx.excluded:
        out.reasons.append("excluded_sources")  # the question excluded sources: `ctx.doc` never returns them
    goal_is_model_phrased = step.goal and step.goal not in ctx.question
    terms = question_terms(ctx.question, step.goal if goal_is_model_phrased else "")
    named = [i for i in dict.fromkeys(DOC_ID_RE.findall(ctx.question)) if ctx.snapshot.get(i) is not None]
    for word in dict.fromkeys(DOC_ID_RE.findall(ctx.question)):
        if ctx.snapshot.get(word) is None and re.fullmatch(r"[A-Z]+-[A-Z]+-\d{3}", word):
            out.unknowns.append(f"Документ {word} не найден в доступном вам каталоге.")
    ordered: list[str] = []
    for doc_id in [*named, *(d.id for d in ctx.documents)]:
        if doc_id not in ordered:
            ordered.append(doc_id)
    queries = [ctx.question[:300]]
    if goal_is_model_phrased:
        queries.append(step.goal[:300])
    # M14 final RC-2: the sentences of the passages the search ranked, per document
    ranked: dict[str, list[str]] = {}
    for query in queries:
        if len(query.strip()) < 2:
            continue
        result = await ctx.call(
            "knowledge_search", {"operation": "search", "query": query, "limit": MAX_DOCUMENTS}
        )
        if result is None:
            out.partial = True
            out.notes.append("Бюджет вызовов исчерпан: поиск выполнен не полностью.")
            break
        if result.outcome != "ok":
            out.notes.append("Поиск по базе недоступен.")
            continue
        for passage in result.passages:
            if passage.document_id not in ordered:
                ordered.append(passage.document_id)
            if ctx.services.get("m14"):
                ranked.setdefault(passage.document_id, []).extend(sentences(passage.text))
        for row in result.payload.get("excluded_by_status") or []:
            doc = ctx.visible_ineligible(str(row.get("document_id")))
            if doc is not None and all(e.document_id != doc.id for e in out.excluded):
                out.excluded.append(
                    Excluded(
                        doc.id, doc.title, doc.status.value, STATUS_REASON.get(doc.status.value, "не допущен")
                    )
                )
    used = 0
    for doc_id in ordered:
        doc = ctx.doc(doc_id)
        if doc is None:
            ineligible = ctx.visible_ineligible(doc_id)
            if ineligible is not None and all(e.document_id != doc_id for e in out.excluded):
                reason = STATUS_REASON.get(ineligible.status.value, "не допущен")
                out.excluded.append(
                    Excluded(ineligible.id, ineligible.title, ineligible.status.value, reason)
                )
            continue
        if used >= MAX_DOCUMENTS or not ctx.budget.add_source(doc.id):
            out.partial = True
            out.notes.append("Достигнут предел числа источников.")
            break
        await prepare(
            [doc], scoring=True
        )  # the first preparation of a revision runs off the event loop (PF-03)
        quotes = best_quotes(
            doc,
            terms,
            QUOTES_PER_DOCUMENT,
            named=doc_id in named or doc in ctx.documents,
            passages=ranked.get(doc_id, ()),
        )
        if not quotes:
            continue
        used += 1
        for n, quote in enumerate(quotes, 1):
            out.candidates.append(
                Candidate(key=f"{step.id}:{doc.id}:{n}", document_id=doc.id, quote=quote, statement=quote)
            )
    await _expand_by_subject(ctx, step, out, ordered)
    await _search_aspects(ctx, step, out)
    if not out.candidates:
        out.unknowns.append("В доступных вам утверждённых документах подходящих утверждений не найдено.")
    return out


def _claim_sentences(doc: DocumentRecord, subject: str) -> list[str]:
    found: list[str] = []
    prep = prepared(doc)
    for si, section in enumerate(prep.sections):
        for k, sentence in enumerate(section.sentences):
            if any(
                c.subject and c.subject.casefold() == subject.casefold()
                for c in prep.claims(si, k, claims_of)
            ):
                found.append(sentence)
                if len(found) >= QUOTES_PER_DOCUMENT:
                    return found
    return found


async def _expand_by_subject(
    ctx: StepContext, step: PlannedStep, out: StepOutput, ordered: list[str]
) -> None:
    """For the subjects of the typed claims found so far, look for the other eligible documents that state the same
    predicate about them (the other side of a possible conflict)."""
    subjects: list[str] = []
    for candidate in out.candidates:
        for claim in claims_of(candidate.quote):
            if claim.subject and claim.subject not in subjects:
                subjects.append(claim.subject)
    quoted = {(c.document_id, c.quote) for c in out.candidates}
    for subject in subjects[:MAX_EXPANSION_SUBJECTS]:
        out.reasons.append("subject_expansion")
        result = await ctx.call(
            "knowledge_search", {"operation": "search", "query": subject, "limit": MAX_DOCUMENTS}
        )
        if result is None:
            out.partial = True
            out.notes.append("Бюджет вызовов исчерпан: сравнение выполнено не полностью.")
            return
        if result.outcome != "ok":
            continue
        hits = list(dict.fromkeys([*ordered, *(p.document_id for p in result.passages)]))
        for row in result.payload.get("excluded_by_status") or []:
            doc = ctx.visible_ineligible(str(row.get("document_id")))
            if doc is not None and all(e.document_id != doc.id for e in out.excluded):
                out.excluded.append(
                    Excluded(
                        doc.id, doc.title, doc.status.value, STATUS_REASON.get(doc.status.value, "не допущен")
                    )
                )
        for doc_id in hits:
            doc = ctx.doc(doc_id)
            if doc is None:
                continue
            await prepare([doc])
            fresh = [q for q in _claim_sentences(doc, subject) if (doc.id, q) not in quoted]
            if not fresh:
                continue
            if not ctx.budget.add_source(doc.id):
                out.partial = True
                out.notes.append("Достигнут предел числа источников.")
                return
            for n, quote in enumerate(fresh, 1):
                quoted.add((doc.id, quote))
                out.candidates.append(
                    Candidate(
                        key=f"{step.id}:{doc.id}:c{len(quoted)}{n}",
                        document_id=doc.id,
                        quote=quote,
                        statement=quote,
                    )
                )


async def _search_aspects(ctx: StepContext, step: PlannedStep, out: StepOutput) -> None:
    """The frame's aspects that no quote about the question's subject covers: one more authorized search per aspect
    (subject + aspect), and the sentences of the hits about the subject that name the aspect. Not covered after it:
    the answer says so (`claims.uncovered`) instead of answering from a nearby sentence."""
    from app.orchestration.frame import aspect_covered  # the frame module imports this one

    frame = ctx.frame
    aspects: list[str] = list(getattr(frame, "aspects", None) or []) if frame is not None else []
    if not aspects:
        return
    subjects: list[str] = list(getattr(frame, "subjects", None) or [])
    quoted = {(c.document_id, c.quote) for c in out.candidates}
    covering = [c.quote for c in out.candidates if about_subjects(ctx.snapshot.get(c.document_id), subjects)]
    missing = [a for a in aspects if not aspect_covered(a, covering)]
    for aspect in missing[:MAX_ASPECT_SEARCHES]:
        out.reasons.append("aspect_search")
        query = " ".join([*subjects[:2], aspect])[:300]
        result = await ctx.call(
            "knowledge_search", {"operation": "search", "query": query, "limit": MAX_DOCUMENTS}
        )
        if result is None:
            out.partial = True
            out.notes.append("Бюджет вызовов исчерпан: поиск по аспектам вопроса выполнен не полностью.")
            return
        if result.outcome != "ok":
            continue
        for doc_id in dict.fromkeys(p.document_id for p in result.passages):
            doc = ctx.doc(doc_id)  # eligible, visible and not excluded by the question
            if doc is None or not about_subjects(doc, subjects):
                continue
            await prepare([doc])
            fresh = [
                sentence
                for section in prepared(doc).sections
                for sentence in section.sentences
                if (doc.id, sentence) not in quoted and aspect_covered(aspect, [sentence])
            ][:QUOTES_PER_DOCUMENT]
            if not fresh:
                continue
            if not ctx.budget.add_source(doc.id):
                out.partial = True
                out.notes.append("Достигнут предел числа источников.")
                return
            for n, quote in enumerate(fresh, 1):
                quoted.add((doc.id, quote))
                out.candidates.append(
                    Candidate(
                        key=f"{step.id}:{doc.id}:a{len(quoted)}{n}",
                        document_id=doc.id,
                        quote=quote,
                        statement=quote,
                    )
                )
            break  # one document that answers the aspect is enough
