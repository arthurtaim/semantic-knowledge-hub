"""M14.1 PF-04 (the deadline bounds the synchronous parts) and PF-05 (a disconnected client stops the work).

Before M14.1 the text work over a large document ran synchronously in the event loop: `asyncio.timeout` could not
interrupt it (a 1 s budget answered in 3–5 s) and a client that went away left the server computing the whole answer
(4.6–5.2 s of CPU after the disconnect). Now the work runs in worker threads that stop at their next checkpoint when
the awaiting request is cancelled — by its deadline or by the disconnect watcher of `/ask`. Synthetic data only.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any

from app.domain.markdown import section_blocks
from app.main import create_app
from app.services import prepared_text
from tests.conftest import TEST_TODAY
from tests.test_m141_pf03_prepared_text import LARGE_GRAPH_DOC, S3_ASK, S3_FLAGS, H, _s3_workspace


def _cold() -> None:
    prepared_text.clear()
    section_blocks.cache_clear()


def _app(settings_factory: Any, full_workspace: Path, **overrides: Any) -> Any:
    app = create_app(
        settings_factory(local_knowledge_dir=_s3_workspace(full_workspace), **S3_FLAGS, **overrides)
    )
    app.state.container.knowledge.today = lambda: TEST_TODAY
    return app


def test_pf04_a_one_second_budget_answers_within_one_and_a_half_seconds(
    settings_factory: Any, full_workspace: Path
) -> None:
    import httpx

    app = _app(settings_factory, full_workspace, m13_orchestration_wall_seconds=1.0)

    async def scenario() -> tuple[int, float, dict[str, Any]]:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://localhost", timeout=60
            ) as client:
                warm = await client.get(
                    f"/api/documents/{LARGE_GRAPH_DOC}", headers=H
                )  # sync and index first
                assert warm.status_code == 200
                _cold()
                started = time.perf_counter()
                r = await client.post("/api/assistant/ask", json=S3_ASK, headers=H)
                return r.status_code, time.perf_counter() - started, r.json()

    status, seconds, body = asyncio.run(scenario())
    assert status == 200, body
    assert seconds <= 1.5, seconds
    workflow = body["workflow"]
    # a cut answer says so; nothing unverified is shown as a fact
    assert workflow["state"] in ("budget_exhausted", "completed_partial", "completed")
    assert all(e["kind"] in ("verified_fact", "unapproved_quote") for e in workflow["evidence"])


def _post_then_disconnect(app: Any, after: float) -> tuple[float, float, list[dict[str, Any]]]:
    """POST /api/assistant/ask at the ASGI level; the client disconnects `after` seconds later. Returns (seconds from
    the disconnect to the app's return, process CPU seconds in the second after the disconnect, the messages sent)."""
    body = json.dumps(S3_ASK).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/assistant/ask",
        "raw_path": b"/api/assistant/ask",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"localhost"),
            (b"content-type", b"application/json"),
            (b"x-skh-client", b"test"),
            (b"content-length", str(len(body)).encode()),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("localhost", 80),
    }
    sent: list[dict[str, Any]] = []
    marks: dict[str, float] = {}

    async def scenario() -> None:
        async with app.router.lifespan_context(app):
            _cold()
            loop = asyncio.get_running_loop()
            delivered = False
            gone = asyncio.Event()

            def disconnect() -> (
                None
            ):  # an OS thread: the client goes away on time even if the event loop is busy
                marks["disconnect"], marks["cpu"] = time.perf_counter(), time.process_time()
                loop.call_soon_threadsafe(gone.set)

            def sample() -> None:
                marks["cpu_after"] = time.process_time()

            async def receive() -> dict[str, Any]:
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": body, "more_body": False}
                await gone.wait()
                return {"type": "http.disconnect"}

            async def send(message: dict[str, Any]) -> None:
                sent.append(message)

            timers = [threading.Timer(after, disconnect), threading.Timer(after + 1.0, sample)]
            for timer in timers:
                timer.start()
            await app(scope, receive, send)
            marks["returned"] = time.perf_counter()
            for timer in timers:
                await asyncio.to_thread(timer.join)

    asyncio.run(scenario())
    returned = max(0.0, marks["returned"] - marks["disconnect"])
    return returned, marks["cpu_after"] - marks["cpu"], sent


def test_pf05_a_disconnected_client_stops_the_work(settings_factory: Any, full_workspace: Path) -> None:
    app = _app(settings_factory, full_workspace)
    returned_after, cpu_after, sent = _post_then_disconnect(app, after=0.3)
    assert returned_after <= 0.5, returned_after
    assert cpu_after <= 0.5, cpu_after  # the card's bound: CPU after the disconnect ≤ 0.5 s
    assert not any(m.get("type") == "http.response.body" and m.get("body") for m in sent)
