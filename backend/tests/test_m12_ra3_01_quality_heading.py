"""RA3-01 (M12 re-audit #3): «Проверка качества» recognised headings with `^(#{1,6})\\s+(.+?)\\s*#*\\s*$` on every line
(the segmenter, the section map, the template-section rule) and the template rule ran `missing_sections` of main. On a
line `# a` + N blanks + `b` the first is cubic, the second quadratic; `re` holds the GIL, so the `skh-quality` workers did
not help — N = 2000 froze the whole backend for 30 s, `/api/health` included. Any author reaches it through a draft, any
reader through an approved document or a LINKED one. Every heading is read by `app/domain/headings.py` now (PRE-02),
linear and equal to the old expression. Synthetic RA3-* documents only."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import write_doc

LIMIT = (
    2.0  # seconds for a whole review; the old code needed ~30 s at 2000 blanks through uvicorn, 3.9 s at 1000
)


def _doc(doc_id: str, body: str, extra: str = "", doc_type: str = "process") -> str:
    return (
        f"---\nid: {doc_id}\ntitle: Синтетика {doc_id}\ntype: {doc_type}\nstatus: approved\nowner: ra3-team\n"
        f"tags: [ra3]\nreviewed_at: 2026-11-01\nsynthetic: true\n{extra}---\n\n# Раздел\n\n{body}\n"
    )


def _world(tmp_path: Path, client_factory: Callable[..., TestClient], docs: dict[str, str]) -> TestClient:
    root = tmp_path / "ra3" / "knowledge"
    root.mkdir(parents=True)
    for doc_id, text in docs.items():
        write_doc(root, f"{doc_id}.md", text)
    return client_factory(local_knowledge_dir=root, work_seed_demo=False)


def _review(client: TestClient, doc_id: str, **body: Any) -> tuple[dict[str, Any], float]:
    revision = client.get(f"/api/documents/{doc_id}").json()["revision"]
    started = time.perf_counter()
    response = client.post(
        f"/api/documents/{doc_id}/quality-review", json={"base_revision": revision, **body}
    )
    elapsed = time.perf_counter() - started
    assert response.status_code == 200, response.text
    return dict(response.json()), elapsed


def _line(blanks: int, hashes: str = "#") -> str:
    return f"{hashes} a" + " " * blanks + "b"


@pytest.mark.parametrize("blanks", [2000, 50_000])
def test_ra3_01_reviewing_a_document_with_a_long_heading_line_is_fast(
    tmp_path: Path, client_factory: Callable[..., TestClient], blanks: int
) -> None:
    body = "Набор RA3-SET обновляется еженедельно.\n\n" + _line(blanks) + "\n\nЕщё абзац."
    client = _world(tmp_path, client_factory, {"RA3-DOC": _doc("RA3-DOC", body)})
    _, elapsed = _review(client, "RA3-DOC")
    assert elapsed < LIMIT, elapsed


@pytest.mark.parametrize("blanks", [2000, 50_000])
def test_ra3_01_a_long_heading_line_in_a_linked_document_does_not_slow_the_review(
    tmp_path: Path, client_factory: Callable[..., TestClient], blanks: int
) -> None:
    partner = "Набор RA3-SET обновляется еженедельно.\n\n" + _line(blanks) + "\n\nЕщё абзац."
    client = _world(
        tmp_path,
        client_factory,
        {
            "RA3-LP": _doc("RA3-LP", partner),
            "RA3-LS": _doc("RA3-LS", "Набор RA3-SET обновляется ежедневно.", extra="related_ids: [RA3-LP]\n"),
        },
    )
    result, elapsed = _review(client, "RA3-LS", scope="linked")
    assert elapsed < LIMIT, elapsed
    assert any(
        f["category"] == "possible_contradiction" for f in result["findings"]
    )  # the partner is still read


@pytest.mark.parametrize("blanks", [2000, 50_000])
def test_ra3_01_the_template_section_rule_is_fast_on_a_long_section_line(
    tmp_path: Path, client_factory: Callable[..., TestClient], blanks: int
) -> None:
    """The template rule: `## …` lines through `missing_sections` (main, quadratic before PRE-02) and the empty-section
    check (the cubic expression)."""
    body = _line(blanks, "##") + "\n\n## Контекст\n\nТекст."
    client = _world(
        tmp_path,
        client_factory,
        {"RA3-TPL": _doc("RA3-TPL", body, extra="template: architecture\n", doc_type="architecture")},
    )
    result, elapsed = _review(client, "RA3-TPL")
    assert elapsed < LIMIT, elapsed
    assert any(f["code"] == "template_section_missing" for f in result["findings"])  # the rule still runs


def test_ra3_01_a_draft_with_a_long_heading_line_is_reviewed_fast(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    body = "Набор RA3-SET обновляется еженедельно."
    client = _world(tmp_path, client_factory, {"RA3-DRF": _doc("RA3-DRF", body)})
    revision = client.get("/api/documents/RA3-DRF").json()["revision"]
    created = client.post(
        "/api/drafts",
        json={
            "document_id": "RA3-DRF",
            "base_revision": revision,
            "proposed_content": _doc("RA3-DRF", body + "\n\n" + _line(50_000) + "\n\nЕщё абзац."),
            "reason": "Синтетическая правка RA3-01",
        },
    )
    assert created.status_code == 201, created.text
    started = time.perf_counter()
    response = client.post(f"/api/drafts/{created.json()['id']}/quality-review", json={})
    assert response.status_code == 200, response.text
    assert time.perf_counter() - started < LIMIT


def test_ra3_01_the_long_heading_is_still_a_heading_and_a_section() -> None:
    from app.domain.sentences import SentenceIndex
    from app.services.quality_review import _lines

    heading = _line(100_000)
    body = "Вводный абзац.\n\n" + heading + "\n\nТекст раздела."
    started = time.perf_counter()
    lines = _lines(body)
    index = SentenceIndex(body)
    assert time.perf_counter() - started < 0.5
    assert lines[-1].section == heading[2:]
    kinds = {s.line: s.kind for s in index.sentences()}
    assert kinds[3] == "heading"  # one unit, never prose
