"""PRE-02 round 5 (R5-01) through the M12 routes: the quality review (G3) and the impact preview (G2) read the M10
relation grammar on every sentence that names a relation. Before PRE-02 `334a038` the grammar split a run of spaces
between two `\\s*` and `re` held the GIL: a draft sentence «Поток ARIS в каталог пишет в SYS-CAT, ошибочно» + 16 000
spaces stopped every request of the process for 27 s in either route. The synthetic demo corpus (seeded into a
temporary workspace) supplies the registered names; nothing is written outside it."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient

API_LIMIT = 3.0  # seconds for one request: about 0.9 s with the demo corpus; the old grammar needed 5.7–7.1 s
BLANKS = 8_000  # the old grammar: about 7 s per route on this input (quadratic: 27 s at 16 000)
SENTENCE = "Поток ARIS в каталог пишет в SYS-CAT, ошибочно" + " " * BLANKS + "x."


def _proposed(client: TestClient, doc_id: str) -> tuple[str, str]:
    doc = client.get(f"/api/documents/{doc_id}").json()
    head, separator, body = doc["raw"].partition("\n---\n")
    return doc["revision"], head + separator + "\n# Раздел R5\n\nАбзац.\n\n" + SENTENCE + "\n" + body


def _demo(tmp_path: Path, client_factory: Callable[..., TestClient]) -> TestClient:
    return client_factory(local_knowledge_dir=tmp_path / "r5-knowledge", seed_fixtures=True)


def test_r5_01_a_quality_review_of_a_refuted_relation_with_a_blank_run_is_fast(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    client = _demo(tmp_path, client_factory)
    revision, content = _proposed(client, "DEMO-ADR-002")
    draft = client.post(
        "/api/drafts",
        json={
            "document_id": "DEMO-ADR-002",
            "base_revision": revision,
            "proposed_content": content,
            "reason": "Синтетическая правка R5-01",
        },
    )
    assert draft.status_code == 201, draft.text
    started = time.perf_counter()
    review = client.post(f"/api/drafts/{draft.json()['id']}/quality-review", json={})
    elapsed = time.perf_counter() - started
    assert review.status_code == 200, review.text
    assert elapsed < API_LIMIT, elapsed


def test_r5_01_an_impact_preview_of_a_refuted_relation_with_a_blank_run_is_fast(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    client = _demo(tmp_path, client_factory)
    revision, content = _proposed(client, "DEMO-INT-001")
    started = time.perf_counter()
    impact = client.post(
        "/api/documents/DEMO-INT-001/impact", json={"base_revision": revision, "proposed_content": content}
    )
    elapsed = time.perf_counter() - started
    assert impact.status_code == 200, impact.text
    assert elapsed < API_LIMIT, elapsed
