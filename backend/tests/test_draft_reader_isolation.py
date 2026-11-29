"""DEF-36 (independent audit M8–M10): drafts are reader-scoped on the server.

Two synthetic readers on the existing identity seam (`Container.identity`, a fake-but-SERVER-SIDE provider) and a
per-reader repository snapshot: the owner sees every document, the guest's snapshot lacks DEMO-SEC-HIDDEN-1. Both
readers hold every action right, so the only thing that can hide a draft is the per-reader draft rule:

* the author always reads their own draft;
* anyone else reads it only when it concerns an existing document they can read (an UPDATE, or a merged CREATE);
* an unreadable draft looks exactly like a missing one (404 `proposal_not_found`), on every route, before any change.

Synthetic documents only.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.records import assemble_snapshot
from app.authz import Action, may_read_draft
from app.domain.models import UserContext
from tests.conftest import write_doc
from tests.support.work_identity import ServerSideTestIdentity
from tests.test_onboarding import batch_of, by_path, confirm, preview

HIDDEN = "DEMO-SEC-HIDDEN-1"
PUBLIC = "DEMO-SEC-PUBLIC-1"
MARKERS = (HIDDEN, "Скрытый поток SEC", "СкрытыйМаркерSEC", "INT-SEC-HIDDEN")
OWNER = UserContext(user_id="owner", display_name="Owner", roles=[], is_demo=True)
GUEST = UserContext(user_id="guest", display_name="Guest", roles=[], is_demo=True)
MISSING = "0" * 32


def _doc(doc_id: str, title: str, body: str) -> str:
    return (
        f"---\nid: {doc_id}\ntitle: {title}\ntype: integration\nstatus: approved\nowner: demo-team\n"
        f"tags: [demo]\nreviewed_at: 2026-11-01\nsynthetic: true\n---\n\n{body}"
    )


HIDDEN_DOC = _doc(
    HIDDEN,
    "Скрытый поток SEC",
    "# Скрытый поток SEC\n\nСкрытыйМаркерSEC. INT-SEC-HIDDEN writes into dataset DATASET-SEC-PUBLIC.\n",
)
PUBLIC_DOC = _doc(
    PUBLIC, "Публичный датасет SEC", "# Публичный датасет\n\nПубличный датасет DATASET-SEC-PUBLIC.\n"
)


class EveryoneMayAct:
    """Both readers hold every action right: the draft rule alone decides what they see."""

    name = "everyone_may_act"

    def allows(self, user: UserContext, action: Action) -> bool:
        return True


class Env:
    def __init__(self, client: TestClient) -> None:
        self.client = client
        container = client.app.state.container  # type: ignore[attr-defined]
        self.container = container
        self.identity = ServerSideTestIdentity()
        self.identity.current = OWNER
        container.identity = self.identity
        container.policy = EveryoneMayAct()
        repo = container.knowledge.repository
        original = repo.snapshot

        async def per_reader(user: UserContext) -> Any:  # the per-reader repository seam
            full = await original(user)
            if user.user_id == OWNER.user_id:
                return full
            kept = [d for d in full.documents.values() if d.id != HIDDEN]
            return assemble_snapshot(kept, f"{full.version}-{user.user_id}", [])

        repo.snapshot = per_reader  # type: ignore[method-assign]

    def as_(self, user: UserContext) -> TestClient:
        self.identity.current = user
        return self.client

    def update_draft(self, doc_id: str, marker: str) -> dict[str, Any]:
        c = self.as_(OWNER)
        doc = c.get(f"/api/documents/{doc_id}").json()
        response = c.post(
            "/api/drafts",
            json={
                "document_id": doc_id,
                "base_revision": doc["revision"],
                "proposed_content": doc["raw"].rstrip("\n") + f"\n\n{marker}\n",
                "reason": "Синтетическая правка для проверки доступа",
            },
        )
        assert response.status_code == 201, response.text
        return response.json()  # type: ignore[no-any-return]

    def create_draft(self) -> dict[str, Any]:
        response = self.as_(OWNER).post(
            "/api/authoring/drafts",
            json={
                "metadata": {"title": "Новый документ владельца SEC", "owner": "demo-team", "tags": []},
                "body": "# Новый документ\n\nСкрытыйМаркерSEC в новом документе владельца.\n",
                "reason": "Черновик нового документа для проверки доступа",
            },
        )
        assert response.status_code == 201, response.text
        return response.json()  # type: ignore[no-any-return]


@pytest.fixture
def env(client_factory: Callable[..., TestClient], workspace: Path) -> Env:
    write_doc(workspace, f"{HIDDEN}.md", HIDDEN_DOC)
    write_doc(workspace, f"{PUBLIC}.md", PUBLIC_DOC)
    return Env(client_factory())


def leaks(text: str) -> list[str]:
    return [m for m in MARKERS if m in text]


def error(response: Any) -> tuple[int, str, str]:
    """Status, code and message — everything but the per-request `request_id`."""
    body = response.json()
    return response.status_code, body["code"], body["message"]


def test_def36_the_rule_itself() -> None:
    assert may_read_draft(OWNER, author="owner", concerns_existing_document=False, document_readable=False)
    assert may_read_draft(GUEST, author="owner", concerns_existing_document=True, document_readable=True)
    assert not may_read_draft(GUEST, author="owner", concerns_existing_document=True, document_readable=False)
    # someone else's unmerged new document is private, even if its id happens to be readable
    assert not may_read_draft(GUEST, author="owner", concerns_existing_document=False, document_readable=True)


def test_def36_a_draft_of_a_hidden_document_is_404_for_another_reader_exactly_like_a_missing_one(
    env: Env,
) -> None:
    hidden = env.update_draft(HIDDEN, "СкрытыйМаркерSEC изменён.")
    assert env.as_(OWNER).get(f"/api/drafts/{hidden['id']}").status_code == 200
    c = env.as_(GUEST)
    one, missing = c.get(f"/api/drafts/{hidden['id']}"), c.get(f"/api/drafts/{MISSING}")
    assert error(one) == error(missing) == (404, "proposal_not_found", "Предложение не найдено.")
    assert not leaks(one.text)


def test_def36_the_list_shows_another_reader_only_drafts_of_documents_they_can_read(env: Env) -> None:
    hidden = env.update_draft(HIDDEN, "СкрытыйМаркерSEC изменён.")
    public = env.update_draft(PUBLIC, "Публичная правка.")
    new = env.create_draft()
    owner_ids = {i["id"] for i in env.as_(OWNER).get("/api/drafts").json()["items"]}
    assert {hidden["id"], public["id"], new["id"]} <= owner_ids  # the author sees everything they wrote
    c = env.as_(GUEST)
    for params in ({}, {"exclude_own": "true"}, {"open_only": "true"}, {"status": "draft"}):
        body = c.get("/api/drafts", params=params)
        assert body.status_code == 200
        ids = {i["id"] for i in body.json()["items"]}
        assert public["id"] in ids, params  # a reader of the document may review its change
        assert hidden["id"] not in ids and new["id"] not in ids, params
        assert body.json()["total"] == len(ids) and not leaks(body.text), params
    by_doc = c.get("/api/drafts", params={"document_id": HIDDEN})
    assert by_doc.status_code == 200 and by_doc.json() == {"items": [], "total": 0}
    # a guest can open the reviewable draft of a document they read
    assert c.get(f"/api/drafts/{public['id']}").status_code == 200
    assert c.get(f"/api/drafts/{new['id']}").status_code == 404


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("PUT", "", {"expected_version": 1, "proposed_content": "# Подмена\n\nТекст гостя.\n"}),
        ("DELETE", "", None),
        ("POST", "/reject", {"comment": "чужое"}),
        ("POST", "/mark-ready", None),
        ("POST", "/submit", None),
        ("POST", "/open-mr", None),
        ("POST", "/refresh-status", None),
        ("POST", "/apply-template/preview", {"template_id": "integration"}),
    ],
)
def test_def36_every_route_on_an_unreadable_draft_is_404_and_changes_nothing(
    env: Env, method: str, suffix: str, body: dict[str, Any] | None
) -> None:
    hidden = env.update_draft(HIDDEN, "СкрытыйМаркерSEC изменён.")
    c = env.as_(GUEST)
    real = c.request(method, f"/api/drafts/{hidden['id']}{suffix}", json=body)
    fake = c.request(method, f"/api/drafts/{MISSING}{suffix}", json=body)
    assert real.status_code == fake.status_code == 404, (real.status_code, real.text)
    assert error(real) == error(fake) and not leaks(real.text)
    after = env.as_(OWNER).get(f"/api/drafts/{hidden['id']}").json()
    assert after["status"] == "draft" and after["edit_version"] == 1
    assert after["proposed_content"] == hidden["proposed_content"]
    assert [e["action"] for e in after["history"]] == ["created"]


def test_def36_single_reader_behaviour_is_unchanged(client: TestClient) -> None:
    """The local demo operator (author of everything) keeps seeing and acting on every draft."""
    doc = client.get("/api/documents/SEM-INT-ARIS-001").json()
    created = client.post(
        "/api/drafts",
        json={
            "document_id": doc["id"],
            "base_revision": doc["revision"],
            "proposed_content": doc["raw"] + "\nДополнение.\n",
            "reason": "Синтетическая правка",
        },
    ).json()
    assert client.get(f"/api/drafts/{created['id']}").status_code == 200
    assert created["id"] in {i["id"] for i in client.get("/api/drafts").json()["items"]}
    assert client.post(f"/api/drafts/{created['id']}/mark-ready").json()["status"] == "ready_for_review"


def test_def36_an_m8_import_update_draft_of_a_hidden_document_stays_hidden(env: Env) -> None:
    c = env.as_(OWNER)
    batch = batch_of(
        c, {"update.md": HIDDEN_DOC.replace("СкрытыйМаркерSEC.", "СкрытыйМаркерSEC изменён импортом.")}
    )
    item = by_path(batch)["update.md"]
    assert item["proposed_operation"] == "update"
    plan = preview(c, batch, [item["item_id"]])
    outcome = confirm(c, batch["batch_id"], plan, [item["item_id"]], key="def36-import-01").json()
    draft_id = outcome["outcomes"][item["item_id"]]["proposal_id"]
    assert c.get(f"/api/drafts/{draft_id}").json()["operation"] == "update"
    g = env.as_(GUEST)
    assert error(g.get(f"/api/drafts/{draft_id}")) == error(g.get(f"/api/drafts/{MISSING}"))
    assert not leaks(g.get("/api/drafts").text)


def test_def36_an_m10_promotion_draft_of_a_hidden_document_stays_hidden(env: Env) -> None:
    api = "/api/relationship-discovery"
    c = env.as_(OWNER)
    run_id = c.post(f"{api}/runs", json={"mode": "rules"}).json()["id"]
    deadline = time.time() + 20
    while c.get(f"{api}/runs/{run_id}").json()["state"] in ("queued", "running"):
        assert time.time() < deadline
        time.sleep(0.05)
    cand = next(x for x in c.get(f"{api}/candidates").json()["items"] if x["source_doc_id"] == HIDDEN)
    accepted = c.post(
        f"{api}/candidates/{cand['id']}/review",
        json={
            "action": "accept",
            "expected_source_revision": cand["source_revision"],
            "expected_revision": cand["revision"],
        },
    )
    assert accepted.status_code == 200, accepted.text
    plan = c.post(f"{api}/candidates/preview-promotion", json={"candidate_ids": [cand["id"]]})
    assert plan.status_code == 200, plan.text
    submitted = c.post(
        f"{api}/candidates/submit",
        json={
            "candidate_ids": [cand["id"]],
            "client_request_id": "def36-promo-01",
            "preview_fingerprint": plan.json()["fingerprint"],
        },
    )
    assert submitted.status_code == 200, submitted.text
    (proposal,) = submitted.json()["proposals"]
    g = env.as_(GUEST)
    assert error(g.get(f"/api/drafts/{proposal['id']}")) == error(g.get(f"/api/drafts/{MISSING}"))
    assert not leaks(g.get("/api/drafts").text)


def test_def36_a_readers_own_new_document_draft_stays_theirs_and_hides_nothing_of_the_owner(env: Env) -> None:
    """Probe E2E-08 runs the guest's own import (a CREATE that names the hidden id, typed by the guest) before
    `test_guest_drafts_shared_link`: the guest's list then shows that id — from the guest's OWN draft, never from the
    owner's. The owner, in turn, does not see the guest's unmerged new document."""
    hidden = env.update_draft(HIDDEN, "СкрытыйМаркерSEC изменён.")
    g = env.as_(GUEST)
    own_file = (
        f"---\nid: {HIDDEN}\ntitle: Гость пробует id\ntype: integration\nstatus: draft\nowner: guest-team\n"
        "tags: [demo]\nsynthetic: true\n---\n# Гость\n\nТекст гостя.\n"
    )
    batch = batch_of(g, {"guest.md": own_file})
    item = by_path(batch)["guest.md"]
    plan = preview(g, batch, [item["item_id"]])
    outcome = confirm(g, batch["batch_id"], plan, [item["item_id"]], key="def36-guest-01").json()
    own = outcome["outcomes"][item["item_id"]]
    listed = g.get("/api/drafts").json()["items"]
    assert hidden["id"] not in {i["id"] for i in listed}
    assert all(i["author"] == GUEST.user_id for i in listed)
    assert "Скрытый поток SEC" not in json.dumps(listed, ensure_ascii=False)
    # Today the guest's CREATE is accepted (their snapshot has no such id); whether a hidden id may be claimed is the
    # M8/authoring id-namespace policy, not this rule — both outcomes keep the owner's draft hidden.
    assert own["state"] in ("draft_created", "draft_failed")
    if own["state"] == "draft_created":
        assert error(env.as_(OWNER).get(f"/api/drafts/{own['proposal_id']}"))[0] == 404
