"""M14.1 mutation campaign (owner's order §15.2–15.3): a cut graph search is said in the answer — survivors T31a, T31b,
T31c of the auditor's set.

Invariant (T31, docs/m14/02 §5): «not found within the bounds» is never «there is no link». When the walk stopped on a
bound, the reader's answer says so — for a path between two entities, for a path between two documents and for a
neighbour list shown in part — and never states that no path exists.

Synthetic tmp_path bases: a flow chain of 8 edges between two systems, a dependency chain of 8 documents, and an
integration reading from 20 systems. Mock provider, no network, no timing bound."""

from __future__ import annotations

import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

H = {"X-SKH-Client": "test"}
M14 = {"m13_orchestration_enabled": True, "m14_graph_evidence_enabled": True, "entity_graph_enabled": True}
CUT = "остановлен на пределе обхода"


def _doc(doc_id: str, doc_type: str, front: str, body: str = "") -> str:
    return (
        textwrap.dedent(
            f"""\
            ---
            id: {doc_id}
            title: "Документ {doc_id}"
            type: {doc_type}
            status: approved
            owner: demo-test
            version: "1.0"
            synthetic: true
            reviewed_at: 2026-12-10
            updated_at: 2026-12-10
            tags: [тест]
            summary: "Синтетический документ {doc_id}."
            """
        )
        + front
        + f"---\n\n# Документ {doc_id}\n\nСинтетический документ мутационной кампании M14.1. {body}\n"
    )


def _base(root: Path, docs: dict[str, str]) -> Path:
    root.mkdir(parents=True)
    for doc_id, text in docs.items():
        (root / f"{doc_id}.md").write_text(text, encoding="utf-8")
    return root


def _ask(client: TestClient, question: str) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": "explain_graph"}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _systems(keys: list[str]) -> str:
    return "entities:\n" + "".join(f'  - key: {k}\n    kind: system\n    name: "Система {k}"\n' for k in keys)


# --- T31a: a cut path search between two entities --------------------------------------------------------------------
def _flow_chain(root: Path, hops: int) -> Path:
    """SYS-C0 → INT-C0 → SYS-C1 → … → SYS-C<hops>: 2·hops declared edges, data moving one way."""
    docs = {"MUTC-SYS-001": _doc("MUTC-SYS-001", "source", _systems([f"SYS-C{i}" for i in range(hops + 1)]))}
    for i in range(hops):
        docs[f"MUTC-INT-{i:03d}"] = _doc(
            f"MUTC-INT-{i:03d}",
            "integration",
            f'entities:\n  - key: INT-C{i}\n    kind: integration\n    name: "Звено {i}"\n'
            f"entity_relations:\n"
            f"  - subject: INT-C{i}\n    predicate: reads_from\n    object: SYS-C{i}\n"
            f"  - subject: INT-C{i}\n    predicate: writes_to\n    object: SYS-C{i + 1}\n",
        )
    return _base(root, docs)


def test_a_cut_path_search_between_two_entities_is_said_never_reported_as_no_path(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = client_factory(local_knowledge_dir=_flow_chain(tmp_path / "kb", 4), **M14)
    body = _ask(client, "Как данные из SYS-C0 попадают в SYS-C4?")
    answer = body["answer"]
    assert CUT in answer, answer
    assert "не найдено (до" not in answer, answer  # a cut search never claims «no path within N steps»
    assert not [link for link in body["workflow"]["links"] if link["direction"] == "path"]


def test_control_a_chain_within_the_bound_is_found(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """The base is not broken: three links of the same chain (6 edges) are within the bound and found."""
    client = client_factory(local_knowledge_dir=_flow_chain(tmp_path / "kb", 3), **M14)
    body = _ask(client, "Как данные из SYS-C0 попадают в SYS-C3?")
    assert [link for link in body["workflow"]["links"] if link["direction"] == "path"], body["answer"]
    assert CUT not in body["answer"]


# --- T31c: a cut path search between two documents --------------------------------------------------------------------
def test_a_cut_path_search_between_two_documents_is_said_never_reported_as_no_link(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    docs = {
        f"MUTD-CH-{i:03d}": _doc(
            f"MUTD-CH-{i:03d}",
            "process",
            f"relations:\n  depends_on: [MUTD-CH-{i + 1:03d}]\n" if i < 8 else "",
        )
        for i in range(9)
    }
    client = client_factory(local_knowledge_dir=_base(tmp_path / "kb", docs), **M14)
    body = _ask(client, "Как связаны MUTD-CH-000 и MUTD-CH-008?")
    answer = body["answer"]
    assert CUT in answer, answer
    assert "не найдено" not in answer.split(CUT)[0][-200:] and "в доступном графе (до" not in answer, answer


# --- T31b: a neighbour list shown in part -------------------------------------------------------------------------
def test_a_neighbour_list_cut_by_the_walk_says_it_is_shown_in_part(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    keys = [f"SYS-N{i:02d}" for i in range(20)]
    hub = _doc(
        "MUTN-HUB-001",
        "integration",
        'entities:\n  - key: INT-HUB\n    kind: integration\n    name: "Сборщик"\n'
        + "".join(f'  - key: {k}\n    kind: system\n    name: "Система {k}"\n' for k in keys)
        + "entity_relations:\n"
        + "".join(f"  - subject: INT-HUB\n    predicate: reads_from\n    object: {k}\n" for k in keys),
    )
    client = client_factory(local_knowledge_dir=_base(tmp_path / "kb", {"MUTN-HUB-001": hub}), **M14)
    body = _ask(client, "Какие связи у INT-HUB?")
    shown = [link for link in body["workflow"]["links"] if link["graph"] == "entity"]
    assert shown and len(shown) < len(keys), len(shown)  # the list is a part of the 20 declared links
    assert "показаны не полностью" in body["answer"], body["answer"]
