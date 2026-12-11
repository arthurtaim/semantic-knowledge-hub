"""M14 final: the one review call of the model's text runs on a risk sign only (owner decision: adaptive mode).

Live series b51601c: the review ran on 20 of 20 B answers and took most of the B−A latency; of its 22 «unsupported»
/ «contradicted» flags about two were useful, two put a false «не подтверждается» on a verbatim quote into the answer,
and it caught neither model-text error an independent reading found. The review now runs when the server sees a risk
it cannot settle: a conflict among the quotes, a conditional, historical / planned or environment-bound question, or
a sentence stating a number no verified quote states. Without a risk sign the sentences stay «unchecked» and the
answer says the text was not checked by meaning — never «confirmed». Structural checks stay as they are.

Synthetic data only; scripted provider, no network.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.ai.base import AnswerReviewRequest, CitedEvidence, ContextPassage, ProviderAnswer
from app.domain.models import Citation, DocStatus
from app.domain.workflow import EvidenceItem
from app.orchestration import narrative
from app.orchestration.compose import NARRATIVE_SKIPPED_WARNING, NARRATIVE_UNCHECKED_WARNING
from tests.conftest import FIXTURES_DIR

H = {"X-SKH-Client": "test"}
QUOTE = "SYN-ADAPT выгружает заказы раз в сутки, в 02:00."


def _item(eid: str, quote: str) -> EvidenceItem:
    return EvidenceItem(
        id=eid,
        kind="verified_fact",
        step_id="s1",
        statement=quote,
        document_id="SYNA-INT-701",
        status="approved",
        revision="r-1",
        quote=quote,
    )


def _citation(ref: int, excerpt: str) -> Citation:
    return Citation(
        ref=ref,
        source_type="local",
        document_id="SYNA-INT-701",
        title="SYN-ADAPT",
        source_uri="local://SYNA-INT-701",
        revision="r-1",
        status=DocStatus.approved,
        section=None,
        section_anchor=None,
        excerpt=excerpt,
        retrieved_at=datetime(2026, 11, 24, tzinfo=UTC),
        is_demo=True,
        app_path="/documents/SYNA-INT-701",
    )


def _risks(
    text: str,
    *,
    conflicts: bool = False,
    conditions: bool = False,
    time: str = "current",
    environment: str = "any",
) -> list[str]:
    items = [_item("E1", QUOTE)]
    citations = [_citation(1, QUOTE)]
    sentences = narrative.check(text, citations, items)
    return narrative.review_risks(
        sentences,
        items,
        citations,
        conflicts=conflicts,
        conditions=conditions,
        time=time,
        environment=environment,
    )


# --- the risk signs ------------------------------------------------------------------------------------------------------
def test_a_plain_unchecked_sentence_carries_no_risk_sign() -> None:
    assert _risks("За поток SYN-ADAPT отвечает команда «Бета» [1].") == []


@pytest.mark.parametrize(
    ("kwargs", "sign"),
    [
        ({"conflicts": True}, "conflict"),
        ({"conditions": True}, "conditions"),
        ({"time": "historical"}, "time"),
        ({"time": "planned"}, "time"),
        ({"environment": "production"}, "environment"),
    ],
)
def test_the_question_and_the_evidence_give_the_risk_signs(kwargs: dict[str, Any], sign: str) -> None:
    assert _risks("За поток SYN-ADAPT отвечает команда «Бета» [1].", **kwargs) == [sign]


def test_a_number_no_quote_states_is_a_risk_sign() -> None:
    assert _risks("SYN-ADAPT хранит заказы 45 дней [1].") == ["number"]


def test_a_number_of_an_identifier_or_a_list_item_is_not() -> None:
    """Negative control: «SYNA-INT-701», «1.» of a list item and a number the quote states («02:00») raise no sign."""
    assert _risks("1. Поток описан в документе SYNA-INT-701 и ведётся командой «Бета» [1].") == []
    assert _risks("Выгрузку SYN-ADAPT в 02:00 ведёт команда «Бета» [1].") == []


def test_a_sentence_the_server_settled_raises_no_sign() -> None:
    """A restated quote is settled by the server: nothing is left for the review, whatever the question."""
    assert _risks(f"{QUOTE.rstrip('.')} [1].", conflicts=True) == []


# --- end to end ----------------------------------------------------------------------------------------------------------
DOC = "## Назначение\n\nSYN-ADAPT выгружает заказы раз в сутки, в 02:00.\n\nПоток SYN-ADAPT ведёт команда «Бета»."


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "adaptive-knowledge"
    shutil.copytree(FIXTURES_DIR, root)
    (root / "adapt").mkdir()
    (root / "adapt" / "SYNA-INT-701.md").write_text(
        '---\nid: SYNA-INT-701\ntitle: "SYN-ADAPT"\ntype: integration\nstatus: approved\nowner: a-team\n'
        'version: "1.0"\nsynthetic: true\nreviewed_at: 2026-11-01\nupdated_at: 2026-11-01\ntags: [adapt]\n---\n\n'
        f"# SYN-ADAPT\n\n{DOC}\n",
        encoding="utf-8",
    )
    return root


def _script(client: TestClient, text: str) -> list[AnswerReviewRequest]:
    provider: Any = client.app.state.container.assistant.provider  # type: ignore[attr-defined]

    async def answer(question: str, passages: list[ContextPassage], options: Any = None) -> ProviderAnswer:
        passage = next(p for p in passages if "раз в сутки" in p.text)
        return ProviderAnswer(
            answer=text.replace("[1]", f"[{passage.cid}]"),
            confidence="supported",
            evidence=[CitedEvidence(cid=passage.cid, quote=QUOTE)],
        )

    calls: list[AnswerReviewRequest] = []

    async def review_answer(request: AnswerReviewRequest, *, max_chars: int) -> str:
        calls.append(request)
        return json.dumps({"sentences": [{"id": "S1", "verdict": "unsupported", "evidence": []}]})

    provider.answer = answer
    provider.supports_answer_review = True
    provider.review_answer = review_answer
    return calls


def _ask(client: TestClient, question: str) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": "research_compare"}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _client(factory: Callable[..., TestClient], kb: Path) -> TestClient:
    return factory(local_knowledge_dir=kb, m13_orchestration_enabled=True, m14_graph_evidence_enabled=True)


def test_without_a_risk_sign_no_review_call_runs_and_the_text_stays_unchecked(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    client = _client(client_factory, kb)
    calls = _script(client, "За поток SYN-ADAPT отвечает команда «Бета» [1].")
    body = _ask(client, "Кто ведёт поток SYN-ADAPT?")
    check = body["workflow"]["narrative"]
    assert calls == []
    assert (check["state"], check["review"], check["risks"]) == ("unchecked", "skipped", [])
    assert all(s["verdict"] == "unchecked" for s in check["sentences"] if s["kind"] == "claim")
    assert NARRATIVE_SKIPPED_WARNING in body["warnings"]
    assert NARRATIVE_UNCHECKED_WARNING not in body["warnings"]  # «недоступна» is not what happened
    review_steps = [s for s in body["workflow"]["trace"]["steps"] if s["code"] == "review"]
    assert review_steps and review_steps[0]["model_calls"] == 0


def test_a_number_the_quotes_do_not_state_runs_the_review(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    client = _client(client_factory, kb)
    calls = _script(client, "SYN-ADAPT хранит заказы 45 дней [1].")
    body = _ask(client, "Кто ведёт поток SYN-ADAPT?")
    check = body["workflow"]["narrative"]
    assert len(calls) == 1
    assert (check["state"], check["review"], check["risks"]) == ("issues", "done", ["number"])
