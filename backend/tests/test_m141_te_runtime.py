"""M14.1 independent test pass — runtime invariants (T39, T40, T42, T43, T47).

Deterministic level: no network, no live model. Delays are controlled sleeps or events in test doubles, never random;
timings are CPU minima or growth ratios in a child interpreter (tests/timing.py), never one wall-clock reading against
a machine-dependent bound. Every guard has a negative control: an in-test mutant that removes it and is seen to fail,
or a recorded manual mutation (listed in the docstring)."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, TypeVar

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.ai import metering
from app.adapters.ai.base import AIProviderError, AnswerOptions
from app.adapters.ai.mock import MockAIProvider
from app.adapters.knowledge.base import KnowledgeSnapshot
from app.api import assistant as assistant_api
from app.main import create_app
from app.orchestration import engine as engine_module
from app.services import offload
from app.services.entity_graph import EntityGraph, EntityGraphService, build_entity_graph
from tests.conftest import TEST_TODAY
from tests.support import m141_te as te
from tests.test_m141_te_two_worlds import QUESTIONS, _gateways
from tests.timing import BACKEND, LINEAR_RATIO

T = TypeVar("T")


# --- T42: retries and nested failures are counted per logical request ---------------------------------------------------
class _Retrying(MockAIProvider):
    """A provider that reaches its endpoint `tries` times for one request (a transient failure, then success)."""

    def __init__(self, tries: list[int]) -> None:
        super().__init__()
        self.tries = list(tries)

    async def answer(self, question: str, passages: Any, options: Any) -> Any:
        for _ in range(self.tries.pop(0)):
            metering.record_attempt()
            metering.record_physical()
        return await super().answer(question, passages, options)


class _NestedFailing(MockAIProvider):
    """`answer` reads its own public `stream_answer`, which fails at the endpoint: ONE request, ONE failure."""

    async def stream_answer(self, *_a: Any, **_k: Any) -> AsyncIterator[Any]:
        metering.record_attempt()
        raise AIProviderError("ai_unreachable", "synthetic endpoint failure")
        yield  # pragma: no cover — makes this an async generator

    async def answer(self, question: str, passages: Any, options: Any) -> Any:
        async for _ in self.stream_answer(question, passages, options):
            pass
        raise AssertionError("unreachable")


def _three_requests_with_retries() -> metering.CallMeter:
    """Three logical requests: 3 tries, 1 try, 2 tries. Retries are the tries beyond the first OF EACH request: 2+0+1."""
    provider = _Retrying([3, 1, 2])
    meter = metering.meter_provider(provider, metering.CallMeter())

    async def main() -> None:
        for _ in range(3):
            await provider.answer("Как часто обновляется TEX-DS-001?", [], AnswerOptions(terms=[]))

    asyncio.run(main())
    return meter


def test_t42_retries_are_counted_per_logical_request() -> None:
    """T42 (CM1): three requests that needed 3, 1 and 2 tries are 3 logical requests, 6 attempts, 6 physical calls and
    3 retries — a request that succeeded on its first try after a retried one adds no retry."""
    meter = _three_requests_with_retries()
    assert (meter.logical, meter.attempts, meter.physical, meter.retries) == (3, 6, 6, 3)
    assert meter.by_method == {"answer": 3} and meter.failed == meter.cancelled == 0


def test_t42_mutation_control_retries_counted_over_the_whole_meter_are_caught(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Control: count a retry whenever the METER already saw an attempt (not the request) — the counts above break."""

    def global_retry() -> None:
        current = metering._OPEN.get()
        if current is None:
            return
        current.meter.attempts += 1
        current.attempts += 1
        if current.meter.attempts > 1:
            current.meter.retries += 1

    monkeypatch.setattr(metering, "record_attempt", global_retry)
    meter = _three_requests_with_retries()
    assert meter.retries != 3


def _nested_failure() -> metering.CallMeter:
    provider = _NestedFailing()
    meter = metering.meter_provider(provider, metering.CallMeter())
    with pytest.raises(AIProviderError):
        asyncio.run(provider.answer("Как часто обновляется TEX-DS-001?", [], AnswerOptions(terms=[])))
    return meter


def test_t42_a_failure_inside_a_nested_public_call_is_one_failed_request() -> None:
    """T42 (CM4): `answer` → its own `stream_answer` → endpoint failure is one logical request, one attempt, no physical
    call and ONE failed request (the nested public call is part of the outer one)."""
    meter = _nested_failure()
    assert (meter.logical, meter.attempts, meter.physical, meter.failed) == (1, 1, 0, 1)
    assert meter.by_method == {"answer": 1} and meter.legacy == 2


def test_t42_mutation_control_without_the_nesting_guard_the_failure_counts_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_begin = metering._begin

    def no_guard(meter: metering.CallMeter, name: str) -> tuple[Any, Any]:
        token = metering._OPEN.set(None)
        try:
            return real_begin(meter, name)
        finally:
            metering._OPEN.reset(token)

    monkeypatch.setattr(metering, "_begin", no_guard)
    meter = _nested_failure()
    assert (meter.logical, meter.failed) == (2, 2)


# --- T40: a cancelled caller of the read lane keeps its slot until the thread really ends --------------------------------
ReadLane = Callable[..., Awaitable[Any]]


def _free_slots(slots: threading.BoundedSemaphore) -> int:
    taken = 0
    while slots.acquire(blocking=False):
        taken += 1
    for _ in range(taken):
        slots.release()
    return taken


def _slot_violations(read: ReadLane, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Run a build in the read lane, cancel its caller mid-build, and record what the lane did with its slot."""
    slots = threading.BoundedSemaphore(offload.READ_WORKERS)
    monkeypatch.setattr(offload, "READ_SLOTS", slots)
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    late: list[str] = []

    def build() -> str:
        started.set()
        assert release.wait(5)
        finished.set()
        return "built"

    violations: list[str] = []

    async def main() -> None:
        caller: asyncio.Future[Any] = asyncio.ensure_future(read(build))
        assert await asyncio.to_thread(started.wait, 5)
        caller.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            late.append(await caller)
        # the thread still runs: its slot must still be taken (else a third build could start beside two running)
        if _free_slots(slots) != offload.READ_WORKERS - 1:
            violations.append("slot freed while the build still runs")
        release.set()
        assert await asyncio.to_thread(finished.wait, 5)
        for _ in range(50):
            if _free_slots(slots) == offload.READ_WORKERS:
                break
            await asyncio.sleep(0.02)
        else:
            violations.append("slot never returned after the build ended")

    asyncio.run(main())
    if late:
        violations.append("the cancelled caller received the late result")
    return violations


def test_t40_a_cancelled_reader_keeps_the_slot_until_the_build_ends_and_gets_no_late_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T40: the caller of `off_loop_read` is cancelled while its build runs in a thread: it stops waiting at once, gets
    nothing later, the slot stays taken while the thread runs (the lane's bound holds) and is returned when it ends."""
    assert _slot_violations(offload.off_loop_read, monkeypatch) == []


def test_t40_mutation_control_a_lane_that_frees_the_slot_on_cancel_is_caught(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Control: the slot taken in the event loop and freed when the CALLER goes (not when the thread ends)."""

    async def frees_on_cancel(fn: Callable[[], T]) -> T:
        offload.READ_SLOTS.acquire()
        try:
            return await asyncio.to_thread(fn)
        finally:
            offload.READ_SLOTS.release()

    assert "slot freed while the build still runs" in _slot_violations(frees_on_cancel, monkeypatch)


def test_t40_mutation_control_a_lane_that_leaks_the_slot_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    async def leaks(fn: Callable[[], T]) -> T:
        def bounded() -> T:
            offload.READ_SLOTS.acquire()
            return fn()

        return await asyncio.to_thread(bounded)

    assert "slot never returned after the build ended" in _slot_violations(leaks, monkeypatch)


# --- T40: a disconnected /ask with a conversation leaves an interrupted turn and nothing later --------------------------------
CONVERSATION = "conv-te-cancel-01"


def _ask_and_leave(
    app: Any, seconds_of_work: float = 0.6, leave_after: float = 0.2
) -> tuple[list[dict[str, Any]], dict[str, int], list[dict[str, Any]]]:
    """POST /api/assistant/ask with a conversation at the ASGI level, inside the app's lifespan; the skill run first
    waits `seconds_of_work`; the client disconnects after `leave_after` s; then the test waits long enough for a late
    result and reads the conversation back. Returns (the ASGI messages sent, the counts of the run, the stored turns)."""
    body = json.dumps(
        {"question": QUESTIONS[1], "skill_id": "explain_graph", "conversation_id": CONVERSATION}
    ).encode()
    headers = [
        (b"host", b"localhost"),
        (b"content-type", b"application/json"),
        (b"x-skh-client", b"test"),
        (b"x-skh-browser", te.BROWSER["X-SKH-Browser"].encode()),
        (b"content-length", str(len(body)).encode()),
    ]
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
        "headers": headers,
        "client": ("testclient", 50001),
        "server": ("localhost", 80),
    }
    sent: list[dict[str, Any]] = []
    counts = {"started": 0, "finished": 0}
    turns: list[dict[str, Any]] = []

    async def scenario() -> None:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
                assert (
                    await client.get("/api/documents", headers=te.H)
                ).status_code == 200  # sync and index first
                skills = app.state.container.skills
                original = skills.run

                async def slow(user: Any, plan: Any) -> Any:
                    counts["started"] += 1
                    await asyncio.sleep(seconds_of_work)
                    out = await original(user, plan)
                    counts["finished"] += 1
                    return out

                skills.run = slow
                delivered = False
                gone = asyncio.Event()

                async def receive() -> dict[str, Any]:
                    nonlocal delivered
                    if not delivered:
                        delivered = True
                        return {"type": "http.request", "body": body, "more_body": False}
                    await gone.wait()
                    return {"type": "http.disconnect"}

                async def send(message: dict[str, Any]) -> None:
                    sent.append(message)

                asyncio.get_running_loop().call_later(leave_after, gone.set)
                await app(scope, receive, send)
                await asyncio.sleep(
                    seconds_of_work + 0.5
                )  # time enough for a late result, were the work still running
                r = await client.get(
                    f"/api/assistant/conversations/{CONVERSATION}", headers={**te.H, **te.BROWSER}
                )
                assert r.status_code == 200, r.text
                turns.extend(r.json()["turns"])

    asyncio.run(scenario())
    return sent, counts, turns


@pytest.fixture
def leaving_app(settings_factory: Callable[..., Any], tmp_path: Path) -> Any:
    kb = _gateways(tmp_path / "kb", with_secret=False)
    app = create_app(settings_factory(local_knowledge_dir=kb, **te.M14_FLAGS))
    app.state.container.knowledge.today = lambda: TEST_TODAY
    return app


def test_t40_a_client_that_leaves_gets_an_interrupted_turn_and_no_late_answer(leaving_app: Any) -> None:
    """T40: the client disconnects while the answer is being computed: the response is 499 with no body, the stored
    turn is `interrupted` with no response, and the work stopped — the skill run never finished, nothing was stored
    after the disconnect."""
    sent, counts, turns = _ask_and_leave(leaving_app)
    starts = [m for m in sent if m["type"] == "http.response.start"]
    assert [m["status"] for m in starts] == [499]
    assert not any(m.get("body") for m in sent if m["type"] == "http.response.body")
    assert counts == {"started": 1, "finished": 0}
    assert [(t["status"], t["response"]) for t in turns] == [("interrupted", None)]


def test_t40_mutation_control_a_request_that_ignores_the_disconnect_publishes_late(
    leaving_app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: `until_disconnected` replaced by a plain await — the work runs to the end for nobody and its answer is
    stored as a done turn."""

    async def plain(_request: Any, work: Awaitable[T]) -> T:
        return await work

    monkeypatch.setattr(assistant_api, "until_disconnected", plain)
    _sent, counts, turns = _ask_and_leave(leaving_app)
    assert counts["finished"] == 1 and [t["status"] for t in turns] == ["done"]


# --- T39: the deadline at the M14 stages — graph traversal and the re-check -----------------------------------------------
WALL = 1.5
MARGIN = 0.75


def _graph_world(client_factory: Callable[..., TestClient], tmp_path: Path, **extra: Any) -> TestClient:
    return te.client(client_factory, _gateways(tmp_path / "kb", with_secret=False), **extra)


def _timed(c: TestClient, question: str = QUESTIONS[1]) -> tuple[dict[str, Any], float]:
    started = time.monotonic()
    body = te.ask(c, question)
    return body, time.monotonic() - started


def _graph_items(body: dict[str, Any]) -> dict[str, Any]:
    wf = body["workflow"]
    return {
        "links": wf["links"],
        "paths": wf["paths"],
        "flows": wf["derived_flows"],
        "quotes": [e for e in wf["evidence"] if e.get("quote")],
        "citations": body.get("citations") or [],
    }


def test_t39_the_answer_has_graph_items_when_nothing_is_slow(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """The baseline of the T39 checks below: in time, the same question is answered with verified entity links (each
    with its declaring document and revision) and a derived flow."""
    body, _ = _timed(_graph_world(client_factory, tmp_path, m13_orchestration_wall_seconds=WALL))
    items = _graph_items(body)
    entity = [link for link in items["links"] if link["graph"] == "entity"]
    assert entity and all(link["declared_in"] and link["revisions"] for link in entity), items["links"]
    assert items["flows"]


def test_t39_a_graph_traversal_past_the_deadline_ends_the_answer_in_time_without_links(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """T39 (traversal stage): the graph specialist does not finish before the deadline: the answer comes within the
    wall budget plus the technical margin, is `budget_exhausted`, and shows no link, path or derived flow — nothing the
    traversal did not finish is presented. Manual mutation M7 (engine `_run_level` without its `asyncio.timeout`) makes
    this wait for the whole slow step (recorded in the matrix)."""
    c = _graph_world(client_factory, tmp_path, m13_orchestration_wall_seconds=WALL)

    def slow(original: Any) -> Any:
        async def run(ctx: Any, step: Any) -> Any:
            await asyncio.sleep(6.0)
            return await original(ctx, step)

        return run

    te.with_specialist(c, "graph_analysis", slow)
    body, elapsed = _timed(c)
    assert elapsed <= WALL + MARGIN, elapsed
    assert body["workflow"]["state"] == "budget_exhausted"
    items = _graph_items(body)
    assert items["links"] == items["paths"] == items["flows"] == []


def test_t39_a_recheck_that_does_not_come_back_presents_no_graph_fact_or_quote(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """T39 (re-check stage) / T33i: the reader's snapshot for the re-check does not come back before the deadline: no
    quote, citation, link, path or derived flow is presented (none could be re-checked), the state says the budget ran
    out and a warning says why."""
    c = _graph_world(client_factory, tmp_path, m13_orchestration_wall_seconds=WALL)
    orch = te.container(c).orchestrator

    async def never(*_a: Any, **_k: Any) -> KnowledgeSnapshot | None:
        return None  # what `_current` returns when the snapshot did not answer before the deadline

    orch._current = never
    body, elapsed = _timed(c)
    assert elapsed <= WALL + MARGIN
    assert body["workflow"]["state"] == "budget_exhausted"
    assert all(v == [] for v in _graph_items(body).values()), _graph_items(body)
    assert any("повторную проверку" in w for w in body["warnings"]), body["warnings"]


def test_t39_mutation_control_without_the_link_recheck_unchecked_links_are_shown(
    client_factory: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = _graph_world(client_factory, tmp_path, m13_orchestration_wall_seconds=WALL)
    orch = te.container(c).orchestrator

    async def never(*_a: Any, **_k: Any) -> KnowledgeSnapshot | None:
        return None

    orch._current = never
    monkeypatch.setattr(engine_module, "recheck_links", lambda *_a, **_k: None)
    body, _ = _timed(c)
    assert _graph_items(body)["links"]


def _projection_unavailable_at_recheck(monkeypatch: pytest.MonkeyPatch) -> None:
    """At the re-check only, the entity projection of the reader's current snapshot cannot be built (a timeout or a failed
    build: the same branch of `graph_now`). The specialists before it used the projection normally."""
    real = engine_module.graph_now

    class Failing:
        async def current_for(self, *_a: Any, **_k: Any) -> Any:
            raise TimeoutError

    async def at_recheck(*args: Any, **kwargs: Any) -> Any:
        return await real(*args, **{**kwargs, "entity_graph": Failing()})

    monkeypatch.setattr(engine_module, "graph_now", at_recheck)


def test_t39_entity_links_that_cannot_be_rechecked_are_not_shown(
    client_factory: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T33i / T39: the documents re-check fine but the entity projection cannot be re-checked in time: every entity link
    and derived flow goes; no claim of the answer stands on an entity link."""
    c = _graph_world(client_factory, tmp_path)
    _projection_unavailable_at_recheck(monkeypatch)
    body = te.ask(c, QUESTIONS[1])
    wf = body["workflow"]
    assert not any(link["graph"] == "entity" for link in wf["links"]), wf["links"]
    assert wf["derived_flows"] == []


def test_t33i_mutation_control_without_the_link_recheck_entity_links_stay(
    client_factory: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = _graph_world(client_factory, tmp_path)
    _projection_unavailable_at_recheck(monkeypatch)
    monkeypatch.setattr(engine_module, "recheck_links", lambda *_a, **_k: None)
    body = te.ask(c, QUESTIONS[1])
    assert any(link["graph"] == "entity" for link in body["workflow"]["links"])


# --- T43: the text work of a document grows linearly with its size, also for pathological shapes ----------------------------
SHAPES = {
    "spaces": "Поле   " + " " * 57 + "значение.\n",
    "ids": "TEX-DS-001 TEX-INT-002 SYS-TEX-A INT-TEX-B. ",
    "brackets": "[[TEX-DS-001]] [ссылка](#a) **жирный** `код` [ ",
    "long_line": "слово ",
}
SIZES_KB = (8, 32, 128, 512)

_CHILD = """
import json, time, tracemalloc
from types import SimpleNamespace
from app.services import prepared_text as pt
{mutation}
unit, sizes = {unit!r}, {sizes!r}

def doc(n):
    text = (unit * (n // len(unit) + 1))[:n]
    return SimpleNamespace(id="TEX-DOC-001", revision=f"r{{n}}", sections=[SimpleNamespace(heading="Назначение", text=text)])

def once(d):
    pt.clear()
    p = pt.prepared(d)
    p.mentioning("TEX-DS-001")
    p.section_of(p.sections[0].sentences[-1]) if p.sections[0].sentences else None
    return p

out = []
for kb in sizes:
    d = doc(kb * 1024)
    once(d)
    best = float("inf")
    for _ in range(3):
        t = time.thread_time()
        once(d)
        best = min(best, time.thread_time() - t)
    pt.clear()
    tracemalloc.start()
    p = once(d)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    longest = max((len(s) for sec in p.sections for s in sec.sentences), default=0)
    out.append([kb, best, peak, longest])
print(json.dumps(out))
"""

QUADRATIC = """
_real = pt.quotable_sentences
def quotable_sentences(text):
    found = list(_real(text))
    return [s for s in found if all(len(text.split()) >= 0 for _ in range(8))]  # re-reads the text per sentence
pt.quotable_sentences = quotable_sentences
"""


def _series(
    unit: str, sizes: tuple[int, ...], mutation: str = "", deadline: float = 120.0
) -> list[list[float]]:
    code = _CHILD.format(mutation=mutation, unit=unit, sizes=sizes)
    done = subprocess.run(  # noqa: S603 — this interpreter, test code only
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=deadline,
        cwd=BACKEND,
        env={**os.environ, "PYTHONPATH": str(BACKEND)},
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return [list(map(float, row)) for row in json.loads(done.stdout.strip().splitlines()[-1])]


def _superlinear_steps(series: list[list[float]]) -> list[str]:
    """Each step of the series is 4x the text: a CPU or memory step above LINEAR_RATIO (≈ quadratic) is reported."""
    bad = []
    for (kb0, t0, m0, _), (kb1, t1, m1, _) in itertools.pairwise(series):
        if t1 / max(t0, 2e-3) > LINEAR_RATIO:
            bad.append(f"cpu {int(kb0)}→{int(kb1)} KB: {t0:.4f}→{t1:.4f} s")
        if m1 / max(m0, 1.0) > LINEAR_RATIO:
            bad.append(f"memory {int(kb0)}→{int(kb1)} KB: {m0:.0f}→{m1:.0f} B")
    return bad


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_t43_text_work_and_memory_grow_linearly_from_8_to_512_kb(shape: str) -> None:
    """T43: the prepared text of one document (normalisation, quotable sentences, an identifier lookup, a quote lookup)
    for 8/32/128/512 KB of runs of spaces, of identifiers, of markdown brackets and of one 512 KB line: every 4x step
    costs ≤ LINEAR_RATIO x CPU and traced memory, the peak stays ≤ 32 bytes per character, and no quotable sentence is
    longer than the quote window (PF-07)."""
    series = _series(SHAPES[shape], SIZES_KB)
    assert _superlinear_steps(series) == [], series
    for kb, _t, peak, longest in series:
        assert peak <= 32 * kb * 1024, (kb, peak)
        assert longest <= 600, (kb, longest)


def test_t43_mutation_control_a_quadratic_sentence_pass_is_caught() -> None:
    """Control: a sentence pass that rescans the text for every sentence (quadratic) — the same series check reports a
    super-linear step (sizes kept small so the control stays fast)."""
    series = _series(SHAPES["spaces"], (8, 32, 128), mutation=QUADRATIC)
    assert any(s.startswith("cpu") for s in _superlinear_steps(series)), series


# --- T47: a generation change while the projection is still being built ------------------------------------------------------
SNAPSHOT = KnowledgeSnapshot(version="v1", documents={})


class _PerGeneration:
    """A builder whose build of each generation waits for its own release (the order of completion is the test's)."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.release = {"g1": threading.Event(), "g2": threading.Event()}

    def __call__(self, snapshot: KnowledgeSnapshot, generation: str) -> EntityGraph:
        self.calls.append(generation)
        assert self.release[generation].wait(5)
        return build_entity_graph(snapshot, generation)


def _generation_change(
    service: EntityGraphService, builder: _PerGeneration, builds: list[str]
) -> tuple[list[str], list[str], str]:
    """Readers of g1 start a build; g2 is published while it runs; readers of g2 arrive; g2's build ends FIRST, then g1's.
    Returns (generations the g1 readers got, generations the g2 readers got, the generation a later g2 reader gets)."""

    async def main() -> tuple[list[str], list[str], str]:
        old = [asyncio.create_task(service.graph_for(SNAPSHOT, "g1")) for _ in range(4)]
        await asyncio.sleep(0.05)
        new = [asyncio.create_task(service.graph_for(SNAPSHOT, "g2")) for _ in range(4)]
        await asyncio.sleep(0.05)
        builder.release["g2"].set()
        await asyncio.wait(new, timeout=1.0)  # g2's own build ends first (a reader joined to g1 still waits)
        builder.release["g1"].set()
        got_new = await asyncio.gather(*new)
        got_old = await asyncio.gather(*old)
        builds.extend(builder.calls)
        later = await service.current_for(SNAPSHOT, "g2")
        return [g.generation for g in got_old], [g.generation for g in got_new], later.generation

    return asyncio.run(main())


def test_t47_a_generation_published_during_a_build_is_built_on_its_own_and_never_served_the_old_one() -> None:
    """T47: one build per generation (4 readers each), every reader gets the projection of the generation it asked for,
    and an older build that finishes LAST never becomes the answer to a reader of the newer generation."""
    builder = _PerGeneration()
    service = EntityGraphService(Any, builder=builder)  # type: ignore[arg-type]
    builds: list[str] = []
    old, new, later = _generation_change(service, builder, builds)
    assert sorted(builds) == ["g1", "g2"]
    assert old == ["g1"] * 4 and new == ["g2"] * 4 and later == "g2"


def test_t47_mutation_control_single_flight_keyed_without_the_generation_is_caught() -> None:
    """Control: the in-flight builds keyed by the snapshot only (generation dropped) — the g2 readers join g1's build."""

    class ByVersion(dict[Any, Any]):
        def get(self, key: Any, default: Any = None) -> Any:
            return super().get(key[1:], default)

        def __setitem__(self, key: Any, value: Any) -> None:
            super().__setitem__(key[1:], value)

        def pop(self, key: Any, *default: Any) -> Any:
            return super().pop(key[1:], *default)

    builder = _PerGeneration()
    service = EntityGraphService(Any, builder=builder)  # type: ignore[arg-type]
    service._building = ByVersion()
    _old, new, _later = _generation_change(service, builder, [])
    assert new != ["g2"] * 4
