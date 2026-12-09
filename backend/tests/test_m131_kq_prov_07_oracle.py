"""KQ-PROV-07: the check of the deprecated-source warning follows its meaning, not the raw status word (owner's decision
in the audit remediation, §3).

R3 (M13.1) replaced the raw status in the reader's warning: «Среди цитируемых источников есть устаревшие документы
(deprecated).» became «Среди цитируемых источников есть устаревшие документы.». The gold case looked for the literal
«deprecated», so it failed although the warning is there, the deprecated document is cited and its machine status is
still `deprecated`. The CONTRACT OF THE CHECK changes — not the answer, not the retrieval: the case now asks for the
warning by its stem «устаревш» and, through the generic `cited_status` field of the knowledge eval, for the machine status
of the cited document. No `warning_codes` field is added to the API for one case.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.evaluation.knowledge_eval import CaseResult, load_cases, run_assistant

ROOT = Path(__file__).resolve().parents[2]
CASE = {
    "case_id": "T-KQ-PROV-07",
    "category": "provenance",
    "method": "assistant",
    "question": "Как устроена ночная полная выгрузка ARIS?",
    "include_deprecated": True,
    "cited_any": ["DEMO-INT-018"],
    "expect_provenance": "synthetic",
}


@pytest.fixture
def demo_client(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "demo-kb"
    shutil.copytree(ROOT / "fixtures" / "knowledge", kb)
    return client_factory(local_knowledge_dir=kb)


def _run(client: TestClient, **oracle: Any) -> CaseResult:
    case = {**CASE, **oracle}
    result = CaseResult(case["case_id"], case["category"], case["method"], False, "pending")
    run_assistant(client, case, result)
    return result


def test_the_gold_case_asks_for_the_meaning_and_the_machine_status() -> None:
    (case,) = [c for c in load_cases(ROOT / "fixtures" / "eval") if c["case_id"] == "KQ-PROV-07"]
    assert case["warning_contains"] == ["устаревш"]
    assert case["cited_status"] == {"DEMO-INT-018": "deprecated"}


def test_the_reader_warning_is_found_by_its_stem_and_the_status_stays_deprecated(
    demo_client: TestClient,
) -> None:
    result = _run(demo_client, warning_contains=["устаревш"], cited_status={"DEMO-INT-018": "deprecated"})
    assert result.status == "pass", result.detail


def test_the_raw_status_word_is_no_longer_in_the_reader_warning(demo_client: TestClient) -> None:
    """Why the old needle failed: R3 keeps the raw status out of the text the reader sees."""
    result = _run(demo_client, warning_contains=["deprecated"])
    assert result.status == "fail" and "no warning containing «deprecated»" in result.detail


def test_a_wrong_machine_status_of_a_cited_document_fails_the_case(demo_client: TestClient) -> None:
    result = _run(demo_client, cited_status={"DEMO-INT-018": "approved"})
    assert (
        result.status == "fail"
        and "DEMO-INT-018 cited with status deprecated, expected approved" in result.detail
    )


def test_an_expected_status_of_a_document_that_is_not_cited_fails_the_case(demo_client: TestClient) -> None:
    result = _run(demo_client, cited_status={"DEMO-NOT-CITED-404": "deprecated"})
    assert result.status == "fail" and "DEMO-NOT-CITED-404 cited with status None" in result.detail
