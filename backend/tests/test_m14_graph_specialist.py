"""M14 graph specialist in the orchestrator (explain_graph): entities named in the question are matched against the
reader's own entity projection (data, not a dictionary) and resolved through `graph_inspect resolve` (ambiguity is
said, never picked); one entity → its neighbourhood and derived data flows, two → a flow / connected path. Every link
carries its edge id, declaring documents and eligibility, and is re-checked against the reader's CURRENT snapshot
before the answer: a declaration lost during the workflow takes its links, flows and graph facts with it (T33).

Synthetic base only (fixtures/knowledge, 83 documents); mock provider, no network."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.models import UserContext
from app.orchestration.specialists import StepOutput

H = {"X-SKH-Client": "test"}


class HidingRepository:
    """ACL double: the documents in `hidden` vanish from every later snapshot (a revocation the reader cannot see)."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.source = inner.source
        self.hidden: set[str] = set()

    async def snapshot(self, user: UserContext) -> KnowledgeSnapshot:
        snap: KnowledgeSnapshot = await self._inner.snapshot(user)
        if not self.hidden:
            return snap
        docs = {k: d for k, d in snap.documents.items() if d.id not in self.hidden}
        return KnowledgeSnapshot(
            version=f"{snap.version}:-{','.join(sorted(self.hidden))}",
            documents=docs,
            issues=snap.issues,
            duplicates=snap.duplicates,
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _client(factory: Callable[..., TestClient], kb: Path, *, m14: bool) -> TestClient:
    client = factory(
        local_knowledge_dir=kb,
        m13_orchestration_enabled=True,
        m14_graph_evidence_enabled=m14,
        entity_graph_enabled=True,
    )
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = HidingRepository(container.knowledge._repository)
    return client


@pytest.fixture
def m14_client(client_factory: Callable[..., TestClient], full_workspace: Path) -> TestClient:
    return _client(client_factory, full_workspace, m14=True)


def _ask(client: TestClient, question: str) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": "explain_graph"}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _container(client: TestClient) -> Any:
    return client.app.state.container  # type: ignore[attr-defined]


# --- one entity: neighbourhood and derived flows (T06, T11) -------------------------------------------------------------
def test_t06_one_entity_gives_its_declared_neighbours_and_two_derived_flows(m14_client: TestClient) -> None:
    body = _ask(m14_client, "Кто отправляет данные в Data Catalog?")
    workflow = body["workflow"]
    links = workflow["links"]
    assert links and all(link["graph"] == "entity" for link in links)
    assert all(link["edge_id"] and link["declared_in"] and link["eligibility"] for link in links)
    flows = {(f["source"], f["via"], f["target"]) for f in workflow["derived_flows"]}
    assert flows == {
        ("ent:system:SYS-ARIS", "ent:integration:INT-ARIS-CAT", "ent:system:SYS-CAT"),
        ("ent:system:SYS-CATIA", "ent:integration:INT-CATIA-CAT", "ent:system:SYS-CAT"),
    }  # T11: the deprecated nightly export is not a current flow
    edge_ids = {link["edge_id"] for link in links}
    for flow in workflow["derived_flows"]:
        assert set(flow["edge_ids"]) <= edge_ids  # a derived flow is backed by both of its shown edges
    answer = body["answer"]
    assert "вывод сервера из двух объявленных связей" in answer
    assert "INT-ARIS-NIGHTLY" not in answer


# --- two entities: a path in the direction of the data ------------------------------------------------------------------
def test_two_entities_give_a_flow_path_labelled_not_causality(m14_client: TestClient) -> None:
    body = _ask(m14_client, "Как данные из ARIS попадают в Catalog?")
    workflow = body["workflow"]
    path = [link for link in workflow["links"] if link["direction"] == "path"]
    assert [(link["source"], link["target"], link["relation"]) for link in path] == [
        ("ent:integration:INT-ARIS-CAT", "ent:system:SYS-ARIS", "reads_from"),
        ("ent:integration:INT-ARIS-CAT", "ent:system:SYS-CAT", "writes_to"),
    ]
    assert all(link["path"] == 1 and link["eligibility"] == "verified" for link in path)
    assert all(link["flow_from"] and link["flow_to"] for link in path)
    assert "путь не означает причинность" in body["answer"]
    graph_facts = [f for f in body["system_facts"] if f["source"] == "skh_entity_graph"]
    assert {f["operation"] for f in graph_facts} >= {"resolve", "path"}


def test_an_ambiguous_label_is_named_never_picked(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    source = (full_workspace / "sources" / "DEMO-SRC-007.md").read_text(encoding="utf-8")
    mirror = (
        source.replace("id: DEMO-SRC-007", "id: DEMO-SRC-097")
        .replace("key: SYS-CAT\n", "key: SYS-CAT-MIRROR\n")
        .replace("name: Data Catalog", "name: Catalog Mirror")
        .replace('title: "Data Catalog: описание и поиск активов"', 'title: "Catalog Mirror: зеркало"')
    )
    (full_workspace / "sources" / "DEMO-SRC-097.md").write_text(mirror, encoding="utf-8")
    client = _client(client_factory, full_workspace, m14=True)
    body = _ask(client, "Как данные из ARIS попадают в Catalog?")
    workflow = body["workflow"]
    assert not [link for link in workflow["links"] if link["direction"] == "path"]  # no path to a guessed end
    unknowns = [line for line in body["answer"].splitlines() if "неоднозначн" in line]
    assert unknowns and "Catalog Mirror" in unknowns[0] and "Data Catalog" in unknowns[0]


# --- T33 mid-workflow: a declaration lost before the answer takes its links with it -----------------------------------
def test_t33_a_declaration_revoked_during_the_workflow_withholds_the_whole_answer(
    m14_client: TestClient,
) -> None:
    """M14.1 SEC-03 (owner decision, strict two worlds): a declaration the workflow read and the reader lost before
    the answer was final withholds the WHOLE answer with the neutral reason — before M14.1 the links of the lost
    declaration were dropped and counted (`dropped_links`), which told world R from world N."""
    container = _container(m14_client)
    original = container.orchestrator.specialists["graph_analysis"]

    async def revoke_after(ctx: Any, step: Any) -> StepOutput:
        output = await original(ctx, step)
        container.knowledge._repository.hidden.add(
            "DEMO-INT-001"
        )  # the reader loses the ARIS flow's declaration
        return output

    container.orchestrator.specialists = {
        **container.orchestrator.specialists,
        "graph_analysis": revoke_after,
    }
    body = _ask(m14_client, "Кто отправляет данные в Data Catalog?")
    workflow = body["workflow"]
    assert workflow["state"] == "sources_changed" and body["system_facts"] == []
    assert workflow["links"] == workflow["derived_flows"] == workflow["evidence"] == []
    assert workflow["dropped_links"] == workflow["dropped_evidence"] == 0 and workflow["trace"] is None
    text = repr(body)
    assert "DEMO-INT-001" not in text and "INT-ARIS-CAT" not in text and "ARIS → Catalog" not in text


# --- flag off: the M13 explain_graph answer is unchanged ------------------------------------------------------------------
def _link_set(body: dict[str, Any]) -> set[tuple[str, str, str, str]]:
    return {(x["source"], x["target"], x["relation"], x["direction"]) for x in body["workflow"]["links"]}


def test_a_document_question_keeps_the_admitted_m13_links_with_m14_on(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    """M14 keeps every M13 link whose ends are both in the request's statuses; a link to the deprecated DEMO-INT-018 or
    the draft SEM-INT-ARIS-001 is absent, as in a world without them (M14.1 R-12 / SEC-03). M13 keeps both."""
    question = "Какие связи у DEMO-INT-001?"
    off = _ask(_client(client_factory, full_workspace, m14=False), question)
    on = _ask(_client(client_factory, full_workspace, m14=True), question)
    outside = {"DEMO-INT-018", "SEM-INT-ARIS-001"}
    off_links, on_links = _link_set(off), _link_set(on)
    assert {link[1] for link in off_links} >= outside
    assert not {end for link in on_links for end in link[:2]} & outside
    assert off_links and {link for link in off_links if not set(link[:2]) & outside} <= on_links
    assert off["workflow"]["derived_flows"] == [] and off["workflow"]["dropped_links"] == 0
    assert all(link["graph"] == "document" and link["edge_id"] is None for link in off["workflow"]["links"])


def test_a_document_path_with_m14_keeps_the_m13_path_and_numbers_up_to_three(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    """M13 shows one shortest path; M14 shows up to three, each numbered and with its declaration (the regression of
    fcc4d27: the M14 path payload reached the M13 specialist and its edges were lost)."""
    question = "Как связаны DEMO-INT-001 и DEMO-SRC-007?"
    off = _ask(_client(client_factory, full_workspace, m14=False), question)
    on = _ask(_client(client_factory, full_workspace, m14=True), question)
    assert _link_set(off) and _link_set(off) <= _link_set(on)
    paths = [link for link in on["workflow"]["links"] if link["direction"] == "path"]
    assert {link["path"] for link in paths} <= {1, 2, 3}
    assert all(link["edge_id"] and link["declared_in"] and link["eligibility"] for link in paths)


def test_mutation_control_without_the_recheck_the_lost_declaration_leaks(
    m14_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The T33 test above proves something only if the re-check is what removes the hidden declaration."""
    from app.orchestration import engine

    monkeypatch.setattr(
        engine, "reads_lost", lambda deps, current: False
    )  # M14.1 SEC-03: the whole-answer check
    monkeypatch.setattr(engine, "recheck_links", lambda result, now: None)
    monkeypatch.setattr(engine, "recheck_facts", lambda facts, now: facts)
    container = _container(m14_client)
    original = container.orchestrator.specialists["graph_analysis"]

    async def revoke_after(ctx: Any, step: Any) -> StepOutput:
        output = await original(ctx, step)
        container.knowledge._repository.hidden.add("DEMO-INT-001")
        return output

    container.orchestrator.specialists = {
        **container.orchestrator.specialists,
        "graph_analysis": revoke_after,
    }
    body = _ask(m14_client, "Кто отправляет данные в Data Catalog?")
    assert "DEMO-INT-001" in repr(body["workflow"]["links"])  # the mutant leaks: the control can see it


# --- PRE-05 history: an M14 answer depends on the documents that DECLARE its links, never on entity ids ---------------
def test_a_stored_m14_answer_depends_on_the_declaring_documents_not_on_entity_ids() -> None:
    from app.services.conversations import answer_documents

    response = {
        "workflow": {
            "links": [
                {
                    "source": "ent:integration:INT-ARIS-CAT",
                    "target": "ent:system:SYS-ARIS",
                    "graph": "entity",
                    "declared_in": ["DEMO-INT-001"],
                },
                {
                    "source": "DEMO-INT-001",
                    "target": "DEMO-SRC-007",
                    "graph": "document",
                    "declared_in": ["DEMO-INT-001"],
                },
                {"source": "DEMO-SRC-002", "target": "DEMO-SRC-008"},  # an M13 link: its ends are documents
            ],
            "claims": [{"document_id": "DEMO-INT-004", "subject": "ent:system:SYS-CAT"}],
        }
    }
    assert answer_documents(response) == {
        "DEMO-INT-001",
        "DEMO-SRC-007",
        "DEMO-SRC-002",
        "DEMO-SRC-008",
        "DEMO-INT-004",
    }


def test_an_m14_answer_carries_its_frame_and_graph_claims(m14_client: TestClient) -> None:
    workflow = _ask(m14_client, "Кто отправляет данные в Data Catalog?")["workflow"]
    assert workflow["frame"] == {
        "source": "rules",
        "subjects": 0,
        "documents": 0,
        "focus": 0,
        "excluded": 0,
        "relation": None,
        "direction": "to",  # M14.1 ER-03: «отправляет … в X» asks for the data coming INTO X
        "conditions": False,
        "time": "current",
        "environment": "any",
        "aspects": 0,
        "goal": "other",
        "exclusive": False,
    }
    graph_claims = [c for c in workflow["claims"] if c["derivation_edge_ids"]]
    derived = [c for c in graph_claims if c["kind"] == "derived"]
    assert len(derived) == 2 and all(len(c["derivation_edge_ids"]) == 2 for c in derived)
    assert all(c["claim_id"] and c["mapping"] for c in workflow["claims"])
    quoted = [e for e in workflow["evidence"] if e["kind"] == "verified_fact"]
    assert quoted and all(e["support"] == "verbatim" for e in quoted)


def test_without_m14_there_is_no_frame_and_no_claim_contract(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    workflow = _ask(_client(client_factory, full_workspace, m14=False), "Какие связи у DEMO-INT-001?")[
        "workflow"
    ]
    assert workflow["frame"] is None
    assert all(c["claim_id"] is None and c["mapping"] is None for c in workflow["claims"])
    assert all(e["support"] is None and e["actuality"] is None for e in workflow["evidence"])


# --- O-2: the frame comes from the plan call explain_graph makes under M14 (one call, counted) ------------------------
def _scripted_planner(container: Any, seen: list[Any], reply: str) -> None:
    provider = container.ai

    async def plan_workflow(request: Any, *, max_chars: int) -> str:
        seen.append(request)
        return reply

    provider.supports_workflow_planning = True
    provider.plan_workflow = plan_workflow


def test_o2_explain_graph_takes_the_model_frame_from_its_one_plan_call(m14_client: TestClient) -> None:
    seen: list[Any] = []
    reply = (
        '{"steps": [{"id": "s1", "task": "graph_analysis", "goal": "кто пишет в Data Catalog"}], '
        '"frame": {"subjects": ["Data Catalog"], "documents": ["DEMO-SRC-007", "DEMO-NOPE-404"], '
        '"relation": "writes_to", "direction": "to"}}'
    )
    _scripted_planner(_container(m14_client), seen, reply)
    workflow = _ask(m14_client, "Кто отправляет данные в Data Catalog?")["workflow"]
    assert len(seen) == 1 and seen[0].frame is True
    assert workflow["trace"]["plan_source"] == "model"
    assert (
        workflow["frame"]["source"] == "model" and workflow["frame"]["documents"] == 1
    )  # the unknown id dropped
    assert workflow["frame"]["relation"] == "writes_to" and workflow["frame"]["direction"] == "to"
    assert workflow["trace"]["model_calls"] >= 1  # the plan call is counted (its cost is measured, AUD-03)


def test_o2_without_m14_explain_graph_does_not_plan_with_the_model(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    client = _client(client_factory, full_workspace, m14=False)
    seen: list[Any] = []
    _scripted_planner(_container(client), seen, '{"steps": []}')
    workflow = _ask(client, "Какие связи у DEMO-INT-001?")["workflow"]
    assert seen == [] and workflow["trace"]["plan_source"] == "default"


def test_the_plan_prompt_asks_for_a_frame_only_with_m14() -> None:
    from app.adapters.ai.workflow_protocol import FRAME_RULES, _plan_prompt, workflow_plan_system_prompt

    assert workflow_plan_system_prompt(4) == _plan_prompt(4) and FRAME_RULES not in _plan_prompt(4)
    assert workflow_plan_system_prompt(4, frame=True) == _plan_prompt(4) + FRAME_RULES


# --- ablation B_graph (docs/m14/04 §4, §7): graph specialist and re-check on, evidence reasoning off ---------------------
def test_b_graph_ablation_keeps_the_entity_links_but_drops_frame_claims_and_model_framing(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    client = client_factory(
        local_knowledge_dir=full_workspace,
        m13_orchestration_enabled=True,
        m14_graph_evidence_enabled=True,
        m14_evidence_reasoning_enabled=False,
        entity_graph_enabled=True,
    )
    seen: list[Any] = []
    _scripted_planner(_container(client), seen, '{"steps": []}')
    workflow = _ask(client, "Кто отправляет данные в Data Catalog?")["workflow"]
    assert any(link["graph"] == "entity" for link in workflow["links"])  # the graph part stays (B_graph)
    assert workflow["derived_flows"]
    assert workflow["frame"] is None  # the evidence part is off
    assert all(c["claim_id"] is None and c["mapping"] is None for c in workflow["claims"])
    assert seen == [] and workflow["trace"]["plan_source"] == "default"  # no model framing either


def test_b_graph_ablation_switch_is_on_by_default_and_reaches_the_orchestrator(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    from app.config import Settings

    assert Settings(_env_file=None).m14_evidence_reasoning_enabled is True  # full M14 by default
    client = client_factory(
        local_knowledge_dir=full_workspace,
        m13_orchestration_enabled=True,
        m14_graph_evidence_enabled=True,
        m14_evidence_reasoning_enabled=False,
    )
    assert _container(client).orchestrator._services["m14_evidence"] is False
    assert _container(client).orchestrator.m14 is True


# --- a named identifier anchors only a document that names it (dev gold-v2 resolution class) ----------------------------
def test_an_unknown_identifier_is_said_and_never_swapped_for_a_title_match(m14_client: TestClient) -> None:
    body = _ask(m14_client, "List all relations of the entity SYS-TREASURY in the entity graph.")
    workflow = body["workflow"]
    assert workflow["links"] == [] and workflow["derived_flows"] == []
    assert body["citations"] == []  # not the «Dependency Graph» dataset found by the word «graph»
    assert "SYS-TREASURY" in body["answer"]
    assert workflow["state"] == "insufficient_evidence"


def test_a_named_code_still_anchors_a_document_that_names_it(m14_client: TestClient) -> None:
    body = _ask(
        m14_client, "Какие связи у детали CP-104233?"
    )  # a part number: neither a document nor an entity
    links = body["workflow"]["links"]
    assert links
    anchored = {link["source"] for link in links} | {link["target"] for link in links}
    assert anchored & {"DEMO-SRC-003", "DEMO-SEM-010", "DEMO-INT-004", "DEMO-SEM-003", "DEMO-INT-005"}


# --- the reader's own inclusion of unapproved documents reaches the entity graph, labelled -------------------------------
def test_entity_links_of_a_deprecated_declaration_show_only_when_the_reader_includes_deprecated(
    m14_client: TestClient,
) -> None:
    def ask(**flags: bool) -> dict[str, Any]:
        response = m14_client.post(
            "/api/assistant/ask",
            json={
                "question": "Что за сущность INT-ARIS-NIGHTLY в графе сущностей?",
                "skill_id": "explain_graph",
                **flags,
            },
            headers=H,
        )
        assert response.status_code == 200, response.text
        return dict(response.json()["workflow"])

    historical = ask(include_deprecated=True)
    edges = {
        (link["source"], link["relation"], link["target"], link["eligibility"])
        for link in historical["links"]
    }
    assert ("ent:integration:INT-ARIS-NIGHTLY", "reads_from", "ent:system:SYS-ARIS", "historical") in edges
    assert all(
        link["eligibility"] == "historical" for link in historical["links"]
    )  # labelled, never «verified»
    assert ask()["links"] == []  # approved only: the deprecated declaration does not answer
    assert (
        ask(include_drafts=True)["links"] == []
    )  # drafts included, deprecated not: still nothing historical


DRAFT_STORE = """---
id: DEMO-INT-777
title: "Черновик: ночная выгрузка в промежуточное хранилище"
type: integration
status: draft
owner: demo-integration-team
version: "0.1"
synthetic: true
updated_at: 2026-12-09
tags: [aris, черновик]
entities:
  - key: SYS-DRAFTSTORE
    kind: system
    name: Черновое хранилище
entity_relations:
  - subject: INT-ARIS-NIGHTLY
    predicate: writes_to
    object: SYS-DRAFTSTORE
    quote: "Ночная выгрузка также пишет копию в черновое хранилище"
---
## Назначение

Ночная выгрузка также пишет копию в черновое хранилище (синтетический пример).
"""


def test_a_partial_inclusion_never_shows_the_kind_the_reader_left_out_not_even_in_the_server_fact(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    (full_workspace / "integrations" / "DEMO-INT-777.md").write_text(DRAFT_STORE, encoding="utf-8")
    client = _client(client_factory, full_workspace, m14=True)

    def ask(**flags: bool) -> dict[str, Any]:
        response = client.post(
            "/api/assistant/ask",
            json={
                "question": "Что за сущность INT-ARIS-NIGHTLY в графе сущностей?",
                "skill_id": "explain_graph",
                **flags,
            },
            headers=H,
        )
        assert response.status_code == 200, response.text
        return dict(response.json())

    deprecated_only = ask(include_deprecated=True)
    assert {link["eligibility"] for link in deprecated_only["workflow"]["links"]} == {"historical"}
    assert "Черновое хранилище" not in json.dumps(deprecated_only, ensure_ascii=False)
    both = ask(include_deprecated=True, include_drafts=True)
    drafted = [link for link in both["workflow"]["links"] if link["target"] == "ent:system:SYS-DRAFTSTORE"]
    assert drafted and all(link["declared_in"] == ["DEMO-INT-777"] for link in drafted)
    assert all(link["eligibility"] != "verified" for link in drafted)  # labelled, never confirmed


def test_declared_entity_links_without_a_quote_answer_the_question(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    from app.evaluation.m14_bench import cycle_documents

    for (
        doc_id,
        text,
    ) in cycle_documents().items():  # entity_relations without `quote:` (the field is optional)
        (full_workspace / "integrations" / f"{doc_id}.md").write_text(text, encoding="utf-8")
    client = _client(client_factory, full_workspace, m14=True)
    body = _ask(client, "Как данные из DS-BENCH-A попадают в DS-BENCH-B?")
    workflow = body["workflow"]
    assert workflow["links"] and all(link["declared_in"] for link in workflow["links"])
    graph_claims = [c for c in workflow["claims"] if c["derivation_edge_ids"]]
    assert graph_claims and all(c["mapping"] == "declaration" for c in graph_claims)
    assert workflow["state"] == "completed"  # a shown declaration answers; not «insufficient evidence»
