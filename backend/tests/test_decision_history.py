"""M12-G5 «История решений» (docs/DECISION_HISTORY.md): which decisions (ADR) a document is tied to, what it replaces
and what replaced it, and which merge request approved its current revision — only from evidence:
- an MR only through the strict R-7 match (`ProposalService.merged_approvals`): exactly one merged draft recorded
  exactly this revision and its text is exactly the draft's text, and the reader may read that draft;
- a replacement only from an explicit typed `relations: supersedes`, never from `related_ids`, a WikiLink or a title;
- a decision only from an explicit link between visible documents of type `decision`;
- the person who approved a merge is not known to SKH and is never guessed.
Synthetic fixtures (fixtures/m12_governance) and the GitLab TEST DOUBLE."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.models import UserContext
from tests.support.gitlab_env import BASE_URL, Env

from .conftest import PROJECT_ROOT

M12_DOCS = PROJECT_ROOT / "fixtures" / "m12_governance" / "docs"
MR_URL = "https://gitlab.mock.example/semantic/knowledge/-/merge_requests/7"
NOT_VERIFIED = "Для этой ревизии не удалось подтвердить связь с MR."


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    knowledge = tmp_path / "m12" / "knowledge"
    knowledge.mkdir(parents=True)
    for path in sorted(M12_DOCS.glob("*.md")):
        shutil.copyfile(path, knowledge / path.name)
    return knowledge


@pytest.fixture
def dc(kb: Path, client_factory: Callable[..., TestClient]) -> TestClient:
    return client_factory(local_knowledge_dir=kb)


def history(client: TestClient, doc_id: str) -> dict[str, Any]:
    response = client.get(f"/api/documents/{doc_id}/decisions")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def events(data: dict[str, Any], kind: str) -> dict[str, dict[str, Any]]:
    return {e["document"]["id"]: e for e in data["events"] if e["kind"] == kind}


def edit(kb: Path, doc_id: str, old: str, new: str) -> None:
    path = kb / f"{doc_id}.md"
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


# --- decisions and replacements: explicit links only -------------------------------------------------------------


def test_g5_an_adr_is_declared_from_its_markdown_without_an_mr_or_an_author(dc: TestClient) -> None:
    data = history(dc, "SEM-DEC-005")
    assert (data["mode"], data["algorithm"]) == ("read_only", "decision_history/1")
    assert (data["document_type"], data["document_status"]) == ("decision", "approved")
    current = data["current_revision"]
    assert current["revision"] == dc.get("/api/documents/SEM-DEC-005").json()["revision"]
    assert current["state"] == "not_verified" and current["note"] == NOT_VERIFIED
    assert current["merge_request_url"] is None and current["proposed_by"] is None
    assert current["approved_by"] is None  # GitLab's merger is not known to SKH: never guessed
    assert current["revision_date"] is None  # a local workspace has no source revision date
    assert data["events"][0]["kind"] == "document_declared"
    assert data["events"][0]["document"]["id"] == "SEM-DEC-005"
    assert data["events"][0]["direction"] == "self"


def test_g5_related_ids_and_a_wikilink_never_prove_a_replacement(dc: TestClient) -> None:
    """The pack example: SEM-DEC-005 calls itself the successor of SEM-DEC-007 in prose and both list each other in
    related_ids — a related decision, not a replacement."""
    data = history(dc, "SEM-DEC-005")
    assert events(data, "supersedes") == {} and events(data, "superseded_by") == {}
    related = events(data, "related_decision")
    assert set(related) == {"SEM-DEC-007"}
    dec7 = related["SEM-DEC-007"]
    assert dec7["supersedes_confirmed"] is False
    assert dec7["document"]["status"] == "deprecated"
    outgoing = [link for link in dec7["links"] if link["direction"] == "outgoing"]
    incoming = [link for link in dec7["links"] if link["direction"] == "incoming"]
    assert [(o["relation"], set(o["via"])) for o in outgoing] == [("references", {"related_ids", "inline"})]
    assert (
        outgoing[0]["lines"] and outgoing[0]["excerpts"] == []
    )  # the excerpt is of the OTHER document's text only
    assert [(i["relation"], set(i["via"])) for i in incoming] == [("references", {"related_ids", "inline"})]
    assert "[[SEM-DEC-005]]" in incoming[0]["excerpts"][0]
    assert any("не доказывает" in note and "supersedes" in note for note in data["notes"])
    deprecated = history(dc, "SEM-DEC-007")
    assert events(deprecated, "superseded_by") == {}
    assert any("замена не объявлена" in note for note in deprecated["notes"])


def test_g5_a_typed_supersedes_is_a_confirmed_replacement_both_ways(kb: Path, dc: TestClient) -> None:
    edit(
        kb,
        "SEM-DEC-005",
        "related_ids: [SEM-ARCH-001, SEM-INT-002, SEM-DEC-007]\n",
        "related_ids: [SEM-ARCH-001, SEM-INT-002, SEM-DEC-007]\nrelations:\n  supersedes: [SEM-DEC-007]\n",
    )
    newer = history(dc, "SEM-DEC-005")
    replaces = events(newer, "supersedes")
    assert set(replaces) == {"SEM-DEC-007"} and replaces["SEM-DEC-007"]["supersedes_confirmed"] is True
    typed = [link for link in replaces["SEM-DEC-007"]["links"] if link["relation"] == "supersedes"]
    assert typed == [
        {"direction": "outgoing", "relation": "supersedes", "via": ["typed"], "lines": [], "excerpts": []}
    ]
    assert events(newer, "related_decision") == {}  # the same pair is not listed twice
    older = history(dc, "SEM-DEC-007")
    replaced_by = events(older, "superseded_by")
    assert set(replaced_by) == {"SEM-DEC-005"} and replaced_by["SEM-DEC-005"]["supersedes_confirmed"] is True
    assert not any("замена не объявлена" in note for note in older["notes"])


def test_g5_a_document_lists_the_decisions_linked_to_it_and_nothing_by_similar_title(
    kb: Path, dc: TestClient
) -> None:
    (kb / "SEM-DEC-099.md").write_text(
        (kb / "SEM-DEC-005.md")
        .read_text(encoding="utf-8")
        .replace("id: SEM-DEC-005", "id: SEM-DEC-099")
        .replace("related_ids: [SEM-ARCH-001, SEM-INT-002, SEM-DEC-007]", "related_ids: []")
        .replace("Документы [[SEM-ARCH-001]] и [[SEM-INT-002]]", "Документы архитектуры и интеграции")
        .replace("[[SEM-DEC-007]]", "SEM-DEC-007"),
        encoding="utf-8",
    )
    data = history(dc, "SEM-INT-002")
    assert events(data, "document_declared") == {}  # an integration is not a decision
    related = events(data, "related_decision")
    assert set(related) == {"SEM-DEC-005"}  # the same title without a link adds nothing
    link = related["SEM-DEC-005"]["links"]
    assert [(x["direction"], x["relation"]) for x in link] == [("incoming", "references")]
    assert set(link[0]["via"]) == {"inline", "related_ids"} and link[0]["lines"]
    assert "[[SEM-INT-002]]" in link[0]["excerpts"][0]
    assert data["summary"] == {"decisions": 1, "supersedes": 0, "superseded_by": 0}


def test_g5_a_document_without_decisions_says_so(dc: TestClient) -> None:
    data = history(dc, "SEM-GUIDE-008")
    assert data["events"] == [] and data["summary"] == {"decisions": 0, "supersedes": 0, "superseded_by": 0}


# --- the merge request of the current revision: the strict R-7 match ---------------------------------------------


class _Merged:
    """Make a draft MERGED in the proposals store exactly as the GitLab path records it."""

    def __init__(self, client: TestClient, kb: Path) -> None:
        self.client, self.kb = client, kb
        self.store = client.app.state.container.proposals._store  # type: ignore[attr-defined]

    def draft(self, doc_id: str, marker: str) -> dict[str, Any]:
        doc = self.client.get(f"/api/documents/{doc_id}").json()
        response = self.client.post(
            "/api/drafts",
            json={
                "document_id": doc_id,
                "base_revision": doc["revision"],
                "proposed_content": doc["raw"].rstrip("\n") + f"\n\n{marker}\n",
                "reason": "Синтетическая правка для истории решений",
            },
        )
        assert response.status_code == 201, response.text
        data: dict[str, Any] = response.json()
        return data

    def land(self, doc_id: str, text: str) -> str:
        (self.kb / f"{doc_id}.md").write_text(text, encoding="utf-8")
        return str(self.client.get(f"/api/documents/{doc_id}").json()["revision"])

    def merged(self, draft_id: str, revision: str, url: str = MR_URL) -> None:
        assert self.store.transition(
            draft_id,
            {"draft"},
            "merged",
            external_url=url,
            merged_revision=revision,
            merged_revision_proof="merge_commit",  # as recorded with GitLab's proof (DEF-M12-001)
            synced_at=datetime(2026, 12, 4, 10, 0, tzinfo=UTC).isoformat(),
        )


def test_g5_the_exact_merge_request_of_the_current_revision_with_its_proposer(
    kb: Path, dc: TestClient
) -> None:
    m = _Merged(dc, kb)
    draft = m.draft("SEM-INT-002", "Уточнение из предложения изменения.")
    m.merged(draft["id"], m.land("SEM-INT-002", draft["proposed_content"]))
    current = history(dc, "SEM-INT-002")["current_revision"]
    assert current["state"] == "verified_merge_request"
    assert current["merge_request_url"] == MR_URL and current["proposal_id"] == draft["id"]
    assert current["proposed_by"] == draft["author"] and current["approved_by"] is None
    assert current["merge_synced_at"].startswith("2026-12-04T10:00")
    # the ADR that links to it carries the MR of ITS revision only — here none
    assert events(history(dc, "SEM-INT-002"), "related_decision")["SEM-DEC-005"]["merge_request_url"] is None


def test_g5_a_change_after_the_merge_is_not_attributed_to_the_old_mr(kb: Path, dc: TestClient) -> None:
    m = _Merged(dc, kb)
    draft = m.draft("SEM-INT-002", "Уточнение из предложения изменения.")
    m.merged(draft["id"], m.land("SEM-INT-002", draft["proposed_content"]))
    assert history(dc, "SEM-INT-002")["current_revision"]["state"] == "verified_merge_request"
    # another author changes one word directly: a similar text, a new revision no draft approved
    m.land("SEM-INT-002", draft["proposed_content"].replace("Уточнение", "Уточнения"))
    current = history(dc, "SEM-INT-002")["current_revision"]
    assert current["state"] == "not_verified" and current["merge_request_url"] is None
    assert current["proposed_by"] is None and current["note"] == NOT_VERIFIED


def test_g5_two_merge_request_candidates_are_unknown(kb: Path, dc: TestClient) -> None:
    m = _Merged(dc, kb)
    first = m.draft("SEM-INT-002", "Первое уточнение.")
    revision = m.land("SEM-INT-002", first["proposed_content"])
    m.merged(first["id"], revision)
    other = m.draft("SEM-INT-002", "Второе уточнение.")
    m.merged(other["id"], revision, url=MR_URL.replace("/7", "/8"))
    current = history(dc, "SEM-INT-002")["current_revision"]
    assert current["state"] == "not_verified" and current["merge_request_url"] is None


def test_g5_a_closed_merge_request_is_no_claim(kb: Path, dc: TestClient) -> None:
    m = _Merged(dc, kb)
    draft = m.draft("SEM-INT-002", "Предложение, MR которого закрыт без merge.")
    m.land("SEM-INT-002", draft["proposed_content"])
    assert m.store.transition(draft["id"], {"draft"}, "rejected", external_url=MR_URL)
    data = history(dc, "SEM-INT-002")
    assert data["current_revision"]["state"] == "not_verified"
    assert MR_URL not in json.dumps(data)


def test_g5_a_renamed_file_keeps_its_history_by_id(kb: Path, dc: TestClient) -> None:
    m = _Merged(dc, kb)
    draft = m.draft("SEM-INT-002", "Уточнение до переноса файла.")
    m.merged(draft["id"], m.land("SEM-INT-002", draft["proposed_content"]))
    (kb / "integrations").mkdir()
    (kb / "SEM-INT-002.md").rename(kb / "integrations" / "integration-a-b.md")
    data = history(dc, "SEM-INT-002")
    assert data["current_revision"]["state"] == "verified_merge_request"
    assert set(events(data, "related_decision")) == {"SEM-DEC-005"}


# --- access, staleness, the flag ----------------------------------------------------------------------------------


def _hide(client: TestClient, hidden: set[str]) -> None:
    repository = client.app.state.container.repository  # type: ignore[attr-defined]
    original = repository.snapshot

    async def scoped(user: UserContext) -> KnowledgeSnapshot:
        snapshot: KnowledgeSnapshot = await original(user)
        docs = {k: v for k, v in snapshot.documents.items() if k not in {h.lower() for h in hidden}}
        return KnowledgeSnapshot(version=f"{snapshot.version}-scoped", documents=docs)

    repository.snapshot = scoped


def test_g5_a_hidden_adr_leaves_no_title_id_or_count(dc: TestClient) -> None:
    title = dc.get("/api/documents/SEM-DEC-005").json()["title"]
    _hide(dc, {"SEM-DEC-005"})
    for doc_id in ("SEM-INT-002", "SEM-ARCH-001", "SEM-DEC-007"):
        data = history(dc, doc_id)
        dump = json.dumps(data, ensure_ascii=False)
        assert "SEM-DEC-005" not in dump and title not in dump, doc_id
        assert data["summary"]["decisions"] == len(events(data, "related_decision"))
    missing = dc.get("/api/documents/SEM-NOPE-404/decisions")
    hidden = dc.get("/api/documents/SEM-DEC-005/decisions")
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json()["code"] == missing.json()["code"] == "document_not_found"


def test_g5_a_stale_source_is_said_not_shown_as_current(
    dc: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    knowledge = dc.app.state.container.knowledge  # type: ignore[attr-defined]
    monkeypatch.setattr(knowledge, "stale_ids", lambda snapshot: frozenset({"sem-dec-005"}))
    data = history(dc, "SEM-DEC-005")
    assert data["source_stale"] is True
    assert any("не обновлялся" in w or "устарел" in w for w in data["warnings"])
    assert history(dc, "SEM-INT-002")["source_stale"] is False


def test_g5_read_only_and_deterministic(kb: Path, dc: TestClient) -> None:
    before = {p.name: p.read_bytes() for p in kb.glob("*.md")}
    drafts = dc.get("/api/drafts").json()
    first, second = history(dc, "SEM-DEC-005"), history(dc, "SEM-DEC-005")
    assert first == second
    assert {p.name: p.read_bytes() for p in kb.glob("*.md")} == before
    assert dc.get("/api/drafts").json() == drafts


def test_g5_switched_off_is_503_and_absent_from_the_session(
    kb: Path, client_factory: Callable[..., TestClient]
) -> None:
    off = client_factory(local_knowledge_dir=kb, decision_history_enabled=False)
    response = off.get("/api/documents/SEM-DEC-005/decisions")
    assert response.status_code == 503 and response.json()["code"] == "feature_disabled"
    assert off.get("/api/session").json()["features"]["decision_history"] is False


# --- independent review (docs: reports/m12/g5-decisions/REPORT.md) ----------------------------------------------------


def _draft_adr(kb: Path, doc_id: str, status: str, front: str) -> None:
    """A copy of SEM-DEC-005 under another id and status, declaring `front` instead of its related_ids."""
    (kb / f"{doc_id}.md").write_text(
        (kb / "SEM-DEC-005.md")
        .read_text(encoding="utf-8")
        .replace("id: SEM-DEC-005", f"id: {doc_id}")
        .replace("status: approved", f"status: {status}")
        .replace("related_ids: [SEM-ARCH-001, SEM-INT-002, SEM-DEC-007]", front),
        encoding="utf-8",
    )


@pytest.mark.parametrize("status", ["draft", "in_review"])
def test_review_i1_a_declaration_in_an_unapproved_document_is_no_evidence(
    kb: Path, dc: TestClient, status: str
) -> None:
    _draft_adr(
        kb, "SEM-DEC-098", status, "related_ids: [SEM-INT-002]\nrelations:\n  supersedes: [SEM-DEC-007]"
    )
    old = history(dc, "SEM-DEC-007")
    replaced = events(old, "superseded_by")["SEM-DEC-098"]
    # shown, but marked: an unapproved declaration is not a confirmed replacement
    assert replaced["supersedes_confirmed"] is False and replaced["evidence_eligible"] is False
    assert "не утвержд" in replaced["why"]
    assert old["summary"]["superseded_by"] == 0
    assert any("замена не объявлена" in n for n in old["notes"])  # the draft does not silence the note
    integration = history(dc, "SEM-INT-002")
    related = events(integration, "related_decision")
    assert related["SEM-DEC-098"]["evidence_eligible"] is False
    assert related["SEM-DEC-005"]["evidence_eligible"] is True
    assert integration["summary"]["decisions"] == 1  # only the approved ADR is counted


def test_review_i1_the_document_itself_unapproved_declares_no_confirmed_replacement(
    kb: Path, dc: TestClient
) -> None:
    _draft_adr(kb, "SEM-DEC-099", "draft", "relations:\n  supersedes: [SEM-DEC-007]")
    own = history(dc, "SEM-DEC-099")
    replaces = events(own, "supersedes")["SEM-DEC-007"]
    assert replaces["supersedes_confirmed"] is False and replaces["evidence_eligible"] is False
    assert own["summary"]["supersedes"] == 0
    approved = history(dc, "SEM-DEC-005")
    assert all(e["evidence_eligible"] for e in approved["events"])


def test_review_m1_a_stale_linked_document_is_marked_and_its_mr_not_called_current(
    kb: Path, dc: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = _Merged(dc, kb)
    d = m.draft("SEM-DEC-005", "Правка ADR.")
    m.merged(d["id"], m.land("SEM-DEC-005", d["proposed_content"]))
    fresh = events(history(dc, "SEM-INT-002"), "related_decision")["SEM-DEC-005"]
    assert fresh["document"]["stale"] is False and fresh["merge_request_url"] == MR_URL
    knowledge = dc.app.state.container.knowledge  # type: ignore[attr-defined]
    monkeypatch.setattr(knowledge, "stale_ids", lambda snapshot: frozenset({"sem-dec-005"}))
    data = history(dc, "SEM-INT-002")
    stale = events(data, "related_decision")["SEM-DEC-005"]
    assert stale["document"]["stale"] is True and stale["merge_request_url"] is None
    assert any("SEM-DEC-005" in w for w in data["warnings"])


def test_review_m4_a_similar_text_at_the_recorded_revision_is_no_merge_request(
    kb: Path, dc: TestClient
) -> None:
    m = _Merged(dc, kb)
    d = m.draft("SEM-INT-002", "Уточнение из предложения.")
    # the draft recorded exactly the current revision, but the text there is only similar to the draft's
    revision = m.land("SEM-INT-002", d["proposed_content"].replace("Уточнение", "Уточнения"))
    m.merged(d["id"], revision)
    current = history(dc, "SEM-INT-002")["current_revision"]
    assert current["state"] == "not_verified" and current["merge_request_url"] is None


def test_review_m4_one_merge_request_with_two_files_is_checked_per_file(kb: Path, dc: TestClient) -> None:
    m = _Merged(dc, kb)
    a = m.draft("SEM-INT-002", "Правка A.")
    b = m.draft("SEM-ARCH-001", "Правка B.")
    m.merged(a["id"], m.land("SEM-INT-002", a["proposed_content"]))
    m.merged(b["id"], m.land("SEM-ARCH-001", b["proposed_content"] + "\nдругой автор\n"))  # same MR URL
    assert history(dc, "SEM-INT-002")["current_revision"]["state"] == "verified_merge_request"
    assert history(dc, "SEM-ARCH-001")["current_revision"]["state"] == "not_verified"


def test_review_m4_the_merge_request_is_the_one_that_recorded_this_revision(kb: Path, dc: TestClient) -> None:
    # two merged changes of one document; the file returns to the first one's text — whose recorded revision it is
    # again (a local revision is the content hash). The MR is the first one, never «the latest merged» one.
    m = _Merged(dc, kb)
    first = m.draft("SEM-INT-002", "Правка A.")
    first_revision = m.land("SEM-INT-002", first["proposed_content"])
    m.merged(first["id"], first_revision, url=MR_URL.replace("/7", "/71"))
    second = m.draft("SEM-INT-002", "Правка B.")
    m.merged(second["id"], m.land("SEM-INT-002", second["proposed_content"]), url=MR_URL.replace("/7", "/72"))
    assert m.land("SEM-INT-002", first["proposed_content"]) == first_revision
    current = history(dc, "SEM-INT-002")["current_revision"]
    assert current["state"] == "verified_merge_request"
    assert current["merge_request_url"].endswith("/merge_requests/71")


def test_review_m4_a_hidden_successor_and_a_hidden_adrs_mr_leave_no_trace(kb: Path, dc: TestClient) -> None:
    m = _Merged(dc, kb)
    d = m.draft("SEM-DEC-005", "Правка ADR.")
    m.merged(d["id"], m.land("SEM-DEC-005", d["proposed_content"]), url=MR_URL.replace("/7", "/77"))
    edit(
        kb,
        "SEM-DEC-005",
        "related_ids: [SEM-ARCH-001, SEM-INT-002, SEM-DEC-007]\n",
        "related_ids: [SEM-ARCH-001, SEM-INT-002, SEM-DEC-007]\nrelations:\n  supersedes: [SEM-DEC-007]\n",
    )
    assert set(events(history(dc, "SEM-DEC-007"), "superseded_by")) == {"SEM-DEC-005"}
    _hide(dc, {"SEM-DEC-005"})
    for doc_id in ("SEM-DEC-007", "SEM-INT-002"):
        dump = json.dumps(history(dc, doc_id), ensure_ascii=False)
        assert "SEM-DEC-005" not in dump and "/merge_requests/77" not in dump, doc_id
    assert history(dc, "SEM-DEC-007")["summary"]["superseded_by"] == 0


def test_review_n2_links_both_ways_are_said_both(kb: Path, dc: TestClient) -> None:
    # SEM-DEC-005 lists SEM-INT-002 in related_ids; SEM-INT-002 now links back with a WikiLink
    edit(
        kb,
        "SEM-INT-002",
        "См. [[SEM-DATA-003|описание набора данных]].",
        "См. [[SEM-DATA-003]] и [[SEM-DEC-005]].",
    )
    event = events(history(dc, "SEM-INT-002"), "related_decision")["SEM-DEC-005"]
    assert event["direction"] == "both"
    assert {link["direction"] for link in event["links"]} == {"incoming", "outgoing"}


# --- the GitLab test double: merged, then changed directly, then a closed MR --------------------------------------


def test_g5_on_the_gitlab_double_the_merged_mr_is_linked_and_a_direct_commit_is_not(gitlab: Env) -> None:
    client = gitlab.client
    draft = gitlab.new_proposal("SEM-ARCH-001", "Абзац, слитый через MR.")
    gitlab.ready(draft["id"])
    assert gitlab.submit(draft["id"]).status_code == 200
    mock = TestClient(gitlab.mock, base_url=BASE_URL)
    assert mock.post("/__mock__/merge-requests/1/merge").status_code == 200
    detail = client.post(f"/api/drafts/{draft['id']}/refresh-status").json()
    assert detail["status"] == "merged"
    current = history(client, "SEM-ARCH-001")["current_revision"]
    assert current["state"] == "verified_merge_request"
    assert current["merge_request_url"] == detail["merge_request"]["url"]
    assert current["revision"] == detail["merged_revision"]
    assert current["revision_date"] is not None  # the commit date GitLab reports
    # another author commits directly on the knowledge branch: the new revision is not the MR's
    assert mock.post("/__mock__/commit", json={"path": gitlab.doc("SEM-ARCH-001")["path"]}).status_code == 200
    current = history(client, "SEM-ARCH-001")["current_revision"]
    assert current["state"] == "not_verified" and current["merge_request_url"] is None
    # a second proposal whose MR is closed without a merge: no claim at all
    closed = gitlab.new_proposal("SEM-ARCH-001", "Абзац, MR которого закрыли.")
    gitlab.ready(closed["id"])
    assert gitlab.submit(closed["id"]).status_code == 200
    assert mock.post("/__mock__/merge-requests/2/close").status_code == 200
    client.post(f"/api/drafts/{closed['id']}/refresh-status")
    data = history(client, "SEM-ARCH-001")
    assert data["current_revision"]["state"] == "not_verified"
    assert "/merge_requests/2" not in json.dumps(data)
