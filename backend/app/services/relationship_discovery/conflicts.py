"""What may contradict one entity relation — the ONE rule set of «Связи на проверке» (M10, service.py) and of the bulk
import (M8, onboarding/relations.py), so a contested relation needs the same reason on both paths (DEF-16, DEF-30).

The caller gives what its reader's sources state and deny — never a document the reader cannot see (DEF-48): M10 its
stored candidates, current denials and verified graph; M8 the staged files of the batch, the reader's approved
documents and their verified graph. A relation `S —p→ O` is contested by:

* `negation` — a source denies the same relation (the same triple as the reader sees it): accept needs a reason;
* `opposite_direction` — another source states the flow the other way round on the same pair («X reads from Y»
  against «X writes to Y»): accept needs a reason;
* `competing_constraint` — another source applies a different constraint to the same target. The system cannot know
  whether the two exclude each other, so it is a warning: accept needs no reason.

Statements of the relation's own source are not opposite or competing: a text naming both directions means both.
Nothing is resolved automatically; every conflict names its source.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.domain.entities import PREDICATE_LABELS, entity_id
from app.domain.graph_semantics import FLOW_OPPOSITE

# Data flows with a direction: «X reads from Y» is Y → X, «X writes to Y» is X → Y (DEF-30). One table with the M14
# graph answers (domain/graph_semantics.py, ADR-M14-01 §2.5).
OPPOSITE = FLOW_OPPOSITE
CONFLICT_ORDER = {"negation": 0, "opposite_direction": 1, "competing_constraint": 2}


def firm_ref(ep: Mapping[str, Any]) -> str | None:
    """The entity a reader-scoped end certainly names — a visible entity, or a new one with a key and a kind — or None
    (ambiguous / unknown ends are never compared: a shared label is not a shared entity)."""
    if ep.get("resolution") == "resolved" and ep.get("entity_id"):
        return str(ep["entity_id"])
    if ep.get("resolution") == "new" and ep.get("kind") and ep.get("proposed_key"):
        return entity_id(str(ep["kind"]), str(ep["proposed_key"]))
    return None


@dataclass(frozen=True)
class Claim:
    """A relation one source states, as the reader sees it: a live candidate of its current text, a declaration, or
    the evidence of a verified relation of their graph. `document_id` is the source the conflict will name."""

    subject: str
    predicate: str
    object: str
    subject_label: str
    object_label: str
    document_id: str
    excerpt: str
    start_offset: int | None
    end_offset: int | None


def _document(source: str) -> str:
    return f"Документ {source}"


def relation_conflicts(
    *,
    triple: str,
    subject: str | None,
    predicate: str,
    obj: str | None,
    own: frozenset[str],
    negatives: Iterable[tuple[str, Mapping[str, Any]]],
    claims: Mapping[tuple[str, str, str], Sequence[Claim]],
    constraints_on: Callable[[str], Sequence[Claim]],
    name: Callable[[str], str] = _document,
) -> list[dict[str, Any]]:
    """The conflicts of the relation `triple` (`subject|predicate|object` refs as the reader sees them; `subject` /
    `obj` are its firm refs or None) whose own sources are `own`.

    `negatives`: (triple, {source_doc_id, excerpt, start_offset, end_offset}) of every current denial the reader may
    see; `claims`: the relations their sources state, by firm (subject, predicate, object); `constraints_on(target)`:
    the `applies_to` claims on a target; `name(source)`: how a message names a source («Документ X» by default)."""
    out: list[dict[str, Any]] = []
    for key, n in negatives:
        if key == triple:
            out.append(
                {
                    "kind": "negation",
                    "source_doc_id": n["source_doc_id"],
                    "excerpt": n["excerpt"],
                    "start_offset": n["start_offset"],
                    "end_offset": n["end_offset"],
                    "requires_reason": True,
                    "message": f"{name(str(n['source_doc_id']))} отрицает эту связь.",
                }
            )
    seen: set[tuple[str, ...]] = set()

    def add(kind: str, claim: Claim, requires_reason: bool, message: str) -> None:
        key = (kind, claim.document_id, claim.subject, claim.predicate, claim.object)
        if claim.document_id in own or key in seen:
            return
        seen.add(key)
        out.append(
            {
                "kind": kind,
                "source_doc_id": claim.document_id,
                "excerpt": claim.excerpt,
                "start_offset": claim.start_offset,
                "end_offset": claim.end_offset,
                "requires_reason": requires_reason,
                "message": message,
            }
        )

    if subject and obj:
        opposite = OPPOSITE.get(predicate)
        if opposite:
            for claim in claims.get((subject, opposite, obj), []):
                add(
                    "opposite_direction",
                    claim,
                    True,
                    f"{name(claim.document_id)} описывает поток в обратном направлении: "
                    f"{claim.subject_label} {PREDICATE_LABELS.get(opposite, opposite)} {claim.object_label}.",
                )
        if predicate == "applies_to":
            for claim in constraints_on(obj):
                if claim.subject != subject:
                    add(
                        "competing_constraint",
                        claim,
                        False,
                        f"{name(claim.document_id)} применяет к {claim.object_label} другое ограничение — "
                        f"{claim.subject_label}: проверьте, что они не исключают друг друга.",
                    )
    return sorted(out, key=lambda c: (CONFLICT_ORDER[c["kind"]], c["source_doc_id"], c["start_offset"] or 0))
