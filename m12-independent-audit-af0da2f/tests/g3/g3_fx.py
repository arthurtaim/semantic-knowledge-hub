"""G3 audit helpers (own code): a SPY quality-review provider, a recorder on the container's global AI provider,
small API wrappers. Synthetic documents only (prefix AUD-)."""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient

from app.adapters.ai.quality_protocol import build_message, system_prompt


class Spy:
    """Implements the optional `review_quality` capability; records EVERY argument and the exact message the real
    adapters would send (system prompt + `build_message`). Any other attribute access that looks like a provider
    method is recorded too and fails loudly."""

    supports_quality_review = True
    mode = "spy"
    model = "spy-model"

    def __init__(self, reply: Any = None) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.messages: list[str] = []
        self.reply = reply

    async def review_quality(self, request: Any) -> Any:
        self.calls.append(("review_quality", request))
        self.messages.append(system_prompt() + "\n" + build_message(request))
        reply = self.reply(request) if callable(self.reply) else self.reply
        if isinstance(reply, BaseException):
            raise reply
        return '{"findings": []}' if reply is None else reply

    def __getattr__(self, name: str) -> Any:
        if name.startswith("supports_"):
            return False
        if name.startswith("_"):
            raise AttributeError(name)

        async def unexpected(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, (args, kwargs)))
            raise RuntimeError(f"spy: unexpected provider call {name}")

        return unexpected


def record_global_ai(client: TestClient) -> list[str]:
    """Wrap every public coroutine method of the container's own AI provider: any call is recorded (and still
    performed). Returns the live list of called method names."""
    container = client.app.state.container  # type: ignore[attr-defined]
    ai = container.ai
    called: list[str] = []
    for name in dir(ai):
        if name.startswith("_"):
            continue
        attr = getattr(ai, name, None)
        if inspect.iscoroutinefunction(attr):

            def make(n: str, f: Callable[..., Any]) -> Callable[..., Any]:
                async def wrapped(*a: Any, **k: Any) -> Any:
                    called.append(n)
                    return await f(*a, **k)

                return wrapped

            setattr(ai, name, make(name, attr))
    return called


def install_spy(client: TestClient, reply: Any = None) -> Spy:
    spy = Spy(reply)
    client.app.state.container.quality_review.provider = spy  # type: ignore[attr-defined]
    return spy


def reply(*findings: dict[str, Any]) -> str:
    return json.dumps({"findings": list(findings)}, ensure_ascii=False)


def q(doc_id: str, quote: str) -> dict[str, str]:
    return {"document_id": doc_id, "quote": quote}


def revision(client: TestClient, doc_id: str) -> str:
    r = client.get(f"/api/documents/{doc_id}")
    assert r.status_code == 200, r.text
    return str(r.json()["revision"])


def run_doc(client: TestClient, doc_id: str, **body: Any) -> Any:
    payload = {"base_revision": body.pop("base_revision", None) or revision(client, doc_id), **body}
    return client.post(f"/api/documents/{doc_id}/quality-review", json=payload)


def review(client: TestClient, doc_id: str, **body: Any) -> dict[str, Any]:
    r = run_doc(client, doc_id, **body)
    assert r.status_code == 200, r.text
    return dict(r.json())


def review_draft(client: TestClient, draft_id: str, **body: Any) -> dict[str, Any]:
    r = client.post(f"/api/drafts/{draft_id}/quality-review", json=body)
    assert r.status_code == 200, r.text
    return dict(r.json())


def propose(client: TestClient, doc_id: str, content: str) -> str:
    r = client.post(
        "/api/drafts",
        json={
            "document_id": doc_id,
            "base_revision": revision(client, doc_id),
            "proposed_content": content,
            "reason": "Синтетическая правка аудитора",
        },
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def of(result: dict[str, Any], category: str) -> list[dict[str, Any]]:
    return [f for f in result["findings"] if f["category"] == category]


def decide(client: TestClient, review_id: str, finding_id: str, decision: str) -> Any:
    return client.post(
        f"/api/quality-reviews/{review_id}/findings/{finding_id}/decision", json={"decision": decision}
    )
