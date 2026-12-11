"""Question frame (M14, ADR-M14-01 §2.8, BL-Q1): what the question is about, as typed data, instead of a growing list of
words in `focus.py`.

The frame says which subjects the question names, which documents bound the answer (an explicit «из документа X», the
documents the reader chose), which predicate it asks about, which way along a relation it looks, whether it asks about
conditions and which time it means. The model MAY propose it in the plan it already writes (one call, the existing
`plan_workflow`; no extra call for a skill that plans anyway) — the server then checks it against the schema and the
reader's snapshot: a document the reader does not see is dropped silently (never an error that would confirm it
exists), an unknown predicate becomes None. Without a model plan the frame comes from a few deterministic rules that
only READ the question (named document ids, the asked predicate, a condition cue); they never decide what is true.

The frame only NARROWS what an answer shows (focus) — it never adds evidence, never changes a quote, never resolves a
conflict and never widens the reader's scope.

M14.1 (order §10.1–10.2; ER-01, ER-03, ER-04, ER-08). The frame separates what the reader EXPLICITLY bounded from what
the server only infers:
- `documents` — the explicit scope of the quotes: the reader's choice («@»), a document the question binds with a scope
  word («из X», «в документе X», «согласно X», «only X») or that the model's frame names as a scope;
- `focus` — documents the question names without bounding the answer («Куда пишет поток X?»): searched first, never a
  filter;
- `excluded` — documents the question EXCLUDES («кроме X», «не используя X», «за исключением X», «except / ignoring /
  other than / without X»): never used — not quoted, not a link, not a flow, not a conflict side, not a profile input.
  The server reads the exclusion cue itself, whoever proposed the frame: an excluded document never becomes the scope;
- `direction` (from / to), `time` (current / historical / planned), `environment` (production / test) and `aspects`
  (what the answer must cover: «срок хранения», «владелец» …) steer the retrieval and the claims' context;
- `goal` — the kind of question (fact, list, relation, path, compare, explain, documents, evidence): the graph specialist
  chooses its operations by it (entity_documents, evidence_lookup; `path` — a chain of several steps: a walk along the
  data direction and the typed path search, M14.1 F-141-03).
The model never changes access: every document of the frame is checked against the reader's snapshot."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.graph_semantics import DOCUMENT_RELATIONS, ENTITY_PREDICATES
from app.domain.text import stem, tokenize
from app.orchestration.specialists.research import DOC_ID_RE, FREQUENCY_CUES

MAX_SUBJECTS = 4
MAX_FRAME_DOCUMENTS = 8
MAX_ASPECTS = 4
# the predicates a frame may name: the typed claim the server reads (frequency) and the graph predicates of both graphs
FRAME_PREDICATES = frozenset({"frequency", *ENTITY_PREDICATES, *DOCUMENT_RELATIONS})
# a question ABOUT conditions («при каком условии», «если …», «в каком случае»); not «ли» / «может» — those make any
# Russian question conditional
_CONDITION_QUESTION_RE = re.compile(
    r"(?i)(?<![\w-])(если|при\s+как\w+\s+услови\w*|при\s+услови\w*|в\s+как\w+\s+случа\w*|в\s+случае|услови\w+|"
    r"if|when|unless|condition\w*)(?![\w-])"
)
_HISTORY_QUESTION_RE = re.compile(
    r"(?i)(?<![\w-])(раньше|ранее|прежн\w+|истори\w+|устаревш\w+|до\s+замены|previously|formerly|history|historical|"
    r"deprecated)(?![\w-])"
)


# An exclusive scope (links declared elsewhere leave too) binds the cue TO a document of the frame: «только по X»,
# «исключительно из документа X», «using only X», «based only on X» — at most three binding words between them.
# «только» alone is not a cue: «какие интеграции только читают данные из X?» asks something else (review P2-9).
_EXCLUSIVE_CUE = r"(?:только|исключительно|лишь|only|solely|exclusively)"
_EXCLUSIVE_BINDING = r"(?:(?:по|из|в|во|на\s+основании|согласно|from|in|on|by|per|according\s+to|the|документ\w*|document)\s+){0,3}"


def exclusive_scope(question: str, documents: Iterable[str]) -> bool:
    for doc in documents:
        bound = rf"(?i)(?<![\w-]){_EXCLUSIVE_CUE}\s+{_EXCLUSIVE_BINDING}{re.escape(doc)}(?![\w-])"
        if re.search(bound, question):
            return True
    return False


# M14.1 ER-01: a cue that EXCLUDES the documents right after it (a list joined by «,», «и», «and», «or»). «без» alone is
# too wide («без ошибок»), so only «без учёта / без использования» count.
_EXCLUSION_CUE = re.compile(
    r"(?i)(?<![\w-])(?:кроме|помимо|за\s+исключением|исключая|не\s+используя|не\s+учитывая|не\s+опираясь\s+на|"
    r"без\s+уч[её]та|без\s+использования|игнорируя|except(?:\s+for)?|excluding|ignoring|other\s+than|besides|"
    r"apart\s+from|without(?:\s+using)?|not\s+using|leaving\s+out|leave\s+out)(?![\w-])"
)
# a word that binds a scope to the document right after it: «из X», «в документе X», «согласно X», «from X»
_SCOPE_CUE = re.compile(
    r"(?i)(?<![\w-])(?:из|в|во|по|согласно|на\s+основании|from|in|according\s+to|per|based\s+on)(?![\w-])"
)
_BINDING_WORDS = frozenset(
    {
        "документ",
        "документа",
        "документе",
        "документов",
        "документам",
        "документах",
        "документы",
        "документу",
        "источника",
        "источник",
        "источников",
        "the",
        "document",
        "documents",
        "doc",
        "docs",
        "source",
        "sources",
    }
)
_LIST_WORDS = frozenset({",", "и", "или", "and", "or", "&"})
_TOKEN = re.compile(r"[\w-]+|,|&")


_WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")


def _describes(token: str) -> bool:
    """A plain word (letters, maybe hyphenated) that is not a scope word: «расписание», «regulation», «test-environment»."""
    return _WORD.fullmatch(token) is not None and _SCOPE_CUE.fullmatch(token) is None


def _bound_after(
    question: str, cue: re.Pattern[str], ids: Iterable[str], *, descriptive: bool = False
) -> list[str]:
    """The named ids a cue binds: right after it, past at most three binding words, then a list of ids. `descriptive`
    also lets a plain word that describes the document stand there («не опираясь на расписание X», «excluding the
    test-environment guide X») — never a scope word, a number or punctuation."""
    wanted = set(ids)
    found: list[str] = []
    for match in cue.finditer(question):
        tokens = _TOKEN.findall(question[match.end() : match.end() + 200])
        binding = 0
        took = False
        for token in tokens:
            if token in wanted:
                found.append(token)
                took = True
                continue
            low = token.casefold()
            if took and low in _LIST_WORDS:
                continue
            if not took and binding < 3 and (low in _BINDING_WORDS or (descriptive and _describes(token))):
                binding += 1
                continue
            break
    return list(dict.fromkeys(found))


def excluded_documents(question: str, ids: Iterable[str]) -> list[str]:
    """The ids the question excludes («кроме X», «не используя X и Y», «except X»): read by the server itself."""
    return _bound_after(question, _EXCLUSION_CUE, ids, descriptive=True)


def question_excluded(question: str, snapshot: KnowledgeSnapshot) -> frozenset[str]:
    """The visible documents the question itself excludes — before any frame exists (the plan call, the profiles
    given to it): an excluded source reaches the model in no form (ER-01)."""
    named = list(dict.fromkeys(DOC_ID_RE.findall(question)))
    return frozenset(_visible(excluded_documents(question, named), snapshot))


# --- direction, time, environment and aspects of the question (rules; the model's frame says the same in its own way) --
_TO_CUE = re.compile(
    r"(?i)(?<![\w-])(?:откуда|кто\s+(?:\w+\s+){0,2}?(?:переда[её]т|отправляет|пишет|записывает|загружает|поставляет|"
    r"присылает|выгружает)|из\s+как\w+\s+(?:систем|источник)\w*|источник\w*\s+данных\s+для|"
    r"who\s+(?:sends|writes|feeds|loads)|where\s+does\s+\S+(?:\s+\S+){0,3}\s+come\s+from|upstream|sources?\s+of|"
    r"feeds?\s+into|"
    # references INTO a document (M14.1 T07): «кто ссылается на X», «обратные ссылки», «which documents link to X»
    r"ссыла\w*\s+на|сослал\w*\s+на|обратн\w*\s+ссылк\w*|backlinks?|"
    r"(?:which|what)\s+(?:documents?|pages?)\s+(?:link|refer)\w*\s+to)(?![\w-])"
)
_FROM_CUE = re.compile(
    r"(?i)(?<![\w-])(?:куда|кому|потребител\w*|получател\w*|при[её]мник\w*|downstream|consumers?\s+of|targets?\s+of|"
    r"where\s+does\s+\S+(?:\s+\S+){0,3}\s+(?:send|write|go)|"
    # a document's OWN references (M14.1 T07): «на что / на какие документы ссылается X», «what does X refer to»
    r"на\s+(?:что|какие|как\w+)(?:\s+\w+){0,2}\s+ссыла\w*|what\s+does\s+\S+(?:\s+\S+){0,3}\s+(?:link|refer)\s+to)"
    r"(?![\w-])"
)
_PLANNED_QUESTION_RE = re.compile(
    r"(?i)(?<![\w-])(будет|будут|планиру\w*|запланирован\w*|после\s+миграции|в\s+будущем|will|planned|future)(?![\w-])"
)
_PRODUCTION_RE = re.compile(
    r"(?i)(?<![\w-])(рабоч\w*\s+контур\w*|промышленн\w*|продуктив\w*|в\s+проде|production|prod)(?![\w-])"
)
_TEST_RE = re.compile(
    r"(?i)(?<![\w-])(тестов\w*\s+(?:сред\w*|контур\w*|стенд\w*|окружени\w*)|test\s+(?:environment|env|stand)|staging|"
    r"sandbox|песочниц\w*)(?![\w-])"
)
# What an answer must cover, in both languages (ER-08): an aspect is asked when the question names one of its cues, and
# covered when a verified quote names one. Stems of `app.domain.text.stem`; the labels are what the answer says.
FREQUENCY_ASPECT = "частота обновления"
ASPECTS: dict[str, tuple[str, ...]] = {
    "срок хранения": (
        "срок хранения",
        "хранится",
        "хранит",
        "хранение",
        "хранения",
        "retention",
        "retain",
        "retained",
        "stored for",
        "kept for",
    ),
    "владелец": ("владелец", "владельца", "владельцем", "ответственный", "owner", "owned", "ownership"),
    "формат": ("формат", "формате", "format", "json", "csv", "xml", "parquet", "avro"),
    "атрибуты": (
        "атрибут",
        "атрибуты",
        "поле",
        "поля",
        "колонка",
        "колонки",
        "attribute",
        "attributes",
        "field",
        "fields",
        "column",
        "columns",
    ),
    "ограничения": (
        "ограничение",
        "ограничения",
        "лимит",
        "constraint",
        "constraints",
        "limit",
        "limits",
        "restriction",
    ),
    "SLA": ("sla", "доступность", "availability", "rpo", "rto"),
    "назначение": ("назначение", "предназначен", "зачем", "purpose", "intended"),
    "повторная попытка": ("повтор", "повторная", "повторной", "retry", "retries"),
    "объём": ("объём", "объем", "размер", "volume", "size"),
    # a stated frequency value answers it too (the claims of `claims.py`): «ежедневно», «каждый час»
    FREQUENCY_ASPECT: (
        "как часто",
        "частота",
        "периодичность",
        "расписание",
        "ежедневно",
        "еженедельно",
        "ежечасно",
        "ежемесячно",
        "каждый час",
        "каждый день",
        "how often",
        "frequency",
        "schedule",
        "daily",
        "weekly",
        "hourly",
        "monthly",
    ),
}


def _stems(text: str) -> set[str]:
    return {stem(t) for t in tokenize(text)}


_ASPECT_STEMS: dict[str, tuple[frozenset[str], ...]] = {
    label: tuple(frozenset(_stems(cue)) for cue in cues) for label, cues in ASPECTS.items()
}


def asked_aspects(question: str) -> list[str]:
    """The aspects of the lexicon the question asks about (a cue's every stem is in the question)."""
    stems = _stems(question)
    return [label for label, cues in _ASPECT_STEMS.items() if any(cue and cue <= stems for cue in cues)][
        :MAX_ASPECTS
    ]


def canonical_aspects(aspects: Iterable[str]) -> list[str]:
    """A model's free-text aspect that names a lexicon aspect («update frequency», «период хранения») becomes it:
    the server compares aspects by the lexicon, whoever named them."""
    out: list[str] = []
    for aspect in aspects:
        for label in asked_aspects(aspect) or [aspect]:
            if label not in out:
                out.append(label)
    return out[:MAX_ASPECTS]


def aspect_covered(aspect: str, texts: Iterable[str]) -> bool:
    """A text names the aspect: one of its lexicon cues, or — for a model's free-text aspect — every content stem of it."""
    cues = _ASPECT_STEMS.get(aspect) or (frozenset(_stems(aspect)),)
    for text in texts:
        stems = _stems(text)
        if any(cue and cue <= stems for cue in cues):
            return True
    return False


def question_direction(question: str) -> Literal["any", "from", "to"]:
    to, from_ = _TO_CUE.search(question) is not None, _FROM_CUE.search(question) is not None
    return "to" if to and not from_ else "from" if from_ and not to else "any"


def question_environment(question: str) -> Literal["any", "production", "test"]:
    prod, test = _PRODUCTION_RE.search(question) is not None, _TEST_RE.search(question) is not None
    return "production" if prod and not test else "test" if test and not prod else "any"


# documents: which documents describe / declare something; evidence: what a statement or a link stands on (ER-09)
Goal = Literal["fact", "list", "relation", "path", "compare", "explain", "documents", "evidence", "other"]

_GOAL_RULES: tuple[tuple[Goal, re.Pattern[str]], ...] = (
    (
        "evidence",
        re.compile(
            r"(?i)(?<![\w-])(?:на\s+ч[её]м\s+основан\w*|чем\s+подтвержда\w*|откуда\s+(?:это\s+)?известно|"
            r"как\w*\s+основани\w*|где\s+(?:это\s+)?объявлен\w*|какое\s+подтверждени\w*|what\s+supports|"
            r"evidence\s+(?:for|of)|where\s+is\s+\S+(?:\s+\S+){0,3}\s+declared|basis\s+(?:for|of))(?![\w-])"
        ),
    ),
    (
        "documents",
        re.compile(
            r"(?i)(?<![\w-])(?:в\s+каких\s+документах|как\w*\s+документ\w*\s+(?:описыва\w*|объявля\w*|упомина\w*)|"
            r"где\s+(?:описан\w*|документирован\w*)|which\s+documents|where\s+is\s+\S+(?:\s+\S+){0,3}\s+"
            r"(?:described|documented))(?![\w-])"
        ),
    ),
    (
        # M14.1 F-141-03: a chain of several steps («через какие системы … попадают», «проследи происхождение … до»);
        # the fallback for a provider that does not plan — a planning model names the goal by meaning
        "path",
        re.compile(
            r"(?i)(?<![\w-])(?:прослед\w*|цепочк\w*|через\s+как\w+\s+(?:систем|поток|документ|звен|узл|этап)\w*|"
            r"(?:попада|доход|доходя|переход|проход)\w*\s+(?:в|во|до|из|через)|маршрут\w*|lineage|trace\w*|"
            r"how\s+does\s+\S+(?:\s+\S+){0,3}\s+(?:get|reach|flow)\w*)(?![\w-])"
        ),
    ),
    (
        "compare",
        re.compile(
            r"(?i)(?<![\w-])(?:сравни\w*|чем\s+отлича\w*|расхожд\w*|compare|difference|differ)(?![\w-])"
        ),
    ),
    ("explain", re.compile(r"(?i)(?<![\w-])(?:объясни\w*|почему|зачем|explain|why)(?![\w-])")),
    ("list", re.compile(r"(?i)(?<![\w-])(?:перечисли\w*|список|list|enumerate)(?![\w-])")),
)


def question_goal(question: str) -> Goal:
    """The kind of question by its own cue words (the model's frame may name it instead); «other» when none."""
    for goal, cue in _GOAL_RULES:
        if cue.search(question):
            return goal
    return "other"


Time = Literal["current", "historical", "planned", "any"]
Environment = Literal["any", "production", "test"]


class FrameDraft(BaseModel):
    """What a model may propose inside its plan (`"frame": {...}`). Bounded; nothing else."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    subjects: list[str] = Field(default_factory=list, max_length=MAX_SUBJECTS)
    documents: list[str] = Field(default_factory=list, max_length=MAX_FRAME_DOCUMENTS)
    excluded: list[str] = Field(default_factory=list, max_length=MAX_FRAME_DOCUMENTS)
    relation: str | None = Field(default=None, max_length=40)
    direction: Literal["any", "from", "to", "between"] = "any"
    conditions: bool = False
    time: Time = "current"
    environment: Environment = "any"
    aspects: list[str] = Field(default_factory=list, max_length=MAX_ASPECTS)
    goal: Goal = "other"

    @field_validator("subjects", "aspects")
    @classmethod
    def _short(cls, value: list[str]) -> list[str]:
        return [" ".join(v.split())[:80] for v in value if v and v.strip()]


class QuestionFrame(BaseModel):
    """The checked frame of one workflow (server data)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["model", "rules"] = "rules"
    subjects: list[str] = Field(default_factory=list)
    documents: list[str] = Field(default_factory=list)  # the explicit scope: visible document ids only
    focus: list[str] = Field(default_factory=list)  # named, searched first, never a filter (M14.1 ER-01)
    excluded: list[str] = Field(default_factory=list)  # never used, in no form (M14.1 ER-01, order §10.1)
    relation: str | None = None
    direction: Literal["any", "from", "to", "between"] = "any"
    conditions: bool = False
    time: Time = "current"
    environment: Environment = "any"
    aspects: list[str] = Field(default_factory=list)
    goal: Goal = "other"
    exclusive: bool = (
        False  # the reader bounded the answer to `documents` («только по X»): read from the question
    )

    def with_question(self, question: str, snapshot: KnowledgeSnapshot | None = None) -> QuestionFrame:
        """The cues the server reads from the question itself, whoever proposed the frame: exclusivity, and the
        documents the question EXCLUDES — an excluded document is never the scope or the focus (ER-01)."""
        named = list(dict.fromkeys(DOC_ID_RE.findall(question)))
        ids = [*named, *self.documents, *self.focus, *self.excluded]
        cued = excluded_documents(question, ids)
        excluded = (
            _visible([*self.excluded, *cued], snapshot)
            if snapshot is not None
            else [*dict.fromkeys([*self.excluded, *cued])]
        )
        documents = [d for d in self.documents if d not in excluded]
        return self.model_copy(
            update={
                "excluded": excluded,
                "documents": documents,
                "focus": [d for d in self.focus if d not in excluded and d not in documents],
                "exclusive": self.exclusive or exclusive_scope(question, documents),
                # the question's own cue names the goal when the model named none
                "goal": self.goal if self.goal != "other" else question_goal(question),
            }
        )

    def describe(self) -> dict[str, object]:
        """For the redacted trace: codes and counts, no question text."""
        return {
            "source": self.source,
            "subjects": len(self.subjects),
            "documents": len(self.documents),
            "focus": len(self.focus),
            "excluded": len(self.excluded),
            "relation": self.relation,
            "direction": self.direction,
            "conditions": self.conditions,
            "time": self.time,
            "environment": self.environment,
            "aspects": len(self.aspects),
            "goal": self.goal,
            "exclusive": self.exclusive,
        }


def _visible(ids: Iterable[str], snapshot: KnowledgeSnapshot) -> list[str]:
    out: list[str] = []
    for item in ids:
        doc = snapshot.get(item.strip())
        if doc is not None and doc.id not in out:
            out.append(doc.id)
    return out[:MAX_FRAME_DOCUMENTS]


def checked_frame(
    raw: object, snapshot: KnowledgeSnapshot, chosen: Iterable[str] = ()
) -> QuestionFrame | None:
    """A model's frame, checked: None when it is not a valid frame (the rules then decide). Documents the reader does
    not see are dropped silently; the reader's own choice («@») always bounds the scope."""
    if raw is None:
        return None
    try:
        draft = raw if isinstance(raw, FrameDraft) else FrameDraft.model_validate(raw)
    except ValidationError:
        return None
    relation = draft.relation if draft.relation in FRAME_PREDICATES else None
    excluded = _visible(draft.excluded, snapshot)
    return QuestionFrame(
        source="model",
        subjects=draft.subjects,
        documents=[d for d in _visible([*chosen, *draft.documents], snapshot) if d not in excluded],
        excluded=excluded,
        relation=relation,
        direction=draft.direction,
        conditions=draft.conditions,
        time=draft.time,
        environment=draft.environment,
        aspects=canonical_aspects(draft.aspects),
        goal=draft.goal,
    )


def rule_frame(question: str, snapshot: KnowledgeSnapshot, chosen: Iterable[str] = ()) -> QuestionFrame:
    """The deterministic frame when no model frame is available. The reader's choice and the documents the question
    binds with a scope word («из X», «согласно X», «only X») bound the quotes; other named documents are a focus; the
    documents an exclusion cue binds are excluded (ER-01). The predicate is «frequency» when the question asks it;
    condition, history / plan, environment, direction and aspect cues are read from the question. Subjects are the
    named identifiers that are not documents."""
    named = list(dict.fromkeys(DOC_ID_RE.findall(question)))
    excluded = _visible(excluded_documents(question, named), snapshot)
    bound = [d for d in _bound_after(question, _SCOPE_CUE, named) if d not in excluded]
    only = [d for d in named if d not in excluded and exclusive_scope(question, [d])]
    documents = [d for d in _visible([*chosen, *bound, *only], snapshot) if d not in excluded]
    focus = [d for d in _visible(named, snapshot) if d not in excluded and d not in documents]
    subjects = [n for n in named if snapshot.get(n) is None][:MAX_SUBJECTS]
    stems = {stem(t) for t in tokenize(question)}
    time: Time = (
        "historical"
        if _HISTORY_QUESTION_RE.search(question)
        else "planned"
        if _PLANNED_QUESTION_RE.search(question)
        else "current"
    )
    return QuestionFrame(
        source="rules",
        subjects=subjects,
        documents=documents,
        focus=focus,
        excluded=excluded,
        relation="frequency" if stems & FREQUENCY_CUES else None,
        direction=question_direction(question),
        conditions=_CONDITION_QUESTION_RE.search(question) is not None,
        time=time,
        environment=question_environment(question),
        aspects=asked_aspects(question),
        goal=question_goal(question),
        exclusive=exclusive_scope(question, documents),
    )
