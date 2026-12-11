"""M14 evidence reasoning (ADR-M14-01 §2.7–2.8): the question frame narrows what the answer shows (BL-Q1), and every
claim gets its mapping to evidence — additively, only with M14 on.

`apply_frame` LEAVES OUT quotes (it never edits or adds one), after `focus.apply_focus`:
- scope: an explicit frame of documents (named in the question, chosen by the reader, or named by the model's frame and
  checked against the snapshot) bounds the direct answer — a quote of another document stays only as a side of a
  conflict that is shown (its claim is marked `external_conflict`) or as the support of a link / gap / outline / premise;
  an EXCLUSIVE scope («только по X», «using only X») also leaves out the links declared outside it (a document link is
  declared by its source document, an entity link by `declared_in`) with the quotes that only supported them;
- conditions: when the question asks a typed predicate and not about conditions, a quote whose every claim about that
  predicate is conditional is not an answer about the current state — it stays only as a side of a shown conflict;
- uniqueness: a quote contained in another shown quote of the same document and revision adds nothing — left out
  (independent confirmations in OTHER documents stay; the many-to-many between claims and evidence is kept).
There is no top-N: nothing is cut by rank.

`map_claims` fills the claim contract: id, kind, polarity, modality, mapping (direct / declaration / derived / partial /
hypothesis / insufficient), support, scope relation, evidence ids and — for a graph claim — the edges it stands on.
A graph link is a claim of its declaration (`declaration`; `direct` when a verified quote shows it); a derived data flow
is a `derived` claim backed by both of its edges. Status (approved / draft …) and «Актуальность» stay separate fields.
"""

from __future__ import annotations

from app.domain.workflow import QUOTE_KINDS, ClaimInfo, LinkInfo, WorkflowResult
from app.orchestration.claims import claims_of
from app.orchestration.frame import FREQUENCY_ASPECT, QuestionFrame


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def _used(result: WorkflowResult) -> set[str]:
    """Evidence a shown conclusion stands on: conflict sides, gaps, links, outline sections, inference premises."""
    used = {i for c in result.conflicts for i in c.evidence_ids}
    used |= {i for g in result.gaps for i in g.evidence_ids}
    used |= {link.evidence_id for link in result.links if link.evidence_id}
    if result.outline is not None:
        used |= {i for s in result.outline.sections for i in s.evidence_ids}
    used |= {p for e in result.evidence if e.kind == "inference" for p in e.premises}
    return used


def exclude_documents(result: WorkflowResult, excluded: set[str]) -> None:
    """M14.1 ER-01 (order §10.1): a document the reader excluded is used in NO form — not quoted (even as a conflict
    side), not a link end or declaration, not a step of a path (the path goes whole), not a premise, gap or outline
    support. The steps never fetched it; this is the safety net over what reached the result anyway."""
    if not excluded:
        return
    dropped = {e.id for e in result.evidence if e.document_id in excluded}
    dropped |= {e.id for e in result.evidence if e.kind == "inference" and set(e.premises) & dropped}
    links = []
    for link in result.links:
        declared = [d for d in link.declared_in if d not in excluded]
        ends = {link.source, link.target}
        if (link.declared_in and not declared) or (link.graph != "entity" and ends & excluded):
            continue
        link.declared_in = declared
        if link.evidence_id in dropped:
            link.evidence_id = None
        links.append(link)
    kept = {id(link) for link in links}
    gone = {link.path_id for link in result.links if link.path_id and id(link) not in kept}
    result.links = [link for link in links if not (link.path_id and link.path_id in gone)]
    result.paths = [path for path in result.paths if path.path_id not in gone]
    result.evidence = [e for e in result.evidence if e.id not in dropped]
    result.conflicts = [c for c in result.conflicts if not set(c.evidence_ids) & dropped]
    result.gaps = [
        g for g in result.gaps if g.document_id not in excluded and not set(g.evidence_ids) & dropped
    ]
    result.claims = [
        c for c in result.claims if c.evidence_id not in dropped and c.document_id not in excluded
    ]
    if result.outline is not None:
        for section in result.outline.sections:
            section.evidence_ids = [i for i in section.evidence_ids if i not in dropped]


def apply_frame(result: WorkflowResult, frame: QuestionFrame) -> int:
    """Leaves out the quotes outside the frame; returns how many (added to `unfocused_evidence`). An exclusive scope
    («только по X») also leaves out the links declared outside it — and so the quotes that only supported them; a
    shown conflict keeps its sides. A document the reader excluded goes first, in every form (ER-01)."""
    exclude_documents(result, set(frame.excluded))
    scope = set(frame.documents)
    if frame.exclusive and scope:

        def declared_inside(link: LinkInfo) -> bool:
            return bool(scope & (set(link.declared_in) if link.graph == "entity" else {link.source}))

        # a path is one unit (M14.1 GR-03): one edge declared outside the frame takes the whole path out
        outside = {link.path_id for link in result.links if link.path_id and not declared_inside(link)}
        inside = [
            link
            for link in result.links
            if declared_inside(link) and not (link.path_id and link.path_id in outside)
        ]
        result.out_of_scope_links += len(result.links) - len(inside)
        result.links = inside
        result.paths = [path for path in result.paths if path.path_id not in outside]
    used = _used(result)
    quotes = [e for e in result.evidence if e.kind in QUOTE_KINDS and e.quote]
    drop: set[str] = set()
    for e in quotes:
        if e.id in used:
            continue
        if scope and e.document_id not in scope:
            drop.add(e.id)
            continue
        if frame.relation and not frame.conditions:
            typed = [c for c in claims_of(e.quote or "") if c.predicate == frame.relation]
            if typed and all(c.conditional for c in typed):
                drop.add(e.id)
    kept = [e for e in quotes if e.id not in drop]
    for e in kept:
        if e.id in used:
            continue
        text = _norm(e.quote or "")
        for other in kept:
            if (
                other.id != e.id
                and other.id not in drop
                and other.document_id == e.document_id
                and other.revision == e.revision
                and len(text) < len(other.quote or "")
                and text in _norm(other.quote or "")
            ):
                drop.add(e.id)
                break
    if drop:
        result.evidence = [e for e in result.evidence if e.id not in drop]
        result.claims = [c for c in result.claims if c.evidence_id not in drop]
        result.unfocused_evidence += len(drop)
    return len(drop)


def consistent_flows(result: WorkflowResult) -> None:
    """A derived flow is shown only with BOTH of its edges (focus may have left a link out)."""
    shown = {link.edge_id for link in result.links if link.edge_id}
    result.derived_flows = [f for f in result.derived_flows if f.edge_ids and set(f.edge_ids) <= shown]


def _other_context(claim: ClaimInfo, frame: QuestionFrame) -> bool:
    """The claim states another environment, or a plan, than the one the question asks about (ER-04), or an aspect
    the question does not ask about (ER-08)."""
    if frame.environment == "production" and claim.environment == "test":
        return True
    if frame.environment == "test" and claim.environment == "production":
        return True
    if frame.time == "current" and claim.time == "planned":
        return True
    # ER-08: the question asks about other aspects (retention, owner): a stated frequency answers none of them
    return bool(frame.aspects) and claim.predicate == "frequency" and FREQUENCY_ASPECT not in frame.aspects


def map_claims(result: WorkflowResult, frame: QuestionFrame | None) -> None:
    """The M14 claim contract on the text claims, plus one claim per graph link and per derived flow."""
    by_id = {e.id: e for e in result.evidence}
    real_sides = {i for c in result.conflicts if c.classification == "real" for i in c.evidence_ids}
    sides = {i for c in result.conflicts for i in c.evidence_ids}
    unverified_sides = {
        i for c in result.conflicts if c.classification == "insufficient_evidence" for i in c.evidence_ids
    }
    scope = set(frame.documents) if frame is not None else set()
    n = 0
    for claim in result.claims:
        n += 1
        item = by_id.get(claim.evidence_id)
        status = item.status if item is not None else None
        claim.claim_id = f"C{n}"
        claim.evidence_ids = [claim.evidence_id] if claim.evidence_id else []
        claim.polarity = "negated" if claim.negated else "affirmed"
        # M14.1 ER-04: the past is historical, a plan is planned — never the current state
        claim.modality = (
            "conditional"
            if claim.conditional
            else "historical"
            if claim.time == "historical"
            else "planned"
            if claim.time == "planned"
            else "actual"
        )
        if claim.subject is None:
            claim.kind, claim.mapping, claim.support = "uncertainty", "partial", "partial"
        elif claim.conditional:
            claim.kind, claim.mapping, claim.support = "hypothesis", "hypothesis", "partial"
        elif status != "approved":
            claim.kind, claim.mapping, claim.support = "hypothesis", "partial", "partial"
        else:
            claim.kind, claim.mapping, claim.support = "direct", "direct", "supported"
        if claim.evidence_id in unverified_sides:
            claim.mapping, claim.support = "insufficient", "unsupported"
        if claim.evidence_id in real_sides:
            claim.kind = "conflict"
        if status == "deprecated" or (
            claim.time == "historical" and (frame is None or frame.time != "historical")
        ):
            claim.scope_relation = "historical_context"
        elif scope and claim.document_id not in scope:
            # ER-11: outside the explicit frame — a conflict side shown with it, or a link's support: never in scope
            claim.scope_relation = "external_conflict" if claim.evidence_id in sides else "out_of_scope"
        elif frame is not None and _other_context(claim, frame):
            claim.scope_relation = "out_of_scope"
        else:
            claim.scope_relation = "in_scope"
    for link in result.links:
        if link.edge_id is None:
            continue
        n += 1
        quoted = bool(link.evidence_id)
        # a draft's declaration and a deprecated (historical) one are never a confirmed current fact (О-4, review P2-8)
        unapproved = link.eligibility in ("declared_unapproved", "historical")
        result.claims.append(
            ClaimInfo(
                subject=link.source,
                predicate=link.relation,
                object=link.target,
                evidence_id=link.evidence_id or "",
                document_id=link.declared_in[0] if link.declared_in else "",
                claim_id=f"C{n}",
                kind="hypothesis" if unapproved else "direct",
                polarity="affirmed",
                modality="unknown" if unapproved else "actual",
                # an entity link's quote IS its declaration's excerpt; a document link stands on its YAML declaration
                # and the quoted sentence only names the other document — context, never the support (M14.1 GR-08)
                mapping="hypothesis"
                if unapproved
                else "direct"
                if quoted and link.graph == "entity"
                else "declaration",
                support="partial" if unapproved else "supported",
                scope_relation="historical_context" if link.eligibility == "historical" else "in_scope",
                evidence_ids=[link.evidence_id] if link.evidence_id else [],
                derivation_edge_ids=[link.edge_id],
            )
        )
    for flow in result.derived_flows:
        n += 1
        edges = [link for link in result.links if link.edge_id in flow.edge_ids]
        quotes = list(dict.fromkeys(link.evidence_id for link in edges if link.evidence_id))
        verified = flow.eligibility == "verified"
        result.claims.append(
            ClaimInfo(
                subject=flow.source,
                predicate="data_flow",
                value=flow.via,
                object=flow.target,
                evidence_id=quotes[0] if quotes else "",
                document_id=edges[0].declared_in[0] if edges and edges[0].declared_in else "",
                claim_id=f"C{n}",
                kind="derived",
                polarity="affirmed",
                modality="actual" if verified else "unknown",
                mapping="derived" if verified else "hypothesis",
                support="supported" if verified else "partial",
                scope_relation="historical_context" if flow.eligibility == "historical" else "in_scope",
                evidence_ids=quotes,
                derivation_edge_ids=list(flow.edge_ids),
            )
        )
