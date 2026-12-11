"""M8 model suggestions: what one request really did, and the per-batch budget (Greenfield diagnosis 2026-12-11).

A rate limit / an authorization failure / an unreachable provider stops the request — the files after it are not
sent and the results already received stay. `ONBOARDING_AI_ITEMS` counts unique files WITH model suggestions, never
attempts; physical calls, failures and retries are counted separately. A file with suggestions is never sent again.
The model is a scripted double: every call is recorded, and a call the script did not expect fails the test."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.ai.base import AIProviderError
from tests.test_onboarding import batch_of, by_path

OK = '{"doc_type": "dataset", "confidence": 0.6}'
FILES = {
    "a.md": "# Alpha dataset\nAlpha refresh is daily.\n",
    "b.md": "# Beta dataset\nBeta refresh is weekly.\n",
    "c.md": "# Gamma dataset\nGamma refresh is monthly.\n",
    "d.md": "# Delta dataset\nDelta refresh is yearly.\n",
}
LEGACY_NOTE = "Модель не ответила или ответила не по формату — остаются подсказки по правилам."


class ScriptedModel:
    """Answers from a script (a reply text or an AIProviderError) and records the file name of every call."""

    supports_onboarding_suggestions = True
    mode = "internal_api"
    model = "scripted"

    def __init__(self) -> None:
        self.script: list[str | AIProviderError] = []
        self.calls: list[str] = []

    async def suggest_onboarding(self, request: Any) -> str:
        self.calls.append(request.filename)
        assert self.script, f"unexpected model call for {request.filename}"
        step = self.script.pop(0)
        if isinstance(step, AIProviderError):
            raise step
        return step


@pytest.fixture
def staged(
    client_factory: Callable[..., TestClient],
) -> Callable[..., tuple[TestClient, ScriptedModel, dict[str, Any], dict[str, str]]]:
    def make(
        files: list[str], **overrides: Any
    ) -> tuple[TestClient, ScriptedModel, dict[str, Any], dict[str, str]]:
        client = client_factory(**overrides)
        model = ScriptedModel()
        client.app.state.container.onboarding.suggester.provider = model  # type: ignore[attr-defined]
        batch = batch_of(client, {name: FILES[name] for name in files})
        ids = {path: item["item_id"] for path, item in by_path(batch).items()}
        return client, model, batch, ids

    return make


def run(client: TestClient, batch: dict[str, Any], item_ids: list[str]) -> dict[str, Any]:
    response = client.post(
        f"/api/onboarding/batches/{batch['batch_id']}/suggest", json={"item_ids": item_ids}
    )
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def item(client: TestClient, batch: dict[str, Any], item_id: str) -> dict[str, Any]:
    return client.get(f"/api/onboarding/batches/{batch['batch_id']}/items/{item_id}").json()  # type: ignore[no-any-return]


def outcome(result: dict[str, Any]) -> dict[str, Any]:
    o = result["outcome"]
    return {k: o[k] for k in ("done", "already_done", "failed", "not_sent", "calls", "stop_code")}


def test_every_file_answered_is_counted_once(staged: Callable[..., Any]) -> None:
    client, model, batch, ids = staged(["a.md", "b.md", "c.md"])
    model.script = [OK, OK, OK]
    result = run(client, batch, [ids["a.md"], ids["b.md"], ids["c.md"]])
    assert set(result["states"].values()) == {"done"}
    assert outcome(result) == {
        "done": 3,
        "already_done": 0,
        "failed": 0,
        "not_sent": 0,
        "calls": 3,
        "stop_code": None,
    }
    assert result["outcome"]["reason"] is None
    assert result["usage"] == {
        "documents_done": 3,
        "documents_limit": 20,
        "calls": 3,
        "failures": 0,
        "retries": 0,
    }


def test_a_rate_limit_after_two_answers_stops_the_rest_and_keeps_the_answers(
    staged: Callable[..., Any],
) -> None:
    client, model, batch, ids = staged(["a.md", "b.md", "c.md", "d.md"])
    model.script = [OK, OK, AIProviderError("ai_rate_limited", "limit")]
    result = run(client, batch, [ids[n] for n in ("a.md", "b.md", "c.md", "d.md")])
    assert model.calls == ["a.md", "b.md", "c.md"]  # d.md never left
    assert result["states"] == {
        ids["a.md"]: "done",
        ids["b.md"]: "done",
        ids["c.md"]: "failed",
        ids["d.md"]: "skipped",
    }
    assert outcome(result) == {
        "done": 2,
        "already_done": 0,
        "failed": 1,
        "not_sent": 1,
        "calls": 3,
        "stop_code": "ai_rate_limited",
    }
    assert "Лимит запросов модели" in result["outcome"]["reason"]
    assert "позже" in result["outcome"]["reason"]
    assert result["usage"] == {
        "documents_done": 2,
        "documents_limit": 20,
        "calls": 3,
        "failures": 1,
        "retries": 0,
    }
    kept = item(client, batch, ids["a.md"])
    assert kept["ai_state"] == "done" and [f for f in kept["fields"] if f["origin"] == "model"]
    limited = item(client, batch, ids["c.md"])
    assert limited["ai_state"] == "failed" and "Лимит запросов модели" in limited["ai_note"]
    assert item(client, batch, ids["d.md"])["ai_state"] == "none"


@pytest.mark.parametrize(
    ("code", "words"), [("ai_auth_failed", "авторизац"), ("ai_unreachable", "недоступна")]
)
def test_a_model_unavailable_from_the_first_call_gets_one_call_only(
    staged: Callable[..., Any], code: str, words: str
) -> None:
    client, model, batch, ids = staged(["a.md", "b.md", "c.md"])
    model.script = [AIProviderError(code, "down")]
    result = run(client, batch, [ids["a.md"], ids["b.md"], ids["c.md"]])
    assert model.calls == ["a.md"]
    assert outcome(result) == {
        "done": 0,
        "already_done": 0,
        "failed": 1,
        "not_sent": 2,
        "calls": 1,
        "stop_code": code,
    }
    assert words in result["outcome"]["reason"]
    assert result["usage"] == {
        "documents_done": 0,
        "documents_limit": 20,
        "calls": 1,
        "failures": 1,
        "retries": 0,
    }


def test_continuing_later_sends_only_files_without_suggestions(staged: Callable[..., Any]) -> None:
    client, model, batch, ids = staged(["a.md", "b.md", "c.md"])
    every = [ids["a.md"], ids["b.md"], ids["c.md"]]
    model.script = [OK, AIProviderError("ai_rate_limited", "limit")]
    run(client, batch, every)
    model.calls.clear()
    model.script = [OK, OK]
    result = run(client, batch, every)
    assert model.calls == ["b.md", "c.md"]  # a.md has suggestions: not sent again
    assert set(result["states"].values()) == {"done"}
    assert outcome(result) == {
        "done": 2,
        "already_done": 1,
        "failed": 0,
        "not_sent": 0,
        "calls": 2,
        "stop_code": None,
    }
    # b.md was sent twice: one more call and one retry, but it holds ONE place in the budget
    assert result["usage"] == {
        "documents_done": 3,
        "documents_limit": 20,
        "calls": 4,
        "failures": 1,
        "retries": 1,
    }


def test_the_batch_budget_counts_files_with_suggestions_not_attempts(staged: Callable[..., Any]) -> None:
    client, model, batch, ids = staged(["a.md", "b.md", "c.md"], onboarding_ai_items=2)
    every = [ids["a.md"], ids["b.md"], ids["c.md"]]
    model.script = [AIProviderError("ai_rate_limited", "limit")]
    first = run(client, batch, every)
    assert first["usage"]["documents_done"] == 0  # a failed attempt takes no place
    model.script = [OK, OK]
    result = run(client, batch, every)
    assert model.calls == ["a.md", "a.md", "b.md"]
    assert result["states"] == {ids["a.md"]: "done", ids["b.md"]: "done", ids["c.md"]: "skipped"}
    assert "Лимит подсказок модели на пакет (2)" in (result["note"] or "")
    assert result["usage"] == {
        "documents_done": 2,
        "documents_limit": 2,
        "calls": 3,
        "failures": 1,
        "retries": 1,
    }


def test_a_bad_reply_fails_one_file_and_a_file_listed_twice_is_sent_once(staged: Callable[..., Any]) -> None:
    client, model, batch, ids = staged(["a.md", "b.md"])
    model.script = ["не JSON", OK]
    result = run(client, batch, [ids["a.md"], ids["a.md"], ids["b.md"]])
    assert model.calls == ["a.md", "b.md"]  # no automatic second call for a.md, and the run went on
    assert result["states"] == {ids["a.md"]: "failed", ids["b.md"]: "done"}
    assert outcome(result) == {
        "done": 1,
        "already_done": 0,
        "failed": 1,
        "not_sent": 0,
        "calls": 2,
        "stop_code": None,
    }
    assert "не по формату" in item(client, batch, ids["a.md"])["ai_note"]


def test_suggestions_stored_before_the_counters_keep_working(staged: Callable[..., Any]) -> None:
    """Files of a batch analysed before this change carry only `state`/`code`: one call each is assumed."""
    client, model, batch, ids = staged(["a.md", "b.md"])
    store = client.app.state.container.onboarding.store  # type: ignore[attr-defined]
    store.set_ai(
        batch["batch_id"], ids["a.md"], {"state": "failed", "code": "ai_rate_limited", "note": LEGACY_NOTE}
    )
    store.set_ai(
        batch["batch_id"], ids["b.md"], {"state": "done", "suggestions": [], "dropped": 0, "note": "x"}
    )
    assert "Лимит запросов модели" in item(client, batch, ids["a.md"])["ai_note"]
    model.script = [OK]
    result = run(client, batch, [ids["a.md"], ids["b.md"]])
    assert model.calls == ["a.md"]
    assert result["usage"] == {
        "documents_done": 2,
        "documents_limit": 20,
        "calls": 3,
        "failures": 1,
        "retries": 1,
    }
