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
"""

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


class FrameDraft(BaseModel):
    """What a model may propose inside its plan (`"frame": {...}`). Bounded; nothing else."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    subjects: list[str] = Field(default_factory=list, max_length=MAX_SUBJECTS)
    documents: list[str] = Field(default_factory=list, max_length=MAX_FRAME_DOCUMENTS)
    relation: str | None = Field(default=None, max_length=40)
    direction: Literal["any", "from", "to", "between"] = "any"
    conditions: bool = False
    time: Literal["current", "historical", "any"] = "current"

    @field_validator("subjects")
    @classmethod
    def _short(cls, value: list[str]) -> list[str]:
        return [" ".join(v.split())[:80] for v in value if v and v.strip()]


class QuestionFrame(BaseModel):
    """The checked frame of one workflow (server data)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["model", "rules"] = "rules"
    subjects: list[str] = Field(default_factory=list)
    documents: list[str] = Field(default_factory=list)  # the explicit scope: visible document ids only
    relation: str | None = None
    direction: Literal["any", "from", "to", "between"] = "any"
    conditions: bool = False
    time: Literal["current", "historical", "any"] = "current"
    exclusive: bool = (
        False  # the reader bounded the answer to `documents` («только по X»): read from the question
    )

    def with_question(self, question: str) -> QuestionFrame:
        """The exclusivity cue is read from the question by the server, whoever proposed the frame."""
        return self.model_copy(
            update={"exclusive": self.exclusive or exclusive_scope(question, self.documents)}
        )

    def describe(self) -> dict[str, object]:
        """For the redacted trace: codes and counts, no question text."""
        return {
            "source": self.source,
            "subjects": len(self.subjects),
            "documents": len(self.documents),
            "relation": self.relation,
            "direction": self.direction,
            "conditions": self.conditions,
            "time": self.time,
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
    return QuestionFrame(
        source="model",
        subjects=draft.subjects,
        documents=_visible([*chosen, *draft.documents], snapshot),
        relation=relation,
        direction=draft.direction,
        conditions=draft.conditions,
        time=draft.time,
    )


def rule_frame(question: str, snapshot: KnowledgeSnapshot, chosen: Iterable[str] = ()) -> QuestionFrame:
    """The deterministic frame when no model frame is available: document ids the question names (and the reader
    chose) bound the scope; the predicate is «frequency» when the question asks it; a condition / history cue is read
    from the question. Subjects are the named identifiers that are not documents."""
    named = list(dict.fromkeys(DOC_ID_RE.findall(question)))
    documents = _visible([*chosen, *named], snapshot)
    subjects = [n for n in named if snapshot.get(n) is None][:MAX_SUBJECTS]
    stems = {stem(t) for t in tokenize(question)}
    return QuestionFrame(
        source="rules",
        subjects=subjects,
        documents=documents,
        relation="frequency" if stems & FREQUENCY_CUES else None,
        conditions=_CONDITION_QUESTION_RE.search(question) is not None,
        time="historical" if _HISTORY_QUESTION_RE.search(question) else "current",
        exclusive=exclusive_scope(question, documents),
    )
