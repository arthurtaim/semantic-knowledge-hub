"""M10 evaluation harness (docs/RELATIONSHIP_DISCOVERY.md «Оценка»): it runs, keeps the hold-out separate, is marked
SCRIPTED_ONLY and the verification layer keeps NO invented or denied relation. No precision / recall threshold is
asserted — those numbers are a measured baseline, not a gate."""

from __future__ import annotations

from pathlib import Path

from app.evaluation.discovery_eval import run

CASES = Path(__file__).resolve().parents[2] / "fixtures" / "relationship_eval" / "cases.yaml"


def test_the_evaluation_is_labelled_scripted_and_keeps_no_hallucination() -> None:
    report = run(CASES, None)
    assert report["mode"] == "SCRIPTED_ONLY" and report["cases"] >= 50
    assert (
        set(report["splits"]) == {"train", "dev", "eval", "holdout2"}
        and report["splits"]["holdout2"]["cases"] >= 15
    )
    verification = report["verification"]
    assert verification["invented_kept"] == 0 and verification["denied_kept"] == 0
    assert verification["swapped_predicate_kept"] == 0  # a true pair with a predicate the text does not state
    assert report["all"]["negation_violations"] == 0
    assert report["all"]["unsupported_evidence_rate"] == 0.0
