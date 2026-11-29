"""M10 candidate lifecycle remediation (independent audit M8–M10 at b86da94, agent D): DEF-44 (a rejection needs a
reason), DEF-46 (a reopen lifts the suppression), DEF-47 (an edit supersedes the original hypothesis), DEF-31 and
audit O5 (an honest run status), DEF-45 (a draft closed without merge is visible on the candidate), DEF-48 (a hidden entity
leaves no trace in a visible candidate) with the endpoint names the page needs, the additive store schema v2. Synthetic documents only."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.records import assemble_snapshot
from app.domain.models import UserContext
from tests.conftest import CLIENT_HEADERS, write_doc
from tests.support.work_identity import ServerSideTestIdentity
from tests.test_relationship_discovery import (  # noqa: F401 — `kb` is a fixture
    ALPHA,
    API,
    BETA,
    candidates,
    doc,
    kb,
    preview_fingerprint,
    review,
    run,
    submit_previewed,
)


def _one(client: TestClient, doc_id: str, predicate: str | None = None, state: str = "all") -> dict:
    (found,) = [
        c
        for c in candidates(client, state=state)
        if c["source_doc_id"] == doc_id and (predicate is None or c["predicate"] == predicate)
    ]
    return found


def _detail(client: TestClient, cid: str) -> dict:
    response = client.get(f"{API}/candidates/{cid}")
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


# --- DEF-44 -----------------------------------------------------------------------------------------------------------
@pytest.mark.usefixtures("kb")
def test_def44_a_rejection_without_a_reason_is_refused_and_records_nothing(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    run(client, mode="rules")
    cand = _one(client, "DEMO-RD-B")
    for extra in ({}, {"reason": ""}, {"reason": "   \n"}):
        refused = review(client, cand, "reject", **extra)
        assert refused.status_code == 422, (extra, refused.text)
        assert refused.json()["code"] == "rejection_reason_required"
    detail = _detail(client, cand["id"])
    assert detail["review_state"] == "pending_review" and detail["events"] == [] and detail["revision"] == 1
    assert run(client, mode="rules")["suppressed"] == 0  # a refused rejection suppresses nothing
    rejected = review(client, cand, "reject", reason="  Поток B описан в другом документе  ")
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()
    assert body["review_state"] == "rejected"
    assert body["rejection_reason"] == "Поток B описан в другом документе"
    assert [(e["action"], e["reason"]) for e in body["events"]] == [
        ("reject", "Поток B описан в другом документе")
    ]


@pytest.mark.usefixtures("kb")
def test_def44_a_stale_revision_is_still_reported_before_the_missing_reason(
    client_factory: Callable[..., TestClient],
) -> None:
    """The concurrency answer comes first: a reviewer whose page is outdated learns that, not a form error."""
    client = client_factory()
    run(client, mode="rules")
    cand = _one(client, "DEMO-RD-B")
    outdated = review(client, {**cand, "revision": 7}, "reject")
    assert outdated.status_code == 409 and outdated.json()["code"] == "stale_revision"


# --- store schema v2: additive, one transaction, safe on existing data --------------------------------------------------
def _v1_store(path: Path) -> None:
    """An app_state written by the v1 build: the v1 tables, one run, one candidate with an event and a suppression."""
    from app.services.relationship_discovery import store as module

    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE rd_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    for statement in module._SCHEMA:
        conn.execute(statement)
    conn.execute("INSERT INTO rd_meta VALUES ('schema_version', '1')")
    conn.execute(
        "INSERT INTO rd_runs (id, actor, mode, state, scope_json, created_at, documents_total, documents_done, "
        "candidates) VALUES ('r1', 'u', 'rules', 'completed', '[]', 1.0, 3, 3, 1)"
    )
    conn.execute(
        "INSERT INTO rd_candidates (id, run_id, source_doc_id, source_revision, source_status, triple_key, "
        "subject_json, predicate, object_json, start_offset, end_offset, excerpt, excerpt_hash, method, certainty, "
        "explanation, review_state, revision, created_at, updated_at) VALUES ('c1', 'r1', 'D', 'rev1', 'approved', "
        "'a|writes_to|b', '{}', 'writes_to', '{}', 0, 5, 'x', 'h', 'rule', 'explicit', 'e', 'rejected', 2, 1.0, 1.0)"
    )
    conn.execute(
        "INSERT INTO rd_events (candidate_id, actor, action, before_json, after_json, reason, request_id, "
        "source_revision, created_at) VALUES ('c1', 'u', 'reject', '{}', '{}', 'нет', NULL, 'rev1', 1.0)"
    )
    conn.execute("INSERT INTO rd_suppressions VALUES ('D', 'a|writes_to|b', 'c1', 'u', 1.0)")
    conn.commit()
    conn.close()


def _columns_of(path: Path, table: str) -> set[str]:
    with sqlite3.connect(path) as conn:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_v2_migration_keeps_v1_data_and_only_adds(tmp_path: Path) -> None:
    from app.services.relationship_discovery.store import DiscoveryCandidateStore

    path = tmp_path / "app_state.sqlite3"
    _v1_store(path)
    store = DiscoveryCandidateStore(path)
    assert store.schema_version() == 2
    run_row = store.run("r1")
    assert run_row is not None and run_row["candidates"] == 1 and run_row["documents_total"] == 3
    counters = ("documents_model", "documents_rules_only", "documents_failed", "superseded")
    assert [run_row[k] for k in counters] == [0, 0, 0, 0]
    cand = store.candidate("c1")
    assert cand is not None and cand["review_state"] == "rejected" and cand["revision"] == 2
    events = [(e["action"], e["reason"], e["proposal_id"]) for e in store.events("c1")]
    assert events == [("reject", "нет", None)]
    assert store.suppressed("D", "a|writes_to|b")
    assert not store.superseded("D", "rev1", "a|writes_to|b")
    DiscoveryCandidateStore(path)  # idempotent re-open
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_a_failed_v2_step_leaves_the_v1_store_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.relationship_discovery import store as module

    path = tmp_path / "app_state.sqlite3"
    _v1_store(path)
    monkeypatch.setattr(module, "_MIGRATIONS", {2: [*module._MIGRATIONS[2], "CREATE TABLE broken (oops"]})
    with pytest.raises(sqlite3.Error):
        module.DiscoveryCandidateStore(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT value FROM rd_meta WHERE key = 'schema_version'").fetchone() == ("1",)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "rd_superseded" not in tables and "documents_model" not in _columns_of(path, "rd_runs")
    assert "proposal_id" not in _columns_of(path, "rd_events")
    monkeypatch.undo()
    assert module.DiscoveryCandidateStore(path).schema_version() == 2


def test_a_draft_outcome_event_is_recorded_once_per_draft(tmp_path: Path) -> None:
    from app.services.relationship_discovery.store import DiscoveryCandidateStore

    path = tmp_path / "app_state.sqlite3"
    _v1_store(path)
    store = DiscoveryCandidateStore(path)
    event = {
        "actor": "reviewer",
        "action": "draft_rejected",
        "before_json": "{}",
        "after_json": "{}",
        "reason": None,
        "request_id": None,
        "source_revision": "rev1",
        "created_at": 2.0,
        "proposal_id": "p" * 32,
    }
    assert store.add_event("c1", **event) is True
    # a concurrent reader observing the same outcome adds nothing; another draft is another outcome
    assert store.add_event("c1", **event) is False
    assert store.add_event("c1", **{**event, "proposal_id": "q" * 32}) is True
    assert store.add_event("c1", **{**event, "action": "accept", "proposal_id": None}) is True
    assert store.draft_outcomes() == {("c1", "p" * 32), ("c1", "q" * 32)}
    with pytest.raises(sqlite3.IntegrityError):  # a malformed event is an error, never silently dropped
        store.add_event("c1", **{**event, "actor": None, "proposal_id": "r" * 32})


# --- DEF-46: a reopened candidate no longer carries its rejection's suppression ------------------------------------------
@pytest.mark.usefixtures("kb")
@pytest.mark.parametrize("reopen", ["accept", "needs_more_evidence"])
def test_def46_reopening_a_rejected_candidate_lifts_its_suppression(
    client_factory: Callable[..., TestClient], workspace: Path, reopen: str
) -> None:
    client = client_factory()
    run(client, mode="rules")
    cand = _one(client, "DEMO-RD-B")
    rejected = review(client, cand, "reject", reason="Сначала показалось неверным")
    assert rejected.status_code == 200
    assert run(client, mode="rules")["suppressed"] == 1  # the rejection holds while it stands
    reopened = review(client, {**cand, "revision": rejected.json()["revision"]}, reopen)
    assert reopened.status_code == 200, reopened.text
    assert [e["action"] for e in reopened.json()["events"]] == ["reject", reopen]
    write_doc(workspace, "DEMO-RD-B.md", BETA.replace("every hour", "every hour (уточнено автором)"))
    assert client.post("/api/index/sync").status_code in (200, 202)
    again = run(client, mode="rules")
    assert again["suppressed"] == 0 and again["candidates"] == 1
    fresh = _one(client, "DEMO-RD-B", state="pending_review")
    assert fresh["id"] != cand["id"] and fresh["supersedes_candidate"] == cand["id"]


@pytest.mark.usefixtures("kb")
def test_def46_a_second_rejection_after_a_reopen_suppresses_again(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    run(client, mode="rules")
    cand = _one(client, "DEMO-RD-B")
    first = review(client, cand, "reject", reason="Неверно")
    reopened = review(client, {**cand, "revision": first.json()["revision"]}, "needs_more_evidence")
    again = review(
        client, {**cand, "revision": reopened.json()["revision"]}, "reject", reason="Всё-таки неверно"
    )
    assert again.status_code == 200 and again.json()["review_state"] == "rejected"
    assert run(client, mode="rules")["suppressed"] == 1


# --- DEF-47: an edit replaces the original hypothesis for that source revision -------------------------------------------
STAGE_REGISTRY = doc(
    "DEMO-RD-REG",
    "# Реестр\n\nСинтетический реестр сущностей.\n",
    extra=(
        "entities:\n"
        "  - key: SYS-STAGE-ARIS\n    kind: system\n    name: STAGE\n"
        "  - key: SYS-STAGE-CATIA\n    kind: system\n    name: STAGE\n"
        "  - key: INT-STAGE-LOAD\n    kind: integration\n    name: Загрузка STAGE\n"
    ),
)
STAGE_FLOW = doc("DEMO-RD-STAGE", "# Загрузка\n\nИнтеграция INT-STAGE-LOAD читает данные из STAGE.\n")


@pytest.mark.usefixtures("kb")
def test_def47_a_rerun_does_not_recreate_the_hypothesis_a_person_corrected(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(workspace, "DEMO-RD-REG.md", STAGE_REGISTRY)
    write_doc(workspace, "DEMO-RD-STAGE.md", STAGE_FLOW)
    client = client_factory()
    run(client, mode="rules")
    cand = _one(client, "DEMO-RD-STAGE")
    assert cand["object"]["resolution"] == "ambiguous"
    edited = review(client, cand, "edit", edit={"object": {"entity_id": "ent:system:SYS-STAGE-ARIS"}})
    assert edited.status_code == 200, edited.text
    again = run(client, mode="rules")
    rows = [c for c in candidates(client, state="all") if c["source_doc_id"] == "DEMO-RD-STAGE"]
    assert [(c["id"], c["object"]["entity_id"]) for c in rows] == [(cand["id"], "ent:system:SYS-STAGE-ARIS")]
    assert again["candidates"] == 0 and again["superseded"] == 1
    # a second correction keeps the first one superseded as well
    second = review(
        client,
        {**cand, "revision": edited.json()["revision"]},
        "edit",
        edit={"object": {"entity_id": "ent:system:SYS-STAGE-CATIA"}},
    )
    assert second.status_code == 200, second.text
    run(client, mode="rules")
    rows = [c for c in candidates(client, state="all") if c["source_doc_id"] == "DEMO-RD-STAGE"]
    assert [c["object"]["entity_id"] for c in rows] == ["ent:system:SYS-STAGE-CATIA"]


@pytest.mark.usefixtures("kb")
def test_def47_a_new_source_revision_is_read_afresh(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    """The supersession is per source revision: a changed text is a new hypothesis, linked to the corrected one."""
    write_doc(workspace, "DEMO-RD-REG.md", STAGE_REGISTRY)
    write_doc(workspace, "DEMO-RD-STAGE.md", STAGE_FLOW)
    client = client_factory()
    run(client, mode="rules")
    cand = _one(client, "DEMO-RD-STAGE")
    assert (
        review(client, cand, "edit", edit={"object": {"entity_id": "ent:system:SYS-STAGE-ARIS"}}).status_code
        == 200
    )
    write_doc(workspace, "DEMO-RD-STAGE.md", STAGE_FLOW.replace("читает данные", "читает свежие данные"))
    assert client.post("/api/index/sync").status_code in (200, 202)
    again = run(client, mode="rules")
    assert again["candidates"] == 1 and again["superseded"] == 0
    fresh = _one(client, "DEMO-RD-STAGE", state="pending_review")
    assert fresh["object"]["resolution"] == "ambiguous" and fresh["supersedes_candidate"] == cand["id"]
    assert _detail(client, cand["id"])["review_state"] == "stale"


# --- DEF-31 (+ audit O5): the run says what it really did ----------------------------------------------------------------
class _CountingModel:
    supports_relationship_discovery = True
    model = "scripted-counting"

    def __init__(self, error: BaseException | None = None) -> None:
        self.documents: list[str] = []
        self.error = error

    async def discover_relations(self, request: Any) -> str:
        self.documents.append(request.document_id)
        if self.error is not None:
            raise self.error
        return '{"relations": []}'


def _flows(root: Path, n: int) -> None:
    for i in range(n):
        write_doc(
            root,
            f"DEMO-RD-F{i:02d}.md",
            doc(f"DEMO-RD-F{i:02d}", f"# Поток\n\nINT-F{i:02d}-FLOW записывает в DATASET-F{i:02d}.\n"),
        )


@pytest.mark.usefixtures("kb")
@pytest.mark.parametrize("mode", ["model", "auto"])
def test_def31_an_exhausted_model_budget_is_reported_with_counts(
    client_factory: Callable[..., TestClient], workspace: Path, mode: str
) -> None:
    _flows(workspace, 8)
    client = client_factory(relationship_discovery_model_calls=3)
    model = _CountingModel()
    client.app.state.container.relationship_discovery.provider = model  # type: ignore[attr-defined]
    result = run(client, mode=mode)
    total = result["documents_total"]
    assert total >= 10 and len(model.documents) == result["model_calls"] == 3
    assert result["documents_done"] == total and result["documents_failed"] == 0
    assert result["documents_model"] == 3 and result["documents_rules_only"] == total - 3
    assert result["state"] == "completed"
    note = result["note"] or ""
    assert f"Модель проверила 3 из {total}" in note and "лимит 3 вызовов" in note
    assert f"{total - 3} — только по правилам" in note
    assert result["candidates"] >= 10  # rules still read every document


@pytest.mark.usefixtures("kb")
def test_def31_a_rules_run_counts_every_document_as_rules_only(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    result = run(client, mode="rules")
    total = result["documents_total"]
    assert (result["documents_model"], result["documents_rules_only"], result["documents_failed"]) == (
        0,
        total,
        0,
    )
    assert result["note"] is None and result["state"] == "completed"


@pytest.mark.usefixtures("kb")
def test_o5_an_adapter_raising_an_unexpected_error_does_not_fail_the_rules(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    """A provider error that is not AIProviderError (asyncio.TimeoutError from a misbehaving adapter) stops the MODEL
    for the rest of the run; rules still read every document and the run says so."""
    _flows(workspace, 3)
    client = client_factory()
    model = _CountingModel(TimeoutError())
    client.app.state.container.relationship_discovery.provider = model  # type: ignore[attr-defined]
    result = run(client, mode="auto")
    total = result["documents_total"]
    assert (
        result["state"] == "completed" and len(model.documents) == 1
    )  # the model is not retried per document
    assert (result["documents_model"], result["documents_rules_only"], result["documents_failed"]) == (
        0,
        total,
        0,
    )
    assert "Модель не ответила (TimeoutError)" in (result["note"] or "")
    assert result["candidates"] >= 5
    model_mode = run(client_factory(), mode="model")  # a fresh app: no model, rules only
    assert model_mode["state"] == "completed_rules_only"


@pytest.mark.usefixtures("kb")
def test_def31_a_document_whose_extraction_fails_is_named_and_the_run_goes_on(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.relationship_discovery import service as module

    real = module.extract_rules_async

    async def flaky(source: Any, registry: Any, *args: Any) -> Any:
        if source.document_id == "DEMO-RD-A":
            raise ValueError("synthetic extraction bug")
        return await real(source, registry, *args)

    monkeypatch.setattr(module, "extract_rules_async", flaky)
    client = client_factory()
    result = run(client, mode="rules")
    assert result["state"] == "completed" and result["documents_failed"] == 1
    assert result["documents_rules_only"] == result["documents_total"] - 1
    assert "DEMO-RD-A" in (result["note"] or "") and "ошибк" in (result["note"] or "").lower()
    assert {c["source_doc_id"] for c in candidates(client, state="all")} == {"DEMO-RD-B"}


# --- DEF-45: a draft closed without merge is visible on the candidate, with an audit event ------------------------------
def _submitted(client: TestClient, request_id: str) -> tuple[dict[str, Any], str]:
    run(client, mode="rules")
    cand = _one(client, "DEMO-RD-A", "writes_to")
    assert review(client, cand, "accept").status_code == 200
    sub = submit_previewed(client, [cand["id"]], request_id)
    assert sub.status_code == 200, sub.text
    return cand, sub.json()["proposals"][0]["id"]


@pytest.mark.usefixtures("kb")
def test_def45_a_rejected_draft_turns_the_candidate_into_draft_rejected_with_an_event(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    cand, pid = _submitted(client, "rd-def45-0001")
    rejected = client.post(
        f"/api/drafts/{pid}/reject", json={"comment": "Связь неверна: поток пишет в архив"}
    )
    assert rejected.status_code == 200, rejected.text
    detail = _detail(client, cand["id"])
    assert detail["review_state"] == "draft_rejected" and detail["proposal_id"] == pid
    events = detail["events"]
    assert [e["action"] for e in events] == ["accept", "submit", "draft_rejected"]
    assert events[-1]["actor"] == "local-demo-user"
    assert events[-1]["reason"] == "Связь неверна: поток пишет в архив"
    assert events[-1]["after"] == {
        "review_state": "draft_rejected",
        "draft_outcome": "rejected",
        "proposal_id": pid,
    }
    assert any(
        c["id"] == cand["id"] for c in candidates(client)
    )  # back in the open queue: it needs a decision
    _detail(client, cand["id"])  # observing it again records nothing new
    assert [e["action"] for e in _detail(client, cand["id"])["events"]].count("draft_rejected") == 1
    # no silent one-click resubmit: the person decides again first
    again = client.post(  # any well-formed fingerprint: the candidate's state is checked first
        f"{API}/candidates/submit",
        json={
            "candidate_ids": [cand["id"]],
            "client_request_id": "rd-def45-0002",
            "preview_fingerprint": "0" * 64,
        },
    )
    assert again.status_code == 409 and again.json()["code"] == "candidate_not_accepted"
    reaccepted = review(client, detail, "accept")
    assert reaccepted.status_code == 200 and reaccepted.json()["review_state"] == "accepted_for_submission"
    assert reaccepted.json()["events"][-1]["before"]["review_state"] == "draft_rejected"
    resubmitted = submit_previewed(client, [cand["id"]], "rd-def45-0003")
    assert resubmitted.status_code == 200, resubmitted.text
    new_pid = resubmitted.json()["proposals"][0]["id"]
    assert new_pid != pid
    final = _detail(client, cand["id"])
    assert final["review_state"] == "submitted" and final["proposal_id"] == new_pid
    assert [e["action"] for e in final["events"]] == [
        "accept",
        "submit",
        "draft_rejected",
        "accept",
        "submit",
    ]


@pytest.mark.usefixtures("kb")
def test_def45_a_rejected_draft_can_also_be_rejected_as_a_hypothesis(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    cand, pid = _submitted(client, "rd-def45-0101")
    client.post(f"/api/drafts/{pid}/reject", json={"comment": "Неверно"})
    detail = _detail(client, cand["id"])
    closed = review(client, detail, "reject", reason="Ревью документа показало, что связи нет")
    assert closed.status_code == 200 and closed.json()["review_state"] == "rejected"
    assert run(client, mode="rules")["suppressed"] >= 1


@pytest.mark.usefixtures("kb")
def test_def45_a_deleted_draft_is_reported_too(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory()
    cand, pid = _submitted(client, "rd-def45-0201")
    assert client.delete(f"/api/drafts/{pid}").status_code == 204
    detail = _detail(client, cand["id"])
    assert detail["review_state"] == "draft_rejected"
    assert detail["events"][-1]["after"]["draft_outcome"] == "deleted"


@pytest.mark.usefixtures("kb")
def test_def45_a_merge_request_closed_in_gitlab_is_named_as_such(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    cand, pid = _submitted(client, "rd-def45-0301")
    store = client.app.state.container.proposals._store  # type: ignore[attr-defined]
    # what refresh-status does when GitLab reports the MR closed without merge (the GitLab double is not needed here)
    assert store.transition(pid, {"draft"}, "rejected", comment="Merge Request закрыт в GitLab без merge.")
    store.audit("gitlab-reviewer", "merge_request_closed", pid, "DEMO-RD-A", None, "rejected")
    event = _detail(client, cand["id"])["events"][-1]
    assert (event["action"], event["actor"], event["after"]["draft_outcome"]) == (
        "draft_rejected",
        "gitlab-reviewer",
        "merge_request_closed",
    )


@pytest.mark.usefixtures("kb")
def test_def45_concurrent_readers_record_the_draft_outcome_once(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    cand, pid = _submitted(client, "rd-def45-0401")
    client.post(f"/api/drafts/{pid}/reject", json={"comment": "Неверно"})
    app = client.app

    async def burst() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost", headers=CLIENT_HEADERS
        ) as ac:
            reads = [ac.get(f"{API}/candidates/{cand['id']}") for _ in range(4)]
            lists = [ac.get(f"{API}/candidates", params={"state": "all"}) for _ in range(4)]
            return await asyncio.gather(*reads, *lists)

    responses = client.portal.call(burst)  # type: ignore[union-attr]
    assert {r.status_code for r in responses} == {200}
    assert [e["action"] for e in _detail(client, cand["id"])["events"]].count("draft_rejected") == 1


@pytest.mark.usefixtures("kb")
def test_def45_a_source_changed_after_the_rejected_draft_is_stale(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    client = client_factory()
    cand, pid = _submitted(client, "rd-def45-0501")
    client.post(f"/api/drafts/{pid}/reject", json={"comment": "Неверно"})
    write_doc(workspace, "DEMO-RD-A.md", ALPHA.replace("into dataset", "into the dataset"))
    assert client.post("/api/index/sync").status_code in (200, 202)
    detail = _detail(client, cand["id"])
    assert detail["review_state"] == "stale" and detail["events"][-1]["action"] == "draft_rejected"


# --- DEF-48 + endpoint names for the page (agent H): reader-scoped endpoints, hash and kind ------------------------------
def _as_guest(client: TestClient, hidden: set[str]) -> None:
    """From now on the client is `guest`, who cannot read the `hidden` documents (the actor keeps the full view)."""
    container = client.app.state.container  # type: ignore[attr-defined]
    knowledge = container.knowledge
    original = knowledge.snapshot
    full = client.portal.call(original, UserContext(user_id="local-demo-user", display_name="d"))  # type: ignore[union-attr]
    guest = assemble_snapshot(
        [d for d in full.documents.values() if d.id not in hidden], full.version + "-g", []
    )

    async def scoped(user: UserContext) -> Any:
        return guest if user.user_id == "guest" else await original(user)

    knowledge.snapshot = scoped
    identity = ServerSideTestIdentity()
    identity.current = UserContext(user_id="guest", display_name="Guest", roles=[], is_demo=True)
    container.identity = identity


ENTITY_REGISTRY = doc(
    "DEMO-RD-REG",
    "# Реестр\n\nСинтетический реестр сущностей.\n",
    extra=(
        "entities:\n"
        "  - key: INT-HR-FEED\n    kind: integration\n    name: HR feed\n"
        "  - key: SYS-STAGE-ARIS\n    kind: system\n    name: STAGE\n    scope: ARIS\n"
        "  - key: SYS-STAGE-CATIA\n    kind: system\n    name: STAGE\n    scope: CATIA\n"
        "  - key: INT-STAGE-LOAD\n    kind: integration\n    name: Загрузка STAGE\n"
    ),
)
SECRET_REGISTRY = doc(
    "DEMO-RD-SECRET",
    "# Секрет\n\nСинтетика.\n",
    extra="entities:\n  - key: DATASET-SECRET-X\n    kind: dataset\n    name: Тайный датасет\n",
)
HIDDEN_LINK = "ent:integration:INT-HR-FEED|writes_to|ent:dataset:DATASET-SECRET-X"


def _opaque(triple: str) -> str:
    return hashlib.sha256(triple.encode()).hexdigest()[:20]


@pytest.mark.usefixtures("kb")
def test_def48_a_hidden_entity_leaves_no_trace_in_a_visible_candidate(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(workspace, "DEMO-RD-REG.md", ENTITY_REGISTRY)
    write_doc(workspace, "DEMO-RD-SECRET.md", SECRET_REGISTRY)
    write_doc(
        workspace,
        "DEMO-RD-VIS.md",
        doc("DEMO-RD-VIS", "# Видимый\n\nИнтеграция INT-HR-FEED записывает в Тайный датасет.\n"),
    )
    # a visible denial that names the hidden entity by KEY: equal to the alias only for someone who knows the alias
    write_doc(
        workspace,
        "DEMO-RD-NEG.md",
        doc("DEMO-RD-NEG", "# Опровержение\n\nINT-HR-FEED не записывает в DATASET-SECRET-X.\n"),
    )
    client = client_factory()
    run(client, mode="rules")
    actor = _one(client, "DEMO-RD-VIS")
    assert actor["object"]["entity_id"] == "ent:dataset:DATASET-SECRET-X"
    assert actor["object"]["entity_name"] == "Тайный датасет" and actor["triple_key"] == _opaque(HIDDEN_LINK)
    assert [c["source_doc_id"] for c in actor["conflicts"]] == ["DEMO-RD-NEG"]
    _as_guest(client, {"DEMO-RD-SECRET"})
    listed = _one(client, "DEMO-RD-VIS")
    detail = _detail(client, actor["id"])
    for view in (listed, detail):
        assert view["object"] == {
            "label": "Тайный датасет",
            "kind": None,
            "resolution": "new",  # a name no entity of theirs carries (post-audit R-6: never `unknown`)
            "entity_id": None,
            "candidates": [],
            "proposed_key": None,
            "entity_name": None,
            "entity_scope": None,
            "candidate_entities": [],
        }
        assert view["triple_key"] == _opaque("ent:integration:INT-HR-FEED|writes_to|label:тайный датасет")
        assert view["conflicts"] == []  # «Тайный датасет» = DATASET-SECRET-X is the hidden alias itself
        assert "SECRET-X" not in json.dumps(
            {k: v for k, v in view.items() if k != "events"}, ensure_ascii=False
        )
    assert "SECRET-X" not in json.dumps(detail["events"], ensure_ascii=False)
    accept = review(
        client, listed, "accept"
    )  # a new name without a key must be named first — the same as for a nonexistent one
    assert accept.status_code == 422 and accept.json()["code"] == "endpoint_unresolved"


def test_endpoints_carry_entity_names_and_scopes_for_the_page(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(workspace, "DEMO-RD-REG.md", ENTITY_REGISTRY)
    write_doc(workspace, "DEMO-RD-STAGE.md", STAGE_FLOW)
    client = client_factory()
    run(client, mode="rules")
    cand = _one(client, "DEMO-RD-STAGE")
    assert cand["subject"]["entity_name"] == "Загрузка STAGE" and cand["subject"]["candidate_entities"] == []
    assert cand["object"]["resolution"] == "ambiguous" and cand["object"]["entity_name"] is None
    assert cand["object"]["candidates"] == ["ent:system:SYS-STAGE-ARIS", "ent:system:SYS-STAGE-CATIA"]
    assert cand["object"]["candidate_entities"] == [
        {"id": "ent:system:SYS-STAGE-ARIS", "name": "STAGE", "scope": "ARIS", "kind": "system"},
        {"id": "ent:system:SYS-STAGE-CATIA", "name": "STAGE", "scope": "CATIA", "kind": "system"},
    ]
    _as_guest(client, {"DEMO-RD-REG"})  # the registry hidden: the guest sees none of these entities
    guest = _one(client, "DEMO-RD-STAGE")
    assert guest["object"]["candidate_entities"] == [] and guest["object"]["candidates"] == []
    assert (
        guest["object"]["resolution"] == "new" and guest["object"]["kind"] is None
    )  # «STAGE»: no key, no cue
    # the hidden INT-STAGE-LOAD is named like a key that exists nowhere: a new integration by its prefix (R-6)
    assert guest["subject"]["entity_name"] is None and guest["subject"]["entity_id"] is None
    assert (guest["subject"]["resolution"], guest["subject"]["kind"], guest["subject"]["proposed_key"]) == (
        "new",
        "integration",
        "INT-STAGE-LOAD",
    )


# --- DEF-30: opposite directions and competing constraints are flagged, never resolved automatically ---------------------
FLOW_REGISTRY = doc(
    "DEMO-RD-FREG",
    "# Реестр потоков\n\nСинтетический реестр.\n",
    extra=(
        "entities:\n"
        "  - key: INT-GL-EXPORT\n    kind: integration\n    name: Выгрузка ГК\n"
        "  - key: DATASET-LEDGER\n    kind: dataset\n    name: Ledger\n"
        "  - key: SYS-DWH\n    kind: system\n    name: DWH\n"
        "  - key: DATASET-PARTS\n    kind: dataset\n    name: Детали\n"
        "  - key: RULE-DAILY-DEMO\n    kind: constraint\n    name: Ежедневное обновление\n"
        "  - key: RULE-WEEKLY-DEMO\n    kind: constraint\n    name: Еженедельное обновление\n"
    ),
)
DIR_A = doc("DEMO-RD-DIRA", "# A\n\nINT-GL-EXPORT читает из DATASET-LEDGER и записывает в SYS-DWH.\n")
DIR_B = doc("DEMO-RD-DIRB", "# B\n\nINT-GL-EXPORT читает из SYS-DWH и записывает в DATASET-LEDGER.\n")


def _conflict_kinds(c: dict[str, Any]) -> list[tuple[str, str, bool]]:
    return sorted((x["kind"], x["source_doc_id"], x["requires_reason"]) for x in c["conflicts"])


@pytest.mark.usefixtures("kb")
def test_def30_opposite_directions_of_two_documents_are_conflicts_that_need_a_reason(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(workspace, "DEMO-RD-FREG.md", FLOW_REGISTRY)
    write_doc(workspace, "DEMO-RD-DIRA.md", DIR_A)
    write_doc(workspace, "DEMO-RD-DIRB.md", DIR_B)
    client = client_factory()
    run(client, mode="rules")
    rows = {
        (c["source_doc_id"], c["predicate"], c["object"]["entity_id"]): c
        for c in candidates(client, state="all")
        if c["source_doc_id"] in ("DEMO-RD-DIRA", "DEMO-RD-DIRB")
    }
    assert len(rows) == 4
    for (doc_id, _, _), cand in rows.items():
        other = "DEMO-RD-DIRB" if doc_id == "DEMO-RD-DIRA" else "DEMO-RD-DIRA"
        assert _conflict_kinds(cand) == [("opposite_direction", other, True)], cand["conflicts"]
        assert "обратном направлении" in cand["conflicts"][0]["message"]
    reads = rows[("DEMO-RD-DIRA", "reads_from", "ent:dataset:DATASET-LEDGER")]
    assert "записывает в DATASET-LEDGER" in reads["conflicts"][0]["excerpt"]
    refused = review(client, reads, "accept")
    assert refused.status_code == 422 and refused.json()["code"] == "conflict_reason_required"
    assert (
        review(client, reads, "accept", reason="Поток двунаправленный: сверено с владельцем").status_code
        == 200
    )
    # a rejected hypothesis no longer contradicts anything
    writes_b = rows[("DEMO-RD-DIRB", "writes_to", "ent:dataset:DATASET-LEDGER")]
    assert review(client, writes_b, "reject", reason="Опечатка в документе B").status_code == 200
    assert _detail(client, reads["id"])["conflicts"] == []


@pytest.mark.usefixtures("kb")
def test_def30_both_directions_in_one_document_are_not_a_conflict(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(workspace, "DEMO-RD-FREG.md", FLOW_REGISTRY)
    write_doc(
        workspace,
        "DEMO-RD-BOTH.md",
        doc(
            "DEMO-RD-BOTH", "# Оба\n\nINT-GL-EXPORT читает из DATASET-LEDGER и записывает в DATASET-LEDGER.\n"
        ),
    )
    client = client_factory()
    run(client, mode="rules")
    rows = [c for c in candidates(client, state="all") if c["source_doc_id"] == "DEMO-RD-BOTH"]
    assert len(rows) == 2 and all(c["conflicts"] == [] for c in rows)


@pytest.mark.usefixtures("kb")
def test_def30_competing_constraints_on_one_target_are_flagged_without_blocking(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(workspace, "DEMO-RD-FREG.md", FLOW_REGISTRY)
    write_doc(
        workspace,
        "DEMO-RD-DAY.md",
        doc(
            "DEMO-RD-DAY",
            "# День\n\nПравило RULE-DAILY-DEMO применяется к DATASET-PARTS: обновление раз в 24 часа.\n",
        ),
    )
    write_doc(
        workspace,
        "DEMO-RD-WEEK.md",
        doc(
            "DEMO-RD-WEEK",
            "# Неделя\n\nПравило RULE-WEEKLY-DEMO применяется к DATASET-PARTS: обновление раз в неделю, "
            "ежедневное обновление запрещено.\n",
        ),
    )
    client = client_factory()
    run(client, mode="rules")
    day = _one(client, "DEMO-RD-DAY")
    week = _one(client, "DEMO-RD-WEEK")
    assert _conflict_kinds(day) == [("competing_constraint", "DEMO-RD-WEEK", False)]
    assert _conflict_kinds(week) == [("competing_constraint", "DEMO-RD-DAY", False)]
    assert "RULE-WEEKLY-DEMO" in day["conflicts"][0]["message"]
    # the system cannot know whether the two exclude each other: a warning, the person decides
    assert review(client, day, "accept").status_code == 200


@pytest.mark.usefixtures("kb")
def test_def30_a_candidate_against_a_verified_relation_of_another_document(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    write_doc(
        workspace,
        "DEMO-RD-FREG.md",
        FLOW_REGISTRY.replace(
            "---\n\n# Реестр потоков",
            "entity_relations:\n  - subject: INT-GL-EXPORT\n    predicate: writes_to\n    object: DATASET-LEDGER\n"
            "---\n\n# Реестр потоков",
        ),
    )
    write_doc(
        workspace,
        "DEMO-RD-READ.md",
        doc("DEMO-RD-READ", "# Чтение\n\nINT-GL-EXPORT читает из DATASET-LEDGER.\n"),
    )
    client = client_factory()
    rel = client.get("/api/entity-graph/entities/ent:integration:INT-GL-EXPORT").json()["relations"]
    assert [(r["predicate"], r["status"]) for r in rel] == [("writes_to", "verified")]
    run(client, mode="rules")
    (conflict,) = _one(client, "DEMO-RD-READ")["conflicts"]
    assert (conflict["kind"], conflict["source_doc_id"], conflict["requires_reason"]) == (
        "opposite_direction",
        "DEMO-RD-FREG",
        True,
    )
    assert (
        conflict["start_offset"] is None and "INT-GL-EXPORT writes_to DATASET-LEDGER" in conflict["excerpt"]
    )


# --- agent E: the M10 prompt version follows the untrusted-data wrapper -----------------------------------------------
def test_the_model_hypotheses_carry_prompt_version_two() -> None:
    from app.adapters.ai.discovery_protocol import PROMPT_VERSION
    from app.services.relationship_discovery.extract import Registry, SourceText, extract_model

    class Scripted:
        supports_relationship_discovery = True

        async def discover_relations(self, request: Any) -> str:
            return json.dumps(
                {
                    "relations": [
                        {
                            "subject": "INT-PV-DEMO",
                            "subject_kind": "integration",
                            "predicate": "writes_to",
                            "object": "DATASET-PV-DEMO",
                            "object_kind": "dataset",
                            "quote": "INT-PV-DEMO writes into DATASET-PV-DEMO",
                            "confidence": 0.8,
                            "explanation": "явная формулировка",
                        }
                    ]
                }
            )

    source = SourceText(
        "DEMO-PV", "rev-1", "approved", "PV", "# PV\n\nINT-PV-DEMO writes into DATASET-PV-DEMO.\n"
    )
    found = asyncio.run(extract_model(source, Registry(), Scripted(), provider_name="scripted"))
    assert PROMPT_VERSION == "skh-relations/2"
    assert [(c.method, c.prompt_version) for c in found.candidates] == [("model", "skh-relations/2")]


# --- DEF-25 (verification): one draft per decision also on the re-decision path of DEF-45 -------------------------------
@pytest.mark.usefixtures("kb")
def test_def25_after_a_rejected_draft_concurrent_reaccepts_and_resubmits_converge(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    cand, pid = _submitted(client, "rd-def25-0001")
    client.post(f"/api/drafts/{pid}/reject", json={"comment": "Неверно"})
    detail = _detail(client, cand["id"])
    app = client.app
    body = {
        "action": "accept",
        "expected_source_revision": detail["source_revision"],
        "expected_revision": detail["revision"],
    }

    async def burst() -> tuple[list[httpx.Response], list[httpx.Response]]:
        transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost", headers=CLIENT_HEADERS
        ) as ac:
            accepts = await asyncio.gather(
                *[ac.post(f"{API}/candidates/{cand['id']}/review", json=body) for _ in range(5)]
            )
            plan = await ac.post(f"{API}/candidates/preview-promotion", json={"candidate_ids": [cand["id"]]})
            fingerprint = plan.json()["fingerprint"]  # one preview, six clicks (DEF-33)
            submits = await asyncio.gather(
                *[
                    ac.post(
                        f"{API}/candidates/submit",
                        json={
                            "candidate_ids": [cand["id"]],
                            "client_request_id": f"rd-def25-burst-{n:02d}",
                            "preview_fingerprint": fingerprint,
                        },
                    )
                    for n in range(6)
                ]
            )
            return accepts, submits

    accepts, submits = client.portal.call(burst)  # type: ignore[union-attr]
    assert {r.status_code for r in accepts} <= {200, 409} and any(r.status_code == 200 for r in accepts)
    assert {r.status_code for r in submits} == {200}
    new_ids = {r.json()["proposals"][0]["id"] for r in submits}
    assert len(new_ids) == 1 and pid not in new_ids
    drafts = [d for d in client.get("/api/drafts").json()["items"] if d["document_id"] == "DEMO-RD-A"]
    assert sorted(d["status"] for d in drafts) == ["draft", "rejected"]  # the rejected one and ONE new draft
    events = [e["action"] for e in _detail(client, cand["id"])["events"]]
    assert events == ["accept", "submit", "draft_rejected", "accept", "submit"]
