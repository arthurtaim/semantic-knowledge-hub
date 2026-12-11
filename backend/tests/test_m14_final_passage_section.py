"""M14 final RC-2 (evidence extraction): the section the search ranked for the question reaches the model.

Live series b51601c: in 9 of the 17 not-counted text facts the authorized search had already returned the passage that
holds the gold sentence, yet `research` re-picked two sentences per document by bare word overlap with the question
and the model — which reads the SECTIONS of the picked quotes — never saw that passage. With M14 on, one of the two
quotes of a document is the best sentence of the passage the search returned for it (the ranker's section: synonyms
of the dictionary, heading and field weights) — one quote more when no pick lies in it. M14 off: as before.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.records import build_record
from app.domain.models import DocumentRecord
from app.orchestration.specialists import research
from tests.conftest import make_doc

H = {"X-SKH-Client": "test"}
# the question's words «поток» and SYN-QFLOW make the two sentences of «Назначение» the best by word overlap; the
# search ranks the section «Ошибки» (its heading is a word of the question) — the picker alone never reaches it
BODY = (
    "## Назначение\n\nПоток SYN-QFLOW переносит карточки товаров из SYN-PIM в SYN-SHOP. "
    "Поток SYN-QFLOW ведёт команда витрины.\n\n"
    "## Расписание\n\nЗапуск выполняется каждые 3 часа, в начале часа.\n\n"
    "## Ошибки\n\nПри сбое SYN-QFLOW повторяет запуск один раз."
)
SCHEDULE = "Запуск выполняется каждые 3 часа, в начале часа."
ASK = "Какое расписание у потока SYN-QFLOW?"
ERRORS = "При сбое SYN-QFLOW повторяет запуск один раз."
ASK_ERRORS = "Что происходит при ошибке потока SYN-QFLOW?"
# the run period is said without a cue word of the predicate («расписание», «частота»), under a generic heading
TWO = (
    "## Назначение\n\nПоток запускается каждые 4 часа и переносит карточки в SYN-SHOP.\n\n"
    "## Владелец\n\nПотоком SYN-QTWO владеет команда витрины."
)
PERIOD = "Поток запускается каждые 4 часа и переносит карточки в SYN-SHOP."
# another flow's schedule: its document never names SYN-QFLOW — it is not about the question
OTHER = "## Назначение\n\nПоток SYN-OTHER переносит заказы в SYN-ERP.\n\n## Расписание\n\nЗапуск выполняется каждые 2 часа."


def _write(kb: Path, doc_id: str, title: str, body: str) -> None:
    (kb / "passage").mkdir(exist_ok=True)
    (kb / "passage" / f"{doc_id}.md").write_text(
        f'---\nid: {doc_id}\ntitle: "{title}"\ntype: integration\nstatus: approved\nowner: q-team\nversion: "1.0"\n'
        f"synthetic: true\nreviewed_at: 2026-11-01\nupdated_at: 2026-11-01\ntags: [passage]\n---\n\n# {title}\n\n{body}\n",
        encoding="utf-8",
    )


def _record(doc_id: str, body: str) -> DocumentRecord:
    text = make_doc(doc_id, title="Поток", doc_type="integration", body=f"# Поток\n\n{body}\n")
    built = build_record(
        text.encode(),
        path=f"{doc_id}.md",
        source="local",
        source_uri_for="local://{id}",
        revision=f"r-{doc_id}",
        updated_at=None,
        is_demo=True,
        issues=[],
    )
    assert built is not None
    return built


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "passage-knowledge"
    root.mkdir()
    _write(root, "SYNQ-INT-901", "Поток SYN-QFLOW", BODY)
    _write(root, "SYNQ-INT-902", "Поток SYN-OTHER", OTHER)
    _write(root, "SYNQ-INT-906", "Поток SYN-QTWO", TWO)
    return root


def _quotes(client: TestClient, question: str, doc_id: str = "SYNQ-INT-901") -> list[str]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": "research_compare"}, headers=H
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return [
        str(e.get("quote") or "")
        for e in (body.get("workflow") or {}).get("evidence") or []
        if e.get("document_id") == doc_id
    ]


def test_the_passage_the_search_ranked_reaches_the_evidence(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    client = client_factory(
        local_knowledge_dir=kb, m13_orchestration_enabled=True, m14_graph_evidence_enabled=True
    )
    quotes = _quotes(client, ASK_ERRORS)
    assert ERRORS in quotes, quotes
    assert len(quotes) <= research.QUOTES_PER_DOCUMENT + 1


def test_a_schedule_of_a_document_not_about_the_subject_stays_out(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    """Negative control of the focus: the other flow's schedule sentence (its document never names SYN-QFLOW)."""
    client = client_factory(
        local_knowledge_dir=kb, m13_orchestration_enabled=True, m14_graph_evidence_enabled=True
    )
    assert "Запуск выполняется каждые 2 часа." not in _quotes(client, ASK, "SYNQ-INT-902")


def test_m14_off_keeps_the_word_overlap_choice(client_factory: Callable[..., TestClient], kb: Path) -> None:
    """Negative control: the M13 path (M14 off) is unchanged."""
    client = client_factory(
        local_knowledge_dir=kb, m13_orchestration_enabled=True, m14_graph_evidence_enabled=False
    )
    assert ERRORS not in _quotes(client, ASK_ERRORS)


def test_best_quotes_without_passages_is_unchanged() -> None:
    """Negative control: no passage → the word-overlap ranking as before (the PF-03 oracle covers the corpus)."""
    doc = _record("SYNQ-INT-902", BODY)
    terms = research.question_terms(ASK)
    assert research.best_quotes(doc, terms, 2, named=False) == research.best_quotes(
        doc, terms, 2, named=False, passages=()
    )
    assert SCHEDULE not in research.best_quotes(doc, terms, 2, named=False)


def test_a_passage_already_represented_changes_nothing() -> None:
    """Negative control: when a picked quote already lies in the ranked section, the picks stay the same."""
    doc = _record("SYNQ-INT-903", BODY)
    terms = research.question_terms("Кто ведёт поток SYN-QFLOW?")
    plain = research.best_quotes(doc, terms, 2, named=False)
    ranked = research.best_quotes(
        doc,
        terms,
        2,
        named=False,
        passages=("Поток SYN-QFLOW переносит карточки товаров из SYN-PIM в SYN-SHOP.",),
    )
    assert ranked == plain


def test_the_ranked_section_is_added_after_the_picks() -> None:
    doc = _record("SYNQ-INT-904", BODY)
    terms = research.question_terms(ASK_ERRORS)
    plain = research.best_quotes(doc, terms, 2, named=False)
    assert ERRORS not in plain
    assert research.best_quotes(doc, terms, 2, named=False, passages=(ERRORS,)) == [*plain, ERRORS]


def test_a_second_ranked_section_adds_its_sentence() -> None:
    """The question's passage is already represented; the passage of the model's goal search adds its sentence."""
    doc = _record("SYNQ-INT-905", BODY)
    terms = research.question_terms("Кто ведёт поток SYN-QFLOW?", "расписание запуска потока")
    plain = research.best_quotes(doc, terms, 2, named=False)
    ranked = research.best_quotes(
        doc,
        terms,
        2,
        named=False,
        passages=("Поток SYN-QFLOW переносит карточки товаров из SYN-PIM в SYN-SHOP.", SCHEDULE),
    )
    assert ranked == [*plain, SCHEDULE]


def test_at_most_one_quote_is_added() -> None:
    """Two ranked sections without a pick: one sentence is added, the picks stay."""
    doc = _record("SYNQ-INT-908", BODY)
    terms = research.question_terms(ASK_ERRORS, "расписание запуска")
    plain = research.best_quotes(doc, terms, 2, named=False)
    ranked = research.best_quotes(doc, terms, 2, named=False, passages=(SCHEDULE, ERRORS))
    assert ranked[:2] == plain
    assert len(ranked) == 3 and ranked[2] in (SCHEDULE, ERRORS)


def test_a_passage_sentence_sharing_no_question_word_is_not_taken() -> None:
    """Negative control (the eval_v2 E2E-2 shape): the search found a section by a prefix («хранит» ~ «хранилище»);
    none of its sentences shares a word of the question — nothing is taken, an unanswerable question stays
    unanswered."""
    doc = _record("SYNQ-INT-907", BODY)
    terms = research.question_terms("Что хранит скрытый профиль?")
    assert research.best_quotes(doc, terms, 2, named=False, passages=(SCHEDULE,)) == []
    assert research.best_quotes(doc, terms, 2, named=False) == []


def test_a_passage_sentence_matched_only_by_its_heading_is_not_taken() -> None:
    """Negative control (mock dev G2-D-055 shape): the section's heading is a word of the question, its sentence is
    not — the opening sentence of a section is not taken for its heading."""
    doc = _record("SYNQ-INT-909", BODY)
    terms = research.question_terms(ASK)
    assert research.best_quotes(doc, terms, 2, named=False, passages=(SCHEDULE,)) == research.best_quotes(
        doc, terms, 2, named=False
    )


def test_a_period_said_without_a_cue_word_in_the_subjects_document_stays(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    """The live M141-D-018 shape: «Поток запускается каждые 6 часов …» — the sentence of the flow's own document that
    shares the question's words was left out of a frequency question for want of a cue word."""
    client = client_factory(
        local_knowledge_dir=kb, m13_orchestration_enabled=True, m14_graph_evidence_enabled=True
    )
    assert PERIOD in _quotes(client, "Как часто по расписанию запускается поток SYN-QTWO?", "SYNQ-INT-906")


def test_without_a_cue_word_another_flows_document_stays_out(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    """Negative control: a no-cue sentence of a document that never names the subject is not about the question."""
    client = client_factory(
        local_knowledge_dir=kb, m13_orchestration_enabled=True, m14_graph_evidence_enabled=True
    )
    assert _quotes(client, "Как часто по расписанию запускается поток SYN-QTWO?", "SYNQ-INT-902") == []
