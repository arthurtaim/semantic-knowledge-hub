"""graph_analysis: how the documents of the question are linked — typed relations declared by people and `references`
links (WikiLink / related_ids) SEPARATELY, backlinks, a path between two documents, and what links do not prove.

Focus: documents named by id in the question, the documents the reader chose («@»), otherwise the search hits whose
titles match the question. Reads only through `graph_inspect` / `knowledge_search` (the skill's allowlist, the shared
budget; both compute from the reader's snapshot, a hidden document is absent) and the pinned snapshot. A link is a
graph FACT (its provenance is the tool's system fact); the sentence that shows it — a sentence of the source naming
the target, or of the target naming the source — is a candidate quote the validator re-checks.

M14 (`services["m14"]`, ADR-M14-01): the entities the question names are matched against the reader's own entity
projection (its labels are the vocabulary — no dictionary, no model) and resolved through `graph_inspect resolve`; an
ambiguous label is named with its candidates, never picked. One entity → its declared neighbours and the data flows
derived from them; two → a path in the direction of the data, then the other way, then any connection. Every link keeps
its edge id, declaring documents and eligibility; the engine re-checks them against the reader's CURRENT snapshot.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from app.domain.models import DocumentRecord
from app.errors import ApiError
from app.orchestration.plan import PlannedStep
from app.orchestration.specialists import Candidate, FlowDraft, LinkDraft, PathDraft, StepContext, StepOutput
from app.orchestration.specialists.research import (
    DOC_ID_RE,
    _score,
    best_quotes,
    question_terms,
)
from app.services import graph_ops as ops
from app.services.assistant import MIN_QUOTE_CHARS
from app.services.prepared_text import prepare, prepared
from app.services.quality_review import CONDITIONAL_RE
from app.services.relationship_discovery.extract import NEGATION_RE

MAX_FOCUS = 2
MAX_LINKS = 12
SEARCH_LIMIT = 6
MAX_MENTIONS = 3  # M14: labels of the question resolved against the entity graph
MAX_ENTITIES = 2
MAX_FLOWS = 6


def _affirms(sentence: str) -> bool:
    """A sentence that may stand beside a declared link: neither negated («не зависит», «больше не») nor conditional
    («если», «может») — M14.1 GR-08: a sentence that denies the link is never its quote."""
    return NEGATION_RE.search(sentence) is None and CONDITIONAL_RE.search(sentence) is None


def _mentioning(doc: DocumentRecord, other_id: str) -> str | None:
    """The first affirmative quotable sentence of the document that names `other_id` (M14.1 PF-03: an index of the
    revision's prepared sentences, built once — was a full re-preparation of the document per call)."""
    return prepared(doc).mentioning(other_id, accept=_affirms)


def _names(doc: DocumentRecord, words: set[str]) -> bool:
    """The document names one of the identifiers (as the question's own identifier pattern reads them)."""
    return any(words & set(DOC_ID_RE.findall(text)) for text in (doc.title, *(s.text for s in doc.sections)))


async def _focus(
    ctx: StepContext, out: StepOutput, *, search: bool = True, named_only: bool = False
) -> list[DocumentRecord]:
    """`named_only` (M14): when the question names identifiers that are neither visible documents nor resolved
    entities, a search hit anchors the answer only if it names one of them — an unknown key is said, never swapped for
    a document that merely shares a word with the question."""
    focus: list[DocumentRecord] = []
    unresolved: set[str] = set()
    for word in dict.fromkeys(DOC_ID_RE.findall(ctx.question)):
        doc = ctx.snapshot.get(word)
        if doc is not None:
            focus.append(doc)
            continue
        unresolved.add(word)
        if re.fullmatch(r"[A-Z]+-[A-Z]+-\d{3}", word):
            out.unknowns.append(f"Документ {word} не найден в доступном вам каталоге.")
    for doc in ctx.documents:
        if all(d.id != doc.id for d in focus):
            focus.append(doc)
    if focus or not search:
        return focus[:MAX_FOCUS]
    result = await ctx.call(
        "knowledge_search", {"operation": "search", "query": ctx.question[:300], "limit": SEARCH_LIMIT}
    )
    if result is None:
        out.partial = True
        out.notes.append("Бюджет вызовов исчерпан: документы для связей не выбраны.")
        return []
    if result.outcome != "ok":
        out.notes.append("Поиск по базе недоступен.")
        return []
    hits = [d for i in dict.fromkeys(p.document_id for p in result.passages) if (d := ctx.snapshot.get(i))]
    if named_only and unresolved:
        hits = [d for d in hits if _names(d, unresolved)]
        if not hits:
            words = ", ".join(sorted(unresolved))
            out.unknowns.append(
                f"«{words}» не найдено ни среди документов, ни в графе сущностей, доступных вам; похожие по написанию "
                "документы и сущности не подставляются."
            )
            return []
    terms = question_terms(ctx.question)
    titled = sorted(
        (d for d in hits if _score(d.title, terms) > 0), key=lambda d: -_score(d.title, terms)
    )  # stable: search order among equal title matches
    return titled[:MAX_FOCUS] if titled else hits[:1]


def _link(row: dict[str, object], direction: str) -> LinkDraft:
    via = row.get("declared_via") or row.get("provenance") or []
    return LinkDraft(
        source=str(row.get("from")),
        target=str(row.get("to")),
        relation=str(row.get("relation") or "references"),
        via=[str(v) for v in via] if isinstance(via, list) else [],
        direction=direction,
        status=str(row["status"]) if row.get("status") else None,
    )


def _m14_link(
    edge: dict[str, Any],
    direction: str,
    labels: dict[str, str],
    *,
    path: int | None = None,
    path_id: str | None = None,
) -> LinkDraft:
    """A link from an M14 edge row (`graph_ops.Edge.as_dict`, possibly with `traversal`)."""
    flow = edge.get("flow")
    source, target = str(edge.get("from")), str(edge.get("to"))
    return LinkDraft(
        source=source,
        target=target,
        relation=str(edge.get("predicate") or "references"),
        via=[str(v) for v in edge.get("fields") or []],
        direction=direction,
        graph=str(edge.get("graph") or "document"),
        edge_id=str(edge["edge_id"]) if edge.get("edge_id") else None,
        label=str(edge["label"]) if edge.get("label") else None,
        source_label=labels.get(source),
        target_label=labels.get(target),
        eligibility=str(edge["eligibility"]) if edge.get("eligibility") else None,
        declared_in=[str(d) for d in edge.get("declared_in") or []],
        revisions=[str(r) for r in edge.get("revisions") or []],
        flow=(str(flow["from"]), str(flow["to"])) if isinstance(flow, dict) else None,
        path=path,
        path_id=path_id,
    )


MEANING_RANK = {"data_flow": 0, "dependency": 1, "connected": 2}


def _take_paths(
    out: StepOutput,
    payload: dict[str, Any],
    labels: dict[str, str],
    *,
    asked: tuple[str, str],
    reverse: bool,
) -> int:
    """The paths of one `graph_inspect path` result as typed paths (M14.1 order §9.2), confirmed first, then by meaning
    and length; a path already taken (same id) is not repeated. Returns how many were added."""
    rows = [r for r in payload.get("paths") or [] if isinstance(r, dict) and r.get("path_id")]
    rows.sort(
        key=lambda r: (not r.get("confirmed"), MEANING_RANK.get(str(r.get("meaning")), 3), r.get("length", 0))
    )
    truncation = payload.get("truncation")
    reasons = (
        [str(r) for r in truncation.get("reasons") or []] if isinstance(truncation, dict) else []
    )  # GR-10: a cut list of paths says so (the reason and how many were found)
    total = payload.get("total_paths")
    added = 0
    for row in rows:
        pid = str(row["path_id"])
        if any(p.path_id == pid for p in out.paths):
            continue
        edges = [e for e in row.get("edges") or [] if isinstance(e, dict)]
        number = len(out.paths) + 1
        out.paths.append(
            PathDraft(
                path_id=pid,
                graph=str(row.get("graph") or "document"),
                meaning=str(row.get("meaning") or "connected"),
                asked_from=asked[0],
                asked_to=asked[1],
                reverse=reverse,
                nodes=[str(n) for n in row.get("nodes") or []],
                edge_ids=[str(e.get("edge_id")) for e in edges],
                traversal=[str(e.get("traversal") or "out") for e in edges],
                eligibility=str(row.get("eligibility") or "verified"),
                truncation=reasons,
                found=int(total) if isinstance(total, int) else None,
                shown=len(rows),
            )
        )
        for edge in edges:
            out.links.append(_m14_link(edge, "path", labels, path=number, path_id=pid))
        added += 1
    return added


async def _paths_confirmed_first(
    ctx: StepContext,
    out: StepOutput,
    result: Any,
    args: dict[str, Any],
    labels: dict[str, str],
    *,
    asked: tuple[str, str],
    reverse: bool,
) -> None:
    """M14.1 GR-11 (T11): with drafts included, a short draft path must not hide a longer confirmed one — when the
    widened search found an unconfirmed path, the same search over approved declarations only runs too, and its paths
    come first; the draft paths follow, labelled."""
    rows = [r for r in result.payload.get("paths") or [] if isinstance(r, dict)]
    if args.get("include_unapproved") and any(not r.get("confirmed") for r in rows):
        strict = await ctx.call("graph_inspect", {**args, "include_unapproved": False})
        if strict is not None and strict.outcome == "ok" and strict.payload.get("status") == "found":
            if strict.fact is not None:
                out.facts.append(strict.fact)
            _take_paths(out, strict.payload, labels, asked=asked, reverse=reverse)
    _take_paths(out, result.payload, labels, asked=asked, reverse=reverse)


def _doc_ok(ctx: StepContext) -> ops.DocOk:
    def doc_ok(document_id: str) -> bool:
        return ctx.doc(document_id) is not None

    return doc_ok


def _entity_labels(ctx: StepContext, egraph: Any) -> dict[str, str]:
    """Entity names as the reader's request admits them: a name only a left-out draft gives is never shown."""
    doc_ok = _doc_ok(ctx)
    return {ent_id: ops.display_name(egraph, ent_id, doc_ok) for ent_id in egraph.entities}


def _name_documents(
    ctx: StepContext, egraph: Any, out: StepOutput, labels: dict[str, str], ids: set[str]
) -> None:
    """Record the documents that gave the entity names the output shows (review P2-1): on every entity link and derived
    flow (`named_by`) and, for the names in free text, in `out.names`. A shown key gives no name: it needs none."""
    doc_ok = _doc_ok(ctx)
    named: dict[str, str] = {}
    for ent_id in (
        ids
        | {e for link in out.links if link.graph == "entity" for e in (link.source, link.target)}
        | {e for flow in out.flows for e in (flow.source, flow.via, flow.target)}
    ):
        ent = egraph.entities.get(ent_id)
        lead = ops.name_source(ent) if ent is not None else None
        if (
            ent is not None
            and lead is not None
            and ops.display_name(egraph, ent_id, doc_ok) == ent.canonical_name
        ):
            named[ent_id] = lead.document_id
            out.names.setdefault(labels.get(ent_id, ent.canonical_name), set()).add(lead.document_id)
    for link in out.links:
        if link.graph == "entity":
            link.named_by = sorted({named[e] for e in (link.source, link.target) if e in named})
    for flow in out.flows:
        flow.named_by = sorted({named[e] for e in (flow.source, flow.via, flow.target) if e in named})


def _relation_quote(ctx: StepContext, egraph: Any, link: LinkDraft) -> tuple[str, str] | None:
    """The quote a declaration of the relation carries (an exact span of an eligible declaring document)."""
    for rel in egraph.relations:
        if rel.id != link.edge_id:
            continue
        for ref in rel.evidence:
            if ref.excerpt and len(ref.excerpt) >= MIN_QUOTE_CHARS and ctx.doc(ref.document_id) is not None:
                return ref.document_id, ref.excerpt
    return None


def _admitted(ctx: StepContext) -> frozenset[str]:
    """The edge eligibilities the reader's own request admits: verified always; draft / in-review declarations when
    the reader included drafts; deprecated ones («historical») when they included deprecated documents."""
    return ops.admitted_eligibilities(s.value for s in ctx.tool_context.allowed_statuses)


def _admit(ctx: StepContext, edge: object, admitted: frozenset[str]) -> dict[str, Any] | None:
    """The edge as this reader's request admits it: its label admitted AND declared by at least one document in a status
    the reader included (an edge a draft declares about a deprecated entity is labelled «historical», yet a reader who
    included deprecated documents but not drafts never sees it); `declared_in` keeps only those documents."""
    if not isinstance(edge, dict) or str(edge.get("eligibility") or "verified") not in admitted:
        return None
    declared = [str(d) for d in edge.get("declared_in") or [] if ctx.doc(str(d)) is not None]
    if not declared:
        return None
    return {**edge, "declared_in": declared}


async def _entity_path(ctx: StepContext, out: StepOutput, labels: dict[str, str], a: str, b: str) -> None:
    """A data flow a → b, then b → a, then any connection — and the answer SAYS which one it is (M14.1 GR-01): a flow
    found the other way is named as reverse, a connection found after both flows were searched in full is named as
    connectivity with the statement that no flow was found."""
    name_a, name_b = labels.get(a, a), labels.get(b, b)
    attempts = ((a, b, "flow"), (b, a, "flow"), (a, b, "connected"))
    # the tool bounds the search by the statuses the reader included (review P2-5): an edge only a left-out draft
    # declares never joins a path, so whatever the reader admitted may
    widened = _admitted(ctx) != ops.ELIGIBLE_DEFAULT
    failed = False  # an attempt that did not run to its end (timeout, error): «not checked», never «no path» (P2-7)
    absent: list[str] = []  # the flow directions searched in full without a path
    for n, (x, y, mode) in enumerate(attempts, 1):
        args = {
            "operation": "path",
            "graph": "entity",
            "entity_id": x,
            "target_entity_id": y,
            "mode": mode,
            "include_unapproved": widened,
        }
        result = await ctx.call("graph_inspect", args)
        if result is None:
            out.partial = True
            out.notes.append("Бюджет вызовов исчерпан: путь между сущностями не проверен.")
            return
        if result.outcome != "ok":
            failed = True
            continue
        status = result.payload.get("status")
        decisive = status in ("found", "not_found_within_bounds") or n == len(attempts)
        if decisive and result.fact is not None:
            out.facts.append(result.fact)
        if status == "found":
            await _paths_confirmed_first(ctx, out, result, args, labels, asked=(a, b), reverse=x != a)
            limit = ops.DEFAULT_CAPS.path_length
            if mode == "flow" and x != a and "forward" in absent:
                out.unknowns.append(
                    f"Потока данных из «{name_a}» в «{name_b}» в доступном вам графе сущностей не найдено (до {limit} "
                    f"шагов); найден поток в обратном направлении — из «{name_b}» в «{name_a}»."
                )
            elif mode == "connected" and absent == ["forward", "reverse"]:
                out.unknowns.append(
                    f"Потока данных между «{name_a}» и «{name_b}» в доступном вам графе сущностей не найдено ни в одном "
                    f"направлении (до {limit} шагов); показана только связность — она не означает движения данных."
                )
            return
        if status == "not_found" and mode == "flow":
            absent.append("forward" if x == a else "reverse")
        if status == "not_found_within_bounds":  # T31: a cut search is not «no link»
            out.partial = True
            out.unknowns.append(
                f"Поиск пути между «{name_a}» и «{name_b}» остановлен на пределе обхода: связь в пределах обхода "
                "не найдена, но и её отсутствие не установлено."
            )
            return
    if failed:
        out.partial = True
        out.unknowns.append(
            f"Поиск пути между «{name_a}» и «{name_b}» не завершён: часть проверок не выполнена, отсутствие связи "
            "не установлено."
        )
        return
    out.unknowns.append(
        f"В доступном вам графе сущностей пути между «{name_a}» и «{name_b}» не найдено (до "
        f"{ops.DEFAULT_CAPS.path_length} шагов). Это не значит, что связи нет вне базы SKH."
    )


async def _entity_neighbours(ctx: StepContext, out: StepOutput, labels: dict[str, str], entity: str) -> None:
    result = await ctx.call(
        "graph_inspect",
        {
            "operation": "neighbors",
            "graph": "entity",
            "entity_id": entity,
            "direction": "both",
            "depth": 1,
            "limit": MAX_LINKS,
            "include_unapproved": not ctx.approved_only,  # labelled; narrowed to what the reader admitted below
        },
    )
    if result is None:
        out.partial = True
        out.notes.append("Бюджет вызовов исчерпан: связи сущности не проверены.")
        return
    if result.outcome != "ok":
        return
    admitted = _admitted(ctx)
    returned = list(result.payload.get("edges") or [])
    returned += [
        e
        for f in result.payload.get("derived_flows") or []
        if isinstance(f, dict)
        for e in f.get("edges") or []
    ]
    # the server fact lists every edge it read: with a partial inclusion it would name what the reader left out — the
    # links below carry their own provenance (edge id, declaring documents, revisions)
    if result.fact is not None and all(_admit(ctx, e, admitted) == e for e in returned):
        out.facts.append(result.fact)
    seen: set[str] = set()
    for raw in result.payload.get("edges") or []:
        if (edge := _admit(ctx, raw, admitted)) is not None:
            link = _m14_link(edge, "out" if edge.get("traversal") == "out" else "in", labels)
            seen.add(link.edge_id or "")
            out.links.append(link)
    for flow in (result.payload.get("derived_flows") or [])[:MAX_FLOWS]:
        if not isinstance(flow, dict):
            continue
        checked = [_admit(ctx, e, admitted) for e in flow.get("edges") or []]
        edges = [e for e in checked if e is not None]
        if not edges or len(edges) != len(checked):
            continue
        for edge in edges:  # a derived flow is shown with BOTH of its edges
            if str(edge.get("edge_id")) not in seen:
                seen.add(str(edge.get("edge_id")))
                out.links.append(_m14_link(edge, "flow", labels))
        ends = (str(flow.get("from")), str(flow.get("via")), str(flow.get("to")))
        out.flows.append(
            FlowDraft(
                source=ends[0],
                via=ends[1],
                target=ends[2],
                edge_ids=[str(i) for i in flow.get("edge_ids") or []],
                eligibility=str(flow.get("eligibility") or "verified"),
                labels={e: labels[e] for e in ends if e in labels},
            )
        )
    total = result.payload.get("total_derived_flows")
    if isinstance(total, int) and total > len(out.flows):  # M14.1 GR-15: a cut list of flows says so
        out.partial = True
        more = (
            " или больше: подсчёт остановлен на пределе обхода"
            if result.payload.get("derived_flows_truncated")
            else ""
        )
        out.unknowns.append(
            f"Потоки данных «{labels.get(entity, entity)}»: показаны {len(out.flows)} из {total}{more} выведенных "
            "потоков; остальные не показаны."
        )
    truncation = result.payload.get("truncation")
    if isinstance(truncation, dict) and truncation.get("truncated"):
        out.partial = True
        out.unknowns.append(
            f"Связи «{labels.get(entity, entity)}» показаны не полностью: обход остановлен на пределе "
            f"({', '.join(str(r) for r in truncation.get('reasons') or [])})."
        )
    if not out.links:
        out.unknowns.append(f"У «{labels.get(entity, entity)}» в доступном вам графе сущностей нет связей.")


async def _entities(
    ctx: StepContext, step: PlannedStep, out: StepOutput
) -> Literal["no", "answered", "empty"]:
    """M14: the entities the question names. «answered» when the entity graph answered the question (links, a path, a
    derived flow, or an ambiguity that was named) — the document search is then not needed; «empty» when the entities
    resolved but nothing links them: the documents are searched too (M14.1 GR-14 — a flow described only in text is
    quoted, never left out because the graph has no path); «no» when the graph did not take the question."""
    service = ctx.services.get("entity_graph")
    if not ctx.services.get("m14") or service is None:
        return "no"
    try:  # M14.1 GR-09: a failed rebuild's last healthy projection is an older generation — never stated as current
        egraph = await service.current_for(ctx.snapshot, ctx.generation)
    except ApiError as exc:  # said in the answer itself: the gap is part of what the reader is told
        out.partial = True
        out.unknowns.append(exc.message)
        return "no"  # the documents are searched instead
    # M14.1 GR-07: only the declarations the reader admitted name an entity of the question
    admitted = ops.admitted_labels(egraph, ctx.snapshot, _doc_ok(ctx))
    mentions = ops.mentioned_labels(egraph, ctx.question, limit=MAX_MENTIONS, admitted=admitted)
    if not mentions:
        return "no"
    labels = _entity_labels(ctx, egraph)
    resolved: list[str] = []
    named_ids: set[str] = set()  # every entity a name of the output comes from
    ambiguous = False
    for mention in mentions:
        result = await ctx.call(
            "graph_inspect", {"operation": "resolve", "graph": "entity", "label": mention}
        )
        if result is None:
            out.partial = True
            out.notes.append("Бюджет вызовов исчерпан: сущности вопроса не разрешены.")
            break
        if result.outcome != "ok":
            continue
        if result.fact is not None:
            out.facts.append(result.fact)
        candidates = [c for c in result.payload.get("candidates") or [] if isinstance(c, dict)]
        status = result.payload.get("status")
        if status == "resolved" and candidates:
            entity_id = str(candidates[0].get("entity_id"))
            if entity_id not in resolved:
                resolved.append(entity_id)
        elif status == "ambiguous":
            ambiguous = True
            named_ids.update(str(c.get("entity_id")) for c in candidates[:5])
            names = "; ".join(f"{c.get('name')} ({c.get('key')}, {c.get('kind')})" for c in candidates[:5])
            out.unknowns.append(
                f"«{mention}» неоднозначно — в доступном вам графе сущностей несколько совпадений: {names}. "
                "Сервер не выбирает сам: уточните, о какой сущности речь."
            )
    if len(resolved) >= MAX_ENTITIES:
        await _entity_path(ctx, out, labels, resolved[0], resolved[1])
    elif resolved:
        await _entity_neighbours(ctx, out, labels, resolved[0])
    _name_documents(ctx, egraph, out, labels, named_ids | set(resolved[:MAX_ENTITIES]))
    for n, link in enumerate(out.links[:MAX_LINKS], 1):
        found = _relation_quote(ctx, egraph, link)
        if found is not None and ctx.budget.add_source(found[0]):
            link.candidate_key = f"{step.id}:entity-link:{n}"
            if all(c.quote != found[1] or c.document_id != found[0] for c in out.candidates):
                out.candidates.append(Candidate(link.candidate_key, found[0], found[1], found[1]))
            else:
                link.candidate_key = next(
                    c.key for c in out.candidates if c.quote == found[1] and c.document_id == found[0]
                )
    if ambiguous or out.links or out.paths or out.flows:
        return "answered"
    return "empty" if resolved else "no"


async def graph_analysis(ctx: StepContext, step: PlannedStep) -> StepOutput:
    out = StepOutput()
    m14 = bool(ctx.services.get("m14"))
    state = await _entities(ctx, step, out) if m14 else "no"
    by_entities = state == "answered"
    focus = await _focus(ctx, out, search=not by_entities, named_only=m14)
    if not focus and by_entities:
        return out
    named = set(DOC_ID_RE.findall(ctx.question)) | {d.id for d in ctx.documents}
    if state == "empty" and not any(d.id in named for d in focus):
        # M14.1 GR-14: the entities resolved and nothing links them — the text is the fallback: the documents the search
        # found are QUOTED, never linked to each other (a path between two search hits answers no question asked)
        await _quote_focus(ctx, step, out, focus)
        return out
    if not focus:
        if not out.partial:
            out.unknowns.append(
                "Документы, связи которых нужно объяснить, в доступном вам каталоге не найдены."
            )
        return out
    links: list[LinkDraft] = []
    if len(focus) == 2:
        a, b = focus
        args: dict[str, Any] = {"operation": "path", "document_id": a.id, "target_id": b.id}
        if (
            m14
        ):  # M14.1 GR-06: the path is bounded by the statuses the reader included, as every M14 graph call
            args["include_unapproved"] = _admitted(ctx) != ops.ELIGIBLE_DEFAULT
        result = await ctx.call("graph_inspect", args)
        if result is None:
            out.partial = True
            out.notes.append("Бюджет вызовов исчерпан: путь не проверен.")
        elif result.outcome == "ok":
            if result.fact is not None:
                out.facts.append(result.fact)
            if result.payload.get("path_found") and m14:
                taken = StepOutput()  # typed paths (M14.1 GR-02); their links join the document links below
                await _paths_confirmed_first(ctx, taken, result, args, {}, asked=(a.id, b.id), reverse=False)
                out.facts += taken.facts
                base = len(out.paths)
                for path in taken.paths:
                    out.paths.append(path)
                for link in taken.links:
                    link.path = (link.path or 0) + base
                    links.append(link)
            elif result.payload.get("path_found"):
                links += [_link(e, "path") for e in result.payload.get("edges") or [] if isinstance(e, dict)]
            elif result.payload.get("search_truncated") or result.payload.get("status") == (
                "not_found_within_bounds"
            ):  # T31: a cut search is not «no link»
                out.partial = True
                out.unknowns.append(
                    f"Поиск пути между {a.id} и {b.id} остановлен на пределе обхода: связь не найдена в пределах "
                    "обхода, но и её отсутствие не установлено."
                )
            else:
                out.unknowns.append(
                    f"Связи между {a.id} и {b.id} в доступном графе (до {ops.DEFAULT_CAPS.path_length if m14 else 4} шагов) не найдено."
                )
    else:
        doc = focus[0]
        result = await ctx.call(
            "graph_inspect",
            {"operation": "links", "document_id": doc.id, "direction": "both", "limit": MAX_LINKS},
        )
        if result is None:
            out.partial = True
            out.notes.append("Бюджет вызовов исчерпан: связи не проверены.")
        elif result.outcome == "ok":
            if result.fact is not None:
                out.facts.append(result.fact)
            for row in result.payload.get("links") or []:
                if isinstance(row, dict):
                    links.append(_link(row, str(row.get("direction") or "out")))
            if not links:
                out.unknowns.append(f"У документа {doc.id} в доступном графе нет связей.")
    seen: set[tuple[str, str, str, str]] = set()
    # the first preparation of each revision runs off the event loop (PF-03)
    await prepare(ctx.doc(end) for link in links[:MAX_LINKS] for end in (link.source, link.target))
    for n, link in enumerate(links, 1):
        # an edge shared by two paths belongs to both (M14.1 GR-02): the path is part of the key
        key = (link.path_id or "", link.source, link.target, link.relation)
        if key in seen:
            continue
        seen.add(key)
        if n > MAX_LINKS:  # a path is never cut (its links are bounded by the path caps); only quotes are
            out.links.append(link)
            continue
        quote, quoted_id = None, None
        source, target = ctx.doc(link.source), ctx.doc(link.target)
        if source is not None and (quote := _mentioning(source, link.target)):
            quoted_id = source.id
        elif target is not None and (quote := _mentioning(target, link.source)):
            quoted_id = target.id
        if quote and quoted_id and ctx.budget.add_source(quoted_id):
            link.candidate_key = f"{step.id}:link:{n}"
            out.candidates.append(Candidate(link.candidate_key, quoted_id, quote, quote))
        out.links.append(link)
    await _quote_focus(ctx, step, out, focus)
    return out


async def _quote_focus(
    ctx: StepContext, step: PlannedStep, out: StepOutput, focus: list[DocumentRecord]
) -> None:
    """The best sentence of each focus document for the question (a verified quote candidate)."""
    terms = question_terms(ctx.question)
    for doc in focus:
        eligible = ctx.doc(doc.id)
        if eligible is None or not ctx.budget.add_source(eligible.id):
            continue
        await prepare([eligible], scoring=True)
        for k, quote in enumerate(best_quotes(eligible, terms, 1, named=True), 1):
            if all(c.quote != quote for c in out.candidates):
                out.candidates.append(Candidate(f"{step.id}:{eligible.id}:{k}", eligible.id, quote, quote))
