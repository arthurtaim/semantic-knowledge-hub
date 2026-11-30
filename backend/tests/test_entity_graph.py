"""M9 entity graph projection (docs/ENTITY_GRAPH.md): a pure, deterministic function of the reader's snapshot.
Scenario ids EG-xx follow the M9 acceptance matrix. Synthetic documents only."""

from __future__ import annotations

from typing import Any

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.adapters.knowledge.records import assemble_snapshot, build_record
from app.domain.models import DocumentRecord
from app.services.entity_graph import EntityGraph, build_entity_graph

SYSTEMS = """entities:
  - key: SYS-ARIS-DEMO
    kind: system
    name: ARIS-DEMO
    aliases: [ARIS, Арис]
  - key: INT-ARIS-DEMO
    kind: integration
    name: Выгрузка ARIS
"""
DATASETS = """entities:
  - key: DATASET-ARIS-DEMO
    kind: dataset
    name: Датасет процессов ARIS
    aliases: [ARIS dataset]
  - key: ATTR-MODEL-CODE
    kind: attribute
    name: model_code
  - key: RULE-DAILY-DEMO
    kind: constraint
    name: Ежедневное обновление
"""
FLOW_BODY = (
    "# Поток ARIS\n\nSystem ARIS-DEMO exports the field `model_code` into the integration INT-ARIS-DEMO. "
    "INT-ARIS-DEMO writes `model_code` into dataset DATASET-ARIS-DEMO.\n"
)
DATASET_BODY = (
    "# Датасет ARIS\n\nDATASET-ARIS-DEMO has the attribute model_code.\n\n"
    "## Правила\n\nRULE-DAILY-DEMO applies to DATASET-ARIS-DEMO: refresh once every 24 hours.\n"
)


def record(
    doc_id: str, extra: str, body: str, *, status: str = "approved", revision: str | None = None
) -> DocumentRecord:
    text = (
        f"---\nid: {doc_id}\ntitle: Документ {doc_id}\ntype: integration\nstatus: {status}\nowner: demo-team\n"
        f"tags: [demo]\nreviewed_at: 2026-11-01\n{extra}---\n\n{body}"
    )
    issues: list[Any] = []
    rec = build_record(
        text.encode(),
        path=f"{doc_id}.md",
        source="local",
        source_uri_for="local://{id}",
        revision=revision or f"rev-{doc_id}",
        updated_at=None,
        is_demo=True,
        issues=issues,
    )
    assert rec is not None, issues
    return rec


def snapshot(*records: DocumentRecord) -> KnowledgeSnapshot:
    return assemble_snapshot(list(records), "v-" + "-".join(r.id for r in records), [])


FLOW_EXTRA = (
    SYSTEMS
    + "entity_relations:\n"
    + "  - subject: ARIS\n    predicate: exposes\n    object: INT-ARIS-DEMO\n"
    + '    quote: "System ARIS-DEMO exports the field model_code into the integration INT-ARIS-DEMO"\n'
    + "  - subject: INT-ARIS-DEMO\n    predicate: writes_to\n    object: DATASET-ARIS-DEMO\n"
    + '    quote: "INT-ARIS-DEMO writes model_code into dataset DATASET-ARIS-DEMO"\n'
)
FLOW = record("DEMO-FLOW-1", FLOW_EXTRA, FLOW_BODY)
DATASET = record(
    "DEMO-DATA-1",
    DATASETS
    + "entity_relations:\n"
    + "  - subject: DATASET-ARIS-DEMO\n    predicate: has_attribute\n    object: ATTR-MODEL-CODE\n"
    + '    quote: "DATASET-ARIS-DEMO has the attribute model_code"\n'
    + "  - subject: RULE-DAILY-DEMO\n    predicate: applies_to\n    object: ARIS dataset\n",
    DATASET_BODY,
)


def triples(graph: EntityGraph) -> set[tuple[str, str, str, str]]:
    return {(r.subject_id, r.predicate, r.object_id, r.status) for r in graph.relations}


def test_eg01_declared_entities_and_relations_become_typed_verified_edges_with_evidence() -> None:
    graph = build_entity_graph(snapshot(FLOW, DATASET), "g1")
    assert set(graph.entities) == {
        "ent:system:SYS-ARIS-DEMO",
        "ent:integration:INT-ARIS-DEMO",
        "ent:dataset:DATASET-ARIS-DEMO",
        "ent:attribute:ATTR-MODEL-CODE",
        "ent:constraint:RULE-DAILY-DEMO",
    }
    assert triples(graph) == {
        ("ent:system:SYS-ARIS-DEMO", "exposes", "ent:integration:INT-ARIS-DEMO", "verified"),
        ("ent:integration:INT-ARIS-DEMO", "writes_to", "ent:dataset:DATASET-ARIS-DEMO", "verified"),
        ("ent:dataset:DATASET-ARIS-DEMO", "has_attribute", "ent:attribute:ATTR-MODEL-CODE", "verified"),
        ("ent:constraint:RULE-DAILY-DEMO", "applies_to", "ent:dataset:DATASET-ARIS-DEMO", "verified"),
    }
    writes = graph.relation("ent:integration:INT-ARIS-DEMO", "writes_to", "ent:dataset:DATASET-ARIS-DEMO")
    assert writes is not None
    (evidence,) = writes.evidence
    assert (evidence.document_id, evidence.revision, evidence.field) == (
        "DEMO-FLOW-1",
        "rev-DEMO-FLOW-1",
        "entity_relations[1]",
    )
    assert evidence.start_offset is not None and evidence.end_offset is not None
    assert FLOW.body[evidence.start_offset : evidence.end_offset] == evidence.excerpt
    assert (
        evidence.excerpt.startswith("INT-ARIS-DEMO writes `model_code`") and evidence.section == "Поток ARIS"
    )
    assert evidence.snippet_hash and len(evidence.snippet_hash) == 64
    rule = graph.relation("ent:constraint:RULE-DAILY-DEMO", "applies_to", "ent:dataset:DATASET-ARIS-DEMO")
    assert (
        rule is not None and rule.evidence[0].excerpt is None
    )  # declared without a quote: field-level evidence
    dataset = graph.entities["ent:dataset:DATASET-ARIS-DEMO"]
    assert dataset.status == "verified" and dataset.aliases == ("ARIS dataset",)
    assert [p.document_id for p in dataset.provenance] == ["DEMO-DATA-1"]
    assert graph.ontology_version == "skh-entities/1" and graph.generation == "g1"


def test_eg02_two_builds_of_one_snapshot_are_identical() -> None:
    snap = snapshot(FLOW, DATASET)
    assert build_entity_graph(snap, "g1") == build_entity_graph(snap, "g1")
    reordered = assemble_snapshot([DATASET, FLOW], snap.version, [])
    assert build_entity_graph(reordered, "g1").fingerprint() == build_entity_graph(snap, "g1").fingerprint()


def test_eg03_modify_deprecate_and_delete_retire_evidence_and_edges() -> None:
    changed = record("DEMO-FLOW-1", SYSTEMS, FLOW_BODY, revision="rev-2")  # both relations removed
    graph = build_entity_graph(snapshot(changed, DATASET), "g2")
    assert not any(r.subject_id == "ent:integration:INT-ARIS-DEMO" for r in graph.relations)
    deprecated = record("DEMO-DATA-1", DATASETS, DATASET_BODY, status="deprecated")
    graph = build_entity_graph(snapshot(FLOW, deprecated), "g3")
    assert graph.entities["ent:dataset:DATASET-ARIS-DEMO"].status == "deprecated"
    writes = graph.relation("ent:integration:INT-ARIS-DEMO", "writes_to", "ent:dataset:DATASET-ARIS-DEMO")
    assert writes is not None and writes.status == "deprecated"  # its endpoint is retired: never verified
    gone = build_entity_graph(snapshot(FLOW), "g4")  # DEMO-DATA-1 deleted
    assert "ent:dataset:DATASET-ARIS-DEMO" not in gone.entities
    assert not any("DATASET-ARIS-DEMO" in r.object_id for r in gone.relations)
    assert {d.code for d in gone.diagnostics} >= {"unresolved_reference"}


def test_eg03_an_edge_with_two_sources_survives_losing_one() -> None:
    second = record(
        "DEMO-FLOW-2",
        "entity_relations:\n  - subject: INT-ARIS-DEMO\n    predicate: writes_to\n    object: DATASET-ARIS-DEMO\n"
        '    quote: "INT-ARIS-DEMO also writes into DATASET-ARIS-DEMO"\n',
        "# Второй источник\n\nINT-ARIS-DEMO also writes into DATASET-ARIS-DEMO every night.\n",
    )
    both = build_entity_graph(snapshot(FLOW, DATASET, second), "g1")
    edge = both.relation("ent:integration:INT-ARIS-DEMO", "writes_to", "ent:dataset:DATASET-ARIS-DEMO")
    assert edge is not None and [e.document_id for e in edge.evidence] == ["DEMO-FLOW-1", "DEMO-FLOW-2"]
    flow_without = record("DEMO-FLOW-1", SYSTEMS, FLOW_BODY, revision="rev-3")
    one = build_entity_graph(snapshot(flow_without, DATASET, second), "g2")
    edge = one.relation("ent:integration:INT-ARIS-DEMO", "writes_to", "ent:dataset:DATASET-ARIS-DEMO")
    assert (
        edge is not None
        and edge.status == "verified"
        and [e.document_id for e in edge.evidence] == ["DEMO-FLOW-2"]
    )


def test_eg04_same_name_in_two_systems_never_merges_and_an_alias_is_ambiguous() -> None:
    stages = record(
        "DEMO-STAGE-1",
        "entities:\n"
        "  - key: STAGE-ARIS\n    kind: dataset\n    name: STAGE\n    scope: SYS-ARIS-DEMO\n"
        "  - key: STAGE-CATIA\n    kind: dataset\n    name: STAGE\n    scope: SYS-CATIA-DEMO\n",
        "# Две промежуточные зоны\n\nИмя STAGE используется двумя демо-системами.\n",
    )
    user = record(
        "DEMO-STAGE-2",
        "entity_relations:\n"
        "  - subject: INT-ARIS-DEMO\n    predicate: writes_to\n    object: STAGE\n"
        "  - subject: INT-ARIS-DEMO\n    predicate: reads_from\n    object: STAGE-ARIS\n",
        "# Пользователь зоны\n\nИнтеграция пишет в STAGE и читает из STAGE-ARIS.\n",
    )
    graph = build_entity_graph(snapshot(FLOW, stages, user), "g1")
    assert {"ent:dataset:STAGE-ARIS", "ent:dataset:STAGE-CATIA"} <= set(graph.entities)
    assert ("ent:integration:INT-ARIS-DEMO", "reads_from", "ent:dataset:STAGE-ARIS", "verified") in triples(
        graph
    )
    assert not any(r.predicate == "writes_to" and "STAGE" in r.object_id for r in graph.relations)
    ambiguous = [d for d in graph.diagnostics if d.code == "ambiguous_reference"]
    assert (
        ambiguous
        and ambiguous[0].document_id == "DEMO-STAGE-2"
        and set(ambiguous[0].candidates)
        == {
            "ent:dataset:STAGE-ARIS",
            "ent:dataset:STAGE-CATIA",
        }
    )


def test_eg05_a_missing_endpoint_or_a_cross_document_kind_violation_projects_nothing() -> None:
    bad = record(
        "DEMO-BAD-1",
        "entity_relations:\n"
        "  - subject: INT-ARIS-DEMO\n    predicate: writes_to\n    object: DATASET-NOWHERE\n"
        "  - subject: DATASET-ARIS-DEMO\n    predicate: writes_to\n    object: INT-ARIS-DEMO\n",
        "# Ошибочные связи\n\nСвязи с несуществующими и неподходящими сущностями.\n",
    )
    graph = build_entity_graph(snapshot(FLOW, DATASET, bad), "g1")
    assert not any(e.key == "DATASET-NOWHERE" for e in graph.entities.values())  # never created implicitly
    assert not any(any(ev.document_id == "DEMO-BAD-1" for ev in r.evidence) for r in graph.relations)
    assert {(d.code, d.field) for d in graph.diagnostics if d.document_id == "DEMO-BAD-1"} == {
        ("unresolved_reference", "entity_relations[0]"),
        ("domain_range_violation", "entity_relations[1]"),
    }


def test_eg10_alternate_aliases_resolve_to_one_stable_id() -> None:
    aliases = record(
        "DEMO-ALIAS-1",
        "entity_relations:\n  - subject: Арис\n    predicate: exposes\n    object: выгрузка aris\n",
        "# Псевдонимы\n\nАрис предоставляет выгрузку.\n",
    )
    graph = build_entity_graph(snapshot(FLOW, DATASET, aliases), "g1")
    exposes = graph.relation("ent:system:SYS-ARIS-DEMO", "exposes", "ent:integration:INT-ARIS-DEMO")
    assert exposes is not None and [e.document_id for e in exposes.evidence] == [
        "DEMO-ALIAS-1",
        "DEMO-FLOW-1",
    ]
    assert graph.resolve("арис") == ("resolved", ["ent:system:SYS-ARIS-DEMO"])
    assert graph.resolve("sys-aris-demo") == ("resolved", ["ent:system:SYS-ARIS-DEMO"])
    assert graph.resolve("nothing") == ("unknown", [])


def test_a_draft_source_is_declared_not_verified() -> None:
    draft = record("DEMO-FLOW-1", FLOW_EXTRA, FLOW_BODY, status="draft")
    graph = build_entity_graph(snapshot(draft, DATASET), "g1")
    writes = graph.relation("ent:integration:INT-ARIS-DEMO", "writes_to", "ent:dataset:DATASET-ARIS-DEMO")
    assert writes is not None and writes.status == "declared"
    assert graph.entities["ent:integration:INT-ARIS-DEMO"].status == "declared"


# DEF-01 (independent audit M8–M10): an unapproved KEY must not re-point a reference an approved alias resolves.
HJ_APPROVED = (
    "entities:\n"
    "  - key: SYS-HJ-CORE\n    kind: system\n    name: Ядро HJ\n    aliases: [HJCORE]\n"
    "  - key: INT-HJ-FLOW\n    kind: integration\n    name: Поток HJ\n"
    "entity_relations:\n"
    "  - subject: HJCORE\n    predicate: exposes\n    object: INT-HJ-FLOW\n"
    '    quote: "Ядро HJ предоставляет поток HJ"\n'
)
HJ_BODY = "# HJ\n\nЯдро HJ предоставляет поток HJ для витрины.\n"
HJ_DRAFT_KEY = "entities:\n  - key: HJCORE\n    kind: system\n    name: Черновая система\n"
HJ_EDGE = ("ent:system:SYS-HJ-CORE", "exposes", "ent:integration:INT-HJ-FLOW")


def test_def01_an_unapproved_key_never_rewires_an_approved_alias_reference() -> None:
    approved = record("DEMO-HJ-A", HJ_APPROVED, HJ_BODY)
    for status in ("draft", "in_review", "deprecated"):
        other = record(
            "DEMO-HJ-Z", HJ_DRAFT_KEY, "# Z\n\nЧерновик синтетического документа о системе.\n", status=status
        )
        graph = build_entity_graph(snapshot(approved, other), "g1")
        edge = graph.relation(*HJ_EDGE)
        assert edge is not None and edge.status == "verified", status
        assert graph.relation("ent:system:HJCORE", "exposes", "ent:integration:INT-HJ-FLOW") is None, status
        collision = [d for d in graph.diagnostics if d.code == "entity_key_alias_conflict"]
        assert len(collision) == 1 and collision[0].document_id == "DEMO-HJ-Z", status
        assert set(collision[0].candidates) == {"ent:system:HJCORE", "ent:system:SYS-HJ-CORE"}


def test_def01_an_exact_key_of_the_same_status_still_wins_and_the_collision_is_reported() -> None:
    approved = record("DEMO-HJ-A", HJ_APPROVED, HJ_BODY)
    other = record(
        "DEMO-HJ-Y",
        "entities:\n  - key: HJCORE\n    kind: system\n    name: Другая система\n",
        "# Y\n\nДругая система.\n",
    )
    graph = build_entity_graph(snapshot(approved, other), "g1")
    assert graph.relation("ent:system:HJCORE", "exposes", "ent:integration:INT-HJ-FLOW") is not None
    collision = [d for d in graph.diagnostics if d.code == "entity_key_alias_conflict"]
    assert len(collision) == 1 and collision[0].document_id == "DEMO-HJ-Y"
