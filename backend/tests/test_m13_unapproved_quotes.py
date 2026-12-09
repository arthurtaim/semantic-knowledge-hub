"""DEF-M13-001: a verbatim quote of a draft / in_review / deprecated document that the reader explicitly allowed
(`include_drafts`, `include_deprecated`) is checked like any quote but never classified or presented as approved
knowledge — its own evidence kind `unapproved_quote`, its status right next to the quote in the answer text and in the
structured result, the server's warning, and never a side of a real conflict. Approved quotes are unchanged.
Synthetic M13 corpus (a temporary copy), mock provider, flag on unless said otherwise."""

from __future__ import annotations

import json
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
HIDDEN = ("PRIVATE-SYS-999", "Закрытая система контура M13", "hidden_field_alpha", "M13-HIDDEN-MARKER-7731")
# M13.1 R3 (DEF-M13-007): the same warnings, with the statuses in words instead of raw values
DRAFT_WARNING = "Среди цитируемых источников есть неутверждённые документы (черновики или на рассмотрении)."
DEPRECATED_WARNING = "Среди цитируемых источников есть устаревшие документы."
FACTS_HEADER = "Проверенные факты (дословно из документов):"
FREQUENCY = "Какая частота обновления SYN-DATASET указана в разных документах?"
# A test-only draft (temporary copy of the corpus; the frozen corpus is unchanged) that plainly contradicts the approved
# schedules — the reader allowed drafts, so it may be quoted, but never as approved knowledge or a real conflict.
DRAFT_2 = """---
id: SYN-DRF-002
title: Черновик расписания SYN-DATASET
type: guide
status: draft
owner: synthetic-team
tags: [m13, synthetic]
importance: t3
reviewed_at: 2026-12-01
synthetic: true
---

## Частота
Для SYN-DATASET определена загрузка: каждый час.
"""


def _client(client_factory: Callable[..., TestClient], kb: Path, **settings: Any) -> TestClient:
    client = client_factory(local_knowledge_dir=kb, **settings)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = RestrictedTagRepository(container.knowledge._repository)
    return client


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "m13-kb"
    shutil.copytree(CORPUS, root)
    return root


@pytest.fixture
def m13(client_factory: Callable[..., TestClient], kb: Path) -> TestClient:
    return _client(client_factory, kb, m13_orchestration_enabled=True)


@pytest.fixture
def m13_draft2(client_factory: Callable[..., TestClient], kb: Path) -> TestClient:
    (kb / "SYN-DRF-002.md").write_text(DRAFT_2, encoding="utf-8")
    return _client(client_factory, kb, m13_orchestration_enabled=True)


def _ask(client: TestClient, question: str, skill: str = "research_compare", **flags: bool) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": skill, **flags}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _quotes(body: dict[str, Any], document_id: str) -> list[dict[str, Any]]:
    return [e for e in body["workflow"]["evidence"] if e.get("quote") and e["document_id"] == document_id]


def _facts_block(answer: str) -> str:
    """The lines of the «Проверенные факты» block (up to the next empty line), or ''."""
    if FACTS_HEADER not in answer:
        return ""
    return answer.split(FACTS_HEADER, 1)[1].split("\n\n", 1)[0]


def _line_with(answer: str, quote: str) -> str:
    return next(line for line in answer.splitlines() if quote in line)


def test_approved_quotes_are_unchanged_by_default(m13: TestClient) -> None:
    """Default (approved only): every quote is a `verified_fact` of an approved document under «Проверенные факты»;
    no unapproved warning."""
    body = _ask(m13, FREQUENCY)
    quotes = [e for e in body["workflow"]["evidence"] if e.get("quote")]
    assert quotes
    assert {e["kind"] for e in quotes} == {"verified_fact"}
    assert {e["status"] for e in quotes} == {"approved"}
    assert FACTS_HEADER in body["answer"]
    assert DRAFT_WARNING not in body["warnings"] and DEPRECATED_WARNING not in body["warnings"]


def test_a_draft_is_no_evidence_when_drafts_are_not_allowed(m13: TestClient) -> None:
    body = _ask(m13, "Что говорит документ SYN-DRF-001 (Черновик без подтверждённых утверждений)?")
    assert not _quotes(body, "SYN-DRF-001")
    assert not [c for c in body["citations"] if c["document_id"] == "SYN-DRF-001"]


def test_an_allowed_draft_quote_is_marked_as_a_draft_never_as_a_verified_fact(m13: TestClient) -> None:
    """The auditor's probe (test_probe_include_drafts_marks_draft_facts) made strict."""
    body = _ask(
        m13,
        "Что говорит документ SYN-DRF-001 (Черновик без подтверждённых утверждений)?",
        include_drafts=True,
    )
    quotes = _quotes(body, "SYN-DRF-001")
    assert quotes, "the reader allowed drafts: the draft must be quotable"
    assert {e["kind"] for e in quotes} == {"unapproved_quote"}
    assert {e["status"] for e in quotes} == {"draft"}
    for item in quotes:
        assert "SYN-DRF-001" not in _facts_block(body["answer"])
        assert "черновик" in _line_with(body["answer"], item["quote"]).casefold()
    assert DRAFT_WARNING in body["warnings"]
    assert body["confidence"] != "supported"
    cited = [c for c in body["citations"] if c["document_id"] == "SYN-DRF-001"]
    assert cited and {c["status"] for c in cited} == {"draft"}


def test_an_allowed_deprecated_quote_is_marked_as_deprecated(m13: TestClient) -> None:
    body = _ask(
        m13,
        "Что говорит документ SYN-OLD-001 (Устаревшая инструкция тестового потока)?",
        include_deprecated=True,
    )
    quotes = _quotes(body, "SYN-OLD-001")
    assert quotes, "the reader allowed deprecated documents: the document must be quotable"
    assert {e["kind"] for e in quotes} == {"unapproved_quote"}
    assert {e["status"] for e in quotes} == {"deprecated"}
    for item in quotes:
        assert "SYN-OLD-001" not in _facts_block(body["answer"])
        assert "устаревш" in _line_with(body["answer"], item["quote"]).casefold()
    assert DEPRECATED_WARNING in body["warnings"]


def test_approved_and_draft_sources_are_told_apart_in_the_answer(m13_draft2: TestClient) -> None:
    body = _ask(m13_draft2, FREQUENCY, include_drafts=True)
    draft = _quotes(body, "SYN-DRF-002")
    approved = [e for e in body["workflow"]["evidence"] if e.get("quote") and e["status"] == "approved"]
    assert draft and approved
    assert {e["kind"] for e in draft} == {"unapproved_quote"}
    assert {e["kind"] for e in approved} == {"verified_fact"}
    facts = _facts_block(body["answer"])
    assert any(e["quote"] in facts for e in approved)
    assert "SYN-DRF-002" not in facts
    assert "черновик" in _line_with(body["answer"], draft[0]["quote"]).casefold()
    claim_lines = [
        line for line in body["answer"].splitlines() if line.startswith("— ") and "(SYN-DRF-002" in line
    ]
    assert claim_lines and all("черновик" in line.casefold() for line in claim_lines)
    assert DRAFT_WARNING in body["warnings"]


def test_a_draft_never_makes_a_real_conflict(m13_draft2: TestClient) -> None:
    body = _ask(m13_draft2, FREQUENCY, include_drafts=True)
    workflow = body["workflow"]
    drafts = {e["id"] for e in workflow["evidence"] if e["document_id"] == "SYN-DRF-002"}
    assert drafts
    status = {e["id"]: e["status"] for e in workflow["evidence"]}
    with_draft = [c for c in workflow["conflicts"] if drafts & set(c["evidence_ids"])]
    assert with_draft, "the draft's contradicting value is shown — as a possible conflict"
    assert all(c["classification"] == "possible" for c in with_draft)
    for conflict in workflow["conflicts"]:
        if conflict["classification"] == "real":
            assert {status[i] for i in conflict["evidence_ids"]} == {"approved"}


def test_hidden_document_leaks_nothing_with_drafts_and_deprecated_allowed(m13: TestClient) -> None:
    question = "Сравни частоту SYN-DATASET в SYN-DRF-001, SYN-OLD-001 и PRIVATE-SYS-999."
    with m13.stream(
        "POST",
        "/api/assistant/ask/stream",
        json={
            "question": question,
            "skill_id": "research_compare",
            "include_drafts": True,
            "include_deprecated": True,
        },
        headers=H,
    ) as response:
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line.strip()]
    final = events[-1]
    assert final["type"] == "final"
    dump = json.dumps(events, ensure_ascii=False)
    for text in HIDDEN[1:]:
        assert text not in dump, text
    workflow = json.dumps(final["response"]["workflow"], ensure_ascii=False)
    assert "PRIVATE-SYS-999" not in json.dumps(final["response"]["workflow"]["trace"], ensure_ascii=False)
    assert not [
        e for e in final["response"]["workflow"]["evidence"] if e.get("document_id") == "PRIVATE-SYS-999"
    ]
    assert "M13-HIDDEN-MARKER-7731" not in workflow


def test_the_stream_carries_the_kind_and_the_warning(m13: TestClient) -> None:
    with m13.stream(
        "POST",
        "/api/assistant/ask/stream",
        json={
            "question": "Что говорит документ SYN-DRF-001 (Черновик без подтверждённых утверждений)?",
            "skill_id": "research_compare",
            "include_drafts": True,
        },
        headers=H,
    ) as response:
        events = [json.loads(line) for line in response.iter_lines() if line.strip()]
    final = events[-1]["response"]
    kinds = {e["kind"] for e in final["workflow"]["evidence"] if e["document_id"] == "SYN-DRF-001"}
    assert kinds == {"unapproved_quote"}
    assert DRAFT_WARNING in final["warnings"]


def test_flag_off_keeps_the_old_assistant(client_factory: Callable[..., TestClient], kb: Path) -> None:
    """M13 off: no workflow and no new evidence kind; drafts the reader allowed keep the old path's behaviour."""
    client = _client(client_factory, kb)
    body = client.post(
        "/api/assistant/ask",
        json={"question": "Что говорит документ SYN-DRF-001?", "include_drafts": True},
        headers=H,
    ).json()
    assert body["workflow"] is None
    assert "unapproved_quote" not in json.dumps(body, ensure_ascii=False)
    if any(c["status"] in ("draft", "in_review") for c in body["citations"]):
        assert DRAFT_WARNING in body["warnings"]
