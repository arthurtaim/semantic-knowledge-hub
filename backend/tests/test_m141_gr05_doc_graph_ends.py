"""M14.1 GR-05 / SEC-04 — a document-graph edge is admitted only when BOTH ends are in a status the request includes.

World D: approved A and B declare `depends_on: [D]`, D is a draft. World N: the same corpus without D (A's and B's
relations dangle). An approved-only request must look exactly like world N in every operation that walks or lists
document edges: no draft id or title, no `verified` path through it, and the same «unresolved reference» diagnostic.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from app.domain.assistant_tools import validate_call
from app.domain.models import DocStatus, UserContext
from app.services import graph_ops as ops
from app.services.assistant_tools import ToolContext
from tests.conftest import make_doc
from tests.test_m14_graph_tool import Harness

READER = UserContext(user_id="owner", display_name="Owner")
APPROVED = frozenset({DocStatus.approved})
WITH_DRAFTS = frozenset({DocStatus.approved, DocStatus.draft})
A, B, D = "PRB-INT-011", "PRB-INT-012", "PRB-DRF-001"
D_TITLE = "Черновик плана закрытия хранилища Омега"
CALLS = {
    "neighbors": {"operation": "neighbors", "graph": "document", "document_id": A},
    "neighbors_depth2": {"operation": "neighbors", "graph": "document", "document_id": A, "depth": 2},
    "path": {"operation": "path", "graph": "document", "document_id": A, "target_id": B},
    "diagnostics": {"operation": "diagnostics", "graph": "document", "document_id": A},
}


@pytest.fixture
def worlds(tmp_path: Path) -> Iterator[Callable[[bool], Harness]]:
    made: list[Harness] = []

    def build(with_draft: bool) -> Harness:
        root = tmp_path / f"w{len(made)}" / "kb"
        root.mkdir(parents=True)
        for doc_id, title in ((A, "Интеграция А"), (B, "Интеграция Б")):
            extra = f"synthetic: true\nrelations:\n  depends_on: [{D}]\n"
            (root / f"{doc_id}.md").write_text(
                make_doc(doc_id, title=title, doc_type="integration", extra=extra), encoding="utf-8"
            )
        if with_draft:
            (root / f"{D}.md").write_text(
                make_doc(D, title=D_TITLE, status="draft", doc_type="dataset", extra="synthetic: true\n"),
                encoding="utf-8",
            )
        made.append(Harness(root, tmp_path / f"w{len(made)}" / "s.sqlite3", {}, m14=True))
        return made[-1]

    yield build
    for h in made:
        h.close()


def _call(h: Harness, args: dict[str, Any], statuses: frozenset[DocStatus] = APPROVED) -> dict[str, Any]:
    ctx = ToolContext(user=READER, allowed_statuses=statuses)
    name, parsed = validate_call("graph_inspect", args, h.executor.available(ctx))
    result = asyncio.run(h.executor.execute(ctx, name, parsed, fact_ref="F1", cid_start=1))
    body = json.loads(json.dumps(result.payload, ensure_ascii=False))
    for volatile in ("as_of", "generation"):
        body.pop(volatile, None)
    return {"outcome": result.outcome, "payload": body}


@pytest.mark.parametrize("label", list(CALLS))
def test_an_approved_only_request_is_world_n(worlds: Callable[[bool], Harness], label: str) -> None:
    d_world, n_world = worlds(True), worlds(False)
    seen = _call(d_world, CALLS[label])
    assert D_TITLE not in json.dumps(seen, ensure_ascii=False)
    assert seen == _call(n_world, CALLS[label])


def test_a_request_with_drafts_still_walks_to_the_draft(worlds: Callable[[bool], Harness]) -> None:
    seen = _call(worlds(True), CALLS["neighbors"], WITH_DRAFTS)
    assert D in json.dumps(seen, ensure_ascii=False)


def test_mutation_control_without_the_end_check_the_draft_is_walked(
    worlds: Callable[[bool], Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ops, "ends_admitted", lambda edge, declared_ok: True)
    assert D_TITLE in json.dumps(_call(worlds(True), CALLS["neighbors"]), ensure_ascii=False)
