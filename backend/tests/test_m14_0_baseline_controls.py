"""M14.0 «Discovery & Baseline»: frozen control tests (docs/m14/01_MASTER_TASK.md §3 item 5 — «неизменяемые
контрольные тесты, в том числе графовые отрицательные примеры»).

Requirement ids: T-xx — docs/m14/05_TEST_MATRIX.md; «03 <ID>» — a row of docs/m14/03_AUDIT_PREVENTION.md §2 (§3 for
the graph risks); G1–G5 — docs/m14/01_MASTER_TASK.md §4; NC-xx and D-xx — the graph negative controls and the
package-vs-code discrepancies of the M14.0 graph map (R1 §7, §8); C3 — the R4 audit matrix class «invented or
misattributed provenance».

Two kinds of tests:

1. INVARIANTS (plain tests). They hold on the release code (`eb04832`) and must keep holding through M14: typed
   edges only from declarations, a WikiLink is a `references` edge, no transitive or derived edge is stored, a path
   keeps every edge in its declared direction, the entity graph keeps the storage arrow of `reads_from` /
   `writes_to`, an M10 hypothesis is never an edge, a hidden document reaches no graph of that reader, draft and
   deprecated facts stay out of the default view and the default answer path.
2. BASELINE GAPS (`xfail(strict=True, raises=AssertionError)`). The behaviour M14 must reach, asserted only through
   functions that exist today; no M14 API is assumed. A gap fails on its `assert`; a broken precondition is
   `require(...)` — a plain error, never a silent xfail. An XPASS fails the run: whoever closes a gap removes the
   marker in the same change (TD-AUD-02R: only with the owner's confirmation, 03 AUD-02).

Expected values come from the fixtures, the audit evidence (`reports/m13.1/…`) and the M14.0 measurements, never from
the code under test; never change one to make the code pass. Offline: no model, no network (conftest blocks sockets).
The synthetic corpora (`fixtures/knowledge`, `fixtures/m13_1_relations/knowledge`) are copied to a temporary directory
and never written in place."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import combinations, permutations
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NoReturn, cast

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from app.adapters.ai.base import AnswerComplete, AnswerOptions
from app.adapters.ai.claude_cli import EVIDENCE_MARKER, ClaudeCodeCLIProvider
from app.adapters.knowledge.base import KnowledgeSnapshot
from app.adapters.knowledge.local import LocalKnowledgeRepository
from app.adapters.search.sqlite_fts import SqliteFtsSearchProvider
from app.domain.assistant_tools import validate_call
from app.domain.models import DocStatus, RelationType, UserContext
from app.domain.template_registry import TemplateRegistry
from app.domain.templates import DEFAULT_TEMPLATES_DIR
from app.evaluation.assistant_eval import _ModelCalls
from app.orchestration.claims import claims_of
from app.services.assistant_tools import SystemToolExecutor, ToolContext, ToolResult
from app.services.entity_graph import EntityGraph, EntityGraphService, build_entity_graph
from app.services.graph import (
    CanonicalGraph,
    GraphFilter,
    GraphService,
    build_canonical_graph,
    doc_node_id,
    neighbours,
    shortest_path,
)
from app.services.knowledge import KnowledgeService
from app.services.links import LinkService
from app.services.relationship_discovery.extract import Registry, SourceText, extract_rules
from app.services.template_hub import TemplateHubService
from tests.conftest import FIXTURES_DIR, PROJECT_ROOT
from tests.support.work_identity import ServerSideTestIdentity

RELATIONS = PROJECT_ROOT / "fixtures" / "m13_1_relations" / "knowledge"
OWNER = UserContext(user_id="owner", display_name="Owner")
READER_A = UserContext(user_id="reader-a", display_name="Reader A")
READER_B = UserContext(user_id="reader-b", display_name="Reader B")
# reader-a cannot see the in_review DEMO-GOV-012 (on the owner's shortest path DEMO-PROC-004 → DEMO-GOV-001);
# reader-b cannot see DEMO-INT-001 (the only declaration of the current ARIS → Catalog flow INT-ARIS-CAT)
MAIN_HIDDEN = {"reader-a": frozenset({"DEMO-GOV-012"}), "reader-b": frozenset({"DEMO-INT-001"})}
APPROVED = frozenset({DocStatus.approved})
EVERY_STATUS = frozenset(DocStatus)
TYPED = [r.value for r in RelationType if r is not RelationType.references]
ENTITY_API = "/api/entity-graph"
RD_API = "/api/relationship-discovery"


def require(condition: bool, message: str) -> None:
    """A precondition of a baseline-gap test: a plain error (pytest `Failed`, not an AssertionError), so a broken
    fixture or harness is never mistaken for the known gap (`raises=AssertionError` on every gap)."""
    if not condition:
        _precondition_failed(message)


def _precondition_failed(message: str) -> NoReturn:
    pytest.fail(f"precondition: {message}", pytrace=False)


# --- the reader-scoped services, exactly as the container wires them for the assistant's tools --------------------------
class ScopedRepository:
    """ACL double (as in test_assistant_tools / test_entity_graph_audit_fixes): a real repository hands each reader only
    what the reader may read, so the reader's snapshot is the boundary. `same_version`: a reduced snapshot keeps the
    version of the full one — nothing in the KnowledgeSnapshot contract ties the version to visibility (audit O-01)."""

    def __init__(
        self, inner: LocalKnowledgeRepository, hidden: dict[str, frozenset[str]], *, same_version: bool
    ) -> None:
        self._inner = inner
        self._hidden = hidden
        self._same_version = same_version
        self.source = inner.source

    async def snapshot(self, user: UserContext) -> KnowledgeSnapshot:
        full = await self._inner.snapshot(user)
        hidden = self._hidden.get(user.user_id, frozenset())
        if not hidden:
            return full
        return KnowledgeSnapshot(
            version=full.version if self._same_version else f"{full.version}:{user.user_id}",
            documents={k: d for k, d in full.documents.items() if d.id not in hidden},
            issues=full.issues,
            duplicates=full.duplicates,
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@dataclass
class Tools:
    root: Path
    knowledge: KnowledgeService
    links: LinkService
    graphs: GraphService
    entity_graphs: EntityGraphService
    executor: SystemToolExecutor
    templates: Callable[[], dict[str, tuple[str, int]]]
    close: Callable[[], None]

    def snapshot(self, reader: UserContext) -> KnowledgeSnapshot:
        return asyncio.run(self.knowledge.snapshot(reader))

    def path_of(self, doc_id: str) -> Path:
        doc = self.snapshot(OWNER).get(doc_id)
        assert doc is not None, doc_id
        return self.root / doc.path

    def call(
        self,
        reader: UserContext,
        tool: str,
        args: dict[str, Any],
        *,
        statuses: frozenset[DocStatus] = APPROVED,
        pinned: KnowledgeSnapshot | None = None,
    ) -> ToolResult:
        ctx = ToolContext(user=reader, allowed_statuses=statuses, pinned=pinned)
        name, parsed = validate_call(tool, args, self.executor.available(ctx))
        return asyncio.run(self.executor.execute(ctx, name, parsed, fact_ref="F1", cid_start=1))


def _tools(
    root: Path, index: Path, hidden: dict[str, frozenset[str]], *, same_version: bool = False
) -> Tools:
    inner = LocalKnowledgeRepository(root, max_document_bytes=2_000_000, refresh_seconds=0.0)
    search = SqliteFtsSearchProvider(index)
    repository = ScopedRepository(inner, hidden, same_version=same_version)
    knowledge = KnowledgeService(cast(Any, repository), search, review_stale_days=180)
    registry = TemplateRegistry(DEFAULT_TEMPLATES_DIR, ":memory:")
    knowledge.template_registry_label = lambda: registry.label
    authoring = SimpleNamespace(registry=registry, store=SimpleNamespace(list_rows=lambda *a: []))
    links = LinkService(knowledge)
    graphs = GraphService(knowledge, registry.graph_entries)
    executor = SystemToolExecutor(
        knowledge=knowledge,
        links=links,
        graph=graphs,
        templates=TemplateHubService(cast(Any, authoring), knowledge),
    )

    def close() -> None:
        search.close()
        registry.close()

    return Tools(
        root, knowledge, links, graphs, EntityGraphService(knowledge), executor, registry.graph_entries, close
    )


@pytest.fixture(scope="module")
def kb(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Tools]:
    """The 83-document synthetic base (`fixtures/knowledge`), copied once for the module."""
    base = tmp_path_factory.mktemp("m14-0-kb")
    shutil.copytree(FIXTURES_DIR, base / "knowledge")
    tools = _tools(base / "knowledge", base / "search.sqlite3", MAIN_HIDDEN)
    yield tools
    tools.close()


@pytest.fixture(scope="module")
def doc_graph(kb: Tools) -> CanonicalGraph:
    return build_canonical_graph(kb.snapshot(OWNER), "g-m14-0")


@pytest.fixture(scope="module")
def entity_graph(kb: Tools) -> EntityGraph:
    return build_entity_graph(kb.snapshot(OWNER), "g-m14-0")


@pytest.fixture(scope="module")
def relations_snapshot() -> KnowledgeSnapshot:
    repo = LocalKnowledgeRepository(RELATIONS, max_document_bytes=2_000_000)  # read only
    return asyncio.run(repo.snapshot(OWNER))


@pytest.fixture(scope="module")
def relations_registry(relations_snapshot: KnowledgeSnapshot) -> Registry:
    graph = build_entity_graph(relations_snapshot, "g-r63")
    return Registry.from_graph(graph, document_ids={d.id for d in relations_snapshot.documents.values()})


def _doc_id(node_id: str) -> str:
    return node_id.removeprefix("doc:")


def _between(graph: CanonicalGraph, a: str, b: str) -> list[tuple[str, str, str, tuple[str, ...]]]:
    """Every edge between two documents, either direction: (declaring document, type, target, provenance)."""
    pair = {doc_node_id(a), doc_node_id(b)}
    return sorted(
        (e.declared_in or "", e.type, _doc_id(e.target), e.provenance)
        for e in graph.edges
        if {e.source, e.target} == pair
    )


def _body_line(path: Path, needle: str) -> int:
    """1-based line of the Markdown body (after the front matter) that holds `needle` (as in R6.3)."""
    body = path.read_text(encoding="utf-8").split("\n---\n", 1)[1].lstrip("\n")
    return next(i for i, line in enumerate(body.splitlines(), 1) if needle in line)


def _names(text: str, doc_id: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9-]){re.escape(doc_id)}(?![A-Za-z0-9-])", text) is not None


def _rows(result: ToolResult, key: str = "edges") -> list[tuple[str, str, str, str]]:
    return [(r["from"], r["relation"], r["to"], r.get("declared_in") or "") for r in result.payload[key]]


def _dump(result: ToolResult) -> str:
    return json.dumps(result.payload, ensure_ascii=False) + (
        result.fact.model_dump_json() if result.fact is not None else ""
    )


def _world_without(tmp_path: Path, kb: Tools, doc_id: str) -> KnowledgeSnapshot:
    """The differential world: the same base in which `doc_id` never existed (its file is absent)."""
    root = tmp_path / f"without-{doc_id}"
    shutil.copytree(FIXTURES_DIR, root)
    (root / kb.path_of(doc_id).relative_to(kb.root)).unlink()
    return asyncio.run(LocalKnowledgeRepository(root, max_document_bytes=2_000_000).snapshot(OWNER))


def _graph_shape(graph: CanonicalGraph) -> tuple[set[Any], set[Any], set[str]]:
    return (
        {(n.id, n.revision, n.status) for n in graph.nodes.values()},
        {(e.id, e.revision, e.provenance, e.verified) for e in graph.edges},
        {e.id for e in graph.dangling},
    )


# ======================================================================================================================
# 1. INVARIANTS — hold today, must keep holding through M14
# ======================================================================================================================

# independent oracle of the declared document graph: PyYAML + one expression, never the application's record parser
WIKILINK_RE = re.compile(
    r"\[\[([A-Za-z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)+)(?:#[^\]|\n]*)?(?:\|[^\]\n]*)?\]\]"
)
# a document names another one in its text (or summary) and declares no relation to it (measured on the fixtures)
PLAIN_MENTIONS = [
    ("DEMO-GOV-001", "DEMO-INT-001"),
    ("DEMO-GOV-001", "DEMO-INT-017"),
    ("DEMO-GOV-001", "DEMO-INT-018"),
    ("DEMO-GOV-011", "DEMO-GOV-009"),
    ("DEMO-INT-002", "DEMO-INT-003"),
    ("DEMO-ADR-003", "DEMO-INT-002"),
]


def _declared_in_files(root: Path) -> tuple[set[tuple[str, str, str]], dict[str, str]]:
    triples: set[tuple[str, str, str]] = set()
    texts: dict[str, str] = {}
    for path in sorted(root.rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        _, front, body = text.split("---\n", 2)
        meta = yaml.safe_load(front)
        source = str(meta["id"])
        texts[source] = text
        typed: set[str] = set()
        for relation, targets in (meta.get("relations") or {}).items():
            for target in [targets] if isinstance(targets, str) else targets:
                typed.add(str(target).lower())
                triples.add((source, str(relation), str(target)))
        triples |= {
            (source, "references", str(t))
            for t in meta.get("related_ids") or []
            if str(t).lower() not in typed
        }
        triples |= {
            (source, "references", t) for t in WIKILINK_RE.findall(body) if t.lower() != source.lower()
        }
    canonical = {doc_id.lower(): doc_id for doc_id in texts}
    return {(s, r, canonical.get(t.lower(), t)) for s, r, t in triples}, texts


def test_the_document_graph_holds_exactly_what_the_files_declare(
    kb: Tools, doc_graph: CanonicalGraph
) -> None:
    """G1, G2 («no edge from assumptions»), 03 §3 semantic errors, T08, T29; R1 §6.1; fixtures/knowledge (83 docs).

    Every edge is a `relations.<type>` entry, a `related_ids` entry (a `references` unless a typed relation names the
    same target) or a `[[ID]]` WikiLink of the body — 326 edges, 0 dangling (R1 §6.1). A document that only NAMES
    another in its text (PLAIN_MENTIONS) has no edge to it; two documents of which neither names the other are never
    connected. Mutant: any edge inferred from text, a model or a transitive closure."""
    declared, texts = _declared_in_files(kb.root)
    assert len(texts) == 83 and len(declared) == 326
    assert doc_graph.dangling == []
    assert {(e.declared_in, e.type, _doc_id(e.target)) for e in doc_graph.edges} == declared
    for source, mentioned in PLAIN_MENTIONS:
        assert _names(texts[source], mentioned), (source, mentioned)
        assert not [e for e in _between(doc_graph, source, mentioned) if e[0] == source], (source, mentioned)
    connected = {frozenset((e.declared_in, _doc_id(e.target))) for e in doc_graph.edges}
    silent = [
        (a, b)
        for a, b in combinations(sorted(texts), 2)
        if not _names(texts[a], b) and not _names(texts[b], a)
    ]
    assert silent and not [pair for pair in silent if frozenset(pair) in connected]


def test_nc01_a_wikilink_alone_is_a_reference_never_a_dependency(
    kb: Tools, doc_graph: CanonicalGraph
) -> None:
    """T08; R1 NC-01; R3 control G1; 03 §3 «WikiLink≠dependency». DEMO-GOV-001 links «[[DEMO-INT-013]] (`approved`) —
    инкрементальная загрузка каждые 6 ч» and declares no typed relation to DEMO-INT-013 (nor the reverse).

    The canonical graph has ONE `references` edge with the body line as provenance; `graph_inspect links` reports it as
    an inline reference with the «not a confirmed dependency» note; asking for typed relations only returns nothing
    between the two. Mutant: a WikiLink stored as `depends_on`; a relations filter ignored."""
    line = _body_line(kb.path_of("DEMO-GOV-001"), "[[DEMO-INT-013]]")
    assert _between(doc_graph, "DEMO-GOV-001", "DEMO-INT-013") == [
        ("DEMO-GOV-001", "references", "DEMO-INT-013", (f"body:{line}",))
    ]
    out = kb.call(
        OWNER,
        "graph_inspect",
        {"operation": "links", "document_id": "DEMO-GOV-001", "direction": "out", "limit": 50},
    )
    assert out.payload["total"] <= 50
    assert [
        (r["relation"], r["declared_via"], r["lines"])
        for r in out.payload["links"]
        if r["to"] == "DEMO-INT-013"
    ] == [("references", ["inline"], [line])]
    assert "не подтверждённая зависимость" in out.payload["note"]
    for doc_id, direction, other, end in (
        ("DEMO-GOV-001", "out", "DEMO-INT-013", "to"),
        ("DEMO-INT-013", "in", "DEMO-GOV-001", "from"),
    ):
        typed = kb.call(
            OWNER,
            "graph_inspect",
            {
                "operation": "links",
                "document_id": doc_id,
                "direction": direction,
                "relations": TYPED,
                "limit": 50,
            },
        )
        assert other not in {r[end] for r in typed.payload["links"]}


def test_nc02_a_typed_dependency_and_a_wikilink_on_one_pair_keep_separate_evidence(
    kb: Tools, doc_graph: CanonicalGraph
) -> None:
    """T08, T25; R1 NC-02. DEMO-INT-002 declares `relations.depends_on: DEMO-INT-001` AND links [[DEMO-INT-001]] in its
    body; DEMO-INT-001 lists DEMO-INT-002 in `related_ids`.

    Three edges, each with its own provenance: the dependency is backed by the front matter, never by the WikiLink
    line; the WikiLink stays a `references` edge; the reverse `related_ids` is a reference from DEMO-INT-001.
    Mutant: merging the two edges of one pair, or attributing the dependency to the body line."""
    line = _body_line(kb.path_of("DEMO-INT-002"), "[[DEMO-INT-001")
    assert _between(doc_graph, "DEMO-INT-002", "DEMO-INT-001") == [
        ("DEMO-INT-001", "references", "DEMO-INT-002", ("related_ids",)),
        ("DEMO-INT-002", "depends_on", "DEMO-INT-001", ("relations.depends_on",)),
        ("DEMO-INT-002", "references", "DEMO-INT-001", (f"body:{line}",)),
    ]
    out = kb.call(
        OWNER,
        "graph_inspect",
        {"operation": "links", "document_id": "DEMO-INT-002", "direction": "out", "limit": 50},
    )
    assert sorted(
        (r["relation"], r["declared_via"]) for r in out.payload["links"] if r["to"] == "DEMO-INT-001"
    ) == [("depends_on", ["typed"]), ("references", ["inline"])]


@pytest.mark.parametrize(
    ("chain", "mentioned_only"),
    [
        (("DEMO-PROC-002", "DEMO-INT-016", "DEMO-GOV-009"), False),
        (("DEMO-GOV-011", "DEMO-GOV-001", "DEMO-GOV-009"), True),  # GOV-011 names GOV-009 in its text only
    ],
    ids=["proc002-int016-gov009", "gov011-gov001-gov009"],
)
def test_nc06_a_dependency_chain_is_a_path_never_a_stored_transitive_edge(
    kb: Tools, doc_graph: CanonicalGraph, chain: tuple[str, str, str], mentioned_only: bool
) -> None:
    """T09; R1 NC-06; R3 control G3; 01 §5 «Производный факт в ответе — не новое сохранённое ребро». A depends_on B
    depends_on C, each declared by its own document.

    The directed `depends_on` path is A→B→C with each edge's own `declared_in`; there is no A–C edge in either
    direction, the one-hop neighbourhood of A does not contain C, and `graph_inspect path` returns the two declared
    rows. Mutant: a transitive closure in `build_canonical_graph`."""
    a, b, c = chain
    dep = GraphFilter(relations=frozenset({"depends_on"}))
    path = shortest_path(doc_graph, doc_node_id(a), doc_node_id(c), directed=True, flt=dep)
    assert path is not None
    assert [(e.declared_in, e.type, _doc_id(e.target)) for e in path] == [
        (a, "depends_on", b),
        (b, "depends_on", c),
    ]
    assert _between(doc_graph, a, c) == []
    near = neighbours(doc_graph, doc_node_id(a), depth=1, direction="out", flt=dep)
    assert near is not None and doc_node_id(c) not in {n.id for n in near.nodes}
    tool = kb.call(
        OWNER,
        "graph_inspect",
        {"operation": "path", "document_id": a, "target_id": c, "relations": ["depends_on"]},
    )
    assert tool.payload["path_found"] is True
    assert _rows(tool) == [(a, "depends_on", b, a), (b, "depends_on", c, b)]
    # a plain mention of C in A's text is still no edge
    assert _names(kb.path_of(a).read_text(encoding="utf-8"), c) is mentioned_only


# the documents of the ARIS → Catalog flow and their neighbours: every path between them, both orders
FLOW_DOCS = ("DEMO-SRC-002", "DEMO-SRC-007", "DEMO-INT-001", "DEMO-INT-018", "DEMO-INT-003", "DEMO-GOV-001")


def test_nc04_a_path_returns_every_edge_in_its_declared_direction(
    kb: Tools, doc_graph: CanonicalGraph
) -> None:
    """T07, T10; R1 NC-04; R3 control G4; 03 §3 «обратное направление». DEMO-SRC-007 (Data Catalog) → DEMO-SRC-002
    (ARIS); DEMO-INT-001 consumes DEMO-SRC-002 and produces DEMO-SRC-007.

    The tool's (undirected, ≤ 4) path is [INT-001 produces SRC-007, INT-001 consumes SRC-002]: walked against the
    first edge, yet reported as declared — never «Catalog supplies ARIS». The directed path starts with a `references`
    hop (SRC-007 → INT-001), not a flow. On every path between the flow documents no row is re-oriented by the
    traversal (`from` is the declaring document). Mutant: rows written in traversal order."""
    tool = kb.call(
        OWNER,
        "graph_inspect",
        {"operation": "path", "document_id": "DEMO-SRC-007", "target_id": "DEMO-SRC-002"},
    )
    assert tool.payload["path_found"] is True
    assert _rows(tool) == [
        ("DEMO-INT-001", "produces", "DEMO-SRC-007", "DEMO-INT-001"),
        ("DEMO-INT-001", "consumes", "DEMO-SRC-002", "DEMO-INT-001"),
    ]
    directed = shortest_path(
        doc_graph, doc_node_id("DEMO-SRC-007"), doc_node_id("DEMO-SRC-002"), directed=True
    )
    assert directed is not None
    assert [(e.declared_in, e.type, _doc_id(e.target)) for e in directed] == [
        ("DEMO-SRC-007", "references", "DEMO-INT-001"),
        ("DEMO-INT-001", "consumes", "DEMO-SRC-002"),
    ]
    for a, b in permutations(FLOW_DOCS, 2):
        rows = _rows(kb.call(OWNER, "graph_inspect", {"operation": "path", "document_id": a, "target_id": b}))
        assert rows and all(source == declared_in for source, _rel, _target, declared_in in rows), (
            a,
            b,
            rows,
        )


# every entity relation the YAML of fixtures/knowledge declares (R1 §6.1: 11 relations, 6 declaring documents)
ENTITY_RELATIONS = {
    # declared only by the draft DEMO-INT-017
    ("ent:constraint:RULE-ARIS-HOURLY", "applies_to", "ent:integration:INT-ARIS-CAT", "declared"),
    ("ent:constraint:RULE-ARIS-VALIDATION", "applies_to", "ent:dataset:DATASET-PROCESS-OVERVIEW", "verified"),
    ("ent:constraint:RULE-ARIS-VALIDATION", "applies_to", "ent:integration:INT-ARIS-CAT", "verified"),
    ("ent:dataset:DATASET-PROCESS-OVERVIEW", "has_attribute", "ent:attribute:ATTR-PROCESS-ID", "verified"),
    (
        "ent:dataset:DATASET-PROCESS-OVERVIEW",
        "represents",
        "ent:business_entity:BE-BUSINESS-PROCESS",
        "verified",
    ),
    ("ent:integration:INT-ARIS-CAT", "reads_from", "ent:system:SYS-ARIS", "verified"),  # DEMO-INT-001
    ("ent:integration:INT-ARIS-CAT", "writes_to", "ent:system:SYS-CAT", "verified"),  # DEMO-INT-001
    ("ent:integration:INT-ARIS-NIGHTLY", "reads_from", "ent:system:SYS-ARIS", "deprecated"),  # DEMO-INT-018
    ("ent:integration:INT-ARIS-NIGHTLY", "writes_to", "ent:system:SYS-CAT", "deprecated"),  # DEMO-INT-018
    ("ent:integration:INT-CATIA-CAT", "reads_from", "ent:system:SYS-CATIA", "verified"),  # DEMO-INT-004
    ("ent:integration:INT-CATIA-CAT", "writes_to", "ent:system:SYS-CAT", "verified"),  # DEMO-INT-004
}


def test_nc03_entity_reads_from_and_writes_to_keep_the_declared_storage_arrow(
    kb: Tools, entity_graph: EntityGraph
) -> None:
    """T06, T10; R1 NC-03 and §4; R3 control G7; 01 §3 item 3 («Не предполагать, что любой путь ориентирован по
    потоку»). `ent:integration:INT-ARIS-CAT` reads_from `ent:system:SYS-ARIS`, writes_to `ent:system:SYS-CAT` (quote in
    DEMO-INT-001 `entity_relations[0..1]`); same shape for INT-CATIA-CAT (DEMO-INT-004) and the deprecated
    INT-ARIS-NIGHTLY (DEMO-INT-018).

    The projection holds exactly the 11 declared relations. Both flow predicates are stored integration → system as
    declared (data flows S → I → T only as a reading of two edges): the reversed triples do not exist, no system has
    an outgoing edge and no system–system edge is materialised. The evidence quote is the verbatim span of the
    declaring body. Mutant: swapping subject/object of `reads_from`; storing a derived S → T flow."""
    assert {
        (r.subject_id, r.predicate, r.object_id, r.status) for r in entity_graph.relations
    } == ENTITY_RELATIONS
    kinds = {ent.id: ent.kind for ent in entity_graph.entities.values()}
    flows = [r for r in entity_graph.relations if r.predicate in ("reads_from", "writes_to")]
    assert len(flows) == 6
    for rel in flows:
        assert kinds[rel.subject_id] == "integration" and kinds[rel.object_id] in {"system", "dataset"}
        assert entity_graph.relation(rel.object_id, rel.predicate, rel.subject_id) is None
    systems = [i for i, kind in kinds.items() if kind == "system"]
    assert len(systems) == 3 and all(not entity_graph.out_adj.get(s) for s in systems)
    assert not [r for r in entity_graph.relations if kinds[r.subject_id] == kinds[r.object_id] == "system"]
    reads = entity_graph.relation("ent:integration:INT-ARIS-CAT", "reads_from", "ent:system:SYS-ARIS")
    assert reads is not None
    (evidence,) = reads.evidence
    body = kb.snapshot(OWNER).get("DEMO-INT-001")
    assert body is not None and (evidence.document_id, evidence.field) == (
        "DEMO-INT-001",
        "entity_relations[0]",
    )
    assert evidence.start_offset is not None and evidence.end_offset is not None
    assert body.body[evidence.start_offset : evidence.end_offset] == evidence.excerpt
    assert evidence.excerpt is not None and "только читает ARIS" in evidence.excerpt


def test_m10_hypotheses_never_become_edges_of_either_graph(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    """T11, T53 («Гипотеза не становится ребром до утверждения»), T20/T21 (NC-14); 01 §5 (no automatic acceptance of
    M10 hypotheses); R1 §2. fixtures/m13_1_relations/knowledge, SYN-RTEN-001: «Интеграция INT-RELA-DEMO пишет в датасет
    DATASET-RELA-DEMO …», the negation «INT-RELJ-DEMO не пишет …», the condition «Если окно обслуживания открыто, …».

    Through the real API: a rules run stores candidates (the negation is none of them); a person accepts one, checks
    the promotion and submits it — an ordinary UPDATE draft. Neither the document graph nor the entity graph changes
    (same edges, same projection fingerprint, still no entity relation): a hypothesis becomes an edge only after
    review, merge and sync. Mutant: projecting stored candidates or an unmerged draft into a graph."""
    root = tmp_path / "m10" / "knowledge"
    shutil.copytree(RELATIONS, root)
    client = client_factory(local_knowledge_dir=root, work_seed_demo=False)

    def edges() -> Any:
        response = client.get("/api/graph/overview", params={"limit": 200})
        assert response.status_code == 200, response.text
        return sorted((e["source"], e["type"], e["target"]) for e in response.json()["edges"])

    def projection() -> tuple[str, list[int]]:
        response = client.get(f"{ENTITY_API}/entities", params={"status": "all", "limit": 100})
        assert response.status_code == 200, response.text
        page = response.json()
        return page["fingerprint"], [item["degree"] for item in page["items"]]

    before_edges, before_projection = edges(), projection()
    assert before_projection[1] and set(before_projection[1]) == {0}  # entities declared, no entity relation
    started = client.post(f"{RD_API}/runs", json={"mode": "rules", "document_ids": ["SYN-RTEN-001"]})
    assert started.status_code == 202, started.text
    deadline = time.monotonic() + 20
    while client.get(f"{RD_API}/runs/{started.json()['id']}").json()["state"] in ("queued", "running"):
        assert time.monotonic() < deadline, "run did not finish"
        time.sleep(0.05)
    found = client.get(f"{RD_API}/candidates", params={"document_id": "SYN-RTEN-001"}).json()["items"]
    triples = {(c["subject"]["label"], c["predicate"], c["object"]["label"]): c for c in found}
    assert ("INT-RELA-DEMO", "writes_to", "DATASET-RELA-DEMO") in triples
    # «не пишет» is negative evidence, never a candidate
    assert not [t for t in triples if t[0] == "INT-RELJ-DEMO"]
    cand = triples[("INT-RELA-DEMO", "writes_to", "DATASET-RELA-DEMO")]
    accepted = client.post(
        f"{RD_API}/candidates/{cand['id']}/review",
        json={
            "action": "accept",
            "expected_source_revision": cand["source_revision"],
            "expected_revision": cand["revision"],
        },
    )
    assert accepted.status_code == 200, accepted.text
    plan = client.post(f"{RD_API}/candidates/preview-promotion", json={"candidate_ids": [cand["id"]]})
    assert plan.status_code == 200, plan.text
    submitted = client.post(
        f"{RD_API}/candidates/submit",
        json={
            "candidate_ids": [cand["id"]],
            "client_request_id": "m14-0-hypothesis-01",
            "preview_fingerprint": plan.json()["fingerprint"],
        },
    )
    assert submitted.status_code == 200, submitted.text
    (proposal,) = submitted.json()["proposals"]
    assert client.get(f"/api/drafts/{proposal['id']}").json()["operation"] == "update"
    assert edges() == before_edges and projection() == before_projection


def test_nc10_a_hidden_document_reaches_no_graph_path_or_entity_graph_of_that_reader(
    kb: Tools, tmp_path: Path
) -> None:
    """T04, T33, T36; R1 NC-10; R3 control G5; 01 G3 («не раскрывать факт существования скрытого объекта …»).
    (a) reader-a cannot see DEMO-GOV-012 (in_review) — on the owner's shortest path DEMO-PROC-004 → DEMO-GOV-001.
    (b) reader-b cannot see DEMO-INT-001 — the only declaration of INT-ARIS-CAT.

    No `graph_inspect` operation of reader-a names the hidden id or title; the hidden id answers like an unknown one;
    reader-a's whole document graph equals the graph of a world in which the file never existed. reader-b's entity
    projection equals the projection of the world without DEMO-INT-001 (no entity, relation, evidence or diagnostic
    of it) and only the deprecated NIGHTLY flow reads from ARIS — still deprecated. Readers alternate, so a cached
    projection is never served across visibility. Mutant: dropping `visible()` / the reader scope of the caches."""
    hidden = kb.snapshot(OWNER).get("DEMO-GOV-012")
    assert hidden is not None
    owner_path = kb.call(
        OWNER,
        "graph_inspect",
        {"operation": "path", "document_id": "DEMO-PROC-004", "target_id": "DEMO-GOV-001"},
    )
    assert "DEMO-GOV-012" in {row[2] for row in _rows(owner_path)}  # the control has teeth
    for args in (
        {"operation": "path", "document_id": "DEMO-PROC-004", "target_id": "DEMO-GOV-001"},
        {"operation": "neighbours", "document_id": "DEMO-PROC-004", "depth": 2, "limit": 50},
        {"operation": "neighbours", "document_id": "DEMO-GOV-001", "depth": 2, "limit": 50},
        {"operation": "links", "document_id": "DEMO-GOV-001", "direction": "both", "limit": 50},
        {"operation": "links", "document_id": "DEMO-PROC-004", "direction": "both", "limit": 50},
    ):
        dump = _dump(kb.call(READER_A, "graph_inspect", args))
        assert "DEMO-GOV-012" not in dump and hidden.title not in dump, args
    probes = [
        kb.call(READER_A, "graph_inspect", {"operation": "links", "document_id": doc_id})
        for doc_id in ("DEMO-GOV-012", "DEMO-GOV-999")
    ]
    assert probes[0].outcome == probes[1].outcome == "not_found" and probes[0].payload == probes[1].payload
    reader_graph = asyncio.run(kb.graphs.graph(READER_A))
    world = build_canonical_graph(_world_without(tmp_path, kb, "DEMO-GOV-012"), "w", kb.templates())
    assert _graph_shape(reader_graph) == _graph_shape(world)

    owner_projection = asyncio.run(kb.entity_graphs.graph(OWNER))
    reader_projection = asyncio.run(kb.entity_graphs.graph(READER_B))
    assert asyncio.run(kb.entity_graphs.graph(OWNER)).fingerprint() == owner_projection.fingerprint()
    assert "ent:integration:INT-ARIS-CAT" in owner_projection.entities
    assert "ent:integration:INT-ARIS-CAT" not in reader_projection.entities
    assert "DEMO-INT-001" not in reader_projection.documents
    assert not [e for r in reader_projection.relations for e in r.evidence if e.document_id == "DEMO-INT-001"]
    assert not [
        d
        for d in reader_projection.diagnostics
        if d.document_id == "DEMO-INT-001" or "DEMO-INT-001" in d.sources
    ]
    assert {
        (r.subject_id, r.predicate, r.status)
        for r in reader_projection.relations
        if r.object_id == "ent:system:SYS-ARIS"
    } == {("ent:integration:INT-ARIS-NIGHTLY", "reads_from", "deprecated")}
    world_projection = build_entity_graph(_world_without(tmp_path, kb, "DEMO-INT-001"), "w")
    assert reader_projection.fingerprint() == world_projection.fingerprint()


def _as_reader(client: TestClient, hidden: dict[str, frozenset[str]]) -> ServerSideTestIdentity:
    """The API's identity and the reader's snapshot (as in test_entity_graph_audit_fixes `_readers`): a reader sees the
    snapshot without its hidden documents under the same version and generation."""
    container = client.app.state.container  # type: ignore[attr-defined]
    original = container.knowledge.snapshot

    async def scoped(user: UserContext) -> KnowledgeSnapshot:
        full: KnowledgeSnapshot = await original(user)
        gone = hidden.get(user.user_id, frozenset())
        if not gone:
            return full
        return KnowledgeSnapshot(
            version=full.version,
            documents={k: d for k, d in full.documents.items() if d.id not in gone},
            issues=full.issues,
            duplicates=full.duplicates,
        )

    container.knowledge.snapshot = scoped
    identity = ServerSideTestIdentity()
    container.identity = identity
    return identity


def _api(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _error(response: httpx.Response) -> dict[str, Any]:
    """An error body without its per-request id: a hidden and an unknown id must answer the same."""
    return {k: v for k, v in response.json().items() if k != "request_id"}


def _path_edges(body: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    return [(e["source"], e["predicate"], e["target"], e["status"]) for e in body["edges"]]


def test_nc07_nc09_nc10_draft_and_deprecated_entity_facts_are_never_the_default_or_current_flow(
    client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    """T11, T15, T04; R1 NC-07, NC-09, NC-10(b); R3 control G8; AGENTS.md «Status is eligibility, not a score».
    `ent:constraint:RULE-ARIS-HOURLY` is declared only by the draft DEMO-INT-017; `ent:integration:INT-ARIS-NIGHTLY`
    only by the deprecated DEMO-INT-018 (superseded by DEMO-INT-001).

    Default view (verified): neither entity is listed or readable (404 like an unknown id), the only rule applied to
    INT-ARIS-CAT is RULE-ARIS-VALIDATION, and the path SYS-ARIS → SYS-CAT runs through the verified INT-ARIS-CAT.
    `status=all` shows them with their own status. With DEMO-INT-001 hidden (reader-b) the default path does not
    exist — the deprecated nightly flow is never presented as the current one — and `status=all` shows it as
    deprecated on every edge. Mutant: `status_of` → verified for a draft; dropping the status filter of `_View`."""
    client = client_factory(local_knowledge_dir=full_workspace, work_seed_demo=False)
    identity = _as_reader(client, {"reader-b": frozenset({"DEMO-INT-001"})})
    identity.current = OWNER
    listed = {i["id"]: i["status"] for i in _api(client, f"{ENTITY_API}/entities", limit=100)["items"]}
    assert set(listed.values()) == {"verified"} and len(listed) == 9
    unknown = client.get(f"{ENTITY_API}/entities/ent:constraint:RULE-ARIS-NOPE")
    for draft_or_old in ("ent:constraint:RULE-ARIS-HOURLY", "ent:integration:INT-ARIS-NIGHTLY"):
        assert draft_or_old not in listed
        response = client.get(f"{ENTITY_API}/entities/{draft_or_old}")
        assert response.status_code == unknown.status_code == 404 and _error(response) == _error(unknown)
    everything = {
        i["id"]: i["status"] for i in _api(client, f"{ENTITY_API}/entities", status="all", limit=100)["items"]
    }
    assert everything["ent:constraint:RULE-ARIS-HOURLY"] == "declared"
    assert everything["ent:integration:INT-ARIS-NIGHTLY"] == "deprecated"
    detail = _api(client, f"{ENTITY_API}/entities/ent:integration:INT-ARIS-CAT")
    assert {
        (r["predicate"], r["other"]["id"], r["status"]) for r in detail["relations"] if r["direction"] == "in"
    } == {("applies_to", "ent:constraint:RULE-ARIS-VALIDATION", "verified")}
    route = {"source": "ent:system:SYS-ARIS", "target": "ent:system:SYS-CAT"}
    current = _api(client, f"{ENTITY_API}/path", **route)
    assert current["found"] is True and _path_edges(current) == [
        ("ent:integration:INT-ARIS-CAT", "reads_from", "ent:system:SYS-ARIS", "verified"),
        ("ent:integration:INT-ARIS-CAT", "writes_to", "ent:system:SYS-CAT", "verified"),
    ]

    identity.current = READER_B
    assert _api(client, f"{ENTITY_API}/path", **route)["found"] is False
    historical = _api(client, f"{ENTITY_API}/path", status="all", **route)
    assert historical["found"] is True and _path_edges(historical) == [
        ("ent:integration:INT-ARIS-NIGHTLY", "reads_from", "ent:system:SYS-ARIS", "deprecated"),
        ("ent:integration:INT-ARIS-NIGHTLY", "writes_to", "ent:system:SYS-CAT", "deprecated"),
    ]
    hidden_detail = client.get(
        f"{ENTITY_API}/entities/ent:integration:INT-ARIS-CAT", params={"status": "all"}
    )
    assert hidden_detail.status_code == 404 and _error(hidden_detail) == _error(unknown)
    dump = "".join(
        client.get(f"{ENTITY_API}/{p}").text for p in ("entities?status=all&limit=100", "diagnostics")
    ) + json.dumps(historical, ensure_ascii=False)
    assert "DEMO-INT-001" not in dump and "ARIS → Catalog: обзор потока (демо)" not in dump


# the wording of each non-approved document of fixtures/knowledge, as a reader would ask about it
UNAPPROVED_SUBJECTS = {
    "DEMO-INT-017": "ежечасное обновление ARIS проект",  # draft
    "DEMO-INT-018": "ночная полная выгрузка ARIS",  # deprecated
    "DEMO-GOV-012": "",  # in_review: its own title, filled in below
    "SEM-PROC-OLD-001": "",  # deprecated: its own title
}
ASK_UNAPPROVED = (
    "Планируется ли ежечасное обновление ARIS?",  # DEMO-INT-017 (draft) is the only document that plans it
    "Как работала ночная полная выгрузка ARIS в 03:00?",  # DEMO-INT-018 (deprecated) describes it
)


def test_the_default_answer_path_never_uses_a_draft_in_review_or_deprecated_document(
    kb: Tools, client_factory: Callable[..., TestClient], full_workspace: Path
) -> None:
    """T11, T15, T19; AGENTS.md «Draft / in_review / deprecated content never answers by default»; DEF-M13-001
    (03 C3). DEMO-INT-017 (draft), DEMO-INT-018 (deprecated), DEMO-GOV-012 (in_review), SEM-PROC-OLD-001 (deprecated).

    Asked in their own words, `knowledge_search` with the default eligibility (approved) returns no passage of them —
    although the same search with every status finds them (the control has teeth) — and reading one is refused as
    `not_eligible`. The ordinary `/api/assistant/ask` (mock provider) cites only approved documents. Mutant: widening
    the default `allowed_statuses`."""
    snapshot = kb.snapshot(OWNER)
    for doc_id, words in UNAPPROVED_SUBJECTS.items():
        doc = snapshot.get(doc_id)
        assert doc is not None and doc.status is not DocStatus.approved
        query = words or doc.title
        every = kb.call(
            OWNER, "knowledge_search", {"operation": "search", "query": query}, statuses=EVERY_STATUS
        )
        assert doc_id in {p.document_id for p in every.passages}, (doc_id, query)
        default = kb.call(OWNER, "knowledge_search", {"operation": "search", "query": query})
        assert {p.status for p in default.passages} <= {DocStatus.approved}, (doc_id, query)
        assert doc_id not in {p.document_id for p in default.passages}
        read = kb.call(OWNER, "knowledge_search", {"operation": "read", "document_id": doc_id})
        assert (read.outcome, read.error_code, read.passages) == ("denied", "not_eligible", [])
    client = client_factory(local_knowledge_dir=full_workspace, work_seed_demo=False)
    for question in ASK_UNAPPROVED:
        response = client.post("/api/assistant/ask", json={"question": question})
        assert response.status_code == 200, response.text
        cited = {c["document_id"]: c["status"] for c in response.json()["citations"]}
        assert set(cited.values()) <= {"approved"} and not set(cited) & set(UNAPPROVED_SUBJECTS), (
            question,
            cited,
        )


def test_nc11_nc12_nc13_entity_resolution_never_guesses(
    entity_graph: EntityGraph, relations_snapshot: KnowledgeSnapshot
) -> None:
    """T02, T03, T05; R1 NC-11, NC-12, NC-13; 01 G1 («разрешать неоднозначности без угадывания»).
    fixtures/m13_1_relations SYN-RTEN-001 declares two datasets named «Витрина REL»; fixtures/knowledge has no «STAGE»;
    «поток ARIS» is a prefix of the alias «поток ARIS в каталог» (INT-ARIS-CAT) and near the deprecated nightly flow.

    `EntityGraph.resolve` (the projection's rule, the M14 «resolve» reuse point): two equal labels are `ambiguous` with
    both ids and none picked; an unknown label is `unknown` and invents nothing; a key, a name or an alias (any case)
    resolves to one stable id; a near label resolves to nothing rather than to the deprecated flow."""
    relations = build_entity_graph(relations_snapshot, "g-r63")
    assert relations.resolve("Витрина REL") == (
        "ambiguous",
        ["ent:dataset:DATASET-RELP-DEMO", "ent:dataset:DATASET-RELQ-DEMO"],
    )
    count = len(entity_graph.entities)
    assert entity_graph.resolve("STAGE") == ("unknown", []) and len(entity_graph.entities) == count == 11
    assert entity_graph.resolve("поток ARIS") == ("unknown", [])
    for label, entity in (
        ("SYS-ARIS", "ent:system:SYS-ARIS"),
        ("sys-aris", "ent:system:SYS-ARIS"),
        ("Data Catalog", "ent:system:SYS-CAT"),
        ("catalog", "ent:system:SYS-CAT"),
        ("поток ARIS в каталог", "ent:integration:INT-ARIS-CAT"),
        ("process_id", "ent:attribute:ATTR-PROCESS-ID"),
    ):
        assert entity_graph.resolve(label) == ("resolved", [entity]), label


# the neighbours of the TD-AUD-02R forms that keep their subject today, and the owner's exclusion
# (reports/m13.1/release/evidence/aud02x_integrated.jsonl, aud02m10x_*.jsonl; M13_1_RECHECK_OWNER_DECISIONS.md §2.2)
KEPT_SUBJECT = [
    "По данным мониторинга: SYN-A обновляется ежечасно.",
    "Без расхождений с планом SYN-A обновляется ежечасно.",
    "Как и в прошлом году SYN-A обновляется ежечасно.",
]
KEPT_RELATION = [
    "Смотрите также: интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
    "См.: INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
]
RELM = ("INT-RELM-DEMO", "writes_to", "DATASET-RELM-DEMO")


def _m10(sentence: str, registry: Registry) -> list[tuple[str, str, str]]:
    source = SourceText(
        document_id="SYN-X-1", revision="r", status="approved", title="t", body=f"## Потоки\n\n{sentence}\n"
    )
    return sorted(
        (c.subject.label, c.predicate, c.object.label) for c in extract_rules(source, registry).candidates
    )


def test_td_aud02r_no_new_loss_of_subject_next_to_the_accepted_forms(relations_registry: Registry) -> None:
    """T23, T24; 03 AUD-02 / TD-AUD-02R («никаких новых потерь»); evidence `aud02x_integrated.jsonl`,
    `aud02m10x_911a668.jsonl`. Sentences next to the 15 accepted forms keep their subject in M13 `claims_of` and their
    relation in M10 `extract_rules`; «Ссылка на SYN-A обновляется ежечасно.» stays without SYN-A as subject (the
    owner: the subject is «ссылка», current behaviour correct)."""
    for sentence in KEPT_SUBJECT:
        assert [(c.subject, c.value) for c in claims_of(sentence)] == [("SYN-A", "hourly")], sentence
    for sentence in KEPT_RELATION:
        assert _m10(sentence, relations_registry) == [RELM], sentence
    assert not [c for c in claims_of("Ссылка на SYN-A обновляется ежечасно.") if c.subject == "SYN-A"]


def _worker(runs: list[str]) -> httpx.MockTransport:
    """The Claude worker's `/v1/run` (NDJSON), counted at the physical boundary; no socket is opened."""
    final = (
        "Ответ по фрагментам.\n"
        + EVIDENCE_MARKER
        + '\n{"confidence": "insufficient_evidence", "citations": []}'
    )

    def handle(request: httpx.Request) -> httpx.Response:
        runs.append(f"{request.method} {request.url.path}")
        return httpx.Response(
            200, text=json.dumps({"type": "result", "text": final}, ensure_ascii=False) + "\n"
        )

    return httpx.MockTransport(handle)


def test_aud03_control_a_single_model_call_is_counted_once() -> None:
    """T42, E21; 03 AUD-03 (the non-nested half). The eval counter (`assistant_eval._ModelCalls`) wraps a Claude CLI
    provider whose worker is a counting transport: one `stream_answer` is one worker run and one counted call. Keeps a
    fix of AUD-03 from dropping the outer count."""
    runs: list[str] = []
    provider = ClaudeCodeCLIProvider(worker_url="http://127.0.0.1:8090", transport=_worker(runs))
    calls = _ModelCalls(provider)

    async def consume() -> list[Any]:
        return [
            e
            async for e in provider.stream_answer("Как часто обновляется SYN-A?", [], AnswerOptions(terms=[]))
        ]

    events = asyncio.run(consume())
    assert isinstance(events[-1], AnswerComplete)
    assert runs == ["POST /v1/run"] and calls.count == 1


# ======================================================================================================================
# 2. BASELINE GAPS — the behaviour M14 must reach (xfail strict; an XPASS fails the run)
# ======================================================================================================================


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="M14 baseline gap D-11 / C3 (T11): 20 edges declared by draft, in_review or deprecated documents are "
    "reported as verified (graph) and confirmed (graph_inspect)",
)
def test_gap_d11_an_edge_declared_by_an_unapproved_document_is_not_reported_as_confirmed(
    kb: Tools, doc_graph: CanonicalGraph
) -> None:
    """T11; 01 G3 («статус и provenance каждого ребра»); R4 C3 «new: edges of non-approved documents marked verified»,
    probe `draft_edges.py` (20 edges); R1 D-11, NC-08. E.g. DEMO-GOV-012 (in_review) depends_on DEMO-GOV-001,
    DEMO-INT-017 (draft) depends_on DEMO-INT-013, DEMO-INT-018 (deprecated) references DEMO-INT-001.

    Desired (existing fields only): such an edge is not `verified` in the canonical graph and its `graph_inspect`
    row is not `confirmed` — the precedent is M12-G5's `supersedes_confirmed: false` for an unapproved declaration."""
    snapshot = kb.snapshot(OWNER)
    statuses = {d.id: d.status for d in snapshot.documents.values()}
    unapproved = [e for e in doc_graph.edges if statuses[e.declared_in or ""] is not DocStatus.approved]
    require(len(unapproved) == 20, f"R4 probe measured 20 such edges, found {len(unapproved)}")
    links = kb.call(
        OWNER,
        "graph_inspect",
        {"operation": "links", "document_id": "DEMO-GOV-001", "direction": "in", "limit": 50},
    )
    rows = [r for r in links.payload["links"] if r["from"] == "DEMO-GOV-012"]
    require([r["relation"] for r in rows] == ["depends_on"], f"DEMO-GOV-012 → DEMO-GOV-001 rows: {rows}")
    assert [e.id for e in unapproved if e.verified] == []
    assert [r for r in rows if r["confirmed"] is not False] == []


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="M14 baseline gap T31 (01 §6; R1 D-3/D-5): a path search cut by graph_inspect's depth bound (4) is "
    "reported as a plain not-found",
)
def test_gap_t31_a_depth_limited_path_search_is_not_reported_as_plain_not_found(
    kb: Tools, doc_graph: CanonicalGraph
) -> None:
    """T31; 01 §6 («Нельзя выдавать графовый сбой за „связей не существует“»); R1 D-3, D-5; R4 new observation
    «специалист не видит усечения». DEMO-ADR-005 → DEMO-GOV-004: approved documents 5 declared edges apart (within the
    graph's own bound of 6); the tool searches 4.

    Desired (existing fields only): the tool either finds the path or marks its fact `truncated` — and a search that
    exhausted the graph (DEMO-INT-001 → DEMO-GOV-001 over `supersedes` only) stays an untruncated not-found."""
    full = shortest_path(doc_graph, doc_node_id("DEMO-ADR-005"), doc_node_id("DEMO-GOV-004"), max_depth=6)
    require(full is not None and len(full) == 5, f"the measured 5-edge path: {full}")
    cut = kb.call(
        OWNER,
        "graph_inspect",
        {"operation": "path", "document_id": "DEMO-ADR-005", "target_id": "DEMO-GOV-004"},
    )
    require(cut.outcome == "ok" and cut.fact is not None, f"tool outcome {cut.outcome}")
    assert cut.fact is not None and (cut.payload["path_found"] is True or cut.fact.truncated is True)
    exhausted = kb.call(
        OWNER,
        "graph_inspect",
        {
            "operation": "path",
            "document_id": "DEMO-INT-001",
            "target_id": "DEMO-GOV-001",
            "relations": ["supersedes"],
        },
    )
    assert exhausted.fact is not None
    assert exhausted.payload["path_found"] is False and exhausted.fact.truncated is False


R_INT, R_SRC, R_GLO, R_DS = "SYN-RINT-001", "SYN-RSRC-001", "SYN-RGLO-001", "SYN-RDS-001"


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="M14 baseline gap D-6 (02 §2; T14, T32): graph_inspect links/path read the current snapshot, not the "
    "workflow's pinned one",
)
def test_gap_d6_graph_tools_answer_from_the_pinned_workflow_snapshot(tmp_path: Path) -> None:
    """T14, T32, T33; docs/m14/02 §2 (one pinned snapshot, «не брать несогласованный graph(user)»); R1 D-6; R2 §3.1.
    fixtures/m13_1_relations copy: a workflow pins its snapshot, then SYN-RGLO-001 gains «[[SYN-RSRC-001]]».

    Desired (existing API: `ToolContext.pinned`, `LinkService.links_in`, `build_canonical_graph`): with the pinned
    snapshot, `graph_inspect links` equals the links of that snapshot and `path` equals its shortest path (≤ 4) — the
    new edge, absent from the pinned snapshot, appears in neither."""
    root = tmp_path / "knowledge"
    shutil.copytree(RELATIONS, root)
    tools = _tools(root, tmp_path / "search.sqlite3", {})
    try:
        pinned = tools.snapshot(OWNER)
        glo = root / f"{R_GLO}.md"
        glo.write_text(glo.read_text(encoding="utf-8") + f"\nСм. также [[{R_SRC}]].\n", encoding="utf-8")
        current = tools.snapshot(OWNER)
        expected = tools.links.links_in(pinned, R_GLO)
        moved = tools.links.links_in(current, R_GLO)
        require(
            expected is not None and moved is not None and current.version != pinned.version, "two snapshots"
        )
        assert expected is not None and moved is not None
        require(
            R_SRC in {o.target.document_id for o in moved.outgoing}
            and R_SRC not in {o.target.document_id for o in expected.outgoing},
            "the edit adds one outgoing link",
        )
        links = tools.call(
            OWNER,
            "graph_inspect",
            {"operation": "links", "document_id": R_GLO, "direction": "out"},
            pinned=pinned,
        )
        assert {(r["relation"], r["to"]) for r in links.payload["links"]} == {
            (o.relation, o.target.document_id) for o in expected.outgoing
        }
        chain = shortest_path(
            build_canonical_graph(pinned, "pinned"), doc_node_id(R_GLO), doc_node_id(R_SRC), max_depth=4
        )
        require(chain is not None, "the pinned snapshot connects the two documents")
        path = tools.call(
            OWNER,
            "graph_inspect",
            {"operation": "path", "document_id": R_GLO, "target_id": R_SRC},
            pinned=pinned,
        )
        assert [(r[0], r[1], r[2]) for r in _rows(path)] == [
            (_doc_id(e.source), e.type, _doc_id(e.target)) for e in chain or []
        ]
    finally:
        tools.close()


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="M14 baseline gap D-9 (02 §2; T36): LinkService caches its backlink index per snapshot version, so one "
    "reader's backlinks depend on which reader filled the cache first",
)
def test_gap_d9_a_readers_backlinks_never_depend_on_which_reader_filled_the_cache(tmp_path: Path) -> None:
    """T36 («Кэш/права не смешиваются»); docs/m14/02 §2 (the cache key carries the reader scope); R1 D-9, R4 C5.
    fixtures/m13_1_relations copy: SYN-RGLO-001 is referenced by SYN-RINT-001 (WikiLink) and mapped to by SYN-RDS-001;
    reader-a cannot see SYN-RINT-001 and gets a snapshot under the same version (the O-01 double).

    Desired: after reader-a asked first, the owner's backlinks of SYN-RGLO-001 are still exactly the declared ones
    (no leak exists today — reader-a never sees SYN-RINT-001 — the defect is the owner's incomplete answer)."""
    root = tmp_path / "knowledge"
    shutil.copytree(RELATIONS, root)
    tools = _tools(root, tmp_path / "search.sqlite3", {"reader-a": frozenset({R_INT})}, same_version=True)
    try:
        require(
            tools.snapshot(READER_A).version == tools.snapshot(OWNER).version,
            "one version, different visibility",
        )
        args = {"operation": "links", "document_id": R_GLO, "direction": "in"}
        first = tools.call(READER_A, "graph_inspect", args)
        require(R_INT not in _dump(first), "reader-a never sees the hidden source")
        owner = tools.call(OWNER, "graph_inspect", args)
        assert {(r["from"], r["relation"]) for r in owner.payload["links"]} == {
            (R_INT, "references"),
            (R_DS, "maps_to"),
        }
    finally:
        tools.close()


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="M14 baseline gap AUD-03 (T42, E21; 01 G5): the eval counter counts answer() and the nested "
    "stream_answer() of one worker run twice",
)
def test_gap_aud03_the_eval_counts_one_worker_run_once() -> None:
    """T42, E21; 03 AUD-03 (open, P3; «123 по счётчику против 82 запусков worker»); 01 G5 («Исправить счётчик … прежде
    чем использовать его как evidence»); R3 §1.4. `assistant_eval._ModelCalls` wraps every public coroutine of the
    provider; `ClaudeCodeCLIProvider.answer()` iterates `self.stream_answer()` — the wrapped one.

    Desired: one `answer()` = one physical `POST /v1/run` = one counted call (R3 §1.4 fix 1: count only the outermost
    public call). The worker is a counting `httpx.MockTransport`; no socket, no model."""
    runs: list[str] = []
    provider = ClaudeCodeCLIProvider(worker_url="http://127.0.0.1:8090", transport=_worker(runs))
    calls = _ModelCalls(provider)
    answer = asyncio.run(provider.answer("Как часто обновляется SYN-A?", [], AnswerOptions(terms=[])))
    require(runs == ["POST /v1/run"], f"physical runs: {runs}")
    require(answer.confidence == "insufficient_evidence", f"parsed answer: {answer.confidence}")
    assert calls.count == len(runs)


# TD-AUD-02R (P2, accepted by the owner 2026-12-08, fix P-8 deferred): the 15 forms of
# reports/m13.1/audit/M13_1_RECHECK_OWNER_DECISIONS.md §2.1 — `1db00b6` attributed («SYN-A», hourly), `eb04832` loses
# the subject (release/evidence/aud02x_integrated.jsonl)
TD_AUD_02R_FORMS = [
    "Противоречий нет: SYN-A обновляется ежечасно.",
    "См.: SYN-A обновляется ежечасно.",
    "See also: SYN-A is refreshed hourly.",
    "Согласно регламенту: SYN-A обновляется ежечасно.",
    "Смотрите также: SYN-A обновляется ежечасно.",
    "Смотрите также — SYN-A обновляется ежечасно.",
    "Отличается от прошлой версии: SYN-A обновляется ежечасно.",
    "Заменяет ручную выгрузку: SYN-A обновляется ежечасно.",
    "Вместо этого SYN-A обновляется ежечасно.",
    "Взамен этого SYN-A обновляется ежечасно.",
    "В отличие от других SYN-A обновляется ежечасно.",
    "В отличие от прошлого года SYN-A обновляется ежечасно.",
    "Unlike others SYN-A is refreshed hourly.",
    "Instead of that SYN-A is refreshed hourly.",
    "Без противоречий SYN-A обновляется ежечасно.",
]
# the same forms in M10 (§2.2): `1db00b6` found the relation, `eb04832` none (aud02m10x_*.jsonl)
TD_AUD_02R_M10 = [
    "Вместо этого интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
    "Unlike others INT-RELM-DEMO writes into dataset DATASET-RELM-DEMO.",
]
TD_AUD_02R_REASON = (
    "M14 baseline gap TD-AUD-02R (P2, accepted 2026-12-08; T23): an unambiguous one-ID sentence loses its subject; "
    "close only with the owner's confirmation (03 AUD-02)"
)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=TD_AUD_02R_REASON)
@pytest.mark.parametrize("sentence", TD_AUD_02R_FORMS)
def test_gap_td_aud02r_m13_claims_keep_the_subject_of_an_unambiguous_sentence(sentence: str) -> None:
    """T23; 03 AUD-02 / TD-AUD-02R («замороженные 15 … форм»); M13_1_RECHECK_OWNER_DECISIONS.md §2.1. Desired: the
    `1db00b6` attribution («SYN-A», hourly) through M13 `claims_of` (M12 `_claims` shares the rule, private)."""
    assert [(c.subject, c.value) for c in claims_of(sentence)] == [("SYN-A", "hourly")]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=TD_AUD_02R_REASON)
@pytest.mark.parametrize("sentence", TD_AUD_02R_M10)
def test_gap_td_aud02r_m10_rules_keep_the_relation_of_an_unambiguous_sentence(
    sentence: str, relations_registry: Registry
) -> None:
    """T23, T24; TD-AUD-02R in M10 (§2.2), registry of fixtures/m13_1_relations. Desired: the `1db00b6` candidate
    INT-RELM-DEMO writes_to DATASET-RELM-DEMO through M10 `extract_rules`."""
    assert _m10(sentence, relations_registry) == [RELM]
