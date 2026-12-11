"""M14.1 SEC-01 / RC-1: ONE dependency model for every stored derived result (`services/dependencies.py`).

A result stands on every document its computation READ: the declarers of every edge a walk considered, every declaration
of every entity it looked at, the whole counted set of an aggregate, and every document id it names. The producer
declares them (`SystemToolExecutor.execute` for every tool, so none can leave them out); they are stored UNFILTERED with
the answer, together with what the answer READ (cited or not); a later read withholds the answer when the reader cannot
see one of them now, and fails closed on an unknown format or an incomplete set.

Oracle — two worlds (docs/M14_GRAPH_EVIDENCE.md): world R, the owner computed the result while H was visible and the
reader lost H later; world N, H never existed for the reader. Wherever the two results differ (ids, titles, counts,
truncation, existence), the stored result must be withheld from the reader of world R.

Auditor probes ported here (reports/m14/audit/evidence/security/probes, tests/probes): SEC-01 classic tool loop
(document graph, M14 on and off), SEC-01b entity-graph fact, T33 document facts (TS-01, with mutation control).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.adapters.ai.openai_compatible import OpenAICompatibleAIProvider
from app.domain.assistant_tools import validate_call
from app.domain.models import DocStatus, UserContext
from app.orchestration import engine as engine_module
from app.orchestration import graph_check
from app.orchestration.specialists import StepOutput
from app.services.assistant_tools import ToolContext, ToolResult
from app.services.dependencies import Dependencies, fact_dependencies
from tests.conftest import FIXTURES_DIR
from tests.support.scripted_model import Recorder, openai_transport
from tests.test_assistant_tools import ScopedRepository as RoleScopedRepository
from tests.test_assistant_tools import Spec, render
from tests.test_m14_0_baseline_controls import MAIN_HIDDEN, OWNER, READER_B
from tests.test_m14_graph_specialist import HidingRepository, _container
from tests.test_m14_graph_specialist import _ask as _ask_workflow
from tests.test_m14_graph_specialist import _client as _workflow_client
from tests.test_m14_graph_tool import ARIS, CAT, CATIA, INT_ARIS, Harness

LOST = "DEMO-INT-001"  # reader-b cannot see it (MAIN_HIDDEN)
EVERY = frozenset(DocStatus)


# --- executor level: every graph_inspect operation of both graphs, the catalog aggregates -----------------------------
@pytest.fixture(scope="module")
def harness(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Harness]:
    root = tmp_path_factory.mktemp("m141-deps") / "knowledge"
    shutil.copytree(FIXTURES_DIR, root)
    h = Harness(root, tmp_path_factory.mktemp("idx") / "s.sqlite3", MAIN_HIDDEN, m14=True)
    yield h
    h.close()


def _call(h: Harness, reader: UserContext, tool: str, args: dict[str, Any]) -> ToolResult:
    ctx = ToolContext(user=reader, allowed_statuses=frozenset({DocStatus.approved}))
    name, parsed = validate_call(tool, args, h.executor.available(ctx))
    return asyncio.run(h.executor.execute(ctx, name, parsed, fact_ref="F1", cid_start=1))


def _visible_to(h: Harness, reader: UserContext) -> Callable[[str], bool]:
    snapshot = asyncio.run(h.knowledge.snapshot(reader))
    return lambda d: snapshot.get(d) is not None


def _shown(result: ToolResult) -> str:
    strip = {"fact_id", "as_of", "generation"}
    return json.dumps(
        [result.outcome, result.error_code, {k: v for k, v in result.payload.items() if k not in strip}],
        sort_keys=True,
        default=str,
        ensure_ascii=False,
    )


GRAPH_CALLS: list[dict[str, Any]] = [
    # entity graph
    {"operation": "resolve", "graph": "entity", "label": "поток ARIS в каталог"},
    {"operation": "resolve", "graph": "entity", "label": "ARIS"},
    {"operation": "neighbors", "graph": "entity", "entity_id": CAT},
    {"operation": "neighbors", "graph": "entity", "entity_id": ARIS, "depth": 2},
    {"operation": "neighbors", "graph": "entity", "entity_id": INT_ARIS},
    {"operation": "path", "graph": "entity", "entity_id": ARIS, "target_entity_id": CAT, "mode": "flow"},
    {"operation": "path", "graph": "entity", "entity_id": ARIS, "target_entity_id": CAT, "mode": "connected"},
    {"operation": "entity_documents", "graph": "entity", "entity_id": ARIS},
    {"operation": "entity_documents", "graph": "entity", "entity_id": CAT},
    {"operation": "evidence_lookup", "graph": "entity", "item_id": f"rel:{INT_ARIS}>reads_from>{ARIS}"},
    {"operation": "diagnostics", "graph": "entity", "entity_id": ARIS},
    # document graph (M14 operations)
    {"operation": "neighbors", "document_id": "DEMO-SRC-002"},
    {"operation": "neighbors", "document_id": "DEMO-SRC-007", "depth": 2},
    {"operation": "path", "document_id": "DEMO-SRC-002", "target_id": "DEMO-SRC-007"},
    {"operation": "resolve", "label": "ARIS"},
    {"operation": "evidence_lookup", "item_id": f"edge:{LOST}:consumes:DEMO-SRC-002"},
    {"operation": "diagnostics", "document_id": "DEMO-SRC-002"},
    # the M13 operation kept under M14
    {"operation": "links", "document_id": "DEMO-SRC-002", "direction": "both"},
]

CATALOG_CALLS: list[dict[str, Any]] = [
    {"operation": "count"},
    {"operation": "facets"},
    {"operation": "list", "limit": 3},
    {"operation": "get_metadata", "document_ids": [LOST, "DEMO-SRC-002"]},
]


@pytest.mark.parametrize(
    ("tool", "args"),
    [("graph_inspect", a) for a in GRAPH_CALLS] + [("catalog_query", a) for a in CATALOG_CALLS],
    ids=[f"graph-{a.get('graph', 'document')}-{a['operation']}-{i}" for i, a in enumerate(GRAPH_CALLS)]
    + [f"catalog-{a['operation']}" for a in CATALOG_CALLS],
)
def test_two_worlds_a_result_that_differs_without_the_lost_document_depends_on_it(
    harness: Harness, tool: str, args: dict[str, Any]
) -> None:
    """World R (owner's stored fact) vs world N (reader-b's own result): where they differ, or where the stored fact
    names the lost document, the fact's declared dependencies withhold it from reader-b."""
    owner = _call(harness, OWNER, tool, args)
    reader = _call(harness, READER_B, tool, args)
    if owner.fact is None:
        pytest.skip(f"no fact is stored for {owner.outcome}")
    stored = owner.fact.model_dump(mode="json")
    deps = fact_dependencies(stored)
    assert deps.complete, f"{tool} {args}: the declared set is incomplete"
    differs = _shown(owner) != _shown(reader)
    names = LOST in json.dumps([stored, owner.payload], ensure_ascii=False, default=str)
    hidden = deps.documents_hidden(_visible_to(harness, READER_B))
    if differs or names:
        assert hidden, f"{tool} {args}: world R and world N differ but the stored fact is not withheld"


def test_the_oracle_is_not_vacuous_and_a_result_far_from_the_lost_document_stays(harness: Harness) -> None:
    """Most of the calls above DO differ between the worlds (the oracle bites); a walk that never read the lost
    document is not withheld from reader-b (the model does not simply withhold everything)."""
    differing = sum(
        _shown(_call(harness, OWNER, "graph_inspect", a))
        != _shown(_call(harness, READER_B, "graph_inspect", a))
        for a in GRAPH_CALLS
    )
    assert differing >= 10
    far = _call(
        harness,
        OWNER,
        "graph_inspect",
        {"operation": "path", "graph": "entity", "entity_id": CATIA, "target_entity_id": CAT, "mode": "flow"},
    )
    assert far.fact is not None and far.payload["status"] == "found"
    deps = fact_dependencies(far.fact.model_dump(mode="json"))
    assert deps.documents and LOST not in deps.documents
    assert not deps.documents_hidden(_visible_to(harness, READER_B))


def test_an_aggregate_stands_on_its_whole_counted_set(harness: Harness) -> None:
    count = _call(harness, OWNER, "catalog_query", {"operation": "count"})
    assert count.fact is not None
    assert count.fact.depends_on is not None and len(count.fact.depends_on) == count.payload["count"]
    assert LOST in count.fact.depends_on


def test_every_call_feeds_the_answers_read_set(harness: Harness) -> None:
    read = Dependencies()
    ctx = ToolContext(user=OWNER, allowed_statuses=frozenset({DocStatus.approved}), read=read)
    name, parsed = validate_call(
        "graph_inspect",
        {"operation": "neighbors", "graph": "entity", "entity_id": CAT},
        harness.executor.available(ctx),
    )
    result = asyncio.run(harness.executor.execute(ctx, name, parsed, fact_ref="F1", cid_start=1))
    assert result.fact is not None and set(result.fact.depends_on or []) <= read.documents
    assert LOST in read.documents


# --- history: the auditor's SEC-01 probes as regression tests --------------------------------------------------------
GUEST = UserContext(user_id="local-demo-user", display_name="Guest", roles=["reader", "editor"])
ROLE_OWNER = UserContext(
    user_id="local-demo-user", display_name="Owner", roles=["reader", "editor", "restricted"]
)
BROWSER = "0123456789abcdef0123456789abcdef"
HB = {"X-SKH-Browser": BROWSER, "X-SKH-Client": "test"}
A, B, H = "PRB-INT-001", "PRB-INT-002", "PRB-SEC-001"
H_TITLE = "Закрытый реестр контрагентов Зенит"
SPECS = (
    Spec(
        A,
        "Интеграция витрины продаж",
        "integration",
        "approved",
        "team-a",
        ("demo",),
        "2026-11-20",
        "## Назначение\n\nПоток передаёт данные продаж в витрину ежедневно.\n",
        extra=f"relations:\n  depends_on: [{H}]\n",
    ),
    Spec(
        H,
        H_TITLE,
        "dataset",
        "approved",
        "team-s",
        ("restricted", "demo"),
        "2026-11-22",
        "## Описание\n\nЗакрытый реестр контрагентов для учебного примера.\n",
    ),
    Spec(
        B,
        "Интеграция витрины закупок",
        "integration",
        "approved",
        "team-b",
        ("demo",),
        "2026-11-10",
        "## Назначение\n\nПоток передаёт данные закупок в витрину еженедельно.\n",
        extra=f"relations:\n  depends_on: [{H}]\n",
    ),
)


def _leaks(payload: Any) -> list[str]:
    text = json.dumps(payload, ensure_ascii=False)
    return [w for w in (H, H_TITLE) if w in text]


def _scripted_client(factory: Callable[..., TestClient], root: Path, *, m14: bool) -> TestClient:
    client = factory(local_knowledge_dir=root, m13_orchestration_enabled=True, m14_graph_evidence_enabled=m14)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = RoleScopedRepository(container.knowledge._repository)
    container.demo_user = lambda: ROLE_OWNER
    container.assistant._provider = OpenAICompatibleAIProvider(
        base_url="https://ai.example.test/v1",
        model="scripted",
        api_key=SecretStr(""),
        timeout_seconds=10,
        allowed_hosts=["ai.example.test"],
        transport=openai_transport(Recorder()),
        instructions=container.instructions,
    )
    return client


def _role_corpus(tmp_path: Path) -> Path:
    root = tmp_path / "kb"
    root.mkdir()
    for spec in SPECS:
        (root / f"{spec.id}.md").write_text(render(spec), encoding="utf-8")
    return root


@pytest.mark.parametrize("m14", [True, False], ids=["m14-on", "m14-off"])
def test_sec01_a_stored_tool_loop_answer_is_withheld_after_revocation(
    client_factory: Callable[..., TestClient], tmp_path: Path, m14: bool
) -> None:
    client = _scripted_client(client_factory, _role_corpus(tmp_path), m14=m14)
    conv = "conv-m141-sec01-1"
    r = client.post(
        "/api/assistant/ask",
        json={"question": f"Почему {A} связан с {B}?", "conversation_id": conv},
        headers=HB,
    )
    assert r.status_code == 200, r.text
    assert _leaks(r.json()), "precondition: the owner's answer names H"
    client.app.state.container.demo_user = lambda: GUEST  # type: ignore[attr-defined]
    detail = client.get(f"/api/assistant/conversations/{conv}", headers=HB).json()
    listing = client.get("/api/assistant/conversations", headers=HB).json()
    assert detail["turns"][-1]["withheld"] == "sources_unavailable"
    assert not _leaks(detail) and not _leaks(listing)
    assert listing["items"][0]["last_sources"] is None


def test_sec01b_an_entity_fact_naming_a_second_declarer_is_withheld(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    mirror, mirror_title = "DEMO-INT-094", "Зеркальный поток CATIA Сигма"
    src = (full_workspace / "integrations" / "DEMO-INT-004.md").read_text(encoding="utf-8")
    head, body = src.split("\n---\n", 1)
    head = head.replace("id: DEMO-INT-004", f"id: {mirror}").replace(
        'title: "CATIA → Catalog: обзор потока (демо)"', f'title: "{mirror_title}"'
    )
    head = head.replace(
        "entities:\n  - key: INT-CATIA-CAT\n    kind: integration\n    name: CATIA → Catalog\n", ""
    )
    (full_workspace / "integrations" / f"{mirror}.md").write_text(head + "\n---\n" + body, encoding="utf-8")
    client = client_factory(
        local_knowledge_dir=full_workspace, m13_orchestration_enabled=True, m14_graph_evidence_enabled=True
    )
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    repo = HidingRepository(container.knowledge._repository)
    container.knowledge._repository = repo
    user = container.demo_user()
    executor = container.orchestrator._executor
    ctx = ToolContext(user=user, allowed_statuses=frozenset({DocStatus.approved}))
    name, args = validate_call(
        "graph_inspect",
        {"operation": "neighbors", "graph": "entity", "entity_id": CATIA},
        executor.available(ctx),
    )

    async def run_tool() -> Any:
        return await executor.execute(ctx, name, args, fact_ref="F1", cid_start=1)

    fact = client.portal.call(run_tool).fact.model_dump(mode="json")
    assert mirror in json.dumps(fact, ensure_ascii=False), "precondition: the fact names the second declarer"
    base = client.post("/api/assistant/ask", json={"question": "Что такое формат обмена?"}, headers=HB).json()
    answer = {**base, "citations": [], "system_facts": [fact], "answer": "Связи CATIA [F1]."}
    service = container.conversations
    handle = service.begin_raw(user, BROWSER, "conv-m141-sec01b", question="Какие связи у CATIA?")

    async def snap() -> Any:
        return await container.knowledge.snapshot(user)

    handle.snapshot = client.portal.call(snap)
    service.finish(handle, answer)
    before = client.get("/api/assistant/conversations/conv-m141-sec01b", headers=HB).json()["turns"][-1]
    assert before["withheld"] is None
    repo.hidden.add(mirror)
    detail = client.get("/api/assistant/conversations/conv-m141-sec01b", headers=HB).json()
    assert detail["turns"][-1]["withheld"] == "sources_unavailable"
    assert mirror not in json.dumps(detail, ensure_ascii=False)


# --- the stored form: read set, fail closed, legacy turns ------------------------------------------------------------
@pytest.fixture
def role_client(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    client = client_factory(local_knowledge_dir=_role_corpus(tmp_path))
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = RoleScopedRepository(container.knowledge._repository)
    container.demo_user = lambda: ROLE_OWNER
    return client


def _store(client: TestClient, conv: str, answer: dict[str, Any], read: Dependencies | None = None) -> None:
    service = client.app.state.container.conversations  # type: ignore[attr-defined]
    handle = service.begin_raw(ROLE_OWNER, BROWSER, conv, question="Что известно?")
    handle.read = read
    service.finish(handle, answer)


def _plain_answer(client: TestClient) -> dict[str, Any]:
    body = client.post("/api/assistant/ask", json={"question": "Что такое формат обмена?"}, headers=HB).json()
    return {**body, "citations": [], "system_facts": [], "answer": "Ответ без источников."}


def _read_as_guest(client: TestClient, conv: str) -> tuple[dict[str, Any], dict[str, Any]]:
    client.app.state.container.demo_user = lambda: GUEST  # type: ignore[attr-defined]
    detail = client.get(f"/api/assistant/conversations/{conv}", headers=HB).json()
    listing = client.get("/api/assistant/conversations", headers=HB).json()
    return detail["turns"][-1], next(i for i in listing["items"] if i["id"] == conv)


def _rewrite_evidence(client: TestClient, conv: str, evidence: dict[str, Any]) -> None:
    path = client.app.state.container.settings.app_state_file  # type: ignore[attr-defined]
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE assistant_turns SET evidence_json = ? WHERE conversation_id = ?",
            (json.dumps(evidence), conv),
        )


def test_what_the_answer_read_but_did_not_cite_withholds_it(role_client: TestClient) -> None:
    """The model read H (a tool result or a passage it did not cite); its text may name H — the read set withholds."""
    _store(role_client, "conv-m141-read", _plain_answer(role_client), read=Dependencies(documents={H}))
    turn, item = _read_as_guest(role_client, "conv-m141-read")
    assert turn["withheld"] == "sources_unavailable" and item["last_sources"] is None


def test_the_same_answer_without_the_read_dependency_is_served(role_client: TestClient) -> None:
    _store(role_client, "conv-m141-read-ok", _plain_answer(role_client), read=Dependencies(documents={A}))
    turn, item = _read_as_guest(role_client, "conv-m141-read-ok")
    assert turn["withheld"] is None and item["last_sources"] == 0


@pytest.mark.parametrize(
    "evidence",
    [
        {"v": 3, "documents": [A]},  # an unknown format version
        {
            "v": 2,
            "documents": [A],
            "complete": False,
        },  # an incomplete set (an aggregate over too many documents)
        {"v": 2, "documents": [A]},  # a v2 record without its completeness flag
    ],
    ids=["unknown-version", "incomplete", "no-complete-flag"],
)
def test_an_untrusted_stored_set_fails_closed(role_client: TestClient, evidence: dict[str, Any]) -> None:
    _store(role_client, "conv-m141-closed", _plain_answer(role_client))
    _rewrite_evidence(role_client, "conv-m141-closed", evidence)
    turn, item = _read_as_guest(role_client, "conv-m141-closed")
    assert turn["withheld"] == "sources_unavailable" and item["last_sources"] is None


def test_a_v2_fact_without_a_declared_set_fails_closed(role_client: TestClient) -> None:
    answer = _plain_answer(role_client)
    fact = {
        "ref": "F1",
        "tool": "catalog_query",
        "operation": "count",
        "label": "Документы",
        "source": "skh_document_registry",
        "as_of": "2026-12-10T00:00:00Z",
        "value": 3,
    }
    _store(role_client, "conv-m141-nodeps", {**answer, "system_facts": [fact]})
    turn, _ = _read_as_guest(role_client, "conv-m141-nodeps")
    assert turn["withheld"] == "sources_unavailable"


def test_a_pre_v2_turn_is_read_as_before_but_an_m14_graph_fact_in_it_fails_closed(
    role_client: TestClient,
) -> None:
    plain = _plain_answer(role_client)
    _store(role_client, "conv-m141-legacy", plain)
    _rewrite_evidence(role_client, "conv-m141-legacy", {"documents": [A], "pages": [], "attachments": []})
    m14_fact = {
        "ref": "F1",
        "tool": "graph_inspect",
        "operation": "path",
        "label": "Путь",
        "source": "skh_knowledge_graph",
        "as_of": "2026-12-10T00:00:00Z",
        "items": [{"id": f"edge:{A}:depends_on:{B}", "title": "x", "kind": "relation"}],
    }
    _store(role_client, "conv-m141-legacy-m14", {**plain, "system_facts": [m14_fact]})
    _rewrite_evidence(role_client, "conv-m141-legacy-m14", {"documents": [A], "pages": [], "attachments": []})
    legacy, legacy_item = _read_as_guest(role_client, "conv-m141-legacy")
    m14, _ = _read_as_guest(role_client, "conv-m141-legacy-m14")
    assert legacy["withheld"] is None  # a turn stored before v2 keeps being served on its own evidence …
    assert (
        legacy_item["last_sources"] is None
    )  # … but the list cannot check it without the answer: count hidden
    assert m14["withheld"] == "sources_unavailable"  # the old extraction could not read an M14 graph fact


# --- T33 for document-graph facts (TS-01), with mutation control -----------------------------------------------------
def _workflow_with_revocation(client_factory: Any, full_workspace: Path, lost: str) -> dict[str, Any]:
    client = _workflow_client(client_factory, full_workspace, m14=True)
    question = "Какие связи у DEMO-INT-001?"
    assert lost in json.dumps(_ask_workflow(client, question), ensure_ascii=False), "precondition"
    container = _container(client)
    original = container.orchestrator.specialists["graph_analysis"]

    async def revoke_after(ctx: Any, step: Any) -> StepOutput:
        out = await original(ctx, step)
        container.knowledge._repository.hidden.add(lost)
        return out

    container.orchestrator.specialists = {
        **container.orchestrator.specialists,
        "graph_analysis": revoke_after,
    }
    return _ask_workflow(client, question)


def test_t33_a_document_graph_fact_of_a_document_lost_during_the_workflow_goes(
    client_factory: Any, full_workspace: Path
) -> None:
    body = _workflow_with_revocation(client_factory, full_workspace, "DEMO-SRC-007")
    assert "DEMO-SRC-007" not in json.dumps(body, ensure_ascii=False)


def test_mutation_control_without_the_dependency_check_the_lost_document_leaks(
    client_factory: Any, full_workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(graph_check, "_dependencies_hold", lambda fact, now: True)
    # the SEC-03 whole-answer check would withhold first: this control isolates the per-fact re-check
    monkeypatch.setattr(engine_module, "reads_lost", lambda deps, current: False)
    body = _workflow_with_revocation(client_factory, full_workspace, "DEMO-SRC-007")
    assert "DEMO-SRC-007" in json.dumps(body.get("system_facts"), ensure_ascii=False)


# --- SEC-08: T33 in the classic tool loop (revocation while the answer runs) ----------------------------------------
@pytest.mark.parametrize("m14", [True, False], ids=["m14-on", "m14-off"])
def test_sec08_a_source_lost_during_the_tool_loop_never_reaches_the_answer(
    client_factory: Callable[..., TestClient], tmp_path: Path, m14: bool
) -> None:
    client = _scripted_client(client_factory, _role_corpus(tmp_path), m14=m14)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    repo = HidingRepository(container.knowledge._repository)
    container.knowledge._repository = repo
    executor = container.assistant._tool_loop._executor
    original = executor.execute

    async def revoke_after(*args: Any, **kwargs: Any) -> ToolResult:
        result = await original(*args, **kwargs)
        repo.hidden.add(H)  # the reader loses H right after the tool read it
        return result

    executor.execute = revoke_after
    body = client.post(
        "/api/assistant/ask", json={"question": f"Почему {A} связан с {B}?"}, headers=HB
    ).json()
    assert not _leaks(body), _leaks(body)
    assert "часть прочитанных источников стала недоступна" in body["answer"]
    assert all(step["result_count"] is None for step in body["tool_steps"])


def test_sec08_without_a_revocation_the_tool_loop_answer_is_unchanged(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = _scripted_client(client_factory, _role_corpus(tmp_path), m14=True)
    body = client.post(
        "/api/assistant/ask", json={"question": f"Почему {A} связан с {B}?"}, headers=HB
    ).json()
    assert _leaks(body) and "недоступна во время ответа" not in body["answer"]
    assert any(step["result_count"] for step in body["tool_steps"])


# --- SEC-07: what the orchestrator names about a source is re-checked before the answer -------------------------------
def test_sec07_an_excluded_source_lost_during_the_workflow_is_not_named(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    from app.evaluation.m13_doubles import RestrictedTagRepository

    kb = tmp_path / "m13-kb"
    shutil.copytree(Path(__file__).resolve().parents[2] / "fixtures" / "m13" / "knowledge", kb)
    client = client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    repo = HidingRepository(RestrictedTagRepository(container.knowledge._repository))
    container.knowledge._repository = repo
    question, draft = "Можно ли считать черновик по частоте подтверждением?", "SYN-DRF-001"
    ask = {"question": question, "skill_id": "gap_audit"}
    before = client.post("/api/assistant/ask", json=ask, headers=HB).json()
    assert draft in {x["document_id"] for x in before["excluded_sources"]}, "precondition"
    specialists = container.orchestrator.specialists

    def revoking(name: str) -> Any:
        async def run(ctx: Any, step: Any) -> StepOutput:
            out = await specialists[name](ctx, step)
            repo.hidden.add(draft)
            return out

        return run

    container.orchestrator.specialists = {name: revoking(name) for name in specialists}
    body = client.post("/api/assistant/ask", json=ask, headers=HB).json()
    assert draft not in json.dumps(body, ensure_ascii=False)
