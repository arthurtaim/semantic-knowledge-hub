"""Audit repro: what still names a hidden pinned source after the neutral 409 (DEF-M13-005)."""
import json
from typing import Any

from tests.test_m131_r2_hidden_source import HIDDEN, HIDDEN_TITLE, H, _propose, _accept, setup, kb  # noqa: F401
from tests.test_m131_r1_idempotency import QUESTION


def test_after_refusal(setup) -> None:  # noqa: F811
    client, repo = setup
    proposal = _propose(client)
    repo.hidden.add(HIDDEN)
    r = _accept(client, proposal)
    print("\naccept:", r.status_code, r.json()["code"], HIDDEN in r.text)
    got = client.get(f"/api/ai/proposals/{proposal['id']}", headers=H)
    txt = got.text
    print("GET proposal after refusal: status", got.json()["status"], "| contains hidden id:", HIDDEN in txt, "| hidden title:", HIDDEN_TITLE in txt)
    print("  evidence_revisions keys:", list(got.json()["base"]["evidence_revisions"]))
    lst = client.get("/api/ai/proposals", headers=H).text
    print("LIST contains hidden id:", HIDDEN in lst, "title:", HIDDEN_TITLE in lst)


def test_m13_repeat_after_hiding(setup) -> None:  # noqa: F811
    client, repo = setup
    c: Any = client.app.state.container
    q = "Подготовь черновик интеграционного документа по SYN-INT-001 и SYN-NOT-001."
    ask = lambda: client.post("/api/assistant/ask", json={"question": q, "skill_id": "coauthor_outline"}, headers=H)
    a1 = ask().json()
    pid = (a1.get("proposal") or {}).get("id")
    p = c.ai_workflows.get(c.demo_user(), pid) if pid else None
    print("\nask#1 proposal", pid, "gen", c.knowledge.generation, "evidence docs", sorted({e.document_id for i in (p.items if p else []) for e in i.evidence}))
    repo.hidden.add(HIDDEN)
    a2 = ask().json()
    s = json.dumps(a2, ensure_ascii=False)
    print("ask#2 proposal", (a2.get("proposal") or {}).get("id"), "gen", c.knowledge.generation, "| answer mentions hidden id:", HIDDEN in s, "title:", HIDDEN_TITLE in s)
    if HIDDEN in s:
        i = s.find(HIDDEN)
        print("  context:", s[max(0, i - 200): i + 80])
