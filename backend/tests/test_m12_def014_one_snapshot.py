"""DEF-M12-014 (M12 independent audit): one «Влияние изменений» preview reads ONE snapshot of the reader — the states of
the task links come from the same snapshot as the base revision it reports, even if the document moves meanwhile.
Synthetic documents only (DEF14-*)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.domain.models import UserContext
from tests.conftest import write_doc

TARGET = "DEF14-TGT-001"


def _doc(doc_id: str, body: str, extra: str = "") -> str:
    return (
        f"---\nid: {doc_id}\ntitle: Документ {doc_id}\ntype: process\nstatus: approved\nowner: demo-team\n"
        f"tags: [demo]\nreviewed_at: 2026-11-02\n{extra}synthetic: true\n---\n\n{body}"
    )


def test_def014_task_link_states_come_from_the_snapshot_of_the_preview(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    root = tmp_path / "def14" / "knowledge"
    root.mkdir(parents=True)
    write_doc(root, f"{TARGET}.md", _doc(TARGET, "# Цель\n\nСверка ежедневно.\n"))
    client = client_factory(local_knowledge_dir=root, work_seed_demo=False)
    assert client.post("/api/projects", json={"key": "DEF", "title": "Проект"}).status_code == 201
    task = client.post("/api/projects/DEF/tasks", json={"title": "Сверка"}).json()
    linked = client.post(
        f"/api/tasks/{task['key']}/links", json={"document_id": TARGET, "relation": "implements"}
    )
    assert linked.status_code == 201, linked.text
    base = client.get(f"/api/documents/{TARGET}").json()["revision"]

    # the document moves right after the preview has read its snapshot: every later read sees the new revision
    knowledge = client.app.state.container.knowledge  # type: ignore[attr-defined]
    original = knowledge.snapshot
    reads: list[str] = []

    async def moving(user: UserContext) -> Any:
        snapshot = await original(user)
        reads.append(snapshot.version)
        if len(reads) == 1:
            write_doc(
                root, f"{TARGET}.md", _doc(TARGET, "# Цель\n\nСверка ежедневно.\n", "summary: Сдвинулся\n")
            )
        return snapshot

    knowledge.snapshot = moving
    response = client.post(
        f"/api/documents/{TARGET}/impact",
        json={"base_revision": base, "proposed_content": _doc(TARGET, "# Цель\n\nСверка еженедельно.\n")},
    )
    knowledge.snapshot = original
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["base_revision"] == base
    assert client.get(f"/api/documents/{TARGET}").json()["revision"] != base  # it did move
    assert [t["state"] for t in result["visible_task_links"]] == ["current"]
    assert len(reads) == 1, reads  # one snapshot per preview
