"""M14 graph_inspect operations through the real executor on the 83-document synthetic base (fixtures/knowledge).

The synthetic entity graph: ARIS —(INT-ARIS-CAT)→ Data Catalog and CATIA —(INT-CATIA-CAT)→ Data Catalog, declared by
approved documents; the deprecated nightly ARIS export (INT-ARIS-NIGHTLY, DEMO-INT-018). reader-b cannot see
DEMO-INT-001, the only declaration of INT-ARIS-CAT. Checks: T04, T06, T11, T12, T31-in-tool, T33 (a reader who lost
access sees exactly the world without the document), flag off ≡ M13 (operation refused, description byte-identical).
"""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.adapters.knowledge.local import LocalKnowledgeRepository
from app.adapters.search.sqlite_fts import SqliteFtsSearchProvider
from app.domain.assistant_tools import GRAPH_INSPECT_M14_DESCRIPTION, TOOL_DESCRIPTIONS, validate_call
from app.domain.models import DocStatus, UserContext
from app.domain.template_registry import TemplateRegistry
from app.domain.templates import DEFAULT_TEMPLATES_DIR
from app.services import graph_ops as ops
from app.services.assistant_tools import SystemToolExecutor, ToolContext, ToolResult
from app.services.entity_graph import EntityGraphService
from app.services.graph import GraphService
from app.services.knowledge import KnowledgeService
from app.services.links import LinkService
from app.services.template_hub import TemplateHubService
from tests.conftest import FIXTURES_DIR
from tests.test_m14_0_baseline_controls import MAIN_HIDDEN, OWNER, READER_B, ScopedRepository

CAT, ARIS, CATIA = "ent:system:SYS-CAT", "ent:system:SYS-ARIS", "ent:system:SYS-CATIA"
INT_ARIS = "ent:integration:INT-ARIS-CAT"
APPROVED = frozenset({DocStatus.approved})


class Harness:
    def __init__(self, root: Path, index: Path, hidden: dict[str, frozenset[str]], *, m14: bool) -> None:
        inner = LocalKnowledgeRepository(root, max_document_bytes=2_000_000, refresh_seconds=0.0)
        self.search = SqliteFtsSearchProvider(index)
        repository = ScopedRepository(inner, hidden, same_version=False)
        self.knowledge = KnowledgeService(cast(Any, repository), self.search, review_stale_days=180)
        self.registry = TemplateRegistry(DEFAULT_TEMPLATES_DIR, ":memory:")
        self.knowledge.template_registry_label = lambda: self.registry.label  # type: ignore[method-assign]
        authoring = SimpleNamespace(registry=self.registry, store=SimpleNamespace(list_rows=lambda *a: []))
        self.executor = SystemToolExecutor(
            knowledge=self.knowledge,
            links=LinkService(self.knowledge),
            graph=GraphService(self.knowledge, self.registry.graph_entries),
            templates=TemplateHubService(cast(Any, authoring), self.knowledge),
            entity_graph=EntityGraphService(self.knowledge) if m14 else None,
            m14=m14,
        )

    def call(
        self, reader: UserContext, args: dict[str, Any], allowed: frozenset[DocStatus] = APPROVED
    ) -> ToolResult:
        ctx = ToolContext(user=reader, allowed_statuses=allowed)
        name, parsed = validate_call("graph_inspect", args, self.executor.available(ctx))
        return asyncio.run(self.executor.execute(ctx, name, parsed, fact_ref="F1", cid_start=1))

    def close(self) -> None:
        self.search.close()
        self.registry.close()


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("m14-tool") / "knowledge"
    shutil.copytree(FIXTURES_DIR, root)
    return root


@pytest.fixture(scope="module")
def m14(base: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Harness]:
    h = Harness(base, tmp_path_factory.mktemp("idx") / "s.sqlite3", MAIN_HIDDEN, m14=True)
    yield h
    h.close()


def _flows(result: ToolResult) -> set[tuple[str, str, str, str]]:
    return {(f["from"], f["via"], f["to"], f["eligibility"]) for f in result.payload["derived_flows"]}


def test_resolve_names_aliases_and_unknown(m14: Harness) -> None:
    for label in ("Catalog", "data catalog", "SYS-CAT"):
        found = m14.call(OWNER, {"operation": "resolve", "graph": "entity", "label": label})
        assert found.payload["status"] == "resolved" and found.payload["candidates"][0]["entity_id"] == CAT, (
            label
        )
    missing = m14.call(OWNER, {"operation": "resolve", "graph": "entity", "label": "SYS-NOWHERE"})
    assert missing.payload["status"] == "unknown" and missing.payload["candidates"] == []


def test_t06_who_sends_data_into_the_catalog_is_two_derived_flows(m14: Harness) -> None:
    hood = m14.call(OWNER, {"operation": "neighbors", "graph": "entity", "entity_id": CAT})
    assert _flows(hood) == {
        (ARIS, INT_ARIS, CAT, "verified"),
        (CATIA, "ent:integration:INT-CATIA-CAT", CAT, "verified"),
    }
    flow = next(f for f in hood.payload["derived_flows"] if f["via"] == INT_ARIS)
    reads, writes = flow["edges"]
    # the stored arrow of reads_from is INT → ARIS; the data goes ARIS → INT; both directions are in the row
    assert (reads["from"], reads["to"]) == (INT_ARIS, ARIS) and reads["flow"] == {
        "from": ARIS,
        "to": INT_ARIS,
    }
    assert writes["flow"] == {"from": INT_ARIS, "to": CAT}
    assert reads["declared_in"] == ["DEMO-INT-001"] and reads["revisions"]  # provenance of each edge (T12)


def test_t11_the_deprecated_nightly_export_joins_only_on_request_and_labelled(m14: Harness) -> None:
    loose = m14.call(
        OWNER,
        {"operation": "neighbors", "graph": "entity", "entity_id": CAT, "include_unapproved": True},
        allowed=frozenset(
            {DocStatus.approved, DocStatus.deprecated}
        ),  # the reader included deprecated documents
    )
    assert (ARIS, "ent:integration:INT-ARIS-NIGHTLY", CAT, "historical") in _flows(loose)


def test_a_flow_path_walks_with_the_data(m14: Harness) -> None:
    forward = m14.call(
        OWNER,
        {"operation": "path", "graph": "entity", "entity_id": ARIS, "target_entity_id": CAT, "mode": "flow"},
    )
    assert forward.payload["status"] == "found" and forward.payload["paths"][0]["confirmed"] is True
    assert [e["predicate"] for e in forward.payload["paths"][0]["edges"]] == ["reads_from", "writes_to"]
    backward = m14.call(
        OWNER,
        {"operation": "path", "graph": "entity", "entity_id": CAT, "target_entity_id": ARIS, "mode": "flow"},
    )
    assert (
        backward.payload["status"] == "not_found"
        and backward.fact is not None
        and not backward.fact.truncated
    )


def test_entity_documents_and_evidence_lookup(m14: Harness) -> None:
    docs = m14.call(OWNER, {"operation": "entity_documents", "graph": "entity", "entity_id": INT_ARIS})
    roles = {r["document_id"]: r["roles"] for r in docs.payload["documents"]}
    assert "declares" in roles["DEMO-INT-001"]
    rel = f"rel:{INT_ARIS}>reads_from>{ARIS}"
    ev = m14.call(OWNER, {"operation": "evidence_lookup", "graph": "entity", "item_id": rel})
    assert ev.outcome == "ok" and ev.payload["evidence"][0]["document_id"] == "DEMO-INT-001"


def _adr_to_gov_path(harness: Harness) -> dict[str, Any]:
    return dict(
        harness.call(
            OWNER, {"operation": "path", "document_id": "DEMO-ADR-005", "target_id": "DEMO-GOV-004"}
        ).payload
    )


def test_document_graph_path_in_m14_reports_eligibility_and_bounds(m14: Harness) -> None:
    """5 declared edges apart: within the M14 length bound of 6 (M13's tool stopped at 4) — the path IS found, every
    shown path has the shortest length and only verified edges, at most `paths` of them are shown and a cut list says it
    was cut. (Strengthened by the M14.1 independent pass: `found` or `not_found_within_bounds` used to pass.)"""
    found = _adr_to_gov_path(m14)
    assert found["status"] == "found" and found["path_found"] is True
    paths = found["paths"]
    assert 0 < len(paths) <= ops.DEFAULT_CAPS.paths
    assert {len(p["edges"]) for p in paths} == {5}
    assert all(e["eligibility"] == "verified" for p in paths for e in p["edges"])
    assert found["total_paths"] >= len(paths)
    if found["total_paths"] > len(paths):
        assert found["truncation"]["truncated"] and "path_count_limit" in found["truncation"]["reasons"]


def test_mutation_control_the_m13_length_bound_does_not_reach_the_target(
    m14: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control (M14.1 independent pass): the M14 path bounded at M13's 4 steps — the strengthened test above fails."""
    real = ops.paths_between
    monkeypatch.setattr(ops, "paths_between", lambda *a, **k: real(*a, **{**k, "max_length": 4}))
    assert _adr_to_gov_path(m14)["status"] == "not_found_within_bounds"


def test_t04_t33_a_reader_who_lost_the_declaration_sees_the_world_without_it(
    m14: Harness, base: Path, tmp_path: Path
) -> None:
    """reader-b cannot see DEMO-INT-001: every answer equals the answer on a base WITHOUT that file — no id, title,
    count or flow of it leaks through resolve, neighbors, paths or evidence."""
    world = tmp_path / "knowledge"
    shutil.copytree(base, world)
    next(world.rglob("DEMO-INT-001.md")).unlink()
    without = Harness(world, tmp_path / "s.sqlite3", {}, m14=True)
    try:
        calls = [
            {"operation": "resolve", "graph": "entity", "label": "поток ARIS в каталог"},
            {"operation": "neighbors", "graph": "entity", "entity_id": CAT},
            {
                "operation": "path",
                "graph": "entity",
                "entity_id": ARIS,
                "target_entity_id": CAT,
                "mode": "flow",
            },
            {
                "operation": "evidence_lookup",
                "graph": "entity",
                "item_id": f"rel:{INT_ARIS}>reads_from>{ARIS}",
            },
        ]
        for args in calls:
            hidden = m14.call(READER_B, args)
            reference = without.call(OWNER, args)
            assert hidden.outcome == reference.outcome, args
            strip = {"fact_id", "as_of", "generation"}
            a = {k: v for k, v in hidden.payload.items() if k not in strip}
            b = {k: v for k, v in reference.payload.items() if k not in strip}
            assert json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str), (
                args
            )
            assert "DEMO-INT-001" not in json.dumps(hidden.payload, default=str)
    finally:
        without.close()


def test_flag_off_refuses_the_m14_operations_and_keeps_the_m13_description(
    base: Path, tmp_path: Path
) -> None:
    off = Harness(base, tmp_path / "s.sqlite3", {}, m14=False)
    try:
        refused = off.call(OWNER, {"operation": "resolve", "graph": "entity", "label": "Catalog"})
        assert refused.outcome == "invalid" and refused.error_code == "operation_unavailable"
        legacy = off.call(OWNER, {"operation": "links", "document_id": "DEMO-INT-001", "direction": "out"})
        assert legacy.outcome == "ok" and "eligibility" not in json.dumps(legacy.payload)
        assert off.executor.description("graph_inspect") == TOOL_DESCRIPTIONS["graph_inspect"]
    finally:
        off.close()


def test_flag_on_describes_the_m14_operations(m14: Harness) -> None:
    assert m14.executor.description("graph_inspect") == GRAPH_INSPECT_M14_DESCRIPTION
    assert GRAPH_INSPECT_M14_DESCRIPTION.startswith(TOOL_DESCRIPTIONS["graph_inspect"])


def test_mutation_control_a_projection_of_the_full_base_leaks_the_hidden_flow(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Negative control: an entity graph built from the OWNER's snapshot instead of the reader's (the class of a
    visibility-blind cache) is held by the second layer — every declaring document is checked against the reader's own
    snapshot (review P2-5). With that check also removed, reader-b sees the ARIS → Catalog flow of the hidden
    DEMO-INT-001 — the oracle above sees it."""
    leaky = Harness(base, tmp_path / "s.sqlite3", MAIN_HIDDEN, m14=True)
    try:
        original = EntityGraphService.graph_for

        async def owners_projection(self: EntityGraphService, snapshot: Any, generation: str) -> Any:
            full = await leaky.knowledge.snapshot(OWNER)
            return await original(self, full, generation)

        monkeypatch.setattr(EntityGraphService, "graph_for", owners_projection)
        held = leaky.call(READER_B, {"operation": "neighbors", "graph": "entity", "entity_id": CAT})
        assert (ARIS, INT_ARIS, CAT, "verified") not in _flows(held)
        assert "DEMO-INT-001" not in json.dumps(held.payload, default=str)

        unchecked = ops.entity_adjacency
        monkeypatch.setattr(
            ops, "entity_adjacency", lambda graph, **kw: unchecked(graph, **{**kw, "declared_ok": None})
        )
        hood = leaky.call(READER_B, {"operation": "neighbors", "graph": "entity", "entity_id": CAT})
        assert (ARIS, INT_ARIS, CAT, "verified") in _flows(hood)
        assert "DEMO-INT-001" in json.dumps(hood.payload, default=str)
    finally:
        leaky.close()
