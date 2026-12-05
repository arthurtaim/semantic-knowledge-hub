"""RA4-03 (M12 re-audit #4, P2): «Проверка качества» of a DRAFT parsed the whole draft (YAML, Markdown, WikiLinks —
`build_record`) inside the coroutine `_draft`, on the event loop; only the rules ran on the «skh-quality» workers. A
480 KB draft of `[` held the loop for 3.8 s per review, four reviews at once for 14 s — every other request of the
process waited, `/api/health` included. The GET state and a finding decision load the same subject. The parse runs on
the same bounded workers now, so the loop stays free. Synthetic RA4-* documents only."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import app.services.quality_review as quality_mod
from app.adapters.knowledge.records import build_record as records_build_record
from tests.conftest import CLIENT_HEADERS, write_doc

DOC = "RA4-QR"
GAP = 0.3  # seconds: the longest pause of a 10 ms heartbeat on the app's event loop; the old code paused for the parse
# Four reviews at once keep both «skh-quality» workers busy; the loop thread then waits its turn for the GIL (a convoy),
# never for a whole parse. That load is measured outside the suite (REPORT §11): a timing bound on it would be flaky.

Request = Callable[[httpx.AsyncClient], Awaitable[httpx.Response]]


def _doc(body: str) -> str:
    return (
        f"---\nid: {DOC}\ntitle: Синтетика {DOC}\ntype: process\nstatus: approved\nowner: ra4-team\n"
        f"tags: [ra4]\nreviewed_at: 2026-11-01\nsynthetic: true\n---\n\n# Раздел\n\n{body}\n"
    )


def _world(tmp_path: Path, client_factory: Callable[..., TestClient]) -> TestClient:
    root = tmp_path / "ra4" / "knowledge"
    root.mkdir(parents=True)
    write_doc(root, f"{DOC}.md", _doc("Набор RA4-SET обновляется еженедельно."))
    return client_factory(local_knowledge_dir=root, work_seed_demo=False)


def _draft(client: TestClient, body: str) -> str:
    revision = client.get(f"/api/documents/{DOC}").json()["revision"]
    created = client.post(
        "/api/drafts",
        json={
            "document_id": DOC,
            "base_revision": revision,
            "proposed_content": _doc(body),
            "reason": "Синтетическая правка RA4-03",
        },
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _loop_gap(client: TestClient, requests: list[Request]) -> tuple[list[httpx.Response], float]:
    """The responses and the longest pause of a 10 ms heartbeat on the app's own event loop while they ran (as in
    `test_m12_def005_impact_bounds`): a pause of seconds means every other request of the process waited."""

    async def run() -> tuple[list[httpx.Response], float]:
        done = asyncio.Event()
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost", headers=CLIENT_HEADERS, timeout=120
        ) as ac:

            async def calls() -> list[httpx.Response]:
                try:
                    return list(await asyncio.gather(*(request(ac) for request in requests)))
                finally:
                    done.set()

            async def beat() -> float:
                worst, last = 0.0, time.perf_counter()
                while not done.is_set():
                    await asyncio.sleep(0.01)
                    now = time.perf_counter()
                    worst, last = max(worst, now - last), now
                return worst

            responses, gap = await asyncio.gather(calls(), beat())
            return responses, gap

    return client.portal.call(run)  # type: ignore[union-attr]


def _review(draft: str, body: dict[str, Any]) -> Request:
    return lambda ac: ac.post(f"/api/drafts/{draft}/quality-review", json=body)


def test_ra4_03_reviewing_a_large_draft_never_blocks_the_event_loop(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    client = _world(tmp_path, client_factory)
    draft = _draft(client, "[" * 240_000)
    responses, gap = _loop_gap(client, [_review(draft, {})])
    assert [r.status_code for r in responses] == [200], responses[0].text
    assert gap < GAP, f"the event loop stood still for {gap:.2f}s during one draft review"


def test_ra4_03_the_draft_is_parsed_only_on_the_quality_workers(
    tmp_path: Path, client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every entry point that loads the draft — the run, the GET state, a finding decision — parses it off the loop."""
    client = _world(tmp_path, client_factory)
    draft = _draft(client, "Набор RA4-SET описан в [[RA4-MISSING-DOC]].")
    real = records_build_record
    on_loop: list[bool] = []

    def spy(*args: Any, **kwargs: Any) -> Any:
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return real(*args, **kwargs)

    monkeypatch.setattr(quality_mod, "build_record", spy)
    review = client.post(f"/api/drafts/{draft}/quality-review", json={})
    assert review.status_code == 200, review.text
    state = client.get(f"/api/drafts/{draft}/quality-review")
    assert state.status_code == 200, state.text
    findings = review.json()["findings"]
    assert findings  # the broken link
    decided = client.post(
        f"/api/quality-reviews/{review.json()['review_id']}/findings/{findings[0]['id']}/decision",
        json={"decision": "confirmed"},
    )
    assert decided.status_code == 200, decided.text
    assert len(on_loop) >= 3 and not any(on_loop), on_loop  # run, state, decision
