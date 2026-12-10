"""M14.1 SM-02, SM-04, SM-05: what a semantic profile may say and about whom.

- SM-02: a system's purpose / boundary / constraints come only from a source-system profile that declares it (not
  from an integration that names it); a domain profile is an aggregate — its documents' purposes are theirs, the
  domain's purpose stays a gap; no claim but a gap is without a source (no «contrast» out of nowhere).
- SM-04: a scope label is matched as whole words.
- SM-05: subjects come from the projection (systems) and a declared scopes file (domains) — no document id in code.
Synthetic base, mock provider, no network."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.services import semantic_profiles as sp
from app.services.entity_graph import EntityGraph
from tests.test_m14_semantic_profiles import ARIS, H, _client, _profile

SCOPES = Path(__file__).resolve().parents[2] / "fixtures" / "m14" / "profile_scopes.yaml"


@pytest.fixture
def on(client_factory: Callable[..., TestClient], full_workspace: Path) -> TestClient:
    return _client(
        client_factory,
        full_workspace,
        m14_semantic_profiles_enabled=True,
        m14_semantic_profile_scopes_file=SCOPES,
    )


def _doc_type(client: TestClient, doc_id: str) -> str:
    return str(client.get(f"/api/documents/{doc_id}", headers=H).json()["type"])


def test_a_system_aspect_comes_only_from_its_source_profile(on: TestClient) -> None:
    profile = _profile(on, ARIS)
    aspects = [c for c in profile["claims"] if c["aspect"] in ("purpose", "boundary", "constraint")]
    assert aspects and {c["source"]["document_id"] for c in aspects} == {"DEMO-SRC-002"}
    assert all(_doc_type(on, c["source"]["document_id"]) == "source" for c in aspects)


def test_a_domain_profile_is_an_aggregate_with_sourced_claims_only(on: TestClient) -> None:
    profile = _profile(on, "derived:domain:process-metadata")
    assert profile["aggregate"] and profile["experimental"]
    assert not [c for c in profile["claims"] if c["aspect"] in ("purpose", "contrast")]
    assert {"purpose", "boundary"} <= set(profile["gaps"]) and profile["state"] == "incomplete"
    members = [c for c in profile["claims"] if c["aspect"] == "member_purpose"]
    assert members and all(c["source"] and c["source"]["document_id"] for c in members)
    assert all(c["source"] is not None for c in profile["claims"] if c["aspect"] != "gap")


def test_without_a_scopes_file_there_are_no_domain_profiles(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    client = _client(client_factory, full_workspace, m14_semantic_profiles_enabled=True)
    kinds = {p["kind"] for p in client.get("/api/semantic-profiles", headers=H).json()}
    assert kinds == {"system"}
    assert client.get("/api/semantic-profiles/derived:domain:process-metadata", headers=H).status_code == 404


def test_the_profiles_module_names_no_document_and_matches_scope_labels_as_whole_words() -> None:
    source = Path(sp.__file__).read_text(encoding="utf-8")
    assert not re.search(
        r"\b(?:DEMO|SEM|SYS|GRF|EVD)-[A-Z0-9]", source
    )  # SM-05: no fixture ids in production
    egraph = EntityGraph(generation="g", entities={}, relations=[], diagnostics=[], documents={})
    scopes: tuple[Any, ...] = sp.load_scopes(SCOPES)
    assert [s.profile_id for s in sp.mentioned("Что такое метаданные процессов?", egraph, scopes=scopes)] == [
        "derived:domain:process-metadata"
    ]
    assert sp.mentioned("Где лежат метаданные процессовой модели?", egraph, scopes=scopes) == []  # SM-04
