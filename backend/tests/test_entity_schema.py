"""M9 ontology and declarations (docs/ENTITY_GRAPH.md): `entities:` / `entity_relations:` in a document's frontmatter are
validated like `relations:` — a malformed block is a document error, never a silently partial graph."""

from __future__ import annotations

from app.adapters.knowledge.records import build_record
from app.domain.entities import (
    ONTOLOGY_VERSION,
    EntityKind,
    EntityPredicate,
    entity_id,
    locate_quote,
    predicate_allows,
)
from app.domain.schema import parse_document

BODY = (
    "# Синтетическая интеграция ARIS\n\n"
    "System ARIS-DEMO exports the field `model_code` into the integration INT-ARIS-DEMO. "
    "INT-ARIS-DEMO writes `model_code` into dataset DATASET-ARIS-DEMO.\n\n"
    "## Правила\n\nRULE-DAILY-DEMO applies to DATASET-ARIS-DEMO: refresh once every 24 hours.\n"
)
ENTITIES = """entities:
  - key: SYS-ARIS-DEMO
    kind: system
    name: ARIS-DEMO
    aliases: [ARIS]
  - key: INT-ARIS-DEMO
    kind: integration
    name: Выгрузка ARIS в каталог
  - key: DATASET-ARIS-DEMO
    kind: dataset
    name: Датасет процессов ARIS
"""


def doc(extra: str, body: str = BODY) -> str:
    return (
        "---\nid: DEMO-ENT-001\ntitle: Синтетическая интеграция\ntype: integration\nstatus: approved\n"
        f"owner: demo-team\ntags: [demo]\nreviewed_at: 2026-11-01\n{extra}---\n\n{body}"
    )


def codes(text: str) -> set[str]:
    return {issue.code for issue in parse_document(text).errors}


def test_ontology_vocabulary_and_domain_range() -> None:
    assert ONTOLOGY_VERSION == "skh-entities/1"
    assert {k.value for k in EntityKind} == {
        "system",
        "integration",
        "dataset",
        "business_entity",
        "attribute",
        "constraint",
    }
    assert predicate_allows(EntityPredicate.writes_to, EntityKind.integration, EntityKind.dataset)
    assert not predicate_allows(EntityPredicate.writes_to, EntityKind.dataset, EntityKind.integration)
    assert predicate_allows(EntityPredicate.applies_to, EntityKind.constraint, EntityKind.attribute)
    assert entity_id(EntityKind.dataset, "DATASET-ARIS-DEMO") == "ent:dataset:DATASET-ARIS-DEMO"


def test_a_valid_block_is_parsed_and_carried_on_the_record() -> None:
    text = doc(
        ENTITIES
        + "entity_relations:\n"
        + "  - subject: INT-ARIS-DEMO\n    predicate: writes_to\n    object: DATASET-ARIS-DEMO\n"
        + '    quote: "INT-ARIS-DEMO writes `model_code` into dataset DATASET-ARIS-DEMO"\n'
        + "  - subject: ARIS\n    predicate: exposes\n    object: INT-ARIS-DEMO\n"
    )
    parsed = parse_document(text)
    assert parsed.errors == [], parsed.errors
    record = build_record(
        text.encode(),
        path="DEMO-ENT-001.md",
        source="local",
        source_uri_for="local://{id}",
        revision="r1",
        updated_at=None,
        is_demo=True,
        issues=[],
    )
    assert record is not None
    assert [(e.key, e.kind.value, e.aliases) for e in record.entities] == [
        ("SYS-ARIS-DEMO", "system", ("ARIS",)),
        ("INT-ARIS-DEMO", "integration", ()),
        ("DATASET-ARIS-DEMO", "dataset", ()),
    ]
    first, second = record.entity_relations
    assert (first.subject, first.predicate.value, first.object, first.index) == (
        "INT-ARIS-DEMO",
        "writes_to",
        "DATASET-ARIS-DEMO",
        0,
    )
    assert first.quote and second.quote is None


def test_vocabulary_key_and_structure_errors_are_document_errors() -> None:
    bad_kind = doc("entities:\n  - key: X-1\n    kind: planet\n    name: X\n")
    assert "unknown_entity_kind" in codes(bad_kind)
    bad_key = doc("entities:\n  - key: lower case\n    kind: system\n    name: X\n")
    assert "invalid_entity_key" in codes(bad_key)
    duplicate = doc(
        "entities:\n  - key: X-1\n    kind: system\n    name: A\n  - key: X-1\n    kind: system\n    name: B\n"
    )
    assert "duplicate_entity" in codes(duplicate)
    unknown_field = doc("entities:\n  - key: X-1\n    kind: system\n    name: A\n    colour: red\n")
    assert "invalid_entity" in codes(unknown_field)
    bad_predicate = doc(
        ENTITIES
        + "entity_relations:\n  - subject: INT-ARIS-DEMO\n    predicate: loves\n    object: DATASET-ARIS-DEMO\n"
    )
    assert "unknown_predicate" in codes(bad_predicate)
    not_a_list = doc("entity_relations: INT-ARIS-DEMO writes_to DATASET-ARIS-DEMO\n")
    assert "invalid_entity_relations" in codes(not_a_list)


def test_a_quote_must_be_in_the_body_and_endpoints_must_fit_the_predicate() -> None:
    invented = doc(
        ENTITIES
        + "entity_relations:\n  - subject: INT-ARIS-DEMO\n    predicate: writes_to\n    object: DATASET-ARIS-DEMO\n"
        + '    quote: "INT-ARIS-DEMO writes employee_salary into DATASET-ARIS-DEMO"\n'
    )
    assert "entity_quote_not_found" in codes(invented)
    reversed_kinds = doc(
        ENTITIES
        + "entity_relations:\n  - subject: DATASET-ARIS-DEMO\n    predicate: writes_to\n    object: INT-ARIS-DEMO\n"
    )
    assert "domain_range_violation" in codes(reversed_kinds)
    self_loop = doc(
        ENTITIES
        + "entity_relations:\n  - subject: INT-ARIS-DEMO\n    predicate: writes_to\n    object: INT-ARIS-DEMO\n"
    )
    assert "self_entity_relation" in codes(self_loop)
    twice = doc(
        ENTITIES
        + "entity_relations:\n"
        + "  - subject: INT-ARIS-DEMO\n    predicate: writes_to\n    object: DATASET-ARIS-DEMO\n"
        + "  - subject: int-aris-demo\n    predicate: writes_to\n    object: DATASET-ARIS-DEMO\n"
    )
    assert "duplicate_entity_relation" in codes(twice)


def test_locate_quote_returns_exact_offsets_and_tolerates_markup_and_case() -> None:
    span = locate_quote("int-aris-demo writes model_code into dataset DATASET-ARIS-DEMO", BODY)
    assert span is not None
    start, end = span
    assert BODY[start:end].startswith("INT-ARIS-DEMO writes `model_code`")
    assert BODY[start:end].endswith("DATASET-ARIS-DEMO")
    assert locate_quote("does not exist anywhere here", BODY) is None
    assert locate_quote("ARIS", BODY) is None  # a single word is not evidence of a relation
