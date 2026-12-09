"""Auditor probe (scratch only): T14/T32 for DOCUMENT-graph links. The declaring document changes revision during the
workflow (a relation removed). With and without an in-memory mutant of `recheck_links` that ignores the declaration change."""
from __future__ import annotations

import json
from typing import Any

import pytest

from app.domain.workflow import WorkflowResult
from app.orchestration import engine, graph_check
from app.orchestration.specialists import StepOutput
from tests.test_m14_graph_specialist import _ask, _client, _container

QUESTION = "Какие связи у DEMO-INT-001?"


def _ignore_declaration_change(result: WorkflowResult, now: Any) -> None:
    kept = []
    for link in result.links:
        if link.graph == "entity":
            ok = False
        else:
            ok = now.current is not None and not now.lost(link.source) and not now.lost(link.target)
            if ok:
                link.declared_in = [d for d in link.declared_in if now.visible(d)]
        if ok and now.names_hold(link.named_by):
            kept.append(link)
    result.dropped_links += len(result.links) - len(kept)
    result.links = kept


@pytest.mark.parametrize("mutant", [False, True])
def test_probe(client_factory: Any, full_workspace: Any, monkeypatch: pytest.MonkeyPatch, mutant: bool) -> None:
    client = _client(client_factory, full_workspace, m14=True)
    path = next(full_workspace.rglob("DEMO-INT-001.md"))
    text = path.read_text(encoding="utf-8")
    before = _ask(client, QUESTION)
    shown = {(l["source"], l["relation"], l["target"]) for l in before["workflow"]["links"]}
    target = next(t for (s, r, t) in shown if s == "DEMO-INT-001" and r != "references")
    rel = next(r for (s, r, t) in shown if s == "DEMO-INT-001" and t == target)
    if mutant:
        monkeypatch.setattr(engine, "recheck_links", _ignore_declaration_change)
    container = _container(client)
    original = container.orchestrator.specialists["graph_analysis"]
    changed = text.replace(f"{rel}: [{target}]", f"{rel}: []").replace(f"  - {target}\n", "", 1)
    assert changed != text, "precondition: the probe could edit the declaration"

    async def change_after(ctx: Any, step: Any) -> StepOutput:
        out = await original(ctx, step)
        path.write_text(changed, encoding="utf-8")  # a new revision WITHOUT the relation, still visible
        return out

    container.orchestrator.specialists = {**container.orchestrator.specialists, "graph_analysis": change_after}
    body = _ask(client, QUESTION)
    still = {(l["source"], l["relation"], l["target"]) for l in body["workflow"]["links"]}
    print(f"\nmutant={mutant} relation={('DEMO-INT-001', rel, target)} still_shown={('DEMO-INT-001', rel, target) in still} dropped={body['workflow']['dropped_links']} state={body['workflow']['state']} evidence_docs={sorted({e['document_id'] for e in body['workflow']['evidence']})} stale_note={'повторн' in body['answer'] or 'изменил' in body['answer']}")
    path.write_text(text, encoding="utf-8")
    assert ("DEMO-INT-001", rel, target) not in still
