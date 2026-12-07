"""M13.1-CLAIM-ATTRIBUTION (R4 evidence quality, R6 graph integration): the document a quote comes from is not the
subject of the claim, and an identifier named in a quote is not a subject just because it is there.

A value is attributed to the identifier its clause is about; an identifier governed by a relation word («вместо»,
«противоречит», «согласно», «заменяет» …) is a MENTION, never the subject; when the subject is not unambiguous the
claim keeps the uncertainty (no subject, the candidates listed) and never becomes a side of a conflict. Each clause of
a sentence is its own claim with its own negation / condition; a leading frame («Неверно, что …», «Если …,») governs
the whole sentence. Synthetic texts only."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.workflow import EvidenceItem
from app.orchestration.claims import analyse, claims_of
from app.services.relationship_discovery.extract import Registry, SourceText, extract_rules
from tests.test_relationship_extraction import _model_result

ROOT = Path(__file__).resolve().parents[2]
DEMO_CORPUS = ROOT / "fixtures" / "knowledge"
H = {"X-SKH-Client": "test"}

# Verbatim sentences of the synthetic DEMO corpus that named two documents in the M13 release check (P3 observation).
DRAFT_SENTENCE = (  # DEMO-INT-017 (draft), the status note
    "Он предлагает обновлять поток ARIS → Catalog каждый час и тем самым противоречит утверждённому расписанию "
    "DEMO-INT-013, где этот поток запускается каждые 6 ч."
)
ADR_SENTENCE = (  # DEMO-ADR-002 (approved), «Типичная ловушка»
    "Типичная ловушка: черновик [[DEMO-INT-017]] предлагает обновлять ARIS → Catalog **ежечасно**, а утверждённый "
    "регламент DEMO-INT-013 фиксирует обновление **каждые 6 ч**."
)


def _item(eid: str, doc: str, quote: str, status: str = "approved") -> EvidenceItem:
    return EvidenceItem(
        id=eid,
        kind="verified_fact",
        step_id="s1",
        statement=quote,
        document_id=doc,
        title=doc,
        status=status,
        revision="r1",
        quote=quote,
    )


def _triples(text: str) -> list[tuple[str | None, str, bool, bool]]:
    return [(c.subject, c.value, c.negated, c.conditional) for c in claims_of(text)]


# --- the reproduction: one quote naming two documents ---------------------------------------------------------------


def test_the_object_of_contradicts_is_not_the_subject_of_the_value() -> None:
    claims = claims_of(DRAFT_SENTENCE)
    assert all(c.subject != "DEMO-INT-013" for c in claims)  # was: DEMO-INT-013 · ежечасно
    assert [(c.subject, c.value, c.conditional) for c in claims] == [(None, "hourly", True)]
    assert claims[0].mentions == ("DEMO-INT-013",)  # named, kept, but only as a mention


def test_the_adr_trap_sentence_attributes_hourly_to_the_draft_only() -> None:
    assert _triples(ADR_SENTENCE) == [("DEMO-INT-017", "hourly", False, True)]
    plain = ADR_SENTENCE.replace("[[", "").replace("]]", "").replace("**", "")
    assert _triples(plain) == [("DEMO-INT-017", "hourly", False, True)]  # a WikiLink is no role, only syntax


def test_the_source_document_is_kept_apart_from_the_subject() -> None:
    claims, _conflicts, _inf = analyse([_item("E1", "SYN-DOC-A", "Набор SYN-B обновляется ежедневно.")])
    assert [(c.subject, c.document_id) for c in claims] == [("SYN-B", "SYN-DOC-A")]


def test_a_mentioned_document_never_becomes_a_side_of_a_real_conflict() -> None:
    items = [
        _item("E1", "SYN-INT-001", "Набор SYN-B обновляется ежедневно."),
        _item("E2", "SYN-DEC-002", "Набор SYN-A обновляется ежечасно вместо SYN-B."),
    ]
    claims, conflicts, inferences = analyse(items)
    assert conflicts == [] and inferences == []  # was: a REAL conflict «SYN-B: ежедневно vs ежечасно»
    assert {(c.evidence_id, c.subject, c.value) for c in claims} == {
        ("E1", "SYN-B", "daily"),
        ("E2", "SYN-A", "hourly"),
    }
    assert next(c for c in claims if c.evidence_id == "E2").mentions == ["SYN-B"]


# --- direction: A → B and the reverse B → A ---------------------------------------------------------------------------


def test_directed_and_reverse_sentences_attribute_the_value_to_their_own_subject() -> None:
    assert _triples("SYN-A заменяет SYN-B и обновляется ежедневно.") == [("SYN-A", "daily", False, False)]
    assert _triples("SYN-B заменяет SYN-A и обновляется ежедневно.") == [("SYN-B", "daily", False, False)]
    items = [
        _item("E1", "SYN-DOC-1", "Набор SYN-A обновляется еженедельно."),
        _item("E2", "SYN-DOC-2", "SYN-A заменяет SYN-B и обновляется ежедневно."),
        _item("E3", "SYN-DOC-3", "SYN-B заменяет SYN-A и обновляется ежедневно."),
    ]
    _claims, conflicts, _inf = analyse(items)
    assert [(c.classification, c.subject, sorted(c.evidence_ids)) for c in conflicts] == [
        ("real", "SYN-A", ["E1", "E2"])  # the reverse sentence (E3) is about SYN-B, not a side about SYN-A
    ]


# --- negation and condition are read per clause; a leading frame governs the sentence --------------------------------


def test_negation_belongs_to_its_own_clause() -> None:
    assert _triples("SYN-A обновляется ежедневно, а SYN-B не обновляется ежечасно.") == [
        ("SYN-A", "daily", False, False),
        ("SYN-B", "hourly", True, False),
    ]
    assert _triples("Неверно, что SYN-A обновляется ежечасно, а SYN-B ежедневно.") == [
        ("SYN-A", "hourly", True, False),
        ("SYN-B", "daily", True, False),
    ]


def test_condition_belongs_to_its_own_clause() -> None:
    assert _triples("SYN-A обновляется ежедневно, а SYN-B, возможно, будет обновляться ежечасно.") == [
        ("SYN-A", "daily", False, False),
        ("SYN-B", "hourly", False, True),
    ]
    assert _triples("Если изменение утвердят, SYN-A будет обновляться ежечасно, а SYN-B еженедельно.") == [
        ("SYN-A", "hourly", False, True),
        ("SYN-B", "weekly", False, True),
    ]


# --- an ambiguous subject keeps the uncertainty -----------------------------------------------------------------------


def test_an_ambiguous_subject_is_not_chosen() -> None:
    claims = claims_of("Поток SYN-INT-001 загружает SYN-DATASET ежедневно.")
    assert [(c.subject, c.value) for c in claims] == [(None, "daily")]
    assert claims[0].candidates == ("SYN-INT-001", "SYN-DATASET")


def test_an_ambiguous_claim_is_never_a_side_of_a_conflict() -> None:
    items = [
        _item("E1", "SYN-DEC-001", "Набор SYN-DATASET обновляется еженедельно."),
        _item("E2", "SYN-INT-001", "Поток SYN-INT-001 загружает SYN-DATASET ежедневно."),
    ]
    claims, conflicts, inferences = analyse(items)
    assert conflicts == [] and inferences == []  # was: a REAL conflict on SYN-DATASET
    ambiguous = next(c for c in claims if c.evidence_id == "E2")
    assert ambiguous.subject is None and ambiguous.candidates == ["SYN-INT-001", "SYN-DATASET"]


def test_a_relative_clause_does_not_make_the_object_a_subject() -> None:
    """«SYN-A, который обновляется ежечасно, передаёт данные в SYN-B»: the value is about the antecedent through
    «который»; the relative clause's own identifier is an object. Ambiguous across the clauses: no subject."""
    for text in (
        "Набор SYN-A, который обновляется ежечасно, передаёт данные в SYN-B.",
        "Dataset SYN-A, which is refreshed hourly, feeds SYN-B.",
    ):
        claims = claims_of(text)
        assert [(c.subject, c.value) for c in claims] == [(None, "hourly")], text
        assert set(claims[0].candidates) == {"SYN-A", "SYN-B"}, text


def test_an_elliptical_value_makes_every_value_of_the_sentence_ambiguous() -> None:
    """«SYN-A … ежечасно в будни, а ежедневно — в выходные»: the unnamed second value may be SYN-A's too, so neither
    value is a plain claim about SYN-A (before M13.1 a sentence with two values gave no claim at all)."""
    claims = claims_of("Набор SYN-A обновляется ежечасно в будни, а ежедневно — в выходные.")
    assert all(c.subject is None for c in claims)
    items = [
        _item("E1", "SYN-DEC-001", "Набор SYN-A обновляется ежедневно."),
        _item("E2", "SYN-INT-001", "Набор SYN-A обновляется ежечасно в будни, а ежедневно — в выходные."),
    ]
    _claims, conflicts, _inferences = analyse(items)
    assert conflicts == []


def test_a_relative_clause_without_its_own_identifier_keeps_the_plain_claims() -> None:
    """Control: two independent clauses with their own subjects are unchanged; the relative-clause rule applies only
    when the relative clause names an identifier of its own."""
    assert _triples("SYN-A обновляется ежедневно, а SYN-B, который хранит архив, — еженедельно.")[0] == (
        "SYN-A",
        "daily",
        False,
        False,
    )


def test_coordinated_subjects_share_the_value() -> None:
    assert _triples("SYN-A и SYN-B обновляются ежедневно.") == [
        ("SYN-A", "daily", False, False),
        ("SYN-B", "daily", False, False),
    ]


# --- several independent claims in one sentence -----------------------------------------------------------------------


def test_independent_clauses_are_independent_claims() -> None:
    assert _triples("SYN-DATASET обновляется ежедневно, а SYN-REPORT еженедельно.") == [
        ("SYN-DATASET", "daily", False, False),
        ("SYN-REPORT", "weekly", False, False),
    ]
    assert _triples("SYN-A обновляется ежедневно; SYN-B — ежемесячно.") == [
        ("SYN-A", "daily", False, False),
        ("SYN-B", "monthly", False, False),
    ]
    assert (
        _triples("SYN-A обновляется ежедневно или еженедельно.") == []
    )  # two values in one clause: no claim


def test_source_and_contrast_words_mark_a_mention() -> None:
    assert _triples("Согласно регламенту SYN-DOC-1, набор SYN-A обновляется ежедневно.") == [
        ("SYN-A", "daily", False, False)
    ]
    assert _triples("В отличие от SYN-B, набор SYN-A обновляется ежечасно.") == [
        ("SYN-A", "hourly", False, False)
    ]
    assert _triples("SYN-A is refreshed daily instead of SYN-B.") == [("SYN-A", "daily", False, False)]


# --- end to end on the synthetic DEMO corpus (the release observation) ------------------------------------------------


@pytest.fixture
def demo_client(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "demo-kb"
    shutil.copytree(DEMO_CORPUS, kb)
    return client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)


def test_the_release_observation_no_longer_attributes_hourly_to_the_approved_schedule(
    demo_client: TestClient,
) -> None:
    response = demo_client.post(
        "/api/assistant/ask",
        json={
            "question": "Как часто обновляется поток ARIS → Catalog по DEMO-INT-013 и DEMO-INT-017?",
            "skill_id": "research_compare",
            "include_drafts": True,
        },
        headers=H,
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    workflow = body["workflow"]
    wrong = [c for c in workflow["claims"] if c["subject"] == "DEMO-INT-013" and c["value"] == "hourly"]
    assert wrong == []
    for conflict in workflow["conflicts"]:
        assert not (conflict["subject"] == "DEMO-INT-013" and "ежечасно" in conflict["explanation"])
    assert "DEMO-INT-013 · частота: «ежечасно»" not in body["answer"]


# --- R6: the same words in M10 relation extraction (a candidate becomes a reviewed typed relation) --------------------


def _rule_triples(text: str) -> set[tuple[str, str, str]]:
    source = SourceText(
        document_id="DEMO-CORPUS-2",
        revision="rev-1",
        status="approved",
        title="Corpus",
        body=f"# T\n\n{text}\n",
    )
    return {
        (c.subject.label, c.predicate, c.object.label) for c in extract_rules(source, Registry()).candidates
    }


def test_m10_direction_follows_the_sentence_and_the_source_document_is_no_endpoint() -> None:
    assert _rule_triples("Integration INT-A-DEMO writes into dataset DATASET-B-DEMO.") == {
        ("INT-A-DEMO", "writes_to", "DATASET-B-DEMO")
    }
    assert _rule_triples("Integration INT-B-DEMO writes into dataset DATASET-A-DEMO.") == {
        ("INT-B-DEMO", "writes_to", "DATASET-A-DEMO")
    }


def test_m10_the_object_of_instead_of_is_not_an_endpoint() -> None:
    assert _rule_triples(
        "Интеграция INT-C-DEMO передаёт данные в датасет DATASET-C-DEMO вместо DATASET-D-DEMO."
    ) == {
        ("INT-C-DEMO", "writes_to", "DATASET-C-DEMO")  # was also INT-C-DEMO writes_to DATASET-D-DEMO
    }
    assert _rule_triples(
        "Integration INT-E-DEMO writes into dataset DATASET-E-DEMO instead of DATASET-F-DEMO."
    ) == {("INT-E-DEMO", "writes_to", "DATASET-E-DEMO")}


def test_m10_the_object_of_contradicts_is_not_an_endpoint() -> None:
    text = "Интеграция INT-G-DEMO передаёт данные в датасет DATASET-G-DEMO и тем самым противоречит описанию SYS-H-DEMO."
    assert _rule_triples(text) == {("INT-G-DEMO", "writes_to", "DATASET-G-DEMO")}


def test_m10_a_compared_name_is_not_a_subject() -> None:
    assert _rule_triples("Unlike INT-Q-DEMO, integration INT-R-DEMO writes into dataset DATASET-R-DEMO.") == {
        ("INT-R-DEMO", "writes_to", "DATASET-R-DEMO")  # was also INT-Q-DEMO writes_to DATASET-R-DEMO
    }
    assert _rule_triples(
        "According to SYS-P-DEMO, integration INT-P-DEMO writes into dataset DATASET-P-DEMO."
    ) == {("INT-P-DEMO", "writes_to", "DATASET-P-DEMO")}


def test_m10_a_comma_while_starts_another_clause() -> None:
    text = (
        "Integration INT-L-DEMO may write into dataset DATASET-L-DEMO, while INT-M-DEMO writes into dataset "
        "DATASET-M-DEMO."
    )
    assert _rule_triples(text) == {
        ("INT-L-DEMO", "writes_to", "DATASET-L-DEMO"),
        ("INT-M-DEMO", "writes_to", "DATASET-M-DEMO"),  # was also INT-L-DEMO writes_to DATASET-M-DEMO
    }


def test_m10_a_model_hypothesis_on_a_mentioned_name_is_unsupported() -> None:
    body = "# T\n\nИнтеграция INT-C-DEMO передаёт данные в датасет DATASET-C-DEMO вместо DATASET-D-DEMO.\n"
    result: Any = _model_result(
        body,
        "INT-C-DEMO",
        "writes_to",
        "DATASET-D-DEMO",
        "Интеграция INT-C-DEMO передаёт данные в датасет DATASET-C-DEMO вместо DATASET-D-DEMO",
    )
    assert result.candidates == []
    assert [u.reason for u in result.unsupported] == ["out_of_clause"]
