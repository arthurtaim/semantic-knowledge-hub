"""ER-01 (M14 final): an exclusion cue binds past a word that describes the excluded document — «не опираясь на
расписание X», «excluding the test-environment guide X» (dev cases M141-D-015/016/018/019, live M141-D-015 B); a scope
word, punctuation or a number still ends it."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.orchestration.frame import question_excluded, rule_frame


class _Snap:
    def __init__(self, *ids: str) -> None:
        self._ids = set(ids)

    def get(self, doc_id: str) -> SimpleNamespace | None:
        return SimpleNamespace(id=doc_id) if doc_id in self._ids else None


@pytest.mark.parametrize(
    "question",
    [
        "Не опираясь на расписание SYNE-INT-801, как часто обновляется SYN-FEEDX?",
        "Не используя решение SYNE-INT-801, скажи, как часто обновляется SYN-FEEDX.",
        "Excluding the test-environment guide SYNE-INT-801, how often is SYN-FEEDX updated?",
        "Leaving out the regulation SYNE-INT-801, how often is SYN-FEEDX updated?",
    ],
)
def test_er01_an_exclusion_binds_past_a_descriptive_word(question: str) -> None:
    snap: Any = _Snap("SYNE-INT-801", "SYNE-INT-802")
    frame = rule_frame(question, snap)
    assert frame.excluded == ["SYNE-INT-801"]
    assert "SYNE-INT-801" not in frame.focus and "SYNE-INT-801" not in frame.documents
    assert question_excluded(question, snap) == frozenset({"SYNE-INT-801"})


@pytest.mark.parametrize(
    ("question", "documents"),
    [
        (
            "Какие потоки кроме ARIS описаны в SYNE-INT-801?",
            ["SYNE-INT-801"],
        ),  # a scope word ends the exclusion
        (
            "Кроме того, как часто обновляется SYN-FEEDX согласно SYNE-INT-801?",
            ["SYNE-INT-801"],
        ),  # punctuation ends it
        ("Besides the 6 hour runs, what does SYNE-INT-801 say?", []),  # a number ends it
        (
            "Without changing anything in SYNE-INT-801, how often is SYN-FEEDX updated?",
            ["SYNE-INT-801"],
        ),  # «in» ends it
    ],
)
def test_er01_a_descriptive_word_never_carries_an_exclusion_past_a_scope_word_or_punctuation(
    question: str, documents: list[str]
) -> None:
    snap: Any = _Snap("SYNE-INT-801")
    frame = rule_frame(question, snap)
    assert frame.excluded == []
    assert frame.documents == documents
