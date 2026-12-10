"""M14.1 F-141-03 (live pilot): a question about a multi-step chain gets a path search, not one step of neighbours.

The live model framed «Через какие системы и потоки остатки склада попадают в DWH?» as a one-step relation; the graph
step walked one hop and the path WMS → ERP → DWH was never searched. The fix is semantic first: the frame has a `path`
goal the model chooses by meaning; the graph step then walks the chain along the data direction from the one named end
to the far end and asks the typed path search for it. When the model still frames such a question as a one-step
relation, the step corrects its own plan from the EVIDENCE: a subject of the frame the first step did not reach makes
it extend once along the asked direction (trace reason `chain_extension`). A one-step question stays one step.
Every walk goes through the same reader-scoped graph tool: statuses and exclusions bound it as any graph call.
Synthetic corpus (fixtures/m14/knowledge) only."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.orchestration.frame import question_goal

CORPUS = Path(__file__).resolve().parents[2] / "fixtures" / "m14" / "knowledge"
H = {"X-SKH-Client": "test"}
CHAIN = [
    "ent:system:SYS-WMS",
    "ent:integration:INT-WMS-ERP",
    "ent:system:SYS-ERP",
    "ent:integration:INT-ERP-DWH",
    "ent:system:SYS-DWH",
]
QUESTION = "Через какие системы и потоки остатки склада попадают в хранилище DWH?"


@pytest.fixture
def client(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "knowledge"
    shutil.copytree(CORPUS, kb)
    return client_factory(
        local_knowledge_dir=kb,
        m13_orchestration_enabled=True,
        m14_graph_evidence_enabled=True,
        entity_graph_enabled=True,
    )


@pytest.fixture
def frame(client: TestClient) -> Iterator[Callable[[dict[str, Any]], None]]:
    """Scripts the model's plan: one graph step and the given frame (what a live model returns)."""
    provider: Any = client.app.state.container.assistant.provider  # type: ignore[attr-defined]

    def use(value: dict[str, Any]) -> None:
        async def plan(request: Any, *, max_chars: int) -> str:
            steps = [{"id": "s1", "task": "graph_analysis", "goal": "цепочка потоков"}]
            return json.dumps({"steps": steps, "frame": value}, ensure_ascii=False)

        provider.supports_workflow_planning = True
        provider.plan_workflow = plan

    yield use
    provider.supports_workflow_planning = False
    provider.__dict__.pop("plan_workflow", None)


def _ask(client: TestClient, question: str) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": "explain_graph"}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _reasons(body: dict[str, Any]) -> list[str]:
    return [r for s in body["workflow"]["trace"]["steps"] for r in s.get("reasons") or []]


def _chains(body: dict[str, Any]) -> list[list[str]]:
    return [p["nodes"] for p in body["workflow"]["paths"] if p["graph"] == "entity"]


def test_f14103_a_path_frame_with_one_resolved_end_walks_the_chain_and_finds_the_typed_path(
    client: TestClient, frame: Callable[[dict[str, Any]], None]
) -> None:
    frame({"subjects": ["остатки склада", "DWH"], "direction": "to", "goal": "path"})
    body = _ask(client, QUESTION)
    assert body["workflow"]["frame"]["goal"] == "path"
    assert CHAIN in _chains(body)  # the confirmed WMS → ERP → DWH, never the draft's direct WMS → DWH
    path = next(p for p in body["workflow"]["paths"] if p["nodes"] == CHAIN)
    assert (path["meaning"], path["confirmed"]) == ("data_flow", True)
    assert "chain_walk" in _reasons(body)


def test_f14103_a_relation_frame_that_leaves_a_subject_unreached_extends_once_along_the_direction(
    client: TestClient, frame: Callable[[dict[str, Any]], None]
) -> None:
    """The pilot's frame: goal «relation». The first step reaches the integration into DWH, not the warehouse the
    question starts from — the step corrects its plan from that evidence instead of answering with one hop."""
    frame({"subjects": ["остатки склада", "DWH"], "direction": "to", "goal": "relation"})
    body = _ask(client, QUESTION)
    assert "chain_extension" in _reasons(body)
    assert CHAIN in _chains(body)


def test_f14103_a_one_step_question_is_not_extended(
    client: TestClient, frame: Callable[[dict[str, Any]], None]
) -> None:
    """Negative control: every subject is reached by the first step — no extension, no chain."""
    frame({"subjects": ["DWH"], "direction": "to", "goal": "relation"})
    body = _ask(client, "Какой поток записывает данные в хранилище DWH?")
    assert "chain_extension" not in _reasons(body) and "chain_walk" not in _reasons(body)
    assert _chains(body) == []


def test_f14103_the_walk_stays_inside_the_statuses_the_reader_included(
    client: TestClient, frame: Callable[[dict[str, Any]], None]
) -> None:
    """Negative control: the draft GRF-INT-004 declares a direct WMS → DWH load; without drafts no walk and no path
    uses it (the same tool, the same admission)."""
    frame({"subjects": ["остатки склада", "DWH"], "direction": "to", "goal": "path"})
    body = _ask(client, QUESTION)
    edges = {link["source"] + ">" + link["target"] for link in body["workflow"]["links"]}
    assert not any("INT-WMS-DWH" in e for e in edges)
    assert all("GRF-INT-004" not in (link.get("declared_in") or []) for link in body["workflow"]["links"])


@pytest.mark.parametrize(
    "question",
    [
        QUESTION,
        "Проследи происхождение датасета Process Overview до исходной системы: через какие документы проходит цепочка?",
        "Как данные из ARIS попадают в Catalog?",
    ],
)
def test_f14103_without_a_model_the_rules_frame_reads_a_chain_question_as_a_path(question: str) -> None:
    """The fallback for a provider without planning (the mock); the model's frame decides by meaning when it plans."""
    assert question_goal(question) == "path"


def test_f14103_the_plan_prompt_offers_the_path_goal_by_meaning() -> None:
    from app.adapters.ai.workflow_protocol import FRAME_RULES

    assert "path" in FRAME_RULES and "нескольких шагов" in FRAME_RULES


@pytest.mark.parametrize("goal", ["path", "relation"])
def test_f14103_an_ambiguous_end_is_named_and_never_reached_by_a_walk(
    client: TestClient, frame: Callable[[dict[str, Any]], None], tmp_path: Path, goal: str
) -> None:
    """Negative control (M14 invariant «an ambiguous name is named, never picked»): «DWH» names two entities; the walk
    from WMS would reach one of them and state a path to an end the server guessed. Neither the walk nor the
    extension runs; the ambiguity is said out loud."""
    source = (tmp_path / "knowledge" / "sources" / "GRF-SRC-003.md").read_text(encoding="utf-8")
    mirror = (
        source.replace("id: GRF-SRC-003", "id: GRF-SRC-093")
        .replace("key: SYS-DWH\n", "key: SYS-DWH-MIRROR\n")
        .replace('name: "Хранилище данных DWH"', 'name: "DWH Mirror"')
        .replace('aliases: ["DWH", "хранилище"]', 'aliases: ["DWH"]')
    )
    (tmp_path / "knowledge" / "sources" / "GRF-SRC-093.md").write_text(mirror, encoding="utf-8")
    frame({"subjects": ["WMS", "DWH"], "direction": "from", "goal": goal})
    body = _ask(client, "Через какие системы данные из WMS попадают в DWH?")
    assert not {"chain_walk", "chain_extension"} & set(_reasons(body))
    assert _chains(body) == [] and not [x for x in body["workflow"]["links"] if x["direction"] == "path"]
    assert any("неоднозначн" in line and "DWH Mirror" in line for line in body["answer"].splitlines())


def test_f14103_without_a_model_frame_the_fork_follows_the_questions_own_words(client: TestClient) -> None:
    """The mock plans nothing: the rules frame says `path` but names no subjects. At the three-way fork above DWH
    (shop, BI, warehouse) the ends the question's own words name («склад» → «Складская система WMS») come first —
    ordering only; before, the cap kept the shop and BI and the asked chain was never searched."""
    body = _ask(client, QUESTION)
    assert body["workflow"]["frame"]["goal"] == "path" and body["workflow"]["frame"]["subjects"] == 0
    assert CHAIN in _chains(body)


def test_f14103_the_fork_order_counts_shared_words_so_a_generic_word_does_not_tie() -> None:
    """«Система учёта» shares one generic word with the question, «Складская система WMS» two: the warehouse comes
    first. Ordering only — both stay candidates."""
    from types import SimpleNamespace

    from app.orchestration.specialists.graph import _subject_rank

    ctx: Any = SimpleNamespace(frame=None, question="Через какие системы остатки склада попадают в DWH?")
    labels = {"a": "Система учёта", "b": "Складская система WMS", "c": "Касса магазина"}
    assert sorted(labels, key=_subject_rank(ctx, labels)) == ["b", "a", "c"]
