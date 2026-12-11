"""M14 / PRE-05 (more surfaces): a stored derived result never re-serves a document the reader can no longer see.

The same class of leaks as the AI proposals (test_m14_pre05_revocation.py), on five more surfaces that keep a result
built while the reader could see a document and serve it again later:

1. publication jobs (`/api/publications/jobs…`) — the plan carries the rendered body, the target title and the diff;
2. change drafts (`/api/drafts…`) — an UPDATE draft carries the base document's whole text, its title and the diff;
3. bulk-import batches (`/api/onboarding/batches…`) — the analysis names the existing document, its diff, link titles;
4. task ↔ document links — a repeated `client_request_id` replays the cached link with the document's title;
5. relationship-discovery runs — the note names the documents that failed, the counts include them.

Access is revoked mid-test by a permission-aware repository wrapper (the snapshot, the single read and the current
revision all stop returning the document — a deleted document reads the same). Every surface is pinned by one oracle:
the hidden document's id (any case), its title and a distinctive phrase of its body must not appear in the served JSON;
documents the reader still sees behave exactly as before; content returns when access returns (nothing is deleted).
A mutation control per surface proves the oracle sees the leak when the new visibility check is removed.
"""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.base import DocumentNotFoundError, RevisionNotAvailableError
from app.domain.models import UserContext
from app.services import proposals as proposals_module
from app.services import publications as publications_module
from app.services.onboarding import service as onboarding_module
from app.services.relationship_discovery import service as discovery_module
from app.work import service as work_module
from tests.test_m131_r2_hidden_source import CORPUS, HIDDEN, HIDDEN_TITLE, HidingRepository
from tests.test_onboarding import confirm, zip_bytes
from tests.test_publications import PubEnv, pub  # noqa: F401 — `pub` is a fixture (GitLab + Confluence test doubles)
from tests.test_relationship_discovery import ALPHA, BETA
from tests.test_work_ai import Factory, ai_client, apply, propose  # noqa: F401 — `ai_client` is a fixture

H = {"X-SKH-Client": "test"}
VISIBLE = "SYN-INT-001"
HIDDEN_PHRASE = "задержка SYN-CAT составляла 250 миллисекунд"


class RevokingRepository(HidingRepository):
    """A permission-aware repository: a hidden document is absent from the snapshot AND from the single read and the
    current revision (the reader cannot tell it from a deleted one)."""

    def _is_hidden(self, document_id: str) -> bool:
        return document_id.lower() in {h.lower() for h in self.hidden}

    async def get_document(self, document_id: str, user: UserContext) -> Any:
        if self._is_hidden(document_id):
            raise DocumentNotFoundError(document_id)
        return await self._inner.get_document(document_id, user)

    async def get_document_at_revision(self, document_id: str, revision: str, user: UserContext) -> Any:
        if self._is_hidden(document_id):
            raise RevisionNotAvailableError(document_id, revision, "Документ недоступен.")
        return await self._inner.get_document_at_revision(document_id, revision, user)

    async def exists(self, document_id: str, user: UserContext) -> bool:
        return not self._is_hidden(document_id) and bool(await self._inner.exists(document_id, user))

    async def current_revision(self, document_id: str, user: UserContext) -> str | None:
        if self._is_hidden(document_id):
            return None
        revision: str | None = await self._inner.current_revision(document_id, user)
        return revision


def revoke_access(container: Any) -> RevokingRepository:
    """Install ONE permission-aware repository everywhere the app holds the knowledge repository."""
    inner = container.knowledge._repository
    repo = RevokingRepository(inner)
    for service in vars(container).values():
        if getattr(service, "_repository", None) is inner:
            service._repository = repo
    return repo


def leaks(payload: Any, *needles: str) -> bool:
    text = json.dumps(payload, ensure_ascii=False).casefold()
    return any(n.casefold() in text for n in needles)


def m13_leaks(payload: Any) -> bool:
    return leaks(payload, HIDDEN, HIDDEN_TITLE, HIDDEN_PHRASE)


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "pre05-kb"
    shutil.copytree(CORPUS, root)
    return root


@pytest.fixture
def env(client_factory: Callable[..., TestClient], kb: Path) -> tuple[TestClient, RevokingRepository]:
    client = client_factory(local_knowledge_dir=kb, work_seed_demo=False)
    return client, revoke_access(client.app.state.container)  # type: ignore[attr-defined]


# =====================================================================================================================
# 1. Publication jobs
# =====================================================================================================================
PUB_HIDDEN = "SEM-ARCH-031"
PUB_TITLE = "Закрытый контур публикации ПРЕ-05"
PUB_PHRASE = "Уникальная фраза закрытой публикации."
PUB_VISIBLE = "SEM-ARCH-032"


@pytest.fixture
def publishing(request: pytest.FixtureRequest) -> PubEnv:
    env: PubEnv = request.getfixturevalue("pub")  # merged GitLab documents + the Confluence test double
    return env


def _published_pair(env: PubEnv) -> tuple[RevokingRepository, dict[str, Any], dict[str, Any]]:
    env.merged_document(PUB_HIDDEN, PUB_TITLE, f" {PUB_PHRASE}")
    env.merged_document(PUB_VISIBLE, "Открытый контур публикации")
    hidden_job, visible_job = env.latest_job(PUB_HIDDEN), env.latest_job(PUB_VISIBLE)
    assert leaks(hidden_job, PUB_TITLE, PUB_PHRASE)  # the oracle's precondition: the job names the document
    repo = revoke_access(env.client.app.state.container)  # type: ignore[attr-defined]
    return repo, hidden_job, visible_job


def _pub_leaks(payload: Any) -> bool:
    return leaks(payload, PUB_HIDDEN, PUB_TITLE, PUB_PHRASE)


def test_publication_job_of_a_hidden_document_is_not_listed_and_reads_as_missing(publishing: PubEnv) -> None:
    repo, hidden_job, visible_job = _published_pair(publishing)
    listed_before = publishing.client.get("/api/publications/jobs").json()
    visible_before = publishing.client.get(f"/api/publications/jobs/{visible_job['id']}").json()
    repo.hidden.add(PUB_HIDDEN)
    listed = publishing.client.get("/api/publications/jobs")
    assert listed.status_code == 200 and not _pub_leaks(listed.json())
    assert [j["id"] for j in listed.json()["items"]] == [
        j["id"] for j in listed_before["items"] if j["id"] != hidden_job["id"]
    ]
    assert listed.json()["total"] == len(listed.json()["items"])  # the total never counts the hidden job
    one = publishing.client.get(f"/api/publications/jobs/{hidden_job['id']}")
    missing = publishing.client.get("/api/publications/jobs/" + "0" * 32)
    assert one.status_code == missing.status_code == 404
    assert one.json()["code"] == missing.json()["code"] == "publication_job_not_found"
    assert one.json()["message"] == missing.json()["message"] and not _pub_leaks(one.json())
    by_document = publishing.client.get("/api/publications/jobs", params={"document_id": PUB_HIDDEN})
    assert by_document.status_code == 200 and by_document.json() == {"items": [], "total": 0}
    # the document the reader still sees: exactly as before
    assert publishing.client.get(f"/api/publications/jobs/{visible_job['id']}").json() == visible_before


def test_publication_commands_on_a_hidden_job_answer_the_missing_job_and_change_nothing(
    publishing: PubEnv,
) -> None:
    repo, hidden_job, _ = _published_pair(publishing)
    store = publishing.client.app.state.container.publication_store  # type: ignore[attr-defined]
    before = dict(store.job(hidden_job["id"]))
    repo.hidden.add(PUB_HIDDEN)
    for action in ("dry-run", "publish", "reconcile", "acknowledge-manual-edit", "release-missing-page"):
        response = publishing.client.post(f"/api/publications/jobs/{hidden_job['id']}/{action}")
        assert response.status_code == 404, (action, response.text)
        assert response.json()["code"] == "publication_job_not_found" and not _pub_leaks(response.json())
    assert (
        dict(store.job(hidden_job["id"])) == before
    )  # no transition, no plan, no event on a hidden document
    assert publishing.writes() == 0


def test_publication_job_reads_in_full_when_access_returns(publishing: PubEnv) -> None:
    repo, hidden_job, _ = _published_pair(publishing)
    repo.hidden.add(PUB_HIDDEN)
    assert publishing.client.get(f"/api/publications/jobs/{hidden_job['id']}").status_code == 404
    repo.hidden.clear()
    again = publishing.client.get(f"/api/publications/jobs/{hidden_job['id']}")
    assert again.status_code == 200 and again.json()["plan"] == hidden_job["plan"]


def test_publication_mutation_control_without_the_check_the_oracle_sees_the_leak(
    publishing: PubEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, hidden_job, _ = _published_pair(publishing)
    repo.hidden.add(PUB_HIDDEN)

    monkeypatch.setattr(
        publications_module.PublicationService, "_job_visible", staticmethod(lambda row, snapshot: True)
    )
    assert _pub_leaks(publishing.client.get(f"/api/publications/jobs/{hidden_job['id']}").json())
    assert _pub_leaks(publishing.client.get("/api/publications/jobs").json())


# =====================================================================================================================
# 2. Change drafts
# =====================================================================================================================
def _update_draft(client: TestClient, document_id: str, marker: str) -> dict[str, Any]:
    doc = client.get(f"/api/documents/{document_id}").json()
    created = client.post(
        "/api/drafts",
        json={
            "document_id": document_id,
            "base_revision": doc["revision"],
            "proposed_content": doc["raw"].rstrip("\n") + f"\n\n{marker}\n",
            "reason": "Уточнение для проверки PRE-05",
        },
    )
    assert created.status_code == 201, created.text
    return dict(created.json())


def _new_document_draft(client: TestClient) -> dict[str, Any]:
    template = client.get("/api/authoring/templates").json()[0]
    created = client.post(
        "/api/authoring/drafts",
        json={
            "template_id": template["id"],
            "metadata": {"title": "Новый документ PRE-05", "owner": "synthetic-team", "importance": "t3"},
            "body": f"# Новый документ PRE-05\n\nТекст нового документа.\n\n{template['skeleton']}",
            "reason": "Новый документ",
        },
    )
    assert created.status_code == 201, created.text
    return dict(created.json())


def test_update_draft_with_a_hidden_base_is_withheld_for_its_own_author(
    env: tuple[TestClient, RevokingRepository],
) -> None:
    client, repo = env
    draft = _update_draft(client, HIDDEN, "Абзац автора PRE-05.")
    assert m13_leaks(draft)  # the oracle's precondition: the draft carries the base document
    repo.hidden.add(HIDDEN)
    body = client.get(f"/api/drafts/{draft['id']}", headers=H).json()
    assert not m13_leaks(body)
    assert body["withheld"] is True and body["warnings"] == [proposals_module.DRAFT_WITHHELD_MESSAGE]
    assert (body["id"], body["status"], body["operation"], body["author"], body["created_at"]) == (
        draft["id"],
        "draft",
        "update",
        draft["author"],
        draft["created_at"],
    )
    assert body["base_content"] == body["proposed_content"] == "" and body["diff"]["lines"] == []
    assert body["document_title"] == "" and body["document_id"] == "" and body["reason"] == ""
    assert not (body["can_edit"] or body["can_mark_ready"] or body["can_submit"])
    listed = client.get("/api/drafts", headers=H).json()
    assert not m13_leaks(listed)
    assert next(i for i in listed["items"] if i["id"] == draft["id"])["withheld"] is True
    assert client.get("/api/drafts", params={"document_id": HIDDEN}, headers=H).json() == {
        "items": [],
        "total": 0,
    }


def test_content_changing_actions_on_a_withheld_draft_are_refused(
    env: tuple[TestClient, RevokingRepository],
) -> None:
    client, repo = env
    draft = _update_draft(client, HIDDEN, "Абзац автора PRE-05.")
    template = client.get("/api/authoring/templates").json()[0]["id"]
    repo.hidden.add(HIDDEN)
    answers = {
        "save": client.put(
            f"/api/drafts/{draft['id']}",
            json={"expected_version": draft["edit_version"], "proposed_content": "Новый текст.\n"},
        ),
        "mark_ready": client.post(f"/api/drafts/{draft['id']}/mark-ready"),
        "apply_template": client.post(
            f"/api/drafts/{draft['id']}/apply-template/preview", json={"template_id": template}
        ),
        "quality_state": client.get(f"/api/drafts/{draft['id']}/quality-review"),
        "quality_run": client.post(f"/api/drafts/{draft['id']}/quality-review", json={"mode": "rules"}),
        "impact": client.get(f"/api/drafts/{draft['id']}/impact"),
    }
    for name, response in answers.items():
        assert response.status_code in (404, 409), (name, response.status_code, response.text)
        assert not m13_leaks(response.json()), name
    stored = client.app.state.container.proposals._store.get(draft["id"])  # type: ignore[attr-defined]
    assert stored["status"] == "draft" and stored["edit_version"] == draft["edit_version"]  # nothing changed
    assert "Абзац автора PRE-05." in stored["proposed_content"]  # storage is kept, only serving is withheld


def test_drafts_of_visible_and_new_documents_are_unchanged(
    env: tuple[TestClient, RevokingRepository],
) -> None:
    client, repo = env
    visible = _update_draft(client, VISIBLE, "Видимый абзац PRE-05.")
    created = _new_document_draft(client)
    before = {d: client.get(f"/api/drafts/{d}", headers=H).json() for d in (visible["id"], created["id"])}
    repo.hidden.add(HIDDEN)
    for draft_id, was in before.items():
        now = client.get(f"/api/drafts/{draft_id}", headers=H).json()
        assert now == was and now["withheld"] is False and now["warnings"] == []


def test_withheld_draft_reads_in_full_when_access_returns(env: tuple[TestClient, RevokingRepository]) -> None:
    client, repo = env
    draft = _update_draft(client, HIDDEN, "Абзац автора PRE-05.")
    full = client.get(f"/api/drafts/{draft['id']}", headers=H).json()
    repo.hidden.add(HIDDEN)
    assert client.get(f"/api/drafts/{draft['id']}", headers=H).json()["withheld"] is True
    repo.hidden.clear()
    assert client.get(f"/api/drafts/{draft['id']}", headers=H).json() == full


def test_draft_mutation_control_without_the_check_the_oracle_sees_the_leak(
    env: tuple[TestClient, RevokingRepository], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo = env
    draft = _update_draft(client, HIDDEN, "Абзац автора PRE-05.")
    repo.hidden.add(HIDDEN)
    monkeypatch.setattr(proposals_module, "base_hidden", lambda row, snapshot: False)
    assert m13_leaks(client.get(f"/api/drafts/{draft['id']}", headers=H).json())


# =====================================================================================================================
# 3. Bulk import (M8)
# =====================================================================================================================
def _batch(client: TestClient) -> dict[str, Any]:
    raw = client.get(f"/api/documents/{HIDDEN}").json()["raw"]
    files: dict[str, str | bytes] = {
        "upd.md": raw.rstrip("\n") + "\n\nДобавлено при массовом импорте.\n",
        "rel.md": (
            "---\nid: SYN-IMP-901\ntitle: Импорт со ссылкой\ntype: guide\nstatus: draft\nowner: synthetic-team\n"
            f"tags: [m13]\nrelated_ids: [{HIDDEN}]\n---\n# Импорт со ссылкой\n\nСм. [[{HIDDEN}]].\n"
        ),
        "plain.md": (
            "---\nid: SYN-IMP-902\ntitle: Импорт без скрытого\ntype: guide\nstatus: draft\nowner: synthetic-team\n"
            f"tags: [m13]\nrelated_ids: [{VISIBLE}]\n---\n# Импорт без скрытого\n\nСм. [[{VISIBLE}]].\n"
        ),
    }
    response = client.post(
        "/api/onboarding/batches",
        files=[("files", ("batch.zip", zip_bytes(files), "application/zip"))],
        data={"source_kind": "zip"},
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


def _items(batch: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {i["path"]: i for i in batch["items"]}


def _item(client: TestClient, batch_id: str, item_id: str) -> Any:
    return client.get(f"/api/onboarding/batches/{batch_id}/items/{item_id}").json()


def test_import_items_naming_a_hidden_document_are_withheld(
    env: tuple[TestClient, RevokingRepository],
) -> None:
    client, repo = env
    batch = _batch(client)
    items = _items(batch)
    assert items["upd.md"]["proposed_operation"] == "update" and batch["counts"]["updates"] == 1
    for path in ("upd.md", "rel.md"):  # the oracle's precondition: the analysis names the hidden document
        assert m13_leaks(_item(client, batch["batch_id"], items[path]["item_id"]))
    plain_before = _item(client, batch["batch_id"], items["plain.md"]["item_id"])
    repo.hidden.add(HIDDEN)
    served = client.get(f"/api/onboarding/batches/{batch['batch_id']}").json()
    assert not m13_leaks(served)
    assert served["counts"]["updates"] == 0 and served["counts"]["withheld"] == 2
    assert served["counts"]["total"] == 3
    now = _items(served)
    for path in ("upd.md", "rel.md"):
        assert now[path]["withheld"] is True and now[path]["existing_doc"] is None
        detail = _item(client, batch["batch_id"], items[path]["item_id"])
        assert not m13_leaks(detail)
        assert detail["withheld"] is True and detail["diff"] is None and detail["candidate_links"] == []
        assert [d["message"] for d in detail["diagnostics"]] == [onboarding_module.IMPORT_WITHHELD_MESSAGE]
    assert not m13_leaks(client.get("/api/onboarding/batches").json())
    # the file that names only visible documents: exactly as before
    assert _item(client, batch["batch_id"], items["plain.md"]["item_id"]) == plain_before


def test_a_withheld_import_item_cannot_be_edited_or_confirmed(
    env: tuple[TestClient, RevokingRepository],
) -> None:
    client, repo = env
    batch = _batch(client)
    items = _items(batch)
    repo.hidden.add(HIDDEN)
    target = items["rel.md"]
    patched = client.patch(
        f"/api/onboarding/batches/{batch['batch_id']}/items/{target['item_id']}",
        json={"expected_revision": target["revision"], "reviewed": True},
    )
    assert patched.status_code == 409 and not m13_leaks(patched.json())
    every = [i["item_id"] for i in batch["items"]]
    plan = client.post(f"/api/onboarding/batches/{batch['batch_id']}/preview", json={"item_ids": every})
    assert plan.status_code == 200 and not m13_leaks(plan.json())
    blocked = {b["item_id"] for b in plan.json()["blocked"]}
    assert {items["upd.md"]["item_id"], items["rel.md"]["item_id"]} <= blocked
    assert [p["item_id"] for p in plan.json()["planned"]] == [items["plain.md"]["item_id"]]
    skipped = client.post(
        f"/api/onboarding/batches/{batch['batch_id']}/preview",
        json={"item_ids": [items["plain.md"]["item_id"]]},
    )
    assert not m13_leaks(skipped.json())  # the summaries of the files not selected withhold too


def test_a_confirm_replay_does_not_name_a_document_hidden_since(
    env: tuple[TestClient, RevokingRepository],
) -> None:
    client, repo = env
    batch = _batch(client)
    item_id = _items(batch)["upd.md"]["item_id"]
    plan = client.post(
        f"/api/onboarding/batches/{batch['batch_id']}/preview", json={"item_ids": [item_id]}
    ).json()
    first = confirm(client, batch["batch_id"], plan, [item_id], key="pre05-confirm-1")
    assert first.status_code == 200 and m13_leaks(
        first.json()
    )  # the oracle's precondition: the UPDATE's target
    repo.hidden.add(HIDDEN)
    replay = confirm(client, batch["batch_id"], plan, [item_id], key="pre05-confirm-1")
    assert replay.status_code == 200 and replay.json()["replayed"] is True and not m13_leaks(replay.json())
    outcome = replay.json()["outcomes"][item_id]
    assert outcome["state"] == "draft_created"
    assert outcome["proposal_id"] == first.json()["outcomes"][item_id]["proposal_id"]
    draft = client.get(f"/api/drafts/{outcome['proposal_id']}").json()
    assert draft["withheld"] is True and not m13_leaks(draft)  # the UPDATE draft it created withholds too
    # mutation control: without the replay's visibility check the oracle sees the target again
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(onboarding_module, "_visible_outcome", lambda outcome, snapshot: outcome)
        assert m13_leaks(confirm(client, batch["batch_id"], plan, [item_id], key="pre05-confirm-1").json())


def test_import_items_read_in_full_when_access_returns(env: tuple[TestClient, RevokingRepository]) -> None:
    client, repo = env
    batch = _batch(client)
    item_id = _items(batch)["upd.md"]["item_id"]
    full = _item(client, batch["batch_id"], item_id)
    repo.hidden.add(HIDDEN)
    assert _item(client, batch["batch_id"], item_id)["withheld"] is True
    repo.hidden.clear()
    assert _item(client, batch["batch_id"], item_id) == full


def test_import_mutation_control_without_the_check_the_oracle_sees_the_leak(
    env: tuple[TestClient, RevokingRepository], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo = env
    batch = _batch(client)
    item_id = _items(batch)["upd.md"]["item_id"]
    repo.hidden.add(HIDDEN)
    monkeypatch.setattr(onboarding_module, "hides_a_reference", lambda analysis, snapshot: False)
    assert m13_leaks(_item(client, batch["batch_id"], item_id))
    assert m13_leaks(client.get(f"/api/onboarding/batches/{batch['batch_id']}").json())


# =====================================================================================================================
# 4. Task ↔ document links: the idempotent replay
# =====================================================================================================================
def _task(client: TestClient) -> dict[str, Any]:
    assert client.post("/api/projects", json={"key": "LNK", "title": "Проект PRE-05"}).status_code == 201
    created = client.post("/api/projects/LNK/tasks", json={"title": "Задача PRE-05"})
    assert created.status_code == 201, created.text
    return dict(created.json())


def _link(client: TestClient, task_key: str, document_id: str, key: str) -> Any:
    return client.post(
        f"/api/tasks/{task_key}/links",
        json={"document_id": document_id, "relation": "implements", "client_request_id": key},
    )


def test_link_replay_does_not_bring_back_a_document_hidden_since(
    env: tuple[TestClient, RevokingRepository],
) -> None:
    client, repo = env
    task = _task(client)
    first = _link(client, task["key"], HIDDEN, "pre05-link-hidden")
    assert first.status_code == 201 and m13_leaks(first.json())  # the oracle's precondition
    repo.hidden.add(HIDDEN)
    replay = _link(client, task["key"], HIDDEN, "pre05-link-hidden")
    assert replay.status_code == 201 and not m13_leaks(replay.json())
    body = replay.json()
    assert body["id"] == first.json()["id"] and body["state"] == "unavailable"
    assert body["document"] is None and body["revision_at_link"] is None
    # the replay answers exactly what the task's link list shows for the same link now
    listed = client.get(f"/api/tasks/{task['key']}/links").json()["items"]
    assert body == next(i for i in listed if i["id"] == body["id"])


def test_link_replay_of_a_visible_document_is_unchanged(env: tuple[TestClient, RevokingRepository]) -> None:
    client, repo = env
    task = _task(client)
    first = _link(client, task["key"], VISIBLE, "pre05-link-visible")
    repo.hidden.add(HIDDEN)
    replay = _link(client, task["key"], VISIBLE, "pre05-link-visible")
    assert replay.status_code == 201 and replay.json() == first.json()


def test_ai_plan_apply_replay_does_not_list_a_hidden_document(request: pytest.FixtureRequest) -> None:
    factory: Factory = request.getfixturevalue("ai_client")  # the scripted planning model of test_work_ai
    client, _ = factory()
    repo = revoke_access(client.app.state.container)  # type: ignore[attr-defined]
    proposal = propose(client, start_date="2026-11-27").json()
    first = apply(client, proposal).json()
    linked = [t for t in first["created_tasks"] if "SEM-ARCH-001" in (t["document_ids"] or [])]
    assert linked and first["created_links"] == 3  # the oracle's precondition
    repo.hidden.add("SEM-ARCH-001")
    replay = apply(client, proposal)
    assert replay.status_code == 200 and replay.json()["replayed"] is True
    shown = [{"ids": t["document_ids"], "count": t["link_count"]} for t in replay.json()["created_tasks"]]
    assert not leaks(shown, "SEM-ARCH-001") and all(s["count"] == len(s["ids"]) for s in shown)
    assert replay.json()["created_links"] == sum(s["count"] for s in shown)
    current = {t["key"]: t for t in client.get("/api/projects/PLN/tasks").json()["items"]}
    for task in replay.json()["created_tasks"]:  # the same ids the task list shows the reader now
        assert task["document_ids"] == current[task["key"]]["document_ids"]


def test_link_mutation_control_without_the_check_the_oracle_sees_the_leak(
    env: tuple[TestClient, RevokingRepository], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo = env
    task = _task(client)
    _link(client, task["key"], HIDDEN, "pre05-link-mutant")
    repo.hidden.add(HIDDEN)
    monkeypatch.setattr(
        work_module.WorkService, "_rescoped_link", staticmethod(lambda conn, replay, scope: replay)
    )
    assert m13_leaks(_link(client, task["key"], HIDDEN, "pre05-link-mutant").json())


# =====================================================================================================================
# 5. Relationship-discovery runs
# =====================================================================================================================
RD = "/api/relationship-discovery"


@pytest.fixture
def rd(client_factory: Callable[..., TestClient], workspace: Path) -> tuple[TestClient, RevokingRepository]:
    (workspace / "DEMO-RD-A.md").write_text(ALPHA, encoding="utf-8")
    (workspace / "DEMO-RD-B.md").write_text(BETA, encoding="utf-8")
    client = client_factory()
    return client, revoke_access(client.app.state.container)  # type: ignore[attr-defined]


def _run(client: TestClient, **body: Any) -> dict[str, Any]:
    started = client.post(f"{RD}/runs", json=body)
    assert started.status_code == 202, started.text
    deadline = time.time() + 20
    while time.time() < deadline:
        state = client.get(f"{RD}/runs/{started.json()['id']}").json()
        if state["state"] not in ("queued", "running"):
            return dict(state)
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def _failing_extraction(monkeypatch: pytest.MonkeyPatch, failing: str) -> None:
    original = discovery_module.extract_rules_async

    async def extract(source: Any, registry: Any) -> Any:
        if source.document_id == failing:
            raise RuntimeError("synthetic extraction failure")
        return await original(source, registry)

    monkeypatch.setattr(discovery_module, "extract_rules_async", extract)


def test_a_run_whose_note_names_a_hidden_document_is_withheld(
    rd: tuple[TestClient, RevokingRepository], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo = rd
    _failing_extraction(monkeypatch, "DEMO-RD-A")
    run = _run(client, mode="rules", document_ids=["DEMO-RD-A", "DEMO-RD-B"])
    assert leaks(run, "DEMO-RD-A") and run["documents_failed"] == 1  # the oracle's precondition
    repo.hidden.add("DEMO-RD-A")
    served = client.get(f"{RD}/runs/{run['id']}").json()
    assert not leaks(served, "DEMO-RD-A")
    assert served["withheld"] is True and served["note"] == discovery_module.RUN_WITHHELD_NOTE
    assert served["documents_total"] == served["documents_failed"] == served["candidates"] == 0
    assert (served["id"], served["state"], served["mode"], served["created_at"]) == (
        run["id"],
        run["state"],
        run["mode"],
        run["created_at"],
    )
    assert not leaks(client.get(f"{RD}/runs").json(), "DEMO-RD-A")
    repo.hidden.clear()
    assert client.get(f"{RD}/runs/{run['id']}").json() == {**run, "withheld": False}


def test_a_run_whose_candidates_come_from_a_hidden_document_withholds_its_counts(
    rd: tuple[TestClient, RevokingRepository],
) -> None:
    client, repo = rd
    whole = _run(client, mode="rules")
    assert whole["candidates"] >= 1
    repo.hidden.add("DEMO-RD-A")
    served = client.get(f"{RD}/runs/{whole['id']}").json()
    assert served["withheld"] is True and served["candidates"] == 0 and served["documents_total"] == 0


def test_a_run_over_visible_documents_only_is_unchanged(rd: tuple[TestClient, RevokingRepository]) -> None:
    client, repo = rd
    run = _run(client, mode="rules", document_ids=["DEMO-RD-B"])
    repo.hidden.add("DEMO-RD-A")
    assert client.get(f"{RD}/runs/{run['id']}").json() == {**run, "withheld": False}


def test_run_mutation_control_without_the_check_the_oracle_sees_the_leak(
    rd: tuple[TestClient, RevokingRepository], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo = rd
    _failing_extraction(monkeypatch, "DEMO-RD-A")
    run = _run(client, mode="rules", document_ids=["DEMO-RD-A", "DEMO-RD-B"])
    repo.hidden.add("DEMO-RD-A")
    monkeypatch.setattr(discovery_module, "run_hides_a_document", lambda documents, snapshot: False)
    assert leaks(client.get(f"{RD}/runs/{run['id']}").json(), "DEMO-RD-A")
