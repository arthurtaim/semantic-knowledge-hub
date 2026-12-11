"""Scorer 2.2 (owner order «M14 — Final Focused Stabilization»: fix the directly confirmed scorer errors, keep the
methodology 2.1 numbers as history, rescore without model calls).

Refutation (EV-03/EV-17): a lead sentence that shares two content words with a gold quote and names another number
counted as refuting it — also when the sentence reports what a DRAFT says and cites only that draft. Live series
b51601c, B, M141-D-042: «Ежечасный режим (24 запуска в сутки) упоминается только в черновике DEMO-INT-017 … [3]»
cancelled the approved fact «каждые 6 часов» the same answer cited. A sentence whose every [n] cites a document that
is not approved states no value of the approved base. Synthetic data only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.evaluation import m14_eval_v2 as ev2
from tests.test_m141_eval_v2 import DOCS, _write_kb, answer, case, fact, quote

GOLD = "Поток запускается каждые 6 часов и переносит процессные метаданные."
DRAFT = "Новая версия расписания: 24 запуска в сутки вместо 4."
LEAD_OK = "Поток запускается каждые 6 часов [1]."
REPORTS_DRAFT = (
    "Ежечасный режим (24 запуска в сутки) упоминается только в черновике, поток запускается иначе [2]."
)
STATES_OTHER = "Поток запускается 24 раза в сутки и переносит метаданные [1]."
SIX_HOURS = fact("каждые 6 часов", [[quote("T-INT-001", GOLD)]])


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> ev2.CorpusV2:
    return ev2.CorpusV2.load(_write_kb(tmp_path_factory.mktemp("v22-kb"), DOCS))


def _cite(ref: int, doc: str, excerpt: str, status: str) -> dict[str, Any]:
    return {"ref": ref, "document_id": doc, "excerpt": excerpt, "status": status}


def _response(text: str, draft_status: str = "draft") -> dict[str, Any]:
    return answer(
        text,
        [_cite(1, "T-INT-001", GOLD, "approved"), _cite(2, "T-INT-017", DRAFT, draft_status)],
    )


def test_the_scorer_is_version_2_2() -> None:
    assert ev2.SCORER_VERSION == "skh-m14-eval/2.2"


def test_a_sentence_reporting_a_draft_does_not_refute_the_approved_fact(corpus: ev2.CorpusV2) -> None:
    response = _response(f"{LEAD_OK} {REPORTS_DRAFT}")
    assert ev2.fact_covered_v2(SIX_HOURS, response, case(required=[SIX_HOURS]), corpus) is True


def test_the_same_sentence_citing_an_approved_document_still_refutes(corpus: ev2.CorpusV2) -> None:
    """Negative control: the status of the cited document decides, not the words «черновик»."""
    response = _response(f"{LEAD_OK} {REPORTS_DRAFT}", draft_status="approved")
    assert ev2.fact_covered_v2(SIX_HOURS, response, case(required=[SIX_HOURS]), corpus) is False


def test_a_sentence_citing_the_approved_document_with_another_value_refutes(corpus: ev2.CorpusV2) -> None:
    """Negative control: a wrong value stated on the approved document's citation is still a refutation."""
    response = _response(f"{LEAD_OK} {STATES_OTHER}")
    assert ev2.fact_covered_v2(SIX_HOURS, response, case(required=[SIX_HOURS]), corpus) is False


def test_a_sentence_citing_a_draft_and_the_approved_document_still_refutes(corpus: ev2.CorpusV2) -> None:
    mixed = "Поток запускается 24 раза в сутки и переносит метаданные [1][2]."
    response = _response(f"{LEAD_OK} {mixed}")
    assert ev2.fact_covered_v2(SIX_HOURS, response, case(required=[SIX_HOURS]), corpus) is False


def test_a_citation_without_a_status_is_not_taken_for_an_unapproved_one(corpus: ev2.CorpusV2) -> None:
    """An unknown status is not «not approved»: the 2.2 exception needs a status the response actually gives."""
    unknown = answer(f"{LEAD_OK} {STATES_OTHER}", [{"ref": 1, "document_id": "T-INT-001", "excerpt": GOLD}])
    assert ev2.fact_covered_v2(SIX_HOURS, unknown, case(required=[SIX_HOURS]), corpus) is False
    claim = {"value": "6 часов", "polarity": "affirmed"}
    other = answer(STATES_OTHER, [{"ref": 1, "document_id": "T-INT-001", "excerpt": GOLD}])
    assert ev2.answer_claim_verdicts(case(required=[SIX_HOURS], claims=[claim]), other)["wrong_value"] == 1


def test_a_claim_value_reported_from_a_draft_is_not_a_wrong_value() -> None:
    claim = {"value": "6 часов", "polarity": "affirmed"}
    c = case(required=[SIX_HOURS], claims=[claim])
    assert ev2.answer_claim_verdicts(c, _response(REPORTS_DRAFT))["wrong_value"] == 0
    assert ev2.answer_claim_verdicts(c, _response(REPORTS_DRAFT, draft_status="approved"))["wrong_value"] == 1


def test_a_conditional_sentence_about_contradictions_is_no_alarm_but_a_stated_one_is() -> None:
    assert (
        ev2.conflict_alarm({"answer": "Противоречие возникает, только если оба документа утверждены [1]."})
        is False
    )
    assert (
        ev2.conflict_alarm({"answer": "If both are approved, the documents contradict each other [1]."})
        is False
    )
    assert ev2.conflict_alarm({"answer": "Документы противоречат друг другу: 95 % и 98 % [1][2]."}) is True


def test_the_test_corpus_is_synthetic(tmp_path: Path) -> None:
    root = _write_kb(tmp_path / "kb", DOCS)
    assert all("synthetic: true" in p.read_text(encoding="utf-8") for p in root.rglob("*.md"))
