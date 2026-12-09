"""Audit repro over HTTP: after a partial Accept the same coauthor request keeps returning the closed proposal."""
import shutil
from pathlib import Path

from tests.test_m131_r1_idempotency import CORPUS, QUESTION, H


def test_partial_http(client_factory, tmp_path: Path) -> None:
    kb = tmp_path / "kb"
    shutil.copytree(CORPUS, kb)
    m13 = client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)
    ask = lambda: m13.post("/api/assistant/ask", json={"question": QUESTION, "skill_id": "coauthor_outline"}, headers=H)
    a1 = ask().json()
    pid = a1["proposal"]["id"]
    print("\nask#1 proposal:", a1["proposal"])
    r = m13.post(f"/api/ai/proposals/{pid}/accept", json={"item_ids": ["draft"]}, headers=H)
    print("accept draft only:", r.status_code, r.json()["status"])
    a2 = ask().json()
    print("ask#2 proposal:", a2["proposal"])
    print("ask#2 notes in text:", "Повтор того же запроса" in a2.get("answer", ""), [n for n in (a2.get("workflow") or {}).get("next_actions", [])][:2] if isinstance(a2.get("workflow"), dict) else None)
    r = m13.post(f"/api/ai/proposals/{pid}/accept", json={"item_ids": ["tags"]}, headers=H)
    print("accept again:", r.status_code, r.json()["code"])
    print("all proposals:", [(p["id"], p["status"]) for p in m13.get("/api/ai/proposals", headers=H).json()])
