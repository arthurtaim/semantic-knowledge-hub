"""What a stored graph arrow MEANS — the one table of direction semantics (ADR-M14-01 §2.5).

Both graphs store an arrow from the declaring side: a document relation goes FROM the declaring document TO its target
(`RelationType`), an entity relation goes FROM its subject TO its object (`EntityPredicate`). The arrow is where the
declaration lives, not always where data or a dependency goes: «I reads_from S» is stored I → S while data moves S → I.
Every M14 graph answer therefore carries three directions, never one:

* `declared` — the stored arrow (subject → object, declaring document → target);
* `traversal` — how a walk passed the edge (`out` along the arrow, `in` against it);
* `flow` — the direction of DATA the predicate denotes (`data_flow` kind only), or none;
* `dependency` — the direction of a functional dependency (`depends_on`: the dependent → what it depends on), or none.

Four meanings never merge (M14.1 GR-04, order §9.1): a data flow (consumes / produces / derived_from, reads_from /
writes_to), a functional dependency (depends_on — NOT a data flow: «A depends on B» says nothing about where data goes),
a structural relation (has_attribute, describes, constrains …) and navigational connectivity (a `references` link —
WikiLink, `related_ids`). A path over mixed or structural edges means «connected», never «flows» or «depends».

Nothing here is inferred: a path is a chain of declared edges, a derived flow S→I→T is a labelled conclusion from two
edges (both shown), and no predicate is treated as transitive into a new edge. M10 uses the same table for its
«opposite direction» conflict (`FLOW_OPPOSITE`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

DirectionKind = Literal["data_flow", "dependency", "structural", "reference", "supersession"]
Flow = Literal["forward", "reverse", "none"]
PathMeaning = Literal["data_flow", "dependency", "connected"]


@dataclass(frozen=True)
class PredicateSemantics:
    kind: DirectionKind
    flow: Flow  # forward: along the stored arrow; reverse: against it; none: no data / dependency direction
    # (`kind` tells which of the two the direction is: only a `data_flow` predicate moves data)
    label: str  # Russian label for the UI and the answer text


ENTITY_PREDICATES: dict[str, PredicateSemantics] = {
    "reads_from": PredicateSemantics("data_flow", "reverse", "читает из"),
    "writes_to": PredicateSemantics("data_flow", "forward", "записывает в"),
    "exposes": PredicateSemantics("structural", "none", "предоставляет"),
    "represents": PredicateSemantics("structural", "none", "представляет"),
    "has_attribute": PredicateSemantics("structural", "none", "содержит атрибут"),
    "applies_to": PredicateSemantics("structural", "none", "применяется к"),
}

DOCUMENT_RELATIONS: dict[str, PredicateSemantics] = {
    "references": PredicateSemantics("reference", "none", "ссылается на"),
    "depends_on": PredicateSemantics("dependency", "forward", "зависит от"),
    "consumes": PredicateSemantics("data_flow", "reverse", "потребляет"),
    "produces": PredicateSemantics("data_flow", "forward", "производит"),
    "derived_from": PredicateSemantics("data_flow", "reverse", "получен из"),
    "maps_to": PredicateSemantics("structural", "none", "сопоставлен с"),
    "describes": PredicateSemantics("structural", "none", "описывает"),
    "constrains": PredicateSemantics("structural", "none", "ограничивает"),
    "supersedes": PredicateSemantics("supersession", "none", "заменяет"),
    "uses_template": PredicateSemantics("structural", "none", "использует шаблон"),
}

UNKNOWN = PredicateSemantics("structural", "none", "связан с")

# Two entity predicates that state the same data flow the other way round on the same pair (M10 conflicts, DEF-30).
FLOW_OPPOSITE: dict[str, str] = {
    a: b
    for a, sa in ENTITY_PREDICATES.items()
    for b, sb in ENTITY_PREDICATES.items()
    if a != b and sa.kind == sb.kind == "data_flow" and sa.flow != sb.flow
}


def semantics(graph: Literal["document", "entity"], predicate: str) -> PredicateSemantics:
    table = ENTITY_PREDICATES if graph == "entity" else DOCUMENT_RELATIONS
    return table.get(predicate, UNKNOWN)


def _ends(sem: PredicateSemantics, source: str, target: str) -> tuple[str, str] | None:
    if sem.flow == "forward":
        return source, target
    if sem.flow == "reverse":
        return target, source
    return None


def flow_ends(
    graph: Literal["document", "entity"], predicate: str, source: str, target: str
) -> tuple[str, str] | None:
    """(from, to) of the DATA the edge moves, or None when the predicate moves no data (a dependency, a structural
    relation, a reference — M14.1 GR-04)."""
    sem = semantics(graph, predicate)
    return _ends(sem, source, target) if sem.kind == "data_flow" else None


def dependency_ends(
    graph: Literal["document", "entity"], predicate: str, source: str, target: str
) -> tuple[str, str] | None:
    """(dependent, what it depends on) of a dependency edge (`depends_on`), or None for any other predicate."""
    sem = semantics(graph, predicate)
    return _ends(sem, source, target) if sem.kind == "dependency" else None
