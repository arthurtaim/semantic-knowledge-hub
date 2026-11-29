"""M9 entity graph — fixes from the independent M8–M10 audit (b86da94): paging, cursor validation, provenance,
mention spans, reader-scoped projection caches and declaration quotes. Synthetic documents only."""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.models import DocumentRecord
from app.services.entity_graph import EntityGraph, build_entity_graph
from tests.conftest import write_doc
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
