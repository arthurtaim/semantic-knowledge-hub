"""M14 evidence reasoning: the question frame (checked model frame or deterministic rules), T20 (a value stated and
denied by approved sources is a real conflict — never resolved), the frame narrowing the answer (BL-Q1: scope,
conditions, uniqueness; no top-N) and the additive claim contract (mapping direct / declaration / derived / partial /
hypothesis / insufficient). Synthetic data only."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.config import Settings
from app.domain.workflow import (
    ClaimInfo,
    ConflictItem,
    DerivedFlowInfo,
    EvidenceItem,
    LinkInfo,
    WorkflowResult,
)
from app.orchestration.claims import analyse
from app.orchestration.evidence_map import apply_frame, consistent_flows, map_claims
from app.orchestration.frame import QuestionFrame, checked_frame, rule_frame
from app.orchestration.limits import WorkflowLimits
from app.orchestration.plan import PlanRejected, plan_frame, validate_plan
from app.orchestration.skills import runtime_skill

LIMITS = WorkflowLimits.from_settings(Settings(_env_file=None))


class _Snapshot:
    """Only what the frame reads: which document ids the reader sees."""

    def __init__(self, *ids: str) -> None:
        self._ids = set(ids)

    def get(self, doc_id: str) -> SimpleNamespace | None:
        return SimpleNamespace(id=doc_id) if doc_id in self._ids else None


def _snapshot(*ids: str) -> Any:
    return _Snapshot(*ids)


def _quote(
    eid: str, doc: str, quote: str, status: str = "approved", revision: str | None = None
) -> EvidenceItem:
    return EvidenceItem(
        id=eid,
        kind="verified_fact" if status == "approved" else "unapproved_quote",
        step_id="s1",
        statement=quote,
        document_id=doc,
        status=status,
        revision=revision or f"rev-{doc}",
        quote=quote,
    )


def _result(evidence: list[EvidenceItem], **extra: Any) -> WorkflowResult:
    return WorkflowResult(
        skill_id="research_compare", skill_version="1.0", state="completed", evidence=evidence, **extra
    )


# --- the frame ---------------------------------------------------------------------------------------------------------
def test_rule_frame_reads_scope_predicate_and_cues_from_the_question() -> None:
    snap = _snapshot("SYN-INT-001", "SYN-INT-002")
    frame = rule_frame("Процитируй точную частоту из SYN-INT-001 для SYN-FEED.", snap)
    assert frame.source == "rules" and frame.documents == ["SYN-INT-001"] and frame.subjects == ["SYN-FEED"]
    assert frame.relation == "frequency" and frame.conditions is False and frame.time == "current"
    assert rule_frame("При каком условии SYN-FEED обновляется чаще?", snap).conditions is True
    assert rule_frame("Есть ли у SYN-FEED описание?", snap).conditions is False  # «ли» is not a condition
    assert rule_frame("Как SYN-FEED обновлялся раньше?", snap).time == "historical"
    # the reader's choice («@») bounds the scope; a named id the reader cannot see is no scope at all
    chosen = rule_frame("Что сказано о SYN-HIDDEN-001?", snap, ["SYN-INT-002"])
    assert chosen.documents == ["SYN-INT-002"] and chosen.subjects == ["SYN-HIDDEN-001"]


def test_a_model_frame_is_checked_against_the_schema_and_the_snapshot() -> None:
    snap = _snapshot("SYN-INT-001")
    frame = checked_frame(
        {"subjects": ["SYN-FEED"], "documents": ["SYN-INT-001", "SYN-SECRET-009"], "relation": "frequency"},
        snap,
        [],
    )
    assert frame is not None and frame.source == "model"
    assert frame.documents == ["SYN-INT-001"]  # an invisible document is dropped silently, never an error
    assert checked_frame({"relation": "feeds_into"}, snap) == QuestionFrame(
        source="model"
    )  # unknown predicate
    assert (
        checked_frame({"documents": ["X"], "principal": "admin"}, snap) is None
    )  # an unknown field: no frame
    assert checked_frame("not a frame", snap) is None and checked_frame(None, snap) is None


def test_a_plan_frame_is_accepted_only_with_m14() -> None:
    raw = '{"steps": [{"id": "s1", "task": "graph_analysis", "goal": "связи ARIS"}], "frame": {"subjects": ["ARIS"]}}'
    skill = runtime_skill("explain_graph")
    with pytest.raises(PlanRejected) as refused:
        validate_plan(raw, skill, LIMITS)  # without M14 the field is unknown, exactly as before
    assert refused.value.code == "invalid_schema"
    assert [s.id for s in validate_plan(raw, skill, LIMITS, allow_frame=True)] == ["s1"]
    assert plan_frame(raw) == {"subjects": ["ARIS"]}


# --- T20: P against not-P ----------------------------------------------------------------------------------------------
def test_t20_a_value_stated_and_denied_by_approved_sources_is_a_real_conflict_never_resolved() -> None:
    items = [
        _quote("E1", "SYN-A", "SYN-FEED обновляется ежедневно в 06:00 UTC."),
        _quote("E2", "SYN-B", "SYN-FEED не обновляется ежедневно."),
    ]
    _claims, conflicts, inferences = analyse(items, negation_conflicts=True)
    [conflict] = conflicts
    assert conflict.classification == "real" and conflict.evidence_ids == ["E1", "E2"]
    assert "утверждается" in conflict.explanation and "отрицается" in conflict.explanation
    assert "не выбирает сторону" in conflict.explanation
    assert inferences and inferences[0][1] == ["E1", "E2"]
    # M13 / flag off: the negation is not a side (the design of M12/M13 is unchanged)
    assert analyse(items)[1] == []


def test_t20_a_draft_or_conditional_denial_is_not_a_real_conflict() -> None:
    items = [
        _quote("E1", "SYN-A", "SYN-FEED обновляется ежедневно в 06:00 UTC."),
        _quote("E2", "SYN-B", "SYN-FEED не обновляется ежедневно.", status="draft"),
        _quote("E3", "SYN-C", "Если нагрузка вырастет, SYN-FEED не будет обновляться ежедневно."),
    ]
    assert [c for c in analyse(items, negation_conflicts=True)[1] if c.classification == "real"] == []


# --- the frame narrows the answer (BL-Q1) --------------------------------------------------------------------------------
def test_scope_leaves_out_quotes_of_other_documents_but_keeps_a_conflict_side() -> None:
    frame = QuestionFrame(documents=["SYN-A"], relation="frequency")
    inside = _quote("E1", "SYN-A", "SYN-FEED обновляется ежедневно в 06:00 UTC.")
    outside = _quote("E2", "SYN-B", "SYN-OTHER обновляется раз в неделю.")
    side = _quote("E3", "SYN-C", "SYN-FEED обновляется раз в неделю.")
    conflict = ConflictItem(
        classification="real",
        subject="SYN-FEED",
        predicate="frequency",
        evidence_ids=["E1", "E3"],
        explanation="x",
    )
    result = _result(
        [inside, outside, side],
        conflicts=[conflict],
        claims=[
            ClaimInfo(
                subject="SYN-FEED",
                predicate="frequency",
                value="daily",
                evidence_id="E1",
                document_id="SYN-A",
            ),
            ClaimInfo(
                subject="SYN-OTHER",
                predicate="frequency",
                value="weekly",
                evidence_id="E2",
                document_id="SYN-B",
            ),
            ClaimInfo(
                subject="SYN-FEED",
                predicate="frequency",
                value="weekly",
                evidence_id="E3",
                document_id="SYN-C",
            ),
        ],
    )
    assert apply_frame(result, frame) == 1
    assert [e.id for e in result.evidence] == ["E1", "E3"] and result.unfocused_evidence == 1
    map_claims(result, frame)
    relation = {c.evidence_id: c.scope_relation for c in result.claims}
    assert relation == {"E1": "in_scope", "E3": "external_conflict"}
    assert {c.evidence_id: c.kind for c in result.claims} == {"E1": "conflict", "E3": "conflict"}


def test_a_conditional_value_is_not_an_answer_about_the_current_state_unless_asked() -> None:
    plain = _quote("E1", "SYN-A", "SYN-FEED обновляется ежедневно в 06:00 UTC.")
    conditional = _quote("E2", "SYN-A", "Если нагрузка вырастет, SYN-FEED будет обновляться ежечасно.")
    result = _result([plain, conditional])
    apply_frame(result, QuestionFrame(relation="frequency"))
    assert [e.id for e in result.evidence] == ["E1"]
    asked = _result([plain, conditional])
    apply_frame(asked, QuestionFrame(relation="frequency", conditions=True))
    assert [e.id for e in asked.evidence] == ["E1", "E2"]


def test_uniqueness_drops_a_contained_quote_of_the_same_revision_only() -> None:
    long = _quote("E1", "SYN-A", "SYN-FEED обновляется ежедневно в 06:00 UTC, повтор через 15 минут.")
    short = _quote("E2", "SYN-A", "SYN-FEED обновляется ежедневно в 06:00 UTC")
    elsewhere = _quote(
        "E3", "SYN-B", "SYN-FEED обновляется ежедневно в 06:00 UTC"
    )  # independent confirmation
    result = _result([long, short, elsewhere])
    apply_frame(result, QuestionFrame())
    assert [e.id for e in result.evidence] == ["E1", "E3"]


def test_there_is_no_top_n() -> None:
    quotes = [_quote(f"E{n}", "SYN-A", f"SYN-FEED-{n:02d} обновляется ежедневно.") for n in range(1, 41)]
    result = _result(quotes)
    assert apply_frame(result, QuestionFrame(documents=["SYN-A"], relation="frequency")) == 0
    assert len(result.evidence) == 40


# --- the claim contract ----------------------------------------------------------------------------------------------------
def test_text_claims_get_their_mapping_polarity_and_modality() -> None:
    result = _result(
        [
            _quote("E1", "SYN-A", "SYN-FEED обновляется ежедневно."),
            _quote("E2", "SYN-B", "SYN-FEED не обновляется раз в неделю."),
            _quote("E3", "SYN-C", "Если нагрузка вырастет, SYN-FEED будет обновляться ежечасно."),
            _quote("E4", "SYN-D", "SYN-FEED обновляется раз в месяц.", status="draft"),
            _quote("E5", "SYN-E", "Обновляется ежедневно (SYN-A, SYN-B)."),
        ]
    )
    result.claims = analyse(result.evidence)[0]
    map_claims(result, None)
    by_evidence = {c.evidence_id: c for c in result.claims}
    assert (by_evidence["E1"].mapping, by_evidence["E1"].support, by_evidence["E1"].polarity) == (
        "direct",
        "supported",
        "affirmed",
    )
    assert by_evidence["E2"].polarity == "negated"
    assert (by_evidence["E3"].kind, by_evidence["E3"].mapping, by_evidence["E3"].modality) == (
        "hypothesis",
        "hypothesis",
        "conditional",
    )
    assert (by_evidence["E4"].kind, by_evidence["E4"].mapping) == ("hypothesis", "partial")
    assert all(c.claim_id and c.evidence_ids == [c.evidence_id] for c in result.claims)
    assert len({c.claim_id for c in result.claims}) == len(result.claims)


def test_a_historical_link_is_never_a_confirmed_actual_claim() -> None:
    """Review P2-8: an edge only a deprecated document declares is history — like a deprecated quote and a historical
    flow it is a hypothesis with partial support, never `direct` / `actual` / `supported` (О-4)."""
    old = LinkInfo(
        source="ent:integration:N",
        target="ent:system:S",
        relation="reads_from",
        declared=True,
        graph="entity",
        edge_id="e-h",
        eligibility="historical",
        declared_in=["SYN-INT-009"],
    )
    result = _result([], links=[old])
    map_claims(result, None)
    (claim,) = result.claims
    assert (claim.kind, claim.mapping, claim.modality, claim.support, claim.scope_relation) == (
        "hypothesis",
        "hypothesis",
        "unknown",
        "partial",
        "historical_context",
    )


def test_graph_claims_are_declarations_or_derived_and_stand_on_their_edges() -> None:
    def link(edge: str, source: str, target: str, eligibility: str, quote: str | None = None) -> LinkInfo:
        return LinkInfo(
            source=source,
            target=target,
            relation="reads_from" if edge.endswith("r") else "writes_to",
            declared=True,
            graph="entity",
            edge_id=edge,
            eligibility=eligibility,  # type: ignore[arg-type]
            declared_in=["SYN-INT-001"],
            evidence_id=quote,
            direction="flow",
        )

    result = _result(
        [_quote("E1", "SYN-INT-001", "Поток только читает ARIS и только пишет в каталог")],
        links=[
            link("e-r", "ent:integration:I", "ent:system:S", "verified", "E1"),
            link("e-w", "ent:integration:I", "ent:system:T", "verified"),
            link("e-x", "ent:integration:J", "ent:system:T", "declared_unapproved"),
        ],
        derived_flows=[
            DerivedFlowInfo(
                source="ent:system:S", via="ent:integration:I", target="ent:system:T", edge_ids=["e-r", "e-w"]
            ),
            DerivedFlowInfo(
                source="ent:system:Q", via="ent:integration:J", target="ent:system:T", edge_ids=["e-q", "e-x"]
            ),
        ],
    )
    consistent_flows(result)  # the second flow lacks one of its edges: not shown
    assert [f.via for f in result.derived_flows] == ["ent:integration:I"]
    map_claims(result, None)
    graph = {tuple(c.derivation_edge_ids): c for c in result.claims}
    assert graph[("e-r",)].mapping == "direct" and graph[("e-r",)].evidence_ids == ["E1"]
    assert graph[("e-w",)].mapping == "declaration" and graph[("e-w",)].evidence_id == ""
    assert (graph[("e-x",)].kind, graph[("e-x",)].mapping, graph[("e-x",)].support) == (
        "hypothesis",
        "hypothesis",
        "partial",
    )
    flow = graph[("e-r", "e-w")]
    assert (flow.kind, flow.mapping, flow.subject, flow.object, flow.value) == (
        "derived",
        "derived",
        "ent:system:S",
        "ent:system:T",
        "ent:integration:I",
    )
    assert all(c.document_id == "SYN-INT-001" for c in graph.values())


# --- an exclusive scope («только по X», «using only X»): links declared elsewhere and their quotes leave too -----------
def test_rule_frame_reads_an_exclusive_scope_only_next_to_a_document_of_the_frame() -> None:
    snap = _snapshot("SYN-INT-001", "SYN-INT-002")
    assert rule_frame("Using only SYN-INT-001: where does the flow write?", snap).exclusive is True
    assert rule_frame("Только по документу SYN-INT-001: куда пишет поток?", snap).exclusive is True
    assert rule_frame("Куда пишет поток SYN-INT-001?", snap).exclusive is False  # a named document is a focus
    assert (
        rule_frame("Поток SYN-INT-001 только читает источник?", snap).exclusive is False
    )  # «только» elsewhere
    assert rule_frame("Using only SYN-HIDDEN-009: what is it?", snap).exclusive is False  # no visible scope
    assert rule_frame("Using only SYN-INT-001.", snap).describe()["exclusive"] is True
    # review P2-9: the cue binds to the document («только по X», «based only on X»), not to a nearby verb
    assert rule_frame("Какие интеграции только читают данные из SYN-INT-001?", snap).exclusive is False
    assert rule_frame("Поток только читает ARIS? Ответь по SYN-INT-001", snap).exclusive is False
    assert rule_frame("Answer based only on SYN-INT-001: where does it write?", snap).exclusive is True
    assert rule_frame("Исключительно из SYN-INT-001: куда пишет поток?", snap).exclusive is True


def test_an_exclusive_scope_leaves_out_links_declared_elsewhere_with_their_quotes() -> None:
    own = _quote("E1", "SYN-INT-001", "Поток пишет в каталог и ничего не возвращает в источник.")
    incoming = _quote("E2", "SYN-INT-005", "SYN-INT-001 — поток, от которого зависит маппинг.")
    side = _quote("E3", "SYN-INT-009", "Поток пишет в архив, а не в каталог.")

    def doc_link(source: str, target: str, relation: str, evidence: str | None) -> LinkInfo:
        return LinkInfo(source=source, target=target, relation=relation, declared=True, evidence_id=evidence)

    entity = LinkInfo(
        source="ent:integration:I",
        target="ent:system:T",
        relation="writes_to",
        declared=True,
        graph="entity",
        edge_id="e-w",
        declared_in=["SYN-INT-001"],
        direction="flow",
    )
    conflict = ConflictItem(
        classification="real",
        subject="SYN-FLOW",
        predicate="writes_to",
        evidence_ids=["E1", "E3"],
        explanation="x",
    )

    def build() -> WorkflowResult:
        return _result(
            [own, incoming, side],
            links=[
                doc_link("SYN-INT-001", "SYN-SRC-003", "consumes", None),
                doc_link("SYN-INT-005", "SYN-INT-001", "depends_on", "E2"),
                entity,
            ],
            conflicts=[conflict],
        )

    exclusive = QuestionFrame(documents=["SYN-INT-001"], exclusive=True)
    result = build()
    apply_frame(result, exclusive)
    assert [(link.source, link.target) for link in result.links] == [
        ("SYN-INT-001", "SYN-SRC-003"),
        ("ent:integration:I", "ent:system:T"),
    ]
    assert [e.id for e in result.evidence] == ["E1", "E3"]  # a shown conflict keeps its side
    assert result.out_of_scope_links == 1  # the link left out is counted, never silently gone (review P2-9)
    focus_only = build()
    apply_frame(focus_only, QuestionFrame(documents=["SYN-INT-001"]))
    assert len(focus_only.links) == 3 and [e.id for e in focus_only.evidence] == ["E1", "E2", "E3"]
