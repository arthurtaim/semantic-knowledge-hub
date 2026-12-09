"""M13.1 R5 / PRE-03: the author routes parsed Markdown ON the event loop. A large body (480 KB of `[`) held the loop
for 2.6–11.4 s per request (`reports/m12/remediation/PRE-03_ON_LOOP_PARSING.md`): every other request of the process
— `/api/health`, an ordinary document — waited for it.

The parse (markdown-it: structure, WikiLinks, HTML preview, YAML + body validation) runs on the bounded «skh-authoring»
workers now (`app/services/offload.py`, the M12 «skh-quality» / «skh-impact» pattern); SQLite writes and the publication
stay on the loop, after the parse, exactly where they were. The import preview parses the body once for its metadata
and its links instead of three times. The document semantics do not change: the same functions, the same inputs.

Routes: `POST /api/documents/import/preview`, `POST /api/authoring/check`, draft create (`POST /api/drafts`, a change;
`POST /api/authoring/drafts`, a new document), draft update (`PUT /api/drafts/{id}`), `POST /api/drafts/{id}/apply-
template/preview`, `POST /api/ai/proposals` find_related; the unified document editor of main (8c34267) — the live
check `POST /api/drafts/check-edit` and a change draft created / updated from the form (`fields` + `body`). Synthetic
core fixtures only.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from markdown_it import MarkdownIt

from app.domain.markdown import parse_markdown
from app.domain.schema import parse_document
from app.domain.wikilinks import extract_wikilinks
from tests.conftest import CLIENT_HEADERS, FIXTURES_DIR

DOC = "SEM-DEC-001"
GAP = 0.3  # seconds: the longest pause of a 10 ms heartbeat on the app's loop; the old code paused for whole parses
# in every body this suite sends: the parses of OUR body, not of a fixture the snapshot re-reads
MARK = "R5MARK"
# ~1 s of markdown-it per parse on a laptop: a pause the heartbeat cannot miss (the threshold is 0.3 s)
BIG = MARK + "\n\n" + "[" * 120_000 + "\n"
SMALL = f"Абзац {MARK} про загрузку. См. [[SEM-ARCH-001]] и [[SEM-MISSING-404]].\n"

Request = Callable[[httpx.AsyncClient], Awaitable[httpx.Response]]


@pytest.fixture
def parses(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[bool, bool, str]]]:
    """Every markdown-it parse: (of a body this suite sent, ran on a thread with a running event loop, thread name)."""
    seen: list[tuple[bool, bool, str]] = []
    real = MarkdownIt.parse

    def spy(self: MarkdownIt, src: str, env: Any = None) -> Any:
        try:
            asyncio.get_running_loop()
            on_loop = True
        except RuntimeError:
            on_loop = False
        seen.append((MARK in src, on_loop, threading.current_thread().name))
        return real(self, src, env)

    monkeypatch.setattr(MarkdownIt, "parse", spy)
    yield seen


def _raw(client: TestClient) -> tuple[str, str]:
    doc = client.get(f"/api/documents/{DOC}").json()
    return str(doc["revision"]), str(doc["raw"])


def _changed(raw: str, body: str) -> str:
    head, sep, rest = raw.partition("\n---\n")
    return head + sep + "\n# Раздел\n\nАбзац.\n\n" + body + "\n" + rest


def _draft(client: TestClient, body: str) -> tuple[str, int]:
    revision, raw = _raw(client)
    created = client.post(
        "/api/drafts",
        json={
            "document_id": DOC,
            "base_revision": revision,
            "proposed_content": _changed(raw, body),
            "reason": "Синтетика R5",
        },
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"]), int(created.json()["edit_version"])


def _form_draft(client: TestClient, body: str) -> tuple[str, int]:
    revision, _raw_text = _raw(client)
    created = client.post(
        "/api/drafts",
        json={
            "document_id": DOC,
            "base_revision": revision,
            "fields": {"summary": "Форма R5"},
            "body": "# Раздел\n\n" + body,
            "reason": "Синтетика R5, форма",
        },
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"]), int(created.json()["edit_version"])


def _requests(client: TestClient, body: str) -> dict[str, Request]:
    """One request per PRE-03 route, built around `body` (drafts are created up front, outside the measurement)."""
    revision, raw = _raw(client)
    draft, version = _draft(client, body)
    form_draft, form_version = _form_draft(client, body)
    front = "---\nid: SEM-R5-001\ntitle: Импорт R5\ntype: process\nstatus: draft\nowner: r5\nsynthetic: true\n---\n\n"
    return {
        "import_preview": lambda ac: ac.post(
            "/api/documents/import/preview", json={"content": "# Импорт\n\n" + body, "filename": "r5.md"}
        ),
        "import_preview_yaml": lambda ac: ac.post(
            "/api/documents/import/preview", json={"content": front + body, "filename": "r5.md"}
        ),
        "authoring_check": lambda ac: ac.post(
            "/api/authoring/check", json={"metadata": {"title": "Проверка R5"}, "body": body}
        ),
        "draft_create": lambda ac: ac.post(
            "/api/drafts",
            json={
                "document_id": DOC,
                "base_revision": revision,
                "proposed_content": _changed(raw, body + "\nЕщё."),
                "reason": "Синтетика R5",
            },
        ),
        "new_document_draft": lambda ac: ac.post(
            "/api/authoring/drafts",
            json={
                "template_id": "knowledge_article",
                "metadata": {"title": "Новый R5"},
                "body": body,
                "reason": "R5 новый документ",
            },
        ),
        "draft_update": lambda ac: ac.put(
            f"/api/drafts/{draft}",
            json={"expected_version": version, "proposed_content": _changed(raw, body + "\nПравка.")},
        ),
        "apply_template_preview": lambda ac: ac.post(
            f"/api/drafts/{draft}/apply-template/preview", json={"template_id": "adr"}
        ),
        "find_related": lambda ac: ac.post(
            "/api/ai/proposals", json={"kind": "find_related", "draft_id": draft}
        ),
        "edit_check": lambda ac: ac.post(
            "/api/drafts/check-edit",
            json={
                "document_id": DOC,
                "base_revision": revision,
                "proposal_id": None,
                "fields": {"title": "Проверка формы R5"},
                "body": "# Раздел\n\n" + body,
                "origin": "manual",
            },
        ),
        "edit_draft_create": lambda ac: ac.post(
            "/api/drafts",
            json={
                "document_id": DOC,
                "base_revision": revision,
                "fields": {"title": "Форма R5"},
                "body": "# Раздел\n\n" + body + "\nЕщё.",
                "reason": "Синтетика R5, форма",
            },
        ),
        "edit_draft_update": lambda ac: ac.put(
            f"/api/drafts/{form_draft}",
            json={
                "expected_version": form_version,
                "fields": {"summary": "Форма R5, правка"},
                "body": body + "\nПравка.",
            },
        ),
    }


def _run(client: TestClient, requests: list[Request]) -> tuple[list[httpx.Response], float]:
    """The responses and the longest pause of a 10 ms heartbeat on the app's own event loop while they ran."""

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


ROUTES = [
    "import_preview",
    "import_preview_yaml",
    "authoring_check",
    "draft_create",
    "new_document_draft",
    "draft_update",
    "apply_template_preview",
    "find_related",
    "edit_check",
    "edit_draft_create",
    "edit_draft_update",
]


@pytest.mark.parametrize("route", ROUTES)
def test_r5_no_route_parses_markdown_on_the_event_loop(
    client: TestClient, parses: list[tuple[bool, bool, str]], route: str
) -> None:
    request = _requests(client, SMALL)[route]
    parses.clear()
    (response,), _gap = _run(client, [request])
    assert response.status_code in (200, 201), response.text
    ours = [(loop, thread) for mine, loop, thread in parses if mine]
    assert ours, "the route parsed nothing of the body"
    on_loop = [thread for loop, thread in ours if loop]
    assert not on_loop, f"{route}: {len(on_loop)} of {len(ours)} parses of the body ran on the event loop"
    assert all(thread.startswith("skh-authoring") for _loop, thread in ours), ours


@pytest.mark.parametrize("route", ROUTES)
def test_r5_a_large_body_never_blocks_the_event_loop(client: TestClient, route: str) -> None:
    request = _requests(client, BIG)[route]
    (response,), gap = _run(client, [request])
    assert response.status_code in (200, 201), response.text
    assert gap < GAP, f"{route}: the event loop stood still for {gap:.2f}s"


@pytest.mark.parametrize(("route", "most"), [("import_preview", 2), ("import_preview_yaml", 2)])
def test_r5_the_import_preview_parses_the_body_once_for_metadata_and_links(
    client: TestClient, parses: list[tuple[bool, bool, str]], route: str, most: int
) -> None:
    """One structural parse (metadata, summary, WikiLinks for the related documents and the unresolved check) and one
    HTML preview — not a parse per question asked of the same body (it was four)."""
    request = _requests(client, SMALL * 40)[route]
    parses.clear()
    (response,), _gap = _run(client, [request])
    assert response.status_code == 200, response.text
    body_parses = [thread for mine, _loop, thread in parses if mine]
    assert 1 <= len(body_parses) <= most, body_parses


def test_r5_heavy_parses_are_bounded_by_the_authoring_workers(client: TestClient) -> None:
    """Four large checks at once: at most AUTHORING_WORKERS parses run at a time; the rest queue (the loop is free)."""
    from app.services.offload import AUTHORING_WORKERS

    running = 0
    peak = 0
    lock = threading.Lock()
    real = MarkdownIt.parse

    def counting(self: MarkdownIt, src: str, env: Any = None) -> Any:
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        try:
            return real(self, src, env)
        finally:
            with lock:
                running -= 1

    request = _requests(client, BIG)["authoring_check"]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(MarkdownIt, "parse", counting)
        responses, gap = _run(client, [request] * 4)
    assert [r.status_code for r in responses] == [200] * 4
    assert 1 <= peak <= AUTHORING_WORKERS == 2
    assert gap < 1.0  # four queued checks: the loop waits for the GIL a little, never for whole parses


def test_r5_a_cancelled_draft_create_writes_nothing(client: TestClient) -> None:
    """The client goes away while the draft is being validated: the parse finishes on its worker and is discarded;
    the SQLite insert — after the parse, on the loop — never runs."""
    revision, raw = _raw(client)
    before = client.get("/api/drafts").json()

    async def run() -> None:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost", headers=CLIENT_HEADERS
        ) as ac:
            task = asyncio.ensure_future(
                ac.post(
                    "/api/drafts",
                    json={
                        "document_id": DOC,
                        "base_revision": revision,
                        "proposed_content": _changed(raw, BIG),
                        "reason": "R5 отмена",
                    },
                )
            )
            await asyncio.sleep(0.15)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await asyncio.sleep(1.5)  # the worker finishes its parse; nothing may follow it

    client.portal.call(run)  # type: ignore[union-attr]
    assert client.get("/api/drafts").json() == before


# --- the parse-once premise: one markdown-it parse gives the same links as a separate pass ------------------------------
def _bodies() -> Iterator[tuple[str, str]]:
    for path in sorted(FIXTURES_DIR.rglob("*.md")):
        parsed = parse_document(path.read_text(encoding="utf-8"))
        yield path.name, parsed.body
    yield from {
        "brackets": "[" * 3000,
        "wikilink_open": "[[" * 3000,
        "wikilinks_many": "[[SEM-ARCH-001]] " * 300,
        "code": "```\n[[SEM-ARCH-001]]\n```\n`[[SEM-DEC-001]]` [[SEM-DOM-001|подпись]]\n> [[SEM-ARCH-001#раздел]]\n",
        "table": "| a | b |\n|---|---|\n| [[SEM-ARCH-001]] | x |\n",
    }.items()


@pytest.mark.parametrize(("name", "body"), list(_bodies()))
def test_r5_one_parse_gives_the_links_of_a_separate_pass(name: str, body: str) -> None:
    assert parse_markdown(body).wikilinks == extract_wikilinks(body), name


def test_r5_the_document_parse_carries_the_links_of_its_body() -> None:
    for path in sorted(FIXTURES_DIR.rglob("*.md"))[:40]:
        parsed = parse_document(path.read_text(encoding="utf-8"))
        assert parsed.markdown is not None
        assert parsed.markdown.wikilinks == extract_wikilinks(parsed.body), path.name


def test_r5_a_coroutine_driven_without_a_loop_parses_in_its_own_thread() -> None:
    """The M8 bulk-import analysis drives `import_preview` on its own workers (`run_coroutine`, no event loop, no real
    suspension allowed): off_loop runs the parse right there instead of handing it to a loop that does not exist."""
    from app.services.offload import off_loop
    from app.services.onboarding.analysis import run_coroutine

    threads: list[str] = []

    def parse(text: str) -> int:
        threads.append(threading.current_thread().name)
        return len(parse_markdown(text).wikilinks)

    async def preview() -> int:
        return await off_loop(parse, SMALL)

    result: list[int] = []
    worker = threading.Thread(target=lambda: result.append(run_coroutine(preview())), name="m8-analysis")
    worker.start()
    worker.join(10)
    assert result == [2] and threads == ["m8-analysis"]
