"""helper: entity relations of the synthetic base declared by more than one document."""
from __future__ import annotations
import asyncio, shutil
from pathlib import Path
from tests.conftest import FIXTURES_DIR
from tests.test_m14_0_baseline_controls import OWNER
from tests.test_m14_graph_tool import Harness

def test_list(tmp_path: Path) -> None:
    root = tmp_path / "kb"; shutil.copytree(FIXTURES_DIR, root)
    h = Harness(root, tmp_path / "s.sqlite3", {}, m14=True)
    async def go():
        snap = await h.knowledge.snapshot(OWNER)
        eg = await h.executor._entity_graph.graph_for(snap, h.knowledge.generation_label(snap))
        for rel in eg.relations:
            docs = sorted({e.document_id for e in rel.evidence})
            if len(docs) > 1:
                print("REL", rel.id, rel.subject_id, rel.predicate, rel.object_id, docs)
        for ent in eg.entities.values():
            docs = sorted({p.document_id for p in ent.provenance})
            if len(docs) > 1 and ent.kind == "system":
                print("ENT", ent.id, ent.canonical_name, docs)
    asyncio.run(go()); h.close()
