"""Typed claims of VERIFIED quotes and their comparison (M13-A2), plus the honest «not found» for named terms.

The detectors are M12's (ADR R8): the frequency patterns, the identifier pattern and the conditional wording of
`quality_review` (rule frequency_mismatch/1) and the negation of `relationship_discovery.extract`. Claims are read only
from verified quotes, so every side of a comparison is a verbatim citation of the reader's snapshot.

Attribution (M13.1-CLAIM-ATTRIBUTION). The document a quote comes from is never the subject by itself, and an
identifier is not a subject just because the quote names it:
- a sentence is cut into clauses («, а …», «, но …», «; …», «, где / который …», «, whereas / while / but …»); a clause
  that names exactly one frequency is one claim, with the negation and the condition of THAT clause — a leading frame
  («Неверно, что …», «Если …,», «Возможно, …» before the first identifier) governs every clause of the sentence;
- an identifier governed by a relation word («вместо», «в отличие от», «противоречит», «заменяет», «согласно», «см.»,
  «instead of», «unlike», «according to» …; `app/domain/attribution.py`, shared with M10) is a MENTION of the claim,
  never its subject;
- the remaining identifier of the clause is the subject; several are subjects only when coordinated («A и B …»);
  otherwise the claim keeps the uncertainty — no subject, the candidates listed — and is never a side of a conflict.
A WikiLink is only syntax here: `[[ID]]` and `ID` play the same role, and a claim never creates a link or a relation.

Classes (ADR §2.4):
- real — plain claims (no negation, no condition) about the same subject and predicate with different values, every
  side from an approved document;
- possible — a conditional claim, or a side from a non-approved document (only when the reader included drafts), whose
  value differs from a plain approved one;
- insufficient_evidence — set by the engine when a side of a «real» conflict was not verified.
A negated sentence is never a side: it denies a value, it does not state one (as in M12: counted, not shown).
M14 (T20, owner decision O-3, only with M14 on): an approved plain statement of a value and an approved plain NEGATION of
the same value for the same subject and predicate are a «real» conflict — both sides shown, never resolved by the server.
Importance (T1–T4) never decides which side is true.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.attribution import clauses as _clauses
from app.domain.attribution import elliptical, relative, roles, subjects
from app.domain.models import DocumentRecord
from app.domain.status_labels import status_label
from app.domain.workflow import QUOTE_KINDS, ClaimInfo, ConflictItem, EvidenceItem
from app.services.quality_review import _FREQUENCY_RE, _FREQUENCY_RU, _KEY_RE, CONDITIONAL_RE
from app.services.relationship_discovery.extract import NEGATION_RE

PREDICATE_LABEL = {"frequency": "частота"}
FREQUENCY_LABEL = dict(_FREQUENCY_RU)
# a named thing of the question: a Latin word, an acronym or an identifier (SLA, payload_text, SYN-CAT)
_SALIENT_RE = re.compile(r"(?<![\w-])[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*(?![\w-])")
_URL_RE = re.compile(r"(?i)\b(?:[a-z][a-z0-9+.-]*://|www\.)\S+")  # a URL is never echoed or looked up
# English function words and question words are never a «missing» term (ER-08: «What» was reported as not found)
_SALIENT_STOP = frozenset(
    {
        *("a", "an", "and", "id", "ids", "in", "is", "of", "on", "or", "the", "to"),
        *("what", "which", "who", "whom", "whose", "when", "where", "why", "how"),
        *("do", "does", "did", "are", "was", "were", "be", "been", "being", "has", "have", "had"),
        *("can", "could", "should", "would", "will", "shall", "may", "might", "must"),
        *(
            "this",
            "that",
            "these",
            "those",
            "there",
            "it",
            "its",
            "they",
            "them",
            "their",
            "we",
            "our",
            "you",
            "your",
        ),
        *(
            "for",
            "from",
            "with",
            "without",
            "by",
            "at",
            "as",
            "about",
            "into",
            "onto",
            "over",
            "under",
            "between",
        ),
        *(
            "after",
            "before",
            "during",
            "than",
            "then",
            "if",
            "not",
            "no",
            "yes",
            "all",
            "any",
            "each",
            "every",
        ),
        *(
            "some",
            "many",
            "much",
            "more",
            "most",
            "other",
            "only",
            "also",
            "please",
            "tell",
            "show",
            "list",
            "me",
        ),
        *("data", "period", "kind", "type", "value", "values", "current", "currently", "now", "today"),
    }
)
MAX_SALIENT = 3


ClaimTime = Literal["current", "historical", "planned"]
ClaimEnvironment = Literal["any", "production", "test"]

# M14.1 ER-04 / ER-05 (order §10.6): the CONTEXT of a typed claim — when (past / plan), where (test / production) and how
# much (a quantifier) — read from the sentence by a small bounded classifier. Two claims are a conflict only in the same
# context; the semantic reading of prose is the model's (the answer check), never a growing list of patterns here.
_HISTORICAL_RE = re.compile(
    r"(?i)(?<![\w-])(до\s+(?:\d{4}|миграци\w*|перехода|замены|внедрени\w*)|ранее|раньше|прежде|в\s+прошлом|когда-то|"
    r"until\s+\d{4}|before\s+(?:\d{4}|that|the\s+migration)|previously|formerly|used\s+to|in\s+the\s+past)(?![\w-])"
)
_PAST_VERB_RE = re.compile(
    r"(?i)(?<![\w-])(обновлял\w*|загружал\w*|выгружал\w*|передавал\w*|выполнял\w*|was|were|had\s+been)(?![\w-])"
)
# a plan named as such; the bare future tense («будет», «will») is a plan only outside a condition — in «если …, то
# будет …» it is the grammar of the consequence, and the claim stays a possible side of the current state (A4-04)
_PLANNED_RE = re.compile(
    r"(?i)(?<![\w-])(планиру\w*|запланирован\w*|в\s+будущем|(?:is|are)\s+(?:planned|scheduled)\s+to)(?![\w-])"
)
_FUTURE_RE = re.compile(r"(?i)(?<![\w-])(будет|будут|станет|станут|will|shall|going\s+to)(?![\w-])")
_TEST_ENV_RE = re.compile(
    r"(?i)(?<![\w-])(тестов\w*\s+(?:сред\w*|контур\w*|стенд\w*|окружени\w*)|на\s+тестов\w*|test\s+(?:environment|env|"
    r"stand)|staging|sandbox|песочниц\w*)(?![\w-])"
)
_PROD_ENV_RE = re.compile(
    r"(?i)(?<![\w-])(рабоч\w*\s+контур\w*|промышленн\w*\s+(?:сред\w*|контур\w*)|продуктив\w*|в\s+проде|"
    r"production)(?![\w-])"
)
_QUANTIFIER_RE = re.compile(
    r"(?i)(?<![\w-])(не\s+все|некотор\w*|отдельн\w*|часть|частично|в\s+ряде|not\s+all|some|partially|certain)(?![\w-])"
)
# a statement someone REJECTED is a hypothesis, never a fact; a cancelled one is denied (ER-10)
_REJECTED_RE = re.compile(
    r"(?i)(?<![\w-])(отклон[её]н\w*|отклонил\w*|отвергнут\w*|rejected|declined)(?![\w-])"
)
_CANCELLED_RE = re.compile(
    r"(?i)(?<![\w-])(отмен(?:ил|ила|или|ено|ена|ён|ен|ены|яет|яют)|упразднен\w*|cancel{1,2}ed|discontinued|"
    r"abolished)(?![\w-])"
)


def _context(text: str, conditional: bool = False) -> tuple[ClaimTime, ClaimEnvironment, bool]:
    time: ClaimTime = (
        "planned"
        if _PLANNED_RE.search(text) or (not conditional and _FUTURE_RE.search(text))
        else "historical"
        if _HISTORICAL_RE.search(text) or _PAST_VERB_RE.search(text)
        else "current"
    )
    environment: ClaimEnvironment = (
        "test" if _TEST_ENV_RE.search(text) else "production" if _PROD_ENV_RE.search(text) else "any"
    )
    return time, environment, _QUANTIFIER_RE.search(text) is not None


@dataclass(frozen=True)
class TypedClaim:
    subject: str | None  # None: the value is stated, but its subject is not unambiguous (see `candidates`)
    predicate: str
    value: str
    negated: bool
    conditional: bool
    candidates: tuple[str, ...] = ()  # the identifiers an unattributed value could be about
    mentions: tuple[str, ...] = ()  # governed by a relation word in the clause: never the subject
    time: ClaimTime = "current"  # M14.1 ER-04
    environment: ClaimEnvironment = "any"
    quantified: bool = False  # «не все», «некоторые»: about a part — never a side of a conflict

    @property
    def context(self) -> tuple[str, str]:
        """Two claims are comparable only in the same context; an unnamed environment is the production one."""
        return self.time, "test" if self.environment == "test" else "production"


def _frame(clause: str) -> tuple[bool, bool, str]:
    """A negation / condition of the first clause BEFORE its first identifier frames the whole sentence; the head."""
    first = _KEY_RE.search(clause)
    head = clause[: first.start()] if first else clause
    return NEGATION_RE.search(head) is not None, CONDITIONAL_RE.search(head) is not None, head


def affirms_mention(sentence: str, identifier: str) -> bool:
    """M14.1 GR-08: the clause of `sentence` that names `identifier` affirms it — by the rule typed claims use (a
    negation / condition of the first clause before its first identifier frames the sentence; the clause's own wording
    may deny or condition it). A negation in ANOTHER clause does not take the quote away from a declared link."""
    wanted = re.compile(rf"(?<![\w-]){re.escape(identifier)}(?![\w-])")
    clauses = _clauses(sentence)
    if not clauses:
        return False
    frame_negated, frame_conditional, head = _frame(clauses[0])
    frame_rejected = _REJECTED_RE.search(sentence) is not None
    for index, clause in enumerate(clauses):
        if wanted.search(clause) is None:
            continue
        tail = clause[len(head) :] if index == 0 else clause
        clause_negated = NEGATION_RE.search(tail) is not None or _CANCELLED_RE.search(tail) is not None
        conditional = frame_conditional or frame_rejected or CONDITIONAL_RE.search(clause) is not None
        return frame_negated == clause_negated and not conditional
    return False


def claims_of(text: str) -> list[TypedClaim]:
    if _KEY_RE.search(text) is None:
        return []  # no identifier: nothing a value could be mis-attributed to, no claim (as in M12)
    clauses = _clauses(text)
    frame_negated, frame_conditional, head = _frame(clauses[0])
    frame_rejected = _REJECTED_RE.search(text) is not None
    parsed: list[tuple[str, set[str], list[re.Match[str]], tuple[str, ...]]] = []
    for clause in clauses:
        values = {canon for canon, _label, pattern in _FREQUENCY_RE if pattern.search(clause)}
        free, mentions = roles(clause, _KEY_RE)
        parsed.append((clause, values, free, mentions))
    # identifiers of clauses that state no value: what an unattributed value elsewhere in the sentence could be about
    idle = tuple(dict.fromkeys(k.group(0) for _c, values, free, _m in parsed if not values for k in free))
    priors: list[list[re.Match[str]]] = [[], *(free for _c, _v, free, _m in parsed[:-1])]
    # an unnamed value next to another value («… ежечасно в будни, а ежедневно — в выходные») may be any subject's
    ellipsis = elliptical(
        [
            (bool(values), bool(free or mentions or (prior and relative(clause))))
            for (clause, values, free, mentions), prior in zip(parsed, priors, strict=True)
        ]
    )
    claims: list[TypedClaim] = []
    for index, ((clause, values, free, mentions), prior) in enumerate(zip(parsed, priors, strict=True)):
        if len(values) != 1:
            continue  # none, or several in one clause: no single claim
        value = next(iter(values))
        # the clause's own wording after the head: a denial of a denial («Неверно, что X не …») affirms (ER-10)
        tail = clause[len(head) :] if index == 0 else clause
        clause_negated = NEGATION_RE.search(tail) is not None or _CANCELLED_RE.search(tail) is not None
        negated = frame_negated != clause_negated
        conditional = frame_conditional or frame_rejected or CONDITIONAL_RE.search(clause) is not None
        time, environment, quantified = _context(f"{head} {clause}" if index else clause, conditional)
        # a relative clause is about the name before it; its own identifier is then not safely the subject
        clash = bool(free and prior and relative(clause))
        if not ellipsis and not clash and (named := subjects(clause, free)):
            claims += [
                TypedClaim(
                    name,
                    "frequency",
                    value,
                    negated,
                    conditional,
                    mentions=mentions,
                    time=time,
                    environment=environment,
                    quantified=quantified,
                )
                for name in named
            ]
            continue
        own = [k.group(0) for k in free]
        candidates = tuple(dict.fromkeys([*(k.group(0) for k in prior if clash), *own])) or idle
        if candidates or mentions:
            claims.append(
                TypedClaim(
                    None,
                    "frequency",
                    value,
                    negated,
                    conditional,
                    candidates=candidates,
                    mentions=mentions,
                    time=time,
                    environment=environment,
                    quantified=quantified,
                )
            )
    return claims


def value_label(predicate: str, value: str | None) -> str:
    if predicate == "frequency" and value:
        return FREQUENCY_LABEL.get(value, value)
    return value or "—"


def _sides(claims: list[ClaimInfo]) -> str:
    return ", ".join(f"«{value_label(c.predicate, c.value)}» ({c.document_id})" for c in claims)


def analyse(
    items: list[EvidenceItem], *, negation_conflicts: bool = False
) -> tuple[list[ClaimInfo], list[ConflictItem], list[tuple[str, list[str]]]]:
    """Claims of the verified facts, the conflicts between them and the inferences (statement, premise ids).
    `negation_conflicts` (M14, T20): «P» against «not P» of approved sources is a real conflict too."""
    claims: list[ClaimInfo] = []
    groups: dict[tuple[str, str, str, str], list[tuple[ClaimInfo, str]]] = {}
    for item in items:
        if item.kind not in QUOTE_KINDS or not item.quote or not item.document_id:
            continue
        for claim in claims_of(item.quote):
            info = ClaimInfo(
                subject=claim.subject,
                predicate=claim.predicate,
                value=claim.value,
                negated=claim.negated,
                conditional=claim.conditional,
                evidence_id=item.id,
                document_id=item.document_id,
                candidates=list(claim.candidates),
                mentions=list(claim.mentions),
                time=claim.time,
                environment=claim.environment,
                quantified=claim.quantified,
            )
            claims.append(info)
            if claim.subject is None or claim.quantified:
                continue  # an unattributed value / a statement about a part: shown, never compared
            # M14.1 ER-04/05 (owner decision O-3): a conflict only within ONE context — the past, a plan and the test
            # environment never contradict the current production statement
            groups.setdefault((claim.subject.casefold(), claim.predicate, *claim.context), []).append(
                (info, item.status or "")
            )
    conflicts: list[ConflictItem] = []
    inferences: list[tuple[str, list[str]]] = []
    for (_subject, predicate, _time, _environment), group in groups.items():
        subject = group[0][0].subject or ""
        label = PREDICATE_LABEL.get(predicate, predicate)
        stated: dict[str, ClaimInfo] = {}  # value -> first plain approved claim
        for info, status in group:
            if not info.negated and not info.conditional and status == "approved":
                stated.setdefault(info.value or "", info)
        if len(stated) >= 2:
            ids = [c.evidence_id for c in stated.values()]
            conflicts.append(
                ConflictItem(
                    classification="real",
                    subject=subject,
                    predicate=predicate,
                    evidence_ids=ids,
                    explanation=f"{subject} — {label}: {_sides(list(stated.values()))}.",
                )
            )
            values = ", ".join(f"«{value_label(predicate, v)}»" for v in stated)
            inferences.append(
                (f"Значения «{label}» для {subject} в утверждённых документах расходятся: {values}.", ids)
            )
        if not stated:
            continue
        if negation_conflicts:
            denied: set[tuple[str, str]] = set()
            for other, status in group:
                value = other.value or ""
                if not (other.negated and not other.conditional and status == "approved" and value in stated):
                    continue
                if (value, other.document_id) in denied:
                    continue
                denied.add((value, other.document_id))
                side = stated[value]
                ids = [side.evidence_id, other.evidence_id]
                shown = value_label(predicate, value)
                conflicts.append(
                    ConflictItem(
                        classification="real",
                        subject=subject,
                        predicate=predicate,
                        evidence_ids=ids,
                        explanation=(
                            f"{subject} — {label}: «{shown}» утверждается ({side.document_id}) и отрицается "
                            f"({other.document_id}). Сервер не выбирает сторону: решают люди."
                        ),
                    )
                )
                inferences.append(
                    (
                        f"Для {subject} «{label}» = «{shown}» в утверждённых документах и утверждается, и отрицается.",
                        ids,
                    )
                )
        for other, status in group:
            if other.negated or (other.value or "") in stated:
                continue
            if other.conditional:
                why = "только при условии (гипотеза, не установленный факт)"
            elif status != "approved":
                why = f"источник в статусе «{status_label(status, lower=True)}» — не подтверждение"
            else:
                continue
            conflicts.append(
                ConflictItem(
                    classification="possible",
                    subject=subject,
                    predicate=predicate,
                    evidence_ids=[*(c.evidence_id for c in stated.values()), other.evidence_id],
                    explanation=(
                        f"{subject} — {label}: «{value_label(predicate, other.value)}» ({other.document_id}) — {why}; "
                        f"утверждено: {_sides(list(stated.values()))}."
                    ),
                )
            )
    return claims, conflicts, inferences


def salient_terms(question: str) -> list[str]:
    out: list[str] = []
    for match in _SALIENT_RE.finditer(_URL_RE.sub(" ", question)):
        term = match.group(0)
        if len(term) < 2 or term.casefold() in _SALIENT_STOP or term in out:
            continue
        out.append(term)
    return out[:MAX_SALIENT]


def _mentions(term: str, text: str) -> bool:
    return re.search(rf"(?i)(?<![\w-]){re.escape(term)}(?![\w-])", text) is not None


def about_subjects(doc: DocumentRecord | None, subjects: Sequence[str]) -> bool:
    """The document names one of the question's subjects (no subjects: every document is about the question)."""
    if doc is None:
        return False
    if not subjects:
        return True
    text = f"{doc.title}\n" + "\n".join(x.text for x in doc.sections)
    return any(_mentions(s, text) for s in subjects)


def uncovered(
    question: str,
    items: list[EvidenceItem],
    documents: list[DocumentRecord],
    snapshot: KnowledgeSnapshot,
    aspects: Sequence[str] = (),
    subjects: Sequence[str] = (),
) -> list[str]:
    """The named terms of the question that no verified quote and no line of the documents read states WITHOUT a
    negation — said out loud instead of being answered from a nearby sentence. A document ID is not checked here
    (research names it or says it is absent from the reader's catalogue). M14.1 ER-08: the asked aspects of the frame
    («срок хранения», «owner») — in either language — that nothing found names are said too."""
    from app.orchestration.frame import (
        asked_aspects,
        aspect_covered,
    )  # the frame module imports this one's users

    out: list[str] = []
    quotes = [i.quote for i in items if i.kind in QUOTE_KINDS and i.quote]
    lines = [
        line for doc in documents for section in doc.sections for line in section.text.split("\n") if line
    ]

    # an aspect is answered by a quote or a line of a document about the question's subject — a policy page on retention
    # in general does not answer «the retention of X»
    on_subject = [
        *(
            i.quote
            for i in items
            if i.kind in QUOTE_KINDS
            and i.quote
            and about_subjects(snapshot.get(i.document_id or ""), subjects)
        ),
        *(
            line
            for doc in documents
            if about_subjects(doc, subjects)
            for s in doc.sections
            for line in s.text.split("\n")
            if line
        ),
    ]
    for aspect in aspects:
        # the same rule as for a term below: a line that names the aspect only to deny it («не является утверждённым
        # SLA») does not answer it (M14.1 F-141-14)
        named = [t for t in on_subject if aspect_covered(aspect, (t,))]
        if any(NEGATION_RE.search(t) is None for t in named):
            continue
        whose = f" для {', '.join(subjects)}" if subjects else ""
        if named:
            out.append(
                f"Утверждений по аспекту «{aspect}»{whose} в найденных документах не найдено: о нём сказано только "
                "с отрицанием."
            )
        else:
            out.append(f"В найденных документах нет сведений по аспекту «{aspect}»{whose}.")
    for term in salient_terms(question):
        if snapshot.get(term) is not None:
            continue
        if aspects and asked_aspects(term):
            continue  # a cue of an aspect (retention, owner) is reported as that aspect above
        texts = [t for t in (*quotes, *lines) if _mentions(term, t)]
        if any(NEGATION_RE.search(t) is None for t in texts):
            continue
        if texts:
            out.append(
                f"Утверждений о «{term}» в найденных документах не найдено: о нём сказано только с отрицанием."
            )
        else:
            out.append(f"Сведений о «{term}» в найденных документах не найдено.")
    return out
