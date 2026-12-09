"""Read-only probe: are edges declared by non-approved documents marked verified in the document graph?"""
import asyncio, sys
from pathlib import Path
from app.adapters.knowledge.local import LocalKnowledgeRepository
from app.domain.models import UserContext
from app.services.graph import build_canonical_graph, shortest_path, doc_node_id

async def main(root: str) -> None:
    repo = LocalKnowledgeRepository(Path(root), max_document_bytes=2_000_000)
    snap = await repo.snapshot(UserContext(user_id="probe", display_name="probe"))
    g = build_canonical_graph(snap, "probe")
    rows = []
    for e in g.edges:
        d = snap.get(e.declared_in) if e.declared_in else None
        if d is not None and d.status.value != "approved":
            rows.append((e.declared_in, d.status.value, e.type, e.target, e.verified, e.origin))
    print("non-approved declaring docs -> edges:", len(rows))
    for r in rows[:8]:
        print(r)
    # direction check: an undirected path may traverse an edge against its direction
    print("total nodes", len(g.nodes), "edges", len(g.edges))

asyncio.run(main(sys.argv[1]))
