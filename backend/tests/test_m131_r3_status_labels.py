"""M13.1 R3 / DEF-M13-007: text the server writes for a person never shows a raw status value.

The API keeps `approved` / `draft` / `in_review` / `deprecated` in machine fields (`status`, `statuses`, `kind`);
answer text, warnings, the scope of the check, step notes and explanations use the Russian labels (Утверждён,
Черновик, На рассмотрении, Устаревший). DEF-M13-001 is kept: a quote of a non-approved document is still marked as
such, in words.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.status_labels import DOC_STATUS_LABEL, status_label
from tests.test_m13_unapproved_quotes import DRAFT_2

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "fixtures" / "m13" / "knowledge"
H = {"X-SKH-Client": "test"}
RAW = re.compile(r"(?<![\w-])(approved|draft|in_review|deprecated)(?![\w-])")
FREQUENCY = "Какая частота обновления SYN-DATASET указана в разных документах?"


@pytest.fixture
def m13(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "m13-kb"
    shutil.copytree(CORPUS, kb)
    (kb / "SYN-DRF-002.md").write_text(DRAFT_2, encoding="utf-8")
    return client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)


def _visible_text(body: dict[str, Any]) -> list[str]:
    """Every string of the answer a person reads (machine fields excluded)."""
    out: list[str] = [body.get("answer") or "", *body.get("warnings", [])]
    workflow = body.get("workflow") or {}
    scope = workflow.get("scope") or {}
    out += [scope.get("checked") or "", *scope.get("not_checked", [])]
    out += [s.get("note") or "" for s in workflow.get("steps", [])]
    out += [g.get("explanation") or "" for g in workflow.get("gaps", [])]
    out += [c.get("explanation") or "" for c in workflow.get("conflicts", [])]
    out += [a.get("label") or "" for a in workflow.get("next_actions", [])]
    out += [m for s in (workflow.get("outline") or {}).get("sections", []) for m in s.get("missing", [])]
    return out


def test_r3_labels_cover_every_document_status() -> None:
    assert DOC_STATUS_LABEL == {
        "approved": "Утверждён",
        "draft": "Черновик",
        "in_review": "На рассмотрении",
        "deprecated": "Устаревший",
    }
    assert status_label("in_review", lower=True) == "на рассмотрении"
    assert status_label("external") == "статус неизвестен"


@pytest.mark.parametrize(
    "extra",
    [{}, {"include_drafts": True}, {"include_drafts": True, "include_deprecated": True}],
    ids=["approved-only", "approved+draft", "approved+draft+deprecated"],
)
@pytest.mark.parametrize("skill", ["research_compare", "gap_audit", "explain_graph", "coauthor_outline"])
def test_r3_m13_answers_show_no_raw_status(m13: TestClient, skill: str, extra: dict[str, Any]) -> None:
    response = m13.post(
        "/api/assistant/ask", json={"question": FREQUENCY, "skill_id": skill, **extra}, headers=H
    )
    assert response.status_code == 200, response.text
    body = response.json()
    leaked = [t for t in _visible_text(body) if RAW.search(t)]
    assert leaked == [], leaked
    statuses = (body["workflow"].get("scope") or {}).get("statuses") or []
    assert "approved" in statuses  # the machine values stay in the API


def test_r3_an_unapproved_quote_is_still_named_as_such(m13: TestClient) -> None:
    """DEF-M13-001 kept: approved and draft quotes side by side — the draft one is said to be a draft, in words."""
    body = m13.post(
        "/api/assistant/ask",
        json={"question": FREQUENCY, "skill_id": "research_compare", "include_drafts": True},
        headers=H,
    ).json()
    kinds = {e["kind"] for e in body["workflow"]["evidence"]}
    assert {"verified_fact", "unapproved_quote"} <= kinds
    assert "черновик" in body["answer"]
    assert any("черновики или на рассмотрении" in w for w in body["warnings"])


def test_r3_the_ordinary_assistant_names_excluded_sources_in_words(client: TestClient) -> None:
    body = client.post(
        "/api/assistant/ask", json={"question": "Что известно про ночную полную выгрузку ARIS?"}, headers=H
    ).json()
    leaked = [t for t in [body.get("answer") or "", *body.get("warnings", [])] if RAW.search(t)]
    assert leaked == [], leaked
