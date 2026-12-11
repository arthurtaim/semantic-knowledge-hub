"""Semantic import: which files meet in one batch-review call (`review_groups`).

Found in the live pilot (2026-12-11): a connected component of the batch was cut into calls of ≤ 6 files in BFS
order, so the two files about one integration (a contract «every hour» and a protocol «every 30 minutes») landed in
different calls and the contradiction could not be seen; the last file of a component of 7 was never reviewed.
"""

from __future__ import annotations

from itertools import combinations
from types import SimpleNamespace
from typing import Any

from app.services.onboarding.run import GROUP_DOCS, review_groups


def _sem(entities: dict[str, list[str]], links: list[tuple[str, str]] | None = None) -> Any:
    """The parts of BatchSemantics `review_groups` reads: entity groups with their mentions, merges, in-batch links."""
    files = sorted(
        {f for names in entities.values() for f in names} | {f for pair in links or [] for f in pair}
    )
    groups = {
        f"be:{key}": SimpleNamespace(mentions=[SimpleNamespace(item_id=f) for f in names])
        for key, names in entities.items()
    }
    items = {
        f: SimpleNamespace(
            profile=SimpleNamespace(
                doc_relations=[SimpleNamespace(target_item_id=b) for a, b in links or [] if a == f]
            )
        )
        for f in files
    }
    return SimpleNamespace(groups=groups, merges=[], alias_of={}, items=items)


HUB = ["f1", "f2", "f3", "f4", "f5", "f6", "f7"]  # every file names the warehouse


def test_files_sharing_a_specific_entity_meet_in_one_call() -> None:
    sem = _sem({"warehouse": HUB, "feed": ["f2", "f7"]})
    groups = review_groups(sem, HUB)
    assert any({"f2", "f7"} <= set(g) for g in groups), groups
    # the most specific shared entity is reviewed first: it comes before the budget runs out
    assert {"f2", "f7"} <= set(groups[0])


def test_every_file_that_shares_something_is_reviewed() -> None:
    sem = _sem({"warehouse": HUB})
    groups = review_groups(sem, HUB)
    assert set().union(*map(set, groups)) == set(HUB)
    assert all(2 <= len(g) <= GROUP_DOCS for g in groups)


def test_pairs_of_a_small_entity_and_in_batch_links_are_all_covered() -> None:
    sem = _sem(
        {"feed": ["a", "b", "c"], "dataset": ["c", "d"], "decision": ["e", "f"]},
        links=[("g", "a")],
    )
    groups = review_groups(sem, ["a", "b", "c", "d", "e", "f", "g"])
    met = {pair for g in groups for pair in combinations(sorted(g), 2)}
    for pair in [("a", "b"), ("a", "c"), ("b", "c"), ("c", "d"), ("e", "f"), ("a", "g")]:
        assert pair in met, (pair, groups)
    assert (
        review_groups(sem, ["a", "b", "c", "d", "e", "f", "g"]) == groups
    )  # deterministic: cache signatures hold


def test_a_file_sharing_nothing_needs_no_review() -> None:
    sem = _sem({"feed": ["a", "b"], "lonely": ["c"]})
    assert review_groups(sem, ["a", "b", "c"]) == [["a", "b"]]
