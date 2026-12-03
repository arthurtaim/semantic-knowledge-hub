"""M12 G0 baseline: the synthetic governance fixtures (fixtures/m12_governance, from the M12 task pack) load with the
CURRENT schema and validator — no new mandatory field, `importance` read as the existing manual level (PR #19).

The fixtures are a separate test corpus: their IDs (SEM-ARCH-001…) deliberately overlap the demo base's names, so they
are never copied into fixtures/knowledge and never served by a stand."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.domain.schema import parse_document

from .conftest import PROJECT_ROOT

M12_DIR = PROJECT_ROOT / "fixtures" / "m12_governance"
DOCS = sorted((M12_DIR / "docs").glob("*.md"))
PROPOSED = M12_DIR / "proposed" / "SEM-INT-002__candidate_change.md"


def test_the_pack_has_eight_documents_and_one_candidate_change() -> None:
    assert [p.stem for p in DOCS] == [
        "SEM-ARCH-001",
        "SEM-DATA-003",
        "SEM-DEC-005",
        "SEM-DEC-007",
        "SEM-GUIDE-008",
        "SEM-INT-002",
        "SEM-NOTE-006",
        "SEM-RUN-004",
    ]
    assert PROPOSED.is_file()


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.stem)
def test_every_fixture_parses_with_the_current_validator(path: Path) -> None:
    parsed = parse_document(path.read_text(encoding="utf-8"), expected_id=path.stem)
    assert parsed.errors == []
    assert parsed.metadata["id"] == path.stem
    assert parsed.metadata["synthetic"] is True


def test_importance_and_review_dates_are_read_as_written() -> None:
    meta = {p.stem: parse_document(p.read_text(encoding="utf-8")).metadata for p in DOCS}
    assert meta["SEM-ARCH-001"]["importance"] == "t1"
    assert meta["SEM-GUIDE-008"]["importance"] is None  # absent on purpose: «Не определён»
    assert meta["SEM-NOTE-006"]["reviewed_at"] is None  # absent on purpose
    assert meta["SEM-NOTE-006"]["owner"] == "unassigned"
    assert meta["SEM-DEC-007"]["status"] == "deprecated"
    assert str(meta["SEM-ARCH-001"]["reviewed_at"]) == "2026-03-01"


def test_the_candidate_change_keeps_the_id_and_changes_only_the_body() -> None:
    before = parse_document((M12_DIR / "docs" / "SEM-INT-002.md").read_text(encoding="utf-8"))
    after = parse_document(PROPOSED.read_text(encoding="utf-8"))
    assert after.errors == []
    assert after.metadata == before.metadata
    assert "ежедневно передаёт" in before.body and "еженедельно передаёт" in after.body


def test_every_json_contract_example_is_valid_json() -> None:
    for path in sorted(M12_DIR.glob("*/*.json")):
        json.loads(path.read_text(encoding="utf-8"))


def test_the_fixtures_load_as_a_knowledge_base_without_new_fields(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    knowledge = tmp_path / "m12" / "knowledge"
    knowledge.mkdir(parents=True)
    for path in DOCS:
        shutil.copyfile(path, knowledge / path.name)
    client = client_factory(local_knowledge_dir=knowledge)
    listed = client.get("/api/documents", params={"size": 50}).json()
    assert listed["total"] == 8
    assert {item["id"]: item["importance"] for item in listed["items"]}["SEM-GUIDE-008"] is None
    assert client.get("/api/knowledge/issues").json() == []
