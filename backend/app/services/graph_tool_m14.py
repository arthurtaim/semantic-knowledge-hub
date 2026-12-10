"""M14 operations of `graph_inspect` (ADR-M14-01 §2.2): resolve / neighbors / path / entity_documents /
evidence_lookup / diagnostics over the document graph or the M9 entity graph of the reader's (pinned) snapshot.

Only called by `SystemToolExecutor._graph_inspect` while M14_GRAPH_EVIDENCE_ENABLED is on. The algorithms are
`services/graph_ops.py`; this module turns their results into the tool payload (model-visible JSON) and the system
fact (authoritative, server-rendered). Every edge carries its id, declaring documents, revisions, eligibility and the
three directions (declared / traversal / flow); a stopped walk carries its truncation; nothing hidden is reachable —
both projections are built from the reader's snapshot.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.assistant_tools import GraphInspectArgs
from app.domain.entities import normalize_label
from app.domain.models import SystemFactItem, SystemFactSource
from app.errors import ApiError
from app.services import graph as g
from app.services import graph_ops as ops
from app.services.dependencies import Dependencies

if TYPE_CHECKING:
    from app.services.assistant_tools import SystemToolExecutor, ToolContext, ToolResult
    from app.services.entity_graph import EntityGraph

GRAPH_NOTE = (
    "Путь — цепочка объявленных связей, не причинность; references (WikiLink, related_ids) — ссылка, не зависимость; "
    "поток S→I→T — вывод из двух связей, а не отдельная связь; «не найдено в пределах обхода» — не «связи нет»."
)
ENTITY_PAGE = "/graph/entities"


def _items(steps: list[ops.Step], label_of: dict[str, str]) -> list[SystemFactItem]:
    rows = []
    for step in steps:
        e = step.edge
        rows.append(
            SystemFactItem(
                id=e.id,
                title=f"{label_of.get(e.source, e.source)} → {label_of.get(e.target, e.target)}",
                kind="relation",
                status=e.eligibility,
                detail=f"{e.predicate} · объявлено в {', '.join(e.declared_in) or '—'}",
                app_path=f"/documents/{e.declared_in[0]}" if e.declared_in else None,
            )
        )
    return rows


def _labels(
    graph: str, snapshot: KnowledgeSnapshot, egraph: EntityGraph | None, ids: set[str], doc_ok: ops.DocOk
) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in ids:
        if graph == "entity" and egraph is not None and item in egraph.entities:
            out[item] = ops.display_name(egraph, item, doc_ok)
        elif graph == "document" and (doc := snapshot.get(item)) is not None:
            out[item] = doc.title
    return out


def _named_by(egraph: EntityGraph | None, ids: set[str], doc_ok: ops.DocOk) -> list[str]:
    """The documents whose declarations gave the entity names a fact shows (review P2-1)."""
    if egraph is None:
        return []
    out: set[str] = set()
    for item in ids:
        ent = egraph.entities.get(item)
        lead = ops.name_source(ent) if ent is not None else None
        if (
            ent is not None
            and lead is not None
            and ops.display_name(egraph, item, doc_ok) == ent.canonical_name
        ):
            out.add(lead.document_id)
    return sorted(out)


def _node_row(
    graph: str, item: str, snapshot: KnowledgeSnapshot, egraph: EntityGraph | None, doc_ok: ops.DocOk
) -> dict[str, Any]:
    if graph == "entity" and egraph is not None and item in egraph.entities:
        ent = egraph.entities[item]
        return {
            "id": ent.id,
            "name": ops.display_name(egraph, item, doc_ok),
            "kind": ent.kind,
            "status": ops.admitted_status(egraph, item, doc_ok),
            "scope": ent.scope,
        }
    doc = snapshot.get(item)
    return {"id": item, "title": doc.title if doc else item, "status": doc.status.value if doc else None}


async def run(
    executor: SystemToolExecutor,
    ctx: ToolContext,
    snapshot: KnowledgeSnapshot,
    generation: str,
    args: GraphInspectArgs,
    ref: str,
) -> ToolResult:
    """The operation's result with its dependencies (M14.1 SEC-01): every document whose declarations the operation
    READ — the declarers of every edge it considered, every declaration of every entity it looked at, the documents of
    its candidates and diagnostics. A stored answer with this fact is withheld when the reader loses any of them."""
    basis = ops.Basis()
    result = await _run(executor, ctx, snapshot, generation, args, ref, basis)
    result.dependencies = Dependencies(documents=basis.all_documents())
    return result


async def _run(
    executor: SystemToolExecutor,
    ctx: ToolContext,
    snapshot: KnowledgeSnapshot,
    generation: str,
    args: GraphInspectArgs,
    ref: str,
    basis: ops.Basis,
) -> ToolResult:
    from app.services.assistant_tools import ToolFailure, ToolResult

    # the statuses the reader's own request included bound every edge and name (review P2-5): `include_unapproved`
    # widens to them, never beyond — a draft the reader left out neither declares an edge nor names an entity
    allowed = ctx.allowed_statuses
    eligible = (
        ops.admitted_eligibilities(s.value for s in allowed)
        if args.include_unapproved
        else ops.ELIGIBLE_DEFAULT
    )

    def doc_ok(document_id: str) -> bool:
        doc = snapshot.get(document_id)
        return doc is not None and doc.status in allowed

    effective: dict[str, Any] = {
        "graph": args.graph,
        "include_unapproved": args.include_unapproved,
        "eligibility": sorted(eligible),
    }
    egraph: EntityGraph | None = None
    if args.graph == "entity":
        if executor._entity_graph is None:
            raise ToolFailure("unavailable", "entity_graph_unavailable", "Граф сущностей сейчас недоступен.")
        try:  # M14.1 GR-09: an older generation's projection is never the graph an answer stands on
            egraph = await executor._entity_graph.current_for(snapshot, generation)
        except ApiError as exc:
            raise ToolFailure("unavailable", exc.code, exc.message) from exc
        basis.graph = egraph
    dgraph = await executor._graph.graph_for(snapshot, generation) if args.graph == "document" else None
    source: SystemFactSource = "skh_entity_graph" if args.graph == "entity" else "skh_knowledge_graph"

    def fact(
        operation: str,
        label: str,
        value: int,
        items: list[SystemFactItem],
        truncated: bool,
        named: set[str] | None = None,
    ) -> Any:
        return executor._fact(
            named_by=_named_by(egraph, named or set(), doc_ok),
            ref=ref,
            tool="graph_inspect",
            operation=operation,
            label=label,
            source=source,
            generation=generation,
            value=value,
            unit="relations" if operation in ("neighbors", "path") else "items",
            effective_filters=effective,
            definition=GRAPH_NOTE,
            items=items[:50],
            truncated=truncated,
        )

    def payload(f: Any, **body: Any) -> dict[str, Any]:
        return {**executor._provenance(f), **body, "note": GRAPH_NOTE}

    # --- resolve ---------------------------------------------------------------------------------------------------
    if args.operation == "resolve":
        assert args.label is not None
        effective |= {"label": args.label, **({"kind": args.kind.value} if args.kind else {})}
        if egraph is not None:
            # the whole candidate pool of the label (the projection's rule ranks them all): any of them could decide
            basis.entities.update(egraph.by_key.get(args.label.strip().casefold(), []))
            basis.entities.update(egraph.by_label.get(normalize_label(args.label), []))
            # M14.1 SEC-06: the admitted declarations naming the label are read too
            basis.documents.update(
                doc_id
                for _ent, doc_id in ops.declaration_labels(snapshot).get(normalize_label(args.label), [])
                if doc_ok(doc_id)
            )
            found = ops.resolve_entity(
                egraph,
                args.label,
                kind=args.kind.value if args.kind else None,
                scope=args.scope,
                declared_ok=doc_ok,
                snapshot=snapshot,
            )
            status, candidates, total, truncated = (
                found.status,
                found.candidates,
                found.total,
                found.truncated,
            )
        else:
            exact = snapshot.get(args.label.strip())
            docs = [exact] if exact is not None else executor._links.title_candidates(snapshot, args.label)
            basis.documents.update(d.id for d in docs)
            docs = [d for d in docs if d.status in allowed]
            candidates = [
                {"document_id": d.id, "title": d.title, "status": d.status.value} for d in docs[:50]
            ]
            total, truncated = len(docs), len(docs) > 50
            status = "unknown" if not docs else "resolved" if len(docs) == 1 else "ambiguous"
        items = [
            SystemFactItem(
                id=str(c.get("entity_id") or c.get("document_id")),
                title=str(c.get("name") or c.get("title")),
                kind="entity" if egraph is not None else "document",
                status=str(c.get("status")),
                app_path=ENTITY_PAGE if egraph is not None else f"/documents/{c.get('document_id')}",
            )
            for c in candidates
        ]
        f = fact(
            "resolve",
            f"Разрешение «{args.label[:60]}»",
            total,
            items,
            truncated,
            {str(c.get("entity_id")) for c in candidates if c.get("entity_id")},
        )
        body = payload(f, status=status, candidates=candidates, total=total, truncated=truncated)
        if status == "ambiguous":
            body["instruction"] = (
                "Несколько совпадений: не выбирай сам — назови варианты или уточни у пользователя."
            )
        return ToolResult("graph_inspect", "resolve", "ok", body, fact=f, result_count=len(candidates))

    # --- neighbors -------------------------------------------------------------------------------------------------
    if args.operation == "neighbors":
        if egraph is not None:
            assert args.entity_id is not None
            basis.entities.add(args.entity_id)
            if not ops.entity_admitted(egraph, args.entity_id, doc_ok):
                raise ToolFailure("not_found", "not_found", "Такой сущности нет в доступном графе.")
            predicates = frozenset(p.value for p in args.predicates) if args.predicates else None
            adj = ops.entity_adjacency(
                egraph, predicates=predicates, eligible=eligible, declared_ok=doc_ok, basis=basis
            )
            start = args.entity_id
        else:
            assert dgraph is not None and args.document_id is not None
            doc = snapshot.get(args.document_id)
            if doc is None:
                raise ToolFailure(
                    "not_found", "not_found", "Документ с таким ID не найден в доступном каталоге."
                )
            relations = frozenset(r.value for r in args.relations) if args.relations else None
            adj = ops.doc_adjacency(
                dgraph, predicates=relations, eligible=eligible, declared_ok=doc_ok, basis=basis
            )
            start = doc.id
            basis.documents.add(start)
        hood = ops.neighbourhood(
            adj, start, direction=args.direction, hops=args.depth, cursor=args.cursor, limit=args.limit
        )
        effective |= {"start": start, "depth": args.depth, "direction": args.direction}
        labels = _labels(args.graph, snapshot, egraph, {start, *hood.nodes}, doc_ok)
        flows: list[dict[str, object]] = []
        flow_count: dict[str, object] = {}
        if egraph is not None:
            derived, flow_work = ops.derived_flows(
                egraph, start, eligible=eligible, declared_ok=doc_ok, basis=basis
            )
            # M14.1 ER-03: only the flows whose data goes from / to the start (a flow through it: both)
            if args.flow_direction != "any":
                derived = [
                    d
                    for d in derived
                    if d.via == start or (d.source if args.flow_direction == "from" else d.target) == start
                ]
                effective["flow_direction"] = args.flow_direction
            flows = [d.as_dict() for d in derived[:10]]
            # M14.1 GR-15: how many there were, so a cut list says «показаны N из M» (a stopped count is a lower bound)
            flow_count = {"total_derived_flows": len(derived), "derived_flows_truncated": flow_work.truncated}
        f = fact(
            "neighbors",
            f"Окрестность {labels.get(start, start)}",
            len(hood.nodes),
            _items(hood.steps, labels),
            hood.work.truncated,
            set(labels),
        )
        body = payload(
            f,
            start=_node_row(args.graph, start, snapshot, egraph, doc_ok),
            nodes=[_node_row(args.graph, n, snapshot, egraph, doc_ok) for n in hood.nodes[: args.limit]],
            edges=[s.as_dict() for s in hood.steps],
            total_edges=hood.total_edges,
            next_cursor=hood.next_cursor,
            derived_flows=flows,
            **flow_count,
            truncation=hood.work.as_dict(),
        )
        return ToolResult("graph_inspect", "neighbors", "ok", body, fact=f, result_count=len(hood.steps))

    # --- path ------------------------------------------------------------------------------------------------------
    if args.operation == "path":
        if egraph is not None:
            assert args.entity_id is not None and args.target_entity_id is not None
            predicates = frozenset(p.value for p in args.predicates) if args.predicates else None
            adj = ops.entity_adjacency(
                egraph, predicates=predicates, eligible=eligible, declared_ok=doc_ok, basis=basis
            )
            a, b = args.entity_id, args.target_entity_id
            basis.entities.update((a, b))
            entity_graph = egraph

            def known_entity(item: str) -> bool:
                return ops.entity_admitted(entity_graph, item, doc_ok)

            known: Callable[[str], bool] = known_entity
        else:
            assert dgraph is not None and args.document_id is not None and args.target_id is not None
            da, db = snapshot.get(args.document_id), snapshot.get(args.target_id)
            if da is None or db is None:
                raise ToolFailure(
                    "not_found", "not_found", "Документ с таким ID не найден в доступном каталоге."
                )
            relations = frozenset(r.value for r in args.relations) if args.relations else None
            adj = ops.doc_adjacency(
                dgraph, predicates=relations, eligible=eligible, declared_ok=doc_ok, basis=basis
            )
            a, b = da.id, db.id
            basis.documents.update((a, b))
            graph_nodes = dgraph.nodes

            def known_doc(item: str) -> bool:
                return g.doc_node_id(item) in graph_nodes

            known = known_doc

        if not (known(a) and known(b)):
            raise ToolFailure("not_found", "not_found", "Такого узла нет в доступном графе.")
        searched = ops.paths_between(adj, a, b, mode=args.mode, known=known)
        effective |= {"from": a, "to": b, "mode": args.mode}
        steps = [s for p in searched.paths for s in p]
        labels = _labels(
            args.graph, snapshot, egraph, {a, b, *(s.end for s in steps), *(s.start for s in steps)}, doc_ok
        )
        graph_kind: ops.GraphKind = "entity" if egraph is not None else "document"
        paths = []
        for p in searched.paths:
            # what the path STATES, read from its edges whatever mode found it (M14.1 GR-01/GR-04): a mixed chain found
            # in `connected` mode is connectivity, a chain of data edges walked with the data is a flow
            meaning = ops.path_meaning(p)
            eligibility = ops.path_eligibility(p)
            paths.append(
                {
                    "path_id": ops.path_id(graph_kind, meaning, p),
                    "graph": graph_kind,
                    "length": len(p),
                    "meaning": meaning,
                    "eligibility": eligibility,
                    "confirmed": eligibility == "verified",
                    "nodes": [a, *(s.end for s in p)],
                    "edges": [s.as_dict() for s in p],
                }
            )
        f = fact(
            "path",
            f"Путь {labels.get(a, a)} → {labels.get(b, b)}",
            len(paths),
            _items(steps, labels),
            searched.work.truncated and searched.status != "found",
            set(labels),
        )
        body = payload(
            f,
            status=searched.status,
            path_found=searched.status == "found",
            mode=args.mode,
            paths=paths,
            # M14.1 GR-10: how many shortest paths exist, so a cut list can say «3 of 5»
            total_paths=searched.total,
            truncation=searched.work.as_dict(),
        )
        if searched.status == "not_found_within_bounds":
            body["instruction"] = "Поиск остановлен на пределе обхода: не говори, что связи нет."
        return ToolResult("graph_inspect", "path", "ok", body, fact=f, result_count=len(paths))

    # --- entity_documents ------------------------------------------------------------------------------------------
    if args.operation == "entity_documents":
        assert egraph is not None and args.entity_id is not None
        basis.entities.add(args.entity_id)
        if not ops.entity_admitted(egraph, args.entity_id, doc_ok):
            raise ToolFailure("not_found", "not_found", "Такой сущности нет в доступном графе.")
        for rel in (*egraph.out_adj.get(args.entity_id, ()), *egraph.in_adj.get(args.entity_id, ())):
            basis.entity_relation(rel)
        rows = ops.entity_documents(egraph, args.entity_id, declared_ok=doc_ok)
        items = [
            SystemFactItem(
                id=str(r["document_id"]),
                title=str(r.get("title")),
                kind="document",
                status=str(r.get("status")),
                detail=", ".join(str(x) for x in r["roles"]) if isinstance(r["roles"], list) else None,
                app_path=f"/documents/{r['document_id']}",
            )
            for r in rows
        ]
        f = fact(
            "entity_documents",
            f"Документы сущности {ops.display_name(egraph, args.entity_id, doc_ok)}",
            len(rows),
            items,
            False,
            {args.entity_id},
        )
        body = payload(f, entity_id=args.entity_id, documents=rows)
        return ToolResult("graph_inspect", "entity_documents", "ok", body, fact=f, result_count=len(rows))

    # --- evidence_lookup / diagnostics -----------------------------------------------------------------------------
    if args.operation == "evidence_lookup":
        assert args.item_id is not None
        if egraph is not None:
            if args.item_id in egraph.entities:
                basis.entities.add(args.item_id)
            for rel in egraph.relations:
                if rel.id == args.item_id:
                    basis.entity_relation(rel)
        elif dgraph is not None:
            for edge in dgraph.edges:
                if edge.id == args.item_id:
                    basis.doc_edge(edge)
        found_ev = (
            ops.evidence_of_entity_item(egraph, args.item_id, doc_ok)
            if egraph is not None
            else ops.evidence_of_doc_edge(dgraph, args.item_id, doc_ok)
            if dgraph is not None
            else None
        )
        if found_ev is None:
            raise ToolFailure("not_found", "not_found", "Такой связи или сущности нет в доступном графе.")
        f = fact("evidence_lookup", f"Опора {args.item_id[:80]}", 1, [], False)
        body = payload(f, **found_ev)
        return ToolResult("graph_inspect", "evidence_lookup", "ok", body, fact=f, result_count=1)

    # diagnostics
    target = args.item_id or args.entity_id or args.document_id or ""
    diagnostics: list[dict[str, object]]
    if egraph is not None:
        if target in egraph.entities:
            basis.entities.add(target)
        diagnostics = ops.entity_diagnostics(egraph, target, declared_ok=doc_ok, basis=basis)
    else:
        assert dgraph is not None
        # whether a reference of the document is unresolved depends on every target it declares (in a world without one
        # of them the reference would be listed here): all of its edges are read
        basis.documents.update(e.declared_in for e in dgraph.dangling if e.declared_in == target)
        for edge in dgraph.edges:
            if edge.declared_in == target:
                basis.doc_edge(edge)
        # M14.1 GR-05: a reference to a document outside the request's statuses is unresolved for this request — the
        # same row as in a world without that document
        unresolved = sorted(
            [e for e in dgraph.dangling if e.declared_in == target and doc_ok(e.declared_in)]
            + [
                e
                for e in dgraph.edges
                if e.declared_in == target
                and doc_ok(target)
                and e.target.startswith("doc:")
                and not ops.ends_admitted(e, doc_ok)
            ],
            key=lambda e: (e.field or "", e.target, e.type),
        )
        diagnostics = [
            dict[str, object](
                {
                    "code": "unresolved_reference",
                    "severity": "warning",
                    "message": f"Связь «{e.type}» указывает на {e.target.removeprefix('doc:')}: такого документа нет "
                    "среди доступных вам документов в статусах запроса.",
                    "document_id": e.declared_in,
                    "field": e.field,
                    "candidates": list[str](),
                }
            )
            for e in unresolved
        ][:50]
    f = fact("diagnostics", f"Диагностика {target[:80]}", len(diagnostics), [], False)
    body = payload(f, item_id=target, diagnostics=diagnostics)
    return ToolResult("graph_inspect", "diagnostics", "ok", body, fact=f, result_count=len(diagnostics))
