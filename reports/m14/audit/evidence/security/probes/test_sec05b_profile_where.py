"""SEC-05b: where does a profile built for READER_B (who cannot see DEMO-INT-001) name DEMO-INT-001?"""
from __future__ import annotations
import asyncio, json, shutil
from pathlib import Path
from app.adapters.knowledge.local import LocalKnowledgeRepository
from app.services import semantic_profiles as sp
from tests.conftest import FIXTURES_DIR
from tests.test_m14_0_baseline_controls import MAIN_HIDDEN, READER_B, ScopedRepository
from tests.test_m14_graph_tool import Harness

def _paths(x, path=""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from _paths(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from _paths(v, f"{path}[{i}]")
    elif isinstance(x, str) and "DEMO-INT-001" in x:
        yield path, x

def test_where(tmp_path: Path) -> None:
    root = tmp_path / "kb"; shutil.copytree(FIXTURES_DIR, root)
    h = Harness(root, tmp_path / "s.sqlite3", MAIN_HIDDEN, m14=True)
    async def go():
        snap = await h.knowledge.snapshot(READER_B)
        print("READER_B sees DEMO-INT-001:", snap.get("DEMO-INT-001") is not None)
        eg = await h.executor._entity_graph.graph_for(snap, h.knowledge.generation_label(snap))
        for s in sp.SUBJECTS:
            p = sp.ProfileStore().get(s, snap, eg)
            if p is None: continue
            for path, val in _paths(p.model_dump(mode="json")):
                print(s.profile_id, path, "=", val[:160])
    asyncio.run(go()); h.close()
