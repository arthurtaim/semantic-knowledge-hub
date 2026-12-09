"""A-G5-08 (MR side), A-G5-09 (mixed snapshots / concurrency), A-CROSS-04 (G4 structured table merged via MR),
A-CROSS-05 (G1 freshness confirmation merged via MR). In-process GitLab TEST DOUBLE only.
Tests assert the CORRECT behaviour (a failing test = a defect), unless named test_repro_*."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from audit_fx import as_reader, doc
from g5_helpers import dump, hist, merge_mr, mr_commit_shas, mr_of, propose, put_file, refresh, seed, submit
from tests.conftest import CLIENT_HEADERS
from tests.support.gitlab_env import GITLAB_SETTINGS, Env, patch_gitlab_transport
from tests.support.gitlab_mock import GitLabMock

BASE = "# Документ\n\nСинтетический текст аудитора для истории решений.\n"
TABLE = (
    '```skh-table\n{"schema":"skh-table/1","rows":2,"columns":2,"cells":['
    '{"id":"h1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Параметр и значение"},'
    '{"id":"a","r":1,"c":0,"rowspan":1,"colspan":1,"text":"Частота"},'
    '{"id":"b","r":1,"c":1,"rowspan":1,"colspan":1,"text":"%s"}]}\n```\n'
)


def _merged(env: Env, doc_id: str, content: str) -> tuple[dict[str, Any], str, dict[str, Any]]:
    d = propose(env, doc_id, content)
    submit(env, d["id"])
    iid = mr_of(env, d["id"])["iid"]
    merge_mr(env, iid)
    det = refresh(env, d["id"])
    return d, iid, det


# --- A-G5-08: a hidden ADR's MR / proposer never reach another document's history --------------------------------


def test_a08_hidden_adrs_mr_and_proposer_leave_no_trace(gitlab: Env) -> None:
    seed(gitlab, "AUD-G8-DOC", BASE + "\nСм. [[AUD-G8-ADR]].\n")
    seed(gitlab, "AUD-G8-ADR", BASE, typ="decision")
    d, iid, det = _merged(gitlab, "AUD-G8-ADR", doc("AUD-G8-ADR", BASE + "\nРешение уточнено.\n", typ="decision"))
    seen = hist(gitlab.client, "AUD-G8-DOC")
    ev = [e for e in seen["events"] if e["document"]["id"] == "AUD-G8-ADR"]
    assert ev and ev[0]["merge_request_url"] and ev[0]["proposed_by"] == d["author"]
    as_reader(gitlab.client, "aud-reader", {"AUD-G8-ADR"})
    h = hist(gitlab.client, "AUD-G8-DOC")
    text = dump(h)
    assert "AUD-G8-ADR" not in text and f"merge_requests/{iid}" not in text and d["id"] not in text
    assert h["events"] == [] and h["summary"] == {"decisions": 0, "supersedes": 0, "superseded_by": 0}


# --- A-G5-09: mixed snapshots inside one request -------------------------------------------------------------------


def test_a09_commit_between_the_snapshot_and_the_mr_match_never_confirms_a_foreign_revision(gitlab: Env) -> None:
    seed(gitlab, "AUD-G9-A", BASE)
    text = doc("AUD-G9-A", BASE + "\nПравка через MR.\n")
    d, iid, det = _merged(gitlab, "AUD-G9-A", text)
    container = gitlab.client.app.state.container
    original = container.proposals.merged_approvals
    state = gitlab.state
    landed: list[str] = []

    async def interleaved(user: Any, wanted: Any) -> Any:
        with state._lock:  # a direct commit lands between the decision snapshot and the MR match
            landed.append(state.commit_on("main", "direct", {"docs/AUD-G9-A.md": text + "\nПрямая правка.\n"}).id)
        return await original(user, wanted)

    container.proposals.merged_approvals = interleaved  # type: ignore[method-assign]
    h = hist(gitlab.client, "AUD-G9-A")
    container.proposals.merged_approvals = original  # type: ignore[method-assign]
    cur = h["current_revision"]
    print("A09_MR", cur["state"], cur["revision"][:8], "merged", det["merged_revision"][:8], "landed", landed[0][:8])
    if cur["state"] == "verified_merge_request":
        assert cur["revision"] == det["merged_revision"] and cur["revision"] in mr_commit_shas(gitlab, iid)
    assert not (cur["state"] == "verified_merge_request" and cur["revision"] == landed[0])
    after = hist(gitlab.client, "AUD-G9-A")["current_revision"]
    assert after["revision"] == landed[0] and after["state"] == "not_verified"


def test_a09_mixed_snapshots_never_confirm_a_replacement_that_no_snapshot_holds(gitlab: Env) -> None:
    """Snapshot 1: B approved, no supersedes. Snapshot 2 (read by LinkService in the same request): B is a DRAFT that
    declares supersedes A. No snapshot holds an APPROVED B superseding A — a confirmed replacement must not appear."""
    seed(gitlab, "AUD-G9-OLD", BASE, status="deprecated")
    seed(gitlab, "AUD-G9-NEW", BASE)  # approved, no supersedes yet
    container = gitlab.client.app.state.container
    original = container.links.links
    state = gitlab.state
    new_text = doc("AUD-G9-NEW", BASE, status="draft", extra="relations:\n  supersedes: [AUD-G9-OLD]\n")

    async def interleaved(user: Any, document_id: str) -> Any:
        with state._lock:
            state.commit_on("main", "direct", {"docs/AUD-G9-NEW.md": new_text})
        return await original(user, document_id)

    container.links.links = interleaved  # type: ignore[method-assign]
    h = hist(gitlab.client, "AUD-G9-OLD")
    container.links.links = original  # type: ignore[method-assign]
    by = {e["document"]["id"]: e for e in h["events"] if e["kind"] == "superseded_by"}
    print("A09_SUP", dump({k: {x: v[x] for x in ("supersedes_confirmed", "evidence_eligible")} | {"status": v["document"]["status"]} for k, v in by.items()}), h["summary"], h["notes"])
    assert not (by.get("AUD-G9-NEW", {}).get("supersedes_confirmed")), "a replacement confirmed from mixed snapshots"
    assert h["summary"]["superseded_by"] == 0


def test_a09_parallel_reads_refresh_and_commits_keep_the_invariant(gitlab: Env) -> None:
    """Phase 1: 16 concurrent reads race the status refresh that records the merge. Phase 2: 16 concurrent reads race
    three direct commits. Invariant: a «verified» answer names only the MR's own revision; nothing crashes."""
    seed(gitlab, "AUD-G9-P", BASE)
    text = doc("AUD-G9-P", BASE + "\nПравка через MR (параллельно).\n")
    d = propose(gitlab, "AUD-G9-P", text)
    submit(gitlab, d["id"])
    iid = mr_of(gitlab, d["id"])["iid"]
    merge_mr(gitlab, iid)
    client, state = gitlab.client, gitlab.state
    results: list[tuple[int, dict[str, Any]]] = []
    statuses: list[int] = []

    async def run(phase: int) -> None:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost", headers=CLIENT_HEADERS) as ac:

            async def read() -> None:
                r = await ac.get("/api/documents/AUD-G9-P/decisions")
                statuses.append(r.status_code)
                if r.status_code == 200:
                    results.append((phase, r.json()))

            async def commits() -> None:
                for i in range(3):
                    await asyncio.sleep(0.005 * (i + 1))
                    with state._lock:
                        state.commit_on("main", f"direct {i}", {"docs/AUD-G9-P.md": text + f"\nПрямая правка {i}.\n"})

            async def do_refresh() -> None:
                r = await ac.post(f"/api/drafts/{d['id']}/refresh-status")
                statuses.append(r.status_code)

            side = do_refresh() if phase == 1 else commits()
            await asyncio.gather(*(read() for _ in range(8)), side, *(read() for _ in range(8)))

    client.portal.call(run, 1)
    det = gitlab.detail(d["id"])
    client.portal.call(run, 2)
    verified = [(p, r) for p, r in results if r["current_revision"]["state"] == "verified_merge_request"]
    print("A09_PAR", len(results), "verified", len(verified), "by phase", [p for p, _ in verified],
          "merged_revision", (det.get("merged_revision") or "")[:8], "statuses", sorted(set(statuses)))
    assert set(statuses) <= {200}
    assert det["merged_revision"] in mr_commit_shas(gitlab, iid)
    for _, r in verified:
        assert r["current_revision"]["revision"] in mr_commit_shas(gitlab, iid), r["current_revision"]
        assert r["current_revision"]["revision"] == det["merged_revision"]
    final = hist(client, "AUD-G9-P")["current_revision"]
    assert final["state"] == "not_verified"


# --- A-CROSS-04: G4 structured table edit merged through the MR --------------------------------------------------


@pytest.fixture
def gitlab_tables(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, gitlab_mock: GitLabMock
) -> Iterator[Env]:
    patch_gitlab_transport(monkeypatch, gitlab_mock)
    client = client_factory(**GITLAB_SETTINGS, structured_tables_enabled=True)
    yield Env(client, gitlab_mock)
    assert gitlab_mock.state.protected_write_attempts == 0


def test_cross04_structured_table_merge_is_attributed_and_a_direct_table_edit_is_not(gitlab_tables: Env) -> None:
    env = gitlab_tables
    assert env.client.get("/api/session").json()["features"].get("structured_tables") is True
    seed(env, "AUD-X4-T", BASE + "\n" + TABLE % "Ежедневно")
    text = doc("AUD-X4-T", BASE + "\n" + TABLE % "Еженедельно")
    d, iid, det = _merged(env, "AUD-X4-T", text)
    assert det["status"] == "merged" and det["merged_revision"], det.get("validation")
    page = env.doc("AUD-X4-T")
    assert "Еженедельно" in page["raw"]
    cur = hist(env.client, "AUD-X4-T")["current_revision"]
    assert cur["state"] == "verified_merge_request" and cur["proposal_id"] == d["id"]
    assert cur["revision"] in mr_commit_shas(env, iid)
    # a direct commit that only edits one table cell: a new revision, no MR
    put_file(env, "docs/AUD-X4-T.md", doc("AUD-X4-T", BASE + "\n" + TABLE % "Ежемесячно"))
    cur = hist(env.client, "AUD-X4-T")["current_revision"]
    assert cur["state"] == "not_verified" and cur["merge_request_url"] is None


# --- A-CROSS-05: G1 freshness confirmation merged through the MR --------------------------------------------------


def test_cross05_freshness_confirmation_mr_is_attributed_and_creates_no_old_event(gitlab: Env) -> None:
    seed(gitlab, "AUD-X5-F", BASE + "\nСм. [[SEM-ARCH-001]].\n", reviewed_at="2025-01-10",
         extra="relations:\n  supersedes: [SEM-ARCH-001]\n")
    first_text = doc("AUD-X5-F", BASE + "\nСм. [[SEM-ARCH-001]].\nПравка содержания.\n", reviewed_at="2025-01-10",
                     extra="relations:\n  supersedes: [SEM-ARCH-001]\n")
    d1, iid1, det1 = _merged(gitlab, "AUD-X5-F", first_text)
    before = hist(gitlab.client, "AUD-X5-F")
    assert before["current_revision"]["proposal_id"] == d1["id"]
    fr = gitlab.client.get("/api/documents/AUD-X5-F/freshness")
    assert fr.status_code == 200, fr.text
    f = fr.json()
    r = gitlab.client.post(
        "/api/documents/AUD-X5-F/freshness/confirm",
        json={"base_revision": f["revision"], "policy_version": f["policy"]["version"],
              "reason": "Подтверждение актуальности аудитором", "reviewed_at": "2026-11-20"},
    )
    assert r.status_code == 201, r.text
    conf = r.json()
    submit(gitlab, conf["id"])
    iid2 = mr_of(gitlab, conf["id"])["iid"]
    merge_mr(gitlab, iid2)
    det2 = refresh(gitlab, conf["id"])
    assert det2["status"] == "merged" and det2["merged_revision"]
    after = hist(gitlab.client, "AUD-X5-F")
    cur = after["current_revision"]
    assert cur["state"] == "verified_merge_request" and cur["proposal_id"] == conf["id"], cur
    assert cur["revision"] in mr_commit_shas(gitlab, iid2) and cur["revision"] not in mr_commit_shas(gitlab, iid1)
    assert f"merge_requests/{iid1}" not in dump(after)
    strip = lambda h: [(e["kind"], e["document"]["id"], e["supersedes_confirmed"], e["evidence_eligible"]) for e in h["events"]]  # noqa: E731
    assert strip(after) == strip(before) and after["summary"] == before["summary"] and after["notes"] == before["notes"]
