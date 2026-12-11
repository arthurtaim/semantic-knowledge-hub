"""M14.1 SEC-03 — the strict two-worlds invariant of the orchestrated assistant (owner decision).

World R: the reader sees DEMO-INT-001 when the workflow pins its snapshot; the graph step reads it; the reader then
loses it before the answer is final. World N: DEMO-INT-001 is hidden from the very first snapshot. Whatever R shows
after the loss must be what N shows, or a NEUTRAL withheld answer that is the same whatever was lost and whatever
the question was — no `dropped_*`, `evidence_checked`, step or trace counter, state or warning computed from what was
read before the loss (docs/M14_GRAPH_EVIDENCE.md §5, §8).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.orchestration import engine as engine_module
from app.orchestration.compose import STATE_NOTES
from app.orchestration.specialists import StepOutput
from tests.test_m14_graph_specialist import HidingRepository

H = {"X-SKH-Client": "test"}
LOST = "DEMO-INT-001"
UNRELATED = "DEMO-GOV-001"  # never read by either question
QUESTIONS = ["Кто отправляет данные в Data Catalog?", "Как данные из ARIS попадают в Catalog?"]
VOLATILE = {"operation_id", "duration_ms", "as_of", "elapsed_ms", "created_at", "answered_at", "request_id"}
VOLATILE |= {"retrieved_at", "ms"}
COUNTERS = {"sources", "tool_calls", "model_calls", "dropped", "kept", "stale"}


def _norm(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _norm(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [_norm(v) for v in value]
    if isinstance(
        value, str
    ):  # the double's snapshot label and the per-client index generation are not the reader's
        return re.sub(r"\bg\d+\b", "g", re.sub(r":-[A-Z0-9,-]+", "", value))
    return value


def _client(factory: Callable[..., TestClient], kb: Path, *, m14: bool) -> TestClient:
    client = factory(local_knowledge_dir=kb, m13_orchestration_enabled=True, m14_graph_evidence_enabled=m14)
    container: Any = client.app.state.container
    container.knowledge._repository = HidingRepository(container.knowledge._repository)
    return client


def _ask(client: TestClient, question: str) -> list[dict[str, Any]]:
    body = {"question": question, "skill_id": "explain_graph"}
    text = client.post("/api/assistant/ask/stream", json=body, headers=H).text
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _world(
    factory: Callable[..., TestClient],
    kb: Path,
    question: str,
    *,
    m14: bool,
    revoke: str | None,
    hidden: str | None,
) -> list[dict[str, Any]]:
    client = _client(factory, kb, m14=m14)
    container: Any = client.app.state.container
    repo: HidingRepository = container.knowledge._repository
    if hidden:
        repo.hidden.add(hidden)
    if revoke:
        original = container.orchestrator.specialists["graph_analysis"]

        async def revoke_after(ctx: Any, step: Any) -> StepOutput:
            output = await original(ctx, step)
            repo.hidden.add(revoke)  # after the read, before the step event and the re-check
            return output

        container.orchestrator.specialists = {
            **container.orchestrator.specialists,
            "graph_analysis": revoke_after,
        }
    return _ask(client, question)


def _final(events: list[dict[str, Any]]) -> dict[str, Any]:
    return dict(next(e for e in events if e.get("type") == "final")["response"])


def _counters_in_events(events: list[dict[str, Any]]) -> list[str]:
    found = []
    for event in events:
        if event.get("type") in (
            "step_completed",
            "step_failed",
        ):  # evidence_checked counts admitted quotes only
            payload = event["step"]
            found += [f"{event['type']}.{k}" for k in payload if k in COUNTERS]
    return found


@pytest.fixture(params=[True, False], ids=["m14", "m13"])
def m14(request: pytest.FixtureRequest) -> bool:
    return bool(request.param)


def test_world_r_is_world_n_or_neutrally_withheld(
    client_factory: Callable[..., TestClient], full_workspace: Path, m14: bool
) -> None:
    neutral: list[Any] = []
    for question in QUESTIONS:
        r = _world(client_factory, full_workspace, question, m14=m14, revoke=LOST, hidden=None)
        n = _world(client_factory, full_workspace, question, m14=m14, revoke=None, hidden=LOST)
        r_final = _final(r)
        title = "ARIS → Catalog: обзор потока"  # the lost document's title
        assert LOST not in json.dumps(r, ensure_ascii=False) and title not in json.dumps(
            r_final, ensure_ascii=False
        )
        assert not _counters_in_events(r) and not _counters_in_events(n)  # live events carry no counts at all
        if _norm(r) == _norm(n):
            continue
        workflow = r_final["workflow"]
        assert workflow["state"] == "sources_changed", workflow["state"]
        assert r_final["system_facts"] == [] and r_final["citations"] == []
        assert (
            r_final["answer"] == STATE_NOTES["sources_changed"] and r_final["warnings"] == []
        )  # the reason only
        for key in (
            "evidence",
            "claims",
            "conflicts",
            "gaps",
            "links",
            "derived_flows",
            "profiles",
            "next_actions",
        ):
            assert workflow[key] == [], key
        for key in (
            "dropped_links",
            "dropped_evidence",
            "suppressed_profiles",
            "unfocused_evidence",
            "tool_calls",
        ):
            assert workflow[key] == 0, key
        assert workflow["trace"] is None and workflow["steps"] == []
        assert [
            e["type"] for e in r if e["type"] in ("evidence_checked", "step_completed", "step_failed")
        ] == []
        neutral.append(_norm({k: v for k, v in r_final.items() if k != "question"}))
    # the neutral answer is the same whatever the question and whatever the process read before the loss
    assert all(item == neutral[0] for item in neutral)


def test_a_revocation_of_a_document_the_answer_never_read_changes_nothing(
    client_factory: Callable[..., TestClient], full_workspace: Path, m14: bool
) -> None:
    question = QUESTIONS[0]
    base = _world(client_factory, full_workspace, question, m14=m14, revoke=None, hidden=None)
    late = _world(client_factory, full_workspace, question, m14=m14, revoke=UNRELATED, hidden=None)
    assert _final(base)["workflow"]["state"] != "sources_changed"
    assert _norm(late) == _norm(base)


def test_mutation_control_without_the_loss_check_the_worlds_differ(
    client_factory: Callable[..., TestClient], full_workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine_module, "reads_lost", lambda deps, current: False)
    r = _world(client_factory, full_workspace, QUESTIONS[0], m14=True, revoke=LOST, hidden=None)
    n = _world(client_factory, full_workspace, QUESTIONS[0], m14=True, revoke=None, hidden=LOST)
    assert _final(r)["workflow"]["state"] != "sources_changed" and _norm(r) != _norm(n)
