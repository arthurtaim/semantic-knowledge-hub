"""SEC-04 probe: graph_inspect (M14) on the DOCUMENT graph and documents in statuses the reader did NOT include.

docs/M14_GRAPH_EVIDENCE.md §3: «допуск не выше этих объявлений и статусов обоих концов»; T04 / two-world: an approved-only
request must look exactly like the world without the draft. World D: approved A declares `depends_on: [D]` where D is a
DRAFT; world N: the same corpus without D (A's relation dangles). Reader: approved only (the default request).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app.domain.assistant_tools import validate_call
from app.domain.models import DocStatus, UserContext
from tests.conftest import make_doc
from tests.test_m14_graph_tool import Harness

READER = UserContext(user_id="owner", display_name="Owner")
APPROVED = frozenset({DocStatus.approved})
A, B, D = "PRB-INT-011", "PRB-INT-012", "PRB-DRF-001"
D_TITLE = "Черновик плана закрытия хранилища Омега"


def _corpus(root: Path, with_draft: bool) -> None:
    root.mkdir(parents=True)
    (root / f"{A}.md").write_text(
        make_doc(A, title="Интеграция А", doc_type="integration", extra=f"synthetic: true\nrelations:\n  depends_on: [{D}]\n"),
        encoding="utf-8",
    )
    (root / f"{B}.md").write_text(
        make_doc(B, title="Интеграция Б", doc_type="integration", extra=f"synthetic: true\nrelations:\n  depends_on: [{D}]\n"),
        encoding="utf-8",
    )
    if with_draft:
        (root / f"{D}.md").write_text(
            make_doc(D, title=D_TITLE, status="draft", doc_type="dataset", extra="synthetic: true\n"), encoding="utf-8"
        )


def _call(h: Harness, args: dict[str, Any]) -> Any:
    from app.services.assistant_tools import ToolContext

    ctx = ToolContext(user=READER, allowed_statuses=APPROVED)
    name, parsed = validate_call("graph_inspect", args, h.executor.available(ctx))
    try:
        r = asyncio.run(h.executor.execute(ctx, name, parsed, fact_ref="F1", cid_start=1))
    except Exception as exc:  # noqa: BLE001
        return {"error": repr(exc)}
    return {"outcome": r.outcome, "payload": r.payload, "fact": r.fact.model_dump(mode="json") if r.fact else None}


@pytest.mark.parametrize(
    "args",
    [
        {"operation": "neighbors", "graph": "document", "document_id": A},
        {"operation": "path", "graph": "document", "document_id": A, "target_id": B},
    ],
    ids=["neighbors", "path"],
)
def test_sec04_draft_end_in_approved_only_request(tmp_path: Path, args: dict[str, Any]) -> None:
    out = {}
    for world, with_draft in (("D", True), ("N", False)):
        root = tmp_path / world / "kb"
        _corpus(root, with_draft)
        h = Harness(root, tmp_path / world / "s.sqlite3", {}, m14=True)
        try:
            out[world] = _call(h, args)
        finally:
            h.close()
    for world in ("D", "N"):
        text = json.dumps(out[world], ensure_ascii=False)
        print(f"\n[{args['operation']}] world {world}: names draft id={D in text} title={D_TITLE in text}")
        payload = out[world].get("payload") or {}
        for e in payload.get("edges") or [e for p in payload.get("paths") or [] for e in p["edges"]]:
            print("   edge", e["from"], "->", e["to"], e["predicate"], "eligibility=", e["eligibility"], "confirmed=", e["confirmed"])
        for p in payload.get("paths") or []:
            print("   path confirmed=", p["confirmed"], "length=", p["length"])
        if payload.get("nodes"):
            print("   nodes", payload["nodes"])
        if out[world].get("error"):
            print("   error", out[world]["error"])
    assert D_TITLE not in json.dumps(out["D"], ensure_ascii=False), "a draft the reader left out is shown"
