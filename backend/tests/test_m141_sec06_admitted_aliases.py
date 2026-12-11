"""M14.1 SEC-06 — `graph_inspect resolve` stands only on the declarations the request admits (T04, G3).

A declaration in a status the request left out (a draft without «include drafts») must not change the answer: the
request is answered as in a world without that declaration. Before M14.1 the projection's best-status labels decided —
a draft-only alias resolved the entity and was listed, and the admitted deprecated name gave a false «unknown».
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from app.domain.assistant_tools import validate_call
from app.domain.models import DocStatus, UserContext
from app.services import graph_ops as ops
from app.services.assistant_tools import ToolContext
from tests.test_m14_graph_tool import Harness

READER = UserContext(user_id="owner", display_name="Owner")
DRAFT_ALIAS = "Проект Сокол закрытия филиала"


def _doc(doc_id: str, status: str, name: str, aliases: str = "") -> str:
    alias_line = f'\n    aliases: ["{aliases}"]' if aliases else ""
    return (
        f"---\nid: {doc_id}\ntitle: Поток {doc_id}\ntype: integration\nstatus: {status}\nowner: team-a\n"
        f"tags: [demo]\nsynthetic: true\nreviewed_at: 2026-11-01\n"
        f"entities:\n  - key: SYS-HAWK\n    kind: system\n    name: {name}{alias_line}\n---\n\n"
        f"# Поток {doc_id}\n\nПоток передаёт данные системы {name} в каталог.\n"
    )


APPROVED = ("PRB-INT-031", _doc("PRB-INT-031", "approved", "Hawk"))
DEPRECATED = ("PRB-INT-032", _doc("PRB-INT-032", "deprecated", "Hawk"))
DRAFT = ("PRB-DRF-031", _doc("PRB-DRF-031", "draft", "Hawk Next", DRAFT_ALIAS))


@pytest.fixture
def world(tmp_path: Path) -> Iterator[Callable[..., Harness]]:
    made: list[Harness] = []

    def build(*docs: tuple[str, str]) -> Harness:
        root = tmp_path / f"kb{len(made)}"
        root.mkdir()
        for doc_id, text in docs:
            (root / f"{doc_id}.md").write_text(text, encoding="utf-8")
        made.append(Harness(root, tmp_path / f"s{len(made)}.sqlite3", {}, m14=True))
        return made[-1]

    yield build
    for h in made:
        h.close()


def _resolve(
    h: Harness, label: str, statuses: frozenset[DocStatus], unapproved: bool = False
) -> dict[str, Any]:
    ctx = ToolContext(user=READER, allowed_statuses=statuses)
    args = {"operation": "resolve", "graph": "entity", "label": label, "include_unapproved": unapproved}
    name, parsed = validate_call("graph_inspect", args, h.executor.available(ctx))
    result = asyncio.run(h.executor.execute(ctx, name, parsed, fact_ref="F1", cid_start=1))
    payload = dict(result.payload)
    for volatile in ("as_of", "generation", "operation_id"):
        payload.pop(volatile, None)
    return payload


APPROVED_ONLY = frozenset({DocStatus.approved})
WITH_DEPRECATED = frozenset({DocStatus.approved, DocStatus.deprecated})
LABELS = ("SYS-HAWK", "Hawk", "Hawk Next", DRAFT_ALIAS)


@pytest.mark.parametrize(
    ("docs", "statuses", "unapproved"),
    [((APPROVED,), APPROVED_ONLY, False), ((DEPRECATED,), WITH_DEPRECATED, True)],
    ids=["approved-only", "approved+deprecated"],
)
def test_a_left_out_draft_declaration_changes_nothing(
    world: Callable[..., Harness],
    docs: tuple[tuple[str, str], ...],
    statuses: frozenset[DocStatus],
    unapproved: bool,
) -> None:
    with_draft, without = world(*docs, DRAFT), world(*docs)
    for label in LABELS:
        seen = _resolve(with_draft, label, statuses, unapproved)
        assert DRAFT_ALIAS not in json.dumps(seen, ensure_ascii=False) and "Hawk Next" not in json.dumps(seen)
        assert seen == _resolve(without, label, statuses, unapproved), label
    # the admitted name resolves (before M14.1: a false «unknown» once the draft outranked the deprecated declaration)
    assert _resolve(with_draft, "Hawk", statuses, unapproved)["status"] == "resolved"


def test_an_admitted_draft_declaration_still_resolves_and_lists_its_alias(
    world: Callable[..., Harness],
) -> None:
    drafts = frozenset({DocStatus.approved, DocStatus.draft})
    both = _resolve(world(APPROVED, DRAFT), DRAFT_ALIAS, drafts, True)
    assert (
        both["status"] == "resolved"
    )  # an admitted draft label resolves; the approved row keeps its own aliases
    alone = _resolve(world(DRAFT), DRAFT_ALIAS, drafts, True)
    assert alone["status"] == "resolved" and DRAFT_ALIAS in json.dumps(alone, ensure_ascii=False)


def test_mutation_control_with_the_projection_labels_the_draft_alias_leaks(
    world: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ops, "admitted_labels", lambda graph, snapshot, declared_ok: None)
    h = world(DEPRECATED, DRAFT)
    seen = json.dumps(_resolve(h, "SYS-HAWK", WITH_DEPRECATED, True), ensure_ascii=False)
    assert DRAFT_ALIAS in seen
