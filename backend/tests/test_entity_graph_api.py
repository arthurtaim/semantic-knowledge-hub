"""M9 entity graph API (docs/ENTITY_GRAPH.md, API v0.12): reads are bounded, paged and computed from the reader's
snapshot only; a structured change is previewed without writes and becomes knowledge only as an ordinary UPDATE draft
reviewed, merged and synced (Gate A). Synthetic documents only."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.records import assemble_snapshot
from app.domain.models import UserContext
from tests.conftest import write_doc
from tests.support.gitlab_env import BASE_URL, Env
from tests.support.work_identity import ServerSideTestIdentity

FLOW = """---
id: DEMO-FLOW-1
title: Поток ARIS
type: integration
status: approved
owner: demo-team
tags: [demo]
reviewed_at: 2026-11-01
entities:
  - key: SYS-ARIS-DEMO
    kind: system
    name: ARIS-DEMO
    aliases: [ARIS]
  - key: INT-ARIS-DEMO
    kind: integration
    name: Выгрузка ARIS
  - key: DATASET-ARIS-DEMO
    kind: dataset
    name: Датасет процессов ARIS
entity_relations:
  - subject: SYS-ARIS-DEMO
    predicate: exposes
    object: INT-ARIS-DEMO
  - subject: INT-ARIS-DEMO
    predicate: writes_to
    object: DATASET-ARIS-DEMO
    quote: "INT-ARIS-DEMO writes model_code into dataset DATASET-ARIS-DEMO"
---

# Поток ARIS

System ARIS-DEMO exports the field `model_code` into the integration INT-ARIS-DEMO. INT-ARIS-DEMO writes `model_code`
into dataset DATASET-ARIS-DEMO.
"""
RULE = """---
id: DEMO-RULE-1
title: Правило обновления
type: standard
status: approved
owner: demo-team
tags: [demo]
reviewed_at: 2026-11-01
entities:
  - key: RULE-DAILY-DEMO
    kind: constraint
    name: Ежедневное обновление
entity_relations:
  - subject: RULE-DAILY-DEMO
    predicate: applies_to
    object: DATASET-ARIS-DEMO
    quote: "RULE-DAILY-DEMO applies to DATASET-ARIS-DEMO"
---

# Правило

RULE-DAILY-DEMO applies to DATASET-ARIS-DEMO: refresh once every 24 hours.
"""
SECRET = """---
id: DEMO-SECRET-1
title: Секретная интеграция
type: integration
status: approved
owner: demo-team
tags: [demo]
reviewed_at: 2026-11-01
entities:
  - key: INT-SECRET-DEMO
    kind: integration
    name: Секретный поток
entity_relations:
  - subject: INT-SECRET-DEMO
    predicate: reads_from
    object: DATASET-ARIS-DEMO
---

# Секретный поток

Секретный поток читает датасет процессов ARIS каждую ночь.
"""


@pytest.fixture
def kb(workspace: Path) -> Path:
    write_doc(workspace, "DEMO-FLOW-1.md", FLOW)
    write_doc(workspace, "DEMO-RULE-1.md", RULE)
    return workspace


def get(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(f"/api/entity-graph{path}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_entities_detail_neighbours_path_and_ontology(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    client = client_factory()
    ontology = get(client, "/ontology")
    assert ontology["version"] == "skh-entities/1" and {k["id"] for k in ontology["kinds"]} >= {
        "system",
        "constraint",
    }
    assert {p["id"]: p for p in ontology["predicates"]}["writes_to"]["domain"] == ["integration"]
    page = get(client, "/entities")
    assert [e["key"] for e in page["items"]] == [  # ontology order of kinds, then name
        "SYS-ARIS-DEMO",
        "INT-ARIS-DEMO",
        "DATASET-ARIS-DEMO",
        "RULE-DAILY-DEMO",
    ]
    assert page["generation"].startswith("g") and page["next_cursor"] is None
    detail = get(client, "/entities/ent:dataset:DATASET-ARIS-DEMO")
    assert detail["status"] == "verified" and detail["provenance"][0]["document_id"] == "DEMO-FLOW-1"
    incoming = {(r["predicate"], r["other"]["id"]) for r in detail["relations"] if r["direction"] == "in"}
    assert incoming == {
        ("writes_to", "ent:integration:INT-ARIS-DEMO"),
        ("applies_to", "ent:constraint:RULE-DAILY-DEMO"),
    }
    writes = next(r for r in detail["relations"] if r["predicate"] == "writes_to")
    assert writes["evidence"][0]["excerpt"].startswith("INT-ARIS-DEMO writes")
    assert writes["evidence"][0]["document_title"] == "Поток ARIS" and writes["evidence"][0]["revision"]
    assert [d["id"] for d in detail["documents"]] == ["DEMO-FLOW-1"]
    near = get(client, "/entities/ent:system:SYS-ARIS-DEMO/neighbors", depth=2)
    assert {n["id"] for n in near["nodes"]} == {
        "ent:system:SYS-ARIS-DEMO",
        "ent:integration:INT-ARIS-DEMO",
        "ent:dataset:DATASET-ARIS-DEMO",
    }
    path = get(client, "/path", source="ent:system:SYS-ARIS-DEMO", target="ent:constraint:RULE-DAILY-DEMO")
    assert path["found"] and [e["predicate"] for e in path["edges"]] == ["exposes", "writes_to", "applies_to"]
    filtered = get(client, "/entities", kind="dataset", q="процессов")
    assert [e["key"] for e in filtered["items"]] == ["DATASET-ARIS-DEMO"]
    assert client.get("/api/entity-graph/entities/ent:dataset:NOPE").status_code == 404
    assert client.get("/api/graph/overview").status_code == 200  # EG-08: the document graph is unchanged


def test_diagnostics_list_problems_of_visible_documents(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    write_doc(
        kb,
        "DEMO-BAD-1.md",
        "---\nid: DEMO-BAD-1\ntitle: Плохая ссылка\ntype: integration\nstatus: approved\nowner: demo-team\n"
        "tags: [demo]\nreviewed_at: 2026-11-01\nentity_relations:\n  - subject: INT-ARIS-DEMO\n"
        "    predicate: writes_to\n    object: DATASET-NOWHERE\n---\n\n# Плохо\n\nСсылка на несуществующий датасет.\n",
    )
    client = client_factory()
    items = get(client, "/diagnostics")["items"]
    assert {(i["code"], i["document_id"], i["label"]) for i in items} >= {
        ("unresolved_reference", "DEMO-BAD-1", "DATASET-NOWHERE")
    }


def test_preview_writes_nothing_and_a_proposal_is_an_ordinary_update_draft(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    client = client_factory()
    doc = client.get("/api/documents/DEMO-RULE-1").json()
    change = {
        "document_id": "DEMO-RULE-1",
        "base_revision": doc["revision"],
        "add_entities": [{"key": "ATTR-MODEL-CODE", "kind": "attribute", "name": "model_code"}],
        "add_relations": [
            {"subject": "RULE-DAILY-DEMO", "predicate": "applies_to", "object": "ATTR-MODEL-CODE"}
        ],
    }
    before = len(client.get("/api/drafts").json()["items"])
    preview = client.post("/api/entity-graph/preview", json=change)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["valid"] and [e["id"] for e in body["impact"]["new_entities"]] == [
        "ent:attribute:ATTR-MODEL-CODE"
    ]
    assert [(r["predicate"], r["object_id"]) for r in body["impact"]["new_relations"]] == [
        ("applies_to", "ent:attribute:ATTR-MODEL-CODE")
    ]
    assert any(line["kind"] == "add" and "ATTR-MODEL-CODE" in line["text"] for line in body["diff"])
    assert len(client.get("/api/drafts").json()["items"]) == before  # no side effects
    assert "ent:attribute:ATTR-MODEL-CODE" not in {e["id"] for e in get(client, "/entities")["items"]}
    bad = client.post(
        "/api/entity-graph/preview",
        json={
            **change,
            "add_relations": [
                {"subject": "ATTR-MODEL-CODE", "predicate": "applies_to", "object": "RULE-DAILY-DEMO"}
            ],
        },
    )
    assert bad.status_code == 200 and not bad.json()["valid"]
    assert {i["code"] for i in bad.json()["issues"]} == {"domain_range_violation"}
    stale = client.post("/api/entity-graph/preview", json={**change, "base_revision": "sha256:old"})
    assert stale.status_code == 409 and stale.json()["code"] == "revision_conflict"
    moved = client.post("/api/entity-graph/preview", json={**change, "expected_generation": "g999"})
    assert moved.status_code == 409 and moved.json()["code"] == "generation_changed"
    created = client.post(
        "/api/entity-graph/proposals",
        json={**change, "reason": "Правило относится к атрибуту", "client_request_id": "entgraph-0001"},
    )
    assert created.status_code == 201, created.text
    draft = created.json()
    assert (
        draft["status"] == "draft"
        and draft["operation"] == "update"
        and draft["document_id"] == "DEMO-RULE-1"
    )
    assert "ATTR-MODEL-CODE" in draft["proposed_content"]
    again = client.post(
        "/api/entity-graph/proposals",
        json={**change, "reason": "Правило относится к атрибуту", "client_request_id": "entgraph-0001"},
    )
    assert again.json()["id"] == draft["id"]  # idempotent
    wrong = [{"subject": "ATTR-MODEL-CODE", "predicate": "applies_to", "object": "RULE-DAILY-DEMO"}]
    refused = client.post(
        "/api/entity-graph/proposals", json={**change, "reason": "ошибка", "add_relations": wrong}
    )
    assert refused.status_code == 422 and refused.json()["code"] == "declaration_invalid"
    assert "ent:attribute:ATTR-MODEL-CODE" not in {
        e["id"] for e in get(client, "/entities")["items"]
    }  # a draft is not knowledge


def test_eg06_a_hidden_document_leaks_nothing(client_factory: Callable[..., TestClient], kb: Path) -> None:
    write_doc(kb, "DEMO-SECRET-1.md", SECRET)
    client = client_factory()
    container = client.app.state.container  # type: ignore[attr-defined]
    knowledge = container.knowledge
    full = asyncio.run(knowledge.snapshot(UserContext(user_id="owner", display_name="o")))
    guest = assemble_snapshot(
        [d for d in full.documents.values() if d.id != "DEMO-SECRET-1"], full.version + "-guest", []
    )

    async def scoped(user: UserContext) -> Any:
        return full if user.user_id == "owner" else guest

    knowledge.snapshot = scoped
    identity = ServerSideTestIdentity()
    container.identity = identity
    identity.current = UserContext(user_id="owner", display_name="Owner", roles=[], is_demo=True)
    assert "ent:integration:INT-SECRET-DEMO" in {e["id"] for e in get(client, "/entities")["items"]}
    identity.current = UserContext(user_id="guest", display_name="Guest", roles=[], is_demo=True)
    dump = "".join(
        client.get(f"/api/entity-graph{p}").text
        for p in (
            "/entities",
            "/entities/ent:dataset:DATASET-ARIS-DEMO",
            "/entities/ent:dataset:DATASET-ARIS-DEMO/neighbors",
            "/diagnostics",
        )
    )
    for leaked in ("INT-SECRET-DEMO", "Секретн", "DEMO-SECRET-1"):
        assert leaked not in dump
    hidden = client.get("/api/entity-graph/entities/ent:integration:INT-SECRET-DEMO")
    missing = client.get("/api/entity-graph/entities/ent:integration:INT-NEVER-DEMO")
    assert (
        hidden.status_code == missing.status_code == 404 and hidden.json()["code"] == missing.json()["code"]
    )
    path = client.get(
        "/api/entity-graph/path",
        params={"source": "ent:system:SYS-ARIS-DEMO", "target": "ent:integration:INT-SECRET-DEMO"},
    )
    assert path.status_code == 404
    detail = get(client, "/entities/ent:dataset:DATASET-ARIS-DEMO")
    assert detail["degree"] == 2  # writes_to + applies_to; the hidden reads_from is not counted


def test_eg07_more_than_250_documents_page_with_a_stable_cursor(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    for n in range(260):
        write_doc(
            kb,
            f"DEMO-GEN-{n:03d}.md",
            f"---\nid: DEMO-GEN-{n:03d}\ntitle: Датасет {n:03d}\ntype: dataset\nstatus: approved\nowner: demo-team\n"
            f"tags: [demo]\nreviewed_at: 2026-11-01\nentities:\n  - key: DATASET-GEN-{n:03d}\n    kind: dataset\n"
            f"    name: Синтетический датасет {n:03d}\nentity_relations:\n  - subject: INT-ARIS-DEMO\n"
            f"    predicate: writes_to\n    object: DATASET-GEN-{n:03d}\n---\n\n# Датасет {n:03d}\n\nСинтетический датасет.\n",
        )
    client = client_factory()
    started = time.perf_counter()
    first = get(client, "/entities", limit=100)
    built = time.perf_counter() - started
    seen: list[str] = [e["id"] for e in first["items"]]
    cursor = first["next_cursor"]
    while cursor:
        page = get(client, "/entities", limit=100, cursor=cursor)
        seen += [e["id"] for e in page["items"]]
        cursor = page["next_cursor"]
    assert len(seen) == len(set(seen)) == first["total"] >= 264
    again = get(client, "/entities", limit=100)
    assert [e["id"] for e in again["items"]] == seen[:100]
    near = get(client, "/entities/ent:integration:INT-ARIS-DEMO/neighbors", limit=50)
    assert len(near["nodes"]) == 51 and near["next_cursor"] is not None and near["partial"]
    assert built < 10, f"first projection of 270 documents took {built:.1f} s"


def test_eg09_a_failed_rebuild_serves_the_last_healthy_projection(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    client = client_factory()
    assert get(client, "/entities")["stale"] is False
    service = client.app.state.container.entity_graph  # type: ignore[attr-defined]

    def broken(*_: Any) -> Any:
        raise RuntimeError("injected failure")

    write_doc(kb, "DEMO-RULE-1.md", RULE.replace("Ежедневное обновление", "Ежедневное обновление v2"))
    client.post("/api/index/sync")
    service.builder = broken
    page = get(client, "/entities")
    assert page["stale"] is True and "RULE-DAILY-DEMO" in {e["key"] for e in page["items"]}
    assert "projection_failed" in {d["code"] for d in get(client, "/diagnostics")["items"]}


def test_eg09_a_restart_rebuilds_the_same_projection(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    first = get(client_factory(), "/entities")
    second = get(client_factory(), "/entities")
    assert first["items"] == second["items"] and first["fingerprint"] == second["fingerprint"]


def test_gate_a_a_declaration_becomes_verified_only_after_review_merge_and_sync(gitlab: Env) -> None:
    client = gitlab.client
    doc = client.get("/api/documents/SEM-ARCH-001").json()
    change = {
        "document_id": "SEM-ARCH-001",
        "base_revision": doc["revision"],
        "add_entities": [
            {"key": "SYS-ARIS-DEMO", "kind": "system", "name": "ARIS-DEMO"},
            {"key": "INT-ARIS-DEMO", "kind": "integration", "name": "Выгрузка ARIS"},
        ],
        "add_relations": [{"subject": "SYS-ARIS-DEMO", "predicate": "exposes", "object": "INT-ARIS-DEMO"}],
        "reason": "Объявить систему и интеграцию ARIS",
        "client_request_id": "gate-a-0001",
    }
    draft = client.post("/api/entity-graph/proposals", json=change).json()
    assert client.get("/api/entity-graph/entities").json()["items"] == []  # a draft is not knowledge
    gitlab.ready(draft["id"])
    assert gitlab.submit(draft["id"]).status_code == 200
    assert client.get("/api/entity-graph/entities").json()["items"] == []  # an open MR is not knowledge
    merged = TestClient(gitlab.mock, base_url=BASE_URL).post("/__mock__/merge-requests/1/merge")
    assert merged.status_code == 200, merged.text
    assert client.post(f"/api/drafts/{draft['id']}/refresh-status").json()["status"] == "merged"
    page = client.get("/api/entity-graph/entities").json()
    assert {e["id"]: e["status"] for e in page["items"]} == {
        "ent:system:SYS-ARIS-DEMO": "verified",
        "ent:integration:INT-ARIS-DEMO": "verified",
    }
    detail = client.get("/api/entity-graph/entities/ent:system:SYS-ARIS-DEMO").json()
    (rel,) = detail["relations"]
    assert rel["predicate"] == "exposes" and rel["status"] == "verified"
    assert (
        rel["evidence"][0]["document_id"] == "SEM-ARCH-001"
        and rel["evidence"][0]["revision"] != doc["revision"]
    )
