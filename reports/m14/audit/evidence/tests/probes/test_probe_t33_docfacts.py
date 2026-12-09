"""Auditor probe (scratch only): T33 for DOCUMENT-graph facts/links. A linked document revoked during the workflow must
not reach the answer. Run with and without an in-memory mutant of `recheck_facts` that skips `_names_lost_document`."""
from __future__ import annotations

import json
import os
from typing import Any

import pytest

from app.orchestration import engine, graph_check
from app.orchestration.specialists import StepOutput
from tests.test_m14_graph_specialist import _ask, _client, _container

LOST = os.environ.get("PROBE_LOST", "DEMO-SRC-007")
QUESTION = os.environ.get("PROBE_Q", "Какие связи у DEMO-INT-001?")


def _skip_lost_document_check(facts: Any, now: Any) -> Any:
    kept = []
    for fact in facts:
        if now.current is None:
            if fact.tool != graph_check.GRAPH_TOOL:
                kept.append(fact)
            continue
        if not now.names_hold(fact.named_by):  # mutant: no _names_lost_document
            continue
        if fact.source == "skh_entity_graph" and not graph_check._entity_fact_ok(fact, now):
            continue
        kept.append(fact)
    return kept


@pytest.mark.parametrize("mutant", [False, True])
def test_probe(client_factory: Any, full_workspace: Any, monkeypatch: pytest.MonkeyPatch, mutant: bool) -> None:
    client = _client(client_factory, full_workspace, m14=True)
    before = _ask(client, QUESTION)
    assert LOST in json.dumps(before, ensure_ascii=False), "precondition: the answer names the document"
    if mutant:
        monkeypatch.setattr(engine, "recheck_facts", _skip_lost_document_check)
    container = _container(client)
    original = container.orchestrator.specialists["graph_analysis"]

    async def revoke_after(ctx: Any, step: Any) -> StepOutput:
        out = await original(ctx, step)
        container.knowledge._repository.hidden.add(LOST)
        return out

    container.orchestrator.specialists = {**container.orchestrator.specialists, "graph_analysis": revoke_after}
    body = _ask(client, QUESTION)
    text = json.dumps(body, ensure_ascii=False)
    where = [k for k in ("answer", "system_facts", "workflow", "citations") if LOST in json.dumps(body.get(k), ensure_ascii=False)]
    print(f"\nmutant={mutant} lost={LOST} leaks_in={where} dropped={body['workflow']['dropped_links']}")
    assert LOST not in text, f"leak of {LOST} in {where}"
