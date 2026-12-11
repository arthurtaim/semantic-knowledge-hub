"""Batch Knowledge Approval & GitLab Publication (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b, docs/KNOWLEDGE_ONBOARDING.md
«Пакетное согласование»): the five targeted scenarios of the task, on a small SYNTHETIC batch and the stateful GitLab
TEST DOUBLE (no network, no model calls; nothing here proves real-GitLab behaviour). The `gitlab` fixture asserts after
every scenario that nothing was ever written to the protected branch."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.authz import Action
from app.domain.schema import load_frontmatter, split_frontmatter
from tests.support.gitlab_env import BASE_URL, Env
from tests.test_onboarding import zip_bytes

API = "/api/onboarding/batches"
PB = "/api/proposal-batches"


def doc(doc_id: str, title: str, extra: str = "", body: str = "") -> str:
    return (
        f"---\nid: {doc_id}\ntitle: {title}\ntype: guide\nstatus: draft\nowner: demo-team\n{extra}synthetic: true\n"
        f"---\n# {title}\n\n{body or 'Синтетический учебный текст пакета.'}\n"
    )


# four interlinked synthetic files: A depends on B and refers to C and an existing document; C states its own level;
# D has no YAML (its ID is allocated when its draft is created)
FILES = {
    "a.md": doc(
        "DEMO-BAT-001",
        "Пакет — поток загрузки",
        "tags: [batch, flow]\nrelations:\n  depends_on: [DEMO-BAT-002]\nrelated_ids: [DEMO-BAT-003, SEM-ARCH-001]\n",
        "МаркерПакетаА: поток описан в [[DEMO-BAT-002]].",
    ),
    "b.md": doc(
        "DEMO-BAT-002", "Пакет — интеграция", "tags: [batch, integration]\nrelated_ids: [DEMO-BAT-001]\n"
    ),
    "c.md": doc("DEMO-BAT-003", "Пакет — справочник", "tags: [batch]\nimportance: t2\n"),
    "d.md": "# Пакет — заметки эксплуатации\n\nСинтетические заметки без YAML для проверки пакета.\n",
}


def upload(client: TestClient, files: dict[str, str], *, ready: bool = False) -> dict[str, Any]:
    response = client.post(
        API,
        files=[("files", ("batch.zip", zip_bytes(files), "application/zip"))],
        data={"source_ready": "true" if ready else "false"},
    )
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


def by_path(batch: dict[str, Any]) -> dict[str, str]:
    return {i["path"].rsplit("/", 1)[-1]: i["item_id"] for i in batch["items"]}


def importance(client: TestClient, batch_id: str, **request: Any) -> dict[str, Any]:
    """The dry run, then (unless `dry_only`) the apply with its fingerprint."""
    dry_only = request.pop("dry_only", False)
    preview = client.post(f"{API}/{batch_id}/importance", json={**request, "dry_run": True})
    assert preview.status_code == 200, preview.text
    if dry_only:
        data: dict[str, Any] = preview.json()
        return data
    applied = client.post(
        f"{API}/{batch_id}/importance",
        json={**request, "dry_run": False, "fingerprint": preview.json()["fingerprint"]},
    )
    assert applied.status_code == 200, applied.text
    result: dict[str, Any] = applied.json()
    return result


def levels(client: TestClient, batch_id: str) -> dict[str, str | None]:
    batch = client.get(f"{API}/{batch_id}").json()
    return {i["path"].rsplit("/", 1)[-1]: i["importance"] for i in batch["items"]}


def confirm(client: TestClient, batch_id: str, item_ids: list[str], key: str) -> dict[str, str]:
    plan = client.post(f"{API}/{batch_id}/preview", json={"item_ids": item_ids}).json()
    assert plan["blocked"] == [], plan["blocked"]
    result = client.post(
        f"{API}/{batch_id}/confirm",
        json={
            "expected_revision": plan["revision"],
            "fingerprint": plan["fingerprint"],
            "item_ids": item_ids,
            "idempotency_key": key,
        },
    ).json()
    assert result["failed"] == 0, result
    return {i: o["proposal_id"] for i, o in result["outcomes"].items()}


def imported_batch(
    client: TestClient, *, ready: bool, level_all: str | None = "t3"
) -> tuple[str, dict[str, str]]:
    """Upload → bulk level for every file → drafts → ONE proposal batch. Returns (proposal batch id, file → draft)."""
    batch = upload(client, FILES, ready=ready)
    batch_id, items = batch["batch_id"], by_path(batch)
    if level_all:
        importance(client, batch_id, level=level_all, overwrite=True)
    drafts = confirm(client, batch_id, list(items.values()), f"bat-{batch_id[:12]}")
    made = client.post(f"{API}/{batch_id}/proposal-batch")
    assert made.status_code == 200, made.text
    assert client.get(f"{API}/{batch_id}").json()["proposal_batch_id"] == made.json()["proposal_batch_id"]
    return made.json()["proposal_batch_id"], {name: drafts[item] for name, item in items.items()}


def check(client: TestClient, pb: str) -> dict[str, Any]:
    response = client.get(f"{PB}/{pb}/check")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def approve(client: TestClient, pb: str, checked: dict[str, Any]) -> Any:
    return client.post(
        f"{PB}/{pb}/approve",
        json={"expected_version": checked["version"], "fingerprint": checked["fingerprint"]},
    )


def issues(checked: dict[str, Any], kind: str) -> dict[str, set[str]]:
    return {m["document_id"]: {i["code"] for i in m[kind]} for m in checked["members"]}


def branch_commits(gitlab: Env, branch: str) -> list[Any]:
    """The commits a branch has beyond main."""
    state = gitlab.state
    main = set(state.ancestry(state.branches["main"]))
    return [state.commits[c] for c in state.ancestry(state.branches[branch]) if c not in main]


def front(content: str) -> dict[str, Any]:
    return load_frontmatter(split_frontmatter(content)[0])


def members_edit(client: TestClient, pb: str, kind: str, **request: Any) -> dict[str, Any]:
    """A proposal batch's bulk change of its drafts: the dry run, then the apply with its fingerprint."""
    version = client.get(f"{PB}/{pb}").json()["version"]
    body = {"expected_version": version, **request}
    preview = client.post(f"{PB}/{pb}/{kind}", json={**body, "dry_run": True})
    assert preview.status_code == 200, preview.text
    applied = client.post(
        f"{PB}/{pb}/{kind}", json={**body, "dry_run": False, "fingerprint": preview.json()["fingerprint"]}
    )
    assert applied.status_code == 200, applied.text
    result: dict[str, Any] = applied.json()
    return result


# --- 1 ------------------------------------------------------------------------------------------------------------
def test_1_bulk_importance_with_individual_exclusions_never_overwrites_silently(gitlab: Env) -> None:
    """In the import before the drafts, and on a batch's drafts already created (with «Готовая документация»)."""
    client = gitlab.client
    batch = upload(client, FILES)
    batch_id, items = batch["batch_id"], by_path(batch)
    assert batch["importance_counts"] == {"t1": 0, "t2": 1, "t3": 0, "t4": 0, "none": 3}

    # the whole batch at T3, b.md excluded by the person: c.md keeps the level its file states
    preview = importance(client, batch_id, level="t3", exclude_item_ids=[items["b.md"]], dry_only=True)
    actions = {c["path"]: c["action"] for c in preview["items"]}
    assert actions == {"a.md": "set", "b.md": "excluded", "c.md": "kept", "d.md": "set"}
    assert (preview["changes"], preview["kept"], preview["excluded"]) == (2, 1, 1)
    assert preview["distribution_after"] == {"t1": 0, "t2": 1, "t3": 2, "t4": 0, "none": 1}
    assert levels(client, batch_id) == {"a.md": None, "b.md": None, "c.md": "t2", "d.md": None}  # a dry run

    # a file changed after the preview: the apply refuses and changes nothing
    client.patch(
        f"{API}/{batch_id}/items/{items['a.md']}",
        json={"expected_revision": 1, "fields": {"owner": "data-team"}},
    ).raise_for_status()
    stale = client.post(
        f"{API}/{batch_id}/importance",
        json={
            "level": "t3",
            "exclude_item_ids": [items["b.md"]],
            "dry_run": False,
            "fingerprint": preview["fingerprint"],
        },
    )
    assert stale.status_code == 409 and stale.json()["code"] == "fingerprint_mismatch"
    assert levels(client, batch_id)["a.md"] is None

    applied = importance(client, batch_id, level="t3", exclude_item_ids=[items["b.md"]])
    assert applied["changes"] == 2
    assert levels(client, batch_id) == {"a.md": "t3", "b.md": None, "c.md": "t2", "d.md": "t3"}

    # by tag, only the files without a level: just b.md
    tagged = importance(client, batch_id, level="t4", scope={"tags": ["integration"], "only_unset": True})
    assert [c["path"] for c in tagged["items"]] == ["b.md"] and tagged["changes"] == 1

    # another level for c.md needs the explicit overwrite
    kept = importance(client, batch_id, level="t1", scope={"item_ids": [items["c.md"]]})
    assert kept["changes"] == 0 and kept["items"][0]["action"] == "kept"
    overwritten = importance(
        client, batch_id, level="t1", scope={"item_ids": [items["c.md"]]}, overwrite=True
    )
    assert overwritten["overwrites"] == 1
    assert levels(client, batch_id) == {"a.md": "t3", "b.md": "t4", "c.md": "t1", "d.md": "t3"}
    assert client.get(f"{API}/{batch_id}").json()["importance_counts"]["none"] == 0
    # the person's decision of each file: the level is stored as the person's field, nothing reached GitLab
    detail = client.get(f"{API}/{batch_id}/items/{items['a.md']}").json()
    assert detail["decisions"]["fields"]["importance"] == "t3"

    # the drafts already exist (the Greenfield case, no re-upload): the same person-made bulk operation on a proposal
    # batch's drafts — level and «Готовая документация» — through their own compare-and-set, a history record each
    pb, drafts = imported_batch(client, ready=False, level_all=None)
    ids = {v: k for k, v in drafts.items()}
    assert issues(check(client, pb), "errors") == {
        "DEMO-BAT-001": {"importance_required"},
        "DEMO-BAT-002": {"importance_required"},
        "DEMO-BAT-003": set(),
        next(m["document_id"] for m in check(client, pb)["members"] if ids[m["proposal_id"]] == "d.md"): {
            "importance_required"
        },
    }
    version = client.get(f"{PB}/{pb}").json()["version"]
    body = {"expected_version": version, "level": "t3", "exclude": [drafts["b.md"]]}
    preview = client.post(f"{PB}/{pb}/importance", json=body).json()
    assert {ids[c["proposal_id"]]: c["action"] for c in preview["items"]} == {
        "a.md": "set",
        "b.md": "excluded",
        "c.md": "kept",
        "d.md": "set",
    }
    # a fingerprint of another preview (b.md included): nothing written
    other = client.post(f"{PB}/{pb}/importance", json={**body, "exclude": []}).json()
    stale = client.post(
        f"{PB}/{pb}/importance", json={**body, "dry_run": False, "fingerprint": other["fingerprint"]}
    )
    assert stale.status_code == 409 and stale.json()["code"] == "fingerprint_mismatch"
    assert front(gitlab.detail(drafts["a.md"])["proposed_content"]).get("importance") is None

    applied = members_edit(client, pb, "importance", level="t3", exclude=[drafts["b.md"]])
    assert (applied["changes"], applied["kept"], applied["excluded"]) == (2, 1, 1)
    level = {n: front(gitlab.detail(d)["proposed_content"]).get("importance") for n, d in drafts.items()}
    assert level == {"a.md": "t3", "b.md": None, "c.md": "t2", "d.md": "t3"}
    history = gitlab.detail(drafts["a.md"])["history"]
    assert {"action": "importance_set_in_batch", "operation_id": pb} in [
        {"action": e["action"], "operation_id": e["operation_id"]} for e in history
    ]
    assert members_edit(client, pb, "importance", level="t4", only_unset=True)["changes"] == 1  # b.md only
    assert members_edit(client, pb, "importance", level="t1", proposal_ids=[drafts["c.md"]])["kept"] == 1

    ready = members_edit(client, pb, "source-ready")
    assert ready["changes"] == 4
    assert {front(gitlab.detail(d)["proposed_content"])["status"] for d in drafts.values()} == {"approved"}
    checked = check(client, pb)
    assert checked["approvable"] and checked["summary"]["importance"] == {
        "t1": 0,
        "t2": 1,
        "t3": 2,
        "t4": 1,
        "none": 0,
    }
    assert approve(client, pb, checked).status_code == 200
    locked = client.post(
        f"{PB}/{pb}/importance", json={"expected_version": checked["version"], "level": "t1"}
    )
    assert locked.status_code == 409 and locked.json()["code"] == "invalid_transition"
    assert gitlab.state.mrs == [] and list(gitlab.state.branches) == ["main"]


# --- 2 ------------------------------------------------------------------------------------------------------------
def test_2_the_check_blocks_errors_rights_and_a_change_after_the_preview(
    gitlab: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = gitlab.client
    # b.md is left without a level (bulk level for the others only)
    batch = upload(client, FILES)
    batch_id, items = batch["batch_id"], by_path(batch)
    importance(client, batch_id, level="t3", exclude_item_ids=[items["b.md"]])
    plan = client.post(f"{API}/{batch_id}/preview", json={"item_ids": list(items.values())}).json()
    warned = {p["path"]: {w["code"] for w in p["warnings"]} for p in plan["planned"]}
    assert {"importance_missing", "no_template"} <= warned["b.md"]  # warnings: neither blocks a draft
    drafts = confirm(client, batch_id, list(items.values()), "bat-check-0001")
    pb = client.post(f"{API}/{batch_id}/proposal-batch").json()["proposal_batch_id"]
    update = gitlab.new_proposal()  # a change of an existing document joins the same batch
    out = client.get(f"{PB}/{pb}").json()
    client.patch(
        f"{PB}/{pb}/members", json={"expected_version": out["version"], "add": [update["id"]]}
    ).raise_for_status()

    checked = check(client, pb)
    errors = issues(checked, "errors")
    assert errors["DEMO-BAT-002"] == {"importance_required"}
    assert not checked["approvable"] and checked["summary"]["errors"] == 1
    refused = approve(client, pb, checked)
    assert refused.status_code == 422 and refused.json()["code"] == "batch_not_approvable"

    # exclude b.md: a.md links to it — a warning (no fictitious link), not an error
    client.patch(
        f"{PB}/{pb}/members",
        json={"expected_version": checked["version"], "exclude": [drafts[items["b.md"]]]},
    ).raise_for_status()
    checked = check(client, pb)
    assert checked["approvable"], checked
    warnings = issues(checked, "warnings")
    assert "link_target_excluded" in warnings["DEMO-BAT-001"]
    assert checked["summary"]["excluded"] == 1 and checked["summary"]["updates"] == 1

    # the source of the update changes after the preview: a revision conflict, and the old fingerprint is refused
    response = TestClient(gitlab.mock, base_url=BASE_URL).post(
        "/__mock__/commit", json={"path": "docs/SEM-ARCH-001.md"}
    )
    assert response.status_code == 200
    stale = approve(client, pb, checked)
    assert stale.status_code == 409 and stale.json()["code"] == "fingerprint_mismatch"
    rechecked = check(client, pb)
    assert "revision_conflict" in issues(rechecked, "errors")["SEM-ARCH-001"]
    assert not rechecked["approvable"]

    # without the right to approve: a blocking error in the check, 403 on approve
    client.patch(
        f"{PB}/{pb}/members", json={"expected_version": rechecked["version"], "exclude": [update["id"]]}
    ).raise_for_status()
    policy = client.app.state.container.policy  # type: ignore[attr-defined]
    monkeypatch.setattr(policy, "allows", lambda user, action: action != Action.review_proposal)
    denied = check(client, pb)
    assert "insufficient_rights" in {e["code"] for e in denied["batch_errors"]}
    assert approve(client, pb, denied).status_code == 403
    monkeypatch.undo()
    # nothing was approved or written: every member is still a draft, no GitLab write
    for proposal_id in (drafts[items["a.md"]], drafts[items["c.md"]], drafts[items["d.md"]]):
        assert gitlab.detail(proposal_id)["status"] == "draft"
    assert gitlab.state.mrs == [] and gitlab.requests("POST", "/repository/commits") == 0


# --- 3 ------------------------------------------------------------------------------------------------------------
def test_3_one_approval_one_commit_one_mr_with_resolved_links(gitlab: Env) -> None:
    client = gitlab.client
    pb, drafts = imported_batch(client, ready=True)
    checked = check(client, pb)
    assert checked["approvable"], checked
    assert checked["summary"]["members"] == 4 and checked["summary"]["importance"]["t3"] == 4

    approved = approve(client, pb, checked)
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "approved"
    for proposal_id in drafts.values():  # each member: its own «Готово к ревью» decision, tied to the batch
        detail = gitlab.detail(proposal_id)
        assert detail["status"] == "ready_for_review"
        assert {"action": "marked_ready_for_review", "operation_id": pb} in [
            {"action": e["action"], "operation_id": e["operation_id"]} for e in detail["history"]
        ]
        assert detail["can_submit"] is False  # a member goes to GitLab only with its batch

    submitted = client.post(f"{PB}/{pb}/submit")
    assert submitted.status_code == 200, submitted.text
    out = submitted.json()
    assert out["state"] == "submitted" and out["merge_request"]["iid"] == "1"
    # ONE branch, ONE commit with every file, ONE MR
    assert len(gitlab.state.mrs) == 1 and gitlab.requests("POST", "/merge_requests") == 1
    branch = out["branch_name"]
    assert branch.startswith("kb/update/batch-") and set(gitlab.state.branches) == {"main", branch}
    commits = branch_commits(gitlab, branch)
    assert len(commits) == 1 and gitlab.requests("POST", "/repository/commits") == 1
    assert f"Proposal-Batch-Id: {pb}" in commits[0].message
    main_files = gitlab.state.commits[gitlab.state.branches["main"]].files
    added = {p: c for p, c in commits[0].files.items() if p not in main_files}
    assert len(added) == 4
    metas = {front(c)["id"]: front(c) for c in added.values()}
    allocated = next(i for i in metas if not i.startswith("DEMO-BAT-"))
    assert metas["DEMO-BAT-001"]["relations"]["depends_on"] == ["DEMO-BAT-002"]
    assert set(metas["DEMO-BAT-001"]["related_ids"]) == {"DEMO-BAT-003", "SEM-ARCH-001"}
    for meta in metas.values():  # ready documentation: approved after the merge; the person's level
        assert (meta["status"], meta["importance"]) == ("approved", "t3")
    # no staging identity reached GitLab: no item ids, no batch entity ids, the allocated ID is a document ID
    text = "\n".join(added.values())
    batch_items = client.get(f"{API}").json()[0]
    assert "be:" not in text and batch_items["batch_id"] not in text
    assert allocated in {gitlab.detail(p)["document_id"] for p in drafts.values()}
    for proposal_id in drafts.values():
        assert gitlab.detail(proposal_id)["status"] == "submitted_to_gitlab"


# --- 4 ------------------------------------------------------------------------------------------------------------
def test_4_gitlab_failures_publish_nothing_and_the_retry_never_duplicates(gitlab: Env) -> None:
    client = gitlab.client
    pb, drafts = imported_batch(client, ready=False)
    approve(client, pb, check(client, pb)).raise_for_status()

    # (a) the commit is refused: nothing is published, every member says so, no MR
    gitlab.fault("POST", "/repository/commits", status=503, times=3)
    failed = client.post(f"{PB}/{pb}/submit")
    assert failed.status_code in (502, 503), failed.text
    out = client.get(f"{PB}/{pb}").json()
    assert out["state"] == "submission_failed" and out["can_submit"]
    assert gitlab.state.mrs == []
    assert all(gitlab.detail(p)["status"] == "submission_failed" for p in drafts.values())
    branch = out["branch_name"] or f"kb/update/batch-{pb[:12]}"
    assert branch not in gitlab.state.branches or branch_commits(gitlab, branch) == []

    # (b) the commit lands but its answer is lost, (c) so does the MR's: the publisher inspects GitLab before any
    # repeat — the commit and the MR are found, never written twice (in this attempt or the next one)
    gitlab.state.faults.clear()
    gitlab.fault("POST", "/repository/commits", mode="apply_then_timeout")
    gitlab.fault("POST", "/merge_requests", mode="apply_then_timeout")
    gitlab.fault(
        "GET", "/merge_requests", status=503, times=20, skip=1
    )  # GitLab cannot be asked about the MR
    lost = client.post(f"{PB}/{pb}/submit")
    assert lost.status_code in (502, 503), lost.text
    out = client.get(f"{PB}/{pb}").json()
    assert out["state"] == "submission_failed" and out["uncertain"]  # the state is kept, the outcome unknown
    assert len(gitlab.state.mrs) == 1 and len(branch_commits(gitlab, out["branch_name"] or branch)) == 1
    gitlab.state.faults.clear()  # GitLab answers again: the next attempt finds both, writes neither
    for _ in range(3):
        if client.get(f"{PB}/{pb}").json()["state"] == "submitted":
            break
        client.post(f"{PB}/{pb}/refresh-status")
        client.post(f"{PB}/{pb}/submit")
    out = client.get(f"{PB}/{pb}").json()
    assert out["state"] == "submitted", out
    branch = out["branch_name"]
    assert len(branch_commits(gitlab, branch)) == 1
    assert len(gitlab.state.mrs) == 1
    assert all(gitlab.detail(p)["status"] == "submitted_to_gitlab" for p in drafts.values())
    # a repeated submit of a submitted batch is refused, nothing new in GitLab
    again = client.post(f"{PB}/{pb}/submit")
    assert again.status_code == 409
    assert len(gitlab.state.mrs) == 1 and len(branch_commits(gitlab, branch)) == 1


# --- 5 ------------------------------------------------------------------------------------------------------------
def test_5_after_the_merge_one_sync_publishes_the_batch_and_the_single_flow_still_works(gitlab: Env) -> None:
    client = gitlab.client
    existing = gitlab.doc()
    count = client.get("/api/documents").json()["total"]
    pb, drafts = imported_batch(client, ready=True)
    approve(client, pb, check(client, pb)).raise_for_status()
    # a member goes to GitLab only with its batch
    member = drafts["a.md"]
    single = gitlab.submit(member)
    assert single.status_code == 409 and single.json()["code"] == "proposal_in_batch"
    client.post(f"{PB}/{pb}/submit").raise_for_status()
    assert client.get("/api/documents/DEMO-BAT-001").status_code == 404  # an open MR is not knowledge

    merged = TestClient(gitlab.mock, base_url=BASE_URL).post("/__mock__/merge-requests/1/merge")
    assert merged.status_code == 200, merged.text
    out = client.post(f"{PB}/{pb}/refresh-status")
    assert out.status_code == 200, out.text
    assert out.json()["state"] == "merged"
    for proposal_id in drafts.values():
        detail = gitlab.detail(proposal_id)
        assert detail["status"] == "merged" and detail["merged_revision"]
    # the documents, their links and the graph — after the merge and ONE sync
    for doc_id in ("DEMO-BAT-001", "DEMO-BAT-002", "DEMO-BAT-003"):
        assert gitlab.doc(doc_id)["status"] == "approved"
    assert client.get("/api/documents").json()["total"] == count + 4
    neighbors = client.get("/api/graph/nodes/doc:DEMO-BAT-001/neighbors").json()
    edges = {(e.get("source"), e.get("type"), e.get("target")) for e in neighbors.get("edges", [])}
    assert ("doc:DEMO-BAT-001", "depends_on", "doc:DEMO-BAT-002") in edges, edges
    # the existing documents stay as they were
    assert gitlab.doc()["revision"] == existing["revision"]

    # the single-proposal flow is unchanged: its own branch and MR
    proposal = gitlab.new_proposal("SEM-GLOSS-001", "Абзац одиночного предложения после пакета.")
    gitlab.ready(proposal["id"])
    submitted = gitlab.submit(proposal["id"])
    assert submitted.status_code == 200, submitted.text
    assert len(gitlab.state.mrs) == 2
    assert gitlab.state.mrs[1]["source_branch"].startswith("kb/update/SEM-GLOSS-001-")
