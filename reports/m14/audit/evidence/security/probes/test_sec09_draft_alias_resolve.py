"""SEC-09 probe: in an approved-only request, graph_inspect resolve lists the aliases of ALL declarations of an entity
(also those that only a draft declares) and resolves an entity by a label that only a draft declares."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from app.domain.assistant_tools import validate_call
from app.domain.models import DocStatus, UserContext
from app.services.assistant_loop import bounded_json
from app.services.assistant_tools import ToolContext
from tests.test_m14_graph_tool import Harness

READER = UserContext(user_id="owner", display_name="Owner")
DRAFT_ALIAS = "Проект Сокол закрытия филиала"


def _doc(doc_id: str, status: str, title: str, entities: str, body: str) -> str:
    return f"""---
id: {doc_id}
title: {title}
type: integration
status: {status}
owner: team-a
tags: [demo]
synthetic: true
reviewed_at: 2026-11-01
entities:
{entities}
---

# {title}

## Назначение

{body}
"""


def _payload(h: Harness, args: dict[str, Any]) -> str:
    ctx = ToolContext(user=READER, allowed_statuses=frozenset({DocStatus.approved}))
    name, parsed = validate_call("graph_inspect", args, h.executor.available(ctx))
    result = asyncio.run(h.executor.execute(ctx, name, parsed, fact_ref="F1", cid_start=1))
    return bounded_json(result.payload, 12_000)


def test_sec09(tmp_path: Path) -> None:
    root = tmp_path / "kb"
    root.mkdir()
    (root / "PRB-INT-031.md").write_text(_doc(
        "PRB-INT-031", "approved", "Поток Ястреб",
        "  - key: SYS-HAWK\n    kind: system\n    name: Hawk",
        "Поток Ястреб передаёт данные системы Hawk в каталог без преобразований и дубликатов."), encoding="utf-8")
    (root / "PRB-DRF-031.md").write_text(_doc(
        "PRB-DRF-031", "draft", "Черновик Ястреб",
        f"  - key: SYS-HAWK\n    kind: system\n    name: Hawk\n    aliases: [\"{DRAFT_ALIAS}\"]",
        "Черновик описывает будущую судьбу системы Hawk и ещё не согласован с владельцами."), encoding="utf-8")
    h = Harness(root, tmp_path / "s.sqlite3", {}, m14=True)
    try:
        for label in ("Hawk", DRAFT_ALIAS):
            text = _payload(h, {"operation": "resolve", "graph": "entity", "label": label})
            print(f"resolve({label!r}) approved-only: draft_alias_in_payload={DRAFT_ALIAS in text}")
            print("   payload:", text[:900])
        assert DRAFT_ALIAS not in _payload(h, {"operation": "resolve", "graph": "entity", "label": "Hawk"})
    finally:
        h.close()


def test_sec09b_deprecated_plus_draft(tmp_path: Path) -> None:
    """The entity is declared by a DEPRECATED document and by a DRAFT. A request admitting approved + deprecated (not
    draft): M9's best status is the draft's («declared» > «deprecated»), so `ent.aliases` come from the draft only."""
    root = tmp_path / "kb"
    root.mkdir()
    (root / "PRB-INT-032.md").write_text(_doc(
        "PRB-INT-032", "deprecated", "Поток Ястреб (устарел)",
        "  - key: SYS-HAWK\n    kind: system\n    name: Hawk",
        "Поток Ястреб передавал данные системы Hawk в каталог без преобразований и дубликатов."), encoding="utf-8")
    (root / "PRB-DRF-032.md").write_text(_doc(
        "PRB-DRF-032", "draft", "Черновик Ястреб",
        f"  - key: SYS-HAWK\n    kind: system\n    name: Hawk Next\n    aliases: [\"{DRAFT_ALIAS}\"]",
        "Черновик описывает будущую судьбу системы Hawk и ещё не согласован с владельцами."), encoding="utf-8")
    h = Harness(root, tmp_path / "s.sqlite3", {}, m14=True)
    try:
        ctx_statuses = frozenset({DocStatus.approved, DocStatus.deprecated})
        out = {}
        for label in ("SYS-HAWK", "Hawk", DRAFT_ALIAS):
            ctx = ToolContext(user=READER, allowed_statuses=ctx_statuses)
            args = {"operation": "resolve", "graph": "entity", "label": label, "include_unapproved": True}
            name, parsed = validate_call("graph_inspect", args, h.executor.available(ctx))
            result = asyncio.run(h.executor.execute(ctx, name, parsed, fact_ref="F1", cid_start=1))
            text = bounded_json(result.payload, 12_000)
            out[label] = text
            print(f"resolve({label!r}) approved+deprecated: draft_alias={DRAFT_ALIAS in text} "
                  f"draft_name={'Hawk Next' in text}")
            print("   payload:", text[:700])
        assert not any(DRAFT_ALIAS in t for t in out.values()), "a draft-only alias reaches a request that left drafts out"
    finally:
        h.close()
