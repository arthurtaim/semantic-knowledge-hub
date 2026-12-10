"""M14.1 F-141-10 (load check S5, PF-02 neighbour criterion): the contradiction scan of the entity graph build (DEF-16,
ER-05) read every name against every approved document and every verified pair against every sentence — O(text ×
names). On a cold 16k-integration hub it was ~10 of the ~12 s of the build, and the neighbour's document read waited
~11 s behind it. Doubling documents and names must at most ~double the build; a denial among thousands of names is
still found exactly as in a small world. Synthetic documents only."""

from __future__ import annotations

import gc
import time

from app.domain.models import DocumentRecord
from app.services.entity_graph import EntityGraph, build_entity_graph
from tests.test_entity_graph import record, snapshot
from tests.test_entity_graph_contradiction import (
    DECLARED_BODY,
    DECLARED_EXTRA,
    DENIAL_BODY,
    ENDS,
    REGISTRY_EXTRA,
)

PER_DOCUMENT = 48  # integrations per document: 96 relations, inside the per-document limits
FILLER = "Раздел описывает порядок сопровождения и типовые проверки качества данных. " * 30


def _load_documents(count: int) -> list[DocumentRecord]:
    """`count` approved documents; each declares 48 integrations between a shared hub and a shared catalog and has a
    body of ~2 KB whose last sentence names one of its integrations next to both systems (no denial)."""
    docs = []
    for d in range(count):
        entities = [
            "  - key: SYS-SC-HUB\n    kind: system\n    name: Хаб шкалы\n",
            "  - key: SYS-SC-CAT\n    kind: system\n    name: Каталог шкалы\n",
        ]
        relations = []
        for i in range(PER_DOCUMENT):
            key = f"INT-SC-{d:05d}-{i:02d}"
            entities.append(f"  - key: {key}\n    kind: integration\n    name: Перенос {d:05d}-{i:02d}\n")
            relations.append(f"  - subject: {key}\n    predicate: reads_from\n    object: SYS-SC-HUB\n")
            relations.append(f"  - subject: {key}\n    predicate: writes_to\n    object: SYS-SC-CAT\n")
        extra = "entities:\n" + "".join(entities) + "entity_relations:\n" + "".join(relations)
        body = f"# Потоки {d:05d}\n\n{FILLER}\n\nПоток INT-SC-{d:05d}-00 читает данные из SYS-SC-HUB и пишет в SYS-SC-CAT.\n"
        docs.append(record(f"DEMO-SC-{d:05d}", extra, body))
    return docs


def _contradictions(graph: EntityGraph) -> list[tuple[str, str | None, tuple[str, ...]]]:
    return [
        (d.label or "", d.document_id, d.sources)
        for d in graph.diagnostics
        if d.code == "entity_relation_contradicted"
    ]


def test_f14110_the_build_grows_linearly_when_documents_and_names_grow_together() -> None:
    small_world, large_world = snapshot(*_load_documents(48)), snapshot(*_load_documents(96))

    def once(world: object) -> float:
        started = time.process_time()
        build_entity_graph(world, "g1")  # type: ignore[arg-type]
        return time.process_time() - started

    # The method and the bound of PF-06 (M14.1 F-141-01, R-71): the build's own CPU time, interleaved best-of-3; noise
    # only inflates a ratio, so the least ratio of up to three attempts is the estimate. O(text × names) gives ≈ 2.6
    # here and tends to 4 at larger sizes.
    ratios: list[float] = []
    for _attempt in range(3):
        small = large = float("inf")
        gc.collect()
        gc.disable()
        try:
            for _ in range(3):
                small = min(small, once(small_world))
                large = min(large, once(large_world))
        finally:
            gc.enable()
        ratios.append(large / small)
        if ratios[-1] <= 2.2:
            break
    assert min(ratios) <= 2.2, ratios


def test_f14110_a_denial_among_thousands_of_names_is_found_as_in_a_small_world() -> None:
    trio = [
        record("DEMO-FREQ-REG", REGISTRY_EXTRA, "# Реестр\n\nСинтетический реестр.\n"),
        record("DEMO-FREQ-DAILY", DECLARED_EXTRA, DECLARED_BODY),
        record("DEMO-FREQ-WEEKLY", "", DENIAL_BODY),
    ]
    alone = _contradictions(build_entity_graph(snapshot(*trio), "g1"))
    loaded = _contradictions(build_entity_graph(snapshot(*_load_documents(40), *trio), "g1"))
    assert alone == [
        (f"rel:{ENDS[0]}>applies_to>{ENDS[1]}", "DEMO-FREQ-WEEKLY", ("DEMO-FREQ-DAILY", "DEMO-FREQ-WEEKLY"))
    ]
    assert loaded == alone


def test_f14110_a_denial_of_a_load_relation_is_found_and_the_others_are_not_flagged() -> None:
    """One approved document denies one of the 1 920 load relations by its names; only that relation is flagged."""
    denial = record(
        "DEMO-SC-DENY",
        "",
        "# Исправление\n\nПеренос 00007-03 не читает данные из Хаб шкалы: поток выведен.\n",
    )
    found = _contradictions(build_entity_graph(snapshot(*_load_documents(40), denial), "g1"))
    assert found == [
        (
            "rel:ent:integration:INT-SC-00007-03>reads_from>ent:system:SYS-SC-HUB",
            "DEMO-SC-DENY",
            ("DEMO-SC-00007", "DEMO-SC-DENY"),
        )
    ]


def test_f14110_a_denial_in_a_text_whose_case_fold_changes_length_is_still_found() -> None:
    """«ß» → «ss» moves the offsets: the scan reads the whole paragraph instead of the spans near the names."""
    trio = [
        record("DEMO-FREQ-REG", REGISTRY_EXTRA, "# Реестр\n\nСинтетический реестр.\n"),
        record("DEMO-FREQ-DAILY", DECLARED_EXTRA, DECLARED_BODY),
        record(
            "DEMO-FREQ-WEEKLY",
            "",
            DENIAL_BODY.replace("# Недельное обновление", "# Straße — недельное обновление"),
        ),
    ]
    found = _contradictions(build_entity_graph(snapshot(*_load_documents(8), *trio), "g1"))
    assert found == [
        (f"rel:{ENDS[0]}>applies_to>{ENDS[1]}", "DEMO-FREQ-WEEKLY", ("DEMO-FREQ-DAILY", "DEMO-FREQ-WEEKLY"))
    ]
