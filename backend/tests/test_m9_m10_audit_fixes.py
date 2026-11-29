"""Findings of the independent M9 + M10 audit (2026-11-28), each pinned by a test that failed before its fix.
Synthetic documents only."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.records import assemble_snapshot
from app.domain.models import UserContext
from app.services.entity_graph import EntityGraphService, build_entity_graph
from app.services.relationship_discovery.extract import Registry, SourceText, extract_model, extract_rules
from tests.conftest import write_doc
from tests.test_entity_graph import record, snapshot
from tests.test_relationship_discovery import API, candidates, doc, review, run
from tests.test_relationship_extraction import FakeModel


# --- I1: a model hypothesis must state the predicate, endpoints match on word boundaries -----------------------------
def test_i1_a_quote_that_names_both_endpoints_but_not_the_relation_is_dropped() -> None:
    text = "# T\n\nINT-NAMING-A and DS-NAMING-A share a naming convention.\n"
    source = SourceText("DEMO-I1", "r", "approved", "t", text)
    reply = {
        "relations": [
            {
                "subject": "INT-NAMING-A",
                "subject_kind": "integration",
                "predicate": "writes_to",
                "object": "DS-NAMING-A",
                "object_kind": "dataset",
                "quote": "INT-NAMING-A and DS-NAMING-A share a naming convention",
            },
            {
                "subject": "INT-NAMING",
                "subject_kind": "integration",
                "predicate": "writes_to",
                "object": "DS-NAMING-A",
                "object_kind": "dataset",
                "quote": "INT-NAMING-A and DS-NAMING-A share a naming convention",
            },
        ]
    }
    result = asyncio.run(extract_model(source, Registry(), FakeModel(reply)))
    assert result.candidates == []
    assert sorted(u.reason for u in result.unsupported) == ["endpoint_not_in_quote", "predicate_not_in_quote"]


# --- I2: unapproved declarations never shape verified rows ---------------------------------------------------------------
CORE = "entities:\n  - key: SYS-CORE-DEMO\n    kind: system\n    name: Core\n  - key: INT-CORE-DEMO\n    kind: integration\n    name: Core flow\n"


def test_i2_a_draft_alias_or_kind_clash_does_not_change_verified_edges() -> None:
    approved = record("DEMO-I2-A", CORE, "# Ядро\n\nСистема Core и её поток.\n")
    uses = record(
        "DEMO-I2-B",
        "entity_relations:\n  - subject: INT-CORE-DEMO\n    predicate: reads_from\n    object: Hub\n",
        "# Использование\n\nПоток читает из Hub.\n",
    )
    by_key = record(
        "DEMO-I2-E",
        "entity_relations:\n  - subject: INT-CORE-DEMO\n    predicate: reads_from\n    object: SYS-CORE-DEMO\n",
        "# По ключу\n\nПоток читает из системы по ключу.\n",
    )
    draft_alias = record(
        "DEMO-I2-C",
        "entities:\n  - key: SYS-CORE-DEMO\n    kind: system\n    name: Core\n    aliases: [Hub]\n    description: черновое описание\n",
        "# Черновик\n\nПредложение назвать Core словом Hub.\n",
        status="draft",
    )
    graph = build_entity_graph(snapshot(approved, uses, draft_alias), "g1")
    via_alias = [r for r in graph.relations if any(e.field == "entity_relations[0]" for e in r.evidence)]
    assert (
        via_alias and via_alias[0].status == "declared"
    )  # resolved only through a draft alias: never verified
    core = graph.entities["ent:system:SYS-CORE-DEMO"]
    assert core.status == "verified" and core.aliases == () and core.description is None
    clash = record(
        "DEMO-I2-D",
        "entities:\n  - key: SYS-CORE-DEMO\n    kind: dataset\n    name: Core table\n",
        "# Clash\n\nЧерновик с тем же ключом.\n",
        status="draft",
    )
    graph = build_entity_graph(snapshot(approved, by_key, clash), "g1")
    edge = graph.relation("ent:integration:INT-CORE-DEMO", "reads_from", "ent:system:SYS-CORE-DEMO")
    assert edge is not None and edge.status == "verified"  # a draft cannot knock a verified edge out


# --- I3: the stale fallback never serves another reader's projection ----------------------------------------------------
def test_i3_the_fallback_fails_closed_for_a_reader_with_a_different_view() -> None:
    from app.errors import ApiError

    public = record(
        "DEMO-I3-P",
        "entities:\n  - key: SYS-I3-DEMO\n    kind: system\n    name: Публичное\n",
        "# P\n\nПубличная система.\n",
        status="draft",
    )
    secret = record(
        "DEMO-I3-S",
        "entities:\n  - key: SYS-I3-DEMO\n    kind: system\n    name: Секретное имя\n    aliases: [SecretAlias]\n",
        "# S\n\nСекретная система.\n",
    )
    full, guest = snapshot(public, secret), snapshot(public)

    class Knowledge:
        async def snapshot(self, user: UserContext) -> Any:
            return full if user.user_id == "owner" else guest

        def generation_label(self, _: Any) -> str:
            return "g1"

    service = EntityGraphService(Knowledge())  # type: ignore[arg-type]
    asyncio.run(service.graph(UserContext(user_id="owner", display_name="o")))
    service.builder = lambda *_: (_ for _ in ()).throw(RuntimeError("injected"))
    with pytest.raises(ApiError) as refused:
        asyncio.run(service.graph(UserContext(user_id="guest", display_name="g")))
    assert refused.value.status_code == 503 and refused.value.code == "entity_graph_unavailable"


# --- I4, M3, M4: candidate payloads follow the reader; stale negatives retire; only verified entities resolve -----------
@pytest.fixture
def kb(workspace: Path) -> Path:
    write_doc(
        workspace,
        "DEMO-RD-A.md",
        doc("DEMO-RD-A", "# A\n\nINT-ALPHA-DEMO writes into dataset DATASET-SECRET-DEMO.\n"),
    )
    write_doc(
        workspace,
        "DEMO-RD-S.md",
        doc(
            "DEMO-RD-S",
            "# S\n\nСекретный датасет.\n",
            extra="entities:\n  - key: DATASET-SECRET-DEMO\n    kind: dataset\n    name: Секрет\n",
        ),
    )
    return workspace


def _scoped(client: TestClient, hidden: str) -> None:
    container = client.app.state.container  # type: ignore[attr-defined]
    knowledge = container.knowledge
    full = asyncio.run(knowledge.snapshot(UserContext(user_id="local-demo-user", display_name="d")))
    guest = assemble_snapshot([d for d in full.documents.values() if d.id != hidden], full.version + "-g", [])

    async def scoped(user: UserContext) -> Any:
        return full if user.user_id == "local-demo-user" else guest

    knowledge.snapshot = scoped
    from tests.support.work_identity import ServerSideTestIdentity

    identity = ServerSideTestIdentity()
    identity.current = UserContext(user_id="guest", display_name="Guest", roles=[], is_demo=True)
    container.identity = identity


def test_i4_a_candidate_never_reveals_an_entity_the_reader_cannot_see(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    client = client_factory()
    run(client, mode="rules")
    owner_view = next(c for c in candidates(client) if c["source_doc_id"] == "DEMO-RD-A")
    assert owner_view["object"]["entity_id"] == "ent:dataset:DATASET-SECRET-DEMO"
    _scoped(client, "DEMO-RD-S")
    page = client.get(f"{API}/candidates", params={"state": "all"}).text
    detail = client.get(f"{API}/candidates/{owner_view['id']}").text
    for leaked in ("ent:dataset:DATASET-SECRET-DEMO", "Секрет"):
        assert leaked not in page and leaked not in detail


def test_m4_discovery_resolves_only_against_verified_entities(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(
        workspace,
        "DEMO-M4-D.md",
        doc(
            "DEMO-M4-D",
            "# Черновик\n\nОбъявление.\n",
            status="draft",
            extra="entities:\n  - key: DATASET-DRAFT-DEMO\n    kind: dataset\n    name: Черновой датасет\n",
        ),
    )
    write_doc(
        workspace,
        "DEMO-M4-A.md",
        doc("DEMO-M4-A", "# A\n\nINT-M4-DEMO writes into dataset DATASET-DRAFT-DEMO.\n"),
    )
    client = client_factory()
    run(client, mode="rules")
    (cand,) = candidates(client, document_id="DEMO-M4-A")
    assert cand["object"]["resolution"] == "new" and cand["object"]["entity_id"] is None


def test_m3_a_denial_from_an_older_revision_is_no_longer_a_conflict(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    write_doc(
        kb,
        "DEMO-RD-C.md",
        doc("DEMO-RD-C", "# C\n\nINT-ALPHA-DEMO does not write into DATASET-SECRET-DEMO.\n"),
    )
    client = client_factory()
    run(client, mode="rules")
    assert next(c for c in candidates(client) if c["source_doc_id"] == "DEMO-RD-A")["conflicts"]
    write_doc(kb, "DEMO-RD-C.md", doc("DEMO-RD-C", "# C\n\nТекст исправлен: отрицания больше нет.\n"))
    client.post("/api/index/sync")
    assert next(c for c in candidates(client) if c["source_doc_id"] == "DEMO-RD-A")["conflicts"] == []


# --- I5, M1, M2: edits stay grounded; a collision is 409; a wrong client revision does not persist «stale» -------------
@pytest.fixture
def two(workspace: Path) -> Path:
    write_doc(
        workspace,
        "DEMO-RD-E.md",
        doc(
            "DEMO-RD-E",
            "# E\n\nINT-EDIT-DEMO writes into dataset DS-EDIT-ONE.\n\nINT-EDIT-DEMO loads data into dataset DS-EDIT-TWO.\n",
        ),
    )
    return workspace


def test_i5_an_edit_cannot_point_an_endpoint_at_an_entity_the_quote_does_not_name(
    client_factory: Callable[..., TestClient], two: Path
) -> None:
    client = client_factory()
    run(client, mode="rules")
    cand = next(c for c in candidates(client) if c["object"]["label"] == "DS-EDIT-ONE")
    refused = review(
        client,
        cand,
        "edit",
        edit={"subject": {"key": "INT-PHANTOM-DEMO", "kind": "integration", "name": "Фантом"}},
    )
    assert refused.status_code == 422 and refused.json()["code"] == "endpoint_not_in_quote"


def test_m1_an_edit_into_an_existing_relation_is_409_not_500(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(
        workspace,
        "DEMO-RD-M1.md",
        doc("DEMO-RD-M1", "# M1\n\nINT-EDIT-DEMO writes into DS-EDIT-ONE and DS-EDIT-TWO.\n"),
    )
    client = client_factory()
    run(client, mode="rules")
    two = next(
        c for c in candidates(client, document_id="DEMO-RD-M1") if c["object"]["label"] == "DS-EDIT-TWO"
    )
    # grounded (DS-EDIT-ONE is named in the same quote) but it is the other candidate's relation
    clash = review(
        client, two, "edit", edit={"object": {"key": "DS-EDIT-ONE", "kind": "dataset", "name": "DS-EDIT-ONE"}}
    )
    assert clash.status_code == 409 and clash.json()["code"] == "candidate_duplicate", clash.text


def test_m2_a_wrong_client_revision_on_an_unchanged_source_does_not_mark_the_candidate_stale(
    client_factory: Callable[..., TestClient], two: Path
) -> None:
    client = client_factory()
    run(client, mode="rules")
    cand = candidates(client, document_id="DEMO-RD-E")[0]
    wrong = client.post(
        f"{API}/candidates/{cand['id']}/review",
        json={
            "action": "accept",
            "expected_source_revision": "sha256:old",
            "expected_revision": cand["revision"],
        },
    )
    assert wrong.status_code == 409 and wrong.json()["code"] == "candidate_stale"
    after = client.get(f"{API}/candidates/{cand['id']}").json()
    assert after["review_state"] == "pending_review" and after["events"] == []


# --- I6: negation across the clause ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "sentence",
    [
        "INT-NEG-DEMO does not, in the current synthetic configuration, write into DS-NEG-DEMO.",
        "It is not true that INT-NEG-DEMO writes into DS-NEG-DEMO.",
        "Неверно, что INT-NEG-DEMO записывает данные в DS-NEG-DEMO.",
    ],
)
def test_i6_a_negated_clause_is_never_a_positive_candidate(sentence: str) -> None:
    result = extract_rules(SourceText("DEMO-I6", "r", "approved", "t", f"# T\n\n{sentence}\n"), Registry())
    assert result.candidates == [] and len(result.negatives) == 1


def test_i6_a_contrast_keeps_the_positive_clause() -> None:
    text = "# T\n\nINT-NEG-DEMO writes into DS-NEG-ONE but does not write into DS-NEG-TWO.\n"
    result = extract_rules(SourceText("DEMO-I6", "r", "approved", "t", text), Registry())
    assert [(c.object.label) for c in result.candidates] == ["DS-NEG-ONE"]
    assert [n.object.label for n in result.negatives] == ["DS-NEG-TWO"]


# --- M5: a long sentence still yields a valid quote -------------------------------------------------------------------
def test_m5_a_sentence_longer_than_a_quote_is_cut_around_the_endpoints() -> None:
    filler = " ".join(["synthetic"] * 120)
    text = f"# T\n\nAccording to the {filler} notes, INT-LONG-DEMO writes into DS-LONG-DEMO every night as planned.\n"
    (cand,) = extract_rules(SourceText("DEMO-M5", "r", "approved", "t", text), Registry()).candidates
    assert len(cand.excerpt) <= 500 and "INT-LONG-DEMO" in cand.excerpt and "DS-LONG-DEMO" in cand.excerpt
    assert text[cand.start_offset : cand.end_offset] == cand.excerpt


# --- I7, M6: a rejected draft reopens its candidates; submit is all-or-nothing ----------------------------------------
def test_i7_a_rejected_draft_reopens_its_candidate_for_a_new_decision(
    client_factory: Callable[..., TestClient], two: Path
) -> None:
    """I7 as tightened by the independent M8–M10 audit (DEF-45): the candidate of a rejected draft is reopened — shown
    as `draft_rejected` with a journal entry, not silently «accepted» again — and after a new accept a resubmission
    creates a NEW draft."""
    client = client_factory()
    run(client, mode="rules")
    cand = next(c for c in candidates(client) if c["object"]["label"] == "DS-EDIT-ONE")
    review(client, cand, "accept")
    first = client.post(
        f"{API}/candidates/submit", json={"candidate_ids": [cand["id"]], "client_request_id": "i7-submit-01"}
    ).json()
    proposal_id = first["proposals"][0]["id"]
    assert client.post(f"/api/drafts/{proposal_id}/reject", json={"comment": "Не то"}).status_code == 200
    reopened = client.get(f"{API}/candidates/{cand['id']}").json()
    assert reopened["review_state"] == "draft_rejected"
    assert (
        reopened["events"][-1]["action"] == "draft_rejected" and reopened["events"][-1]["reason"] == "Не то"
    )
    assert review(client, reopened, "accept").status_code == 200
    again = client.post(
        f"{API}/candidates/submit", json={"candidate_ids": [cand["id"]], "client_request_id": "i7-submit-02"}
    ).json()
    assert again["proposals"][0]["id"] != proposal_id and again["proposals"][0]["status"] == "draft"


def test_m6_submit_creates_nothing_when_one_document_cannot_be_declared(
    client_factory: Callable[..., TestClient], two: Path
) -> None:
    write_doc(
        two, "DEMO-RD-F.md", doc("DEMO-RD-F", "# F\n\nINT-OTHER-DEMO writes into dataset DS-OTHER-DEMO.\n")
    )
    client = client_factory()
    run(client, mode="rules")
    good = next(c for c in candidates(client) if c["object"]["label"] == "DS-EDIT-ONE")
    bad = next(c for c in candidates(client) if c["source_doc_id"] == "DEMO-RD-F")
    review(client, good, "accept")
    review(client, bad, "accept")
    container = client.app.state.container  # type: ignore[attr-defined]
    row = container.relationship_discovery.store.candidate(bad["id"])
    container.relationship_discovery.store.update_candidate(
        bad["id"], row["revision"], excerpt="this quote is not in the document at all"
    )
    before = len(client.get("/api/drafts").json()["items"])
    refused = client.post(
        f"{API}/candidates/submit",
        json={"candidate_ids": [good["id"], bad["id"]], "client_request_id": "m6-submit-01"},
    )
    assert refused.status_code == 422
    assert len(client.get("/api/drafts").json()["items"]) == before
    assert client.get(f"{API}/candidates/{good['id']}").json()["review_state"] == "accepted_for_submission"
