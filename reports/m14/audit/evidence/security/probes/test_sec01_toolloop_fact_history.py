"""SEC-01 probe: a stored classic (tool-loop) answer whose M14 graph fact names a document the reader later loses.

Two-world differential on the conversation history:
  world R (revoked):  the owner asks «почему A связан с H?» while H is visible; the answer is stored; then the reader
                      loses H (ScopedRepository: H is tagged `restricted`, the GUEST role cannot see it).
  world N (never):    H never existed for the reader.
Expected (PRE-05, docs/m14/02 §6, 03 AUD-04): on a later read the turn is withheld (`sources_unavailable`) and no JSON
names H's id or title. Run with M14 on (the new fact format) and M14 off (the M13 format) to show the regression.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.adapters.ai.openai_compatible import OpenAICompatibleAIProvider
from app.domain.models import UserContext
from tests.support.scripted_model import Recorder, openai_transport
from tests.test_assistant_tools import ScopedRepository, Spec, render

GUEST = UserContext(user_id="local-demo-user", display_name="Guest", roles=["reader", "editor"])
OWNER = UserContext(user_id="local-demo-user", display_name="Owner", roles=["reader", "editor", "restricted"])
BROWSER = "0123456789abcdef0123456789abcdef"
HB = {"X-SKH-Browser": BROWSER}
A, B, H = "PRB-INT-001", "PRB-INT-002", "PRB-SEC-001"
H_TITLE = "Закрытый реестр контрагентов Зенит"

SPECS = (
    Spec(A, "Интеграция витрины продаж", "integration", "approved", "team-a", ("demo",), "2026-11-20",
         "## Назначение\n\nПоток передаёт данные продаж в витрину ежедневно.\n",
         extra=f"relations:\n  depends_on: [{H}]\n"),
    Spec(H, H_TITLE, "dataset", "approved", "team-s", ("restricted", "demo"), "2026-11-22",
         "## Описание\n\nЗакрытый реестр контрагентов для учебного примера.\n"),
    Spec(B, "Интеграция витрины закупок", "integration", "approved", "team-b", ("demo",), "2026-11-10",
         "## Назначение\n\nПоток передаёт данные закупок в витрину еженедельно.\n",
         extra=f"relations:\n  depends_on: [{H}]\n"),
)


def _leaks(payload: Any) -> list[str]:
    text = json.dumps(payload, ensure_ascii=False)
    return [w for w in (H, H_TITLE) if w in text]


def _client(factory: Callable[..., TestClient], root: Path, *, m14: bool) -> TestClient:
    client = factory(local_knowledge_dir=root, m13_orchestration_enabled=True, m14_graph_evidence_enabled=m14)
    container: Any = client.app.state.container
    container.knowledge._repository = ScopedRepository(container.knowledge._repository)
    container.demo_user = lambda: OWNER
    container.assistant._provider = OpenAICompatibleAIProvider(
        base_url="https://ai.example.test/v1",
        model="scripted",
        api_key=SecretStr(""),
        timeout_seconds=10,
        allowed_hosts=["ai.example.test"],
        transport=openai_transport(Recorder()),
        instructions=container.instructions,
    )
    return client


@pytest.mark.parametrize("m14", [True, False], ids=["m14-on", "m14-off"])
def test_sec01_stored_tool_loop_answer_after_revocation(
    client_factory: Callable[..., TestClient], tmp_path: Path, m14: bool
) -> None:
    root = tmp_path / "kb"
    root.mkdir()
    for spec in SPECS:
        (root / f"{spec.id}.md").write_text(render(spec), encoding="utf-8")
    client = _client(client_factory, root, m14=m14)
    conv = "conv-sec01-0001"
    r = client.post("/api/assistant/ask", json={"question": f"Почему {A} связан с {B}?", "conversation_id": conv},
                    headers=HB)
    assert r.status_code == 200, r.text
    sent = r.json()
    print(f"\n[m14={m14}] OWNER answer leaks (precondition, H visible):", _leaks(sent))
    print("  system_facts:", json.dumps(sent["system_facts"], ensure_ascii=False)[:900])
    path = client.app.state.container.settings.app_state_file
    import sqlite3
    with sqlite3.connect(path) as db:
        ev = db.execute("SELECT evidence_json FROM assistant_turns WHERE conversation_id=?", (conv,)).fetchone()[0]
    print("  stored evidence_json:", ev)
    # revoke: the same actor loses the `restricted` role
    client.app.state.container.demo_user = lambda: GUEST
    detail = client.get(f"/api/assistant/conversations/{conv}", headers=HB).json()
    listing = client.get("/api/assistant/conversations", headers=HB).json()
    turn = detail["turns"][-1]
    print(f"  GUEST detail: withheld={turn['withheld']} leaks={_leaks(detail)}")
    print(f"  GUEST list: last_sources={listing['items'][0]['last_sources']} leaks={_leaks(listing)}")
    if turn["response"]:
        for f in turn["response"]["system_facts"]:
            print("  GUEST sees fact:", f["label"], [(i["id"], i["title"]) for i in f["items"]])
    # PRE-05 oracle
    assert not _leaks(detail), f"m14={m14}: the history re-serves the hidden document {_leaks(detail)}"
