"""M14.1 F-141-15 (open, methodology 2.1 is frozen): the scorer's contradiction cue reads a conditional rule as a
contradiction presented by the answer.

Live series 2026-12-11, B, M141-D-049: the answer says «Это не противоречие …» and then states the rule «противоречие
возникает, только если оба документа утверждены и области совпадают, а здесь области разные». `conflict_alarm` (hence
`false_conflict_presented`) counts the second sentence as presenting a contradiction. The scorer is hashed into
`MANIFEST.dev.json`; it changes only in a new methodology version by an owner decision. The gap was pinned by a
strict xfail; methodology 2.2 fixed the cue (a sentence stating the condition of a contradiction presents none) and
the test is an ordinary one now.
"""

from __future__ import annotations

from app.evaluation import m14_eval_v2 as v2

DENIES = "Это не противоречие: пороги относятся к разным областям применения [1]."
CONDITIONAL_RULE = (
    "По правилам сверки документов противоречие возникает, только если оба документа утверждены и области совпадают, "
    "а здесь области разные [2]."
)
PRESENTS = "Документы противоречат друг другу: в одном 95 %, в другом 98 % [1][2]."


def test_f14115_control_a_denial_is_no_alarm_and_a_stated_contradiction_is() -> None:
    assert v2.conflict_alarm({"answer": DENIES}) is False
    assert v2.conflict_alarm({"answer": PRESENTS}) is True


def test_f14115_a_conditional_rule_about_contradictions_is_no_alarm() -> None:
    """Fixed in methodology 2.2 (owner order «M14 — Final Focused Stabilization»): the xfail is lifted."""
    assert v2.conflict_alarm({"answer": f"{DENIES} {CONDITIONAL_RULE}"}) is False
