"""M9 entity ontology (docs/ENTITY_GRAPH.md): typed domain entities and typed relations between them.

Entities and their relations are DECLARED by people in a document's frontmatter (`entities:`, `entity_relations:`) and
reach the entity graph only from the reader's approved snapshot. The vocabulary is controlled: an unknown kind or
predicate, or a predicate between kinds outside its domain/range, is a validation error, never a guess.
"""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

ONTOLOGY_VERSION = "skh-entities/1"
ENTITY_KEY_RE = re.compile(r"^[A-Z0-9][A-Z0-9_.-]{1,63}$")
MAX_ENTITIES = 50
MAX_ENTITY_RELATIONS = 100
MAX_ENTITY_ALIASES = 10
MAX_NAME_CHARS = 200
MAX_ALIAS_CHARS = 100
MAX_DESCRIPTION_CHARS = 500
MAX_QUOTE_CHARS = 500
MAX_REF_CHARS = 200
MIN_QUOTE_WORDS = 2


class EntityKind(StrEnum):
    system = "system"
    integration = "integration"
    dataset = "dataset"
    business_entity = "business_entity"
    attribute = "attribute"
    constraint = "constraint"


class EntityPredicate(StrEnum):
    exposes = "exposes"
    reads_from = "reads_from"
    writes_to = "writes_to"
    represents = "represents"
    has_attribute = "has_attribute"
    applies_to = "applies_to"


_K = EntityKind
DOMAIN_RANGE: dict[EntityPredicate, tuple[frozenset[EntityKind], frozenset[EntityKind]]] = {
    EntityPredicate.exposes: (frozenset({_K.system}), frozenset({_K.integration})),
    EntityPredicate.reads_from: (frozenset({_K.integration}), frozenset({_K.dataset, _K.system})),
    EntityPredicate.writes_to: (frozenset({_K.integration}), frozenset({_K.dataset, _K.system})),
    EntityPredicate.represents: (frozenset({_K.dataset}), frozenset({_K.business_entity})),
    EntityPredicate.has_attribute: (frozenset({_K.dataset, _K.business_entity}), frozenset({_K.attribute})),
    EntityPredicate.applies_to: (
        frozenset({_K.constraint}),
        frozenset({_K.attribute, _K.dataset, _K.integration, _K.business_entity}),
    ),
}

KIND_LABELS: dict[str, str] = {
    "system": "Система",
    "integration": "Интеграция",
    "dataset": "Датасет",
    "business_entity": "Бизнес-сущность",
    "attribute": "Атрибут",
    "constraint": "Ограничение / правило",
}
PREDICATE_LABELS: dict[str, str] = {
    "exposes": "предоставляет",
    "reads_from": "читает из",
    "writes_to": "записывает в",
    "represents": "представляет",
    "has_attribute": "содержит атрибут",
    "applies_to": "применяется к",
    "describes": "описывает",
}


def predicate_allows(predicate: EntityPredicate, subject: EntityKind, obj: EntityKind) -> bool:
    domain, range_ = DOMAIN_RANGE[predicate]
    return subject in domain and obj in range_


def entity_id(kind: EntityKind | str, key: str) -> str:
    """Stable, namespaced id: the kind and the author-chosen key (renaming the entity keeps the id)."""
    return f"ent:{EntityKind(kind).value}:{key}"


def normalize_label(text: str) -> str:
    """The form names and aliases are compared in: case-folded, «ё» → «е», markup quotes dropped, spaces collapsed."""
    cleaned = re.sub(r"[`«»\"'“”„]", "", text).casefold().replace("ё", "е")
    return " ".join(cleaned.split())


_WORD_RE = re.compile(r"\w+", re.UNICODE)


def locate_quote(quote: str, body: str) -> tuple[int, int] | None:
    """Exact span of `quote` in `body`: the same words in the same order, ignoring case, «ё»/«е», markup and
    punctuation between them. A quote of fewer than two words is not evidence of a relation."""
    words = _WORD_RE.findall(quote)
    if len(words) < MIN_QUOTE_WORDS:
        return None
    parts = [re.escape(w).replace("е", "[её]").replace("Е", "[ЕЁ]") for w in words]
    pattern = r"(?<!\w)" + r"\W{0,12}".join(parts) + r"(?!\w)"
    match = re.search(pattern, body, flags=re.IGNORECASE | re.UNICODE)
    return (match.start(), match.end()) if match else None


# Quotation marks a span may cut: (opening, closing) pairs and marks that open and close alike. «'» is left out — it is
# an apostrophe far more often than a quotation mark.
_PAIRED_MARKS = (("«", "»"), ("“", "”"), ("„", "“"), ("‘", "’"))
_SYMMETRIC_MARKS = ('"', "`")


def whole_quote_span(body: str, span: tuple[int, int]) -> tuple[int, int]:
    """`span` (as `locate_quote` finds it: from the first to the last WORD) widened over the quotation marks right
    next to it that it leaves unbalanced, so an evidence excerpt is shown whole: «в «Реестр Q»», not «в «Реестр Q»
    (DEF-51). Balanced marks around the whole quote are not added. `locate_quote` itself is unchanged (M10 keeps the
    offsets and hashes of its candidates)."""
    start, end = span
    while True:
        text = body[start:end]
        after = body[end] if end < len(body) else ""
        before = body[start - 1] if start > 0 else ""
        if after and (
            any(after == c and text.count(o) > text.count(c) for o, c in _PAIRED_MARKS)
            or (after in _SYMMETRIC_MARKS and text.count(after) % 2 == 1)
        ):
            end += 1
        elif before and (
            any(before == o and text.count(c) > text.count(o) for o, c in _PAIRED_MARKS)
            or (before in _SYMMETRIC_MARKS and text.count(before) % 2 == 1)
        ):
            start -= 1
        else:
            return start, end


class EntityDeclaration(BaseModel):
    """One `entities:` item of a document."""

    model_config = ConfigDict(frozen=True)

    key: str
    kind: EntityKind
    name: str
    aliases: tuple[str, ...] = ()
    scope: str | None = None  # the key of the system / dataset an alias is scoped to (disambiguation)
    description: str | None = None
    index: int = 0  # position in `entities` (provenance: `entities[index]`)


class EntityRelationDeclaration(BaseModel):
    """One `entity_relations:` item: subject and object are entity keys (or an alias / name of a declared entity)."""

    model_config = ConfigDict(frozen=True)

    subject: str
    predicate: EntityPredicate
    object: str
    quote: str | None = None  # an exact excerpt of the body supporting the relation (verified on parse)
    index: int = 0  # position in `entity_relations` (provenance: `entity_relations[index]`)
