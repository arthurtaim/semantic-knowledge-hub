"""M12-G2 «Влияние изменений» (docs/DOCUMENT_IMPACT.md): a READ-ONLY preview of what a proposed text of a document may
affect — the structural diff (text by section, WikiLinks, `related_ids`, typed relations, fields, M9 entities) and the
visible documents, entities and tasks linked to it, each with the evidence that put it there (kind, source document,
its revision, the place, a quote). Only provable links: nothing is added by a similar title or text. Synthetic
fixtures only (fixtures/m12_governance, pack scenario B: «ежедневно → еженедельно»)."""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.models import UserContext
from app.work import store
from tests.conftest import PROJECT_ROOT, write_doc
from tests.support.work_identity import enable_membership, team_user

M12 = PROJECT_ROOT / "fixtures" / "m12_governance"
CANDIDATE = (M12 / "proposed" / "SEM-INT-002__candidate_change.md").read_text(encoding="utf-8")
ZERO_SIDE_EFFECTS = {"drafts_created": 0, "tasks_modified": 0, "gitlab_writes": 0}


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "impact" / "knowledge"
    root.mkdir(parents=True)
    for path in sorted((M12 / "docs").glob("*.md")):
        shutil.copyfile(path, root / path.name)
    return root


@pytest.fixture
def ic(kb: Path, client_factory: Callable[..., TestClient]) -> TestClient:
    return client_factory(local_knowledge_dir=kb, work_seed_demo=False)


def revision(client: TestClient, doc_id: str) -> str:
    return str(client.get(f"/api/documents/{doc_id}").json()["revision"])


def preview(
    client: TestClient, doc_id: str = "SEM-INT-002", content: str = CANDIDATE, **extra: Any
) -> dict[str, Any]:
    response = client.post(
        f"/api/documents/{doc_id}/impact",
        json={
            "base_revision": extra.pop("base_revision", None) or revision(client, doc_id),
            "proposed_content": content,
            **extra,
        },
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def affected(result: dict[str, Any], kind: str = "document") -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in result["potentially_affected"] if item["kind"] == kind}


def changes(result: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [c for c in result["changes"] if c["kind"] == kind]


def tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file():
            digest.update(path.name.encode() + path.read_bytes())
    return digest.hexdigest()


def _doc(doc_id: str, body: str, front: str = "", status: str = "approved") -> str:
    return (
        f"---\nid: {doc_id}\ntitle: Документ {doc_id}\ntype: process\nstatus: {status}\nowner: demo-team\n"
        f"tags: [demo]\n{front}synthetic: true\n---\n\n# Документ {doc_id}\n\n{body}\n"
    )


# --- M12-G2-01: the structural diff ----------------------------------------------------------------------------------


def test_g2_01_the_candidate_change_lists_its_text_change_by_section(ic: TestClient) -> None:
    result = preview(ic)
    assert result["mode"] == "read_only_preview" and result["operation"] == "update"
    assert result["document_id"] == "SEM-INT-002" and result["base_revision"] == revision(ic, "SEM-INT-002")
    assert result["proposed_revision"] == "sha256:" + hashlib.sha256(CANDIDATE.encode()).hexdigest()
    texts = changes(result, "text_change")
    assert {
        "section": "Общее описание",
        "before": "Модуль A ежедневно передаёт метаданные набора DATASET-DEMO в модуль B.",
        "after": "Модуль A еженедельно передаёт метаданные набора DATASET-DEMO в модуль B.",
    }.items() <= next(c for c in texts if c["section"] == "Общее описание").items()
    # the banner line changed too, under the title heading: reported, not hidden
    assert any("ТОЛЬКО ПРЕДЛОЖЕННАЯ РЕВИЗИЯ" in (c["after"] or "") for c in texts)
    # no link, field or entity changed: prose is not a schema change
    assert {c["kind"] for c in result["changes"]} == {"text_change"}
    assert result["side_effects"] == ZERO_SIDE_EFFECTS


def test_g2_01_links_and_fields_are_diffed_structurally(ic: TestClient) -> None:
    proposed = (
        CANDIDATE.replace("related_ids: [SEM-DATA-003]", "related_ids: [SEM-DATA-003, SEM-RUN-004]")
        .replace("importance: t2", "importance: t1")
        .replace("См. [[SEM-DATA-003|описание набора данных]].", "См. [[SEM-ARCH-001]] и [[SEM-NONE-404]].")
    )
    result = preview(ic, content=proposed)
    links = {
        (c["kind"], c["via"], c["target_id"]): c for c in result["changes"] if c["kind"].startswith("link_")
    }
    assert links[("link_added", "related_ids", "SEM-RUN-004")]["target_found"] is True
    assert links[("link_added", "wikilink", "SEM-ARCH-001")]["target_title"] == (
        "Демонстрационная архитектура обмена метаданными"
    )
    assert links[("link_removed", "wikilink", "SEM-DATA-003")]["relation"] == "references"
    missing = links[("link_added", "wikilink", "SEM-NONE-404")]
    assert missing["target_found"] is False and missing["target_title"] is None
    assert missing["note"] == "не найден среди доступных"
    assert changes(result, "field_changed") == [
        {**changes(result, "field_changed")[0], "field": "importance", "before": "t2", "after": "t1"}
    ]


def test_g2_duplicate_links_are_one_relation(ic: TestClient) -> None:
    # a second WikiLink to an already linked document is not a new relation
    proposed = CANDIDATE.replace(
        "См. [[SEM-DATA-003|описание набора данных]].",
        "См. [[SEM-DATA-003|описание набора данных]]. Ещё раз: [[SEM-DATA-003]].",
    )
    result = preview(ic, content=proposed)
    assert not [c for c in result["changes"] if c["kind"].startswith("link_")]


# --- M12-G2-02 / 03: the documents that link to it -------------------------------------------------------------------


def test_g2_02_a_reverse_wikilink_names_the_source_revision_place_and_quote(ic: TestClient) -> None:
    arch = affected(preview(ic))["SEM-ARCH-001"]
    assert arch["label"] == "may_require_review" and arch["evidence_kind"] == "wikilink_backlink"
    assert arch["source_revision"] == arch["revision"] == revision(ic, "SEM-ARCH-001")
    assert arch["depth"] == 1 and arch["app_path"] == "/documents/SEM-ARCH-001"
    wikilink = next(e for e in arch["evidence"] if e["kind"] == "wikilink_backlink")
    assert wikilink["source_document_id"] == "SEM-ARCH-001" and wikilink["field"] == "body"
    assert wikilink["line"] and "[[SEM-INT-002|спецификации интеграции]]" in wikilink["excerpt"]
    assert {e["kind"] for e in arch["evidence"]} == {"wikilink_backlink", "related_ids"}
    [quote] = arch["quotes"]
    assert quote["term"] == "ежедневно" and quote["section"] == "Принцип актуализации"
    assert quote["text"] == (
        "В текущем примере ежедневное обновление метаданных является целевым проектным правилом для набора "
        "DATASET-DEMO."
    )
    assert "ежедневно" in arch["why"]


def test_g2_03_related_ids_is_a_plain_reference_never_an_invented_dependency(ic: TestClient) -> None:
    result = preview(ic)
    docs = affected(result)
    data = docs["SEM-DATA-003"]
    assert (data["evidence_kind"], data["label"], data["quotes"]) == ("related_ids", "related_only", [])
    assert {e["relation"] for item in docs.values() for e in item["evidence"]} == {"references"}
    assert "depends_on" not in json.dumps(result)
    # «еженедельно» of the quality report is not a contradiction of the transfer frequency (pack scenario B)
    run = docs["SEM-RUN-004"]
    assert (run["evidence_kind"], run["label"], run["quotes"]) == ("wikilink_backlink", "related_only", [])
    assert docs["SEM-DEC-005"]["label"] == docs["SEM-NOTE-006"]["label"] == "related_only"
    # the ones that may require review come first; the document itself is never «affected»
    assert next(iter(docs)) == "SEM-ARCH-001" and "SEM-INT-002" not in docs
    assert result["summary"] == {"documents": 5, "entities": 0, "tasks": 0, "may_require_review": 1}


def test_g2_08_an_unrelated_document_is_never_inferred_from_similar_text(kb: Path, ic: TestClient) -> None:
    write_doc(
        kb,
        "SEM-LOOK-010.md",
        _doc("SEM-LOOK-010", "Модуль A ежедневно передаёт метаданные набора DATASET-DEMO в модуль B."),
    )
    ic.post("/api/sync")
    assert ic.get("/api/documents/SEM-LOOK-010").status_code == 200
    assert "SEM-LOOK-010" not in affected(preview(ic))


def test_a_section_link_to_a_removed_section_may_require_review(kb: Path, ic: TestClient) -> None:
    write_doc(kb, "SEM-ANCH-011.md", _doc("SEM-ANCH-011", "Ошибки: [[SEM-INT-002#Обработка ошибок]]."))
    ic.post("/api/sync")
    proposed = CANDIDATE.replace("## Обработка ошибок\n", "## Ошибки обработки\n")
    item = affected(preview(ic, content=proposed))["SEM-ANCH-011"]
    assert item["label"] == "may_require_review" and "Обработка ошибок" in item["why"]


# --- M12-G2-04: entities with typed provenance -------------------------------------------------------------------------

ENT_SRC = """entities:
  - key: INT-IMPACT-DEMO
    kind: integration
    name: Поток влияния
  - key: SYS-ONE-DEMO
    kind: system
    name: Система один
entity_relations:
  - subject: INT-IMPACT-DEMO
    predicate: reads_from
    object: SYS-ONE-DEMO
"""


@pytest.fixture
def ent(tmp_path: Path, client_factory: Callable[..., TestClient]) -> TestClient:
    root = tmp_path / "entities" / "knowledge"
    write_doc(root, "ENT-SRC-001.md", _doc("ENT-SRC-001", "Поток влияния читает систему один.", ENT_SRC))
    write_doc(
        root,
        "ENT-TWO-002.md",
        _doc(
            "ENT-TWO-002",
            "Второй источник той же связи.",
            "entities:\n  - key: SYS-TWO-DEMO\n    kind: system\n    name: Система два\n"
            "entity_relations:\n  - subject: INT-IMPACT-DEMO\n    predicate: reads_from\n    object: SYS-ONE-DEMO\n",
        ),
    )
    write_doc(
        root,
        "ENT-USE-003.md",
        _doc(
            "ENT-USE-003",
            "Поток пишет во вторую систему.",
            "entity_relations:\n  - subject: INT-IMPACT-DEMO\n    predicate: writes_to\n    object: SYS-TWO-DEMO\n",
        ),
    )
    write_doc(
        root,
        "ENT-DRAFT-004.md",
        _doc(
            "ENT-DRAFT-004",
            "Черновик тоже объявляет систему один.",
            "entities:\n  - key: SYS-ONE-DEMO\n    kind: system\n    name: Система один\n",
            status="draft",
        ),
    )
    return client_factory(local_knowledge_dir=root, work_seed_demo=False)


def _raw(client: TestClient, doc_id: str) -> str:
    return str(client.get(f"/api/documents/{doc_id}").json()["raw"])


def test_g2_04_a_lost_entity_carries_its_typed_provenance_and_the_documents_that_use_it(
    ent: TestClient,
) -> None:
    raw = _raw(ent, "ENT-SRC-001")
    result = preview(ent, "ENT-SRC-001", raw.replace(ENT_SRC, ""))
    assert result["entities_state"] == "available"
    by_kind = {(c["kind"], c["entity_id"]): c for c in result["changes"] if c["kind"].startswith("entity_")}
    lost = by_kind[("entity_removed", "ent:integration:INT-IMPACT-DEMO")]
    [provenance] = lost["provenance"]
    assert provenance == {
        **provenance,
        "document_id": "ENT-SRC-001",
        "revision": revision(ent, "ENT-SRC-001"),
        "field": "entities[0]",
        "status": "approved",
    }
    # M9 status priority: SYS-ONE-DEMO survives only through a draft — verified → declared
    demoted = by_kind[("entity_status_changed", "ent:system:SYS-ONE-DEMO")]
    assert (demoted["status_before"], demoted["status_after"]) == ("verified", "declared")
    assert demoted["remaining_sources"] == ["ENT-DRAFT-004"]
    entities = affected(result, "entity")
    assert entities["ent:integration:INT-IMPACT-DEMO"]["label"] == "may_require_review"
    assert entities["ent:system:SYS-ONE-DEMO"]["label"] == "may_require_review"
    # the documents whose declarations name the lost entity: provable, with the field and their revision
    docs = affected(result)
    use = docs["ENT-USE-003"]
    assert (use["evidence_kind"], use["label"]) == ("entity_reference", "may_require_review")
    assert use["evidence"][0]["field"] == "entity_relations[0]"
    assert use["source_revision"] == revision(ent, "ENT-USE-003")
    assert "INT-IMPACT-DEMO" in use["why"]
    assert docs["ENT-TWO-002"]["evidence_kind"] == "entity_reference"
    assert result["summary"]["entities"] == len(entities) >= 2


def test_g2_04_a_relation_with_two_sources_survives_losing_one(ent: TestClient) -> None:
    raw = _raw(ent, "ENT-SRC-001")
    without_relation = raw.replace(
        "entity_relations:\n  - subject: INT-IMPACT-DEMO\n    predicate: reads_from\n    object: SYS-ONE-DEMO\n",
        "",
    )
    result = preview(ent, "ENT-SRC-001", without_relation)
    [kept] = [c for c in result["changes"] if c["kind"] == "entity_relation_source_removed"]
    assert (kept["subject"], kept["predicate"], kept["object"]) == (
        "INT-IMPACT-DEMO",
        "reads_from",
        "SYS-ONE-DEMO",
    )
    assert kept["remaining_sources"] == ["ENT-TWO-002"]
    assert kept["status_before"] == kept["status_after"] == "verified"
    assert not [c for c in result["changes"] if c["kind"] == "entity_relation_removed"]
    assert "ENT-USE-003" not in affected(result)  # nothing it declares loses its target


def test_entities_disabled_are_said_not_guessed(kb: Path, client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(
        local_knowledge_dir=kb,
        work_seed_demo=False,
        entity_graph_enabled=False,
        relationship_discovery_enabled=False,
    )
    result = preview(client)
    assert result["entities_state"] == "disabled" and not affected(result, "entity")


# --- M12-G2-05: tasks only from projects the reader may view ----------------------------------------------------------


def test_g2_05_a_task_of_a_project_the_reader_cannot_view_is_not_leaked(ic: TestClient) -> None:
    identity = enable_membership(ic)
    identity.current = team_user("alice")
    for key in ("VIS", "HID"):
        assert ic.post("/api/projects", json={"key": key, "title": f"Проект {key}"}).status_code == 201
        task = ic.post(f"/api/projects/{key}/tasks", json={"title": f"Сверить интеграцию {key}"}).json()
        linked = ic.post(
            f"/api/tasks/{task['key']}/links", json={"document_id": "SEM-INT-002", "relation": "implements"}
        )
        assert linked.status_code == 201, linked.text
    visible = ic.get("/api/projects/VIS").json()
    with ic.app.state.container.work.db.write() as conn:  # type: ignore[attr-defined]
        store.put_member(conn, visible["id"], "bob", "viewer", "alice", "2026-12-04T00:00:00+00:00")
    identity.current = team_user("bob")
    result = preview(ic)
    assert result["tasks_state"] == "available"
    assert [(t["task_key"], t["project_key"]) for t in result["visible_task_links"]] == [("VIS-1", "VIS")]
    assert result["summary"]["tasks"] == 1
    assert "HID" not in json.dumps(result, ensure_ascii=False)
    identity.current = team_user("carol")  # no project at all: nothing, not even a count
    assert preview(ic)["visible_task_links"] == []


# --- M12-G2-06: depth 2, cycles and the cap ---------------------------------------------------------------------------


def test_g2_06_depth_two_follows_one_more_hop_and_cycles_terminate(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    root = tmp_path / "ring" / "knowledge"
    write_doc(root, "RING-X-001.md", _doc("RING-X-001", "Изменяемый документ ссылается на [[RING-A-002]]."))
    write_doc(root, "RING-A-002.md", _doc("RING-A-002", "Ссылки: [[RING-X-001]] и [[RING-B-003]]."))
    write_doc(root, "RING-B-003.md", _doc("RING-B-003", "Обратно: [[RING-A-002]]."))
    client = client_factory(local_knowledge_dir=root, work_seed_demo=False)
    raw = _raw(client, "RING-X-001")
    shallow = affected(preview(client, "RING-X-001", raw + "\nДополнение.\n"))
    assert list(shallow) == ["RING-A-002"]
    deep = preview(client, "RING-X-001", raw + "\nДополнение.\n", depth=2)
    docs = affected(deep)
    assert sorted(docs) == ["RING-A-002", "RING-B-003"]  # each once, the document itself never
    b = docs["RING-B-003"]
    assert (b["depth"], b["via"], b["label"]) == (2, "RING-A-002", "related_only")
    assert deep["truncated"] is False
    assert (
        client.post(
            "/api/documents/RING-X-001/impact",
            json={"base_revision": revision(client, "RING-X-001"), "proposed_content": raw, "depth": 3},
        ).status_code
        == 422
    )


def test_g2_06_more_than_200_objects_are_cut_and_said_so(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    root = tmp_path / "many" / "knowledge"
    write_doc(root, "HUB-X-001.md", _doc("HUB-X-001", "Документ, на который ссылаются многие."))
    for n in range(205):
        write_doc(root, f"SPOKE-{n:03d}.md", _doc(f"SPOKE-{n:03d}", "Ссылка на [[HUB-X-001]]."))
    client = client_factory(local_knowledge_dir=root, work_seed_demo=False)
    result = preview(client, "HUB-X-001", _raw(client, "HUB-X-001") + "\nДополнение.\n")
    assert len(result["potentially_affected"]) == 200 and result["truncated"] is True
    assert result["summary"]["documents"] == 205  # the real visible count; the list is cut
    assert any("200" in warning for warning in result["warnings"])


# --- M12-G2-07: a hidden document leaks nothing ---------------------------------------------------------------------


def _hide(client: TestClient, hidden: dict[str, set[str]]) -> None:
    knowledge = client.app.state.container.knowledge  # type: ignore[attr-defined]
    original = knowledge.snapshot

    async def scoped(user: UserContext) -> KnowledgeSnapshot:
        snapshot: KnowledgeSnapshot = await original(user)
        drop = {d.lower() for d in hidden.get(user.user_id, set())}
        if not drop:
            return snapshot
        docs = {k: v for k, v in snapshot.documents.items() if k not in drop}
        return KnowledgeSnapshot(version=f"{snapshot.version}-{user.user_id}", documents=docs)

    knowledge.snapshot = scoped


def test_g2_07_unreadable_documents_are_left_out_altogether(ic: TestClient) -> None:
    identity = enable_membership(ic)
    _hide(ic, {"bob": {"SEM-ARCH-001"}})
    identity.current = team_user("alice")
    full = preview(ic)
    identity.current = team_user("bob")
    proposed = CANDIDATE.replace(
        "См. [[SEM-DATA-003|описание набора данных]].", "См. [[SEM-ARCH-001]], [[SEM-NONE-404]]."
    )
    result = preview(ic, content=proposed)
    assert "SEM-ARCH-001" not in affected(result) and "Демонстрационная архитектура" not in json.dumps(
        result, ensure_ascii=False
    )
    # the id survives only inside the visible text of the reader's own documents (an excerpt of SEM-DEC-005, the
    # author's own proposed text) — never as an item, a title, a revision or a count
    for item in result["potentially_affected"]:
        assert all(e["source_document_id"] != "SEM-ARCH-001" for e in item["evidence"])
        assert item["via"] != "SEM-ARCH-001"
    scrubbed = json.dumps(
        [
            {k: v for k, v in i.items() if k not in ("evidence", "quotes", "why")}
            for i in result["potentially_affected"]
        ]
    )
    assert "SEM-ARCH-001" not in scrubbed
    assert result["summary"]["documents"] == full["summary"]["documents"] - 1
    # a link to a hidden document reads exactly like a link to a missing one (the id is the author's own text)
    added = {c["target_id"]: c for c in changes(result, "link_added")}
    hidden, missing = added["SEM-ARCH-001"], added["SEM-NONE-404"]
    assert {k: v for k, v in hidden.items() if k != "target_id"} == {
        k: v for k, v in missing.items() if k != "target_id"
    }
    assert result["snapshot_fingerprint"] != full["snapshot_fingerprint"]
    # the document itself hidden: 404 exactly like a missing one
    hidden_doc = ic.post(
        "/api/documents/SEM-ARCH-001/impact", json={"base_revision": "x", "proposed_content": CANDIDATE}
    )
    nope = ic.post(
        "/api/documents/SEM-NOPE-404/impact", json={"base_revision": "x", "proposed_content": CANDIDATE}
    )
    assert (
        hidden_doc.status_code == nope.status_code == 404 and hidden_doc.json()["code"] == nope.json()["code"]
    )


# --- M12-G2-09 / 10 / 11: stale input, repeatability, no side effects -------------------------------------------------


def test_g2_09_a_stale_base_revision_is_409_and_changes_nothing(ic: TestClient) -> None:
    drafts = ic.get("/api/drafts").json()
    response = ic.post(
        "/api/documents/SEM-INT-002/impact", json={"base_revision": "0" * 16, "proposed_content": CANDIDATE}
    )
    assert response.status_code == 409 and response.json()["code"] == "impact_stale_revision"
    assert response.json()["details"]["current_revision"] == revision(ic, "SEM-INT-002")
    assert ic.get("/api/drafts").json() == drafts


def test_g2_10_a_repeated_preview_is_identical_and_writes_nothing(kb: Path, ic: TestClient) -> None:
    before_files, before_drafts = tree_digest(kb), ic.get("/api/drafts").json()
    before_links = ic.get("/api/documents/SEM-INT-002/links").json()
    with ic.app.state.container.work.db.read() as conn:  # type: ignore[attr-defined]
        before_audit = conn.execute("SELECT COUNT(*) FROM work_audit_events").fetchone()[0]
    first, second = preview(ic), preview(ic)
    assert first == second
    assert len(first["snapshot_fingerprint"]) == 64
    assert preview(ic, depth=2)["snapshot_fingerprint"] != first["snapshot_fingerprint"]
    assert preview(ic, content=CANDIDATE + "\n")["snapshot_fingerprint"] != first["snapshot_fingerprint"]
    assert tree_digest(kb) == before_files and ic.get("/api/drafts").json() == before_drafts
    with ic.app.state.container.work.db.read() as conn:  # type: ignore[attr-defined]
        assert conn.execute("SELECT COUNT(*) FROM work_audit_events").fetchone()[0] == before_audit
    # M12-G2-11: the preview is not knowledge — links and the graph change only after merge + sync
    preview(ic, content=CANDIDATE.replace("[[SEM-DATA-003|описание набора данных]]", "[[SEM-ARCH-001]]"))
    assert ic.get("/api/documents/SEM-INT-002/links").json() == before_links


def test_the_source_index_being_stale_is_said_out_loud(ic: TestClient) -> None:
    knowledge = ic.app.state.container.knowledge  # type: ignore[attr-defined]
    knowledge.stale_ids = lambda snapshot: frozenset({"sem-int-002"})
    result = preview(ic)
    assert result["source_stale"] is True
    assert any("устарел" in warning for warning in result["warnings"])


@pytest.mark.parametrize(
    ("content", "code"),
    [
        ("не документ", "impact_invalid_content"),
        (CANDIDATE.replace("id: SEM-INT-002", "id: SEM-INT-999"), "impact_document_id_changed"),
    ],
)
def test_invalid_proposed_content_is_422(ic: TestClient, content: str, code: str) -> None:
    response = ic.post(
        "/api/documents/SEM-INT-002/impact",
        json={"base_revision": revision(ic, "SEM-INT-002"), "proposed_content": content},
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == code


# --- the preview of a change proposal ---------------------------------------------------------------------------------


def test_a_proposal_preview_is_the_same_preview_and_409_once_its_base_moved(kb: Path, ic: TestClient) -> None:
    created = ic.post(
        "/api/drafts",
        json={
            "document_id": "SEM-INT-002",
            "base_revision": revision(ic, "SEM-INT-002"),
            "proposed_content": CANDIDATE,
            "reason": "Еженедельная передача",
        },
    )
    assert created.status_code == 201, created.text
    draft_id = created.json()["id"]
    via_draft = ic.get(f"/api/drafts/{draft_id}/impact")
    assert via_draft.status_code == 200, via_draft.text
    assert via_draft.json() == preview(ic)
    # another change of the document lands: the proposal's base is outdated
    path = kb / "SEM-INT-002.md"
    path.write_text(path.read_text(encoding="utf-8") + "\nДобавлено другим автором.\n", encoding="utf-8")
    ic.post("/api/sync")
    stale = ic.get(f"/api/drafts/{draft_id}/impact")
    assert stale.status_code == 409 and stale.json()["code"] == "impact_stale_revision"
    assert ic.get("/api/drafts/not-a-draft/impact").status_code == 404


def test_a_new_document_proposal_shows_the_links_it_brings(kb: Path, ic: TestClient) -> None:
    write_doc(kb, "SEM-WAIT-012.md", _doc("SEM-WAIT-012", "Будущий документ: [[SEM-NEW-013]]."))
    ic.post("/api/sync")
    created = ic.post(
        "/api/authoring/drafts",
        json={
            "template_id": "architecture",
            "metadata": {
                "id": "SEM-NEW-013",
                "title": "Новый документ",
                "owner": "demo-team",
                "status": "draft",
            },
            "body": "# Новый документ\n\nСсылается на [[SEM-INT-002]].\n",
            "reason": "Новый документ",
        },
    )
    assert created.status_code == 201, created.text
    result = ic.get(f"/api/drafts/{created.json()['id']}/impact").json()
    assert result["operation"] == "create" and result["base_revision"] is None
    assert [(c["kind"], c["target_id"]) for c in changes(result, "link_added")] == [
        ("link_added", "SEM-INT-002")
    ]
    waiting = affected(result)["SEM-WAIT-012"]  # its unresolved link starts to work
    assert (waiting["evidence_kind"], waiting["label"]) == ("wikilink_backlink", "related_only")


# --- the feature switch -----------------------------------------------------------------------------------------------


def test_disabled_impact_preview_is_503_and_absent_from_the_session(
    kb: Path, client_factory: Callable[..., TestClient]
) -> None:
    client = client_factory(local_knowledge_dir=kb, work_seed_demo=False, impact_preview_enabled=False)
    response = client.post(
        "/api/documents/SEM-INT-002/impact",
        json={"base_revision": revision(client, "SEM-INT-002"), "proposed_content": CANDIDATE},
    )
    assert response.status_code == 503 and response.json()["code"] == "feature_disabled"
    assert client.get("/api/session").json()["features"]["impact_preview"] is False


# --- the GitLab test double: a preview never writes ------------------------------------------------------------------


def test_g2_10_a_preview_on_gitlab_reads_only(gitlab: Any) -> None:
    from tests.support.gitlab_env import DOC

    doc = gitlab.doc()
    branches, commits, mrs = dict(gitlab.state.branches), len(gitlab.state.commits), len(gitlab.state.mrs)
    gitlab.state.requests.clear()
    proposed = doc["raw"].replace("\n## ", "\nДобавлено в предпросмотре.\n\n## ", 1)
    response = gitlab.client.post(
        f"/api/documents/{DOC}/impact", json={"base_revision": doc["revision"], "proposed_content": proposed}
    )
    assert response.status_code == 200, response.text
    assert response.json()["side_effects"] == ZERO_SIDE_EFFECTS
    assert [m for m, _ in gitlab.state.requests if m in ("POST", "PUT", "DELETE")] == []
    assert (dict(gitlab.state.branches), len(gitlab.state.commits), len(gitlab.state.mrs)) == (
        branches,
        commits,
        mrs,
    )
    assert gitlab.client.get("/api/drafts").json()["total"] == 0


def test_a_field_change_is_what_the_front_matter_says_not_a_derived_value(kb: Path, ic: TestClient) -> None:
    # no `summary` in the YAML: the catalog derives one from the first paragraph — editing the text is not a field change
    write_doc(kb, "SEM-PLAIN-014.md", _doc("SEM-PLAIN-014", "Модуль C ежедневно читает справочник."))
    ic.post("/api/sync")
    raw = _raw(ic, "SEM-PLAIN-014")
    result = preview(ic, "SEM-PLAIN-014", raw.replace("ежедневно читает", "еженедельно читает"))
    assert changes(result, "field_changed") == []
    assert [c["section"] for c in changes(result, "text_change")] == ["Документ SEM-PLAIN-014"]


# --- independent review of G2 (findings 1–12): each fixed behaviour is pinned here -----------------------------------


def _entity_kb(tmp_path: Path, client_factory: Callable[..., TestClient], docs: dict[str, str]) -> TestClient:
    root = tmp_path / "ek" / "knowledge"
    for doc_id, text in docs.items():
        write_doc(root, f"{doc_id}.md", text)
    return client_factory(local_knowledge_dir=root, work_seed_demo=False)


PAIR = (
    "entities:\n  - key: INT-PAIR-DEMO\n    kind: integration\n    name: Поток пары\n"
    "  - key: SYS-PAIR-DEMO\n    kind: system\n    name: Система пары\n"
)
PAIR_USE = (
    "entity_relations:\n  - subject: INT-PAIR-DEMO\n    predicate: reads_from\n    object: SYS-PAIR-DEMO\n"
)


def test_review_1_a_large_reworded_document_is_diffed_quickly(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    """Every paragraph reworded in a ~140 KB document (blank lines repeat): the line diff must not go cubic."""
    root = tmp_path / "big" / "knowledge"
    body = "\n\n".join(f"Абзац {n}: модуль ежедневно передаёт метаданные набора {n}." for n in range(1000))
    write_doc(root, "BIG-X-001.md", _doc("BIG-X-001", body))
    client = client_factory(local_knowledge_dir=root, work_seed_demo=False)
    raw = _raw(client, "BIG-X-001")
    started = time.monotonic()
    result = preview(client, "BIG-X-001", raw.replace("ежедневно", "еженедельно"))
    assert time.monotonic() - started < 4
    assert changes(result, "text_change")


def test_review_2_a_declaration_that_becomes_incompatible_may_require_review(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    client = _entity_kb(
        tmp_path,
        client_factory,
        {
            "KIND-X-001": _doc("KIND-X-001", "Объявляет поток и систему.", PAIR),
            "KIND-Y-002": _doc("KIND-Y-002", "Поток пары читает систему пары.", PAIR_USE),
        },
    )
    as_system = _raw(client, "KIND-X-001").replace(
        "  - key: INT-PAIR-DEMO\n    kind: integration", "  - key: INT-PAIR-DEMO\n    kind: system"
    )
    result = preview(client, "KIND-X-001", as_system)
    use = affected(result)["KIND-Y-002"]  # «INT-PAIR-DEMO reads_from SYS-PAIR-DEMO» no longer fits the kinds
    assert (use["evidence_kind"], use["label"]) == ("entity_reference", "may_require_review")
    assert use["evidence"][0]["field"] == "entity_relations[0]"
    assert "INT-PAIR-DEMO" in use["why"]


def test_review_6_7_depth_two_explains_truly_and_one_declaration_is_one_evidence(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    client = _entity_kb(
        tmp_path,
        client_factory,
        {
            "PAIR-X-001": _doc("PAIR-X-001", "Объявляет поток и систему.", PAIR),
            "PAIR-Y-002": _doc("PAIR-Y-002", "Использует поток пары.", PAIR_USE),
            "PAIR-Z-003": _doc("PAIR-Z-003", "См. [[PAIR-Y-002]]."),
        },
    )
    result = preview(client, "PAIR-X-001", _raw(client, "PAIR-X-001").replace(PAIR, ""), depth=2)
    docs = affected(result)
    y = docs["PAIR-Y-002"]
    assert len(y["evidence"]) == 1  # subject and object both lost: still ONE declaration
    z = docs["PAIR-Z-003"]
    assert z["depth"] == 2 and z["via"] == "PAIR-Y-002"
    assert "сам ссылается на изменяемый документ" not in z["why"] and "PAIR-Y-002" in z["why"]


def test_review_5_a_status_raised_by_the_change_is_only_related(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    client = _entity_kb(
        tmp_path,
        client_factory,
        {"RISE-X-001": _doc("RISE-X-001", "Черновик объявляет поток.", PAIR, status="draft")},
    )
    raw = _raw(client, "RISE-X-001")
    result = preview(client, "RISE-X-001", raw.replace("status: draft", "status: approved", 1))
    raised = affected(result, "entity")["ent:integration:INT-PAIR-DEMO"]
    assert raised["label"] == "related_only"  # declared → verified is not a loss
    assert [c for c in result["changes"] if c["kind"] == "entity_status_changed"]


def test_review_3_cut_changes_are_said_and_entity_changes_are_kept(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    client = _entity_kb(
        tmp_path, client_factory, {"CUT-X-001": _doc("CUT-X-001", "Объявляет поток и систему.", PAIR)}
    )
    raw = _raw(client, "CUT-X-001").replace(PAIR, "")
    many = raw + "\n" + " ".join(f"[[MISS-{n:03d}]]" for n in range(260)) + "\n"
    result = preview(client, "CUT-X-001", many)
    assert [c for c in result["changes"] if c["kind"] == "entity_removed"]
    assert result["truncated"] is True
    assert any("изменени" in w and "не все" in w for w in result["warnings"])


def test_review_4_template_and_updated_at_are_reported(ic: TestClient) -> None:
    raw = _raw(ic, "SEM-GUIDE-008")
    proposed = raw.replace(
        "status: approved\n", "status: approved\ntemplate: dataset\nupdated_at: 2026-12-01\n", 1
    )
    fields = {c["field"] for c in changes(preview(ic, "SEM-GUIDE-008", proposed), "field_changed")}
    assert {"template", "updated_at"} <= fields


def test_review_8_a_new_document_says_the_real_task_state(
    kb: Path, client_factory: Callable[..., TestClient]
) -> None:
    client = client_factory(local_knowledge_dir=kb, work_seed_demo=False, task_system="disabled")
    templates = client.get("/api/authoring/templates").json()
    skeleton = next(t["skeleton"] for t in templates if t["id"] == "architecture")
    created = client.post(
        "/api/authoring/drafts",
        json={
            "template_id": "architecture",
            "metadata": {"id": "SEM-NEW-077", "title": "Новый документ", "owner": "demo-team"},
            "body": f"# Новый документ\n\nСм. [[SEM-INT-002]].\n\n{skeleton}",
            "reason": "Новый документ для проверки состояния задач",
        },
    )
    assert created.status_code == 201, created.text
    result = client.get(f"/api/drafts/{created.json()['id']}/impact").json()
    assert result["operation"] == "create" and result["tasks_state"] == "disabled"


def test_review_10_the_request_is_bounded_like_a_draft(ic: TestClient) -> None:
    response = ic.post(
        "/api/documents/SEM-INT-002/impact",
        json={"base_revision": revision(ic, "SEM-INT-002"), "proposed_content": "x" * (512 * 1024 + 1)},
    )
    # refused unread: the request model bounds the text like a draft, before it is parsed
    assert response.status_code == 422 and response.json()["code"] != "impact_invalid_content"
