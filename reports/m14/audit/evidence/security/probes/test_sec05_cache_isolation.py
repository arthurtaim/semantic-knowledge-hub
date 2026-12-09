"""SEC-05 probe: graph / entity-projection / profile caches never cross readers (T36, E10).

Same generation AND the same snapshot `version` for both readers (`same_version=True`: nothing in the snapshot contract
ties the version to visibility). The OWNER sees DEMO-INT-001; READER_B does not. For every M14 graph_inspect operation and
for the semantic-profile store, READER_B's answer after the OWNER warmed every cache must equal READER_B's answer on a
cold harness (two worlds: warm vs cold), and must never name DEMO-INT-001.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from app.adapters.knowledge.local import LocalKnowledgeRepository
from app.domain.assistant_tools import validate_call
from app.domain.models import DocStatus, UserContext
from app.services import semantic_profiles as sp
from app.services.assistant_tools import ToolContext
from tests.conftest import FIXTURES_DIR
from tests.test_m14_0_baseline_controls import MAIN_HIDDEN, OWNER, READER_B, ScopedRepository
from tests.test_m14_graph_tool import Harness

LOST = "DEMO-INT-001"
EVERY = frozenset(DocStatus)
CALLS: list[dict[str, Any]] = [
    {"operation": "resolve", "graph": "entity", "label": "ARIS"},
    {"operation": "resolve", "graph": "entity", "label": "INT-ARIS-CAT"},
    {"operation": "neighbors", "graph": "entity", "entity_id": "ent:system:SYS-CAT", "include_unapproved": True},
    {"operation": "neighbors", "graph": "entity", "entity_id": "ent:system:SYS-ARIS"},
    {"operation": "path", "graph": "entity", "entity_id": "ent:system:SYS-ARIS", "target_entity_id": "ent:system:SYS-CAT"},
    {"operation": "entity_documents", "graph": "entity", "entity_id": "ent:system:SYS-ARIS"},
    {"operation": "evidence_lookup", "graph": "entity", "item_id": "ent:integration:INT-ARIS-CAT"},
    {"operation": "diagnostics", "graph": "entity", "entity_id": "ent:system:SYS-ARIS"},
    {"operation": "neighbors", "graph": "document", "document_id": "DEMO-SRC-002"},
    {"operation": "path", "graph": "document", "document_id": "DEMO-SRC-002", "target_id": "DEMO-SRC-007"},
    {"operation": "diagnostics", "graph": "document", "document_id": "DEMO-SEM-002"},
]


def _norm(x: Any) -> Any:
    if isinstance(x, dict):
        return {k: _norm(v) for k, v in x.items() if k not in ("as_of",)}
    if isinstance(x, list):
        return [_norm(v) for v in x]
    return x


def _run(h: Harness, user: UserContext, args: dict[str, Any]) -> Any:
    ctx = ToolContext(user=user, allowed_statuses=EVERY)
    name, parsed = validate_call("graph_inspect", args, h.executor.available(ctx))
    try:
        r = asyncio.run(h.executor.execute(ctx, name, parsed, fact_ref="F1", cid_start=1))
    except Exception as exc:  # noqa: BLE001
        return {"error": type(exc).__name__, "msg": str(exc)}
    return _norm({"outcome": r.outcome, "payload": r.payload, "fact": r.fact.model_dump(mode="json") if r.fact else None})


def _harness(root: Path, index: Path) -> Harness:
    h = Harness(root, index, MAIN_HIDDEN, m14=True)
    # same_version=True: the reduced snapshot keeps the full snapshot's version
    inner = LocalKnowledgeRepository(root, max_document_bytes=2_000_000, refresh_seconds=0.0)
    h.knowledge._repository = ScopedRepository(inner, MAIN_HIDDEN, same_version=True)  # type: ignore[attr-defined]
    return h


def test_sec05_warm_equals_cold(tmp_path: Path) -> None:
    root = tmp_path / "kb"
    shutil.copytree(FIXTURES_DIR, root)
    warm = _harness(root, tmp_path / "w.sqlite3")
    cold = _harness(root, tmp_path / "c.sqlite3")
    try:
        diffs = []
        for args in CALLS:
            owner = _run(warm, OWNER, args)  # warms every cache
            b_warm = _run(warm, READER_B, args)
            b_cold = _run(cold, READER_B, args)
            leak = LOST in json.dumps(b_warm, ensure_ascii=False)
            same = b_warm == b_cold
            print(f"{args['operation']:16} {args['graph']:8} owner_names_lost={LOST in json.dumps(owner)} "
                  f"B_warm==B_cold={same} B_warm_names_lost={leak}")
            if not same or leak:
                diffs.append(args)
        # semantic profiles (M14.E1): one store, both readers, same version
        store_w, store_c = sp.ProfileStore(), sp.ProfileStore()

        async def prof(h: Harness, store: sp.ProfileStore, user: UserContext) -> Any:
            snap = await h.knowledge.snapshot(user)
            eg = await h.executor._entity_graph.graph_for(snap, h.knowledge.generation_label(snap))
            return [p.model_dump(mode="json") if p else None for p in (store.get(s, snap, eg) for s in sp.SUBJECTS)]

        asyncio.run(prof(warm, store_w, OWNER))
        pw = asyncio.run(prof(warm, store_w, READER_B))
        pc = asyncio.run(prof(cold, store_c, READER_B))
        print("profiles B_warm==B_cold:", _norm(pw) == _norm(pc), "B_warm_names_lost:", LOST in json.dumps(pw))
        if _norm(pw) != _norm(pc) or LOST in json.dumps(pw):
            diffs.append({"profiles": True})
        assert not diffs, diffs
    finally:
        warm.close()
        cold.close()
