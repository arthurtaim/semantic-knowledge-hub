"""M14.1 mutation campaign (owner's order §15.2–15.3): status admission of graph edges — survivors SA1, SA2, SA4, SA5,
SA6 and SA1+SA4 of the auditor's set.

Invariants (ADR-M14-01 §2.4, О-4, review P2-5, M14.1 GR-07):
- the eligibility the authoritative fact of a graph call STATES is exactly what the reader's included statuses admit:
  `verified` always, `declared_unapproved` only with drafts / in-review documents, `historical` only with deprecated
  ones — and no returned edge is labelled beyond it (SA1, SA2, SA6, SA1+SA4);
- a declaration in a status the reader left out never shapes the answer: the edges a reader gets equal the edges of
  the world WITHOUT that document (two worlds) — for an entity edge whose end is declared by a left-out draft (SA5)
  and for a document edge declared in a left-out status (the control of SA4, an equivalent mutant).

Synthetic bases only (fixtures/knowledge and small tmp_path worlds); the real `graph_inspect` executor; no model."""

from __future__ import annotations

import json
import shutil
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.domain.models import DocStatus
from tests.conftest import FIXTURES_DIR
from tests.test_m14_0_baseline_controls import OWNER
from tests.test_m14_graph_tool import Harness

S = DocStatus
STATUS_SETS = {
    "approved": frozenset({S.approved}),
    "approved+draft": frozenset({S.approved, S.draft}),
    "approved+in_review": frozenset({S.approved, S.in_review}),
    "approved+deprecated": frozenset({S.approved, S.deprecated}),
    "all": frozenset(S),
}


def _admitted(allowed: frozenset[DocStatus]) -> list[str]:
    out = {"verified"}
    if allowed & {S.draft, S.in_review}:
        out.add("declared_unapproved")
    if S.deprecated in allowed:
        out.add("historical")
    return sorted(out)


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Harness]:
    root = tmp_path_factory.mktemp("mut-status") / "knowledge"
    shutil.copytree(FIXTURES_DIR, root)
    h = Harness(root, tmp_path_factory.mktemp("idx") / "s.sqlite3", {}, m14=True)
    yield h
    h.close()


CALLS = {
    "entity neighbors": {"operation": "neighbors", "graph": "entity", "entity_id": "ent:system:SYS-CAT"},
    "entity path": {
        "operation": "path",
        "graph": "entity",
        "entity_id": "ent:system:SYS-ARIS",
        "target_entity_id": "ent:system:SYS-CAT",
        "mode": "connected",
    },
    "document neighbors": {"operation": "neighbors", "graph": "document", "document_id": "DEMO-INT-001"},
    "document path": {
        "operation": "path",
        "graph": "document",
        "document_id": "DEMO-INT-001",
        "target_id": "DEMO-SRC-007",
    },
}


def _labels(payload: dict[str, Any]) -> set[str]:
    edges = list(payload.get("edges") or [])
    edges += [e for p in payload.get("paths") or [] for e in p.get("edges") or []]
    edges += [e for f in payload.get("derived_flows") or [] for e in f.get("edges") or []]
    return {str(e.get("eligibility")) for e in edges} | {
        str(f.get("eligibility")) for f in payload.get("derived_flows") or []
    }


@pytest.mark.parametrize("call", sorted(CALLS))
@pytest.mark.parametrize("statuses", sorted(STATUS_SETS))
def test_the_fact_states_exactly_the_eligibility_the_readers_statuses_admit(
    demo: Harness, call: str, statuses: str
) -> None:
    allowed = STATUS_SETS[statuses]
    expected = _admitted(allowed)
    result = demo.call(OWNER, {**CALLS[call], "include_unapproved": True}, allowed=allowed)
    assert result.outcome == "ok" and result.fact is not None, result.payload
    # what the reader sees under «Применённые фильтры» of the server fact: never a wider admission than requested
    assert result.fact.effective_filters["eligibility"] == expected, result.fact.effective_filters
    assert _labels(result.payload) <= set(expected), _labels(result.payload)
    # without `include_unapproved` the walk is the confirmed graph only, whatever the statuses
    strict = demo.call(OWNER, CALLS[call], allowed=allowed)
    assert strict.fact is not None and strict.fact.effective_filters["eligibility"] == ["verified"]
    assert _labels(strict.payload) <= {"verified"}


# --- two worlds: a declaration of a left-out status never shapes the edges -------------------------------------------
def _doc(doc_id: str, status: str, doc_type: str, front: str) -> str:
    return (
        textwrap.dedent(
            f"""\
            ---
            id: {doc_id}
            title: "Документ {doc_id}"
            type: {doc_type}
            status: {status}
            owner: demo-test
            version: "1.0"
            synthetic: true
            reviewed_at: 2026-12-10
            updated_at: 2026-12-10
            tags: [тест]
            summary: "Синтетический документ {doc_id}."
            """
        )
        + front
        + f"---\n\n# Документ {doc_id}\n\nСинтетический документ мутационной кампании M14.1.\n"
    )


def _world(root: Path, docs: dict[str, str]) -> Path:
    root.mkdir(parents=True)
    for doc_id, text in docs.items():
        (root / f"{doc_id}.md").write_text(text, encoding="utf-8")
    return root


SYS_OLD = 'entities:\n  - key: SYS-OLD\n    kind: system\n    name: "Старая система"\n'
ENTITY_WORLD = {
    "MUT-INT-001": _doc(
        "MUT-INT-001",
        "approved",
        "integration",
        'entities:\n  - key: INT-X\n    kind: integration\n    name: "Выгрузка X"\n'
        "entity_relations:\n  - subject: INT-X\n    predicate: reads_from\n    object: SYS-OLD\n",
    ),
    "MUT-OLD-001": _doc("MUT-OLD-001", "deprecated", "source", SYS_OLD),
}
LEFT_OUT_DRAFT = ("MUT-DRF-001", _doc("MUT-DRF-001", "draft", "source", SYS_OLD))


def _edges(payload: dict[str, Any]) -> list[tuple[Any, ...]]:
    return sorted(
        (e["edge_id"], e["from"], e["to"], e["eligibility"], tuple(e["declared_in"]), tuple(e["revisions"]))
        for e in payload.get("edges") or []
    )


def test_an_entity_edge_whose_end_a_left_out_draft_also_declares_is_the_edge_of_the_world_without_it(
    tmp_path: Path,
) -> None:
    """The reader includes deprecated documents, not drafts. SYS-OLD is declared by a deprecated document — and by a
    draft the reader left out. The edge INT-X reads_from SYS-OLD stands on the deprecated end: `historical`, as in the
    world without the draft; the left-out draft neither hides it nor relabels it."""
    allowed = STATUS_SETS["approved+deprecated"]
    args = {
        "operation": "neighbors",
        "graph": "entity",
        "entity_id": "ent:integration:INT-X",
        "include_unapproved": True,
    }
    with_draft = Harness(
        _world(tmp_path / "r", {**ENTITY_WORLD, LEFT_OUT_DRAFT[0]: LEFT_OUT_DRAFT[1]}),
        tmp_path / "r.sqlite3",
        {},
        m14=True,
    )
    without = Harness(_world(tmp_path / "n", dict(ENTITY_WORLD)), tmp_path / "n.sqlite3", {}, m14=True)
    try:
        reference = without.call(OWNER, args, allowed=allowed)
        assert [e[3] for e in _edges(reference.payload)] == ["historical"]  # the world without the draft
        got = with_draft.call(OWNER, args, allowed=allowed)
        assert _edges(got.payload) == _edges(reference.payload)
        assert got.payload["total_edges"] == reference.payload["total_edges"]
        assert got.payload["truncation"] == reference.payload["truncation"]
    finally:
        with_draft.close()
        without.close()


DOC_WORLD = {
    "MUT-DOC-A": _doc("MUT-DOC-A", "approved", "source", ""),
    "MUT-DOC-B": _doc("MUT-DOC-B", "approved", "integration", "relations:\n  depends_on: [MUT-DOC-A]\n"),
}
LEFT_OUT_REVIEW = (
    "MUT-DOC-R",
    _doc("MUT-DOC-R", "in_review", "integration", "relations:\n  depends_on: [MUT-DOC-A]\n"),
)


def test_a_document_edge_declared_in_a_left_out_status_is_absent_as_in_the_world_without_it(
    tmp_path: Path,
) -> None:
    """The reader includes drafts but not documents in review: the in-review MUT-DOC-R's `depends_on` is labelled
    `declared_unapproved` — an admitted label — yet its declaration is in a status the reader left out, so the
    neighbourhood of MUT-DOC-A is the one of the world without MUT-DOC-R."""
    allowed = STATUS_SETS["approved+draft"]
    args = {
        "operation": "neighbors",
        "graph": "document",
        "document_id": "MUT-DOC-A",
        "include_unapproved": True,
    }
    with_review = Harness(
        _world(tmp_path / "r", {**DOC_WORLD, LEFT_OUT_REVIEW[0]: LEFT_OUT_REVIEW[1]}),
        tmp_path / "r.sqlite3",
        {},
        m14=True,
    )
    without = Harness(_world(tmp_path / "n", dict(DOC_WORLD)), tmp_path / "n.sqlite3", {}, m14=True)
    try:
        reference = without.call(OWNER, args, allowed=allowed)
        assert [e[0] for e in _edges(reference.payload)] == ["edge:MUT-DOC-B:depends_on:MUT-DOC-A"]
        got = with_review.call(OWNER, args, allowed=allowed)
        assert _edges(got.payload) == _edges(reference.payload)
        assert got.payload["total_edges"] == reference.payload["total_edges"]
        assert got.payload["truncation"] == reference.payload["truncation"]
    finally:
        with_review.close()
        without.close()


def test_a_left_out_draft_never_changes_the_name_of_an_admitted_entity(tmp_path: Path) -> None:
    allowed = STATUS_SETS["approved+deprecated"]
    args = {
        "operation": "neighbors",
        "graph": "entity",
        "entity_id": "ent:integration:INT-X",
        "include_unapproved": True,
    }
    with_draft = Harness(
        _world(tmp_path / "r", {**ENTITY_WORLD, LEFT_OUT_DRAFT[0]: LEFT_OUT_DRAFT[1]}),
        tmp_path / "r.sqlite3",
        {},
        m14=True,
    )
    without = Harness(_world(tmp_path / "n", dict(ENTITY_WORLD)), tmp_path / "n.sqlite3", {}, m14=True)
    try:
        got, reference = (
            with_draft.call(OWNER, args, allowed=allowed),
            without.call(OWNER, args, allowed=allowed),
        )
        assert got.fact is not None and reference.fact is not None
        assert [i.title for i in got.fact.items] == [i.title for i in reference.fact.items]
        assert got.payload["nodes"] == reference.payload["nodes"]
    finally:
        with_draft.close()
        without.close()


def test_the_admitted_declaration_that_names_an_entity_is_the_one_the_fact_depends_on(tmp_path: Path) -> None:
    """A left-out draft gives SYS-OLD another name and outranks the deprecated declaration: the reader sees the
    deprecated declaration's name, never the draft's, and the fact depends on the document that gave the shown name
    (a change to it withholds the fact), never on the left-out draft."""
    allowed = STATUS_SETS["approved+deprecated"]
    renamed = 'entities:\n  - key: SYS-OLD\n    kind: system\n    name: "Имя из черновика"\n'
    world = {**ENTITY_WORLD, "MUT-DRF-001": _doc("MUT-DRF-001", "draft", "source", renamed)}
    h = Harness(_world(tmp_path / "w", world), tmp_path / "w.sqlite3", {}, m14=True)
    try:
        got = h.call(
            OWNER,
            {
                "operation": "neighbors",
                "graph": "entity",
                "entity_id": "ent:integration:INT-X",
                "include_unapproved": True,
            },
            allowed=allowed,
        )
        assert got.fact is not None
        shown = json.dumps(got.payload, ensure_ascii=False) + " ".join(i.title for i in got.fact.items)
        assert "Старая система" in shown
        assert "Имя из черновика" not in shown
        assert "MUT-OLD-001" in got.fact.named_by
        assert "MUT-DRF-001" not in got.fact.named_by
    finally:
        h.close()
