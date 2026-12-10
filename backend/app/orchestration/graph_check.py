"""Graph re-check before the answer (M14 T33, PRE-05 class): the links, derived flows and graph facts of a workflow are
re-checked against the reader's CURRENT snapshot, the way `validator.verify` re-checks quotes.

The workflow computed them from its pinned snapshot. If the reader lost a document while it ran, everything that stands
on that document goes: a document link whose end is no longer visible, or whose declaring document is gone or changed;
an entity link whose relation or ends are not in the projection of the current snapshot (it is rebuilt from what the
reader sees now); a derived flow without both of its edges; a system fact one of whose DECLARED dependencies
(`SystemFact.depends_on`, M14.1 SEC-01: every document its result was computed from, counted sets included) the reader
lost or that changed, or an entity / relation the current projection lacks (its counts would leak). Nothing is replaced: what cannot be
re-checked is dropped and counted (`WorkflowResult.dropped_links`). No quote, edge or count of a hidden document
reaches the answer.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.models import SystemFact
from app.domain.workflow import WorkflowResult
from app.services.dependencies import fact_dependencies, scan_documents

logger = logging.getLogger("skh.orchestration")

GRAPH_TOOL = "graph_inspect"


@dataclass
class GraphNow:
    """What the reader sees at the re-check. `current` None: the re-check could not run (nothing graph-derived stays)."""

    pinned: KnowledgeSnapshot
    current: KnowledgeSnapshot | None
    entity_check: bool = False  # the current entity projection was built
    # the classic tool loop re-checks without rebuilding the entity projection: an entity fact's declared dependencies
    # already hold every declaration its walk read (M14.1 SEC-08)
    entity_required: bool = True
    entities: frozenset[str] = frozenset()
    relations: dict[str, tuple[str, ...]] = field(
        default_factory=dict
    )  # relation id -> declaring documents now

    def visible(self, document_id: str) -> bool:
        return self.current is not None and self.current.get(document_id) is not None

    def unchanged(self, document_id: str) -> bool:
        before = self.pinned.get(document_id)
        now = self.current.get(document_id) if self.current is not None else None
        return before is not None and now is not None and before.revision == now.revision

    def lost(self, document_id: str) -> bool:
        """A document the workflow saw that the reader no longer sees."""
        return self.pinned.get(document_id) is not None and not self.visible(document_id)

    def names_hold(self, documents: list[str]) -> bool:
        """Every document that gave a shown entity name is still visible at the same revision (review P2-1)."""
        return self.current is not None and all(self.unchanged(d) for d in documents)

    def stale_names(self, names: Iterable[tuple[str, set[str]]]) -> set[str]:
        """The shown names whose giving document the reader lost or that changed (all of them: no re-check)."""
        return {name for name, documents in names if name and not self.names_hold(sorted(documents))}


def needs_entities(result: WorkflowResult, facts: list[SystemFact]) -> bool:
    return (
        any(link.graph == "entity" for link in result.links)
        or bool(result.derived_flows)
        or any(f.source == "skh_entity_graph" for f in facts)
    )


async def graph_now(
    pinned: KnowledgeSnapshot,
    current: KnowledgeSnapshot | None,
    *,
    entity_graph: Any,
    generation: str,
    entities: bool,
    seconds: float,
) -> GraphNow:
    now = GraphNow(pinned=pinned, current=current)
    if current is None or not entities or entity_graph is None:
        return now
    try:
        async with asyncio.timeout(max(seconds, 0.001)):
            projection = await entity_graph.current_for(current, generation)  # M14.1 GR-09: never a stale one
    except Exception as exc:  # timeout or a failed projection: entity facts cannot be re-checked, so they go
        logger.warning("entity graph re-check unavailable: %s", type(exc).__name__)
        return now
    now.entity_check = True
    now.entities = frozenset(projection.entities)
    now.relations = {
        rel.id: tuple(dict.fromkeys(e.document_id for e in rel.evidence)) for rel in projection.relations
    }
    return now


def recheck_links(result: WorkflowResult, now: GraphNow) -> None:
    """Drop the links and derived flows the reader can no longer stand on; keep only visible declaring documents."""
    kept = []
    for link in result.links:
        if link.graph == "entity":
            ok = (
                now.entity_check
                and link.edge_id in now.relations
                and link.source in now.entities
                and link.target in now.entities
            )
            if ok:
                # only the declarations the link was shown on (already narrowed to the reader's statuses) and that still
                # declare it count: a link whose every such declaration was lost or changed goes — another declaration
                # (a draft the reader left out) never takes its place (review P2-4)
                declared = now.relations.get(link.edge_id or "", ())
                still = [d for d in link.declared_in if d in declared and now.visible(d)]
                ok = any(now.unchanged(d) for d in still)
                link.declared_in = still
        else:
            # an end that was a document must still be visible; an end that never was one (a template node of the M13
            # path) cannot name a hidden document and stays (review P2-3a)
            ok = (
                now.current is not None
                and not now.lost(link.source)
                and not now.lost(link.target)
                and (not link.declared_in or any(now.unchanged(d) for d in link.declared_in))
            )
            if ok:
                link.declared_in = [d for d in link.declared_in if now.visible(d)]
        if ok and now.names_hold(link.named_by):
            kept.append(link)
    shown = {link.edge_id for link in kept if link.edge_id}
    flows = [
        flow
        for flow in result.derived_flows
        if flow.edge_ids
        and set(flow.edge_ids) <= shown
        and {flow.source, flow.via, flow.target} <= now.entities
        and now.names_hold(flow.named_by)
    ]
    result.dropped_links += (len(result.links) - len(kept)) + (len(result.derived_flows) - len(flows))
    standing = {id(link) for link in kept}
    # a path that lost an edge here is «not confirmed whole», even when nothing of it is left
    broken = {link.path_id for link in result.links if link.path_id and id(link) not in standing}
    for path in result.paths:
        if path.path_id in broken:
            path.complete = path.confirmed = False
    result.links, result.derived_flows = kept, flows
    settle_paths(result)


def settle_paths(result: WorkflowResult) -> None:
    """M14.1 GR-03 (order §9.2): a path is one unit. A path that lost an edge (the re-check dropped it) is no longer a
    path: it is marked incomplete and unconfirmed, and its remaining edges stay only as standalone facts — never shown
    as a shorter «path». A path none of whose edges is shown any more (focus or a frame left it out whole) goes."""
    by_path: dict[str, list[Any]] = {}
    for link in result.links:
        if link.path_id:
            by_path.setdefault(link.path_id, []).append(link)
    paths = []
    for path in result.paths:
        links = by_path.get(path.path_id, [])
        if not links and path.complete:
            continue
        if len(links) != len(path.edge_ids) or {link.edge_id for link in links} != set(path.edge_ids):
            path.complete = False
            path.confirmed = False
            for link in links:
                link.path_id, link.path, link.direction = None, None, "out"
        paths.append(path)
    result.paths = paths


def _dependencies_hold(fact: SystemFact, now: GraphNow) -> bool:
    """Every document the fact stands on (its DECLARED dependencies, M14.1 SEC-01/TS-01 — not ids parsed from its text)
    is still visible at the revision the fact was computed from; a fact without a trusted set does not hold."""
    deps = fact_dependencies(
        fact.model_dump(mode="json", include={"depends_on", "depends_any", "depends_overflow", "named_by"})
    )
    if not deps.complete:
        return False
    return all(now.unchanged(d) for d in deps.documents) and all(
        any(now.unchanged(d) for d in group) for group in deps.any_of
    )


def _entity_fact_ok(fact: SystemFact, now: GraphNow) -> bool:
    if not now.entity_check:
        return False
    for item in fact.items:
        if item.kind == "entity" and item.id not in now.entities:
            return False
        if item.kind == "relation" and item.id not in now.relations:
            return False
    ends = [v for v in fact.effective_filters.values() if isinstance(v, str) and v.startswith("ent:")]
    return all(e in now.entities for e in ends)


def recheck_facts(facts: list[SystemFact], now: GraphNow) -> list[SystemFact]:
    """Facts that still hold for what the reader sees. Graph facts go when the re-check could not run at all."""
    kept = []
    for fact in facts:
        if now.current is None:
            if fact.tool != GRAPH_TOOL:
                kept.append(fact)
            continue
        if not _dependencies_hold(fact, now) or not now.names_hold(fact.named_by):
            continue
        if fact.source == "skh_entity_graph" and now.entity_required and not _entity_fact_ok(fact, now):
            continue
        kept.append(fact)
    return kept


def names_lost(value: Any, now: GraphNow) -> bool:
    """`value` (a text or a typed item) names a document the workflow saw and the reader no longer sees."""

    def seen(token: str) -> str | None:
        doc = now.pinned.get(token)
        return doc.id if doc is not None else None

    named, complete = scan_documents(value, seen)
    return not complete or any(not now.visible(d) for d in named)


def forget_lost(result: WorkflowResult, now: GraphNow) -> None:
    """M14.1 SEC-07: before the answer, every typed field of the workflow that names a document the reader lost while it
    ran goes — evidence, claims, conflicts, gaps, next actions, outline references, profiles — silently: world N (the
    document never visible) has none of them, and a count of what went would tell that it existed (SEC-03)."""
    if now.current is None:
        return
    evidence = [e for e in result.evidence if not names_lost(e.model_dump(mode="json"), now)]
    kept_ids = {e.id for e in evidence}
    gone_ids = {e.id for e in result.evidence} - kept_ids
    result.evidence = evidence

    def standing(ids: Iterable[str]) -> bool:
        return not (set(ids) & gone_ids)

    result.claims = [
        c
        for c in result.claims
        if standing([c.evidence_id, *c.evidence_ids]) and not names_lost(c.model_dump(mode="json"), now)
    ]
    result.conflicts = [
        c
        for c in result.conflicts
        if standing(c.evidence_ids) and not names_lost(c.model_dump(mode="json"), now)
    ]
    result.gaps = [
        g for g in result.gaps if standing(g.evidence_ids) and not names_lost(g.model_dump(mode="json"), now)
    ]
    result.next_actions = [a for a in result.next_actions if not names_lost(a.model_dump(mode="json"), now)]
    result.profiles = [p for p in result.profiles if not names_lost(p.model_dump(mode="json"), now)]
    if result.outline is not None:
        for section in result.outline.sections:
            section.evidence_ids = [i for i in section.evidence_ids if i not in gone_ids]
            section.missing = [m for m in section.missing if not names_lost(m, now)]
