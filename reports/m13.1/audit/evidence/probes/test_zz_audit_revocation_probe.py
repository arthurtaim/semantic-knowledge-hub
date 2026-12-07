"""AUDIT PROBE (not part of the product): stored AI proposal / conversation after the reader loses access."""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from tests.test_m131_r2_hidden_source import HIDDEN, HIDDEN_TITLE, HidingRepository, _accept, _propose

H = {"X-SKH-Client": "test"}
QUOTE_BITS = ["250 миллисекунд", "не устанавливает правила обновления", "Вспомогательная техническая записка"]
CORPUS = Path(__file__).resolve().parents[2] / "fixtures" / "m13" / "knowledge"
BROWSER = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def setup(client_factory: Any, tmp_path: Path) -> Any:
    kb = tmp_path / "kb"
    shutil.copytree(CORPUS, kb)
    client = client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)
    container = client.app.state.container
    repo = HidingRepository(container.knowledge._repository)
    container.knowledge._repository = repo
    return client, repo


def _report(tag: str, text: str) -> None:
    found = {b: (b in text) for b in [HIDDEN, *QUOTE_BITS]}
    print(f"\n[{tag}] contains:", json.dumps(found, ensure_ascii=False))


def test_probe_proposal_after_revocation(setup: Any) -> None:
    client, repo = setup
    proposal = _propose(client)
    _report("proposal at creation (GET)", client.get(f"/api/ai/proposals/{proposal['id']}", headers=H).text)
    repo.hidden.add(HIDDEN)
    doc = client.get(f"/api/documents/{HIDDEN}", headers=H)
    print("\n[document API after revocation] status", doc.status_code)
    g = client.get(f"/api/ai/proposals/{proposal['id']}", headers=H)
    print("[GET by id after revocation] status", g.status_code)
    _report("GET by id after revocation", g.text)
    keys = [k for k, v in g.json().items() if HIDDEN in json.dumps(v, ensure_ascii=False)]
    print("[GET by id] top-level fields that carry the hidden id/quote:", keys)
    lst = client.get("/api/ai/proposals", headers=H)
    print("[GET list after revocation] status", lst.status_code)
    _report("GET list after revocation", lst.text)
    acc = _accept(client, proposal)
    print("[Accept] status", acc.status_code, acc.json().get("code"))
    _report("Accept response", acc.text)
    after = client.get(f"/api/ai/proposals/{proposal['id']}", headers=H)
    print("[GET after refused accept] status", after.status_code, after.json()["status"])
    _report("GET after refused accept", after.text)


def test_probe_conversation_after_revocation(setup: Any) -> None:
    client, repo = setup
    hb = {**H, "X-SKH-Browser": BROWSER}
    r = client.post(
        "/api/assistant/ask",
        json={"question": "Какие утверждённые источники описывают SYN-CAT?", "skill_id": "research_compare",
              "conversation_id": "conv-audit-0001"},
        headers=hb,
    )
    print("\n[M13 ask] status", r.status_code, "cited", [c["document_id"] for c in r.json().get("citations", [])])
    _report("M13 answer", r.text)
    before = client.get("/api/assistant/conversations/conv-audit-0001", headers=hb)
    _report("conversation before revocation", before.text)
    repo.hidden.add(HIDDEN)
    after = client.get("/api/assistant/conversations/conv-audit-0001", headers=hb)
    print("[conversation after revocation] status", after.status_code)
    _report("conversation after revocation", after.text)
    turns = after.json().get("turns") or []
    print("[conversation after revocation] turn states:", [(t.get("status"), t.get("withheld"), bool(t.get("response"))) for t in turns])
