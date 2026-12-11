"""M14 final RC-1 (graph question understanding): the graph specialist finds the entities a question names in an
inflected form, and a question about an integration's own data gets its reads/writes next to the path.

Live series b51601c: «Как показание, которое абонент ввёл в личном кабинете, доходит до начислений?» named no entity
for the graph — the labels «личный кабинет» and «Начисления» were matched only letter for letter, so «личном кабинете»
and «начислений» missed them; «Откуда читает и куда пишет поток CATIA → Catalog? …» resolved the flow and CATIA, and
the answer got only the path between them — the flow's write target was never looked at.

Isolated synthetic base (no fixture copy); mock provider, no network.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.services import graph_ops as ops

H = {"X-SKH-Client": "test"}

DOC = """---
id: SYNG-INT-901
title: "Поток передачи показаний SYN"
type: integration
status: approved
owner: q-team
version: "1.0"
synthetic: true
reviewed_at: 2026-11-01
updated_at: 2026-11-01
tags: [graph-final]
entities:
  - {key: SYS-QLK, kind: system, name: Личный кабинет клиента, aliases: [личный кабинет]}
  - {key: DS-QCH, kind: dataset, name: Начисления}
  - {key: SYS-QSB, kind: system, name: Сбор}
  - {key: INT-QLM, kind: integration, name: Передача показаний}
entity_relations:
  - {subject: INT-QLM, predicate: reads_from, object: SYS-QLK, quote: "Передача показаний читает показания из личного кабинета клиента"}
  - {subject: INT-QLM, predicate: writes_to, object: DS-QCH, quote: "записывает их в набор Начисления"}
---

# Поток передачи показаний SYN

Передача показаний читает показания из личного кабинета клиента и записывает их в набор Начисления.
Система Сбор принимает файлы от партнёров.
"""

INFLECTED = "Как показание из личного кабинета доходит до начислений?"
INTEGRATION = (
    "Откуда читает и куда пишет поток Передача показаний? Передаёт ли он что-нибудь обратно в личный кабинет?"
)
PATH = "Проследи путь данных от потока Передача показаний до системы личный кабинет."


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "graph-final-knowledge"
    (root / "graph").mkdir(parents=True)
    (root / "graph" / "SYNG-INT-901.md").write_text(DOC, encoding="utf-8")
    return root


def _client(factory: Callable[..., TestClient], kb: Path, *, m14: bool = True) -> TestClient:
    return factory(
        local_knowledge_dir=kb,
        m13_orchestration_enabled=True,
        m14_graph_evidence_enabled=m14,
        entity_graph_enabled=True,
    )


def _ask(client: TestClient, question: str) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": "explain_graph"}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json()["workflow"] or {})


def _edges(workflow: dict[str, Any]) -> set[tuple[str, str, str]]:
    return {
        (str(link.get("source")), str(link.get("relation")), str(link.get("target")))
        for link in workflow.get("links") or []
        if link.get("graph") == "entity"
    }


def _labels(client: TestClient, question: str, *, inflected: bool) -> list[str]:
    container: Any = client.app.state.container  # type: ignore[attr-defined]

    async def run() -> list[str]:
        snap = await container.knowledge.snapshot(container.demo_user())
        egraph = await container.entity_graph.graph_for(snap, "")
        return ops.mentioned_labels(egraph, question, inflected=inflected)

    return asyncio.run(run())


READS = ("ent:integration:INT-QLM", "reads_from", "ent:system:SYS-QLK")
WRITES = ("ent:integration:INT-QLM", "writes_to", "ent:dataset:DS-QCH")


# --- G1: an inflected name ---------------------------------------------------------------------------------------------
def test_inflected_names_of_the_question_are_found(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    client = _client(client_factory, kb)
    assert _labels(client, INFLECTED, inflected=True) == ["личный кабинет", "начисления"]


def test_without_inflection_the_matching_stays_letter_for_letter(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    """Negative control: the default (also used by the experimental semantic profiles) is unchanged."""
    client = _client(client_factory, kb)
    assert _labels(client, INFLECTED, inflected=False) == []


def test_a_word_that_only_begins_like_a_label_is_not_its_mention(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    """Negative control: «сборка» is not a form of «Сбор» (the stems differ), «Сбора» is."""
    client = _client(client_factory, kb)
    assert _labels(client, "Где хранится сборка отчёта?", inflected=True) == []
    assert _labels(client, "Откуда приходят файлы системы Сбора?", inflected=True) == ["сбор"]


def test_a_word_inside_a_hyphenated_identifier_is_no_mention(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    """Negative control (regression of the M14 graph specialist test on INT-ARIS-NIGHTLY): «сбора» inside
    «SYN-СБОРА-7» is a part of an identifier, as in the exact match; a label never runs across one."""
    client = _client(client_factory, kb)
    assert _labels(client, "Что известно о SYN-СБОРА-7?", inflected=True) == []
    assert _labels(client, "Личный SYN-X-1 кабинет?", inflected=True) == []


def test_the_graph_answers_a_question_that_names_its_entities_inflected(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    workflow = _ask(_client(client_factory, kb), INFLECTED)
    assert {READS, WRITES} <= _edges(workflow), workflow.get("links")


# --- G3: an integration's own reads and writes next to the path ---------------------------------------------------------
def test_an_integration_question_gets_its_own_reads_and_writes_next_to_the_path(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    edges = _edges(_ask(_client(client_factory, kb), INTEGRATION))
    assert READS in edges
    assert WRITES in edges, edges


def test_a_path_question_keeps_only_the_path(client_factory: Callable[..., TestClient], kb: Path) -> None:
    """Negative control: «какой путь …» is answered by the path between the two named ends."""
    edges = _edges(_ask(_client(client_factory, kb), PATH))
    assert READS in edges
    assert WRITES not in edges, edges


def test_m14_off_uses_no_entity_graph(client_factory: Callable[..., TestClient], kb: Path) -> None:
    """Negative control: without M14 the graph specialist reads the document graph only."""
    assert _edges(_ask(_client(client_factory, kb, m14=False), INTEGRATION)) == set()
