"""M13.1 R6.3: typed relations on a separate synthetic corpus (`fixtures/m13_1_relations/knowledge`).

Document level (the knowledge graph the assistant's graph analysis reads, through the real API): an edge is a relation
DECLARED in the front matter — `relations.depends_on / consumes / produces / maps_to` with its type and direction
(from the declaring document), `related_ids` and a WikiLink as `references` (never a typed dependency), every edge with
its provenance (declaring document, field, body line, revision, path). The text never makes an edge: a plain mention,
a negation («не зависит от»), a condition («может читать»), «вместо», «согласно», «противоречит», «instead of»,
«while» — none of them. A relation declared to a missing document is a dangling edge, not an edge.

Entity level (M10 rules on the corpus' `SYN-RTEN-001`): the same constructions keep the mentioned name out of the
candidate (M13.1-CLAIM-ATTRIBUTION, `ba199a0`), a negation is negative evidence, a condition makes the candidate
uncertain (R6.2), an ambiguous name stays unresolved. Synthetic only."""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.records import build_record
from app.domain.models import DocumentRecord
from app.services.entity_graph import build_entity_graph
from app.services.relationship_discovery.extract import Registry, SourceText, extract_rules
from tests.conftest import PROJECT_ROOT
from tests.test_entity_graph import snapshot

CORPUS = PROJECT_ROOT / "fixtures" / "m13_1_relations" / "knowledge"
INT, SRC, SRC2, DS, GLO, STD, ADR, MAP = (
    f"SYN-R{s}"
    for s in ("INT-001", "SRC-001", "SRC-002", "DS-001", "GLO-001", "STD-001", "ADR-001", "MAP-001")
)
# every edge of the corpus: exactly what the front matter and the WikiLinks declare
DECLARED = {
    (INT, "consumes", SRC),
    (INT, "produces", DS),
    (INT, "depends_on", STD),
    (DS, "maps_to", GLO),
    (MAP, "maps_to", DS),
    (INT, "references", ADR),  # related_ids
    (INT, "references", GLO),  # WikiLink
    (ADR, "references", INT),  # related_ids
    (ADR, "references", DS),  # WikiLink
}


@pytest.fixture
def gc(tmp_path: Path, client_factory: Callable[..., TestClient]) -> TestClient:
    root = tmp_path / "r63" / "knowledge"
    shutil.copytree(CORPUS, root)
    return client_factory(local_knowledge_dir=root, work_seed_demo=False)


def _doc(doc_id: str) -> str:
    return f"doc:{doc_id}"


def _triples(edges: list[dict[str, Any]]) -> set[tuple[str, str, str]]:
    return {(e["source"].removeprefix("doc:"), e["type"], e["target"].removeprefix("doc:")) for e in edges}


def _all_edges(client: TestClient) -> list[dict[str, Any]]:
    response = client.get("/api/graph/overview", params={"limit": 500})
    assert response.status_code == 200, response.text
    return list(response.json()["edges"])


def _out(client: TestClient, doc_id: str, direction: str = "out") -> list[dict[str, Any]]:
    response = client.get(f"/api/graph/nodes/{_doc(doc_id)}/neighbors", params={"direction": direction})
    assert response.status_code == 200, response.text
    return [
        e for e in response.json()["edges"] if e[{"out": "source", "in": "target"}[direction]] == _doc(doc_id)
    ]


def _body_line(doc_id: str, needle: str) -> int:
    """1-based line of the Markdown body (after the front matter) that holds `needle`."""
    body = (CORPUS / f"{doc_id}.md").read_text(encoding="utf-8").split("\n---\n", 1)[1].lstrip("\n")
    return next(i for i, line in enumerate(body.splitlines(), 1) if needle in line)


# --- document level: the graph -------------------------------------------------------------------------------------


def test_the_graph_holds_exactly_the_declared_relations(gc: TestClient) -> None:
    """No false dependency: plain mentions, negations, conditions and relation words in the text add no edge."""
    assert _triples(_all_edges(gc)) == DECLARED


def test_a_typed_relation_goes_from_the_declaring_document_with_its_provenance(gc: TestClient) -> None:
    revision = gc.get(f"/api/documents/{INT}").json()["revision"]
    edges = {(e["type"], e["target"].removeprefix("doc:")): e for e in _out(gc, INT)}
    assert set(edges) == {(t, target) for s, t, target in DECLARED if s == INT}
    for (relation, _target), edge in edges.items():
        assert (
            edge["declared_in"] == INT and edge["revision"] == revision and edge["path"].endswith(f"{INT}.md")
        )
        assert (
            edge["verified"] is True and edge["origin"] == "canonical_metadata" and edge["status"] == "active"
        )
        if relation != "references":
            assert edge["field"] == f"relations.{relation}" and edge["provenance"] == [
                f"relations.{relation}"
            ]
    assert edges[("references", ADR)]["provenance"] == ["related_ids"]
    # the subject is the declaring document, the object the target: nothing points back from the source
    assert _out(gc, SRC) == []
    assert _triples(_out(gc, SRC, "in")) == {(INT, "consumes", SRC)}


def test_a_wikilink_is_a_reference_never_a_typed_dependency(gc: TestClient) -> None:
    """The INT text says «Поток зависит от словаря [[SYN-RGLO-001]]»: the edge is `references` from that body line."""
    edges = [e for e in _out(gc, INT) if e["target"] == _doc(GLO)]
    assert [e["type"] for e in edges] == ["references"]
    assert edges[0]["provenance"] == [f"body:{_body_line(INT, '[[SYN-RGLO-001]]')}"]
    adr = [e for e in _out(gc, ADR) if e["target"] == _doc(DS)]
    assert [(e["type"], e["provenance"]) for e in adr] == [
        ("references", [f"body:{_body_line(ADR, '[[SYN-RDS-001]]')}"])
    ]


@pytest.mark.parametrize(
    ("subject", "mentioned", "construction"),
    [
        (INT, SRC2, "«не зависит от», «может читать», «вместо»"),
        (DS, STD, "«согласно»"),
        (DS, ADR, "«противоречит»"),
        (STD, INT, "«instead of», «while»"),
        (STD, DS, "«while»"),
        (GLO, SRC, "plain mention"),
        (MAP, SRC, "plain mention"),
    ],
)
def test_a_name_in_the_text_is_no_relation(
    gc: TestClient, subject: str, mentioned: str, construction: str
) -> None:
    pair = {_doc(subject), _doc(mentioned)}
    assert [
        e for e in _all_edges(gc) if {e["source"], e["target"]} == pair and e["declared_in"] == subject
    ] == [], construction


def test_relations_across_several_documents_form_a_typed_path(gc: TestClient) -> None:
    response = gc.get(
        "/api/graph/path",
        params={"source": _doc(INT), "target": _doc(GLO), "directed": True, "relation": "produces,maps_to"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["found"] is True
    assert [(e["source"], e["type"], e["target"]) for e in body["edges"]] == [
        (_doc(INT), "produces", _doc(DS)),
        (_doc(DS), "maps_to", _doc(GLO)),
    ]
    # against the direction there is no typed path: the source of the records produces nothing
    back = gc.get(
        "/api/graph/path",
        params={"source": _doc(SRC), "target": _doc(DS), "directed": True, "relation": "consumes,produces"},
    )
    assert back.status_code == 200 and back.json()["found"] is False


def test_a_declared_relation_to_a_missing_document_is_dangling_and_a_plain_mention_is_nothing(
    gc: TestClient,
) -> None:
    diagnostics = gc.get("/api/graph/diagnostics").json()
    assert [(e["source"], e["type"], e["target"], e["provenance"]) for e in diagnostics["dangling"]] == [
        (_doc(DS), "depends_on", "doc:SYN-RMISSING-001", ["relations.depends_on"])
    ]
    # SYN-ROLD-001 and SYN-RSTD-002 are only named in the text: no edge, no dangling edge
    named_only = {"doc:SYN-ROLD-001", "doc:SYN-RSTD-002"}
    assert not any({e["source"], e["target"]} & named_only for e in diagnostics["dangling"] + _all_edges(gc))
    assert diagnostics["edges_by_type"] == {
        "consumes": 1,
        "depends_on": 1,
        "maps_to": 2,
        "produces": 1,
        "references": 4,
    }


# --- entity level: M10 rules on the same corpus ----------------------------------------------------------------------


def _records() -> list[DocumentRecord]:
    out = []
    for path in sorted(CORPUS.glob("*.md")):
        raw = path.read_bytes()
        rec = build_record(
            raw,
            path=path.name,
            source="local",
            source_uri_for="local://{id}",
            revision=hashlib.sha256(raw).hexdigest()[:12],
            updated_at=None,
            is_demo=True,
            issues=[],
        )
        assert rec is not None, path.name
        out.append(rec)
    return out


@pytest.fixture(scope="module")
def m10() -> Any:
    records = _records()
    graph = build_entity_graph(snapshot(*records), "g-r63")
    assert graph.relations == []  # the corpus declares entities, no entity relation: candidates are not facts
    registry = Registry.from_graph(graph, document_ids={r.id for r in records})
    doc = next(r for r in records if r.id == "SYN-RTEN-001")
    source = SourceText(
        document_id=doc.id, revision=doc.revision, status=doc.status.value, title=doc.title, body=doc.body
    )
    return extract_rules(source, registry)


def _m10_triples(result: Any) -> dict[tuple[str, str, str], str]:
    return {(c.subject.label, c.predicate, c.object.label): c.certainty for c in result.candidates}


def test_m10_relation_words_keep_the_mentioned_name_out_of_the_candidate(m10: Any) -> None:
    found = _m10_triples(m10)
    assert (
        found[("INT-RELA-DEMO", "writes_to", "DATASET-RELA-DEMO")] == "explicit"
    )  # … вместо DATASET-RELB-DEMO
    assert (
        found[("INT-RELC-DEMO", "writes_to", "DATASET-RELC-DEMO")] == "explicit"
    )  # … противоречит SYS-RELD-DEMO
    assert (
        found[("INT-RELE-DEMO", "writes_to", "DATASET-RELE-DEMO")] == "explicit"
    )  # Согласно SYS-RELE-DEMO, …
    assert (
        found[("INT-RELF-DEMO", "writes_to", "DATASET-RELF-DEMO")] == "explicit"
    )  # … instead of DATASET-RELG-DEMO
    endpoints = {name for s, _p, o in found for name in (s, o)}
    assert not endpoints & {"DATASET-RELB-DEMO", "SYS-RELD-DEMO", "SYS-RELE-DEMO", "DATASET-RELG-DEMO"}


def test_m10_while_separates_the_parts_and_the_condition_stays_conservative(m10: Any) -> None:
    found = _m10_triples(m10)
    # «A may write into B, while C writes into D»: two candidates, no A→D or C→B
    assert found[("INT-RELH-DEMO", "writes_to", "DATASET-RELH-DEMO")] == "uncertain"
    assert (
        found[("INT-RELI-DEMO", "writes_to", "DATASET-RELI-DEMO")] == "uncertain"
    )  # R6.2: the sentence is hedged
    assert ("INT-RELH-DEMO", "writes_to", "DATASET-RELI-DEMO") not in found
    assert ("INT-RELI-DEMO", "writes_to", "DATASET-RELH-DEMO") not in found
    assert found[("INT-RELK-DEMO", "writes_to", "DATASET-RELK-DEMO")] == "uncertain"  # «Если …»


def test_m10_direction_negation_and_ambiguity(m10: Any) -> None:
    found = _m10_triples(m10)
    assert found[("INT-RELM-DEMO", "reads_from", "DATASET-RELM-DEMO")] == "explicit"
    assert ("DATASET-RELM-DEMO", "reads_from", "INT-RELM-DEMO") not in found
    # «не пишет»: negative evidence, never a candidate
    assert not any(s == "INT-RELJ-DEMO" for s, _p, _o in found)
    assert [(n.subject.label, n.object.label) for n in m10.negatives] == [
        ("INT-RELJ-DEMO", "DATASET-RELJ-DEMO")
    ]
    # «Витрина REL» names two declared datasets: the endpoint stays unresolved, no dataset is picked
    [ambiguous] = [c for c in m10.candidates if c.object.label == "Витрина REL"]
    assert ambiguous.object.resolution == "ambiguous" and ambiguous.object.entity_id is None
    assert set(ambiguous.object.candidates) == {
        "ent:dataset:DATASET-RELP-DEMO",
        "ent:dataset:DATASET-RELQ-DEMO",
    }


def test_m10_every_candidate_quotes_its_source_verbatim(m10: Any) -> None:
    body = next(r for r in _records() if r.id == "SYN-RTEN-001").body
    for candidate in m10.candidates:
        assert body[candidate.start_offset : candidate.end_offset] == candidate.excerpt
        assert candidate.source_doc_id == "SYN-RTEN-001" and candidate.method == "rule"
