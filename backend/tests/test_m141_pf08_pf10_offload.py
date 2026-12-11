"""M14.1 PF-08 / PF-10: reader-side derived data is built off the event loop, in its own bounded lane.

PF-08 (audit `evidence/perf/results/profiles_probe.jsonl`): the semantic profile of a hub was built in the event loop and
its relation pass made an edge view of EVERY relation of the hub (16k relations into SYS-CAT: +2.85 s of loop CPU on a
cold answer). Now a relation is looked at only when a document the profile read declares it, and the build runs in a
worker thread. PF-10: the document graph was built on the two authoring workers, so it could queue behind two long
author parses (head of line); it now has its own bounded lane (`offload.off_loop_read`) — no new persistent pool.

Synthetic base only (fixtures/knowledge); mock provider, no network, no writes."""

from __future__ import annotations

import asyncio
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.services import graph_ops, offload
from app.services import semantic_profiles as sp
from app.services.entity_graph import EntityGraph, EntityGraphService, EntityRelation, EvidenceRef
from app.services.graph import GraphService
from app.services.knowledge import KnowledgeSnapshot
from tests.conftest import FIXTURES_DIR
from tests.test_m14_0_baseline_controls import OWNER
from tests.test_m14_graph_tool import CAT, Harness
from tests.test_m14_semantic_profiles import _ask, _client

CAT_PROFILE = "derived:system:SYS-CAT"


@pytest.fixture(scope="module")
def harness(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Harness]:
    root = tmp_path_factory.mktemp("m141-pf08") / "knowledge"
    shutil.copytree(FIXTURES_DIR, root)
    h = Harness(root, tmp_path_factory.mktemp("idx") / "s.sqlite3", {}, m14=True)
    yield h
    h.close()


@pytest.fixture(scope="module")
def world(harness: Harness) -> tuple[KnowledgeSnapshot, EntityGraph]:
    snapshot = asyncio.run(harness.knowledge.snapshot(OWNER))
    generation = harness.knowledge.generation_label(snapshot)
    egraph = asyncio.run(EntityGraphService(harness.knowledge).graph_for(snapshot, generation))
    return snapshot, egraph


def _with_hub(egraph: EntityGraph, extra: int) -> EntityGraph:
    """The reader's projection plus `extra` flows into SYS-CAT declared in documents of another world (not in this
    reader's snapshot, 48 per document like the audit's corpus): they must cost a scan, never an edge view each."""
    added = [
        EntityRelation(
            id=f"rel:ent:integration:INT-PF08-{i:05d}:writes_to:{CAT}",
            subject_id=f"ent:integration:INT-PF08-{i:05d}",
            predicate="writes_to",
            object_id=CAT,
            status="verified",
            evidence=(
                EvidenceRef(
                    document_id=f"SYN-PF08-{i // 48:05d}",
                    revision="r1",
                    status="approved",
                    field="entity_relations[0]",
                    path=f"SYN-PF08-{i // 48:05d}.md",
                ),
            ),
        )
        for i in range(extra)
    ]
    return EntityGraph(
        egraph.generation,
        egraph.entities,
        [*egraph.relations, *added],
        egraph.diagnostics,
        egraph.documents,
    )


def _edge_views(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls = [0]
    real = graph_ops.entity_edge

    def counting(*args: Any, **kwargs: Any) -> Any:
        calls[0] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(graph_ops, "entity_edge", counting)
    return calls


def test_pf08_a_hub_profile_looks_only_at_relations_its_read_documents_declare(
    world: tuple[KnowledgeSnapshot, EntityGraph], monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot, egraph = world
    calls = _edge_views(monkeypatch)
    subject = sp.ProfileStore().subject(CAT_PROFILE, egraph)  # M14.1 SM-05: subjects come from the projection
    assert subject is not None
    plain = sp.build_profile(subject, snapshot, egraph)
    plain_views = calls[0]
    calls[0] = 0
    hub = sp.build_profile(subject, snapshot, _with_hub(egraph, 4000))
    assert plain is not None and hub is not None
    assert calls[0] == plain_views, (plain_views, calls[0])  # was plain_views + 4000
    # relations of documents the reader cannot see leave no trace in the profile (two worlds)
    assert hub.model_dump() == plain.model_dump()


def _on_loop_recorder(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Records, for every profile build, whether it ran in a thread with a running event loop."""
    seen: list[bool] = []
    real = sp.build_profile

    def recording(*args: Any, **kwargs: Any) -> Any:
        try:
            asyncio.get_running_loop()
            seen.append(True)
        except RuntimeError:
            seen.append(False)
        return real(*args, **kwargs)

    monkeypatch.setattr(sp, "build_profile", recording)
    return seen


def test_pf08_the_profile_api_builds_off_the_event_loop(
    client_factory: Callable[..., TestClient], full_workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _on_loop_recorder(monkeypatch)
    client = _client(client_factory, full_workspace, m14_semantic_profiles_enabled=True)
    assert (
        client.get(f"/api/semantic-profiles/{CAT_PROFILE}", headers={"X-SKH-Client": "test"}).status_code
        == 200
    )
    assert client.get("/api/semantic-profiles", headers={"X-SKH-Client": "test"}).status_code == 200
    assert seen and not any(seen), seen


def test_pf08_the_answer_builds_its_profiles_off_the_event_loop(
    client_factory: Callable[..., TestClient], full_workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _on_loop_recorder(monkeypatch)
    client = _client(client_factory, full_workspace, m14_semantic_profiles_enabled=True)
    body = _ask(client, "Кто читает данные из ARIS?")
    assert body["workflow"]["profiles"], "the question names ARIS: the answer carries its profile"
    assert seen and not any(seen), seen


def _neighbour_while_a_hub_profile_builds(
    world: tuple[KnowledgeSnapshot, EntityGraph],
) -> tuple[float, float, int, float]:
    """A neighbour coroutine ticks every 5 ms while the profile of a 64 000-edge hub is fetched. Returns (loop-thread
    CPU seconds, the longest extra delay of a tick, the number of ticks, the wall seconds of the fetch)."""
    snapshot, egraph = world
    hub = _with_hub(egraph, 64_000)
    store = sp.ProfileStore()
    subject = store.subject(CAT_PROFILE, egraph)
    assert subject is not None

    async def scenario() -> tuple[float, float, int, float]:
        started, wall = time.thread_time(), time.perf_counter()
        gaps: list[float] = []
        done = asyncio.Event()

        async def neighbour() -> None:
            while not done.is_set():
                tick = time.perf_counter()
                await asyncio.sleep(0.005)
                gaps.append(time.perf_counter() - tick - 0.005)

        ticking = asyncio.create_task(neighbour())
        await asyncio.sleep(0)  # the neighbour is ticking before the fetch starts
        profile = await store.fetch(subject, snapshot, hub)
        took = time.perf_counter() - wall
        done.set()
        await ticking
        assert profile is not None
        return time.thread_time() - started, max(gaps, default=0.0), len(gaps), took

    return asyncio.run(scenario())


# the neighbour's tick may wait for the GIL (5 ms switch interval) and the scheduler: far below a build on the loop
NEIGHBOUR_GAP = 0.25


def test_pf08_a_neighbour_keeps_the_loop_while_a_64k_hub_profile_builds(
    world: tuple[KnowledgeSnapshot, EntityGraph],
) -> None:
    """The neighbour test of the card: the loop thread spends next to no CPU on a hub profile, whatever its degree, and
    a neighbour coroutine keeps ticking through the whole build (several ticks, none delayed by the build)."""
    loop_cpu, gap, ticks, took = _neighbour_while_a_hub_profile_builds(world)
    assert loop_cpu <= 0.05, loop_cpu
    # relative to the fetch as well: on a fast quiet machine a whole build on the loop can take under 0.05 s of CPU,
    # but it is then ≈ the fetch's wall time, while off the loop the loop thread spends ~1 % of it (M14.1 F-141-11)
    assert loop_cpu <= took / 4, (loop_cpu, took)
    assert ticks >= 2, (
        ticks,
        took,
    )  # the build lasted long enough for the neighbour to tick: the check is not vacuous
    assert gap <= NEIGHBOUR_GAP, (gap, took)


def test_pf08_mutation_control_a_profile_built_on_the_loop_stalls_the_neighbour(
    world: tuple[KnowledgeSnapshot, EntityGraph], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control (M14.1 independent pass): the read lane replaced by an inline call on the loop — the loop thread does
    the build and the neighbour cannot tick during it (one tick, spanning the whole build). Measured: off the loop 5
    ticks, longest extra delay 0.04 s; inline 1 tick, loop CPU 0.11 s. On a quiet machine (M14.1 F-141-11): off the
    loop 3 ticks, loop CPU 0.0003 s of a 0.038 s fetch; inline 1 tick, loop CPU 0.042 s of a 0.042 s fetch — under the
    absolute 0.05 s, so the relative bound is the one that holds at every machine speed."""

    async def inline(fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        return fn(*args, **kwargs)

    monkeypatch.setattr(sp, "off_loop_read", inline)
    loop_cpu, gap, ticks, took = _neighbour_while_a_hub_profile_builds(world)
    assert ticks < 2 or gap > NEIGHBOUR_GAP, (loop_cpu, gap, ticks, took)  # the neighbour assertions catch it
    assert loop_cpu > took / 4, (loop_cpu, took)  # and so does the loop-CPU bound


# --- PF-10: the document graph has its own lane --------------------------------------------------------------------
def test_pf10_the_document_graph_never_queues_behind_authoring_parses(harness: Harness) -> None:
    snapshot = asyncio.run(harness.knowledge.snapshot(OWNER))
    generation = harness.knowledge.generation_label(snapshot)
    graphs = GraphService(harness.knowledge, harness.registry.graph_entries)
    release = threading.Event()

    async def scenario() -> float:
        # both authoring workers busy with long parses (the audit's head-of-line case)
        parses = [
            asyncio.ensure_future(offload.off_loop(release.wait, 30))
            for _ in range(offload.AUTHORING_WORKERS)
        ]
        await asyncio.sleep(0.05)
        started = time.perf_counter()
        try:
            graph = await asyncio.wait_for(graphs.graph_for(snapshot, generation), timeout=10)
            assert graph.nodes
            return time.perf_counter() - started
        finally:
            release.set()
            await asyncio.gather(*parses)

    waited = asyncio.run(scenario())
    assert waited < 5, waited


def test_pf10_the_read_lane_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """At most READ_WORKERS reader-side builds run at once; the others wait in their own thread, not in the loop."""
    running = [0]
    peak = [0]
    lock = threading.Lock()

    def work() -> None:
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        with lock:
            running[0] -= 1

    async def scenario() -> None:
        await asyncio.gather(*(offload.off_loop_read(work) for _ in range(6)))

    asyncio.run(scenario())
    assert peak[0] == offload.READ_WORKERS
