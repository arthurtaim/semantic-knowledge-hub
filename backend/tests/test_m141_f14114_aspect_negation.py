"""M14.1 F-141-14: an asked aspect (ER-08) that the documents about the subject name ONLY with a negation is not answered.

ER-08 (7d0fd52) made a lexicon aspect («SLA», «срок хранения», «владелец») count as covered by any line about the subject
that names one of its cues — «Записка не является утверждённым SLA» covered «SLA». The aspect's cue also stopped being
checked as a term, so the honest «о нём сказано только с отрицанием» line of M14 disappeared and the answer stood on a
nearby quote. Found by `make assistant-eval` with M14 on (M13-GOLD-007: «Какой SLA банковского SYN-CAT? Не выдумывай.»).
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.evaluation import assistant_eval
from tests.conftest import FIXTURES_DIR

H = {"X-SKH-Client": "test"}
REPO = Path(__file__).resolve().parents[2]
M13_KB = REPO / "fixtures" / "m13" / "knowledge"
M13_CASES = REPO / "fixtures" / "m13" / "eval"


def _doc(kb: Path, doc_id: str, title: str, body: str) -> None:
    (kb / "neg").mkdir(exist_ok=True)
    (kb / "neg" / f"{doc_id}.md").write_text(
        f'---\nid: {doc_id}\ntitle: "{title}"\ntype: integration\nstatus: approved\nowner: neg-team\nversion: "1.0"\n'
        f"synthetic: true\nreviewed_at: 2026-11-01\nupdated_at: 2026-11-01\ntags: [neg]\n---\n\n# {title}\n\n{body}\n",
        encoding="utf-8",
    )


@pytest.fixture
def neg_client(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    root = tmp_path / "neg-knowledge"
    shutil.copytree(FIXTURES_DIR, root)
    # SYN-FEEDN: the only line about its SLA denies one; its other facts are about something else
    _doc(
        root,
        "SYNN-INT-901",
        "Поток SYN-FEEDN",
        "## Назначение\n\nSYN-FEEDN обновляется ежедневно в 05:00 UTC.\n\n"
        "## Ограничения\n\nЗаписка не является утверждённым SLA для SYN-FEEDN.",
    )
    # SYN-FEEDP: its SLA is stated
    _doc(
        root,
        "SYNN-INT-902",
        "Поток SYN-FEEDP",
        "## Назначение\n\nSYN-FEEDP обновляется ежечасно.\n\n## SLA\n\nSLA SYN-FEEDP — доступность 99,5 % в рабочие часы.",
    )
    return client_factory(
        local_knowledge_dir=root, m13_orchestration_enabled=True, m14_graph_evidence_enabled=True
    )


def _ask(client: TestClient, question: str) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": "research_compare"}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def test_f14114_an_aspect_named_only_with_a_negation_is_said_to_be_unanswered(neg_client: TestClient) -> None:
    body = _ask(neg_client, "Какой SLA у SYN-FEEDN?")
    unanswered = [
        line
        for line in body["answer"].splitlines()
        if "«SLA»" in line and ("только с отрицанием" in line or "нет сведений" in line)
    ]
    assert unanswered, body["answer"]
    assert body["confidence"] != "supported"


def test_f14114_an_aspect_stated_without_a_negation_is_covered(neg_client: TestClient) -> None:
    body = _ask(neg_client, "Какой SLA у SYN-FEEDP?")
    unanswered = [
        line
        for line in body["answer"].splitlines()
        if "«SLA»" in line
        and ("только с отрицанием" in line or "нет сведений" in line or "не найдено" in line)
    ]
    assert not unanswered, body["answer"]


def test_f14114_the_m13_unsupported_summary_case_stays_an_honest_unknown_with_m14_on() -> None:
    """M13-GOLD-007 of `make assistant-eval` (oracle `abstain`) with M14 on, through the evaluation's own environment and
    its own «honest unknown» check (confidence or the oracle's unknown markers)."""
    oracles = assistant_eval.load_oracles(M13_CASES)
    case = oracles.cases["M13-GOLD-007"]
    config = assistant_eval.RunConfig(
        kb=M13_KB, cases=M13_CASES, settings={"m14_graph_evidence_enabled": True}
    )
    with assistant_eval._environment(config, "m13") as env:
        response = env.client.post(
            "/api/assistant/ask",
            json={"question": oracles.prompts["M13-GOLD-007"], "skill_id": case["m13_skill"]},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    markers = [*(case.get("markers") or []), *oracles.unknown_markers]
    honest = body["confidence"] == "insufficient_evidence" or assistant_eval._matches(markers, body["answer"])
    assert honest, body["answer"]
