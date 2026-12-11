"""M14.1 SM-01: a semantic profile depends on the analyst's «Актуальность» of every source it read.

An analyst marks the main source of the ARIS profile «Неактуален» (the auditor's probe p6): the profile must not keep
presenting that source's purpose as current. The assessment (status, assessed revision, version — a comment change is
a new version) is an input of the profile: in its manifest, its cache key and its artifact revision, and the re-check
before an answer leaves (`still_visible`) compares it, as it compares the revision (mutant SP1) and fails closed
without a snapshot (mutant SP2). Synthetic base, mock provider, no network."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.services import semantic_profiles as sp
from tests.test_m14_semantic_profiles import ARIS, H, _client, _profile

SOURCE = "DEMO-SRC-002"  # «ARIS: условная модель процессных метаданных» — the purpose / boundary of the ARIS profile


@pytest.fixture
def on(client_factory: Callable[..., TestClient], full_workspace: Path) -> TestClient:
    return _client(client_factory, full_workspace, m14_semantic_profiles_enabled=True)


def _assess(client: TestClient, status: str, comment: str | None) -> None:
    view = client.get(f"/api/documents/{SOURCE}/actuality", headers=H).json()
    body = {
        "status": status,
        "comment": comment,
        "revision": view["revision"],
        "expected_version": view["actuality"]["version"],
    }
    response = client.put(f"/api/documents/{SOURCE}/actuality", json=body, headers=H)
    assert response.status_code == 200, response.text


def _from_source(
    profile: dict[str, Any], aspects: tuple[str, ...] = ("purpose", "boundary")
) -> list[dict[str, Any]]:
    return [
        c
        for c in profile["claims"]
        if c["aspect"] in aspects and c["source"] and c["source"].get("document_id") == SOURCE
    ]


def test_an_outdated_source_is_no_longer_asserted_and_the_profile_changes(on: TestClient) -> None:
    before = _profile(on, ARIS)
    assert _from_source(before) and all(c["modality"] == "asserted" for c in _from_source(before))
    _assess(on, "outdated", "Синтетика: описание ARIS устарело, назначение изменилось.")
    after = _profile(on, ARIS)
    assert after["artifact_revision"] != before["artifact_revision"]
    claims = _from_source(after)
    assert claims and all(c["modality"] == "historical" for c in claims)
    assert all(c["source"]["actuality"] == "outdated" for c in claims)
    entry = next(m for m in after["manifest"] if m["document_id"] == SOURCE)
    assert entry["actuality"] == "outdated" and entry["assessed_revision"]
    assert (
        "purpose" in after["gaps"] and after["state"] == "incomplete"
    )  # no current source says what ARIS is for


def test_a_comment_change_is_a_new_input(on: TestClient) -> None:
    _assess(on, "outdated", "Синтетика: назначение изменилось.")
    first = _profile(on, ARIS)
    _assess(on, "outdated", "Синтетика: назначение и границы изменились.")
    assert _profile(on, ARIS)["artifact_revision"] != first["artifact_revision"]


def test_the_answer_never_carries_an_outdated_purpose_as_asserted(on: TestClient) -> None:
    _assess(on, "outdated", "Синтетика: описание ARIS устарело.")
    response = on.post(
        "/api/assistant/ask",
        json={"question": "Какое назначение у ARIS?", "skill_id": "research_compare"},
        headers=H,
    )
    assert response.status_code == 200, response.text
    for profile in response.json()["workflow"].get("profiles") or []:
        assert all(c["modality"] != "asserted" for c in _from_source(profile))


# --- the re-check before an answer leaves ---------------------------------------------------------------------------
def _built(on: TestClient) -> tuple[Any, Any]:
    container: Any = on.app.state.container  # type: ignore[attr-defined]
    profile = sp.ProfileInfo.model_validate(_profile(on, ARIS))
    return container, profile


def test_still_visible_fails_closed_without_a_snapshot(on: TestClient) -> None:
    _, profile = _built(on)
    assert not sp.still_visible(profile, None)  # mutant SP2


def test_still_visible_rejects_a_changed_revision(on: TestClient) -> None:
    container, profile = _built(on)
    snapshot = container.knowledge._repository  # the reader's current snapshot, taken below
    entry = profile.manifest[0]
    changed = profile.model_copy(
        update={"manifest": [entry.model_copy(update={"revision": "r-older"}), *profile.manifest[1:]]}
    )
    import asyncio

    from app.domain.models import UserContext

    current = asyncio.run(snapshot.snapshot(UserContext(user_id="local-demo-user", display_name="Demo")))
    assert sp.still_visible(profile, current, container.knowledge.actuality_store)
    assert not sp.still_visible(changed, current, container.knowledge.actuality_store)  # mutant SP1


def test_still_visible_rejects_an_assessment_made_after_the_build(on: TestClient) -> None:
    import asyncio

    from app.domain.models import UserContext

    container, profile = _built(on)
    current = asyncio.run(
        container.knowledge._repository.snapshot(UserContext(user_id="local-demo-user", display_name="Demo"))
    )
    assert sp.still_visible(profile, current, container.knowledge.actuality_store)
    _assess(on, "needs_clarification", "Синтетика: границы требуют уточнения.")
    assert not sp.still_visible(profile, current, container.knowledge.actuality_store)
