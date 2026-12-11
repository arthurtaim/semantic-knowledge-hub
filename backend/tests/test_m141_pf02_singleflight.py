"""M14.1 PF-02 — the entity projection is built once per key, whoever waits for it and whoever gives up.

Before M14.1 every cold request started its own build (`asyncio.to_thread`) and a cancelled waiter lost the result:
N concurrent cold requests ran N builds, and a request cancelled at its deadline left the cache empty — the next one
built again (livelock). The document graph already had the single-flight pattern (T47).
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any, cast

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.services.entity_graph import EntityGraph, EntityGraphService, build_entity_graph

SNAPSHOT = KnowledgeSnapshot(version="v1", documents={})


class SlowBuilder:
    def __init__(self) -> None:
        self.calls = 0
        self.release = threading.Event()

    def __call__(self, snapshot: KnowledgeSnapshot, generation: str) -> EntityGraph:
        self.calls += 1
        assert self.release.wait(5), "the test never released the build"
        return build_entity_graph(snapshot, generation)


def _service(builder: SlowBuilder) -> EntityGraphService:
    return EntityGraphService(cast(Any, None), builder=builder)


def test_concurrent_cold_requests_build_the_projection_once() -> None:
    builder = SlowBuilder()
    service = _service(builder)

    async def main() -> list[EntityGraph]:
        waiting = [asyncio.create_task(service.graph_for(SNAPSHOT, "g1")) for _ in range(8)]
        await asyncio.sleep(0.05)
        builder.release.set()
        return await asyncio.gather(*waiting)

    graphs = asyncio.run(main())
    assert builder.calls == 1 and all(g is graphs[0] for g in graphs)


def test_a_cancelled_waiter_neither_cancels_the_build_nor_loses_its_result() -> None:
    builder = SlowBuilder()
    service = _service(builder)

    async def main() -> EntityGraph:
        first = asyncio.create_task(service.graph_for(SNAPSHOT, "g1"))
        await asyncio.sleep(0.05)
        first.cancel()  # its deadline passed
        builder.release.set()
        await asyncio.sleep(0.2)  # the build finishes on its own
        return await service.graph_for(SNAPSHOT, "g1")

    graph = asyncio.run(main())
    assert builder.calls == 1 and graph.generation == "g1"


def test_a_new_key_builds_again() -> None:
    builder = SlowBuilder()
    builder.release.set()
    service = _service(builder)

    async def main() -> None:
        await service.graph_for(SNAPSHOT, "g1")
        await service.graph_for(SNAPSHOT, "g2")

    asyncio.run(main())
    assert builder.calls == 2
