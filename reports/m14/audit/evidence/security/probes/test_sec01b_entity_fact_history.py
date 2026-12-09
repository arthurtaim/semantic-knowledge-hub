"""SEC-01b probe: the same PRE-05 class for an ENTITY-graph fact (tool loop: the model calls graph_inspect neighbors).

The relation INT-CATIA-CAT —reads_from→ SYS-CATIA is declared by DEMO-INT-004 AND by a synthetic mirror DEMO-INT-094.
The real executor renders the M14 fact (item detail «… · объявлено в DEMO-INT-004, DEMO-INT-094», app_path = the FIRST
declarer only). The answer carrying that fact is stored through the real ConversationService; then the same reader loses
DEMO-INT-094. Expected (PRE-05): the stored turn is withheld; observed: is it?
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.domain.assistant_tools import validate_call
from app.domain.models import DocStatus
from app.services.assistant_tools import ToolContext
from tests.test_m14_graph_specialist import HidingRepository

BROWSER = "0123456789abcdef0123456789abcdef"
HB = {"X-SKH-Browser": BROWSER, "X-SKH-Client": "test"}
MIRROR = "DEMO-INT-094"
MIRROR_TITLE = "Зеркальный поток CATIA Сигма"


def test_sec01b_entity_fact_survives_revocation(client_factory: Callable[..., TestClient], full_workspace: Path) -> None:
    src = (full_workspace / "integrations" / "DEMO-INT-004.md").read_text(encoding="utf-8")
    head, body = src.split("\n---\n", 1)
    head = head.replace("id: DEMO-INT-004", f"id: {MIRROR}").replace(
        'title: "CATIA → Catalog: обзор потока (демо)"', f'title: "{MIRROR_TITLE}"'
    )
    head = head.replace("entities:\n  - key: INT-CATIA-CAT\n    kind: integration\n    name: CATIA → Catalog\n", "")
    (full_workspace / "integrations" / f"{MIRROR}.md").write_text(head + "\n---\n" + body, encoding="utf-8")

    client = client_factory(local_knowledge_dir=full_workspace, m13_orchestration_enabled=True, m14_graph_evidence_enabled=True)
    container: Any = client.app.state.container
    repo = HidingRepository(container.knowledge._repository)
    container.knowledge._repository = repo
    user = container.demo_user()

    executor = container.orchestrator._executor
    ctx = ToolContext(user=user, allowed_statuses=frozenset({DocStatus.approved}))
    name, args = validate_call(
        "graph_inspect", {"operation": "neighbors", "graph": "entity", "entity_id": "ent:system:SYS-CATIA"},
        executor.available(ctx),
    )
    async def run_tool() -> Any:
        return await executor.execute(ctx, name, args, fact_ref="F1", cid_start=1)

    result = client.portal.call(run_tool)
    fact = result.fact.model_dump(mode="json")
    print("\nfact items:", [(i["id"], i["detail"], i["app_path"]) for i in fact["items"]])
    print("fact named_by:", fact["named_by"])

    base = client.post("/api/assistant/ask", json={"question": "Что такое формат обмена?"}, headers=HB).json()
    answer = {**base, "citations": [], "system_facts": [fact], "answer": "Связи CATIA [F1]."}
    service = container.conversations
    handle = service.begin_raw(user, BROWSER, "conv-sec01b-0001", question="Какие связи у CATIA?")
    async def snap() -> Any:
        return await container.knowledge.snapshot(user)

    handle.snapshot = client.portal.call(snap)  # as the real ask flow sets it (TurnHandle.snapshot = plan.snapshot)
    service.finish(handle, answer)
    before = client.get("/api/assistant/conversations/conv-sec01b-0001", headers=HB).json()["turns"][-1]
    print("before revocation: withheld=", before["withheld"])
    import sqlite3
    with sqlite3.connect(container.settings.app_state_file) as db:
        print("stored evidence:", db.execute(
            "SELECT evidence_json FROM assistant_turns WHERE conversation_id='conv-sec01b-0001'").fetchone()[0])

    repo.hidden.add(MIRROR)  # the same reader loses the mirror
    detail = client.get("/api/assistant/conversations/conv-sec01b-0001", headers=HB).json()
    turn = detail["turns"][-1]
    text = json.dumps(detail, ensure_ascii=False)
    print("after revocation: withheld=", turn["withheld"], "names hidden id=", MIRROR in text)
    assert MIRROR not in text, "the stored answer re-serves the id of a document the reader lost"
