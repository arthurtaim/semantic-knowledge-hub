"""SEC-02 probe: T33 two-world differential for the M14 explain_graph workflow.

World R (revoked during generation): the reader sees DEMO-INT-001 when the workflow pins its snapshot; the graph step
runs; then the reader loses DEMO-INT-001 (before the re-check / the final event).
World N (never): DEMO-INT-001 is hidden from the very first snapshot.
docs/m14/05 T33: «ACL revoke после retrieval до финальной выдачи — не выводить ID/title/path/count/цитату/derived claim;
нейтральная причина». For the reader without access every observable output should equal world N (or be neutrally
withheld). We diff the final response and the stream events, timing/ids normalised.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.orchestration.specialists import StepOutput
from tests.test_m14_graph_specialist import HidingRepository

H = {"X-SKH-Client": "test"}
LOST = "DEMO-INT-001"
VOLATILE = {"operation_id", "duration_ms", "as_of", "elapsed_ms", "created_at", "answered_at", "ms", "request_id"}


def _norm(x: Any) -> Any:
    if isinstance(x, dict):
        return {k: _norm(v) for k, v in x.items() if k not in VOLATILE}
    if isinstance(x, list):
        return [_norm(v) for v in x]
    if isinstance(x, str):
        return x.replace(f":-{LOST}", "")  # the double's snapshot version label
    return x


def _client(factory: Callable[..., TestClient], kb: Path) -> TestClient:
    client = factory(local_knowledge_dir=kb, m13_orchestration_enabled=True, m14_graph_evidence_enabled=True)
    container: Any = client.app.state.container
    container.knowledge._repository = HidingRepository(container.knowledge._repository)
    return client


def _diff(a: Any, b: Any, path: str = "") -> list[str]:
    out: list[str] = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            out += _diff(a.get(k, "<absent>"), b.get(k, "<absent>"), f"{path}.{k}")
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            out += _diff(x, y, f"{path}[{i}]")
    elif a != b:
        out.append(f"{path}: R={json.dumps(a, ensure_ascii=False)[:300]} | N={json.dumps(b, ensure_ascii=False)[:300]}")
    return out


QUESTIONS = ["Кто отправляет данные в Data Catalog?", "Как данные из ARIS попадают в Catalog?"]


@pytest.mark.parametrize("question", QUESTIONS)
def test_sec02_t33_world_r_equals_world_n(
    client_factory: Callable[..., TestClient], full_workspace: Path, question: str
) -> None:
    # world R
    r_client = _client(client_factory, full_workspace)
    container = r_client.app.state.container
    original = container.orchestrator.specialists["graph_analysis"]

    async def revoke_after(ctx: Any, step: Any) -> StepOutput:
        output = await original(ctx, step)
        container.knowledge._repository.hidden.add(LOST)
        return output

    container.orchestrator.specialists = {**container.orchestrator.specialists, "graph_analysis": revoke_after}
    r_events = [
        json.loads(line)
        for line in r_client.post(
            "/api/assistant/ask/stream", json={"question": question, "skill_id": "explain_graph"}, headers=H
        ).text.splitlines()
        if line.strip()
    ]
    # world N
    n_client = _client(client_factory, full_workspace)
    n_client.app.state.container.knowledge._repository.hidden.add(LOST)
    n_events = [
        json.loads(line)
        for line in n_client.post(
            "/api/assistant/ask/stream", json={"question": question, "skill_id": "explain_graph"}, headers=H
        ).text.splitlines()
        if line.strip()
    ]
    print(f"\n=== {question}")
    print("R event types:", [e.get("type") for e in r_events])
    print("N event types:", [e.get("type") for e in n_events])
    r_final = next(e for e in r_events if e.get("type") == "final")["response"]
    n_final = next(e for e in n_events if e.get("type") == "final")["response"]
    print("R answer:\n" + r_final["answer"])
    print("N answer:\n" + n_final["answer"])
    diffs = _diff(_norm([e for e in r_events if e.get("type") != "final"]), _norm([e for e in n_events if e.get("type") != "final"]), "events")
    diffs += _diff(_norm(r_final), _norm(n_final), "final")
    for d in diffs:
        print("DIFF", d)
    text = json.dumps(r_events, ensure_ascii=False)
    print("R names the lost document anywhere in the stream:", LOST in text)
    assert not diffs, f"{len(diffs)} observable differences between world R and world N"
