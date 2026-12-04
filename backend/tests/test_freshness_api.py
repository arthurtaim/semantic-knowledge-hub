"""M12-G1 freshness through the API: the catalog (`freshness`, `needs_review`, `freshness_reason`, `sort=next_review`),
the document tree, `GET /api/documents/{id}/freshness` and «Подтвердить актуальность» — an ordinary change proposal
that changes ONLY `reviewed_at`, never a direct write. Synthetic fixtures (fixtures/m12_governance)."""

from __future__ import annotations

import asyncio
import difflib
import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.base import KnowledgeSnapshot, SyncInfo
from app.adapters.knowledge.records import assemble_snapshot, build_record
from app.domain.freshness import DEFAULT_POLICY
from app.domain.models import DocumentRecord, UserContext
from app.services.knowledge import DocumentQuery, KnowledgeService

from .conftest import PROJECT_ROOT

TODAY = date(2026, 12, 4)
M12_DOCS = PROJECT_ROOT / "fixtures" / "m12_governance" / "docs"
# «Требует проверки» = the human review date is due, missing or invalid; a missing level or owner is its own reason
# (filterable through `freshness_reason`), so an unclassified but recently reviewed document is not flagged.
NEEDS_REVIEW = ["SEM-ARCH-001", "SEM-NOTE-006", "SEM-RUN-004"]


@pytest.fixture
def m12_client(tmp_path: Path, client_factory: Callable[..., TestClient]) -> TestClient:
    knowledge = tmp_path / "m12" / "knowledge"
    knowledge.mkdir(parents=True)
    for path in sorted(M12_DOCS.glob("*.md")):
        shutil.copyfile(path, knowledge / path.name)
    client = client_factory(local_knowledge_dir=knowledge)
    client.app.state.container.knowledge.today = lambda: TODAY  # type: ignore[attr-defined]
    return client


def _items(client: TestClient, **params: Any) -> list[dict[str, Any]]:
    response = client.get("/api/documents", params={"size": 50, **params})
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


# --- catalog ------------------------------------------------------------------------------------------------------


def test_every_summary_carries_the_freshness_of_its_revision(m12_client: TestClient) -> None:
    by_id = {item["id"]: item for item in _items(m12_client)}
    arch = by_id["SEM-ARCH-001"]
    assert arch["freshness"] == {
        "state": "overdue_for_review",
        "reasons": ["review_deadline_passed"],
        "needs_review": True,
        "reviewed_at": "2026-03-01",
        "next_review_at": "2026-05-30",
        "interval_days": 90,
        "deadline_basis": "importance",
        "policy_version": "freshness_policy/1",
        "source_revision": arch["revision"],
        "evaluated_on": "2026-12-04",
    }
    # the legacy field is the projection of the same evaluation
    assert arch["review_state"] == "stale"
    assert by_id["SEM-DEC-005"]["freshness"]["state"] == "current"
    assert by_id["SEM-DEC-005"]["review_state"] == "ok"
    assert by_id["SEM-DEC-007"]["freshness"]["state"] == "deprecated_document"
    assert by_id["SEM-GUIDE-008"]["freshness"]["state"] == "needs_classification"
    assert by_id["SEM-GUIDE-008"]["freshness"]["needs_review"] is False
    # status and importance are untouched by the evaluation
    assert (by_id["SEM-DEC-007"]["status"], by_id["SEM-GUIDE-008"]["importance"]) == ("deprecated", None)


def test_needs_review_filter_lists_only_documents_with_a_reason(m12_client: TestClient) -> None:
    assert sorted(i["id"] for i in _items(m12_client, needs_review="true")) == NEEDS_REVIEW
    assert sorted(i["id"] for i in _items(m12_client, freshness_reason="owner_missing")) == ["SEM-NOTE-006"]
    assert sorted(
        i["id"] for i in _items(m12_client, freshness_reason="importance_missing,review_date_missing")
    ) == ["SEM-GUIDE-008", "SEM-NOTE-006"]
    bogus = m12_client.get("/api/documents", params={"freshness_reason": "bogus"})
    assert bogus.status_code == 400 and bogus.json()["code"] == "invalid_filter"


def test_sort_by_next_review_puts_the_earliest_deadline_first_and_undated_last(
    m12_client: TestClient,
) -> None:
    order = [i["id"] for i in _items(m12_client, sort="next_review")]
    assert order[:5] == ["SEM-ARCH-001", "SEM-RUN-004", "SEM-DEC-005", "SEM-INT-002", "SEM-DATA-003"]
    assert set(order[5:]) == {"SEM-DEC-007", "SEM-GUIDE-008", "SEM-NOTE-006"}


def test_the_tree_carries_freshness_and_keeps_the_attention_rule(m12_client: TestClient) -> None:
    tree = m12_client.get("/api/documents/tree").json()
    entries = tree["documents"]
    assert entries["SEM-NOTE-006"]["freshness"]["reasons"] == ["review_date_missing", "owner_missing"]
    # attention keeps its pre-M12 inputs (status, review_state, owner) — an unclassified document is not flagged
    assert entries["SEM-GUIDE-008"]["attention"] is False
    assert entries["SEM-ARCH-001"]["attention"] is True


def test_freshness_endpoint_returns_the_policy_and_404s_like_a_missing_document(
    m12_client: TestClient,
) -> None:
    data = m12_client.get("/api/documents/SEM-ARCH-001/freshness").json()
    assert data["document_id"] == "SEM-ARCH-001" and data["importance"] == "t1"
    assert data["freshness"]["state"] == "overdue_for_review"
    assert data["policy"] == {
        "version": "freshness_policy/1",
        "days": {"t1": 90, "t2": 180, "t3": 365, "t4": 730},
        "general_limit_days": 180,
    }
    assert data["status_changes_automatically"] is False
    missing = m12_client.get("/api/documents/SEM-NOPE-404/freshness")
    assert missing.status_code == 404 and missing.json()["code"] == "document_not_found"


# --- access: a hidden document leaks nothing ------------------------------------------------------------------------

OWNER = UserContext(user_id="owner", display_name="Owner", roles=["restricted"])
GUEST = UserContext(user_id="guest", display_name="Guest", roles=[])


def _record(
    doc_id: str, front: str, body: str = "Содержимое тестового документа достаточной длины."
) -> DocumentRecord:
    built = build_record(
        f"---\nid: {doc_id}\ntitle: Документ {doc_id}\ntype: process\nstatus: approved\n{front}"
        f"tags: [test]\nsynthetic: true\n---\n\n# {doc_id}\n\n{body}\n".encode(),
        path=f"{doc_id}.md",
        source="local",
        source_uri_for="local://{id}",
        revision=f"r-{doc_id}",
        updated_at=None,
        is_demo=True,
        issues=[],
    )
    assert built is not None
    return built


class _Scoped:
    def __init__(self, by_user: dict[str, KnowledgeSnapshot]) -> None:
        self._by_user = by_user

    async def snapshot(self, user: UserContext) -> KnowledgeSnapshot:
        return self._by_user[user.user_id]

    def sync_info(self) -> SyncInfo:
        return SyncInfo(state="fresh", message="")


class _NoIndex:
    generation = 1

    def sync(self, snapshot: KnowledgeSnapshot, full: bool = False) -> None:
        return None


def test_hidden_documents_are_neither_rows_nor_counts_of_needs_review() -> None:
    public = _record("PUB-A-001", "owner: team-a\nimportance: t1\nreviewed_at: 2026-01-01\n")
    secret = _record("SEC-B-001", "owner: unassigned\nimportance: t1\nreviewed_at: 2025-01-01\n")
    full = assemble_snapshot([public, secret], "v1", [])
    guest = assemble_snapshot([public], "v1-guest", [])
    service = KnowledgeService(
        _Scoped({"owner": full, "guest": guest}),  # type: ignore[arg-type]
        _NoIndex(),  # type: ignore[arg-type]
        review_stale_days=180,
        freshness_policy=DEFAULT_POLICY,
    )
    service.today = lambda: TODAY
    query = DocumentQuery(size=100, needs_review=True)
    guest_page = asyncio.run(service.list_documents(GUEST, query))
    owner_page = asyncio.run(service.list_documents(OWNER, query))
    assert [d.id for d in guest_page.items] == ["PUB-A-001"] and guest_page.total == 1
    assert sorted(d.id for d in owner_page.items) == ["PUB-A-001", "SEC-B-001"]
    owner_only = DocumentQuery(size=100, freshness_reasons=frozenset({"owner_missing"}))
    assert asyncio.run(service.list_documents(GUEST, owner_only)).total == 0
    tree = asyncio.run(service.document_tree(GUEST))
    assert set(tree.documents) == {"PUB-A-001"} and tree.total == 1


def test_a_hidden_document_is_404_like_a_missing_one_before_any_409_or_422(m12_client: TestClient) -> None:
    """`GET …/freshness` and the confirmation read the reader's snapshot: a document the reader cannot see answers
    exactly like a missing one — before the revision (409) and the body (422) are looked at — and creates nothing."""
    container = m12_client.app.state.container  # type: ignore[attr-defined]
    revision = m12_client.get("/api/documents/SEM-ARCH-001").json()["revision"]
    original = container.repository.snapshot

    async def without_arch(user: UserContext) -> KnowledgeSnapshot:
        snapshot: KnowledgeSnapshot = await original(user)
        docs = {k: v for k, v in snapshot.documents.items() if k != "sem-arch-001"}
        return KnowledgeSnapshot(version=f"{snapshot.version}-hidden", documents=docs)

    container.repository.snapshot = without_arch
    drafts = m12_client.get("/api/drafts").json()
    for doc_id in ("SEM-ARCH-001", "SEM-NOPE-404"):
        detail = m12_client.get(f"/api/documents/{doc_id}/freshness")
        assert detail.status_code == 404 and detail.json()["code"] == "document_not_found"
        # the right revision, a stale one (else 409) and a future date (else 422): all the same 404
        for overrides in ({}, {"base_revision": "0" * 16}, {"reviewed_at": "2999-01-01"}):
            body = {
                "base_revision": revision,
                "reviewed_at": "2026-12-04",
                "reason": "Перечитал архитектуру, расхождений с текущей схемой нет.",
                "policy_version": "freshness_policy/1",
            } | overrides
            response = m12_client.post(f"/api/documents/{doc_id}/freshness/confirm", json=body)
            assert response.status_code == 404 and response.json()["code"] == "document_not_found", (
                response.text
            )
    hidden = m12_client.get("/api/documents/SEM-ARCH-001/freshness").json()
    missing = m12_client.get("/api/documents/SEM-NOPE-404/freshness").json()
    # the same answer as for a missing id (the message only repeats the id the reader typed)
    del hidden["request_id"], missing["request_id"]
    assert str(hidden).replace("SEM-ARCH-001", "SEM-NOPE-404") == str(missing)
    assert m12_client.get("/api/drafts").json() == drafts


# --- «Подтвердить актуальность»: an ordinary proposal -------------------------------------------------------------


def _confirm(client: TestClient, doc_id: str, **overrides: Any) -> Any:
    doc = client.get(f"/api/documents/{doc_id}").json()
    body = {
        "base_revision": doc["revision"],
        "reviewed_at": "2026-12-04",
        "reason": "Перечитал архитектуру, расхождений с текущей схемой нет.",
        "policy_version": "freshness_policy/1",
    } | overrides
    return client.post(f"/api/documents/{doc_id}/freshness/confirm", json=body)


def test_confirmation_is_a_draft_proposal_that_changes_only_reviewed_at(m12_client: TestClient) -> None:
    before = m12_client.get("/api/documents/SEM-ARCH-001").json()
    response = _confirm(m12_client, "SEM-ARCH-001")
    assert response.status_code == 201, response.text
    proposal = response.json()
    assert proposal["status"] == "draft" and proposal["document_id"] == "SEM-ARCH-001"
    assert proposal["reason"].startswith(
        "Подтверждение актуальности: проверено 2026-12-04 (было 2026-03-01)."
    )
    changed = [
        line
        for line in difflib.unified_diff(
            proposal["base_content"].split("\n"), proposal["proposed_content"].split("\n"), lineterm="", n=0
        )
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]
    assert changed == ["-reviewed_at: 2026-03-01", "+reviewed_at: 2026-12-04"]
    # nothing is knowledge before review, MR, merge and sync
    after = m12_client.get("/api/documents/SEM-ARCH-001").json()
    assert after["reviewed_at"] == before["reviewed_at"] == "2026-03-01"
    assert after["freshness"]["state"] == "overdue_for_review"


def test_a_never_reviewed_document_gets_the_line_inserted(m12_client: TestClient) -> None:
    response = _confirm(m12_client, "SEM-NOTE-006")
    assert response.status_code == 201, response.text
    proposal = response.json()
    assert "\nreviewed_at: 2026-12-04\n" in proposal["proposed_content"]
    assert (
        proposal["proposed_content"].replace("reviewed_at: 2026-12-04\n", "", 1) == proposal["base_content"]
    )


def test_deleting_the_draft_leaves_reviewed_at_unchanged(m12_client: TestClient) -> None:
    proposal = _confirm(m12_client, "SEM-ARCH-001").json()
    assert m12_client.delete(f"/api/drafts/{proposal['id']}").status_code in (200, 204)
    assert m12_client.get("/api/documents/SEM-ARCH-001").json()["reviewed_at"] == "2026-03-01"


def test_a_stale_base_revision_is_409_and_creates_nothing(m12_client: TestClient) -> None:
    before = m12_client.get("/api/drafts").json()
    response = _confirm(m12_client, "SEM-ARCH-001", base_revision="0" * 16)
    assert response.status_code == 409 and response.json()["code"] == "revision_conflict"
    assert m12_client.get("/api/drafts").json() == before


def test_an_outdated_policy_preview_is_409(m12_client: TestClient) -> None:
    response = _confirm(m12_client, "SEM-ARCH-001", policy_version="freshness_policy/0")
    assert response.status_code == 409 and response.json()["code"] == "freshness_policy_changed"


@pytest.mark.parametrize(
    ("doc_id", "overrides", "code"),
    [
        ("SEM-ARCH-001", {"reviewed_at": "2026-12-05"}, "review_date_future"),
        ("SEM-ARCH-001", {"reviewed_at": "2026-03-01"}, "review_date_unchanged"),
        ("SEM-DEC-007", {}, "freshness_not_applicable"),
        ("SEM-ARCH-001", {"reason": "  "}, "invalid_request"),
        ("SEM-ARCH-001", {"reason": "      "}, "invalid_request"),
    ],
)
def test_invalid_confirmations_are_422(
    m12_client: TestClient, doc_id: str, overrides: dict[str, Any], code: str
) -> None:
    response = _confirm(m12_client, doc_id, **overrides)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == code


def test_reviewed_at_defaults_to_the_utc_day(m12_client: TestClient) -> None:
    doc = m12_client.get("/api/documents/SEM-ARCH-001").json()
    response = m12_client.post(
        "/api/documents/SEM-ARCH-001/freshness/confirm",
        json={
            "base_revision": doc["revision"],
            "reason": "Проверено.",
            "policy_version": "freshness_policy/1",
        },
    )
    assert response.status_code == 201, response.text
    assert "reviewed_at: 2026-12-04" in response.json()["proposed_content"]


# --- the feature switch ---------------------------------------------------------------------------------------------


def test_disabled_freshness_restores_the_pre_m12_rule_and_hides_the_routes(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    knowledge = tmp_path / "off" / "knowledge"
    knowledge.mkdir(parents=True)
    for path in sorted(M12_DOCS.glob("*.md")):
        shutil.copyfile(path, knowledge / path.name)
    client = client_factory(local_knowledge_dir=knowledge, freshness_enabled=False)
    client.app.state.container.knowledge.today = lambda: TODAY  # type: ignore[attr-defined]
    by_id = {i["id"]: i for i in _items(client)}
    assert all(item["freshness"] is None for item in by_id.values())
    # SEM-DEC-005: T1 reviewed 2026-10-01 — 64 days, inside the general 180 days: «ok» as before M12
    assert by_id["SEM-DEC-005"]["review_state"] == "ok"
    for response in (
        client.get("/api/documents/SEM-ARCH-001/freshness"),
        _confirm(client, "SEM-ARCH-001"),
    ):
        assert response.status_code == 503 and response.json()["code"] == "feature_disabled"
    assert client.get("/api/session").json()["features"]["freshness"] is False
    assert client.get("/api/documents", params={"needs_review": "true"}).status_code == 503


def test_a_changed_policy_setting_is_409_for_a_dialog_opened_under_the_old_one(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    knowledge = tmp_path / "policy" / "knowledge"
    knowledge.mkdir(parents=True)
    for path in sorted(M12_DOCS.glob("*.md")):
        shutil.copyfile(path, knowledge / path.name)
    opened_under = "freshness_policy/1"  # the dialog was opened under the default intervals
    client = client_factory(local_knowledge_dir=knowledge, freshness_policy_days="t1=30,t2=180,t3=365,t4=730")
    client.app.state.container.knowledge.today = lambda: TODAY  # type: ignore[attr-defined]
    current = client.get("/api/documents/SEM-ARCH-001/freshness").json()["policy"]["version"]
    assert current != opened_under
    before = client.get("/api/drafts").json()
    response = _confirm(client, "SEM-ARCH-001", policy_version=opened_under)
    assert response.status_code == 409 and response.json()["code"] == "freshness_policy_changed"
    assert client.get("/api/drafts").json() == before
    assert _confirm(client, "SEM-ARCH-001", policy_version=current).status_code == 201


def test_disabled_freshness_keeps_a_future_review_date_ok(
    tmp_path: Path, client_factory: Callable[..., TestClient]
) -> None:
    knowledge = tmp_path / "off-future" / "knowledge"
    knowledge.mkdir(parents=True)
    for path in sorted(M12_DOCS.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        if path.name == "SEM-DEC-005.md":
            text = text.replace("reviewed_at: 2026-10-01", "reviewed_at: 2026-12-10")
        (knowledge / path.name).write_text(text, encoding="utf-8")
    client = client_factory(local_knowledge_dir=knowledge, freshness_enabled=False)
    client.app.state.container.knowledge.today = lambda: TODAY  # type: ignore[attr-defined]
    by_id = {i["id"]: i for i in _items(client)}
    assert by_id["SEM-DEC-005"]["reviewed_at"] == "2026-12-10"
    assert by_id["SEM-DEC-005"]["review_state"] == "ok"  # as before M12


def test_the_policy_setting_is_validated(settings_factory: Callable[..., Any]) -> None:
    with pytest.raises(ValueError):
        settings_factory(freshness_policy_days="t1=90")
    custom = settings_factory(freshness_policy_days="t1=30,t2=60,t3=90,t4=120")
    assert custom.freshness_policy().days == {"t1": 30, "t2": 60, "t3": 90, "t4": 120}


def test_the_assistants_attention_rule_names_the_policy(m12_client: TestClient) -> None:
    rule = m12_client.app.state.container.knowledge.attention_rule()  # type: ignore[attr-defined]
    assert "T1 — 90, T2 — 180, T3 — 365, T4 — 730 дней" in rule
    assert "без уровня важности — старше 180 дней" in rule
