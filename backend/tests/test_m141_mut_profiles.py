"""M14.1 mutation campaign, area SP: what a semantic profile (M14.E1) may stand on.

Invariants (docs/m14/09 §3; module docstring of tests/test_m14_semantic_profiles.py):

* SP6 — a profile aspect quoted from a document (purpose, boundary) is a span of an APPROVED document. A draft or a
  deprecated declaration of the same system that the reader can see — the profile page reads every visible status, an
  answer the statuses the reader included — never becomes an asserted purpose or boundary.
* SP7 — a system is named by the reader's own labels, resolved, never guessed: a label two systems share names neither;
  the profile of a guessed system is never attached to the answer.
* SP9 — a profile is shown with an answer only when every document it read is, at answer time, the revision it was
  built from (a document that changed while the answer was built suppresses it and is counted); when the reader's
  snapshot cannot be re-read the profile is not shown (fail closed).

Synthetic tmp_path base, mock provider, no network, no sleeps."""

from __future__ import annotations

import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.orchestration.specialists import StepOutput

H = {"X-SKH-Client": "test"}
FLAGS = {
    "m13_orchestration_enabled": True,
    "m14_graph_evidence_enabled": True,
    "entity_graph_enabled": True,
    "m14_semantic_profiles_enabled": True,
}
PRF = "derived:system:SYS-PRF"
APPROVED_PURPOSE = "Утверждённое назначение: учёт синтетических заявок."
DRAFT_TEXTS = ("Черновое назначение: замена всех систем.", "Черновые границы: всё.")
DEPRECATED_TEXTS = ("Устаревшее назначение: архив прошлых лет.",)
SHARED_LABEL = "Общая система"


def _doc(
    doc_id: str,
    doc_type: str,
    status: str,
    entities: list[tuple[str, str, str]],
    relations: list[tuple[str, str, str]],
    body: str,
) -> str:
    head = textwrap.dedent(
        f"""\
        ---
        id: {doc_id}
        title: "Документ {doc_id}"
        type: {doc_type}
        status: {status}
        owner: demo-test
        version: "1.0"
        synthetic: true
        reviewed_at: 2026-12-10
        updated_at: 2026-12-10
        tags: [тест]
        summary: "Синтетический документ {doc_id}."
        """
    )
    ents = "entities:\n" + "".join(
        f'  - key: {k}\n    kind: {kind}\n    name: "{name}"\n' for k, kind, name in entities
    )
    rels = (
        "entity_relations:\n"
        + "".join(f"  - subject: {s}\n    predicate: {p}\n    object: {o}\n" for s, p, o in relations)
        if relations
        else ""
    )
    return head + ents + rels + f"---\n\n# Документ {doc_id}\n\n> Синтетический документ M14.1.\n\n" + body


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    """SYS-PRF is declared by an approved, a draft and a deprecated source document, each with its own purpose; SYS-AMB1
    and SYS-AMB2 share the label «Общая система»; INT-PRF reads from SYS-PRF and writes to both."""
    root = tmp_path / "kb"
    root.mkdir()
    prf = [("SYS-PRF", "system", "Профильная система")]
    docs = {
        "MUTP-SRC-001": _doc(
            "MUTP-SRC-001", "source", "approved", prf, [],
            f"## Назначение\n\n{APPROVED_PURPOSE}\n\n## Границы\n\nВ границах: синтетические заявки.\n",
        ),
        "MUTP-SRC-002": _doc(
            "MUTP-SRC-002", "source", "draft", prf, [],
            f"## Назначение\n\n{DRAFT_TEXTS[0]}\n\n## Границы\n\n{DRAFT_TEXTS[1]}\n",
        ),
        "MUTP-SRC-003": _doc(
            "MUTP-SRC-003", "source", "deprecated", prf, [], f"## Назначение\n\n{DEPRECATED_TEXTS[0]}\n"
        ),
        "MUTP-AMB-001": _doc(
            "MUTP-AMB-001", "source", "approved", [("SYS-AMB1", "system", SHARED_LABEL)], [],
            "## Назначение\n\nПервая общая система.\n",
        ),
        "MUTP-AMB-002": _doc(
            "MUTP-AMB-002", "source", "approved", [("SYS-AMB2", "system", SHARED_LABEL)], [],
            "## Назначение\n\nВторая общая система.\n",
        ),
        "MUTP-INT-001": _doc(
            "MUTP-INT-001", "integration", "approved", [("INT-PRF", "integration", "Перенос заявок")],
            [("INT-PRF", "reads_from", "SYS-PRF"), ("INT-PRF", "writes_to", "SYS-AMB1"),
             ("INT-PRF", "writes_to", "SYS-AMB2")],
            "## Назначение\n\nПеренос заявок.\n",
        ),
    }  # fmt: skip
    for doc_id, text in docs.items():
        (root / f"{doc_id}.md").write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def client(client_factory: Callable[..., TestClient], kb: Path) -> TestClient:
    return client_factory(local_knowledge_dir=kb, **FLAGS)


def _ask(client: TestClient, question: str, **flags: bool) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": "explain_graph", **flags}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _status(client: TestClient, doc_id: str) -> str:
    response = client.get(f"/api/documents/{doc_id}", headers=H)
    assert response.status_code == 200, response.text
    return str(response.json()["status"])


def assert_quoted_aspects_stand_on_approved_documents(client: TestClient, profile: dict[str, Any]) -> None:
    quoted = [c for c in profile["claims"] if c["source"] and c["source"]["kind"] == "quote"]
    assert quoted, "the profile quotes its approved source"
    for claim in quoted:
        assert _status(client, claim["source"]["document_id"]) == "approved", claim
    texts = " ".join(c["text"] for c in profile["claims"])
    for unapproved in (*DRAFT_TEXTS, *DEPRECATED_TEXTS):
        assert unapproved not in texts


# --- SP6 -----------------------------------------------------------------------------------------------------------------
def test_a_profile_page_never_quotes_a_draft_or_deprecated_declaration_as_the_systems_aspect(
    client: TestClient,
) -> None:
    # the reader sees all three declarations; the profile page reads every visible status
    assert [_status(client, d) for d in ("MUTP-SRC-001", "MUTP-SRC-002", "MUTP-SRC-003")] == [
        "approved", "draft", "deprecated",
    ]  # fmt: skip
    response = client.get(f"/api/semantic-profiles/{PRF}", headers=H)
    assert response.status_code == 200, response.text
    profile = response.json()
    assert APPROVED_PURPOSE in [c["text"] for c in profile["claims"] if c["aspect"] == "purpose"]
    assert_quoted_aspects_stand_on_approved_documents(client, profile)


@pytest.mark.parametrize(
    "flags", [{"include_drafts": True}, {"include_deprecated": True}], ids=["drafts", "deprecated"]
)
def test_a_profile_in_an_answer_that_includes_unapproved_documents_quotes_only_approved_ones(
    client: TestClient, flags: dict[str, bool]
) -> None:
    body = _ask(client, "Кто читает данные из «Профильная система»?", **flags)
    profiles = body["workflow"]["profiles"]
    assert [p["profile_id"] for p in profiles] == [PRF]
    assert_quoted_aspects_stand_on_approved_documents(client, profiles[0])


# --- SP7 -----------------------------------------------------------------------------------------------------------------
def test_a_label_two_systems_share_attaches_the_profile_of_neither(client: TestClient) -> None:
    body = _ask(client, f"Кто пишет в «{SHARED_LABEL}»?")
    assert body["workflow"]["profiles"] == []
    assert all(SHARED_LABEL not in p["label"] for p in body["workflow"]["profiles"])


def test_control_a_system_named_unambiguously_gets_its_profile(client: TestClient) -> None:
    body = _ask(client, "Кто пишет в SYS-AMB1?")
    assert [p["profile_id"] for p in body["workflow"]["profiles"]] == ["derived:system:SYS-AMB1"]


# --- SP9 -----------------------------------------------------------------------------------------------------------------
def _after_graph_step(client: TestClient, change: Callable[[], None]) -> None:
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    original = container.orchestrator.specialists["graph_analysis"]

    async def then_change(ctx: Any, step: Any) -> StepOutput:
        output = await original(ctx, step)
        change()
        return output

    container.orchestrator.specialists = {**container.orchestrator.specialists, "graph_analysis": then_change}


QUESTION = "Кто читает данные из «Профильная система»?"


def test_a_profile_whose_source_changed_while_the_answer_was_built_is_suppressed_and_counted(
    client: TestClient, kb: Path
) -> None:
    before = _ask(client, QUESTION)["workflow"]
    assert [p["profile_id"] for p in before["profiles"]] == [PRF] and before["suppressed_profiles"] == 0
    built_from = {m["document_id"]: m["revision"] for m in before["profiles"][0]["manifest"]}
    assert "MUTP-SRC-001" in built_from

    def edit() -> None:
        path = kb / "MUTP-SRC-001.md"
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                APPROVED_PURPOSE, "Назначение уточнено после сборки профиля."
            ),
            encoding="utf-8",
        )

    _after_graph_step(client, edit)
    after = _ask(client, QUESTION)["workflow"]
    for profile in after["profiles"]:  # whatever is shown stands on the revisions the reader has now
        for entry in profile["manifest"]:
            now = client.get(f"/api/documents/{entry['document_id']}", headers=H).json()
            assert now["revision"] == entry["revision"], (profile["profile_id"], entry)
    assert after["profiles"] == [] and after["suppressed_profiles"] == 1


def test_no_profile_is_shown_when_the_readers_snapshot_could_not_be_re_read(client: TestClient) -> None:
    assert [p["profile_id"] for p in _ask(client, QUESTION)["workflow"]["profiles"]] == [PRF]
    orchestrator: Any = client.app.state.container.orchestrator  # type: ignore[attr-defined]

    async def not_in_time(user: Any, budget: Any, operation_id: str) -> None:
        return None  # `_current`: the reader's snapshot did not answer before the deadline

    orchestrator._current = not_in_time
    assert _ask(client, QUESTION)["workflow"]["profiles"] == []
