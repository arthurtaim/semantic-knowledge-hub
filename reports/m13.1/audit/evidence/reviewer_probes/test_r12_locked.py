"""Audit repro: a busy app_state.sqlite3 during the coauthor's key reservation / keyed insert."""
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from tests.test_m131_r1_idempotency import CORPUS, QUESTION, H


def _client(client_factory, tmp_path):
    kb = tmp_path / "kb"
    shutil.copytree(CORPUS, kb)
    return client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)


def test_locked_reserve(client_factory, tmp_path: Path) -> None:
    m13 = _client(client_factory, tmp_path)
    keys: Any = m13.app.state.container.orchestrator._services["proposal_keys"]

    def locked(*a: Any, **k: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    keys.reserve = locked
    r = m13.post("/api/assistant/ask", json={"question": QUESTION, "skill_id": "coauthor_outline"}, headers=H)
    print("\nreserve locked ->", r.status_code, r.text[:160])


def test_locked_insert(client_factory, tmp_path: Path) -> None:
    m13 = _client(client_factory, tmp_path)
    store: Any = m13.app.state.container.ai_workflows._store

    def locked(*a: Any, **k: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    store.insert_keyed = locked
    r = m13.post("/api/assistant/ask", json={"question": QUESTION, "skill_id": "coauthor_outline"}, headers=H)
    print("\ninsert_keyed locked ->", r.status_code, r.text[:160])
