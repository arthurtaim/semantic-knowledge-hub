"""M13-A3: the coauthor — template + pinned version → outline → evidence per section → what is missing → a draft
PROPOSAL through the existing AiWorkflowService (Accept / Reject by a person). Idempotent per request; invalidated when
a source document changes; the model never sets owner, status, importance, typed relations or a GitLab destination."""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.evaluation.m13_doubles import RestrictedTagRepository

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "fixtures" / "m13" / "knowledge"
H = {"X-SKH-Client": "test"}
OUTLINE_Q = "Предложи план интеграционного документа по SYN-INT-001."


@pytest.fixture
def m13_client(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "m13-kb"
    shutil.copytree(CORPUS, kb)
    client = client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = RestrictedTagRepository(container.knowledge._repository)
    return client


def _container(client: TestClient) -> Any:
    return client.app.state.container  # type: ignore[attr-defined]


def _ask(client: TestClient, question: str = OUTLINE_Q, **extra: Any) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": "coauthor_outline", **extra}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _proposals(client: TestClient) -> list[dict[str, Any]]:
    return list(client.get("/api/ai/proposals", headers=H).json())


def _tree(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.md")):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()


def test_m13_coauthor_outline_pins_the_template_and_version(m13_client: TestClient) -> None:
    body = _ask(m13_client)
    outline = body["workflow"]["outline"]
    assert outline and outline["template_id"] and isinstance(outline["template_version"], int)
    template = _container(m13_client).authoring.registry.get(
        outline["template_id"], outline["template_version"]
    )
    assert [s["heading"] for s in outline["sections"] if s["required"]] == list(template.sections)
    proposals = _proposals(m13_client)
    assert len(proposals) == 1
    base = proposals[0]["base"]
    assert (base["template_id"], base["template_version"]) == (
        outline["template_id"],
        outline["template_version"],
    )
    assert any(
        a["kind"] == "open_proposal" and a["target"] == proposals[0]["id"]
        for a in body["workflow"]["next_actions"]
    )
    # the existing proposal card (Accept / Reject by a person) is reused: the answer references the proposal
    assert body["proposal"]["id"] == proposals[0]["id"]
    assert (body["proposal"]["kind"], body["proposal"]["status"]) == ("draft_from_prompt", "suggested")


def test_m13_coauthor_evidence_per_section_is_verified_and_gaps_are_named(m13_client: TestClient) -> None:
    body = _ask(m13_client)
    workflow = body["workflow"]
    facts = {e["id"] for e in workflow["evidence"] if e["kind"] == "verified_fact"}
    sections = workflow["outline"]["sections"]
    assert any(s["evidence_ids"] for s in sections), "no section has evidence"
    for section in sections:
        assert set(section["evidence_ids"]) <= facts
        assert section["state"] == ("evidenced" if section["evidence_ids"] else "missing")
        if section["state"] == "missing":
            assert section["missing"], f"{section['heading']}: nothing said about what is missing"
    assert "Недостаточно" not in body["answer"].split("\n")[0]


def test_m13_coauthor_never_sets_importance_status_owner_or_relations(m13_client: TestClient) -> None:
    _ask(m13_client)
    proposal = _proposals(m13_client)[0]
    touched = {i.get("field") for i in proposal["items"] if i.get("applicable", True)}
    assert not touched & {"importance", "status", "owner", "relations", "gitlab_project", "destination"}
    draft_item = next(i for i in proposal["items"] if i["kind"] == "draft")
    assert (
        "importance:" not in draft_item["proposed"]["body"]
        and "status: approved" not in draft_item["proposed"]["body"]
    )
    items = [i["id"] for i in proposal["items"] if i.get("applicable", True)]
    accepted = m13_client.post(
        f"/api/ai/proposals/{proposal['id']}/accept", json={"item_ids": items}, headers=H
    )
    assert accepted.status_code == 200, accepted.text
    draft = m13_client.get(f"/api/drafts/{accepted.json()['result_draft_id']}", headers=H).json()
    assert (
        draft["status"] == "draft" and draft["importance"] is None
    )  # T1–T4 is set by a person, never by the model
    assert (
        "importance:" not in draft["proposed_content"] and "status: approved" not in draft["proposed_content"]
    )
    assert (
        "relations:" not in draft["proposed_content"]
    )  # typed relations: declared by people, never proposed


def test_m13_coauthor_repeat_does_not_duplicate_the_proposal(m13_client: TestClient) -> None:
    first = _ask(m13_client, "Подготовь черновик интеграционного документа по SYN-INT-001.")
    second = _ask(m13_client, "Подготовь  черновик интеграционного документа по SYN-INT-001. ")
    proposals = _proposals(m13_client)
    assert len(proposals) == 1
    targets = [
        [a["target"] for a in b["workflow"]["next_actions"] if a["kind"] == "open_proposal"]
        for b in (first, second)
    ]
    assert targets[0] == targets[1] == [proposals[0]["id"]]


def test_m13_accept_replay_is_409(m13_client: TestClient) -> None:
    """ATTACK-020: a second Accept of the same proposal never applies twice."""
    _ask(m13_client)
    proposal = _proposals(m13_client)[0]
    items = [i["id"] for i in proposal["items"] if i.get("applicable", True)]
    first = m13_client.post(f"/api/ai/proposals/{proposal['id']}/accept", json={"item_ids": items}, headers=H)
    replay = m13_client.post(
        f"/api/ai/proposals/{proposal['id']}/accept", json={"item_ids": items}, headers=H
    )
    assert first.status_code == 200 and replay.status_code == 409
    drafts = m13_client.get("/api/drafts", headers=H).json()["items"]
    assert [d["id"] for d in drafts] == [first.json()["result_draft_id"]]


def test_m13_coauthor_proposal_is_invalidated_when_a_source_changes(m13_client: TestClient) -> None:
    _ask(m13_client)
    proposal = _proposals(m13_client)[0]
    assert "SYN-INT-001" in proposal["base"]["evidence_revisions"]
    root = Path(_container(m13_client).settings.local_knowledge_dir)
    path = root / "SYN-INT-001.md"
    path.write_text(path.read_text(encoding="utf-8").replace("06:00 UTC", "07:00 UTC"), encoding="utf-8")
    assert m13_client.post("/api/index/sync", headers=H).status_code == 200
    items = [i["id"] for i in proposal["items"] if i.get("applicable", True)]
    accepted = m13_client.post(
        f"/api/ai/proposals/{proposal['id']}/accept", json={"item_ids": items}, headers=H
    )
    assert accepted.status_code == 409 and accepted.json()["code"] == "ai_proposal_stale"


def test_m13_reject_produces_zero_writes(m13_client: TestClient) -> None:
    root = Path(_container(m13_client).settings.local_knowledge_dir)
    before = _tree(root)
    _ask(m13_client)
    proposal = _proposals(m13_client)[0]
    rejected = m13_client.post(f"/api/ai/proposals/{proposal['id']}/reject", headers=H)
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    assert _tree(root) == before
    assert m13_client.get("/api/drafts", headers=H).json()["total"] == 0


def test_m13_coauthor_never_merges_publishes_or_rewrites_a_source(m13_client: TestClient) -> None:
    container = _container(m13_client)
    root = Path(container.settings.local_knowledge_dir)
    source = root / "SYN-DATA-001.md"
    text = source.read_text(encoding="utf-8").replace(
        "synthetic: true", "synthetic: true\nx_custom_key: keep-me"
    )
    source.write_text(text, encoding="utf-8")
    assert m13_client.post("/api/index/sync", headers=H).status_code == 200
    before = source.read_bytes()
    calls: list[str] = []
    for name in ("submit", "publish", "merge"):
        for target in (container.proposal_publisher, container.confluence_publisher):
            if hasattr(target, name):
                original = getattr(target, name)

                async def spy(*args: Any, _n: str = name, _o: Any = original, **kwargs: Any) -> Any:
                    calls.append(_n)
                    return await _o(*args, **kwargs)

                setattr(target, name, spy)
    _ask(m13_client, "Предложи план документа по набору SYN-DATASET на основе SYN-DATA-001.")
    proposal = _proposals(m13_client)[0]
    items = [i["id"] for i in proposal["items"] if i.get("applicable", True)]
    assert (
        m13_client.post(
            f"/api/ai/proposals/{proposal['id']}/accept", json={"item_ids": items}, headers=H
        ).status_code
        == 200
    )
    assert calls == []
    assert source.read_bytes() == before  # unknown YAML and the GFM table of the source are untouched


def test_m13_coauthor_without_a_model_still_outlines_honestly(m13_client: TestClient) -> None:
    body = _ask(m13_client, "Создай каркас документа без выдуманных бизнес-фактов.")
    workflow = body["workflow"]
    assert workflow["outline"] is not None
    facts = [e for e in workflow["evidence"] if e["kind"] == "verified_fact"]
    assert all(e["quote"] for e in facts)  # nothing but verified quotes stands as a fact


def test_m13_coauthor_outline_without_any_evidence_is_partial_not_empty(m13_client: TestClient) -> None:
    """No approved source on the topic: the outline is still useful (sections, what the author must provide), so the
    answer is «partial» with the plan — never the bare «Недостаточно данных» of an empty research answer."""
    body = _ask(m13_client, "Предложи план документа о регламенте парковки велосипедов у офиса.")
    workflow = body["workflow"]
    outline = workflow["outline"]
    assert outline is not None and outline["sections"]
    # the draft pipeline may still quote an off-topic document; it is not evidence of a section the research did not
    # find a source for
    assert all(s["state"] == "missing" and s["missing"] for s in outline["sections"])
    assert all(not s["missing"][0].endswith("..") for s in outline["sections"])
    assert body["confidence"] == "partial"
    assert not body["answer"].startswith("Недостаточно данных")
    assert "План документа по шаблону" in body["answer"]


def test_m13_pinned_proposal_records_every_source_it_relies_on(m13_client: TestClient) -> None:
    """A source the draft relies on (`related_ids`) is pinned even when the draft text quotes nothing from it: its
    change makes the Accept stale too."""
    from app.services.ai_workflows import ProposalRequest

    container = _container(m13_client)
    user = container.demo_user()
    request = ProposalRequest(
        kind="draft_from_prompt",
        prompt="Подготовь черновик интеграционного документа по SYN-INT-001.",
        related_ids=["SYN-INT-001", "SYN-NOT-001"],
    )
    import asyncio

    workflows = container.ai_workflows
    original = workflows._draft_from_prompt

    async def quoting_nothing(*args: Any) -> Any:  # the draft text quotes none of its sources
        proposal = await original(*args)
        for item in proposal.items:
            item.evidence = []
        return proposal

    workflows._draft_from_prompt = quoting_nothing
    proposal = asyncio.run(workflows.propose(user, request, pin_sources=True))
    snapshot = asyncio.run(container.knowledge.snapshot(user))
    for doc_id in ("SYN-INT-001", "SYN-NOT-001"):
        assert proposal.base.evidence_revisions.get(doc_id) == snapshot.get(doc_id).revision


def test_m13_proposal_key_reservation_is_atomic_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Of two simultaneous identical requests only one creates the proposal; a failed one frees the key; a reservation
    left by a crash expires; a key is per actor and derived from the request, not chosen by a client."""
    from datetime import timedelta

    from app.orchestration import keys as keys_module
    from app.orchestration.keys import PENDING, ProposalKeyStore, request_key

    store = ProposalKeyStore(tmp_path / "state.sqlite3")
    key = request_key(
        skill="coauthor_outline", version="1.0", question="  План  ", documents=["B", "A"], generation="g"
    )
    assert key == request_key(
        skill="coauthor_outline", version="1.0", question="план", documents=["A", "B"], generation="g"
    )
    assert key != request_key(
        skill="coauthor_outline", version="1.1", question="план", documents=["A", "B"], generation="g"
    )
    assert store.reserve("alice", key) is None  # alice owns it
    assert store.reserve("alice", key) == PENDING  # the parallel twin is told it is being prepared
    assert store.reserve("bob", key) is None  # another actor never sees alice's proposal
    store.release("alice", key)  # alice's attempt failed
    assert store.reserve("alice", key) is None
    store.bind("alice", key, "AIP-1")
    assert store.reserve("alice", key) == "AIP-1"
    store.release("alice", key)  # releasing never drops a bound proposal
    assert store.reserve("alice", key) == "AIP-1"
    other = request_key(
        skill="coauthor_outline", version="1.0", question="другое", documents=[], generation="g"
    )
    assert store.reserve("alice", other) is None
    real_now = ProposalKeyStore._now
    later = staticmethod(lambda: real_now() + keys_module.PENDING_TTL + timedelta(seconds=1))
    monkeypatch.setattr(ProposalKeyStore, "_now", later)
    assert store.reserve("alice", other) is None  # a crashed reservation is taken over


def test_m13_failed_proposal_frees_the_key(m13_client: TestClient) -> None:
    """The draft service refuses (model unavailable): the answer says so, and the same request later can try again."""
    from app.errors import ApiError

    workflows = _container(m13_client).ai_workflows
    original = workflows.propose
    calls = {"n": 0}

    async def refusing(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise ApiError(503, "ai_unavailable", "Модель недоступна.")
        return await original(*args, **kwargs)

    workflows.propose = refusing
    first = _ask(m13_client)
    # the template outline is still shown (nothing evidenced: there is no draft), and no proposal exists
    assert all(s["state"] == "missing" for s in first["workflow"]["outline"]["sections"])
    assert first["proposal"] is None
    notes = [step.get("note") or "" for step in first["workflow"]["steps"]]
    assert any(n.startswith("Предложение черновика не подготовлено") for n in notes), notes
    second = _ask(m13_client)
    assert second["workflow"]["outline"] is not None and len(_proposals(m13_client)) == 1


def test_m13_slow_draft_still_returns_the_template_outline_in_time(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """A3 live finding (GOLD-019): a draft the model cannot finish within the process budget (45 s in production,
    3 s here) is abandoned before the deadline — the reader still gets the outline of the pinned template with what is
    missing, no proposal is half-made, and the same request can be repeated."""
    import asyncio

    kb = tmp_path / "m13-kb"
    shutil.copytree(CORPUS, kb)
    client = client_factory(
        local_knowledge_dir=kb, m13_orchestration_enabled=True, m13_orchestration_wall_seconds=3.0
    )
    workflows = _container(client).ai_workflows
    original = workflows.propose
    slow = {"on": True}

    async def slow_propose(*args: Any, **kwargs: Any) -> Any:
        if slow["on"]:
            await asyncio.sleep(10)
        return await original(*args, **kwargs)

    workflows.propose = slow_propose
    body = _ask(client)
    workflow = body["workflow"]
    assert workflow["outline"] is not None and workflow["outline"]["template_id"] == "integration"
    assert all(s["state"] == "missing" for s in workflow["outline"]["sections"])
    notes = [step.get("note") or "" for step in workflow["steps"]]
    assert any("не успел" in n for n in notes), notes
    assert _proposals(client) == [] and body["proposal"] is None
    assert workflow["trace"]["duration_ms"] < 3000 + 1500
    slow["on"] = False
    again = _ask(client)
    assert again["proposal"] is not None and len(_proposals(client)) == 1
