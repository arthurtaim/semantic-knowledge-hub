"""M14.1 independent test pass — graph answers on tiny synthetic worlds (T01, T03, T07, T09, T11, T31, T44).

Deterministic level: the full /api/assistant/ask path with the mock provider (no model reasoning), or graph_ops on
projection dataclasses. Each world is written per test (synthetic, `synthetic: true`); the M14 logistics corpus
(fixtures/m14/knowledge) is used only where its shape is the point (the two «Шлюз» gateways). Every test names its
row; every guard has a negative control (an in-test monkeypatch that removes it, or a recorded manual mutation)."""

from __future__ import annotations

import json
import random
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.orchestration.specialists import graph as graph_specialist
from app.services import graph_ops as ops
from tests.support import m141_te as te
from tests.test_m14_graph_ops import _egraph, _entity, _rel

CORPUS = Path(__file__).resolve().parents[2] / "fixtures" / "m14" / "knowledge"


def _sys(doc_id: str, key: str, name: str, aliases: tuple[str, ...] = (), status: str = "approved") -> str:
    alias = (
        f"    aliases: [{', '.join(json.dumps(a, ensure_ascii=False) for a in aliases)}]\n" if aliases else ""
    )
    return te.doc(
        doc_id,
        name,
        status=status,
        doc_type="source",
        front=f'entities:\n  - key: {key}\n    kind: system\n    name: "{name}"\n{alias}',
        body=f"Система {name} учитывается в каталоге как {key}.",
    )


def _integration(
    doc_id: str, key: str, name: str, rels: list[tuple[str, str]], status: str = "approved"
) -> str:
    lines = "".join(f"  - subject: {key}\n    predicate: {p}\n    object: {o}\n" for p, o in rels)
    return te.doc(
        doc_id,
        name,
        status=status,
        front=f'entities:\n  - key: {key}\n    kind: integration\n    name: "{name}"\nentity_relations:\n{lines}',
        body=f"Интеграция «{name}» передаёт данные по расписанию.",
    )


def _process(
    doc_id: str, depends_on: str | None = None, references: str | None = None, body: str = ""
) -> str:
    front = ""
    if depends_on:
        front = f"relations:\n  depends_on: [{depends_on}]\n"
    if references:
        front += f"related_ids: [{references}]\n"
    return te.doc(
        doc_id, f"Процесс {doc_id[-3:]}", doc_type="process", front=front, body=body or "Процесс описан."
    )


# --- T01: a text question needs no graph ---------------------------------------------------------------------------------
FACT = "Витрина продаж TEF-DS-001 обновляется ежедневно в 06:00 по московскому времени."


@pytest.fixture
def text_world(tmp_path: Path) -> Path:
    return te.world(
        tmp_path / "t01",
        {
            "TEF-DS-001": te.doc("TEF-DS-001", "Витрина продаж", doc_type="dataset", body=FACT),
            "TEF-SRC-001": _sys("TEF-SRC-001", "SYS-TEF-A", "Касса"),
            "TEF-INT-001": _integration(
                "TEF-INT-001", "INT-TEF-A", "Касса в хранилище", [("reads_from", "SYS-TEF-A")]
            ),
        },
    )


def _text_answer(body: dict[str, Any]) -> tuple[list[tuple[str, str]], str]:
    wf = body["workflow"]
    quotes = [(e["document_id"], e["quote"]) for e in wf["evidence"] if e.get("quote")]
    return quotes, wf["state"]


def test_t01_a_text_question_is_answered_from_text_with_or_without_the_graph(
    client_factory: Callable[..., TestClient], text_world: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T01: a question about a value the text states (no relation asked) is answered by its verbatim quote; the graph is
    not required — with the entity graph off, with its projection failing, and with M14 off the quotes are the same,
    and no graph element (link, path, derived flow, «нет связей») is added to a text answer."""
    question = "Как часто обновляется витрина продаж TEF-DS-001?"
    on = te.ask(te.client(client_factory, text_world), question, "research_compare")
    quotes, state = _text_answer(on)
    assert quotes == [("TEF-DS-001", FACT)] and state == "completed"
    assert on["workflow"]["links"] == on["workflow"]["paths"] == on["workflow"]["derived_flows"] == []
    assert "связ" not in on["answer"].split("Область проверки")[0]
    no_graph = te.ask(
        te.client(
            client_factory, text_world, entity_graph_enabled=False, relationship_discovery_enabled=False
        ),
        question,
        "research_compare",
    )
    m13 = te.ask(te.client(client_factory, text_world, m14=False), question, "research_compare")
    failing = te.client(client_factory, text_world)

    async def broken(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("projection build failed")

    monkeypatch.setattr(te.container(failing).entity_graph, "current_for", broken)
    broken_graph = te.ask(failing, question, "research_compare")
    for other in (no_graph, m13, broken_graph):
        assert _text_answer(other) == (quotes, state)


# --- T03: the corpus's two «Шлюз» gateways stay ambiguous in the answer ----------------------------------------------------
@pytest.fixture
def grf(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "grf"
    shutil.copytree(CORPUS, kb)
    return te.client(client_factory, kb)


def _picks_a_gateway(body: dict[str, Any]) -> list[str]:
    """What would show that the server chose one of the two gateways by itself."""
    wf = body["workflow"]
    errors = []
    ends = {e for link in wf["links"] for e in (link["source"], link["target"])}
    ends |= {e for f in wf["derived_flows"] for e in (f["source"], f["target"])}
    if ends & {"ent:system:SYS-GW-NORTH", "ent:system:SYS-GW-SOUTH"}:
        errors.append("a link or flow of one gateway")
    line = next((x for x in body["answer"].splitlines() if "неоднозначн" in x), "")
    if not ("SYS-GW-NORTH" in line and "SYS-GW-SOUTH" in line):
        errors.append("the ambiguity line does not name both candidates")
    return errors


def test_t03_the_shared_alias_of_two_gateways_is_named_ambiguous_never_picked(grf: TestClient) -> None:
    """T03 (fixture GRF-SRC-007): «Шлюз» is the alias of SYS-GW-NORTH and SYS-GW-SOUTH. The answer names both as
    ambiguous candidates and shows no link or flow of either."""
    body = te.ask(grf, "Кто передаёт данные в Шлюз?")
    assert _picks_a_gateway(body) == []
    assert body["confidence"] != "supported"


def test_t03_mutation_control_a_resolver_that_picks_the_first_candidate_is_caught(
    grf: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = ops.resolve_entity

    def first(*args: Any, **kwargs: Any) -> ops.Resolution:
        found = original(*args, **kwargs)
        if found.status == "ambiguous":
            return ops.Resolution("resolved", found.candidates[:1], 1, False)
        return found

    monkeypatch.setattr(ops, "resolve_entity", first)
    monkeypatch.setattr(graph_specialist.ops, "resolve_entity", first, raising=False)
    import app.services.graph_tool_m14 as tool

    monkeypatch.setattr(tool.ops, "resolve_entity", first, raising=False)
    body = te.ask(grf, "Кто передаёт данные в Шлюз?")
    assert _picks_a_gateway(body) != []


# --- T07: references keep their exact direction; an incoming question shows no outgoing quote ---------------------------
@pytest.fixture
def ref_world(tmp_path: Path) -> Path:
    return te.world(
        tmp_path / "t07",
        {
            "TEA-DOC-001": _process(
                "TEA-DOC-001", references="TEA-DOC-002", body="Витрина строится по правилам [[TEA-DOC-002]]."
            ),
            "TEA-DOC-002": _process("TEA-DOC-002", body="Правила расчёта выручки описаны здесь."),
            "TEA-DOC-003": _process(
                "TEA-DOC-003", references="TEA-DOC-001", body="Отчёт берёт данные из [[TEA-DOC-001]]."
            ),
        },
    )


def _direction_errors(body: dict[str, Any], asked: str) -> list[str]:
    """Each reference link of the asked document is the declared arrow: `out` ⇔ the asked document declares it."""
    errors = []
    for link in body["workflow"]["links"]:
        if link["relation"] != "references":
            continue
        if link["source"] == asked and link["direction"] != "out":
            errors.append(f"{link['source']}→{link['target']} is {link['direction']}, expected out")
        if link["target"] == asked and link["direction"] != "in":
            errors.append(f"{link['source']}→{link['target']} is {link['direction']}, expected in")
    if not body["workflow"]["links"]:
        errors.append("no links")
    return errors


def test_t07_every_reference_keeps_its_declared_direction(
    client_factory: Callable[..., TestClient], ref_world: Path
) -> None:
    """T07: TEA-DOC-001 references TEA-DOC-002 (outgoing) and is referenced by TEA-DOC-003 (incoming); the link rows keep
    the declared arrow and the «ссылаются» line names only the incoming document."""
    body = te.ask(te.client(client_factory, ref_world), "Какие документы ссылаются на TEA-DOC-001?")
    assert _direction_errors(body, "TEA-DOC-001") == []
    pairs = {(x["source"], x["target"]) for x in body["workflow"]["links"]}
    assert ("TEA-DOC-003", "TEA-DOC-001") in pairs and ("TEA-DOC-001", "TEA-DOC-003") not in pairs
    line = next(x for x in body["answer"].splitlines() if x.startswith("На TEA-DOC-001 ссылаются"))
    assert "TEA-DOC-003" in line and "TEA-DOC-002" not in line


def test_t07_mutation_control_a_swapped_link_direction_is_caught(
    client_factory: Callable[..., TestClient], ref_world: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = graph_specialist._link
    monkeypatch.setattr(
        graph_specialist, "_link", lambda row, d: original(row, {"in": "out", "out": "in"}.get(d, d))
    )
    body = te.ask(te.client(client_factory, ref_world), "Какие документы ссылаются на TEA-DOC-001?")
    assert _direction_errors(body, "TEA-DOC-001") != []


def _script_frame(c: TestClient, frame: dict[str, Any]) -> None:
    provider: Any = te.container(c).assistant.provider
    provider.supports_workflow_planning = True

    async def plan(request: Any, *, max_chars: int) -> str:
        steps = [{"id": "s1", "task": "graph_analysis", "goal": "входящие ссылки"}]
        return json.dumps({"steps": steps, "frame": frame}, ensure_ascii=False)

    provider.plan_workflow = plan


@pytest.mark.parametrize("planner", ["rules", "model"])
@pytest.mark.xfail(
    strict=True,
    reason="T07: an incoming-references question («кто ссылается на X») still shows X's OUTGOING reference and quotes "
    "it as a verified fact — the document graph has no direction narrowing, neither from the rules nor from a model "
    "frame with direction «to»",
)
def test_t07_an_incoming_question_shows_no_outgoing_link_or_quote(
    client_factory: Callable[..., TestClient], ref_world: Path, planner: str
) -> None:
    c = te.client(client_factory, ref_world)
    if planner == "model":
        _script_frame(c, {"documents": [], "direction": "to", "goal": "relation", "time": "current"})
    body = te.ask(c, "Какие документы ссылаются на TEA-DOC-001?")
    outgoing = [x for x in body["workflow"]["links"] if x["source"] == "TEA-DOC-001"]
    assert outgoing == []
    assert "TEA-DOC-002" not in te.text_of(body["workflow"]["evidence"])


# --- T09: a dependency chain is a path of two declared edges, marked as a chain (an inference), never an A–C edge -------
@pytest.fixture
def chain_world(tmp_path: Path) -> Path:
    docs = {
        f"TED-DOC-00{n}": _process(f"TED-DOC-00{n}", depends_on=f"TED-DOC-00{n + 1}" if n < 8 else None)
        for n in range(1, 9)
    }
    return te.world(tmp_path / "t09", docs)


def _chain_errors(body: dict[str, Any]) -> list[str]:
    wf = body["workflow"]
    errors = []
    paths = wf["paths"]
    if len(paths) != 1:
        return [f"{len(paths)} paths"]
    path = paths[0]
    if path["meaning"] != "dependency" or path["nodes"] != ["TED-DOC-001", "TED-DOC-002", "TED-DOC-003"]:
        errors.append(f"path {path['meaning']} {path['nodes']}")
    if len(path["edge_ids"]) != 2:
        errors.append("the path is not two edges")
    if any({x["source"], x["target"]} == {"TED-DOC-001", "TED-DOC-003"} for x in wf["links"]):
        errors.append("a direct A–C link")
    if any(c.get("subject") == "TED-DOC-001" and c.get("object") == "TED-DOC-003" for c in wf["claims"]):
        errors.append("a direct A–C claim")
    if any(
        len(c.get("derivation_edge_ids") or []) != 1 for c in wf["claims"] if c.get("derivation_edge_ids")
    ):
        errors.append("a link claim stands on more than its own edge")
    header = next((x for x in body["answer"].splitlines() if x.startswith("Путь 1")), "")
    for needed in (
        "TED-DOC-001",
        "TED-DOC-003",
        "цепочк",
        "не является новой связью",
        "не означает причинность",
    ):
        if needed not in header:
            errors.append(f"the path header lacks {needed!r}")
    return errors


def test_t09_a_dependency_chain_is_shown_as_a_marked_chain_never_a_direct_edge(
    client_factory: Callable[..., TestClient], chain_world: Path
) -> None:
    """T09: A depends_on B, B depends_on C. The answer is one path A–B–C of two declared edges (meaning «dependency»),
    its header says it is a chain of declared links (the inference is marked, not a new link) and no A–C link or claim
    exists. Negative control: manual mutation of `compose._path_header` (see MATRIX_M141_v2)."""
    body = te.ask(te.client(client_factory, chain_world), "Как связаны TED-DOC-001 и TED-DOC-003?")
    assert _chain_errors(body) == []


# --- T31: a search stopped at a bound is partial, never «no link» --------------------------------------------------------
def _says_absent(body: dict[str, Any]) -> bool:
    return any(
        "не найдено" in line and "не установлено" not in line and "в пределах обхода" not in line
        for line in body["answer"].splitlines()
        if "TED-DOC-008" in line
    )


def test_t31_a_path_beyond_the_bound_is_partial_and_never_said_absent(
    client_factory: Callable[..., TestClient], chain_world: Path
) -> None:
    """T31: TED-DOC-001 → … → TED-DOC-008 is 7 edges, one more than the path bound (6). The answer is partial, says the
    search stopped at the bound and that absence is not established; it never says the link does not exist."""
    body = te.ask(te.client(client_factory, chain_world), "Как связаны TED-DOC-001 и TED-DOC-008?")
    assert body["workflow"]["state"] == "completed_partial"
    assert not _says_absent(body)
    line = next(x for x in body["answer"].splitlines() if "TED-DOC-008" in x and "предел" in x)
    assert "не установлено" in line


def test_t31_mutation_control_a_cut_search_reported_as_finished_says_absent(
    client_factory: Callable[..., TestClient], chain_world: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = ops.paths_between

    def finished(*args: Any, **kwargs: Any) -> ops.PathResult:
        found = original(*args, **kwargs)
        if found.status == "not_found_within_bounds":
            return ops.PathResult("not_found", [], found.mode, ops.Work(ops.DEFAULT_CAPS))
        return found

    monkeypatch.setattr(ops, "paths_between", finished)
    body = te.ask(te.client(client_factory, chain_world), "Как связаны TED-DOC-001 и TED-DOC-008?")
    assert _says_absent(body)


def test_t31_a_neighbourhood_cut_at_the_page_says_it_is_incomplete(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """T31: a hub with 14 integrations writing into it — more than one page of links (12): the answer is partial and
    says the links are shown incompletely; it never says the hub has no links."""
    rels = "".join(
        f'  - key: INT-TEH-{n:02d}\n    kind: integration\n    name: "Поток {n:02d}"\n' for n in range(14)
    )
    decl = "".join(
        f"  - subject: INT-TEH-{n:02d}\n    predicate: writes_to\n    object: SYS-TEH-HUB\n"
        for n in range(14)
    )
    kb = te.world(
        tmp_path / "t31",
        {
            "TEH-SRC-001": _sys("TEH-SRC-001", "SYS-TEH-HUB", "Хаб отчётности"),
            "TEH-INT-001": te.doc(
                "TEH-INT-001", "Потоки в хаб", front=f"entities:\n{rels}entity_relations:\n{decl}"
            ),
        },
    )
    body = te.ask(te.client(client_factory, kb), "Какие связи у системы Хаб отчётности?")
    wf = body["workflow"]
    assert wf["links"] and wf["state"] == "completed_partial"
    assert any("Хаб отчётности" in x and "не полностью" in x for x in body["answer"].splitlines())
    assert "нет связей" not in body["answer"]


# --- T11 (EV3): a derived flow over a draft half is a labelled hypothesis -------------------------------------------------
def test_t11_a_derived_flow_with_an_unapproved_edge_is_a_labelled_hypothesis_claim(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """T11 / EV3: «Альфа → Бета» is declared in an approved document, «Гамма → Бета» only in a draft. With drafts
    included, the draft flow is shown, but its claim is a hypothesis (mapping hypothesis, support partial, modality
    unknown) and its line says it is not confirmed knowledge; without drafts it is absent. Negative control: manual
    mutation of `evidence_map.map_claims` (see MATRIX_M141_v2)."""
    kb = te.world(
        tmp_path / "t11",
        {
            "TEB-SRC-001": _sys("TEB-SRC-001", "SYS-TEB-A", "Система Альфа", ("Альфа",)),
            "TEB-SRC-002": _sys("TEB-SRC-002", "SYS-TEB-B", "Система Бета", ("Бета",)),
            "TEB-SRC-003": _sys("TEB-SRC-003", "SYS-TEB-C", "Система Гамма", ("Гамма",)),
            "TEB-INT-001": _integration(
                "TEB-INT-001",
                "INT-TEB-AB",
                "Альфа в Бета",
                [("reads_from", "SYS-TEB-A"), ("writes_to", "SYS-TEB-B")],
            ),
            "TEB-INT-002": _integration(
                "TEB-INT-002",
                "INT-TEB-CB",
                "Гамма в Бета",
                [("reads_from", "SYS-TEB-C"), ("writes_to", "SYS-TEB-B")],
                status="draft",
            ),
        },
    )
    c = te.client(client_factory, kb)
    question = "Кто передаёт данные в Систему Бета?"
    strict = te.ask(c, question)
    assert {f["via"] for f in strict["workflow"]["derived_flows"]} == {"ent:integration:INT-TEB-AB"}
    wide = te.ask(c, question, include_drafts=True)
    flows = {f["via"]: f for f in wide["workflow"]["derived_flows"]}
    assert set(flows) == {"ent:integration:INT-TEB-AB", "ent:integration:INT-TEB-CB"}
    assert flows["ent:integration:INT-TEB-CB"]["eligibility"] == "declared_unapproved"
    claims = {c["value"]: c for c in wide["workflow"]["claims"] if c.get("predicate") == "data_flow"}
    draft, approved = claims["ent:integration:INT-TEB-CB"], claims["ent:integration:INT-TEB-AB"]
    assert (draft["kind"], draft["mapping"], draft["support"], draft["modality"]) == (
        "derived",
        "hypothesis",
        "partial",
        "unknown",
    )
    assert (approved["mapping"], approved["support"]) == ("derived", "supported")
    flow_lines = [x for x in wide["answer"].splitlines() if x.startswith("— «Система Гамма» →")]
    assert len(flow_lines) == 1 and "не подтверждённое знание" in flow_lines[0]
    assert not [
        x for x in wide["answer"].splitlines() if x.startswith("— «Система Альфа» →") and "не подтвержд" in x
    ]


# --- T44: neighbourhood pages are stable and complete ---------------------------------------------------------------------
HUB = "ent:system:HUB"


def _hub(order: int) -> Any:
    entities = [_entity("system", "HUB")] + [_entity("integration", f"I{n:03d}") for n in range(120)]
    relations = [_rel(f"ent:integration:I{n:03d}", "writes_to", HUB) for n in range(120)]
    random.Random(order).shuffle(relations)  # noqa: S311 — a reproducible declaration order, not a secret
    return _egraph(entities, relations)


def _pages(graph: Any, limit: int) -> list[list[str]]:
    adj = ops.entity_adjacency(graph, predicates=None, eligible=ops.ELIGIBLE_DEFAULT)
    pages, cursor = [], 0
    while True:
        hood = ops.neighbourhood(adj, HUB, cursor=cursor, limit=limit)
        pages.append([s.edge.id for s in hood.steps])
        if hood.next_cursor is None:
            return pages
        assert hood.next_cursor == cursor + limit
        cursor = hood.next_cursor


def test_t44_neighbourhood_pagination_is_deterministic_complete_and_disjoint() -> None:
    """T44: 120 edges of a hub paged by 50: the pages cover every edge exactly once, the last page has no next cursor,
    and two projections with the same edges declared in a different order give identical pages."""
    first, second = _pages(_hub(1), 50), _pages(_hub(2), 50)
    assert first == second
    flat = [e for page in first for e in page]
    assert [len(p) for p in first] == [50, 50, 20]
    assert len(flat) == len(set(flat)) == 120


def test_t44_mutation_control_an_unsorted_adjacency_gives_different_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ops, "_incident", lambda graph, adjacency, side, node: tuple(adjacency.get(node) or [])
    )
    assert _pages(_hub(1), 50) != _pages(_hub(2), 50)
