"""M13.1 R6.2 — owner decision: M10 keeps its CONSERVATIVE rule. A conditional word anywhere in a sentence («если»,
«if», «may», …) marks every relation the sentence states as `uncertain`, also one that stands in the sentence's
ordinary part. Pinned here as the documented behaviour (docs/RELATIONSHIP_DISCOVERY.md), together with what makes it
acceptable for the demo: an uncertain candidate is never an explicit one, and no candidate is a relation of the entity
graph by itself — it reaches the graph only as a reviewed UPDATE draft that a person accepts. Synthetic text only."""

from __future__ import annotations

from app.services.entity_graph import build_entity_graph
from app.services.relationship_discovery.extract import Candidate, SourceText, extract_rules
from tests.test_entity_graph import record, snapshot
from tests.test_relationship_extraction import registry

CONDITION_EN = "If the catalog is late, the team reconciles it by hand"
CONDITION_RU = "Если каталог запаздывает, сверку делают вручную"
CONDITIONAL = {
    "en": f"{CONDITION_EN}, and INT-ARIS-DEMO writes `model_code` into dataset DATASET-ARIS-DEMO.",
    "ru": f"{CONDITION_RU}, а поток INT-ARIS-DEMO пишет поле `model_code` в набор DATASET-ARIS-DEMO.",
}
PLAIN = "The team reconciles the catalog by hand, and INT-ARIS-DEMO writes `model_code` into dataset DATASET-ARIS-DEMO."
TRIPLE = ("INT-ARIS-DEMO", "writes_to", "DATASET-ARIS-DEMO")


def _body(sentence: str) -> str:
    return f"# Поток каталога\n\n## Сверка\n\n{sentence}\n"


def _candidates(sentence: str) -> list[Candidate]:
    source = SourceText(
        document_id="DEMO-R6U-001", revision="rev-1", status="approved", title="Поток", body=_body(sentence)
    )
    return extract_rules(source, registry()).candidates


def _triple(candidate: Candidate) -> tuple[str, str, str]:
    return candidate.subject.label, candidate.predicate, candidate.object.label


def test_a_condition_in_another_part_of_the_sentence_marks_the_relation_uncertain() -> None:
    for language, sentence in CONDITIONAL.items():
        [candidate] = _candidates(sentence)
        assert _triple(candidate) == TRIPLE, language
        # the relation is stated in the ordinary part; the condition is in the other one — the whole is uncertain
        assert candidate.certainty == "uncertain" and candidate.confidence == 0.4, language
        condition = CONDITION_EN if language == "en" else CONDITION_RU
        assert candidate.excerpt.startswith(condition) and "DATASET-ARIS-DEMO" in candidate.excerpt, language


def test_the_same_relation_without_the_condition_is_explicit() -> None:
    [candidate] = _candidates(PLAIN)
    assert _triple(candidate) == TRIPLE
    assert candidate.certainty == "explicit" and candidate.confidence == 0.7


def test_no_candidate_is_a_relation_of_the_entity_graph_by_itself() -> None:
    """The document that states the relation (conditionally or not) adds no edge: the entity graph is a projection of
    DECLARED `entity_relations` only; a candidate becomes one only through a reviewed draft."""
    extra = (
        "entities:\n"
        "  - key: INT-ARIS-DEMO\n    kind: integration\n    name: Поток ARIS\n"
        "  - key: DATASET-ARIS-DEMO\n    kind: dataset\n    name: Датасет процессов ARIS\n"
    )
    for sentence in (*CONDITIONAL.values(), PLAIN):
        graph = build_entity_graph(snapshot(record("DEMO-R6U-001", extra, _body(sentence))), "g-r6u")
        assert {e.key for e in graph.entities.values()} >= {"INT-ARIS-DEMO", "DATASET-ARIS-DEMO"}
        assert graph.relations == [], sentence
