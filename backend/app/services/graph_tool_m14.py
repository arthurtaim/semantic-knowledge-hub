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
from app.domain.models import SystemFactItem, SystemFactSource
from app.services import graph as g
from app.services import graph_ops as ops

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
    graph: str, snapshot: KnowledgeSnapshot, egraph: EntityGraph | None, ids: set[str]
) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in ids:
        if graph == "entity" and egraph is not None and item in egraph.entities:
            out[item] = egraph.entities[item].canonical_name
        elif graph == "document" and (doc := snapshot.get(item)) is not None:
            out[item] = doc.title
    return out


def _node_row(
    graph: str, item: str, snapshot: KnowledgeSnapshot, egraph: EntityGraph | None
) -> dict[str, Any]:
    if graph == "entity" and egraph is not None and item in egraph.entities:
        ent = egraph.entities[item]
        return {
            "id": ent.id,
            "name": ent.canonical_name,
            "kind": ent.kind,
            "status": ent.status,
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
    from app.services.assistant_tools import ToolFailure, ToolResult

    eligible = ops.ELIGIBLE_ALL if args.include_unapproved else ops.ELIGIBLE_DEFAULT
    effective: dict[str, Any] = {"graph": args.graph, "include_unapproved": args.include_unapproved}
    egraph: EntityGraph | None = None
    if args.graph == "entity":
        if executor._entity_graph is None:
            raise ToolFailure("unavailable", "entity_graph_unavailable", "Граф сущностей сейчас недоступен.")
        egraph = await executor._entity_graph.graph_for(snapshot, generation)
    dgraph = await executor._graph.graph_for(snapshot, generation) if args.graph == "document" else None
    source: SystemFactSource = "skh_entity_graph" if args.graph == "entity" else "skh_knowledge_graph"

    def fact(operation: str, label: str, value: int, items: list[SystemFactItem], truncated: bool) -> Any:
        return executor._fact(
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
            found = ops.resolve_entity(
                egraph, args.label, kind=args.kind.value if args.kind else None, scope=args.scope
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
        f = fact("resolve", f"Разрешение «{args.label[:60]}»", total, items, truncated)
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
            if args.entity_id not in egraph.entities:
                raise ToolFailure("not_found", "not_found", "Такой сущности нет в доступном графе.")
            predicates = frozenset(p.value for p in args.predicates) if args.predicates else None
            adj = ops.entity_adjacency(egraph, predicates=predicates, eligible=eligible)
            start = args.entity_id
        else:
            assert dgraph is not None and args.document_id is not None
            doc = snapshot.get(args.document_id)
            if doc is None:
                raise ToolFailure(
                    "not_found", "not_found", "Документ с таким ID не найден в доступном каталоге."
                )
            relations = frozenset(r.value for r in args.relations) if args.relations else None
            adj = ops.doc_adjacency(dgraph, predicates=relations, eligible=eligible)
            start = doc.id
        hood = ops.neighbourhood(
            adj, start, direction=args.direction, hops=args.depth, cursor=args.cursor, limit=args.limit
        )
        effective |= {"start": start, "depth": args.depth, "direction": args.direction}
        labels = _labels(args.graph, snapshot, egraph, {start, *hood.nodes})
        flows: list[dict[str, object]] = []
        if egraph is not None:
            derived, _ = ops.derived_flows(egraph, start, eligible=eligible)
            flows = [d.as_dict() for d in derived[:10]]
        f = fact(
            "neighbors",
            f"Окрестность {labels.get(start, start)}",
            len(hood.nodes),
            _items(hood.steps, labels),
            hood.work.truncated,
        )
        body = payload(
            f,
            start=_node_row(args.graph, start, snapshot, egraph),
            nodes=[_node_row(args.graph, n, snapshot, egraph) for n in hood.nodes[: args.limit]],
            edges=[s.as_dict() for s in hood.steps],
            total_edges=hood.total_edges,
            next_cursor=hood.next_cursor,
            derived_flows=flows,
            truncation=hood.work.as_dict(),
        )
        return ToolResult("graph_inspect", "neighbors", "ok", body, fact=f, result_count=len(hood.steps))

    # --- path ------------------------------------------------------------------------------------------------------
    if args.operation == "path":
        if egraph is not None:
            assert args.entity_id is not None and args.target_entity_id is not None
            predicates = frozenset(p.value for p in args.predicates) if args.predicates else None
            adj = ops.entity_adjacency(egraph, predicates=predicates, eligible=eligible)
            a, b = args.entity_id, args.target_entity_id
            entities = egraph.entities

            def known_entity(item: str) -> bool:
                return item in entities

            known: Callable[[str], bool] = known_entity
        else:
            assert dgraph is not None and args.document_id is not None and args.target_id is not None
            da, db = snapshot.get(args.document_id), snapshot.get(args.target_id)
            if da is None or db is None:
                raise ToolFailure(
                    "not_found", "not_found", "Документ с таким ID не найден в доступном каталоге."
                )
            relations = frozenset(r.value for r in args.relations) if args.relations else None
            adj = ops.doc_adjacency(dgraph, predicates=relations, eligible=eligible)
            a, b = da.id, db.id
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
            args.graph, snapshot, egraph, {a, b, *(s.end for s in steps), *(s.start for s in steps)}
        )
        paths = [
            {
                "length": len(p),
                "meaning": "flow" if args.mode == "flow" else "connected",
                "confirmed": all(s.edge.eligibility == "verified" for s in p),
                "edges": [s.as_dict() for s in p],
            }
            for p in searched.paths
        ]
        f = fact(
            "path",
            f"Путь {labels.get(a, a)} → {labels.get(b, b)}",
            len(paths),
            _items(steps, labels),
            searched.work.truncated and searched.status != "found",
        )
        body = payload(
            f,
            status=searched.status,
            path_found=searched.status == "found",
            mode=args.mode,
            paths=paths,
            truncation=searched.work.as_dict(),
        )
        if searched.status == "not_found_within_bounds":
            body["instruction"] = "Поиск остановлен на пределе обхода: не говори, что связи нет."
        return ToolResult("graph_inspect", "path", "ok", body, fact=f, result_count=len(paths))

    # --- entity_documents ------------------------------------------------------------------------------------------
    if args.operation == "entity_documents":
        assert egraph is not None and args.entity_id is not None
        if args.entity_id not in egraph.entities:
            raise ToolFailure("not_found", "not_found", "Такой сущности нет в доступном графе.")
        rows = ops.entity_documents(egraph, args.entity_id)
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
            f"Документы сущности {egraph.entities[args.entity_id].canonical_name}",
            len(rows),
            items,
            False,
        )
        body = payload(f, entity_id=args.entity_id, documents=rows)
        return ToolResult("graph_inspect", "entity_documents", "ok", body, fact=f, result_count=len(rows))

    # --- evidence_lookup / diagnostics -----------------------------------------------------------------------------
    if args.operation == "evidence_lookup":
        assert args.item_id is not None
        found_ev = (
            ops.evidence_of_entity_item(egraph, args.item_id)
            if egraph is not None
            else ops.evidence_of_doc_edge(dgraph, args.item_id)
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
        diagnostics = ops.entity_diagnostics(egraph, target)
    else:
        assert dgraph is not None
        diagnostics = [
            dict[str, object](
                {
                    "code": "unresolved_reference",
                    "severity": "warning",
                    "message": f"Связь «{e.type}» указывает на {e.target.removeprefix('doc:')}: такого документа в "
                    "доступном вам каталоге нет.",
                    "document_id": e.declared_in,
                    "field": e.field,
                    "candidates": list[str](),
                }
            )
            for e in dgraph.dangling
            if e.declared_in == target
        ][:50]
    f = fact("diagnostics", f"Диагностика {target[:80]}", len(diagnostics), [], False)
    body = payload(f, item_id=target, diagnostics=diagnostics)
    return ToolResult("graph_inspect", "diagnostics", "ok", body, fact=f, result_count=len(diagnostics))
