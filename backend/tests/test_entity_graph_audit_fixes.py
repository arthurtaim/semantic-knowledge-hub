"""M9 entity graph — fixes from the independent M8–M10 audit (b86da94): paging, cursor validation, provenance,
mention spans, reader-scoped projection caches and declaration quotes. Synthetic documents only."""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.records import assemble_snapshot
from app.api.entity_graph import _View
from app.domain.entities import locate_quote, whole_quote_span
from app.domain.models import DocumentRecord, UserContext
from app.services.entity_graph import EntityGraph, build_entity_graph
from tests.conftest import write_doc
from tests.support.gitlab_env import BASE_URL, Env
from tests.support.work_identity import ServerSideTestIdentity
from tests.test_entity_graph import record, snapshot

API = "/api/entity-graph"


def doc_text(
    doc_id: str, extra: str, body: str, *, status: str = "approved", owner: str = "demo-team"
) -> str:
    return (
        f"---\nid: {doc_id}\ntitle: Документ {doc_id}\ntype: integration\nstatus: {status}\nowner: {owner}\n"
        f"tags: [demo]\nsynthetic: true\nreviewed_at: 2026-11-01\n{extra}---\n\n{body}"
    )


def get(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(f"{API}{path}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


# --- DEF-18: a cursor is validated, never a 500 ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw",
    [
        b'[1e400,"a","b"]',
        b'[Infinity,"a","b"]',
        b'[-Infinity,"a","b"]',
        b'[NaN,"a","b"]',
        b'[1.5,"a","b"]',
        b'[true,"a","b"]',
        b'["0","a","b"]',
        b'[0,1,"b"]',
        b'[0,"a",null]',
        b'[0,"a","b","extra"]',
        b'{"0":0}',
        b"[0]",
        b"\xff\xfe",
        b"not json",
    ],
)
def test_def18_a_malformed_cursor_is_a_422_never_a_500(
    client_factory: Callable[..., TestClient], workspace: Path, raw: bytes
) -> None:
    write_doc(
        workspace,
        "DEMO-PG-1.md",
        doc_text(
            "DEMO-PG-1",
            "entities:\n  - key: SYS-PG\n    kind: system\n    name: Система PG\n",
            "# PG\n\nСинтетический текст для проверки курсора страниц.\n",
        ),
    )
    client = client_factory()
    cursor = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    response = client.get(f"{API}/entities", params={"cursor": cursor})
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_cursor"


def test_def18_a_cursor_from_the_server_still_pages(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    ents = "".join(f"  - key: SYS-PG-{i}\n    kind: system\n    name: Система {i}\n" for i in range(5))
    write_doc(
        workspace,
        "DEMO-PG-2.md",
        doc_text(
            "DEMO-PG-2", "entities:\n" + ents, "# PG\n\nСинтетический текст для проверки курсора страниц.\n"
        ),
    )
    client = client_factory()
    first = get(client, "/entities", limit=2)
    seen = [e["id"] for e in first["items"]]
    cursor = first["next_cursor"]
    while cursor:
        page = get(client, "/entities", limit=2, cursor=cursor)
        seen += [e["id"] for e in page["items"]]
        cursor = page["next_cursor"]
    assert len(seen) == len(set(seen)) == 5


# --- DEF-17: paging the neighbourhood delivers every edge exactly once -----------------------------------------------
def _star(workspace: Path, n: int = 5) -> None:
    ents = ["  - key: SYS-HUB\n    kind: system\n    name: Хаб\n"]
    rels = []
    for i in range(n):
        ents.append(f"  - key: INT-NB-{i}\n    kind: integration\n    name: Поток {i}\n")
        ents.append(f"  - key: DS-NB-{i}\n    kind: dataset\n    name: Таблица {i}\n")
        rels.append(f"  - subject: SYS-HUB\n    predicate: exposes\n    object: INT-NB-{i}\n")
        rels.append(f"  - subject: INT-NB-{i}\n    predicate: reads_from\n    object: DS-NB-{i}\n")
    # a cross edge between two depth-2 nodes of different pages
    rels.append("  - subject: INT-NB-0\n    predicate: writes_to\n    object: DS-NB-4\n")
    write_doc(
        workspace,
        "DEMO-NB-1.md",
        doc_text(
            "DEMO-NB-1",
            "entities:\n" + "".join(ents) + "entity_relations:\n" + "".join(rels),
            "# NB\n\nСинтетическая звезда соседей для проверки страниц.\n",
        ),
    )


@pytest.mark.parametrize("limit", [1, 2, 3, 5, 7])
def test_def17_paged_neighbours_deliver_every_edge_of_the_full_neighbourhood_once(
    client_factory: Callable[..., TestClient], workspace: Path, limit: int
) -> None:
    _star(workspace)
    client = client_factory()
    focus = "ent:system:SYS-HUB"
    full = get(client, f"/entities/{focus}/neighbors", depth=2, limit=200)
    assert full["next_cursor"] is None and len(full["edges"]) == 11
    nodes: set[str] = set()
    delivered: list[str] = []
    cursor: int | None = 0
    while cursor is not None:
        page = get(client, f"/entities/{focus}/neighbors", depth=2, limit=limit, cursor=cursor)
        nodes |= {n["id"] for n in page["nodes"]}
        delivered += [e["id"] for e in page["edges"]]
        # every edge of a page connects nodes the client already holds (this page or an earlier one)
        assert all(e["source"] in nodes and e["target"] in nodes for e in page["edges"])
        cursor = page["next_cursor"]
    assert nodes == {n["id"] for n in full["nodes"]}
    assert sorted(delivered) == sorted(e["id"] for e in full["edges"])  # each edge once, none lost


def test_def17_the_first_page_is_unchanged(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _star(workspace)
    client = client_factory()
    page = get(client, "/entities/ent:system:SYS-HUB/neighbors", depth=2, limit=5)
    ids = {n["id"] for n in page["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in page["edges"])
    assert page["partial"] is True and page["next_cursor"] == 5 and page["total_nodes"] == 11


# --- DEF-43: an entity mention is a whole word of the original text ---------------------------------------------------
def _projection(*records: DocumentRecord) -> EntityGraph:
    return build_entity_graph(snapshot(*records), "g1")


def test_def43_a_mention_is_found_on_word_boundaries_not_inside_another_word() -> None:
    rec = record(
        "DEMO-MN-1",
        "entities:\n  - key: SYS-ARI\n    kind: system\n    name: ARI\n",
        "# Mention\n\nКомпания PARIS-DEMO, ARI-X и система ARI в синтетическом тексте.\n",
    )
    p = _projection(rec).entities["ent:system:SYS-ARI"].provenance[0]
    assert p.start_offset is not None and p.end_offset is not None
    assert rec.body[p.start_offset : p.end_offset] == p.excerpt == "ARI"
    assert rec.body[p.start_offset - len("система ") : p.end_offset] == "система ARI"
    assert p.snippet_hash == hashlib.sha256(b"ARI").hexdigest()


def test_def43_offsets_index_the_original_text_even_when_casefold_changes_length() -> None:
    rec = record(
        "DEMO-MN-2",
        "entities:\n  - key: SYS-STR\n    kind: system\n    name: Zielsystem\n",
        "# Mention\n\nStraße Straße Straße und das ZIELSYSTEM im synthetischen Text.\n",
    )
    p = _projection(rec).entities["ent:system:SYS-STR"].provenance[0]
    assert p.excerpt == "ZIELSYSTEM" and rec.body[p.start_offset : p.end_offset] == "ZIELSYSTEM"  # type: ignore[misc]


def test_def43_yo_and_spacing_do_not_hide_a_mention_and_no_word_means_no_span() -> None:
    rec = record(
        "DEMO-MN-3",
        "entities:\n  - key: BE-OBYOM\n    kind: business_entity\n    name: Объём заказа\n"
        "  - key: SYS-NOWHERE\n    kind: system\n    name: Невидимка\n",
        "# Mention\n\nПоле содержит объем\n  заказа в синтетических единицах; НевидимкаX не упоминание.\n",
    )
    graph = _projection(rec)
    p = graph.entities["ent:business_entity:BE-OBYOM"].provenance[0]
    assert p.excerpt == "объем\n  заказа"
    none = graph.entities["ent:system:SYS-NOWHERE"].provenance[0]
    assert none.start_offset is None and none.excerpt is None and none.field == "entities[1]"


# --- DEF-19: provenance carries the document's owner, dates and revision link — only what the snapshot knows ---------
PV_EXTRA = (
    "version: '1.3'\nupdated_at: 2026-11-20\n"
    "entities:\n"
    "  - key: SYS-PV\n    kind: system\n    name: Система PV\n"
    "  - key: INT-PV-FLOW\n    kind: integration\n    name: Поток PV\n"
    "entity_relations:\n"
    "  - subject: SYS-PV\n    predicate: exposes\n    object: INT-PV-FLOW\n"
    '    quote: "Система PV предоставляет поток PV"\n'
)
PV_BODY = "# PV\n\nСистема PV предоставляет поток PV для синтетической витрины.\n"
PROVENANCE_FIELDS = {"owner", "version", "reviewed_at", "metadata_updated_at", "updated_at", "web_url"}
NOT_IN_SNAPSHOT = {"created_at", "valid_from_revision", "actor_review_ref", "merge_request"}


def test_def19_evidence_and_document_refs_carry_owner_dates_and_revision_link(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(workspace, "DEMO-PV-1.md", doc_text("DEMO-PV-1", PV_EXTRA, PV_BODY, owner="pv-owner"))
    client = client_factory()
    source = get_doc(client, "DEMO-PV-1")
    detail = get(client, "/entities/ent:integration:INT-PV-FLOW")
    evidence = detail["relations"][0]["evidence"][0]
    provenance = detail["provenance"][0]
    document = detail["documents"][0]
    for item in (evidence, provenance, document):
        assert set(item) >= PROVENANCE_FIELDS, item
        assert not NOT_IN_SNAPSHOT & set(item), "a field the snapshot does not know is never invented"
        assert item["owner"] == "pv-owner" == source["owner"]
        assert item["version"] == "1.3" == source["version"]
        assert item["reviewed_at"] == "2026-11-01" == source["reviewed_at"]
        assert item["metadata_updated_at"] == "2026-11-20" == source["metadata_updated_at"]
        assert (
            item["updated_at"] == source["updated_at"] and item["updated_at"]
        )  # source revision time (mtime)
        assert item["web_url"] is None  # the local workspace has no revision link
    edge = get(client, "/entities/ent:integration:INT-PV-FLOW/neighbors")["edges"][0]["evidence"][0]
    assert edge["owner"] == "pv-owner"


def test_def19_a_missing_optional_date_is_null_and_the_revision_link_comes_from_the_snapshot() -> None:
    rec = record("DEMO-PV-2", PV_EXTRA.replace("version: '1.3'\nupdated_at: 2026-11-20\n", ""), PV_BODY)
    rec = rec.model_copy(
        update={
            "updated_at": datetime(2026, 11, 21, 9, 30, tzinfo=UTC),
            "web_url": "https://gitlab.example.test/kb/-/blob/" + "a" * 40 + "/DEMO-PV-2.md",
        }
    )
    graph = build_entity_graph(snapshot(rec), "g7")
    view = _View(graph, frozenset({"verified", "declared", "deprecated"}))
    rel = graph.relation("ent:system:SYS-PV", "exposes", "ent:integration:INT-PV-FLOW")
    assert rel is not None
    out = view.evidence(rel.evidence[0])
    assert out.owner == "demo-team" and out.version is None and out.metadata_updated_at is None
    assert out.updated_at == datetime(2026, 11, 21, 9, 30, tzinfo=UTC)
    assert out.web_url == "https://gitlab.example.test/kb/-/blob/" + "a" * 40 + "/DEMO-PV-2.md"
    assert out.revision == rec.revision
    # document facts of the snapshot, not part of the projection: the fingerprint does not depend on them
    bare = record("DEMO-PV-2", PV_EXTRA.replace("version: '1.3'\nupdated_at: 2026-11-20\n", ""), PV_BODY)
    assert build_entity_graph(snapshot(bare), "g7").fingerprint() == graph.fingerprint()


def get_doc(client: TestClient, doc_id: str) -> Any:
    response = client.get(f"/api/documents/{doc_id}")
    assert response.status_code == 200, response.text
    return response.json()


# --- O-01: a projection is shared only between readers who see exactly the same documents ----------------------------
ACL_PUB = (
    "entities:\n"
    "  - key: SYS-ACL-PUB\n    kind: system\n    name: Публичная система\n"
    "  - key: INT-ACL-PUB\n    kind: integration\n    name: Публичный поток\n"
    "entity_relations:\n"
    "  - subject: SYS-ACL-PUB\n    predicate: exposes\n    object: INT-ACL-PUB\n"
)
ACL_HID = (
    "entities:\n"
    "  - key: INT-ACL-SECRETFLOW\n    kind: integration\n    name: Тайный поток\n"
    "entity_relations:\n"
    "  - subject: SYS-ACL-PUB\n    predicate: exposes\n    object: INT-ACL-SECRETFLOW\n"
)
SECRETS = ("SECRETFLOW", "Тайный", "DEMO-ACL-HID")


def _readers(client: TestClient, hidden: set[str]) -> ServerSideTestIdentity:
    """`owner` sees everything; `guest` sees the snapshot without `hidden` under the SAME snapshot version and the
    same generation — nothing in the KnowledgeSnapshot contract makes the version track the reader's visibility."""
    container = client.app.state.container  # type: ignore[attr-defined]
    knowledge = container.knowledge
    original = knowledge.snapshot

    async def scoped(user: UserContext) -> Any:
        full = await original(user)
        if user.user_id == "owner":
            return full
        return assemble_snapshot([d for d in full.documents.values() if d.id not in hidden], full.version, [])

    knowledge.snapshot = scoped
    identity = ServerSideTestIdentity()
    container.identity = identity
    return identity


def _as(identity: ServerSideTestIdentity, user_id: str) -> None:
    identity.current = UserContext(user_id=user_id, display_name=user_id, roles=[], is_demo=True)


def _acl_workspace(workspace: Path) -> None:
    body = "# ACL\n\nСинтетический документ для проверки видимости графа.\n"
    write_doc(workspace, "DEMO-ACL-PUB.md", doc_text("DEMO-ACL-PUB", ACL_PUB, body))
    write_doc(workspace, "DEMO-ACL-HID.md", doc_text("DEMO-ACL-HID", ACL_HID, body))


def _graph_dump(client: TestClient) -> str:
    return "".join(
        client.get(p).text
        for p in (
            f"{API}/entities?status=all",
            f"{API}/entities/ent:system:SYS-ACL-PUB",
            f"{API}/diagnostics",
            "/api/graph/overview",
            "/api/graph/node/doc:DEMO-ACL-PUB/neighbors",
        )
    )


def test_o01_readers_with_one_version_but_different_visibility_never_share_a_projection(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _acl_workspace(workspace)
    client = client_factory()
    identity = _readers(client, {"DEMO-ACL-HID"})
    _as(identity, "owner")
    owner = _graph_dump(client)
    assert all(s in owner for s in SECRETS)  # the owner's projections are cached now
    _as(identity, "guest")
    guest = _graph_dump(client)
    assert not [s for s in SECRETS if s in guest]
    assert get(client, "/entities/ent:system:SYS-ACL-PUB")["degree"] == 1
    _as(identity, "owner")  # and back: the guest's smaller projection is not served to the owner either
    assert get(client, "/entities/ent:system:SYS-ACL-PUB")["degree"] == 2


def test_o01_an_acl_change_without_a_new_generation_or_version_reprojects(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _acl_workspace(workspace)
    client = client_factory()
    hidden: set[str] = set()
    identity = _readers(client, hidden)
    _as(identity, "guest")
    before = get(client, "/entities", status="all")
    graph_before = client.get("/api/graph/overview").text
    assert "ent:integration:INT-ACL-SECRETFLOW" in {e["id"] for e in before["items"]}
    assert "DEMO-ACL-HID" in graph_before
    hidden.add("DEMO-ACL-HID")  # access revoked; the knowledge itself (generation, version) did not change
    after = get(client, "/entities", status="all")
    assert after["generation"] == before["generation"]
    assert not [s for s in SECRETS if s in _graph_dump(client)]


def test_o01_readers_who_see_the_same_documents_share_one_projection(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _acl_workspace(workspace)
    client = client_factory()
    identity = _readers(client, set())
    service = client.app.state.container.entity_graph  # type: ignore[attr-defined]
    builds: list[str] = []
    real = service.builder

    def counting(snap: Any, generation: str) -> EntityGraph:
        builds.append(generation)
        return real(snap, generation)

    service.builder = counting
    for user in ("owner", "guest", "owner", "guest"):
        _as(identity, user)
        get(client, "/entities")
    assert len(builds) == 1  # same documents, same generation: one projection, no rebuild per reader


# --- O-12: a declaration quote is one sentence and does not negate the relation (the M10 rule, DEF-27) ----------------
Q_ENTS = (
    "entities:\n"
    "  - key: INT-Q-FLOW\n    kind: integration\n    name: Поток Q\n"
    "  - key: DS-Q-LEDGER\n    kind: dataset\n    name: Реестр Q\n"
    "  - key: RULE-NOT-NULL-Q\n    kind: constraint\n    name: Правило Q\n"
)
Q_EDGE = ("ent:integration:INT-Q-FLOW", "writes_to", "ent:dataset:DS-Q-LEDGER")


def _q(quote: str, body: str, *, predicate: str = "writes_to", subject: str = "INT-Q-FLOW") -> DocumentRecord:
    rel = f'entity_relations:\n  - subject: {subject}\n    predicate: {predicate}\n    object: DS-Q-LEDGER\n    quote: "{quote}"\n'
    return record("DEMO-Q-1", Q_ENTS + rel, "# Q\n\n" + body + "\n")


def _codes(graph: EntityGraph) -> set[str]:
    return {d.code for d in graph.diagnostics}


def test_o12_a_quote_across_a_sentence_boundary_is_not_shown_as_evidence() -> None:
    graph = _projection(
        _q(
            "INT-Q-FLOW записывает отчёты. DS-Q-LEDGER",
            "INT-Q-FLOW записывает отчёты. DS-Q-LEDGER хранит итоги дня.",
        )
    )
    edge = graph.relation(*Q_EDGE)
    # the reviewed declaration stands (a quote is optional), but the glued quote is never presented as its evidence
    assert edge is not None and edge.status == "verified"
    ev = edge.evidence[0]
    assert ev.excerpt is None and ev.start_offset is None and ev.snippet_hash is None
    crossing = [d for d in graph.diagnostics if d.code == "entity_quote_crosses_sentence"]
    assert len(crossing) == 1 and crossing[0].severity == "warning"
    assert crossing[0].document_id == "DEMO-Q-1" and crossing[0].field == "entity_relations[0]"
    assert set(crossing[0].candidates) == {Q_EDGE[0], Q_EDGE[2]}


def test_o12_a_quote_inside_one_sentence_keeps_its_span() -> None:
    body = "Сначала проверка. Поток INT-Q-FLOW записывает итоги в DS-Q-LEDGER каждую ночь; потом отчёт."
    graph = _projection(_q("INT-Q-FLOW записывает итоги в DS-Q-LEDGER", body))
    edge = graph.relation(*Q_EDGE)
    assert edge is not None and edge.evidence[0].excerpt == "INT-Q-FLOW записывает итоги в DS-Q-LEDGER"
    assert not _codes(graph) & {"entity_quote_crosses_sentence", "entity_quote_negated"}


@pytest.mark.parametrize(
    "body",
    [
        "INT-Q-FLOW не записывает данные в DS-Q-LEDGER.",
        "Неверно, что INT-Q-FLOW записывает данные в DS-Q-LEDGER.",
        "INT-Q-FLOW never writes into DS-Q-LEDGER.",
        "INT-Q-FLOW doesn't write into DS-Q-LEDGER.",
    ],
)
def test_o12_a_quote_that_negates_the_relation_projects_no_edge(body: str) -> None:
    quote = body.split("INT-Q-FLOW", 1)[1].rstrip(".")
    graph = _projection(_q("INT-Q-FLOW" + quote, body))
    assert graph.relation(*Q_EDGE) is None
    negated = [d for d in graph.diagnostics if d.code == "entity_quote_negated"]
    assert len(negated) == 1 and negated[0].severity == "error" and negated[0].field == "entity_relations[0]"


def test_o12_negation_belongs_to_its_clause_and_a_key_with_not_is_not_a_negation() -> None:
    body = "INT-Q-FLOW записывает данные в DS-Q-LEDGER, но не записывает их в архив."
    graph = _projection(_q("INT-Q-FLOW записывает данные в DS-Q-LEDGER", body))
    assert graph.relation(*Q_EDGE) is not None and "entity_quote_negated" not in _codes(graph)
    rule = _projection(
        _q(
            "RULE-NOT-NULL-Q применяется к DS-Q-LEDGER",
            "Ограничение RULE-NOT-NULL-Q применяется к DS-Q-LEDGER при загрузке.",
            predicate="applies_to",
            subject="RULE-NOT-NULL-Q",
        )
    )
    assert (
        rule.relation("ent:constraint:RULE-NOT-NULL-Q", "applies_to", "ent:dataset:DS-Q-LEDGER") is not None
    )
    assert "entity_quote_negated" not in _codes(rule)


def test_o12_a_quote_without_a_cue_of_the_predicate_is_not_judged_for_negation() -> None:
    # a human quote may name the fact without the verb; only a negated cue of the declared predicate rejects it
    body = "Источник — не CRM, а поток INT-Q-FLOW; получатель — DS-Q-LEDGER."
    graph = _projection(_q("получатель — DS-Q-LEDGER", body))
    assert graph.relation(*Q_EDGE) is not None
    assert not _codes(graph) & {"entity_quote_crosses_sentence", "entity_quote_negated"}


def test_o12_the_preview_rejects_a_new_crossing_or_negated_quote(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    body = "# Q\n\nINT-Q-FLOW записывает отчёты. DS-Q-LEDGER хранит итоги. INT-Q-FLOW не записывает данные в DS-Q-LEDGER.\n"
    write_doc(workspace, "DEMO-Q-2.md", doc_text("DEMO-Q-2", Q_ENTS, body))
    client = client_factory()
    revision = get_doc(client, "DEMO-Q-2")["revision"]
    for quote, code in (
        ("INT-Q-FLOW записывает отчёты. DS-Q-LEDGER", "entity_quote_crosses_sentence"),
        ("INT-Q-FLOW не записывает данные в DS-Q-LEDGER", "entity_quote_negated"),
    ):
        change = {
            "document_id": "DEMO-Q-2",
            "base_revision": revision,
            "add_relations": [
                {"subject": "INT-Q-FLOW", "predicate": "writes_to", "object": "DS-Q-LEDGER", "quote": quote}
            ],
        }
        preview = client.post(f"{API}/preview", json=change)
        assert preview.status_code == 200, preview.text
        assert preview.json()["valid"] is False and code in {i["code"] for i in preview.json()["issues"]}
        proposal = client.post(f"{API}/proposals", json={**change, "reason": "синтетическая проверка цитаты"})
        assert proposal.status_code == 422 and proposal.json()["code"] == "declaration_invalid"


def test_o12_a_wrapped_blockquote_line_continues_its_sentence_but_a_new_block_does_not() -> None:
    body = "> Статус: черновик. Поток INT-Q-FLOW записывает итоги\n> в DS-Q-LEDGER каждую ночь.\n\nДальше."
    graph = _projection(_q("INT-Q-FLOW записывает итоги в DS-Q-LEDGER", body))
    edge = graph.relation(*Q_EDGE)
    assert edge is not None and edge.evidence[0].excerpt == "INT-Q-FLOW записывает итоги\n> в DS-Q-LEDGER"
    assert "entity_quote_crosses_sentence" not in _codes(graph)
    listed = _projection(
        _q("INT-Q-FLOW записывает итоги в DS-Q-LEDGER", "- INT-Q-FLOW записывает итоги\n- в DS-Q-LEDGER")
    )
    assert "entity_quote_crosses_sentence" in _codes(listed)


# --- DEF-01 (verification of b4c3748): unapproved keys never re-point approved references or move verified evidence ---
HJ_FLOW = "  - key: INT-HJ-FLOW\n    kind: integration\n    name: Поток HJ\n"
HJ_REL = (
    "entity_relations:\n  - subject: HJCORE\n    predicate: exposes\n    object: INT-HJ-FLOW\n"
    '    quote: "Ядро HJ предоставляет поток HJ"\n'
)
HJ_BODY = "# HJ\n\nЯдро HJ предоставляет поток HJ для витрины.\n"
HJ_OTHER_BODY = "# Z\n\nСинтетический документ о посторонней системе.\n"
UNAPPROVED = ("draft", "in_review", "deprecated")


def _hj_key(status: str, kind: str = "system", key: str = "HJCORE") -> DocumentRecord:
    return record(
        "DEMO-HJ-Z",
        f"entities:\n  - key: {key}\n    kind: {kind}\n    name: Черновая система\n",
        HJ_OTHER_BODY,
        status=status,
    )


def test_def01_an_unapproved_key_never_resolves_an_ambiguous_approved_alias() -> None:
    one = record(
        "DEMO-HJ-A",
        "entities:\n  - key: SYS-HJ-ONE\n    kind: system\n    name: Ядро один\n    aliases: [HJCORE]\n"
        + HJ_FLOW,
        HJ_OTHER_BODY,
    )
    two = record(
        "DEMO-HJ-B",
        "entities:\n  - key: SYS-HJ-TWO\n    kind: system\n    name: Ядро два\n    aliases: [HJCORE]\n",
        HJ_OTHER_BODY,
    )
    user = record("DEMO-HJ-C", HJ_REL, HJ_BODY)
    for status in UNAPPROVED:
        graph = _projection(one, two, user, _hj_key(status))
        assert not [r for r in graph.relations if r.predicate == "exposes"], status
        ambiguous = [d for d in graph.diagnostics if d.code == "ambiguous_reference"]
        assert len(ambiguous) == 1 and ambiguous[0].document_id == "DEMO-HJ-C", status
        assert set(ambiguous[0].candidates) == {"ent:system:SYS-HJ-ONE", "ent:system:SYS-HJ-TWO"}, status
        assert graph.resolve("HJCORE")[0] == "ambiguous", status


def test_def01_the_verified_edge_keeps_its_evidence_when_an_unapproved_key_appears() -> None:
    approved = record(
        "DEMO-HJ-A",
        "entities:\n  - key: SYS-HJ-CORE\n    kind: system\n    name: Ядро HJ\n    aliases: [HJCORE]\n"
        + HJ_FLOW
        + HJ_REL,
        HJ_BODY,
    )
    edge = ("ent:system:SYS-HJ-CORE", "exposes", "ent:integration:INT-HJ-FLOW")
    before = _projection(approved).relation(*edge)
    assert before is not None and before.status == "verified" and before.evidence[0].excerpt
    for status in UNAPPROVED:
        graph = _projection(approved, _hj_key(status))
        after = graph.relation(*edge)
        assert after is not None and after.status == "verified", status
        assert after.evidence == before.evidence, (
            status
        )  # same document, field, revision, offsets, excerpt, hash
        assert not graph.out_adj.get("ent:system:HJCORE") and not graph.in_adj.get("ent:system:HJCORE"), (
            status
        )
        assert graph.resolve("HJCORE") == ("resolved", ["ent:system:SYS-HJ-CORE"]), status


def test_def01_an_unapproved_name_or_alias_never_re_points_an_approved_key() -> None:
    approved = record(
        "DEMO-HJ-A",
        "entities:\n  - key: HJCORE\n    kind: system\n    name: Ядро HJ\n" + HJ_FLOW + HJ_REL,
        HJ_BODY,
    )
    edge = ("ent:system:HJCORE", "exposes", "ent:integration:INT-HJ-FLOW")
    for status in UNAPPROVED:
        for decl in ("    name: HJCORE\n", "    name: Чужая система\n    aliases: [HJCORE]\n"):
            other = record(
                "DEMO-HJ-Z",
                "entities:\n  - key: SYS-HJ-OTHER\n    kind: system\n" + decl,
                HJ_OTHER_BODY,
                status=status,
            )
            graph = _projection(approved, other)
            rel = graph.relation(*edge)
            assert rel is not None and rel.status == "verified", (status, decl)
            assert graph.relation("ent:system:SYS-HJ-OTHER", "exposes", "ent:integration:INT-HJ-FLOW") is None


def test_def01_an_unapproved_declaration_of_the_same_key_as_another_kind_never_wins() -> None:
    approved = record(
        "DEMO-HJ-A",
        "entities:\n  - key: SYS-HJ-CORE\n    kind: system\n    name: Ядро HJ\n"
        + HJ_FLOW
        + HJ_REL.replace("subject: HJCORE", "subject: SYS-HJ-CORE"),
        HJ_BODY,
    )
    for status in UNAPPROVED:
        graph = _projection(approved, _hj_key(status, kind="dataset", key="SYS-HJ-CORE"))
        rel = graph.relation("ent:system:SYS-HJ-CORE", "exposes", "ent:integration:INT-HJ-FLOW")
        assert rel is not None and rel.status == "verified", status
        assert "entity_key_kind_conflict" in _codes(graph)
        assert graph.resolve("SYS-HJ-CORE") == ("resolved", ["ent:system:SYS-HJ-CORE"]), status


# --- Gate A probe of the audit (audit_tests/m9/test_m9_gate_a.py), adapted to O-12 -------------------------------------
def test_gate_a_round_trip_with_a_one_sentence_quote_and_the_audit_quote_refused(gitlab: Env) -> None:
    """The audit probe builds its quote from words 5..8 of SEM-ARCH-001 («ONLY This page contains»), which crosses
    «DEMO ONLY. This page …»: since O-12 the structured API refuses it. The same round trip with words 6..9 (one
    sentence) still becomes verified only after review → MR → merge → sync, with the quote as evidence."""
    client = gitlab.client
    doc = get_doc(client, "SEM-ARCH-001")
    words = re.findall(r"[А-Яа-яЁёA-Za-z]{3,}", doc["content_markdown"])
    change: dict[str, Any] = {
        "document_id": "SEM-ARCH-001",
        "base_revision": doc["revision"],
        "add_entities": [
            {"key": "SYS-GA-SRC", "kind": "system", "name": "Источник GA"},
            {"key": "INT-GA-FLOW", "kind": "integration", "name": "Поток GA"},
            {"key": "DS-GA-MART", "kind": "dataset", "name": "Витрина GA"},
        ],
        "add_relations": [
            {
                "subject": "SYS-GA-SRC",
                "predicate": "exposes",
                "object": "INT-GA-FLOW",
                "quote": " ".join(words[5:9]),
            },
            {"subject": "INT-GA-FLOW", "predicate": "writes_to", "object": "DS-GA-MART"},
        ],
    }
    refused = client.post(f"{API}/preview", json=change).json()
    assert refused["valid"] is False
    assert "entity_quote_crosses_sentence" in {i["code"] for i in refused["issues"]}
    quote = " ".join(words[6:10])
    change["add_relations"][0]["quote"] = quote
    preview = client.post(f"{API}/preview", json=change).json()
    assert preview["valid"] is True, preview["issues"]
    draft = client.post(
        f"{API}/proposals",
        json={**change, "reason": "Gate A: объявить сущности", "client_request_id": "gate-a-o12-01"},
    ).json()
    assert not [
        e for e in get(client, "/entities", status="all")["items"] if "GA-" in e["id"]
    ]  # a draft is not knowledge
    gitlab.ready(draft["id"])
    assert gitlab.submit(draft["id"]).status_code == 200
    assert (
        TestClient(gitlab.mock, base_url=BASE_URL).post("/__mock__/merge-requests/1/merge").status_code == 200
    )
    assert client.post(f"/api/drafts/{draft['id']}/refresh-status").json()["status"] == "merged"
    statuses = {
        e["id"]: e["status"] for e in get(client, "/entities", status="all")["items"] if "GA-" in e["id"]
    }
    assert statuses == {
        "ent:system:SYS-GA-SRC": "verified",
        "ent:integration:INT-GA-FLOW": "verified",
        "ent:dataset:DS-GA-MART": "verified",
    }
    (rel,) = get(client, "/entities/ent:system:SYS-GA-SRC")["relations"]
    evidence = rel["evidence"][0]
    after = get_doc(client, "SEM-ARCH-001")
    assert rel["status"] == "verified" and evidence["excerpt"] == quote
    assert (
        evidence["revision"] == after["revision"] != doc["revision"] and evidence["owner"] == after["owner"]
    )


# --- DEF-51 (M9 part): a quote span keeps its closing (and opening) quotation marks -----------------------------------
@pytest.mark.parametrize(
    ("quote", "body", "shown"),
    [
        (
            "INT-Q-FLOW записывает итоги в «Реестр Q»",
            "Поток INT-Q-FLOW записывает итоги в «Реестр Q» каждую ночь.",
            "INT-Q-FLOW записывает итоги в «Реестр Q»",
        ),
        (
            "«Поток Q» записывает итоги в DS-Q-LEDGER",
            "Сначала: «Поток Q» записывает итоги в DS-Q-LEDGER каждую ночь.",
            "«Поток Q» записывает итоги в DS-Q-LEDGER",
        ),
        (
            "INT-Q-FLOW записывает model_code в DS-Q-LEDGER",
            "INT-Q-FLOW записывает `model_code` в DS-Q-LEDGER каждую ночь.",
            "INT-Q-FLOW записывает `model_code` в DS-Q-LEDGER",
        ),
        (
            "INT-Q-FLOW записывает итоги в “DS-Q-LEDGER”",
            "INT-Q-FLOW записывает итоги в “DS-Q-LEDGER”, затем сверяет.",
            "INT-Q-FLOW записывает итоги в “DS-Q-LEDGER”",
        ),
        (  # balanced already: nothing is added
            "INT-Q-FLOW записывает итоги в DS-Q-LEDGER",
            "«INT-Q-FLOW записывает итоги в DS-Q-LEDGER»",
            "INT-Q-FLOW записывает итоги в DS-Q-LEDGER",
        ),
    ],
)
def test_def51_an_evidence_excerpt_keeps_its_quotation_marks(quote: str, body: str, shown: str) -> None:
    graph = _projection(_q(quote.replace('"', '\\"'), body))
    edge = graph.relation(*Q_EDGE)
    assert edge is not None, _codes(graph)
    ev = edge.evidence[0]
    assert ev.excerpt == shown
    assert ev.start_offset is not None and ev.end_offset is not None
    assert body.find(shown) >= 0 and ev.excerpt == ("# Q\n\n" + body + "\n")[ev.start_offset : ev.end_offset]
    assert ev.snippet_hash == hashlib.sha256(shown.encode()).hexdigest()


def test_def51_locate_quote_itself_is_unchanged_for_m10() -> None:
    body = "Поток INT-Q-FLOW записывает итоги в «Реестр Q» каждую ночь."
    start, end = locate_quote("INT-Q-FLOW записывает итоги в «Реестр Q»", body)  # type: ignore[misc]
    assert body[start:end] == "INT-Q-FLOW записывает итоги в «Реестр Q"  # M10 stores hashes of these spans
    assert body[slice(*whole_quote_span(body, (start, end)))] == "INT-Q-FLOW записывает итоги в «Реестр Q»"


# --- UI support: /entities?ids= (batch lookup) and ?predicate= (entities with a visible relation of that type) ----------
def _lookup_workspace(workspace: Path) -> None:
    ents = (
        "entities:\n"
        "  - key: SYS-LK\n    kind: system\n    name: Система LK\n"
        "  - key: INT-LK-1\n    kind: integration\n    name: Поток LK 1\n"
        "  - key: INT-LK-2\n    kind: integration\n    name: Поток LK 2\n"
        "  - key: DS-LK\n    kind: dataset\n    name: Таблица LK\n"
        "  - key: DS-LK-LONELY\n    kind: dataset\n    name: Одинокая таблица LK\n"
        "entity_relations:\n"
        "  - subject: SYS-LK\n    predicate: exposes\n    object: INT-LK-1\n"
        "  - subject: INT-LK-1\n    predicate: writes_to\n    object: DS-LK\n"
    )
    body = "# LK\n\nСинтетический документ для пакетного поиска сущностей.\n"
    write_doc(workspace, "DEMO-LK-1.md", doc_text("DEMO-LK-1", ents, body))
    draft = (
        "entities:\n  - key: INT-LK-DRAFT\n    kind: integration\n    name: Черновой поток LK\n"
        "entity_relations:\n  - subject: INT-LK-DRAFT\n    predicate: reads_from\n    object: DS-LK\n"
    )
    write_doc(workspace, "DEMO-LK-2.md", doc_text("DEMO-LK-2", draft, body, status="draft"))


def _ids(page: Any) -> list[str]:
    return [e["id"] for e in page["items"]]


def test_entities_ids_is_a_reader_scoped_batch_lookup(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _lookup_workspace(workspace)
    write_doc(
        workspace,
        "DEMO-ACL-PUB.md",
        doc_text("DEMO-ACL-PUB", ACL_PUB, "# ACL\n\nСинтетический публичный документ графа.\n"),
    )
    write_doc(
        workspace,
        "DEMO-ACL-HID.md",
        doc_text("DEMO-ACL-HID", ACL_HID, "# ACL\n\nСинтетический скрытый документ графа.\n"),
    )
    client = client_factory()
    identity = _readers(client, {"DEMO-ACL-HID"})
    _as(identity, "guest")
    wanted = "ent:dataset:DS-LK, ent:system:SYS-LK,ent:integration:INT-ACL-SECRETFLOW,ent:system:SYS-NEVER,ent:system:SYS-LK"
    page = get(client, "/entities", ids=wanted)
    # hidden and unknown ids are simply absent — the same answer, no error that reveals existence
    assert _ids(page) == ["ent:system:SYS-LK", "ent:dataset:DS-LK"] and page["total"] == 2
    assert page["items"][0]["degree"] == 1 and page["next_cursor"] is None
    # status still applies (verified by default): a draft entity appears only when asked for
    assert _ids(get(client, "/entities", ids="ent:integration:INT-LK-DRAFT")) == []
    assert _ids(get(client, "/entities", ids="ent:integration:INT-LK-DRAFT", status="all")) == [
        "ent:integration:INT-LK-DRAFT"
    ]
    # combines with the other filters and the cursor
    assert _ids(get(client, "/entities", ids="ent:dataset:DS-LK,ent:system:SYS-LK", kind="dataset")) == [
        "ent:dataset:DS-LK"
    ]
    first = get(
        client, "/entities", ids="ent:dataset:DS-LK,ent:system:SYS-LK,ent:integration:INT-LK-1", limit=2
    )
    rest = get(
        client,
        "/entities",
        ids="ent:dataset:DS-LK,ent:system:SYS-LK,ent:integration:INT-LK-1",
        limit=2,
        cursor=first["next_cursor"],
    )
    assert len(_ids(first) + _ids(rest)) == len(set(_ids(first) + _ids(rest))) == 3
    _as(identity, "owner")
    assert "ent:integration:INT-ACL-SECRETFLOW" in _ids(get(client, "/entities", ids=wanted))


def test_entities_ids_is_bounded_and_validated(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _lookup_workspace(workspace)
    client = client_factory()
    too_many = ",".join(f"ent:system:SYS-LK-{i}" for i in range(101))
    response = client.get(f"{API}/entities", params={"ids": too_many})
    assert response.status_code == 422 and response.json()["code"] == "invalid_ids"
    assert (
        get(
            client,
            "/entities",
            ids=",".join(f"ent:system:SYS-LK-{i}" for i in range(99)) + ",ent:system:SYS-LK",
        )["total"]
        == 1
    )
    for bad in ("doc:DEMO-LK-1", "ent:system:sys-lower", "ent:system:SYS-LK;DROP", ",,"):
        response = client.get(f"{API}/entities", params={"ids": bad})
        assert response.status_code == 422 and response.json()["code"] == "invalid_ids", bad
    assert get(client, "/entities", ids="")["total"] == get(client, "/entities")["total"]  # empty = no filter


def test_entities_predicate_keeps_entities_with_a_visible_relation_of_that_type(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    _lookup_workspace(workspace)
    client = client_factory()
    assert _ids(get(client, "/entities", predicate="writes_to")) == [
        "ent:integration:INT-LK-1",
        "ent:dataset:DS-LK",
    ]
    exposes = get(client, "/entities", predicate="exposes")
    assert _ids(exposes) == ["ent:system:SYS-LK", "ent:integration:INT-LK-1"]
    assert (
        exposes["items"][1]["degree"] == 2
    )  # degree stays the entity's full degree, not only this predicate
    # the draft relation is not visible by default; with status=all it is
    assert _ids(get(client, "/entities", predicate="reads_from")) == []
    assert set(_ids(get(client, "/entities", predicate="reads_from", status="all"))) == {
        "ent:integration:INT-LK-DRAFT",
        "ent:dataset:DS-LK",
    }
    both = get(
        client, "/entities", predicate="exposes,writes_to", ids="ent:dataset:DS-LK,ent:dataset:DS-LK-LONELY"
    )
    assert _ids(both) == ["ent:dataset:DS-LK"]
    response = client.get(f"{API}/entities", params={"predicate": "depends_on"})
    assert response.status_code == 422 and response.json()["code"] == "invalid_predicate"
