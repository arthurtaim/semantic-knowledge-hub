"""Dependencies of stored derived results (PRE-05, M14.1 SEC-01/SEC-02): ONE model, used on every path that re-serves
a result (conversation history and its list, the pre-answer re-check, AI proposals).

A derived result stands on the sources it was computed from. The PRODUCER declares them in typed fields — never parsed
from text:

- a cited document, Confluence page or attached file (`Citation`);
- a system fact's `depends_on`: every document its content stands on — listed items, relation ends, declaring
  documents, the documents that gave entity names, and the whole counted set of an aggregate (a count of 73 that
  included a document the reader lost would tell that it exists: docs/M14_GRAPH_EVIDENCE.md, two worlds);
- the M13/M14 workflow's typed fields (evidence, claims, gaps, links, flows, profiles, excluded sources, actions).

The set is stored with the result, UNFILTERED: a source that disappeared while the answer was being made is still a
dependency (filtering it through the asker's snapshot at store time would drop exactly the source that must withhold).

Read side: the result is withheld when any dependency is not visible to the reader now, and — fail closed — when the
set cannot be trusted: an unknown format version, an incomplete set (an aggregate over more documents than are kept),
a fact without a declared dependency set in a stored v2 result, or a pre-v2 result that carries an M14 graph fact
(whose ids and details the old extraction could not read).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

DEPS_VERSION = 2
# An aggregate (catalog count, facets) keeps its whole counted set up to this size; beyond it the set is incomplete and
# a stored answer with it is withheld on a later read (it cannot prove that nothing it counted was lost).
MAX_FACT_DEPENDENCIES = 5000

_CITATION_DOCUMENT_TYPES = ("local", "gitlab")
# item ids of the M14 graph operations: `edge:<doc>:<predicate>:<doc>` (document graph), `rel:` / `ent:` (entity graph)
_M14_ITEM_PREFIXES = ("edge:", "rel:", "ent:")
_M14_ONLY_OPERATIONS = ("resolve", "neighbors", "entity_documents", "evidence_lookup", "diagnostics")


@dataclass
class Dependencies:
    documents: set[str] = field(default_factory=set)
    pages: dict[str, str] = field(default_factory=dict)  # Confluence page id -> version
    attachments: set[str] = field(default_factory=set)
    any_of: list[frozenset[str]] = field(default_factory=list)  # each group: at least one must stay visible
    complete: bool = True  # False: the set cannot be trusted — the result is withheld

    def add(self, other: Dependencies) -> None:
        self.documents |= other.documents
        self.pages.update(other.pages)
        self.attachments |= other.attachments
        self.any_of += [g for g in other.any_of if g not in self.any_of]
        self.complete = self.complete and other.complete

    def documents_hidden(self, visible: Callable[[str], bool]) -> bool:
        """A document dependency the reader cannot see now — or an untrusted set (fail closed)."""
        if not self.complete:
            return True
        if any(not visible(d) for d in self.documents):
            return True
        return any(not any(visible(d) for d in group) for group in self.any_of)

    def as_evidence(self) -> dict[str, Any]:
        """The stored form (`assistant_turns.evidence_json`)."""
        return {
            "v": DEPS_VERSION,
            "documents": sorted(d for d in self.documents if d),
            "pages": [{"page_id": p, "version": v} for p, v in sorted(self.pages.items())],
            "attachments": sorted(self.attachments),
            "any_of": sorted(sorted(g) for g in self.any_of),
            "complete": self.complete,
        }


# A token that may be a document id inside any string of a result (ids are matched EXACTLY against the snapshot the
# result was computed from — never guessed): `edge:A:depends_on:B`, `A→B`, «объявлено в A, B», `/documents/A`.
_TOKEN_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?")


def scan_documents(
    value: Any, known: Callable[[str], str | None], *, limit: int = 200_000
) -> tuple[set[str], bool]:
    """Every document id named anywhere in `value` (strings of any nesting), resolved by `known` (the snapshot the
    result was computed from: token -> canonical id or None). Over-matching only withholds more; (ids, complete) —
    a value too large to scan is not trusted."""
    found: set[str] = set()
    budget = limit
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            budget -= len(item)
            if budget < 0:
                return found, False
            for token in _TOKEN_RE.findall(item):  # any id the schema allows (ID_RE), separator or not
                canonical = known(token)
                if canonical is not None:
                    found.add(canonical)
        elif isinstance(item, Mapping):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list | tuple | set | frozenset):
            stack.extend(item)
    return found, True


def passage_dependencies(passages: Iterable[Any]) -> Dependencies:
    """What a model READ (cited or not): the documents, Confluence pages and files of the passages it was given."""
    deps = Dependencies()
    for p in passages:
        kind = getattr(p, "source_type", None)
        if kind in _CITATION_DOCUMENT_TYPES:
            deps.documents.add(str(p.document_id))
        elif kind == "confluence":
            parts = str(getattr(p, "source_key", None) or "").split(":")
            page = parts[2] if len(parts) >= 4 and parts[2] else str(p.document_id)
            deps.pages[page] = str(getattr(p, "revision", "") or "")
        elif kind == "attachment":
            deps.attachments.add(str(getattr(p, "attachment_id", None) or p.document_id))
        else:
            deps.complete = False
    return deps


def bounded(documents: Iterable[str]) -> tuple[list[str], bool]:
    """A fact's declared set, capped: (ids, complete)."""
    ids = sorted({d for d in documents if d})
    if len(ids) > MAX_FACT_DEPENDENCIES:
        return [], False
    return ids, True


def fact_dependencies(fact: Mapping[str, Any]) -> Dependencies:
    """What a stored system fact stands on. A fact without a declared set is not trusted (`complete` False)."""
    deps = fact.get("depends_on")
    if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
        return Dependencies(complete=False)
    named = [str(d) for d in fact.get("named_by") or [] if isinstance(d, str)]
    groups = fact.get("depends_any") or []
    if not isinstance(groups, list) or not all(isinstance(g, list) and g for g in groups):
        return Dependencies(complete=False)
    return Dependencies(
        documents={*deps, *named},
        any_of=[frozenset(str(d) for d in g) for g in groups],
        complete=not fact.get("depends_overflow"),
    )


def is_m14_graph_fact(fact: Mapping[str, Any]) -> bool:
    """A fact of the M14 graph operations — its ids and details are not in the pre-v2 extraction's formats."""
    if fact.get("source") == "skh_entity_graph" or fact.get("named_by"):
        return True
    if fact.get("tool") == "graph_inspect" and fact.get("operation") in _M14_ONLY_OPERATIONS:
        return True
    for item in fact.get("items") or []:
        if isinstance(item, Mapping) and (
            item.get("kind") == "entity" or str(item.get("id") or "").startswith(_M14_ITEM_PREFIXES)
        ):
            return True
    return False


def citation_dependencies(citations: Iterable[Any]) -> Dependencies:
    deps = Dependencies()
    for citation in citations:
        if not isinstance(citation, Mapping):
            deps.complete = False
            continue
        kind = citation.get("source_type")
        if kind in _CITATION_DOCUMENT_TYPES:
            deps.documents.add(str(citation.get("document_id")))
        elif kind == "confluence":
            parts = str(citation.get("source_id") or "").split(":")
            page = parts[2] if len(parts) >= 4 and parts[2] else str(citation.get("document_id") or "")
            deps.pages[page] = str(citation.get("revision") or "")
        elif kind == "attachment":
            deps.attachments.add(str(citation.get("attachment_id") or citation.get("document_id")))
        else:
            deps.complete = False  # an unknown source type: fail closed
    return deps


def response_dependencies(
    response: Mapping[str, Any], workflow_documents: Callable[[Mapping[str, Any]], set[str]]
) -> Dependencies:
    """The typed dependencies of a v2 answer: citations, every fact's declared set, the workflow's typed fields
    (`workflow_documents` — `conversations.answer_documents`)."""
    deps = citation_dependencies(response.get("citations") or [])
    for fact in response.get("system_facts") or []:
        deps.add(fact_dependencies(fact) if isinstance(fact, Mapping) else Dependencies(complete=False))
    deps.documents |= workflow_documents(response)
    return deps


def stored_dependencies(
    evidence: Mapping[str, Any],
    response: Mapping[str, Any] | None,
    workflow_documents: Callable[[Mapping[str, Any]], set[str]],
) -> Dependencies:
    """What a STORED answer stands on, for a later read. v2: the stored set plus the typed fields of the stored answer
    (defence in depth). Pre-v2 (no version): the stored set plus the workflow fields, as before — but a pre-v2 answer with
    an M14 graph fact is not trusted. Any other version: not trusted."""
    version = evidence.get("v")
    deps = Dependencies(
        documents={str(d) for d in evidence.get("documents") or []},
        pages={
            str(p.get("page_id")): str(p.get("version"))
            for p in evidence.get("pages") or []
            if isinstance(p, Mapping)
        },
        attachments={str(a) for a in evidence.get("attachments") or []},
        any_of=[
            frozenset(str(d) for d in g) for g in evidence.get("any_of") or [] if isinstance(g, list) and g
        ],
    )
    if version == DEPS_VERSION:
        deps.complete = evidence.get("complete") is True
        if response is not None:
            deps.add(response_dependencies(response, workflow_documents))
        return deps
    if version is not None:
        deps.complete = False
        return deps
    if response is not None:  # pre-v2
        deps.documents |= workflow_documents(response)
        if any(isinstance(f, Mapping) and is_m14_graph_fact(f) for f in response.get("system_facts") or []):
            deps.complete = False
    return deps
