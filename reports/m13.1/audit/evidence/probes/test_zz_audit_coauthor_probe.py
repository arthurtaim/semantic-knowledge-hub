"""AUDIT PROBE (not part of the product): M13 coauthor proposal quotes after the reader loses access."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from tests.test_m131_r2_hidden_source import HidingRepository

H = {"X-SKH-Client": "test"}
CORPUS = Path(__file__).resolve().parents[2] / "fixtures" / "m13" / "knowledge"


@pytest.fixture
def setup(client_factory: Any, tmp_path: Path) -> Any:
    kb = tmp_path / "kb"
    shutil.copytree(CORPUS, kb)
    client = client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)
    container = client.app.state.container
    repo = HidingRepository(container.knowledge._repository)
    container.knowledge._repository = repo
    return client, repo


def test_probe_coauthor(setup: Any) -> None:
    client, repo = setup
    r = client.post("/api/assistant/ask", json={"question": "Подготовь план документа о потоке SYN-INT-001 в SYN-CAT и его частоте", "skill_id": "coauthor_outline"}, headers=H)
    body = r.json()
    pid = (body.get("proposal") or {}).get("id") or next(iter(re.findall(r"AIP-[0-9a-f]{16}", r.text)), None)
    print("\n[coauthor] status", r.status_code, "proposal", pid, "cited", sorted({c['document_id'] for c in body.get('citations', [])}))
    g = client.get(f"/api/ai/proposals/{pid}", headers=H).json()
    text = json.dumps(g, ensure_ascii=False)
    docs = sorted(set(re.findall(r"SYN-[A-Z]+-\d{3}", text)))
    print("[proposal] ids inside:", docs)
    target = "SYN-INT-001"
    quote = "ежедневно в 06:00 UTC"
    print("[proposal before] has quote of", target, quote in text)
    repo.hidden.add(target)
    g2 = client.get(f"/api/ai/proposals/{pid}", headers=H)
    t2 = g2.text
    print("[proposal after hiding", target, "] status", g2.status_code, "id present", target in t2, "quote present", quote in t2)
    fields = [k for k, v in g2.json().items() if quote in json.dumps(v, ensure_ascii=False)]
    print("[proposal after] fields carrying the quote:", fields)
