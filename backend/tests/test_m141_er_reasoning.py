"""M14.1 §10 — Semantic Intelligence & Evidence Reasoning (ER-01, ER-03, ER-04, ER-05, ER-08, ER-09, ER-10, ER-11).

The question frame drives retrieval, not only a post-filter: an excluded source is used in no form, a data direction
narrows the entity graph, the time / environment / quantifier of a statement decides whether two statements are
comparable, an asked aspect that nothing covers is said (in Russian and in English questions), and the graph specialist
chooses `entity_documents` / `evidence_lookup` when the question asks for them — with reason codes in the trace.
Synthetic data only (SYNE-* documents in a temporary copy of the demo base)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.models import SystemFact
from app.domain.workflow import ClaimInfo, EvidenceItem, LinkInfo, WorkflowResult
from app.orchestration.claims import analyse, claims_of, salient_terms
from app.orchestration.engine import _fact_stands_on
from app.orchestration.evidence_map import apply_frame, exclude_documents, map_claims
from app.orchestration.frame import (
    FREQUENCY_ASPECT,
    QuestionFrame,
    asked_aspects,
    canonical_aspects,
    checked_frame,
    question_direction,
    question_excluded,
    question_goal,
    rule_frame,
)
from app.orchestration.specialists import StepContext
from tests.conftest import FIXTURES_DIR

H = {"X-SKH-Client": "test"}


def _doc(kb: Path, doc_id: str, title: str, body: str, *, extra: str = "") -> None:
    (kb / "er").mkdir(exist_ok=True)
    (kb / "er" / f"{doc_id}.md").write_text(
        f'---\nid: {doc_id}\ntitle: "{title}"\ntype: integration\nstatus: approved\nowner: er-team\nversion: "1.0"\n'
        f"synthetic: true\nreviewed_at: 2026-11-01\nupdated_at: 2026-11-01\ntags: [er]\n{extra}---\n\n# {title}\n\n"
        f"{body}\n",
        encoding="utf-8",
    )


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "er-knowledge"
    shutil.copytree(FIXTURES_DIR, root)
    # ER-01: three statements of the same subject; one of them the question excludes
    _doc(
        root,
        "SYNE-INT-801",
        "Поток SYN-FEEDX: регламент А",
        "## Назначение\n\nSYN-FEEDX обновляется ежедневно в 06:00 UTC по регламенту А.",
    )
    _doc(
        root,
        "SYNE-INT-802",
        "Поток SYN-FEEDX: регламент Б",
        "## Назначение\n\nSYN-FEEDX обновляется ежедневно, данные доступны к 07:00 по регламенту Б.",
    )
    _doc(
        root,
        "SYNE-INT-803",
        "Поток SYN-FEEDX: регламент В",
        "## Назначение\n\nЗагрузка SYN-FEEDX выполняется ежедневно по регламенту В.",
    )
    # ER-01 insufficiency: only the excluded document says anything about SYN-SOLO
    _doc(
        root,
        "SYNE-INT-821",
        "Поток SYN-SOLO",
        "## Назначение\n\nSYN-SOLO обновляется еженедельно по понедельникам в 03:00.",
    )
    # ER-04 / ER-05: the same subject in four contexts — none of them conflicts with another
    _doc(
        root,
        "SYNE-INT-811",
        "SYN-FEEDY: история",
        "## Назначение\n\nДо 2024 года SYN-FEEDY обновлялся ежедневно по старому регламенту.",
    )
    _doc(
        root,
        "SYNE-INT-812",
        "SYN-FEEDY: текущий регламент",
        "## Назначение\n\nSYN-FEEDY обновляется ежечасно по текущему регламенту.",
    )
    _doc(
        root,
        "SYNE-INT-813",
        "SYN-FEEDY: план миграции",
        "## Назначение\n\nС 2027 года SYN-FEEDY будет обновляться еженедельно после миграции.",
    )
    _doc(
        root,
        "SYNE-INT-814",
        "SYN-FEEDY: тестовый контур",
        "## Назначение\n\nВ тестовой среде SYN-FEEDY обновляется ежемесячно для проверки регламента.",
    )
    # ER-09: a relation declared in metadata only (no quote): its support is a structured declaration
    _doc(
        root,
        "SYNE-INT-841",
        "Поток Сверка остатков",
        "## Назначение\n\nПоток сверяет остатки по складам раз в сутки.",
        extra=(
            "entities:\n  - key: INT-SYNE-RECON\n    kind: integration\n    name: Сверка остатков\n"
            "entity_relations:\n  - subject: INT-SYNE-RECON\n    predicate: reads_from\n    object: SYS-ARIS\n"
        ),
    )
    return root


@pytest.fixture
def er_client(client_factory: Callable[..., TestClient], kb: Path) -> TestClient:
    return client_factory(
        local_knowledge_dir=kb,
        m13_orchestration_enabled=True,
        m14_graph_evidence_enabled=True,
        entity_graph_enabled=True,
    )


def _ask(client: TestClient, question: str, skill: str = "research_compare") -> dict[str, Any]:
    response = client.post("/api/assistant/ask", json={"question": question, "skill_id": skill}, headers=H)
    assert response.status_code == 200, response.text
    return dict(response.json())


def _cited_docs(body: dict[str, Any]) -> set[str]:
    workflow = body["workflow"]
    return {e["document_id"] for e in workflow["evidence"] if e.get("document_id")} | {
        c["document_id"] for c in body["citations"]
    }


def _reasons(body: dict[str, Any]) -> set[str]:
    return {r for s in body["workflow"]["trace"]["steps"] for r in s.get("reasons") or []}


class _Snap:
    def __init__(self, *ids: str) -> None:
        self._ids = set(ids)

    def get(self, doc_id: str) -> SimpleNamespace | None:
        return SimpleNamespace(id=doc_id) if doc_id in self._ids else None


# --- ER-01: an excluded source is never the scope, and is used in no form -------------------------------------------------
@pytest.mark.parametrize(
    ("question", "excluded", "documents"),
    [
        ("Какие документы, кроме SYNE-INT-801, указывают частоту SYN-FEEDX?", ["SYNE-INT-801"], []),
        (
            "Не используя SYNE-INT-801 и SYNE-INT-802, скажи: как часто обновляется SYN-FEEDX?",
            ["SYNE-INT-801", "SYNE-INT-802"],
            [],
        ),
        ("How often is SYN-FEEDX updated, except for SYNE-INT-801?", ["SYNE-INT-801"], []),
        (
            "Как часто обновляется SYN-FEEDX согласно SYNE-INT-802, но без учёта SYNE-INT-801?",
            ["SYNE-INT-801"],
            ["SYNE-INT-802"],
        ),
    ],
)
def test_er01_rules_read_the_exclusion_and_never_make_it_the_scope(
    question: str, excluded: list[str], documents: list[str]
) -> None:
    snap: Any = _Snap("SYNE-INT-801", "SYNE-INT-802", "SYNE-INT-803")
    frame = rule_frame(question, snap)
    assert frame.excluded == excluded
    assert frame.documents == documents
    assert not set(frame.focus) & set(excluded)
    assert question_excluded(question, snap) == frozenset(excluded)


def test_er01_a_model_frame_that_scopes_an_excluded_document_is_corrected_by_the_question() -> None:
    snap: Any = _Snap("SYNE-INT-801", "SYNE-INT-802")
    question = "Какие документы, кроме SYNE-INT-801, указывают частоту SYN-FEEDX?"
    model = checked_frame({"subjects": ["SYN-FEEDX"], "documents": ["SYNE-INT-801"]}, snap)
    assert model is not None and model.documents == ["SYNE-INT-801"]
    frame = model.with_question(question, snap)
    assert frame.documents == [] and frame.excluded == ["SYNE-INT-801"]


def test_er01_the_excluded_document_is_neither_quoted_nor_a_side_nor_named_as_evidence(
    er_client: TestClient,
) -> None:
    body = _ask(er_client, "Какие документы, кроме SYNE-INT-801, указывают частоту обновления SYN-FEEDX?")
    workflow = body["workflow"]
    assert "SYNE-INT-801" not in _cited_docs(body)
    assert {"SYNE-INT-802", "SYNE-INT-803"} <= _cited_docs(body)
    assert all(c["document_id"] != "SYNE-INT-801" for c in workflow["claims"])
    assert all("SYNE-INT-801" not in c["explanation"] for c in workflow["conflicts"])
    assert "06:00 UTC по регламенту А" not in body["answer"]  # its content, in no form
    assert workflow["frame"]["excluded"] == 1 and workflow["frame"]["documents"] == 0
    assert "Не использовались по вашему запросу: SYNE-INT-801." in body["warnings"]
    assert "excluded_sources" in _reasons(body)


def test_er01_when_only_the_excluded_source_answers_the_answer_says_permitted_evidence_is_insufficient(
    er_client: TestClient,
) -> None:
    body = _ask(er_client, "Не используя SYNE-INT-821, скажи: как часто обновляется SYN-SOLO?")
    assert "SYNE-INT-821" not in _cited_docs(body)
    assert "еженедельно по понедельникам" not in body["answer"]
    assert "Разрешённых доказательств недостаточно" in body["answer"]
    assert body["confidence"] != "supported"


def test_er01_the_safety_net_drops_every_form_of_an_excluded_source() -> None:
    quote = EvidenceItem(
        id="E1",
        kind="verified_fact",
        step_id="s1",
        statement="x",
        document_id="D-EX",
        status="approved",
        revision="r1",
        quote="SYN-X обновляется ежедневно по регламенту.",
    )
    kept = quote.model_copy(
        update={"id": "E2", "document_id": "D-OK", "quote": "SYN-X обновляется ежечасно."}
    )
    link_ex = LinkInfo(
        source="a",
        target="b",
        relation="reads_from",
        declared=True,
        graph="entity",
        declared_in=["D-EX"],
        edge_id="e1",
    )
    link_ok = LinkInfo(
        source="a",
        target="c",
        relation="reads_from",
        declared=True,
        graph="entity",
        declared_in=["D-OK", "D-EX"],
        edge_id="e2",
    )
    claim = ClaimInfo(
        subject="SYN-X", predicate="frequency", value="daily", evidence_id="E1", document_id="D-EX"
    )
    result = WorkflowResult(
        skill_id="research_compare",
        skill_version="1",
        state="completed",
        evidence=[quote, kept],
        links=[link_ex, link_ok],
        claims=[claim],
    )
    exclude_documents(result, {"D-EX"})
    assert [e.id for e in result.evidence] == ["E2"]
    assert [link.edge_id for link in result.links] == ["e2"] and result.links[0].declared_in == ["D-OK"]
    assert result.claims == []


def test_er01_a_step_never_reads_an_excluded_document() -> None:
    """The first layer: `StepContext.doc` (every specialist reads documents through it) returns nothing for it."""
    docs = {d: SimpleNamespace(id=d, status="approved") for d in ("D-EX", "D-OK")}
    ctx = StepContext(
        user=None,
        request=None,
        question="",
        documents=(),
        snapshot=SimpleNamespace(get=docs.get),  # type: ignore[arg-type]
        tool_context=SimpleNamespace(allowed_statuses={"approved"}),
        executor=None,
        budget=None,  # type: ignore[arg-type]
        limits=None,
        services={},
        frame=SimpleNamespace(excluded=["D-EX"]),  # type: ignore[arg-type]
    )
    assert ctx.doc("D-EX") is None and ctx.visible_ineligible("D-EX") is None
    assert ctx.doc("D-OK") is docs["D-OK"]


def test_er01_the_frame_drops_what_reached_the_result_anyway() -> None:
    """The second layer: whatever a step put in the result about an excluded document goes before the answer."""
    quote = EvidenceItem(
        id="E1",
        kind="verified_fact",
        step_id="s1",
        statement="x",
        document_id="D-EX",
        status="approved",
        revision="r1",
        quote="SYN-X обновляется ежедневно по регламенту.",
    )
    result = WorkflowResult(
        skill_id="research_compare", skill_version="1", state="completed", evidence=[quote]
    )
    apply_frame(result, QuestionFrame(source="rules", excluded=["D-EX"]))
    assert result.evidence == []


def test_er01_a_server_fact_counted_over_an_excluded_source_is_not_shown() -> None:
    def fact(**extra: Any) -> SystemFact:
        return SystemFact(
            ref="F1",
            tool="graph_inspect",
            operation="neighbors",
            label="Окрестность",
            source="skh_entity_graph",
            as_of=datetime.now(UTC),
            **extra,
        )

    assert _fact_stands_on(fact(depends_on=["D-EX"]), frozenset({"D-EX"}))
    assert _fact_stands_on(fact(named_by=["D-EX"]), frozenset({"D-EX"}))
    assert _fact_stands_on(fact(depends_any=[["D-OK", "D-EX"]]), frozenset({"D-EX"}))
    assert not _fact_stands_on(fact(depends_on=["D-OK"]), frozenset({"D-EX"}))
    assert not _fact_stands_on(fact(depends_on=["D-EX"]), frozenset())


# --- ER-03: the data direction of the question narrows the entity graph ---------------------------------------------------
@pytest.mark.parametrize(
    ("question", "way"),
    [
        ("Кто отправляет данные в Data Catalog?", "to"),
        ("Откуда Data Catalog получает данные?", "to"),
        ("Куда Data Catalog отправляет данные?", "from"),
        ("Кто потребители данных ARIS?", "from"),
        ("Who sends data to the Data Catalog?", "to"),
        ("Where does ARIS send its data?", "from"),
        ("Как связаны ARIS и Data Catalog?", "any"),
    ],
)
def test_er03_rules_read_the_data_direction(question: str, way: str) -> None:
    assert question_direction(question) == way


@pytest.mark.parametrize(
    ("question", "way"),
    [
        ("Какие документы ссылаются на SEM-001?", "to"),
        ("Кто ссылается на регламент выгрузки?", "to"),
        ("Which documents link to SEM-001?", "to"),
        ("На какие документы ссылается SEM-001?", "from"),
        ("На что ссылается регламент выгрузки?", "from"),
        ("What does SEM-001 refer to?", "from"),
        ("Как связаны SEM-001 и SEM-002?", "any"),
    ],
)
def test_t07_rules_read_the_direction_of_a_reference_question(question: str, way: str) -> None:
    """M14.1 T07: «кто ссылается на X» asks for the references INTO X; «на что ссылается X» for X's own."""
    assert question_direction(question) == way


def test_er03_in_and_out_questions_give_different_links(er_client: TestClient) -> None:
    into = _ask(er_client, "Кто отправляет данные в Data Catalog?", "explain_graph")
    out_of = _ask(er_client, "Куда Data Catalog отправляет данные?", "explain_graph")
    links_in = {(link["source"], link["relation"], link["target"]) for link in into["workflow"]["links"]}
    assert ("ent:integration:INT-CATIA-CAT", "writes_to", "ent:system:SYS-CAT") in links_in
    assert all(f["target"] == "ent:system:SYS-CAT" for f in into["workflow"]["derived_flows"])
    assert out_of["workflow"]["links"] == [] and out_of["workflow"]["derived_flows"] == []
    assert "Потоков данных из «Data Catalog» в доступном вам графе сущностей не найдено." in out_of["answer"]
    assert "direction_filter" in _reasons(into) and "direction_filter" in _reasons(out_of)


def test_er03_a_model_frame_direction_drives_the_graph_call(er_client: TestClient) -> None:
    provider: Any = er_client.app.state.container.assistant.provider  # type: ignore[attr-defined]
    provider.supports_workflow_planning = True

    async def plan(request: Any, *, max_chars: int) -> str:
        frame = {"subjects": ["Data Catalog"], "direction": "from", "time": "current"}
        steps = [{"id": "s1", "task": "graph_analysis", "goal": "связи Data Catalog"}]
        return json.dumps({"steps": steps, "frame": frame}, ensure_ascii=False)

    provider.plan_workflow = plan
    try:
        body = _ask(er_client, "Кто отправляет данные в Data Catalog?", "explain_graph")
    finally:
        provider.supports_workflow_planning = False
        del provider.plan_workflow
    assert body["workflow"]["frame"]["source"] == "model" and body["workflow"]["frame"]["direction"] == "from"
    assert body["workflow"]["links"] == []  # the model's «from» was used: nothing leaves the catalog


# --- ER-04 / ER-05: statements in different contexts are not a conflict ---------------------------------------------------
def _item(eid: str, doc: str, quote: str) -> EvidenceItem:
    return EvidenceItem(
        id=eid,
        kind="verified_fact",
        step_id="s1",
        statement=quote,
        document_id=doc,
        status="approved",
        revision=f"r-{doc}",
        quote=quote,
    )


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("SYN-Q обновляется ежечасно.", "До 2024 года SYN-Q обновлялся ежедневно."),  # current vs historical
        (
            "SYN-Q обновляется ежечасно.",
            "С 2027 года SYN-Q будет обновляться еженедельно.",
        ),  # current vs planned
        (
            "SYN-Q обновляется ежечасно.",
            "В тестовой среде SYN-Q обновляется ежемесячно.",
        ),  # production vs test
        ("SYN-Q обновляется ежечасно.", "Не все выгрузки SYN-Q обновляются ежедневно."),  # a quantified part
        (
            "SYN-Q is updated hourly.",
            "SYN-Q will be updated weekly after the migration.",
        ),  # EN: current vs planned
    ],
)
def test_er05_values_in_different_contexts_are_never_a_real_conflict(first: str, second: str) -> None:
    _claims, conflicts, _ = analyse([_item("E1", "D-1", first), _item("E2", "D-2", second)])
    assert [c for c in conflicts if c.classification == "real"] == []


def test_er05_the_same_context_still_conflicts() -> None:
    _claims, conflicts, _ = analyse(
        [
            _item("E1", "D-1", "SYN-Q обновляется ежечасно в рабочем контуре."),
            _item("E2", "D-2", "SYN-Q обновляется ежедневно."),  # no environment named: the production one
        ]
    )
    assert [c.classification for c in conflicts] == ["real"]


def test_er04_claims_carry_history_plan_and_environment_and_leave_the_current_answer(
    er_client: TestClient,
) -> None:
    body = _ask(er_client, "Как часто сейчас обновляется SYN-FEEDY в рабочем контуре?")
    workflow = body["workflow"]
    assert [c for c in workflow["conflicts"] if c["classification"] == "real"] == []
    by_doc = {c["document_id"]: c for c in workflow["claims"]}
    assert (by_doc["SYNE-INT-812"]["modality"], by_doc["SYNE-INT-812"]["scope_relation"]) == (
        "actual",
        "in_scope",
    )
    assert (by_doc["SYNE-INT-811"]["modality"], by_doc["SYNE-INT-811"]["scope_relation"]) == (
        "historical",
        "historical_context",
    )
    assert (by_doc["SYNE-INT-813"]["modality"], by_doc["SYNE-INT-813"]["scope_relation"]) == (
        "planned",
        "out_of_scope",
    )
    assert by_doc["SYNE-INT-814"]["scope_relation"] == "out_of_scope"  # the test environment


# --- ER-10: negation, rejection and cancellation ------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("sentence", "negated", "conditional"),
    [
        ("Неверно, что SYN-R не обновляется ежедневно.", False, False),  # a denial of a denial affirms
        ("Решение обновлять SYN-R ежечасно отклонено.", False, True),  # rejected: a hypothesis, never a fact
        ("Ежедневное обновление SYN-R отменили.", True, False),  # cancelled: denied
        ("Если изменение будет утверждено, то SYN-R будет обновляться каждый час.", False, True),
    ],
)
def test_er10_the_frame_of_a_statement_is_read(sentence: str, negated: bool, conditional: bool) -> None:
    claims = claims_of(sentence)
    assert claims and (claims[0].negated, claims[0].conditional) == (negated, conditional)


def test_er10_a_conditional_future_is_a_possible_side_of_the_current_state_not_a_plan() -> None:
    claims = claims_of("Если изменение будет утверждено, то SYN-R будет обновляться каждый час.")
    assert claims[0].time == "current"
    assert claims_of("SYN-R будет обновляться каждый час.")[0].time == "planned"


# --- ER-11: outside the explicit scope ------------------------------------------------------------------------------------
def test_er11_a_claim_outside_the_explicit_scope_is_never_in_scope() -> None:
    snap: Any = _Snap("SYNE-DOC-001", "SYNE-DOC-002", "SYNE-DOC-003")
    frame = rule_frame("Как часто обновляется SYN-Q согласно SYNE-DOC-001?", snap)
    assert frame.documents == ["SYNE-DOC-001"]
    items = [
        _item("E1", "SYNE-DOC-001", "SYN-Q обновляется ежечасно."),
        _item("E2", "SYNE-DOC-002", "SYN-Q обновляется ежедневно."),
        _item("E3", "SYNE-DOC-003", "Набор SYN-Q обновляется ежечасно."),
    ]
    claims, conflicts, _ = analyse(items)
    result = WorkflowResult(
        skill_id="research_compare",
        skill_version="1",
        state="completed",
        evidence=items,
        claims=claims,
        conflicts=conflicts,
    )
    map_claims(result, frame)
    scope = {c.document_id: c.scope_relation for c in result.claims}
    assert scope["SYNE-DOC-001"] == "in_scope"
    assert scope["SYNE-DOC-002"] == "external_conflict"  # a side of the conflict with the scoped statement
    assert scope["SYNE-DOC-003"] == "out_of_scope"


# --- ER-08: the asked aspect, in either language ---------------------------------------------------------------------------
def test_er08_aspects_are_read_in_both_languages_and_function_words_are_never_terms() -> None:
    assert asked_aspects("Какой срок хранения данных у SYN-FEEDY?") == ["срок хранения"]
    assert asked_aspects("What is the retention period of SYN-FEEDY?") == ["срок хранения"]
    assert asked_aspects("Who is the owner of SYN-FEEDY?") == ["владелец"]
    assert asked_aspects("Как часто обновляется SYN-FEEDY?") == [FREQUENCY_ASPECT]
    assert canonical_aspects(["update frequency", "период хранения данных"]) == [
        FREQUENCY_ASPECT,
        "срок хранения",
    ]
    assert salient_terms("What is the retention period of SYN-FEEDY?") == ["retention", "SYN-FEEDY"]


@pytest.mark.parametrize(
    "question",
    ["Какой срок хранения данных у SYN-FEEDY?", "What is the retention period of SYN-FEEDY?"],
)
def test_er08_a_missing_aspect_is_said_and_off_aspect_values_are_not_the_answer(
    er_client: TestClient, question: str
) -> None:
    body = _ask(er_client, question)
    assert "В найденных документах нет сведений по аспекту «срок хранения» для SYN-FEEDY." in body["answer"]
    assert "«What»" not in body["answer"]
    assert all(
        c["scope_relation"] != "in_scope" for c in body["workflow"]["claims"] if c["predicate"] == "frequency"
    )
    assert "aspect_search" in _reasons(body)  # one more search, because the aspect was not covered
    assert body["confidence"] != "supported"


def test_er08_a_covered_aspect_needs_no_extra_search(er_client: TestClient) -> None:
    body = _ask(er_client, "Как часто обновляется SYN-FEEDY?")
    assert "aspect_search" not in _reasons(body)
    assert "нет сведений по аспекту" not in body["answer"]


# --- ER-09: the graph specialist chooses its operations by the question --------------------------------------------------
@pytest.mark.parametrize(
    ("question", "goal"),
    [
        ("В каких документах описан Data Catalog?", "documents"),
        ("Which documents describe the Data Catalog?", "documents"),
        ("На чём основана связь CATIA и Data Catalog?", "evidence"),
        ("What supports the link between ARIS and the Data Catalog?", "evidence"),
        ("Сравни частоту SYN-A и SYN-B", "compare"),
        ("Кто отправляет данные в Data Catalog?", "other"),
    ],
)
def test_er09_rules_read_the_goal(question: str, goal: str) -> None:
    assert question_goal(question) == goal


def test_er09_a_documents_question_calls_entity_documents(er_client: TestClient) -> None:
    body = _ask(er_client, "В каких документах описан Data Catalog?", "explain_graph")
    assert "entity_documents" in _reasons(body)
    facts = [f for f in body["system_facts"] if f["operation"] == "entity_documents"]
    assert facts and facts[0]["value"] >= 1


def test_er09_a_support_question_looks_up_a_link_declared_without_a_quote(er_client: TestClient) -> None:
    body = _ask(er_client, "На чём основана связь Сверка остатков и ARIS?", "explain_graph")
    assert "evidence_lookup" in _reasons(body)
    assert "дословной цитаты нет — она объявлена структурированно в метаданных SYNE-INT-841" in body["answer"]
    assert "SYNE-INT-841" not in {c["document_id"] for c in body["citations"]}  # never presented as a quote


def test_er09_a_declaration_span_with_inline_markup_is_still_quoted(er_client: TestClient) -> None:
    """The span of a relation's quote is cut from the markdown source («(`SYS-CATIA`)»); the section text has no
    backticks — the link is quoted in the form the validator finds, not left without its quote."""
    body = _ask(er_client, "На чём основана связь CATIA и Data Catalog?", "explain_graph")
    quotes = [e["quote"] for e in body["workflow"]["evidence"] if e["kind"] == "verified_fact"]
    assert "из условного источника CATIA (SYS-CATIA) в Data Catalog" in quotes
    writes = [c for c in body["workflow"]["claims"] if c["predicate"] == "writes_to"]
    assert writes and all(c["evidence_ids"] for c in writes)
