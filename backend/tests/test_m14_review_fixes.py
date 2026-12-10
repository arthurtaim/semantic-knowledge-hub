"""M14 review fixes (independent code and security reviews of d5ae800): each test reproduces one finding.

Synthetic fixtures only. The ACL double is `HidingRepository` (a reader who loses a document mid-answer or between
requests); the 83-document base is `full_workspace`.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.services import graph as graph_module
from app.services.graph import GraphService
from tests.test_m14_graph_specialist import _ask, m14_client  # noqa: F401 - the fixture is used by name
from tests.test_m14_graph_tool import base, m14  # noqa: F401 - module fixtures used by name


# --- FX-4 (code review P2-1): a cancelled waiter never cancels the other readers waiting for the same build ---------
def test_a_cancelled_reader_never_cancels_another_reader_waiting_for_the_same_graph_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = object()

    def slow_build(snapshot: Any, generation: str, templates: Any) -> object:
        time.sleep(0.3)
        return built

    monkeypatch.setattr(graph_module, "build_canonical_graph", slow_build)
    monkeypatch.setattr(graph_module, "reader_scope", lambda snapshot: "scope")
    service = GraphService(SimpleNamespace(), lambda: {})  # type: ignore[arg-type]
    snapshot = SimpleNamespace(version="v1")

    async def scenario() -> tuple[bool, object, object]:
        first = asyncio.create_task(service.graph_for(snapshot, "g1"))  # type: ignore[arg-type]
        await asyncio.sleep(0.05)
        second = asyncio.create_task(service.graph_for(snapshot, "g1"))  # type: ignore[arg-type]
        await asyncio.sleep(0.05)
        first.cancel()  # e.g. the first reader's tool call hit its timeout
        result = await second
        cached = await service.graph_for(snapshot, "g1")  # type: ignore[arg-type]
        return first.cancelled(), result, cached

    first_cancelled, result, cached = asyncio.run(scenario())
    assert first_cancelled
    assert result is built and cached is built


# --- FX-2 (code review P2-3a): the re-check never drops a link whose end is not a document (a template node) -----------
class _Snap:
    def __init__(self, *ids: str) -> None:
        self.docs = {i: SimpleNamespace(id=i, revision=f"r-{i}") for i in ids}

    def get(self, doc_id: str) -> Any:
        return self.docs.get(doc_id)


def test_the_recheck_keeps_a_link_to_a_template_node_and_drops_only_a_lost_document() -> None:
    from app.domain.workflow import LinkInfo, WorkflowResult
    from app.orchestration.graph_check import GraphNow, recheck_links

    def link(source: str, target: str) -> LinkInfo:
        return LinkInfo(
            source=source, target=target, relation="uses_template", declared=True, direction="path"
        )

    pinned = _Snap("DEMO-SEM-001", "DEMO-SEM-002")
    current = _Snap("DEMO-SEM-001")  # the reader lost DEMO-SEM-002 during the answer
    result = WorkflowResult(
        skill_id="explain_graph",
        skill_version="1.0",
        state="completed",
        links=[link("DEMO-SEM-001", "concept"), link("DEMO-SEM-002", "concept")],
    )
    recheck_links(result, GraphNow(pinned=pinned, current=current))  # type: ignore[arg-type]
    assert [(x.source, x.target) for x in result.links] == [("DEMO-SEM-001", "concept")]
    assert result.dropped_links == 1  # only the link that stood on the lost document


# --- FX-3 (code review P2-6): neighbours of the requested depth are complete — more beyond it is not a cut search -----
def test_a_neighbourhood_of_the_requested_depth_is_complete_not_truncated() -> None:
    from app.services import graph_ops as ops
    from tests.test_m14_graph_ops import _chain

    adj = ops.doc_adjacency(_chain(5), predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    hood = ops.neighbourhood(adj, "SYN-00002", hops=1)
    assert sorted(hood.nodes) == ["SYN-00001", "SYN-00003"]
    assert hood.work.truncated is False and hood.work.reasons == []
    assert hood.work.as_dict()["beyond_depth"] is True  # said, but not a stopped search


# --- FX-7 (code review P2-7): a path attempt that failed is «not checked», never «no path» ------------------------------
def test_a_failed_path_attempt_is_never_reported_as_no_path(
    m14_client: TestClient,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.orchestration.specialists import StepContext
    from app.services.assistant_tools import ToolFailure, failure_result

    original = StepContext.call

    async def connected_times_out(self: StepContext, tool: str, arguments: dict[str, Any]) -> Any:
        if arguments.get("operation") == "path" and arguments.get("mode") == "connected":
            return failure_result(
                tool, "path", ToolFailure("timeout", "timeout", "Инструмент не ответил вовремя.")
            )
        return await original(self, tool, arguments)

    monkeypatch.setattr(StepContext, "call", connected_times_out)
    body = _ask(m14_client, "Как связаны ARIS и CATIA?")
    text = body["answer"] + " ".join(body["workflow"].get("unknowns") or [])
    assert "не найдено (до" not in text  # the connected search never ran to its end
    assert "не установлено" in text
    assert body["workflow"]["state"] == "completed_partial"


def test_one_entity_neighbours_are_a_complete_answer(m14_client: TestClient) -> None:  # noqa: F811
    """FX-3 end to end: depth-1 neighbours of Data Catalog are the whole answer to the question asked."""
    body = _ask(m14_client, "Кто отправляет данные в Data Catalog?")
    assert body["workflow"]["state"] == "completed"
    assert "показаны не полностью" not in body["answer"]


# --- FX-6 (code review P2-5, security P3-1/P3-2): graph_inspect admits only what the reader's own request included ------
def test_graph_inspect_never_widens_the_statuses_the_reader_included(m14: Any) -> None:  # noqa: F811
    from tests.test_m14_graph_tool import ARIS, CAT, OWNER, _flows

    nightly = (ARIS, "ent:integration:INT-ARIS-NIGHTLY", CAT, "historical")
    args = {"operation": "neighbors", "graph": "entity", "entity_id": CAT, "include_unapproved": True}
    approved_only = m14.call(
        OWNER, args
    )  # the model asked for unapproved edges; the reader did not include them
    assert nightly not in _flows(approved_only)
    assert all(e["eligibility"] == "verified" for e in approved_only.payload["edges"])


HID_DOC = """---
id: DEMO-HID-001
title: "Закрытая карточка потока (синтетика)"
type: integration
status: approved
owner: demo-integration-team
version: "1.0"
synthetic: true
tags: [synthetic]
entities:
  - key: INT-ARIS-CAT
    kind: integration
    name: Скрытое имя потока
---

# Закрытая карточка потока (синтетика)

> Синтетический демо-документ.

## Назначение

Карточка описывает условный поток для проверки доступа; Скрытое имя потока используется только в этой карточке.
"""
HIDDEN_NAME = "Скрытое имя потока"

DRAFT_TWIN = """---
id: DEMO-INT-097
title: "Черновик: поток ARIS (синтетика)"
type: integration
status: draft
owner: demo-integration-team
version: "0.1"
synthetic: true
tags: [synthetic]
entities:
  - key: INT-ARIS-CAT
    kind: integration
    name: Черновой поток
entity_relations:
  - subject: INT-ARIS-CAT
    predicate: reads_from
    object: SYS-ARIS
---

# Черновик: поток ARIS (синтетика)

> Синтетический демо-документ.

## Назначение

Черновое описание: поток читает ARIS.
"""


def _client(factory: Any, kb: Any, **flags: Any) -> TestClient:
    from tests.test_m14_graph_specialist import HidingRepository

    client: TestClient = factory(
        local_knowledge_dir=kb,
        m13_orchestration_enabled=True,
        m14_graph_evidence_enabled=True,
        entity_graph_enabled=True,
        **flags,
    )
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = HidingRepository(container.knowledge._repository)
    return client


def _hide(client: TestClient, *ids: str) -> None:
    client.app.state.container.knowledge._repository.hidden = set(ids)  # type: ignore[attr-defined]


def _ask_with(client: TestClient, question: str, **body: Any) -> dict[str, Any]:
    from tests.test_m14_graph_specialist import H

    r = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": "explain_graph", **body}, headers=H
    )
    assert r.status_code == 200, r.text
    return dict(r.json())


def test_an_entity_declared_only_in_a_draft_is_unknown_to_a_reader_who_left_drafts_out(
    client_factory: Any, full_workspace: Any
) -> None:
    doc = (
        DRAFT_TWIN.replace("key: INT-ARIS-CAT", "key: INT-DRAFT-ONLY")
        .replace("name: Черновой поток", "name: Черновой поток Зета")
        .replace("subject: INT-ARIS-CAT", "subject: INT-DRAFT-ONLY")
    )
    (full_workspace / "integrations" / "DEMO-INT-097.md").write_text(doc, encoding="utf-8")
    body = _ask_with(_client(client_factory, full_workspace), "Куда пишет Черновой поток Зета?")
    items = [i for f in body["system_facts"] if f["source"] == "skh_entity_graph" for i in f["items"]]
    assert all("INT-DRAFT-ONLY" not in i["id"] for i in items)
    # the question may still reach the document search; no link stands on the draft or names its entity
    for link in body["workflow"]["links"]:
        assert "DEMO-INT-097" not in link["declared_in"]
        assert "INT-DRAFT-ONLY" not in f"{link['source']} {link['target']}"


def test_entity_links_never_list_a_draft_declaration_the_reader_left_out(
    client_factory: Any, full_workspace: Any
) -> None:
    (full_workspace / "integrations" / "DEMO-INT-097.md").write_text(DRAFT_TWIN, encoding="utf-8")
    body = _ask_with(_client(client_factory, full_workspace), "Как связаны ARIS и Data Catalog?")
    links = body["workflow"]["links"]
    assert links
    assert all("DEMO-INT-097" not in link["declared_in"] for link in links)
    assert "Черновой поток" not in body["answer"]


# --- FX-1 (security P2-1…P2-4): names, profiles and stored answers stand on the documents that gave them ----------------
ARIS_PROFILE = "derived:system:SYS-ARIS"
BROWSER = {"X-SKH-Client": "test", "X-SKH-Browser": "0123456789abcdef0123456789abcdef"}


def _profile(client: TestClient) -> dict[str, Any]:
    from tests.test_m14_graph_specialist import H

    r = client.get(f"/api/semantic-profiles/{ARIS_PROFILE}", headers=H)
    assert r.status_code == 200, r.text
    return dict(r.json())


def _revoke_after_graph_step(client: TestClient, *ids: str) -> None:
    """The reader loses `ids` right after the graph step ran (before the re-check and the answer)."""
    from app.orchestration.specialists import StepOutput

    container: Any = client.app.state.container  # type: ignore[attr-defined]
    original = container.orchestrator.specialists["graph_analysis"]

    async def revoke_after(ctx: Any, step: Any) -> StepOutput:
        out: StepOutput = await original(ctx, step)
        _hide(client, *ids)
        return out

    container.orchestrator.specialists = {
        **container.orchestrator.specialists,
        "graph_analysis": revoke_after,
    }


def test_a_cached_profile_never_shows_a_name_from_a_document_the_reader_cannot_see(
    client_factory: Any, full_workspace: Any
) -> None:
    (full_workspace / "integrations" / "DEMO-HID-001.md").write_text(HID_DOC, encoding="utf-8")
    shared = _client(client_factory, full_workspace, m14_semantic_profiles_enabled=True)
    seen = _profile(shared)  # a reader who sees DEMO-HID-001 builds the profile first
    assert HIDDEN_NAME in str(seen)
    assert "DEMO-HID-001" in {
        m["document_id"] for m in seen["manifest"]
    }  # the name is read text: in the manifest
    _hide(shared, "DEMO-HID-001")
    after = _profile(shared)
    alone = _client(client_factory, full_workspace, m14_semantic_profiles_enabled=True)
    _hide(alone, "DEMO-HID-001")
    assert HIDDEN_NAME not in str(after)
    assert after == _profile(alone)  # two worlds: hidden == never seen


def test_a_name_whose_document_was_lost_during_the_answer_is_not_shown(
    client_factory: Any, full_workspace: Any
) -> None:
    import json

    (full_workspace / "integrations" / "DEMO-HID-001.md").write_text(HID_DOC, encoding="utf-8")
    client = _client(client_factory, full_workspace, m14_semantic_profiles_enabled=True)
    _revoke_after_graph_step(client, "DEMO-HID-001")
    body = _ask_with(client, "Кто читает данные из ARIS?")
    assert HIDDEN_NAME not in json.dumps(body, ensure_ascii=False)
    # M14.1 SEC-03 (owner decision, strict two worlds): the lost document withholds the WHOLE answer with the neutral
    # reason; before M14.1 its links were dropped and counted (`dropped_links >= 1`), which told world R from world N
    workflow = body["workflow"]
    assert workflow["state"] == "sources_changed" and workflow["links"] == workflow["profiles"] == []
    assert workflow["dropped_links"] == workflow["dropped_evidence"] == 0


def test_a_profile_in_an_answer_keeps_to_the_statuses_the_reader_included(
    client_factory: Any, full_workspace: Any
) -> None:
    import json

    client = _client(client_factory, full_workspace, m14_semantic_profiles_enabled=True)
    approved = _ask_with(client, "Кто читает данные из ARIS?")
    profiles = json.dumps(approved["workflow"]["profiles"], ensure_ascii=False)
    assert approved["workflow"]["profiles"]
    assert "INT-ARIS-NIGHTLY" not in profiles and "DEMO-INT-018" not in profiles
    # control: a reader who included deprecated documents gets the deprecated edge, labelled historical
    historical = _ask_with(client, "Кто читает данные из ARIS?", include_deprecated=True)
    claims = [
        c for p in historical["workflow"]["profiles"] for c in p["claims"] if c["modality"] == "historical"
    ]
    assert any("INT-ARIS-NIGHTLY" in (c["source"] or {}).get("edge_id", "") for c in claims)


def test_a_stored_answer_depends_on_its_profiles_names_and_fact_names() -> None:
    from app.services import conversations as conv

    response = {
        "workflow": {
            "links": [
                {
                    "graph": "entity",
                    "source": "ent:a",
                    "target": "ent:b",
                    "declared_in": ["D1"],
                    "named_by": ["N1"],
                }
            ],
            "derived_flows": [{"named_by": ["N2"]}],
            "profiles": [
                {
                    "manifest": [{"document_id": "M1", "revision": "r"}],
                    "claims": [
                        {"source": {"kind": "quote", "document_id": "Q1"}},
                        {"source": {"kind": "edge", "declared_in": ["E1"]}},
                        {"source": None},
                    ],
                }
            ],
        },
        "system_facts": [{"named_by": ["F1"], "items": []}],
    }
    assert {"D1", "N1", "N2", "M1", "Q1", "E1", "F1"} <= conv.answer_documents(response)


def test_a_stored_answer_is_withheld_when_the_reader_loses_the_document_that_named_an_entity(
    client_factory: Any, full_workspace: Any
) -> None:
    (full_workspace / "integrations" / "DEMO-HID-001.md").write_text(HID_DOC, encoding="utf-8")
    client = _client(client_factory, full_workspace)
    r = client.post(
        "/api/assistant/ask",
        json={
            "question": "Кто читает данные из ARIS?",
            "skill_id": "explain_graph",
            "conversation_id": "conv-fx1-0001",
        },
        headers=BROWSER,
    )
    assert r.status_code == 200, r.text
    assert HIDDEN_NAME in r.text  # the reader saw the name while they could see its document
    _hide(client, "DEMO-HID-001")
    stored = client.get("/api/assistant/conversations/conv-fx1-0001", headers=BROWSER)
    assert stored.status_code == 200, stored.text
    turn = stored.json()["turns"][-1]
    assert turn["withheld"] == "sources_unavailable"
    assert HIDDEN_NAME not in stored.text


def test_an_entity_link_whose_only_admitted_declaration_was_lost_is_dropped_not_kept_bare(
    client_factory: Any, full_workspace: Any
) -> None:
    (full_workspace / "integrations" / "DEMO-INT-097.md").write_text(DRAFT_TWIN, encoding="utf-8")
    client = _client(client_factory, full_workspace)
    _revoke_after_graph_step(client, "DEMO-INT-001")
    body = _ask_with(client, "Кто читает данные из ARIS?")  # approved only: the draft twin is NOT admitted
    for link in body["workflow"]["links"]:
        assert link["declared_in"], link  # never a link that stands on nothing
        assert "DEMO-INT-097" not in link["declared_in"]
    assert all(
        "INT-ARIS-CAT>reads_from" not in (link.get("edge_id") or "") for link in body["workflow"]["links"]
    )
