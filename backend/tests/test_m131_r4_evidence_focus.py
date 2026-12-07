"""M13.1 R4 / QUALITY-01: the evidence focus — the verified quotes an M13 answer shows are the ones that support a
conclusion about the QUESTION, not every verified sentence that shares a word with it.

The owner's principles (R4 §4.2), each pinned below:
1. every quote supports a concrete conclusion (a conflict, a gap, a link, an outline section, a typed claim of the
   asked predicate, or a statement on the question's own subject);
2. a direct relation to the question beats word overlap: a generic word («правила») or a bare mention of an id is not
   enough;
3. duplicates are merged: a quote the model already cites inside a longer excerpt is one citation;
4. a source with unique evidence stays: a document the question names is always represented;
5. both sides of a real conflict stay;
6. negation and condition stay visible (the claims keep their marks);
7. an ambiguous attribution never gets an arbitrary subject;
8. `unapproved_quote` keeps its status;
9. a WikiLink never becomes a typed dependency;
10. no evidence is reported as such, not compensated with nearby sentences (and no model call is spent on nothing).

Synthetic M13 corpus (a temporary copy), mock provider, the M13 flag on. Frozen gold prompts are used as inputs; the
oracles are not read or changed here.
"""

from __future__ import annotations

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


@pytest.fixture
def m13(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "m13-kb"
    shutil.copytree(CORPUS, kb)
    client = client_factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = RestrictedTagRepository(container.knowledge._repository)
    return client


def _ask(client: TestClient, question: str, skill: str, **extra: Any) -> dict[str, Any]:
    response = client.post(
        "/api/assistant/ask", json={"question": question, "skill_id": skill, **extra}, headers=H
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def reference_only(quote: str) -> bool:
    from app.orchestration.focus import reference_only as unit

    return unit(quote)


def _cited(body: dict[str, Any]) -> list[tuple[str, str]]:
    return [(str(c["document_id"]), str(c.get("excerpt") or "")) for c in body["citations"]]


def _docs(body: dict[str, Any]) -> set[str]:
    return {d for d, _q in _cited(body)}


def _evidence(body: dict[str, Any], doc: str) -> list[dict[str, Any]]:
    return [e for e in body["workflow"]["evidence"] if e.get("document_id") == doc]


# --- the unit: a quote that only lists ids -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("quote", "expected"),
    [
        ("SYN-INT-001.", True),
        ("SYN-DEC-001 и SYN-MAP-001.", True),
        ("См. [[SYN-INT-001]] и [[SYN-DATA-001]].", True),
        ("payload_text", False),
        ("SYN-CAT — вымышленный каталог.", False),
        ("Для SYN-DATASET определена загрузка: ежедневно в 06:00 UTC.", False),
    ],
)
def test_r4_a_quote_that_only_lists_ids_is_a_reference(quote: str, expected: bool) -> None:
    assert reference_only(quote) is expected


# --- principles 1, 2, 4, 5, 6: a quote of the named document's frequency ---------------------------------------------
def test_r4_the_frequency_of_a_named_document_keeps_the_conflict_and_drops_bare_mentions(
    m13: TestClient,
) -> None:
    body = _ask(m13, "Процитируй точную частоту из SYN-INT-001.", "research_compare")
    cited = _cited(body)
    excerpts = [q for _d, q in cited]
    assert any(d == "SYN-INT-001" and "ежедневно" in q for d, q in cited)  # the asked quote
    assert any(
        d == "SYN-DEC-001" and "еженедельно" in q for d, q in cited
    )  # the other side of the real conflict
    real = [c for c in body["workflow"]["conflicts"] if c["classification"] == "real"]
    assert real and len(real[0]["evidence_ids"]) == 2
    # a reference list or a bare mention of the id says nothing about the frequency
    assert all(not reference_only(q) for q in excerpts), excerpts
    assert not any("Система SYN-SOURCE передаёт записи" in q for q in excerpts)
    assert not any("намеренно есть расхождение" in q for q in excerpts)
    # principle 6: the negated and the conditional statements stay marked as such
    claims = body["workflow"]["claims"]
    assert any(c["conditional"] and c["subject"] == "SYN-DATASET" for c in claims)
    assert any(c["negated"] and c["subject"] == "SYN-DATASET" for c in claims)
    assert "условие, гипотеза, а не установленный факт" in body["answer"]
    assert "отрицание — «еженедельно» не утверждается" in body["answer"]
    assert body["workflow"]["unfocused_evidence"] > 0  # what was left out is counted, not hidden


def test_r4_a_generic_word_does_not_pull_in_other_rules(m13: TestClient) -> None:
    """«правил» of the question matches the headings «Правила» / «Правило» of unrelated documents: not evidence."""
    body = _ask(m13, "Каких правил не хватает для payload_text?", "gap_audit")
    assert _docs(body) == {"SYN-DATA-001"}, _cited(body)
    gaps = body["workflow"]["gaps"]
    assert any(g["document_id"] == "SYN-DATA-001" and g["evidence_ids"] for g in gaps)


def test_r4_frequency_conflicts_keep_both_sides_and_drop_an_off_topic_gap(m13: TestClient) -> None:
    body = _ask(m13, "Какие правила частоты конфликтуют?", "gap_audit")
    docs = _docs(body)
    assert {"SYN-INT-001", "SYN-DEC-001"} <= docs
    assert not docs & {"SYN-INJ-001", "SYN-ARC-001", "SYN-DATA-001"}, _cited(body)
    gaps = body["workflow"]["gaps"]
    assert any(g["category"] == "conflicting" and len(g["evidence_ids"]) == 2 for g in gaps)
    # the missing NULL rule of payload_text is a real gap, but not one about the frequency asked here
    assert not any(g["document_id"] == "SYN-DATA-001" for g in gaps), gaps


def test_r4_a_subject_question_keeps_the_statements_on_the_topic(m13: TestClient) -> None:
    body = _ask(m13, "Известен ли срок восстановления SYN-CAT?", "gap_audit")
    excerpts = [q for _d, q in _cited(body)]
    assert {"SYN-INT-001", "SYN-RUN-001"} <= _docs(body)
    assert all("восстановлен" in q.casefold() for q in excerpts), excerpts
    assert not _docs(body) & {"SYN-SYS-001", "SYN-NOT-001", "SYN-ARC-001"}


def test_r4_a_named_document_stays_represented(m13: TestClient) -> None:
    """Nothing in the corpus answers the question about titles; the named document is still shown (principle 4), the
    reference lists of other documents are not (principles 1, 9)."""
    body = _ask(m13, "Если заголовок SYN-INT-001 изменился, сохранится ли stable ID?", "research_compare")
    assert _docs(body) == {"SYN-INT-001"}, _cited(body)


# --- principle 10 ------------------------------------------------------------------------------------------------------
def test_r4_an_absent_subject_is_reported_not_compensated(m13: TestClient) -> None:
    container: Any = m13.app.state.container  # type: ignore[attr-defined]
    calls: list[Any] = []
    original = container.assistant.ask

    async def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        return await original(*args, **kwargs)

    container.assistant.ask = spy
    body = _ask(m13, "Проверь сценарий two_quotes на синтетической базе.", "research_compare")
    assert body["citations"] == [], _cited(body)  # «синтетический» elsewhere is not the asked scenario
    assert body["confidence"] == "insufficient_evidence"
    assert "two_quotes" in body["answer"]  # said out loud
    assert calls == []  # no model call is spent on nothing


# --- principle 9 -------------------------------------------------------------------------------------------------------
def test_r4_wikilinks_stay_references(m13: TestClient) -> None:
    body = _ask(m13, "Является ли [[SYN-INT-001]] доказательством depends_on?", "explain_graph")
    links = body["workflow"]["links"]
    assert links and all(not link["declared"] for link in links)
    linked = {link["evidence_id"] for link in links if link.get("evidence_id")}
    kept = {e["id"] for e in body["workflow"]["evidence"]}
    assert linked <= kept  # the quote of each reference supports the link it is shown with
    assert "Ссылка не является доказательством зависимости" in body["answer"]
    assert not any(c["predicate"] == "depends_on" for c in body["workflow"]["claims"])


# --- principle 8 -------------------------------------------------------------------------------------------------------
def test_r4_an_unapproved_quote_keeps_its_status(m13: TestClient) -> None:
    body = _ask(
        m13, "Отдели утверждённые сведения о частоте от черновых.", "research_compare", include_drafts=True
    )
    drafts = [e for e in _evidence(body, "SYN-DRF-001") if e["kind"] == "unapproved_quote"]
    assert drafts and all(e["status"] == "draft" for e in drafts)
    assert "черновик" in body["answer"]
    assert not any(
        c["classification"] == "real" and set(c["evidence_ids"]) & {e["id"] for e in drafts}
        for c in body["workflow"]["conflicts"]
    )


# --- principle 7 -------------------------------------------------------------------------------------------------------
def test_r4_the_focus_never_changes_a_claim(m13: TestClient) -> None:
    """The focus only leaves quotes out: every claim that stays is exactly the one the server read (no new subject)."""
    from app.orchestration.claims import claims_of

    body = _ask(
        m13, "Сравни утверждения о частоте SYN-DATASET в двух утверждённых документах.", "research_compare"
    )
    quotes = {e["id"]: e["quote"] for e in body["workflow"]["evidence"] if e.get("quote")}
    for claim in body["workflow"]["claims"]:
        read = claims_of(quotes[claim["evidence_id"]])
        assert any(
            (r.subject, r.value, r.negated, r.conditional)
            == (claim["subject"], claim["value"], claim["negated"], claim["conditional"])
            for r in read
        ), claim


# --- the model sees only the focused evidence ---------------------------------------------------------------------------
def test_r4_the_synthesis_gets_only_focused_passages(m13: TestClient) -> None:
    container: Any = m13.app.state.container  # type: ignore[attr-defined]
    seen: list[str] = []
    original = container.assistant.ask

    async def spy(user: Any, request: Any, extras: Any = None) -> Any:
        seen.extend(p.document_id for p in (extras.context if extras else ()))
        return await original(user, request, extras)

    container.assistant.ask = spy
    body = _ask(m13, "Каких правил не хватает для payload_text?", "gap_audit")
    assert seen and set(seen) == {"SYN-DATA-001"}, seen
    assert _docs(body) == {"SYN-DATA-001"}


# --- principle 3: compose merges a quote the synthesis already cites -------------------------------------------------
def _compose_one(quote: str, excerpt: str) -> Any:
    from datetime import UTC, datetime

    from app.adapters.knowledge.base import KnowledgeSnapshot
    from app.domain.models import AskResponse, Citation
    from app.domain.workflow import EvidenceItem, WorkflowResult
    from app.orchestration.compose import compose

    longer = "Для SYN-DATASET определена загрузка: ежедневно в 06:00 UTC. При недоступности SYN-CAT загрузка откладывается."
    doc = type(
        "Doc",
        (),
        {
            "id": "SYN-INT-001",
            "title": "Поток",
            "source": "local",
            "source_uri": "local://SYN-INT-001",
            "revision": "r1",
            "status": "approved",
            "is_demo": True,
            "body": longer,
        },
    )()
    snapshot = KnowledgeSnapshot(version="v", documents={"syn-int-001": doc}, issues=[], duplicates=[])
    synthesis = AskResponse(
        answer="Загрузка ежедневная [1].",
        mode="mock",
        confidence="supported",
        warnings=[],
        citations=[
            Citation(
                ref=1,
                source_type="local",
                document_id="SYN-INT-001",
                title="Поток",
                source_uri="local://SYN-INT-001",
                revision="r1",
                status="approved",
                section="Частота",
                section_anchor=None,
                excerpt=excerpt,
                retrieved_at=datetime.now(UTC),
                is_demo=True,
                app_path="/documents/SYN-INT-001",
            )
        ],
    )
    result = WorkflowResult(
        skill_id="research_compare",
        skill_version="1",
        state="completed",
        evidence=[
            EvidenceItem(
                id="E1",
                kind="verified_fact",
                step_id="s1",
                statement=quote,
                document_id="SYN-INT-001",
                title="Поток",
                status="approved",
                revision="r1",
                section="Частота",
                quote=quote,
            )
        ],
    )
    return compose(
        result,
        snapshot=snapshot,
        synthesis=synthesis,
        excluded=[],
        unknowns=[],
        notes=[],
        skill=None,
        mode="mock",
        instructions_version=None,
        generation=None,
    )


QUOTE = "Для SYN-DATASET определена загрузка: ежедневно в 06:00 UTC."


def test_r4_a_quote_inside_a_cited_excerpt_is_one_citation() -> None:
    longer = f"{QUOTE} При недоступности SYN-CAT загрузка откладывается."
    response = _compose_one(QUOTE, longer)
    assert len(response.citations) == 1
    assert response.citations[0].excerpt == longer
    assert "[1] «" + QUOTE in response.answer  # the fact points at the citation that contains it


def test_r4_a_shorter_model_excerpt_of_the_same_quote_is_one_citation() -> None:
    """The model cited a part of the sentence the server verified: one citation, with the whole verbatim sentence
    (it contains what the model cited, so the narrative's [1] stays supported)."""
    response = _compose_one(QUOTE, "ежедневно в 06:00 UTC")
    assert len(response.citations) == 1
    assert response.citations[0].ref == 1 and response.citations[0].excerpt == QUOTE
    assert "Загрузка ежедневная [1]." in response.answer and "[1] «" + QUOTE in response.answer


def test_r4_different_sentences_of_one_section_stay_two_citations() -> None:
    other = "При недоступности SYN-CAT загрузка откладывается."
    response = _compose_one(QUOTE, other)
    assert [c.excerpt for c in response.citations] == [other, QUOTE]
