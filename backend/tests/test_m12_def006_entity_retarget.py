"""DEF-M12-006 (M12 independent audit; docs/DOCUMENT_IMPACT.md §2): an entity relation declaration of another document
that the change silently re-binds to ANOTHER entity (same name, other stable key) — or binds for the first time — is
listed in «может потребовать проверки», with the declaration, its document, revision and the old and new entity keys.
Identity is compared by the projection's own resolution (entity id = kind + key), never by similarity; documents the
reader cannot see never appear. Synthetic documents only (DEF6-*)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.adapters.knowledge.records import assemble_snapshot
from app.domain.models import UserContext
from tests.conftest import write_doc

TARGET = "DEF6-TGT-001"
GAMMA_1 = "entities:\n  - key: DEF6-DS-G1\n    kind: dataset\n    name: Гамма\n"
READER = (
    "entities:\n  - key: DEF6-INT-READER\n    kind: integration\n    name: Читатель шесть\n"
    "entity_relations:\n  - subject: DEF6-INT-READER\n    predicate: reads_from\n    object: Гамма\n"
)


def _doc(doc_id: str, body: str, extra: str = "", status: str = "approved") -> str:
    return (
        f"---\nid: {doc_id}\ntitle: Документ {doc_id}\ntype: process\nstatus: {status}\nowner: demo-team\n"
        f"tags: [demo]\nreviewed_at: 2026-11-02\n{extra}synthetic: true\n---\n\n{body}"
    )


def _corpus(homonym_status: str = "draft") -> dict[str, str]:
    return {
        TARGET: _doc(TARGET, "# Цель\n\nНабор Гамма описан здесь.\n", GAMMA_1),
        # another entity with the SAME NAME and another key
        "DEF6-HOM-002": _doc(
            "DEF6-HOM-002",
            "# Другой набор\n\nДругой набор с тем же названием.\n",
            "entities:\n  - key: DEF6-DS-G2\n    kind: dataset\n    name: Гамма\n",
            status=homonym_status,
        ),
        # refers to «Гамма» BY NAME; no link to the target document at all
        "DEF6-USE-003": _doc("DEF6-USE-003", "# Интеграция\n\nИнтеграция читает набор Гамма.\n", READER),
        # refers to the other entity by its KEY: its meaning never changes
        "DEF6-KEY-004": _doc(
            "DEF6-KEY-004",
            "# По ключу\n\nСвязь по ключу.\n",
            "entities:\n  - key: DEF6-INT-KEYED\n    kind: integration\n    name: Ключевой поток\n"
            "entity_relations:\n  - subject: DEF6-INT-KEYED\n    predicate: reads_from\n    object: DEF6-DS-G2\n",
        ),
        # the same name in prose only: not a declaration
        "DEF6-PROSE-005": _doc("DEF6-PROSE-005", "# Проза\n\nНабор Гамма упоминается в тексте.\n"),
    }


def _world(client_factory: Callable[..., TestClient], tmp_path: Path, docs: dict[str, str]) -> TestClient:
    root = tmp_path / "def6" / "knowledge"
    root.mkdir(parents=True)
    for doc_id, text in docs.items():
        write_doc(root, f"{doc_id}.md", text)
    return client_factory(local_knowledge_dir=root, work_seed_demo=False)


def _preview(client: TestClient, content: str) -> dict[str, Any]:
    base = client.get(f"/api/documents/{TARGET}").json()["revision"]
    response = client.post(
        f"/api/documents/{TARGET}/impact", json={"base_revision": base, "proposed_content": content}
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _documents(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {i["id"]: i for i in result["potentially_affected"] if i["kind"] == "document"}


WITHOUT_GAMMA = _doc(TARGET, "# Цель\n\nНабор Гамма больше не описан.\n")


def test_def006_a_declaration_silently_rebound_to_a_homonym_is_listed_with_both_keys(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = _world(client_factory, tmp_path, _corpus())
    result = _preview(client, WITHOUT_GAMMA)
    relation_changes = {
        (c["kind"], c["object"]) for c in result["changes"] if c["kind"].startswith("entity_relation")
    }
    assert {
        ("entity_relation_removed", "DEF6-DS-G1"),
        ("entity_relation_added", "DEF6-DS-G2"),
    } <= relation_changes
    listed = _documents(result)
    use = listed["DEF6-USE-003"]
    assert (use["label"], use["evidence_kind"], use["depth"]) == ("may_require_review", "entity_reference", 1)
    [evidence] = use["evidence"]
    assert (evidence["field"], evidence["relation"], evidence["source_document_id"]) == (
        "entity_relations[0]",
        "reads_from",
        "DEF6-USE-003",
    )
    assert (
        evidence["source_revision"]
        == use["revision"]
        == client.get("/api/documents/DEF6-USE-003").json()["revision"]
    )
    assert "DEF6-DS-G1" in use["why"] and "DEF6-DS-G2" in use["why"] and "Гамма" in use["why"]
    # resolution by key never changes; a name in prose is not a declaration
    assert "DEF6-KEY-004" not in listed and "DEF6-PROSE-005" not in listed
    assert result["summary"]["may_require_review"] >= 1


def test_def006_an_ambiguity_the_change_removes_binds_a_declaration_and_is_listed(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    # the homonym is approved too: «Гамма» is ambiguous now; without G1 it silently means G2
    client = _world(client_factory, tmp_path, _corpus(homonym_status="approved"))
    result = _preview(client, WITHOUT_GAMMA)
    use = _documents(result)["DEF6-USE-003"]
    assert use["label"] == "may_require_review"
    assert "DEF6-DS-G2" in use["why"] and use["evidence"][0]["field"] == "entity_relations[0]"


def test_def006_a_change_that_keeps_the_resolution_lists_nothing(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = _world(client_factory, tmp_path, _corpus())
    result = _preview(client, _doc(TARGET, "# Цель\n\nНабор Гамма описан здесь иначе.\n", GAMMA_1))
    assert _documents(result) == {}


def test_def006_a_reader_who_cannot_see_the_homonym_learns_nothing_about_it(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = _world(client_factory, tmp_path, _corpus())
    repo = client.app.state.container.knowledge.repository  # type: ignore[attr-defined]
    original = repo.snapshot

    async def without_homonym(user: UserContext) -> Any:
        full = await original(user)
        kept = [d for d in full.documents.values() if d.id != "DEF6-HOM-002"]
        return assemble_snapshot(kept, f"{full.version}-def6-{len(kept)}", [])

    repo.snapshot = without_homonym
    result = _preview(client, WITHOUT_GAMMA)
    text = json.dumps(result, ensure_ascii=False)
    assert "DEF6-HOM-002" not in text and "DEF6-DS-G2" not in text
    # for this reader «Гамма» simply stops being declared: said as before (an unresolved reference)
    use = _documents(result)["DEF6-USE-003"]
    assert use["label"] == "may_require_review" and "не будет объявлена" in use["why"]
