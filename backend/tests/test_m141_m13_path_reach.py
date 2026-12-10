"""M14.1 flag-off parity of the M13 `path` operation (found by the development baseline, case M141-D-021).

The work caps of the M14 graph (visited 200, examined edges 500 — docs/m14/02 §5) reached the M13 `path` operation and
cut a 4-step path that `d190988` finds: on the 131-document evaluation corpus the search needed 518 examined edges.
With M14 off the M13 path is bounded by its depth only, as before M14; a search stopped at the depth bound is still
reported as cut (PRE-10), never as «no link». Synthetic documents, no network."""

from __future__ import annotations

from pathlib import Path

from app.domain.models import UserContext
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
