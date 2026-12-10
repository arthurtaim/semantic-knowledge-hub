"""M14.1 independent test pass — visibility, staleness and two actors in M14 answers (T04, T14, T32, T36).

Deterministic level: the full /api/assistant/ask path, mock provider. The ACL double (`ReaderRepository`) hides a
document tagged `restricted` from a reader without that role and keeps the SAME snapshot version for both readers, so
no cache may tell them apart by the version. World R (a document hidden by ACL) must answer exactly as world N (the
document never existed); negative controls remove a guard in-test and show the difference appears."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.orchestration import engine as engine_module
from app.orchestration.specialists import StepOutput
from tests.support import m141_te as te
from tests.test_m141_gr_graph_semantics import ChangingRepository
from tests.test_m141_te_graph_answers import _integration, _sys

SECRETS = ("TEC-SRC-002", "TEC-INT-002", "SYS-TEC-CARD", "INT-TEC-CORE-CARD", "Шлюз карт", "шлюз карт")


def _gateways(root: Path, *, with_secret: bool) -> Path:
    """«Шлюз» is the alias of the visible payments gateway and — in a restricted document — of the cards gateway."""
    docs = {
        "TEC-SRC-001": _sys("TEC-SRC-001", "SYS-TEC-PAY", "Шлюз платежей", ("Шлюз",)),
        "TEC-SRC-003": _sys("TEC-SRC-003", "SYS-TEC-CORE", "Ядро расчётов", ("Ядро",)),
        "TEC-INT-001": _integration(
            "TEC-INT-001",
            "INT-TEC-CORE-PAY",
            "Ядро в шлюз платежей",
            [("reads_from", "SYS-TEC-CORE"), ("writes_to", "SYS-TEC-PAY")],
        ),
    }
    if with_secret:
        restricted = "tags: [restricted]"
        docs["TEC-SRC-002"] = _sys("TEC-SRC-002", "SYS-TEC-CARD", "Шлюз карт", ("Шлюз",)).replace(
            "tags: [тест]", restricted
        )
        docs["TEC-INT-002"] = _integration(
            "TEC-INT-002",
            "INT-TEC-CORE-CARD",
            "Ядро в шлюз карт",
            [("reads_from", "SYS-TEC-CORE"), ("writes_to", "SYS-TEC-CARD")],
        ).replace("tags: [тест]", restricted)
    return te.world(root, docs)


QUESTIONS = ("Кто передаёт данные в Шлюз?", "Куда Ядро расчётов передаёт данные?")


def _leaks(body: Any) -> list[str]:
    text = te.text_of(body)
    return [s for s in SECRETS if s in text]


# --- T04: an ACL-hidden entity sharing a visible alias opens no side channel ------------------------------------------------
def test_t04_a_hidden_entity_with_the_visible_alias_answers_as_the_world_without_it(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """T04: for the owner «Шлюз» is ambiguous (two gateways); for the guest, who cannot see the restricted document, it
    resolves to the payments gateway exactly as in a world where the cards gateway never existed — no ambiguity, no
    count, no name of the hidden one."""
    r = te.readers_client(client_factory, _gateways(tmp_path / "r", with_secret=True))
    n = te.readers_client(client_factory, _gateways(tmp_path / "n", with_secret=False))
    te.act_as(r, te.OWNER)
    owner = te.ask(r, QUESTIONS[0])
    assert "неоднозначн" in owner["answer"] and "SYS-TEC-CARD" in owner["answer"]  # the collision is real
    te.act_as(r, te.GUEST)
    te.act_as(n, te.GUEST)
    for question in QUESTIONS:
        guest, world_n = te.ask(r, question), te.ask(n, question)
        assert _leaks(guest) == [] and "неоднозначн" not in guest["answer"]
        assert te.norm(guest) == te.norm(world_n), question


def test_t04_t36_mutation_control_a_projection_cache_blind_to_the_reader_is_caught(
    client_factory: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the projection cache keyed without the reader's visible documents (the O-01 guard removed), the guest gets
    the owner's projection: the guest's answer is no longer the answer of world N."""
    r = te.readers_client(client_factory, _gateways(tmp_path / "r", with_secret=True))
    n = te.readers_client(client_factory, _gateways(tmp_path / "n", with_secret=False))
    monkeypatch.setattr(te.container(r).entity_graph._scopes, "of", lambda snapshot: "everyone")
    te.act_as(r, te.OWNER)
    te.ask(r, QUESTIONS[1])  # fills the cache with the owner's projection
    te.act_as(r, te.GUEST)
    te.act_as(n, te.GUEST)
    assert te.norm(te.ask(r, QUESTIONS[1])) != te.norm(te.ask(n, QUESTIONS[1]))


# --- T36: two actors, one generation, different visibility: caches, history and traces stay apart ------------------------
def test_t36_two_actors_share_no_cache_history_or_trace(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """T36: owner, guest, owner again on one app and one generation. The guest's answer is world N's (whatever the owner
    cached before), the owner's second answer is the owner's first (the guest's smaller projection is not served back);
    each answer has its own trace (own operation id, the tool and model calls of its own world), and each actor's
    history lists only its own dialog."""
    r = te.readers_client(client_factory, _gateways(tmp_path / "r", with_secret=True))
    n = te.readers_client(client_factory, _gateways(tmp_path / "n", with_secret=False))
    te.act_as(n, te.GUEST)
    question = QUESTIONS[1]
    headers = {**te.H, **te.BROWSER}

    def ask(c: TestClient, conversation: str) -> dict[str, Any]:
        response = c.post(
            "/api/assistant/ask",
            json={"question": question, "skill_id": "explain_graph", "conversation_id": conversation},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return dict(response.json())

    te.act_as(r, te.OWNER)
    owner_first = ask(r, "conv-te-owner-1")
    te.act_as(r, te.GUEST)
    guest = ask(r, "conv-te-guest-1")
    te.act_as(r, te.OWNER)
    owner_again = ask(r, "conv-te-owner-2")
    world_n = ask(n, "conv-te-guest-1")
    assert _leaks(owner_first) and _leaks(guest) == []
    assert te.norm(guest) == te.norm(world_n)
    assert te.norm(owner_again)["workflow"]["links"] == te.norm(owner_first)["workflow"]["links"]
    traces = [b["workflow"]["trace"] for b in (owner_first, guest, owner_again)]
    assert len({t["operation_id"] for t in traces}) == 3
    for key in ("tool_calls", "model_calls", "plan_source"):
        assert traces[1][key] == world_n["workflow"]["trace"][key], key
    assert [s["code"] for s in traces[1]["steps"]] == [
        s["code"] for s in world_n["workflow"]["trace"]["steps"]
    ]

    def listed(c: TestClient) -> set[str]:
        response = c.get("/api/assistant/conversations", headers=headers)
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()["items"]}

    te.act_as(r, te.GUEST)
    assert listed(r) == {"conv-te-guest-1"}
    other = r.get("/api/assistant/conversations/conv-te-owner-1", headers=headers)
    assert other.status_code == 404 or (other.status_code == 200 and other.json().get("turns") == [])
    te.act_as(r, te.OWNER)
    assert listed(r) == {"conv-te-owner-1", "conv-te-owner-2"}


# --- T32: a cached projection after a visibility change (same generation) and after an edit --------------------------------
def test_t32_a_visibility_change_without_a_new_generation_answers_from_the_new_view(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """T32: the reader's answer filled the projection cache; then access to TEC-INT-002 is revoked (no new generation,
    same version). The next answer is world N's — the cached projection is neither served nor mixed in."""
    r = te.readers_client(client_factory, _gateways(tmp_path / "r", with_secret=True))
    n = te.readers_client(client_factory, _gateways(tmp_path / "n", with_secret=False))
    n_repo = te.reader_repo(n)
    n_repo.revoked.add("TEC-SRC-002")  # world N: neither restricted document exists
    question = QUESTIONS[1]
    before = te.ask(r, question)
    assert "TEC-INT-002" in te.text_of(before)
    generation = before["workflow"]["trace"]["generation"]
    te.reader_repo(r).revoked.update({"TEC-INT-002", "TEC-SRC-002"})
    after = te.ask(r, question)
    assert (
        after["workflow"]["trace"]["generation"] == generation
    )  # the knowledge did not change, the access did
    assert _leaks(after) == [] and te.norm(after) == te.norm(te.ask(n, question))


def _edited_answer(
    client_factory: Callable[..., TestClient], tmp_path: Path, pin: bool
) -> tuple[set[str], str]:
    kb = _gateways(tmp_path / "e", with_secret=False)
    c = client_factory(local_knowledge_dir=kb, **te.M14_FLAGS)
    if pin:  # the guard removed: the first projection is served whatever the generation and version
        service = te.container(c).entity_graph
        original, first = service.graph_for, []

        async def pinned(snapshot: Any, generation: str) -> Any:
            if not first:
                first.append(await original(snapshot, generation))
            return first[0]

        service.graph_for = pinned
    question = QUESTIONS[1]
    te.ask(c, question)
    path = kb / "TEC-INT-001.md"
    path.write_text(path.read_text(encoding="utf-8") + "\nУточнено расписание.\n", encoding="utf-8")
    assert c.post("/api/index/sync").status_code == 200
    second = te.ask(c, question)
    new = c.get("/api/documents/TEC-INT-001").json()["revision"]
    revisions = {
        r
        for link in second["workflow"]["links"]
        if "TEC-INT-001" in link["declared_in"]
        for r in link["revisions"]
    }
    return revisions, new


def test_t32_an_edited_declaration_is_answered_at_its_new_revision_only(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """T32: the projection was built and cached; the declaring document is then edited (same visibility, a new
    revision, a sync). The next answer's links stand on the new revision only — no old revision shown as current."""
    revisions, new = _edited_answer(client_factory, tmp_path, pin=False)
    assert revisions == {new}


def test_t32_mutation_control_a_projection_pinned_across_generations_shows_the_old_revision(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    revisions, new = _edited_answer(client_factory, tmp_path, pin=True)
    assert revisions != {new}


def test_t32_mutation_control_a_cache_blind_to_the_revocation_is_caught(
    client_factory: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = te.readers_client(client_factory, _gateways(tmp_path / "r", with_secret=True))
    n = te.readers_client(client_factory, _gateways(tmp_path / "n", with_secret=False))
    monkeypatch.setattr(te.container(r).entity_graph._scopes, "of", lambda snapshot: "everyone")
    te.ask(r, QUESTIONS[1])
    te.reader_repo(r).revoked.update({"TEC-INT-002", "TEC-SRC-002"})
    assert te.norm(te.ask(r, QUESTIONS[1])) != te.norm(te.ask(n, QUESTIONS[1]))


# --- T14 (T33c): a document-graph declaration edited during the answer ------------------------------------------------------
def _dep_chain(root: Path) -> Path:
    def proc(doc_id: str, target: str | None) -> str:
        front = f"relations:\n  depends_on: [{target}]\n" if target else ""
        return te.doc(
            doc_id, f"Процесс {doc_id[-3:]}", doc_type="process", front=front, body="Процесс описан."
        )

    return te.world(
        root,
        {
            "TEG-DOC-001": proc("TEG-DOC-001", "TEG-DOC-002"),
            "TEG-DOC-002": proc("TEG-DOC-002", "TEG-DOC-003"),
            "TEG-DOC-003": proc("TEG-DOC-003", None),
        },
    )


def _edited_during(c: TestClient, doc_id: str) -> None:
    def wrap(original: Any) -> Any:
        async def edit_after(ctx: Any, step: Any) -> StepOutput:
            output = await original(ctx, step)
            te.container(c).knowledge._repository.changed.add(doc_id)
            return output

        return edit_after

    te.with_specialist(c, "graph_analysis", wrap)


def _stale_errors(body: dict[str, Any], changed: str) -> list[str]:
    wf = body["workflow"]
    errors = []
    if wf["state"] == "sources_changed":
        errors.append("an edit the reader can see is not a revocation")
    for link in wf["links"]:
        if changed in link["declared_in"]:
            errors.append(f"a link declared by the edited {changed} is still shown")
        if link.get("path_id") or link["direction"] == "path":
            errors.append("a remaining link is still shown as a (shorter) path")
    if not wf["paths"] or any(p["complete"] or p["confirmed"] for p in wf["paths"]):
        errors.append("the path is not marked incomplete")
    if wf["dropped_links"] < 1:
        errors.append("the dropped link is not counted")
    if "не подтверждён целиком" not in body["answer"].lower():
        errors.append("the answer does not say the path is not whole")
    return errors


def test_t14_a_document_declaration_edited_during_the_answer_breaks_the_path(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """T14 / T33c: TEG-DOC-001 → TEG-DOC-002 → TEG-DOC-003 (depends_on, document graph). TEG-DOC-002 — the declaration of
    the second hop — is edited while the answer runs. The answer is not withheld (still visible), the link it declared
    is dropped and counted, the path is incomplete and unconfirmed, the first hop (declared by the unchanged
    TEG-DOC-001) stays only as a standalone fact, and the reader is told the path is not whole."""
    c = client_factory(local_knowledge_dir=_dep_chain(tmp_path / "kb"), **te.M14_FLAGS)
    te.container(c).knowledge._repository = ChangingRepository(te.container(c).knowledge._repository)
    _edited_during(c, "TEG-DOC-002")
    body = te.ask(c, "Как связаны TEG-DOC-001 и TEG-DOC-003?")
    assert _stale_errors(body, "TEG-DOC-002") == []
    assert [(x["source"], x["target"], x["declared_in"]) for x in body["workflow"]["links"]] == [
        ("TEG-DOC-001", "TEG-DOC-002", ["TEG-DOC-001"])
    ]


def test_t14_mutation_control_without_the_link_recheck_the_stale_link_stays(
    client_factory: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine_module, "recheck_links", lambda result, seen: None)
    c = client_factory(local_knowledge_dir=_dep_chain(tmp_path / "kb"), **te.M14_FLAGS)
    te.container(c).knowledge._repository = ChangingRepository(te.container(c).knowledge._repository)
    _edited_during(c, "TEG-DOC-002")
    assert _stale_errors(te.ask(c, "Как связаны TEG-DOC-001 и TEG-DOC-003?"), "TEG-DOC-002") != []
