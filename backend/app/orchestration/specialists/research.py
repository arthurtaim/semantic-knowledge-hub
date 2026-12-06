"""research: find the eligible documents of the question and the sentences that state something about it.

Sources, in order: documents named by id in the question, documents the reader chose («@»), then the authorized
full-text search (the question, and the plan step's goal when a model phrased one). Quotes are whole sentences of the
pinned reader snapshot as the model would see them (masked, neutralized; a sentence with text that looks like an
instruction to an AI is never quoted). Nothing here is a fact yet — the validator re-checks every quote.
"""

from __future__ import annotations

import re

from app.domain.models import DocumentRecord
from app.domain.text import FUNCTION_WORDS, stem, tokenize
from app.orchestration.plan import PlannedStep
from app.orchestration.specialists import Candidate, Excluded, StepContext, StepOutput
from app.services.assistant import MIN_QUOTE_CHARS, prepare_passage_text

DOC_ID_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,9}(?:-[A-Z0-9]{1,12}){1,3}\b")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+|\n+")
_REDACTED = "[фрагмент скрыт"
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
STATUS_REASON = {
    "draft": "черновик — не используется как подтверждение",
    "in_review": "на ревью — не используется как подтверждение",
    "deprecated": "устарел — не используется как действующий источник",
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
    prepared, _suspicious = prepare_passage_text(text)
    out = []
    for raw in _SENTENCE_SPLIT.split(prepared):
        sentence = " ".join(raw.split()).strip(" |")
        if len(sentence) >= MIN_QUOTE_CHARS and _REDACTED not in sentence and not sentence.startswith("|"):
            out.append(sentence)
    return out


def best_quotes(doc: DocumentRecord, terms: set[str], limit: int, *, named: bool) -> list[str]:
    scored: list[tuple[int, int, str]] = []
    order = 0
    for section in doc.sections:
        heading_score = _score(section.heading, terms)
        for sentence in sentences(section.text):
            order += 1
            score = _score(sentence, terms) + heading_score
            if score > 0 or (named and order == 1):
                scored.append((score, -order, sentence))
    scored.sort(reverse=True)
    picked: list[str] = []
    for _score_value, _order, sentence in scored:
        if sentence not in picked:
            picked.append(sentence)
        if len(picked) >= limit:
            break
    return picked


async def research(ctx: StepContext, step: PlannedStep) -> StepOutput:
    out = StepOutput()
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
        quotes = best_quotes(doc, terms, QUOTES_PER_DOCUMENT, named=doc_id in named or doc in ctx.documents)
        if not quotes:
            continue
        used += 1
        for n, quote in enumerate(quotes, 1):
            out.candidates.append(
                Candidate(key=f"{step.id}:{doc.id}:{n}", document_id=doc.id, quote=quote, statement=quote)
            )
    if not out.candidates:
        out.unknowns.append("В доступных вам утверждённых документах подходящих утверждений не найдено.")
    return out
