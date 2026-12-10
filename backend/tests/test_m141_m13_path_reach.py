"""M14.1 flag-off parity of the M13 `path` operation (found by the development baseline, case M141-D-021).

The work caps of the M14 graph (visited 200, examined edges 500 — docs/m14/02 §5) reached the M13 `path` operation and
cut a 4-step path that `d190988` finds: on the 131-document evaluation corpus the search needed 518 examined edges.
With M14 off the M13 path is bounded by its depth only, as before M14; a search stopped at the depth bound is still
reported as cut (PRE-10), never as «no link». Synthetic documents, no network."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest

from app.domain.models import UserContext
from app.services import graph as graph_module
from tests.conftest import make_doc
from tests.test_m14_graph_tool import Harness

READER = UserContext(user_id="owner", display_name="Owner")
LEAVES = 550  # the hub's links: more than the 500 examined edges of the M14 caps


def _hub_world(tmp_path: Path) -> Path:
    root = tmp_path / "kb"
    root.mkdir()
    leaves = [f"SYN-LEAF-{i:03d}" for i in range(LEAVES)]

    def write(doc_id: str, related: list[str]) -> None:
        extra = f"synthetic: true\nrelated_ids: [{', '.join(related)}]\n" if related else "synthetic: true\n"
        (root / f"{doc_id}.md").write_text(
            make_doc(doc_id, doc_type="integration", extra=extra), encoding="utf-8"
        )

    write("SYN-PATH-SRC", ["SYN-PATH-HUB"])
    write("SYN-PATH-HUB", leaves)
    write(leaves[-1], ["SYN-PATH-DST"])
    for leaf in leaves[:-1]:
        write(leaf, [])
    write("SYN-PATH-DST", [])
    return root


def test_with_m14_off_a_path_past_a_large_hub_is_found_as_before_m14(tmp_path: Path) -> None:
    harness = Harness(_hub_world(tmp_path), tmp_path / "s.sqlite3", {}, m14=False)
    try:
        result = harness.call(
            READER,
            {
                "operation": "path",
                "graph": "document",
                "document_id": "SYN-PATH-SRC",
                "target_id": "SYN-PATH-DST",
            },
        )
    finally:
        harness.close()
    assert result.outcome == "ok"
    assert result.payload["path_found"], result.payload.get("truncation_reasons")
    assert len(result.payload["edges"]) == 3


# --- PRE-10 with M14 off (strengthened by the M14.1 independent pass, T31 / T50) ----------------------------------------------
def _chain_world(tmp_path: Path, length: int) -> tuple[Path, list[str]]:
    root = tmp_path / f"chain-{length}"
    root.mkdir()
    ids = [f"SYN-CHAIN-{i:02d}" for i in range(length)]
    for doc_id, nxt in zip(ids, [*ids[1:], None], strict=True):
        extra = f"synthetic: true\nrelated_ids: [{nxt}]\n" if nxt else "synthetic: true\n"
        (root / f"{doc_id}.md").write_text(
            make_doc(doc_id, doc_type="integration", extra=extra), encoding="utf-8"
        )
    return root, ids


def _m13_path(tmp_path: Path, length: int) -> dict[str, Any]:
    root, ids = _chain_world(tmp_path, length)
    harness = Harness(root, tmp_path / f"s-{length}.sqlite3", {}, m14=False)
    try:
        result = harness.call(
            READER, {"operation": "path", "graph": "document", "document_id": ids[0], "target_id": ids[-1]}
        )
    finally:
        harness.close()
    assert result.outcome == "ok"
    return dict(result.payload)


def test_with_m14_off_a_path_beyond_the_depth_bound_is_reported_as_cut_never_as_no_link(
    tmp_path: Path,
) -> None:
    """PRE-10: a chain of 8 documents (7 links) is beyond the M13 path depth: the search reports that it stopped at the
    depth bound and says the absence of a link is NOT established; a chain of 4 is found."""
    cut = _m13_path(tmp_path, 8)
    assert cut["path_found"] is False and cut["edges"] == []
    assert cut.get("search_truncated") is True and "depth_limit" in cut["truncation_reasons"]
    assert "НЕ установлено" in cut["note"]
    assert _m13_path(tmp_path, 4)["path_found"] is True


def test_mutation_control_a_depth_cut_search_reported_as_finished_says_nothing_of_the_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = graph_module.bounded_shortest_path

    def forgets_the_cut(*args: Any, **kwargs: Any) -> Any:
        search = real(*args, **kwargs)
        return dataclasses.replace(search, truncated=False, reasons=())

    monkeypatch.setattr(graph_module, "bounded_shortest_path", forgets_the_cut)
    cut = _m13_path(tmp_path, 8)
    assert cut["path_found"] is False and not cut.get("search_truncated")
