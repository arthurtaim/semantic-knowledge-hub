"""Audit repro: a partially_applied M13 proposal blocks its request key (no new proposal, no Accept/Reject)."""
import shutil
from pathlib import Path

from tests.test_m131_r1_idempotency import CORPUS, QUESTION, H, Harness


def test_partially_applied_blocks_key(client_factory, tmp_path: Path) -> None:
    kb = tmp_path / "kb"
    shutil.copytree(CORPUS, kb)
    m13 = client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)
    h = Harness(m13)
    p, out = h.run(h.attempt)
    print("\n1st attempt:", p.id, p.status, [(i.id, i.kind, i.applicable) for i in p.items])
    r = m13.post(f"/api/ai/proposals/{p.id}/accept", json={"item_ids": ["draft"]}, headers=H)
    print("accept draft only:", r.status_code, r.json().get("status"))
    h.drain()
    p2, out2 = h.run(h.attempt)
    print("2nd attempt:", p2.id if p2 else None, "same=", p2 is not None and p2.id == p.id, p2.status if p2 else None, out2.notes)
    r = m13.post(f"/api/ai/proposals/{p.id}/accept", json={"item_ids": ["tags"]}, headers=H)
    print("accept remaining item:", r.status_code, r.json())
    r = m13.post(f"/api/ai/proposals/{p.id}/reject", headers=H)
    print("reject:", r.status_code, r.json())
    a = m13.post("/api/assistant/ask", json={"question": QUESTION, "skill_id": "coauthor_outline"}, headers=H)
    body = a.json()
    print("ask via HTTP:", a.status_code, body.get("proposal"))
    print("open by key:", h.workflows.find_open(h.user, h.key).id)
