"""M14.1 independent test pass — model-written semantic profiles `llm/1` (E13, E14, E18, E21).

Scripted-provider level: the provider's `generate_profile` is a test double (it may fail, wait, see the reader's
documents change, or answer differently per call). It checks the server's contract — nothing partial is published,
nothing is generated from a generated profile, a parallel regeneration never mixes two replies, every call is
counted once — never the quality of a real model (truly-live). Synthetic base (fixtures), no network."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.ai import metering
from app.adapters.ai.base import AIProviderError, ProfileGenerationRequest
from app.services import semantic_profiles as sp
from tests.test_m14_semantic_profiles import ARIS, H, _client, _hide, _profile

QUOTED = "DEMO-SRC-002"  # the source-system document whose verified quotes the ARIS profile is built from


def _claims(text: str) -> str:
    return json.dumps(
        {"claims": [{"aspect": "purpose", "text": text, "modality": "asserted", "evidence": ["Q1"]}]},
        ensure_ascii=False,
    )


@pytest.fixture
def gen(client_factory: Callable[..., TestClient], full_workspace: Path) -> TestClient:
    client = _client(
        client_factory,
        full_workspace,
        m14_semantic_profiles_enabled=True,
        m14_semantic_profile_generation_enabled=True,
    )
    provider: Any = client.app.state.container.ai  # type: ignore[attr-defined]
    provider.supports_profile_generation = True
    return client


def _script(
    client: TestClient, reply: Callable[[ProfileGenerationRequest], Any]
) -> list[ProfileGenerationRequest]:
    calls: list[ProfileGenerationRequest] = []
    provider: Any = client.app.state.container.ai  # type: ignore[attr-defined]

    async def generate_profile(request: ProfileGenerationRequest, *, max_chars: int) -> str:
        calls.append(request)
        out = reply(request)
        return str(await out) if asyncio.iscoroutine(out) else str(out)

    provider.generate_profile = generate_profile
    return calls


def _generate(client: TestClient) -> Any:
    quiet = TestClient(client.app, base_url="http://localhost", headers=H, raise_server_exceptions=False)
    return quiet.post(f"/api/semantic-profiles/{ARIS}/generate")


def _store(client: TestClient) -> sp.ProfileStore:
    return client.app.state.container.semantic_profiles  # type: ignore[attr-defined,no-any-return]


# --- E14: a failed generation publishes nothing --------------------------------------------------------------------------------
def _failing(code: str) -> Callable[[ProfileGenerationRequest], Any]:
    def fail(_request: ProfileGenerationRequest) -> Any:
        raise AIProviderError(code, "synthetic provider failure")

    return fail


@pytest.mark.parametrize("code", ["ai_unreachable", "ai_timeout"])
def test_e14_a_provider_error_or_timeout_publishes_no_generated_profile(gen: TestClient, code: str) -> None:
    """E14: the provider fails (unreachable, timed out) during `llm/1`: a neutral 502 `generation_failed`, and the
    profile served afterwards is the extractive one, unchanged (same artifact revision) — nothing partial is kept."""
    before = _profile(gen, ARIS)
    calls = _script(gen, _failing(code))
    failed = _generate(gen)
    assert failed.status_code == 502 and failed.json()["code"] == "generation_failed", failed.text
    after = _profile(gen, ARIS)
    assert len(calls) == 1 and dict(_store(gen)._generated) == {}
    assert after["algorithm"] == "extractive/1" and after["artifact_revision"] == before["artifact_revision"]


def test_e14_mutation_control_a_store_that_keeps_a_partial_profile_on_failure_serves_it(
    gen: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: a `generate` that keeps what it has (an empty generated profile) when the model fails — the profile
    served afterwards is that partial `llm/1` one."""
    real = sp.ProfileStore.generate

    async def keeps_on_failure(
        self: sp.ProfileStore, subject: Any, snapshot: Any, egraph: Any, provider: Any, allowed: Any = None
    ) -> Any:
        try:
            return await real(self, subject, snapshot, egraph, provider, allowed)
        except AIProviderError:
            base = await self.fetch(subject, snapshot, egraph, allowed)
            assert base is not None
            inputs = sp._inputs(subject, snapshot, egraph, allowed, self.actuality)
            self.keep(
                (subject.profile_id, inputs, sp.GENERATED_ALGORITHM), sp._generated_profile(base, [], 0, "x")
            )
            raise

    monkeypatch.setattr(sp.ProfileStore, "generate", keeps_on_failure)
    _script(gen, _failing("ai_unreachable"))
    assert _generate(gen).status_code == 502
    assert _profile(gen, ARIS)["algorithm"] == "llm/1"


def test_e14_a_source_lost_during_the_generation_keeps_nothing(gen: TestClient) -> None:
    """E14 / E09: the reader loses the quoted source while the model writes: 409 `sources_changed`, and no generated
    profile is kept (nothing stands on the lost source)."""

    def lose_then_answer(_request: ProfileGenerationRequest) -> str:
        _hide(gen, QUOTED)
        return _claims("ARIS — репозиторий моделей бизнес-процессов.")

    _script(gen, lose_then_answer)
    lost = _generate(gen)
    assert lost.status_code == 409 and lost.json()["code"] == "sources_changed", lost.text
    assert dict(_store(gen)._generated) == {}  # nothing kept for any inputs


def test_e14_mutation_control_without_the_recheck_the_generated_profile_is_kept(
    gen: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sp, "still_visible", lambda *_a, **_k: True)

    def lose_then_answer(_request: ProfileGenerationRequest) -> str:
        _hide(gen, QUOTED)
        return _claims("ARIS — репозиторий моделей бизнес-процессов.")

    _script(gen, lose_then_answer)
    assert _generate(gen).status_code == 200
    assert len(_store(gen)._generated) == 1


# --- E18 / E21: never generated from a generated profile; every call counted once -------------------------------------------------
def test_e18_a_second_generation_never_feeds_the_generated_profile_back_to_the_model(gen: TestClient) -> None:
    """E18: generating twice calls the model ONCE; the second request serves the kept `llm/1` profile and no quote the
    model ever received is a generated claim (only verbatim quotes of the extractive build). Manual mutation M9 (the
    `base.algorithm != ALGORITHM` guard of `ProfileStore.generate` removed) makes the second request call the model
    with the generated text as a quote (recorded in the matrix)."""
    written = "ARIS — модельный текст, а не цитата источника."
    calls = _script(gen, lambda _r: _claims(written))
    first = _generate(gen)
    second = _generate(gen)
    assert first.status_code == second.status_code == 200
    assert first.json()["algorithm"] == second.json()["algorithm"] == "llm/1"
    assert second.json()["artifact_revision"] == first.json()["artifact_revision"]
    assert len(calls) == 1
    assert all(written not in quote for c in calls for _qid, _doc, quote in c.quotes)


def _metered(gen: TestClient) -> metering.CallMeter:
    meter = metering.CallMeter()
    provider: Any = gen.app.state.container.ai  # type: ignore[attr-defined]
    provider.generate_profile = metering._wrap_coro(meter, "generate_profile", provider.generate_profile)
    return meter


def test_e21_a_generation_is_one_logical_model_call_and_a_warm_read_is_none(gen: TestClient) -> None:
    """E21: one generation = one logical model request of `generate_profile`; reading the profile afterwards (warm) and
    asking for the generation again (refresh of a kept profile) add none."""
    _script(gen, lambda _r: _claims("ARIS — репозиторий моделей бизнес-процессов."))
    meter = _metered(gen)
    assert _generate(gen).status_code == 200
    _profile(gen, ARIS)
    assert _generate(gen).status_code == 200
    assert (meter.logical, meter.by_method) == (1, {"generate_profile": 1})


@pytest.mark.xfail(
    strict=True,
    reason="E21: the llm/1 profile generation is not run under metering.purpose('derived'): the meter's `derived` "
    "counter (documented in adapters/ai/metering.py as the Semantic Memory generation requests) stays 0",
)
def test_e21_a_profile_generation_is_counted_as_derived(gen: TestClient) -> None:
    _script(gen, lambda _r: _claims("ARIS — репозиторий моделей бизнес-процессов."))
    meter = _metered(gen)
    assert _generate(gen).status_code == 200
    assert meter.derived == 1


# --- E13: two regenerations at once never mix their replies ---------------------------------------------------------------------
def _parallel(gen: TestClient) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    texts = ["ARIS — первый ответ модели.", "ARIS — второй ответ модели."]
    both_in = threading.Barrier(2, timeout=5)
    order: list[str] = []
    lock = threading.Lock()

    async def reply(_request: ProfileGenerationRequest) -> str:
        with lock:
            text = texts[len(order)]
            order.append(text)
        await asyncio.to_thread(both_in.wait)  # both generations are in flight before either answers
        return _claims(text)

    _script(gen, reply)
    results: list[dict[str, Any]] = []

    def run() -> None:  # the app's own client (one event loop): two requests in flight on it at once
        response = gen.post(f"/api/semantic-profiles/{ARIS}/generate", headers=H)
        assert response.status_code == 200, response.text
        results.append(response.json())

    threads = [threading.Thread(target=run, daemon=True) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    assert not any(t.is_alive() for t in threads), "a generation never returned"
    return results, _profile(gen, ARIS), order


def _generated_texts(profile: dict[str, Any]) -> list[str]:
    return sorted(c["text"] for c in profile["claims"] if c.get("generated"))


def test_e13_parallel_regenerations_each_answer_whole_and_the_kept_profile_is_one_of_them(
    gen: TestClient,
) -> None:
    """E13: two generations of the same profile at once: each response carries exactly its own reply, and the profile
    served afterwards is one whole reply (never a mix of both, never a third state)."""
    results, served, order = _parallel(gen)
    assert len(results) == 2 and len(order) == 2
    assert sorted(t for r in results for t in _generated_texts(r)) == sorted(order)
    assert _generated_texts(served) in ([order[0]], [order[1]])


def test_e13_mutation_control_a_keep_that_merges_into_the_kept_profile_mixes_the_replies(
    gen: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = sp.ProfileStore.keep

    def merging(self: sp.ProfileStore, key: Any, profile: Any) -> None:
        old = self._generated.get(key)
        if old is not None:
            profile = profile.model_copy(
                update={"claims": [*old.claims, *[c for c in profile.claims if c not in old.claims]]}
            )
        real(self, key, profile)

    monkeypatch.setattr(sp.ProfileStore, "keep", merging)
    _results, served, order = _parallel(gen)
    assert _generated_texts(served) == sorted(order)
