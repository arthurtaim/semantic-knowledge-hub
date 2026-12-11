"""M14.1 SM-03: model-written semantic profiles (`llm/1`, experiment) next to the extractive baseline (`extractive/1`).

ONE model call on an explicit request, over the verified quotes of the reader's own extractive build — never another
profile, never a document the reader cannot see. The server keeps only claims with a listed aspect, modality and quote
id, never above its quotes; the result is kept only for exactly the inputs it was built on. A scripted provider stands
in for the model: this checks the contract and the safety, not the quality of a real model (that is a live run).
Synthetic base, no network."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.ai.base import ProfileGenerationRequest
from tests.test_m14_semantic_profiles import ARIS, H, _client, _hide, _profile
from tests.test_m141_sm01_profile_actuality import _assess

CLAIMS = [
    {
        "aspect": "purpose",
        "text": "ARIS — репозиторий моделей бизнес-процессов.",
        "modality": "asserted",
        "evidence": ["Q1"],
    },
    {
        "aspect": "purpose",
        "text": "Ссылка на неизвестную цитату.",
        "modality": "asserted",
        "evidence": ["Q99"],
    },
    {
        "aspect": "contrast",
        "text": "Аспект, которого нет в списке.",
        "modality": "asserted",
        "evidence": ["Q1"],
    },
    {"aspect": "boundary", "text": "Утверждение без цитаты.", "modality": "asserted", "evidence": []},
]


@pytest.fixture
def scripted(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> tuple[TestClient, list[ProfileGenerationRequest]]:
    client = _client(
        client_factory,
        full_workspace,
        m14_semantic_profiles_enabled=True,
        m14_semantic_profile_generation_enabled=True,
    )
    calls: list[ProfileGenerationRequest] = []
    provider: Any = client.app.state.container.ai  # type: ignore[attr-defined]

    async def generate_profile(request: ProfileGenerationRequest, *, max_chars: int) -> str:
        calls.append(request)
        return json.dumps({"claims": CLAIMS}, ensure_ascii=False)

    provider.supports_profile_generation = True
    provider.generate_profile = generate_profile
    return client, calls


def _generate(client: TestClient) -> Any:
    return client.post(f"/api/semantic-profiles/{ARIS}/generate", headers=H)


def test_generation_keeps_only_traceable_claims_and_is_served_after_it(
    scripted: tuple[TestClient, list[ProfileGenerationRequest]],
) -> None:
    client, calls = scripted
    base = _profile(client, ARIS)
    response = _generate(client)
    assert response.status_code == 200, response.text
    profile = response.json()
    assert profile["algorithm"] == "llm/1" and profile["rejected_claims"] == 3 and len(calls) == 1
    generated = [c for c in profile["claims"] if c["generated"]]
    assert [c["text"] for c in generated] == [CLAIMS[0]["text"]]
    quoted = {
        c["source"]["document_id"] for c in base["claims"] if c["source"] and c["source"]["kind"] == "quote"
    }
    assert {e["document_id"] for e in generated[0]["evidence"]} <= quoted
    assert profile["manifest"] == base["manifest"]  # the model read nothing the extractive build did not
    assert _profile(client, ARIS)["artifact_revision"] == profile["artifact_revision"]


def test_a_quote_of_an_outdated_source_caps_the_generated_claim(
    scripted: tuple[TestClient, list[ProfileGenerationRequest]],
) -> None:
    client, _ = scripted
    _assess(client, "outdated", "Синтетика: описание ARIS устарело.")
    profile = _generate(client).json()
    generated = [c for c in profile["claims"] if c["generated"]]
    assert generated and all(c["modality"] == "historical" for c in generated)
    assert "purpose" in profile["gaps"]


def test_a_new_assessment_after_the_generation_serves_the_extractive_profile_again(
    scripted: tuple[TestClient, list[ProfileGenerationRequest]],
) -> None:
    client, _ = scripted
    assert _generate(client).json()["algorithm"] == "llm/1"
    _assess(client, "needs_clarification", "Синтетика: границы требуют уточнения.")
    assert _profile(client, ARIS)["algorithm"] == "extractive/1"


def test_the_model_is_not_called_without_quotes_the_reader_sees(
    scripted: tuple[TestClient, list[ProfileGenerationRequest]],
) -> None:
    client, calls = scripted
    _hide(client, "DEMO-SRC-002")  # the only source-system profile of ARIS: no quote left to generate from
    response = _generate(client)
    assert response.status_code in (200, 404) and calls == []


def test_generation_is_off_by_default_and_needs_a_capable_provider(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    off = _client(client_factory, full_workspace, m14_semantic_profiles_enabled=True)
    assert _generate(off).json()["code"] == "feature_disabled"
    mock = _client(
        client_factory,
        full_workspace,
        m14_semantic_profiles_enabled=True,
        m14_semantic_profile_generation_enabled=True,
    )
    assert _generate(mock).json()["code"] == "generation_unsupported"
