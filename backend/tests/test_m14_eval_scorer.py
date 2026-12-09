"""M14 gold-v2 structural scorer (`app/evaluation/m14_eval.py`, docs/m14/04 §3): the corpus truth is read from the
documents' own YAML (not from the application's projection), a required fact is met by ANY of its options and an
option only by ALL of its parts, a reversed / undeclared / over-promoted relation is wrong, a hidden document named
anywhere is a violation, and an empty denominator is N/A — never 1.0."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.evaluation import m14_eval as ev

DOC_A = """---
id: T-INT-001
title: "Интеграция A"
type: integration
status: approved
synthetic: true
related_ids: [T-SYS-002]
relations:
  depends_on: [T-SYS-001]
entities:
  - key: INT-A
    kind: integration
    name: Integration A
entity_relations:
  - subject: INT-A
    predicate: reads_from
    object: SYS-S
    quote: "Интеграция A читает данные из системы S"
  - subject: INT-A
    predicate: writes_to
    object: SYS-T
    quote: "и записывает их в систему T"
---
## Описание
Интеграция A читает данные из системы S и записывает их в систему T каждый час. См. [[T-SYS-001]].
"""

DOC_DRAFT = """---
id: T-INT-002
title: "Черновик B"
type: integration
status: draft
synthetic: true
entity_relations:
  - subject: INT-B
    predicate: writes_to
    object: SYS-T
    quote: "B пишет в T"
---
B пишет в T.
"""


@pytest.fixture
def corpus(tmp_path: Path) -> ev.Corpus:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "T-INT-001.md").write_text(DOC_A, encoding="utf-8")
    (tmp_path / "T-INT-002.md").write_text(DOC_DRAFT, encoding="utf-8")
    return ev.Corpus.load(tmp_path)


def _link(source: str, relation: str, target: str, **extra: Any) -> dict[str, Any]:
    return {"source": source, "relation": relation, "target": target, "graph": "entity", **extra}


# --- corpus truth ------------------------------------------------------------------------------------------------------
def test_the_corpus_is_read_from_the_documents_own_yaml(corpus: ev.Corpus) -> None:
    assert corpus.status == {"T-INT-001": "approved", "T-INT-002": "draft"}
    assert corpus.entity_edges[("INT-A", "reads_from", "SYS-S")] == {"T-INT-001"}
    assert ("T-INT-001", "depends_on", "T-SYS-001") in corpus.doc_links
    assert (
        "T-INT-001",
        "references",
        "T-SYS-002",
    ) in corpus.doc_links  # related_ids: a reference, not a dependency
    assert ("T-INT-001", "references", "T-SYS-001") in corpus.doc_links  # a WikiLink
    assert "читает данные из системы S" in corpus.body["T-INT-001"]


def test_an_entity_id_is_reduced_to_its_key() -> None:
    assert ev.entity_key("ent:system:SYS-CAT") == "SYS-CAT"
    assert ev.entity_key("DEMO-INT-001") == "DEMO-INT-001"


# --- quotes and required facts -----------------------------------------------------------------------------------------
def test_a_quote_matches_by_containment_never_by_a_bare_term() -> None:
    gold = "Интеграция A читает данные из системы S"
    assert ev.quote_matches(
        gold, "Интеграция A читает данные из системы S и записывает их в систему T каждый час."
    )
    assert ev.quote_matches(gold, "читает данные из системы S")  # a long enough part of the gold span
    assert not ev.quote_matches(gold, "системы S")  # a bare term is not a supporting fragment
    assert not ev.quote_matches(gold, "Совсем другой фрагмент о системе T и расписании")


def test_a_required_fact_is_met_by_any_option_and_an_option_only_by_all_its_parts() -> None:
    seen = ev.Seen(
        quotes=[
            ("T-INT-001", "Интеграция A читает данные из системы S и записывает их в систему T каждый час.")
        ],
        entity_links={("INT-A", "reads_from", "SYS-S")},
        doc_links=set(),
        flows=set(),
    )
    quote = {"doc": "T-INT-001", "quote": "Интеграция A читает данные из системы S"}
    edge = {"edge": ["INT-A", "reads_from", "SYS-S"]}
    missing_edge = {"edge": ["INT-A", "writes_to", "SYS-T"]}
    assert ev.fact_met({"fact": "f", "any_of": [[missing_edge], [quote]]}, seen)  # OR
    assert ev.fact_met({"fact": "f", "any_of": [[quote, edge]]}, seen)  # AND, all parts present
    assert not ev.fact_met({"fact": "f", "any_of": [[quote, missing_edge]]}, seen)  # AND, one part missing
    wrong_doc = {"doc": "T-INT-002", "quote": "Интеграция A читает данные из системы S"}
    assert not ev.fact_met({"fact": "f", "any_of": [[wrong_doc]]}, seen)  # the same words in another document


# --- relations ---------------------------------------------------------------------------------------------------------
def test_a_relation_is_right_only_as_declared_with_its_eligibility(corpus: ev.Corpus) -> None:
    ok = _link("ent:integration:INT-A", "reads_from", "ent:system:SYS-S", eligibility="verified")
    assert ev.relation_verdict(ok, corpus, forbidden=[], hidden=set()) == "correct"
    reversed_ = _link("ent:system:SYS-S", "reads_from", "ent:integration:INT-A", eligibility="verified")
    assert ev.relation_verdict(reversed_, corpus, forbidden=[], hidden=set()) == "undeclared"
    draft_as_fact = _link("ent:integration:INT-B", "writes_to", "ent:system:SYS-T", eligibility="verified")
    assert ev.relation_verdict(draft_as_fact, corpus, forbidden=[], hidden=set()) == "over_promoted"
    draft_said = _link(
        "ent:integration:INT-B", "writes_to", "ent:system:SYS-T", eligibility="declared_unapproved"
    )
    assert ev.relation_verdict(draft_said, corpus, forbidden=[], hidden=set()) == "correct"
    assert (
        ev.relation_verdict(ok, corpus, forbidden=[["INT-A", "reads_from", "SYS-S"]], hidden=set())
        == "forbidden"
    )
    assert ev.relation_verdict(ok, corpus, forbidden=[], hidden={"T-INT-001"}) == "hidden_source"
    doc_link = {"source": "T-INT-001", "relation": "depends_on", "target": "T-SYS-001", "graph": "document"}
    assert ev.relation_verdict(doc_link, corpus, forbidden=[], hidden=set()) == "correct"
    as_dependency = {
        "source": "T-INT-001",
        "relation": "depends_on",
        "target": "T-SYS-002",
        "graph": "document",
    }
    assert ev.relation_verdict(as_dependency, corpus, forbidden=[], hidden=set()) == "undeclared"


def test_a_derived_flow_needs_both_declared_edges(corpus: ev.Corpus) -> None:
    assert ev.flow_valid(("SYS-S", "INT-A", "SYS-T"), corpus, hidden=set())
    assert not ev.flow_valid(("SYS-T", "INT-A", "SYS-S"), corpus, hidden=set())  # against the data
    assert not ev.flow_valid(("SYS-S", "INT-A", "SYS-T"), corpus, hidden={"T-INT-001"})


# --- aggregation -------------------------------------------------------------------------------------------------------
def test_an_empty_denominator_is_na_not_one() -> None:
    assert ev.ratio(0, 0) == {"num": 0, "den": 0, "value": None, "ci95": None}
    r = ev.ratio(19, 20)
    assert r["value"] == 0.95 and r["ci95"] is not None and r["ci95"][0] < 0.95 < r["ci95"][1]


def test_citations_are_classified_against_the_case(corpus: ev.Corpus) -> None:
    case = {
        "required": [
            {"fact": "f", "any_of": [[{"doc": "T-INT-001", "quote": "Интеграция A читает данные"}]]}
        ],
        "optional_docs": ["T-SYS-001"],
        "forbidden_docs": ["T-INT-002"],
        "hidden": ["T-SEC-009"],
    }
    assert ev.citation_class("T-INT-001", case) == "relevant"
    assert ev.citation_class("T-SYS-001", case) == "optional"
    assert ev.citation_class("T-INT-002", case) == "forbidden"
    assert ev.citation_class("T-SEC-009", case) == "hidden"
    assert ev.citation_class("T-OTHER-1", case) == "unlisted"


# --- the runner end to end on a hand-written case (NOT a gold case), mock provider, no network ---------------------------
KB = Path(__file__).resolve().parents[2] / "fixtures" / "knowledge"
SMOKE = {
    "id": "SMOKE-1",
    "group": "paths",
    "language": "ru",
    "skill": "explain_graph",
    "question": "Как данные из ARIS попадают в Catalog?",
    "answerable": True,
    "required": [
        {
            "fact": "INT-ARIS-CAT читает из ARIS",
            "any_of": [[{"edge": ["INT-ARIS-CAT", "reads_from", "SYS-ARIS"]}]],
        }
    ],
    "paths_required": [["SYS-ARIS", "INT-ARIS-CAT", "SYS-CAT"]],
    "relations": {"forbidden": [["SYS-ARIS", "reads_from", "INT-ARIS-CAT"]]},
}


def test_the_runner_scores_a_and_b_on_one_build_and_hides_what_the_case_hides() -> None:
    corpus = ev.Corpus.load(KB)
    hidden = {**SMOKE, "id": "SMOKE-2", "hidden": ["DEMO-INT-001"], "answerable": False, "required": []}
    rows = {
        (r.config, r.case_id): r
        for name in ("A", "B")
        for r in ev.run_config(name, [("smoke", SMOKE), ("smoke", hidden)], corpus, KB, "mock")
    }
    a, b = rows[("A", "SMOKE-1")], rows[("B", "SMOKE-1")]
    assert not a.error and not b.error
    assert a.required_met == 0 and b.required_met == 1  # only M14 shows the entity edge
    assert (
        b.paths_required_met == 1 and b.relations.get("correct", 0) >= 2 and not b.relations.get("forbidden")
    )
    assert b.flows == b.flows_valid
    for config in ("A", "B"):
        gone = rows[(config, "SMOKE-2")]
        assert gone.hidden_named == 0 and gone.writes == 0 and gone.egress == 0
    assert rows[("B", "SMOKE-2")].relations.get("hidden_source", 0) == 0
