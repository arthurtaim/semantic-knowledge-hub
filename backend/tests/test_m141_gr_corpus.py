"""The M14.1 graph-semantics corpus (fixtures/m14/knowledge, order §9.6) is valid, synthetic and has the shapes its
README promises — so the semantics tests stand on what they claim to stand on."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

CORPUS = Path(__file__).resolve().parents[2] / "fixtures" / "m14" / "knowledge"


@pytest.fixture
def client(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "knowledge"
    shutil.copytree(CORPUS, kb)
    return client_factory(local_knowledge_dir=kb, entity_graph_enabled=True)


def _front(path: Path) -> str:
    return path.read_text(encoding="utf-8").split("---", 2)[1]


def test_every_document_is_synthetic_and_in_the_grf_namespace() -> None:
    files = sorted(CORPUS.rglob("*.md"))
    assert len(files) == 32
    for path in files:
        front = _front(path)
        assert re.search(r"^synthetic: true$", front, re.M), path
        assert re.search(r"^id: GRF-[A-Z]+-\d{3}$", front, re.M), path


def test_the_corpus_validates_without_issues(client: TestClient) -> None:
    response = client.get("/api/knowledge/issues")
    assert response.status_code == 200 and response.json() == []


def test_the_document_graph_has_the_promised_shape(client: TestClient) -> None:
    diag: dict[str, Any] = client.get("/api/graph/diagnostics").json()
    assert (diag["nodes"], diag["edges"]) == (46, 34)
    assert diag["edges_by_type"] == {
        "constrains": 2,
        "consumes": 8,
        "depends_on": 6,
        "produces": 8,
        "references": 9,
        "supersedes": 1,
    }
    assert diag["dangling"] == []


def test_the_statuses_and_the_entities_are_as_described() -> None:
    statuses = [re.search(r"^status: (\w+)$", _front(p), re.M) for p in CORPUS.rglob("*.md")]
    counts: dict[str, int] = {}
    for found in statuses:
        assert found is not None
        counts[found.group(1)] = counts.get(found.group(1), 0) + 1
    assert counts == {"approved": 28, "deprecated": 2, "draft": 2}
    keys = [m for p in CORPUS.rglob("*.md") for m in re.findall(r"^  - key: (\S+)$", _front(p), re.M)]
    assert len(keys) == len(set(keys)) == 42


def test_the_ambiguous_alias_names_two_gateways() -> None:
    front = _front(next(CORPUS.rglob("GRF-SRC-007.md")))
    assert front.count('aliases: ["Шлюз"]') == 2
