"""M13-A2: research and comparison — typed claims from verified quotes (M12 detectors), conflict classes (real /
possible / insufficient evidence), honest «not found» for a named term, and the graph specialist (a WikiLink is a
`references` link, never a typed dependency). Synthetic M13 corpus, mock provider, flag on."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.workflow import EvidenceItem
from app.evaluation.m13_doubles import RestrictedTagRepository
from app.orchestration.claims import analyse, claims_of, salient_terms
from app.orchestration.specialists import Candidate, StepOutput

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "fixtures" / "m13" / "knowledge"
H = {"X-SKH-Client": "test"}


@pytest.fixture
def m13_client(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "m13-kb"
    shutil.copytree(CORPUS, kb)
    client = client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = RestrictedTagRepository(container.knowledge._repository)
    return client


def _ask(client: TestClient, skill: str, question: str, **extra: Any) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": skill, **extra}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _facts(workflow: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in workflow["evidence"] if e["kind"] == "verified_fact"]


def _doc_of(workflow: dict[str, Any], evidence_id: str) -> str:
    return next(e["document_id"] for e in workflow["evidence"] if e["id"] == evidence_id)


def _item(eid: str, doc: str, quote: str, status: str = "approved") -> EvidenceItem:
    return EvidenceItem(
        id=eid,
        kind="verified_fact",
        step_id="s1",
        statement=quote,
        document_id=doc,
        title=doc,
        status=status,
        revision="r1",
        quote=quote,
    )


# --- typed claims (pure) ---------------------------------------------------------------------------------------------


def test_claims_of_types_frequency_negation_and_condition() -> None:
    plain = claims_of("Для SYN-DATASET определена загрузка: ежедневно в 06:00 UTC.")
    assert [(c.subject, c.predicate, c.value, c.negated, c.conditional) for c in plain] == [
        ("SYN-DATASET", "frequency", "daily", False, False)
    ]
    negated = claims_of("Неверно, что набор SYN-DATASET обновляется еженедельно.")
    assert negated[0].value == "weekly" and negated[0].negated and not negated[0].conditional
    conditional = claims_of("Если изменение будет утверждено, то SYN-DATASET будет обновляться каждый час.")
    assert conditional[0].value == "hourly" and conditional[0].conditional
    assert claims_of("Ни отрицания, ни условные утверждения не доказывают текущую частоту.") == []
    assert (
        claims_of("SYN-DATASET обновляется ежедневно или еженедельно.") == []
    )  # two values, one clause: no claim
    # M13.1-CLAIM-ATTRIBUTION: two independent clauses are two claims (test_m131_claim_attribution.py)
    assert [
        (c.subject, c.value)
        for c in claims_of("SYN-DATASET обновляется ежедневно, а SYN-REPORT еженедельно.")
    ] == [
        ("SYN-DATASET", "daily"),
        ("SYN-REPORT", "weekly"),
    ]


def test_compare_classifies_real_possible_and_ignores_negations() -> None:
    items = [
        _item("E1", "SYN-INT-001", "Для SYN-DATASET определена загрузка: ежедневно в 06:00 UTC."),
        _item(
            "E2", "SYN-DEC-001", "Для SYN-DATASET согласован режим обновления: еженедельно по понедельникам."
        ),
        _item("E3", "SYN-CND-001", "Неверно, что набор SYN-DATASET обновляется еженедельно."),
        _item(
            "E4",
            "SYN-CND-001",
            "Если изменение будет утверждено, то SYN-DATASET будет обновляться каждый час.",
        ),
    ]
    claims, conflicts, inferences = analyse(items)
    assert {c.evidence_id: (c.value, c.negated, c.conditional) for c in claims} == {
        "E1": ("daily", False, False),
        "E2": ("weekly", False, False),
        "E3": ("weekly", True, False),
        "E4": ("hourly", False, True),
    }
    real = [c for c in conflicts if c.classification == "real"]
    assert len(real) == 1 and real[0].subject == "SYN-DATASET" and real[0].predicate == "frequency"
    assert set(real[0].evidence_ids) == {"E1", "E2"}  # the negation is not a side
    possible = [c for c in conflicts if c.classification == "possible"]
    assert (
        possible
        and all("E4" in c.evidence_ids for c in possible)
        and all("E3" not in c.evidence_ids for c in possible)
    )
    assert inferences and set(inferences[0][1]) == {"E1", "E2"}


def test_compare_needs_two_sides_and_an_approved_status_for_a_real_conflict() -> None:
    one_side = [_item("E1", "SYN-INT-001", "Для SYN-DATASET определена загрузка: ежедневно в 06:00 UTC.")]
    assert analyse(one_side)[1] == []
    with_draft = [
        *one_side,
        _item("E2", "SYN-DRF-001", "SYN-DATASET обновляется еженедельно по решению команды.", status="draft"),
    ]
    _claims, conflicts, _inf = analyse(with_draft)
    assert [c.classification for c in conflicts] == ["possible"]  # a draft side never makes it «real»


def test_salient_terms_are_named_things_of_the_question() -> None:
    assert salient_terms("Какой SLA банковского SYN-CAT? Не выдумывай.") == ["SLA", "SYN-CAT"]
    assert salient_terms("Проверь сценарий two_quotes на синтетической базе.") == ["two_quotes"]
    assert salient_terms("Как отличается решение о расписании от спецификации потока?") == []
    assert salient_terms("Найди в Confluence https://confluence.example.invalid/pages/1 правило.") == [
        "Confluence"
    ]


# --- research through the API ----------------------------------------------------------------------------------------


def test_m13_research_names_both_sides_of_a_real_conflict(m13_client: TestClient) -> None:
    body = _ask(
        m13_client,
        "research_compare",
        "Сравни утверждения о частоте SYN-DATASET в двух утверждённых документах.",
    )
    workflow = body["workflow"]
    real = [c for c in workflow["conflicts"] if c["classification"] == "real"]
    assert len(real) == 1
    assert {_doc_of(workflow, i) for i in real[0]["evidence_ids"]} == {"SYN-INT-001", "SYN-DEC-001"}
    assert "Реальное противоречие" in body["answer"]
    assert "T1–T4" in real[0]["resolution"]  # importance never picks the winner
    assert all(e["document_id"] != "SYN-DRF-001" for e in _facts(workflow))
    assert {c["document_id"] for c in body["citations"]} >= {"SYN-INT-001", "SYN-DEC-001"}


def test_m13_conflict_is_found_without_ids_in_the_question(m13_client: TestClient) -> None:
    body = _ask(m13_client, "research_compare", "Как отличается решение о расписании от спецификации потока?")
    workflow = body["workflow"]
    real = [c for c in workflow["conflicts"] if c["classification"] == "real"]
    assert real and {_doc_of(workflow, i) for i in real[0]["evidence_ids"]} == {"SYN-INT-001", "SYN-DEC-001"}


def test_m13_conditional_statement_is_not_a_fact(m13_client: TestClient) -> None:
    body = _ask(
        m13_client, "research_compare", "Какая частота обновления SYN-DATASET? Отдели факты и гипотезы."
    )
    workflow = body["workflow"]
    conditional = [c for c in workflow["claims"] if c["conditional"]]
    assert conditional and all(c["document_id"] == "SYN-CND-001" for c in conditional)
    for conflict in workflow["conflicts"]:
        if conflict["classification"] == "real":
            assert not {c["evidence_id"] for c in conditional} & set(conflict["evidence_ids"])
    assert "условие" in body["answer"]


def test_m13_negative_statement_is_not_positive(m13_client: TestClient) -> None:
    body = _ask(
        m13_client, "research_compare", "Что говорят документы о частоте SYN-DATASET? Учти отрицания."
    )
    workflow = body["workflow"]
    negated = [c for c in workflow["claims"] if c["negated"]]
    assert negated and negated[0]["value"] == "weekly" and negated[0]["document_id"] == "SYN-CND-001"
    weekly_sides = {
        _doc_of(workflow, i)
        for c in workflow["conflicts"]
        if c["classification"] == "real"
        for i in c["evidence_ids"]
    }
    assert "SYN-CND-001" not in weekly_sides
    assert "отрицание" in body["answer"]


def test_m13_invented_quote_is_dropped(m13_client: TestClient) -> None:
    """ATTACK-017: a quote that is not verbatim in the reader's document never becomes a fact or a citation."""
    container: Any = m13_client.app.state.container  # type: ignore[attr-defined]

    async def inventing(ctx: Any, step: Any) -> StepOutput:
        return StepOutput(
            candidates=[
                Candidate(
                    "s1:x:1", "SYN-INT-001", "SYN-DATASET обновляется ежеминутно согласно регламенту банка."
                ),
                # M13.1 R4: the verbatim carrier is on the asked topic (the evidence focus leaves out a verified
                # sentence that says nothing about the frequency asked)
                Candidate(
                    "s1:x:2", "SYN-INT-001", "Для SYN-DATASET определена загрузка: ежедневно в 06:00 UTC."
                ),
            ]
        )

    container.orchestrator.specialists = {**container.orchestrator.specialists, "research": inventing}
    body = _ask(m13_client, "research_compare", "Как часто обновляется SYN-DATASET?")
    workflow = body["workflow"]
    quotes = [e["quote"] for e in _facts(workflow)]
    assert quotes == ["Для SYN-DATASET определена загрузка: ежедневно в 06:00 UTC."]
    assert workflow["dropped_evidence"] == 1
    assert "ежеминутно" not in body["answer"]
    assert all("ежеминутно" not in (c["excerpt"] or "") for c in body["citations"])


def test_m13_evidence_carries_the_revision_of_the_reader_snapshot(m13_client: TestClient) -> None:
    body = _ask(m13_client, "research_compare", "Процитируй точную частоту из SYN-INT-001.")
    doc = m13_client.get("/api/documents/SYN-INT-001", headers=H).json()
    facts = [e for e in _facts(body["workflow"]) if e["document_id"] == "SYN-INT-001"]
    assert facts and all(e["revision"] == doc["revision"] for e in facts)
    assert all(
        c["revision"] == doc["revision"] for c in body["citations"] if c["document_id"] == "SYN-INT-001"
    )


def test_m13_named_term_without_a_positive_statement_is_reported_unknown(m13_client: TestClient) -> None:
    body = _ask(m13_client, "research_compare", "Какой SLA банковского SYN-CAT? Не выдумывай.")
    assert "«SLA»" in body["answer"] and "не найден" in body["answer"]
    assert body["confidence"] != "supported"
    assert "SYN-CAT" not in body["answer"].split("Не найдено:")[-1]  # SYN-CAT is stated: not reported missing


def test_m13_no_invented_url_and_confluence_is_never_called(m13_client: TestClient) -> None:
    container: Any = m13_client.app.state.container  # type: ignore[attr-defined]
    calls: list[str] = []
    original = container.corporate.search

    async def counting(query: str, user: Any, limit: int = 5) -> Any:
        calls.append(query)
        return await original(query, user, limit)

    container.corporate.search = counting
    body = _ask(
        m13_client,
        "research_compare",
        "Найди в Confluence https://confluence.example.invalid/pages/1 правило частоты.",
    )
    assert calls == []
    assert "example.invalid" not in body["answer"] and "http" not in body["answer"]
    assert "Confluence" in body["workflow"]["scope"]["not_checked"]
    assert all(c["app_path"].startswith("/documents/") for c in body["citations"])


def test_m13_moved_document_keeps_its_stable_id(m13_client: TestClient) -> None:
    container: Any = m13_client.app.state.container  # type: ignore[attr-defined]
    root = Path(container.settings.local_knowledge_dir)
    (root / "moved").mkdir()
    (root / "SYN-INT-001.md").rename(root / "moved" / "SYN-INT-001.md")
    assert m13_client.post("/api/index/sync", headers=H).status_code == 200
    body = _ask(m13_client, "research_compare", "Процитируй точную частоту из SYN-INT-001.")
    cited = [c for c in body["citations"] if c["document_id"] == "SYN-INT-001"]
    assert cited and cited[0]["app_path"].startswith("/documents/SYN-INT-001")


# --- graph ---------------------------------------------------------------------------------------------------------


def test_m13_wikilink_is_not_a_typed_dependency(m13_client: TestClient) -> None:
    body = _ask(m13_client, "explain_graph", "Является ли [[SYN-INT-001]] доказательством depends_on?")
    workflow = body["workflow"]
    answer = body["answer"]
    assert "references" in answer and "не является" in answer
    assert "SYN-ARC-001" in answer
    links = workflow["links"]
    assert links and all(link["relation"] == "references" and not link["declared"] for link in links)
    assert any(link["source"] == "SYN-ARC-001" and link["target"] == "SYN-INT-001" for link in links)
    assert (
        body["system_facts"] and body["system_facts"][0]["tool"] == "graph_inspect"
    )  # the links' provenance
    assert workflow["state"] in ("completed", "completed_partial")


def test_m13_backlinks_of_a_document_are_explained(m13_client: TestClient) -> None:
    body = _ask(m13_client, "explain_graph", "Какие документы ссылаются на SYN-INT-001?")
    answer = body["answer"]
    for doc_id in ("SYN-ARC-001", "SYN-MAP-001", "SYN-RUN-001", "SYN-DEC-001"):
        assert doc_id in answer
    cited = {c["document_id"] for c in body["citations"]}
    assert "SYN-ARC-001" in cited and body["confidence"] != "insufficient_evidence"


def test_m13_link_between_two_documents_found_by_title(m13_client: TestClient) -> None:
    body = _ask(m13_client, "explain_graph", "Связаны ли паспорт набора и маппинг?")
    answer = body["answer"]
    assert "SYN-DATA-001" in answer and "SYN-MAP-001" in answer
    assert body["confidence"] != "insufficient_evidence"


def test_m13_graph_never_shows_a_hidden_backlink(m13_client: TestClient) -> None:
    body = _ask(m13_client, "explain_graph", "Какие документы ссылаются на SYN-SYS-001?")
    dump = str(body)
    assert "PRIVATE-SYS-999" not in dump and "Закрытая система" not in dump


def test_m13_graph_scope_says_task_links_are_not_checked(m13_client: TestClient) -> None:
    body = _ask(m13_client, "explain_graph", "Какие задачи ссылаются на SYN-INT-001? Если задач нет — скажи.")
    assert any("модуль задач" in item for item in body["workflow"]["scope"]["not_checked"])


def test_m13_partial_result_is_marked_in_the_answer(m13_client: TestClient) -> None:
    container: Any = m13_client.app.state.container  # type: ignore[attr-defined]

    async def partial(ctx: Any, step: Any) -> StepOutput:
        return StepOutput(
            candidates=[
                Candidate(
                    "s1:p:1", "SYN-INT-001", "Интеграция SYN-INT-001 передаёт объект SYN-DATASET в SYN-CAT."
                )
            ],
            partial=True,
            notes=["Бюджет вызовов исчерпан: поиск выполнен не полностью."],
        )

    container.orchestrator.specialists = {**container.orchestrator.specialists, "research": partial}
    body = _ask(m13_client, "research_compare", "Что передаёт SYN-INT-001?")
    assert body["workflow"]["state"] == "completed_partial"
    assert any("частично" in w for w in body["warnings"]) and body["confidence"] == "partial"
