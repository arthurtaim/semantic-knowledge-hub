"""DEF-M12-003 / DEF-M12-004 (M12 audit, docs/DOCUMENT_QUALITY_REVIEW.md): «Проверка качества» reads a SENTENCE, not a
physical line. One deterministic segmenter (`app.domain.sentences`) serves the frequency rule and the verification of
model quotes alike: a hard-wrapped paragraph and the continuation lines of a list item are one sentence (never across a
blank line, a heading, a list-item start, a table row or a code fence), the period of a known abbreviation («см.»,
«т.е.», «и т.д.», «e.g.», «i.e.», «etc.») does not end it, and the person is shown exactly that whole sentence. A
negation or a condition anywhere in it governs the claim — no false «verified contradiction». Synthetic fixtures only
(fixtures/m12_governance)."""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import PROJECT_ROOT

M12 = PROJECT_ROOT / "fixtures" / "m12_governance"
CANDIDATE = (M12 / "proposed" / "SEM-INT-002__candidate_change.md").read_text(encoding="utf-8")
WEEKLY = "Модуль A еженедельно передаёт метаданные набора DATASET-DEMO в модуль B."
DAILY = "Модуль A ежедневно передаёт метаданные набора DATASET-DEMO в модуль B."
DAILY_RULE = "В текущем примере ежедневное обновление метаданных является целевым проектным правилом для набора DATASET-DEMO."


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "def003" / "knowledge"
    root.mkdir(parents=True)
    for path in sorted((M12 / "docs").glob("*.md")):
        shutil.copyfile(path, root / path.name)
    return root


@pytest.fixture
def qc(kb: Path, client_factory: Callable[..., TestClient]) -> TestClient:
    return client_factory(local_knowledge_dir=kb, work_seed_demo=False)


def revision(client: TestClient, doc_id: str) -> str:
    return str(client.get(f"/api/documents/{doc_id}").json()["revision"])


def review(client: TestClient, doc_id: str, **body: Any) -> dict[str, Any]:
    payload = {"base_revision": revision(client, doc_id), **body}
    response = client.post(f"/api/documents/{doc_id}/quality-review", json=payload)
    assert response.status_code == 200, response.text
    return dict(response.json())


def review_proposal(client: TestClient, content: str) -> dict[str, Any]:
    """A change proposal of SEM-INT-002 (linked to the approved SEM-ARCH-001 that says «ежедневно»), reviewed."""
    created = client.post(
        "/api/drafts",
        json={
            "document_id": "SEM-INT-002",
            "base_revision": revision(client, "SEM-INT-002"),
            "proposed_content": content,
            "reason": "Синтетическая правка DEF-M12-003/004",
        },
    )
    assert created.status_code == 201, created.text
    response = client.post(f"/api/drafts/{created.json()['id']}/quality-review", json={})
    assert response.status_code == 200, response.text
    return dict(response.json())


def contradictions(result: dict[str, Any], origin: str = "rules") -> list[dict[str, Any]]:
    return [
        f for f in result["findings"] if f["category"] == "possible_contradiction" and f["origin"] == origin
    ]


def own_quote(finding: dict[str, Any]) -> str:
    return str(next(e["quote"] for e in finding["evidence"] if e["document_id"] == "SEM-INT-002"))


def candidate(text: str) -> str:
    changed = CANDIDATE.replace(WEEKLY, text)
    assert changed != CANDIDATE
    return changed


# --- DEF-M12-003: the rule reads the whole sentence over soft wraps and list-item continuation lines -------------------


@pytest.mark.parametrize(
    "text",
    [
        "Неверно, что модуль A\nеженедельно передаёт метаданные набора DATASET-DEMO в модуль B.",
        "- Неверно, что модуль A\n  еженедельно передаёт метаданные набора DATASET-DEMO в модуль B.",
        "- Неверно, что модуль A\nеженедельно передаёт метаданные набора DATASET-DEMO в модуль B.",  # a lazy line
        "1. Модуль A не\n   еженедельно передаёт метаданные набора DATASET-DEMO в модуль B.",
    ],
    ids=["paragraph", "list_item", "lazy_list_continuation", "ordered_item"],
)
def test_def003_a_negation_on_the_previous_line_of_the_same_sentence_is_no_contradiction(
    qc: TestClient, text: str
) -> None:
    result = review_proposal(qc, candidate(text))
    assert contradictions(result) == [], [f["evidence"] for f in contradictions(result)]
    assert any("отрицание" in n for n in result["notes"]), result["notes"]


def test_def003_a_condition_on_the_previous_line_is_a_hypothesis_quoting_the_whole_sentence(
    qc: TestClient,
) -> None:
    result = review_proposal(
        qc,
        candidate(
            "Если источник доступен, то\nмодуль A еженедельно передаёт метаданные набора DATASET-DEMO в модуль B."
        ),
    )
    found = contradictions(result)
    assert len(found) == 1 and found[0]["hypothesis"] is True and found[0]["severity"] == "suggestion"
    assert own_quote(found[0]) == (
        "Если источник доступен, то модуль A еженедельно передаёт метаданные набора DATASET-DEMO в модуль B."
    )


def test_def003_a_plain_wrapped_sentence_is_one_claim_and_its_whole_sentence_is_quoted(
    qc: TestClient,
) -> None:
    """The other side of the same root cause: the subject on one line and the frequency on the next were never compared."""
    result = review_proposal(
        qc, candidate("Модуль A еженедельно передаёт\n  метаданные набора DATASET-DEMO в модуль B.")
    )
    found = contradictions(result)
    assert len(found) == 1 and found[0]["severity"] == "warning" and found[0]["hypothesis"] is False
    assert own_quote(found[0]) == WEEKLY
    assert next(e for e in found[0]["evidence"] if e["document_id"] == "SEM-INT-002")["line"] is not None


def test_def003_a_list_item_is_quoted_without_its_marker(qc: TestClient) -> None:
    result = review_proposal(
        qc, candidate("- Модуль A еженедельно передаёт метаданные\n  набора DATASET-DEMO в модуль B.")
    )
    found = contradictions(result)
    assert len(found) == 1 and own_quote(found[0]) == WEEKLY


@pytest.mark.parametrize(
    "text",
    [
        "Неверно, что отчёты формируются.\n\n" + WEEKLY,  # a blank line
        "- Неверно, что отчёты формируются,\n- " + WEEKLY,  # a new list item
        "Неверно, что отчёты формируются,\n### Подраздел\n" + WEEKLY,  # a heading
        "Неверно, что отчёты формируются,\n| a | b |\n" + WEEKLY,  # a table row
        "Неверно, что отчёты формируются,\n```\nкод\n```\n" + WEEKLY,  # a code fence
    ],
    ids=["blank_line", "list_item_start", "heading", "table_row", "code_fence"],
)
def test_def003_a_negation_in_another_block_does_not_hide_a_real_mismatch(qc: TestClient, text: str) -> None:
    found = contradictions(review_proposal(qc, candidate(text)))
    assert len(found) == 1 and found[0]["severity"] == "warning", found
    assert own_quote(found[0]) == WEEKLY


# --- DEF-M12-004: an abbreviation does not end the sentence --------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        # M13.1 R6.1: «(см. DATASET-DEMO)» names a reference, not the subject — no claim at all (test_m131_r6_…);
        # the abbreviation «см.» before the claim keeps its DEF-004 role with the identifier as the subject
        "Неверно, что модуль A (см. раздел 2) еженедельно передаёт метаданные набора DATASET-DEMO в модуль B.",
        "Неверно, что модуль A, т.е. DATASET-DEMO, еженедельно передаёт метаданные в модуль B.",
        "Неверно, что модуль A, т. е. DATASET-DEMO, еженедельно передаёт метаданные в модуль B.",
        "Не утверждается, что отчёты, выгрузки и т.д. DATASET-DEMO передаются еженедельно.",
        "Не утверждается, что отчёты и т. п. DATASET-DEMO передаются еженедельно.",
        "Неверно, что поток, напр. DATASET-DEMO, передаётся еженедельно.",
        "It is not true that the feed, e.g. DATASET-DEMO, is refreshed weekly.",
        "It is not true that the feed, i.e. DATASET-DEMO, is refreshed weekly.",
        "It is not true that reports, exports, etc. DATASET-DEMO are refreshed weekly.",
    ],
)
def test_def004_a_negation_before_an_abbreviation_is_no_contradiction(qc: TestClient, text: str) -> None:
    result = review_proposal(qc, candidate(text))
    assert contradictions(result) == [], [own_quote(f) for f in contradictions(result)]
    assert any("отрицание" in n for n in result["notes"]), result["notes"]


def test_def004_a_condition_before_an_abbreviation_is_a_hypothesis_quoting_the_whole_sentence(
    qc: TestClient,
) -> None:
    # M13.1 R6.1: with «(см. DATASET-DEMO)» the identifier is a reference, not the subject (test_m131_r6_…)
    text = "Если модуль A (см. раздел 2) доступен, он еженедельно передаёт метаданные набора DATASET-DEMO в модуль B."
    found = contradictions(review_proposal(qc, candidate(text)))
    assert len(found) == 1 and found[0]["hypothesis"] is True and found[0]["severity"] == "suggestion"
    assert own_quote(found[0]) == text


def test_def004_a_terminal_abbreviation_before_a_new_sentence_still_ends_it(qc: TestClient) -> None:
    """«и т.д.» before an ordinary capitalised word ends the sentence: the negation before it does not reach the next one."""
    found = contradictions(review_proposal(qc, candidate("Отчёты не формируются, выгрузки и т.д. " + WEEKLY)))
    assert len(found) == 1 and found[0]["severity"] == "warning"
    assert own_quote(found[0]) == WEEKLY


# --- the model path: the same segmenter decides the sentence around a quote ----------------------------------------------


class _Model:
    supports_quality_review = True
    model = "scripted-quality"

    def __init__(self, reply: str) -> None:
        self.reply = reply

    async def review_quality(self, request: Any) -> str:
        return self.reply


def _arch(kb: Path, text: str) -> None:
    path = kb / "SEM-ARCH-001.md"
    original = path.read_text(encoding="utf-8")
    assert DAILY_RULE in original
    path.write_text(original.replace(DAILY_RULE, text), encoding="utf-8")


def _model_finding(
    client_factory: Callable[..., TestClient], kb: Path, arch_text: str, arch_quote: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A model contradiction quoting SEM-INT-002 and SEM-ARCH-001; the arch sentence names no frequency the rule knows
    («по графику Б»), so only the model speaks about it."""
    _arch(kb, arch_text)
    client = client_factory(local_knowledge_dir=kb, work_seed_demo=False, quality_review_model_enabled=True)
    reply = {
        "category": "possible_contradiction",
        "statement": "Периодичность расходится.",
        "quotes": [
            {"document_id": "SEM-INT-002", "quote": DAILY},
            {"document_id": "SEM-ARCH-001", "quote": arch_quote},
        ],
    }
    service = client.app.state.container.quality_review  # type: ignore[attr-defined]
    service.provider = _Model(json.dumps({"findings": [reply]}, ensure_ascii=False))
    result = review(client, "SEM-INT-002", mode="ai")
    ai = [f for f in result["findings"] if f["origin"] == "ai"]
    assert len(ai) == 1, (result["findings"], result["model_rejected"])
    return ai[0], result


def _arch_quote(finding: dict[str, Any]) -> str:
    return str(next(e["quote"] for e in finding["evidence"] if e["document_id"] == "SEM-ARCH-001"))


@pytest.mark.parametrize(
    ("arch_text", "quote", "sentence"),
    [
        (
            "- Неверно, что набор\n  DATASET-DEMO обновляется по графику Б.",
            "DATASET-DEMO обновляется по графику Б",
            "Неверно, что набор DATASET-DEMO обновляется по графику Б.",
        ),
        (
            "Неверно, что витрина (см. DATASET-DEMO) обновляется по графику Б.",
            "DATASET-DEMO) обновляется по графику Б",
            "Неверно, что витрина (см. DATASET-DEMO) обновляется по графику Б.",
        ),
        (
            "Неверно, что витрина, т.е. набор DATASET-DEMO, обновляется по графику Б.",
            "набор DATASET-DEMO, обновляется по графику Б",
            "Неверно, что витрина, т.е. набор DATASET-DEMO, обновляется по графику Б.",
        ),
        (
            "It is not true that the feed, e.g. DATASET-DEMO, is refreshed on schedule B.",
            "DATASET-DEMO, is refreshed on schedule B",
            "It is not true that the feed, e.g. DATASET-DEMO, is refreshed on schedule B.",
        ),
        (  # the model quotes the Markdown line with its list marker: still located, still the whole sentence
            "- Неверно, что набор\n  DATASET-DEMO обновляется по графику Б.",
            "- Неверно, что набор DATASET-DEMO",
            "Неверно, что набор DATASET-DEMO обновляется по графику Б.",
        ),
    ],
    ids=["wrapped_list_item", "sm", "t_e", "e_g", "quote_with_list_marker"],
)
def test_def003_004_a_model_quote_inside_a_negated_sentence_is_vetoed_and_the_whole_sentence_shown(
    client_factory: Callable[..., TestClient], kb: Path, arch_text: str, quote: str, sentence: str
) -> None:
    finding, result = _model_finding(client_factory, kb, arch_text, quote)
    assert result["model_rejected"] == {}, result["model_rejected"]
    assert finding["evidence_state"] == "insufficient_evidence" and finding["severity"] == "suggestion"
    assert "отрицание" in finding["statement"]
    assert _arch_quote(finding) == sentence


def test_def004_a_model_quote_after_a_conditional_abbreviation_is_a_hypothesis(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    text = "Если витрина (см. DATASET-DEMO) недоступна, она обновляется по графику Б."
    finding, _ = _model_finding(client_factory, kb, text, "недоступна, она обновляется по графику Б")
    assert finding["hypothesis"] is True and finding["severity"] == "suggestion"
    assert _arch_quote(finding) == text


def test_def003_a_plain_wrapped_model_quote_is_verified_with_the_whole_sentence(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    finding, _ = _model_finding(
        client_factory,
        kb,
        "Набор DATASET-DEMO\n  обновляется по графику Б.",
        "DATASET-DEMO обновляется по графику Б",
    )
    assert (
        finding["evidence_state"] == "verified"
        and finding["severity"] == "warning"
        and not finding["hypothesis"]
    )
    assert _arch_quote(finding) == "Набор DATASET-DEMO обновляется по графику Б."


def test_def003_a_model_quote_across_two_list_items_is_not_found(
    client_factory: Callable[..., TestClient], kb: Path
) -> None:
    _arch(kb, "- Первый пункт списка про набор.\n- Второй пункт списка про набор.")
    client = client_factory(local_knowledge_dir=kb, work_seed_demo=False, quality_review_model_enabled=True)
    reply = {
        "category": "unclear_definition",
        "statement": "s",
        "quotes": [{"document_id": "SEM-ARCH-001", "quote": "Первый пункт списка про набор. Второй пункт"}],
    }
    service = client.app.state.container.quality_review  # type: ignore[attr-defined]
    service.provider = _Model(json.dumps({"findings": [reply]}, ensure_ascii=False))
    result = review(client, "SEM-INT-002", mode="ai")
    assert [f for f in result["findings"] if f["origin"] == "ai"] == []
    assert result["model_rejected"] == {"quote_not_found": 1}


# --- the segmenter itself -------------------------------------------------------------------------------------------------


def _sentences(body: str) -> list[tuple[str, int, str]]:
    from app.domain.sentences import SentenceIndex

    return [(s.text, s.line, s.kind) for s in SentenceIndex(body).sentences()]


def test_segmenter_joins_soft_wraps_and_list_item_continuations() -> None:
    assert _sentences("Неверно, что набор\nDATASET-AUD обновляется еженедельно.") == [
        ("Неверно, что набор DATASET-AUD обновляется еженедельно.", 1, "paragraph")
    ]
    assert _sentences("Неверно, что набор\r\nDATASET-AUD обновляется еженедельно.") == [
        ("Неверно, что набор DATASET-AUD обновляется еженедельно.", 1, "paragraph")
    ]
    body = "- Неверно, что набор\n  DATASET-AUD обновляется\nеженедельно.\n- Второй пункт.\n  1. Вложенный\n     пункт."
    assert _sentences(body) == [
        ("Неверно, что набор DATASET-AUD обновляется еженедельно.", 1, "list_item"),
        ("Второй пункт.", 4, "list_item"),
        ("Вложенный пункт.", 5, "list_item"),
    ]
    assert _sentences("Первое предложение. Второе\nпредложение.\n\n* пункт") == [
        ("Первое предложение.", 1, "paragraph"),
        ("Второе предложение.", 1, "paragraph"),
        ("пункт", 4, "list_item"),
    ]
    assert _sentences("Первое\nпредложение. Второе\n  предложение.") == [
        ("Первое предложение.", 1, "paragraph"),
        ("Второе предложение.", 2, "paragraph"),
    ]


def test_segmenter_never_joins_across_block_boundaries() -> None:
    assert _sentences("Строка один\n\nстрока два") == [
        ("Строка один", 1, "paragraph"),
        ("строка два", 3, "paragraph"),
    ]
    assert _sentences("Текст\n## Раздел\nтекст") == [
        ("Текст", 1, "paragraph"),
        ("## Раздел", 2, "heading"),
        ("текст", 3, "paragraph"),
    ]
    assert _sentences("Текст\n| a | b |\nтекст") == [
        ("Текст", 1, "paragraph"),
        ("| a | b |", 2, "table_row"),
        ("текст", 3, "paragraph"),
    ]
    assert _sentences("Текст\n```\nкод. Ещё код\n```\nтекст") == [
        ("Текст", 1, "paragraph"),
        ("текст", 5, "paragraph"),
    ]
    assert _sentences("Текст\n---\nтекст") == [("Текст", 1, "paragraph"), ("текст", 3, "paragraph")]
    assert _sentences("Текст\n> Неверно, что\n> набор обновляется.") == [
        ("Текст", 1, "paragraph"),
        ("Неверно, что набор обновляется.", 2, "quote"),
    ]
    assert _sentences("Текст\n<!-- комментарий -->\nтекст") == [
        ("Текст", 1, "paragraph"),
        ("<!-- комментарий -->", 2, "html"),
        ("текст", 3, "paragraph"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Никогда не считайте, что витрина (см. DATASET-AUD) обновляется еженедельно.",
        "Неверно, что витрина, т.е. DATASET-AUD, обновляется еженедельно.",
        "Неверно, что витрина, т. е. DATASET-AUD, обновляется еженедельно.",
        "Не утверждается, что отчёты, выгрузки и т.д. DATASET-AUD обновляются еженедельно.",
        "Не утверждается, что отчёты и т. п. DATASET-AUD обновляются еженедельно.",
        "См. Приложение 2 и рис. 3: набор обновляется еженедельно.",
        "Это так, напр. DATASET-AUD обновляется еженедельно.",
        "Требование ст. 5 и п. 3 ч. 2 соблюдено.",
        "Срок — 1 кв. 2026 года.",
        "It is not true that the feed, e.g. DATASET-AUD, is refreshed weekly.",
        "It is not true that the feed, i.e. DATASET-AUD, is refreshed weekly.",
        "It is not true that the feed, e. g. DATASET-AUD, is refreshed weekly.",
        "Reports, exports, etc. DATASET-AUD are not refreshed weekly.",
        "Ask Dr. Smith whether DATASET-AUD is refreshed weekly.",
        "See Fig. 2 and cf. Section 3 vs. Section 4.",
        "Сокращение см. ниже.",
        "Версия 3.2 вышла.",
    ],
)
def test_segmenter_does_not_end_a_sentence_after_an_abbreviation(text: str) -> None:
    assert _sentences(text) == [(text, 1, "paragraph")]


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        (
            "Отчёты, выгрузки и т.д. Набор DATASET-AUD обновляется еженедельно.",
            ["Отчёты, выгрузки и т.д.", "Набор DATASET-AUD обновляется еженедельно."],
        ),
        (
            "Reports, exports, etc. The feed is refreshed weekly.",
            ["Reports, exports, etc.", "The feed is refreshed weekly."],
        ),
        (
            "Данные передаются в модуль B. Затем модуль C читает их.",
            ["Данные передаются в модуль B.", "Затем модуль C читает их."],
        ),
        ("Первое! Второе? Третье… Четвёртое.", ["Первое!", "Второе?", "Третье…", "Четвёртое."]),
        ("Он сказал: «Да.» Затем ушёл.", ["Он сказал: «Да.»", "Затем ушёл."]),
        ("Версия вышла. 3 набора обновлены.", ["Версия вышла.", "3 набора обновлены."]),
        (
            "Набор обновляется еженедельно. См. [[SEM-INT-002]].",
            ["Набор обновляется еженедельно.", "См. [[SEM-INT-002]]."],
        ),
        ("Обновлено в 2024 г. Новый порядок действует.", ["Обновлено в 2024 г.", "Новый порядок действует."]),
    ],
)
def test_segmenter_still_ends_real_sentences(text: str, parts: list[str]) -> None:
    assert [s for s, _, _ in _sentences(text)] == parts


def test_locate_returns_the_whole_sentence_of_one_block() -> None:
    from app.domain.sentences import SentenceIndex

    index = SentenceIndex(
        "# Т\n\nВступление. Неверно, что набор\n  DATASET-AUD обновляется еженедельно. Дальше.\n\n"
        "- Пункт один про набор.\n- Пункт два про набор.\n\n| a | b |\n\n```\nкод внутри блока\n```\n"
    )
    found = index.locate("DATASET-AUD обновляется   еженедельно")
    assert found is not None
    assert (found.sentence.text, found.sentence.line, found.quote) == (
        "Неверно, что набор DATASET-AUD обновляется еженедельно.",
        3,
        "DATASET-AUD обновляется еженедельно",
    )
    two = index.locate("Вступление. Неверно, что набор")
    assert (
        two is not None
        and two.sentence.text == "Вступление. Неверно, что набор DATASET-AUD обновляется еженедельно."
    )
    marker = index.locate("- Пункт два про набор.")
    assert marker is not None and (marker.sentence.text, marker.sentence.line) == ("Пункт два про набор.", 7)
    row = index.locate("| a | b |")
    assert row is not None and row.sentence.kind == "table_row"
    assert index.locate("Пункт один про набор. Пункт два") is None  # two list items
    assert index.locate("еженедельно. Дальше. Пункт один") is None  # across a blank line
    assert index.locate("код внутри блока") is None  # code
    assert index.locate("# Т Вступление") is None  # a heading and the next paragraph


def test_segmenter_is_linear_on_large_texts() -> None:
    from app.domain.sentences import SentenceIndex

    one_line = " ".join(
        f"Набор DATASET-K{i} (см. п. {i}) обновляется ежедневно, т.е. каждый день." for i in range(5000)
    )
    many_lines = "\n".join(
        f"Синтетическая строка номер {i} с текстом, см. DATASET-K{i}." for i in range(5000)
    )
    started = time.perf_counter()
    assert len(list(SentenceIndex(one_line).sentences())) == 5000
    assert len(list(SentenceIndex(many_lines).sentences())) == 5000
    index = SentenceIndex(many_lines)
    assert all(index.locate(f"несуществующая цитата номер {i}") is None for i in range(80))
    assert time.perf_counter() - started < 3


# --- re-audit NEW-3: abbreviations outside the first list and a period inside brackets ----------------------------------

NEW3_NEGATED = [
    "Неверно, что модуль A (англ. Module A) еженедельно передаёт метаданные набора DATASET-DEMO в модуль B.",
    "Неверно, что за ок. Три часа модуль A еженедельно передаёт метаданные набора DATASET-DEMO в модуль B.",
    "Неверно, что для отд. Казначейства модуль A еженедельно передаёт метаданные набора DATASET-DEMO в модуль B.",
    "Неверно, что модуль A (см. табл. Сводка) еженедельно передаёт метаданные набора DATASET-DEMO в модуль B.",
    "It is not true that, per No. 5, module A weekly sends DATASET-DEMO metadata to module B.",
]


@pytest.mark.parametrize("text", NEW3_NEGATED)
def test_new3_a_negation_before_another_abbreviation_is_no_contradiction(qc: TestClient, text: str) -> None:
    result = review_proposal(qc, candidate(text))
    assert contradictions(result) == [], [own_quote(f) for f in contradictions(result)]


@pytest.mark.parametrize(
    "text",
    [
        "Неверно, что витрина (англ. Data Mart) RA-SET обновляется еженедельно.",
        "Неверно, что за ок. Три часа RA-SET обновляется еженедельно.",
        "Неверно, что для отд. Казначейства RA-SET обновляется еженедельно.",
        "It is not true that, per No. 5, RA-SET is updated weekly.",
        "Записано на с. 5 тома, ул. Синтетическая, обл. Демо.",
        "Примечание (не закрыто. Это часть той же скобки) продолжается.",
    ],
)
def test_new3_segmenter_keeps_these_as_one_sentence(text: str) -> None:
    assert _sentences(text) == [(text, 1, "paragraph")]


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("Это кит. Он плавает.", ["Это кит.", "Он плавает."]),
        ("Сделано и т. д. Набор обновлён.", ["Сделано и т. д.", "Набор обновлён."]),
        ("Сдано в 2026 г. Набор обновлён.", ["Сдано в 2026 г.", "Набор обновлён."]),
        (
            "Набор описан (см. раздел 2). Модуль A передаёт.",
            ["Набор описан (см. раздел 2).", "Модуль A передаёт."],
        ),
    ],
)
def test_new3_real_sentence_ends_are_kept(text: str, parts: list[str]) -> None:
    assert [s for s, _, _ in _sentences(text)] == parts


# --- re-audit #2 (0ed7b96): R2-01 (P2) a quadratic open-bracket check, R2-02 / R2-03 (P3) glued sentences ------------------


def test_r2_01_an_unclosed_bracket_keeps_the_segmenter_linear() -> None:
    """R2-01: one «(» that never closes made every later period rescan the paragraph — O(n²), ~74 s near the size limit.
    The bracket pairs are found once per text."""
    from app.domain.sentences import _sentence_spans

    for text in (
        "Набор RA-SET (примечание " + "Предложение номер один. " * 5000,
        "Set RA-SET (note " + "Ab cd. " * 20000,
        "Набор (" * 3000 + "Предложение номер один. " * 3000,  # many unclosed brackets
    ):
        started = time.perf_counter()
        spans = _sentence_spans(text)
        elapsed = time.perf_counter() - started
        assert len(spans) > 2000  # an unclosed bracket keeps nothing together
        assert elapsed < 1.0, elapsed


def test_r2_01_quality_review_cpu_runs_on_its_own_bounded_workers(
    qc: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rules run on the «skh-quality» workers, never on the default pool the repository reads through: many large
    reviews at once do not stall document reads (defence in depth, as the impact preview's workers, DEF-M12-005)."""
    import threading

    from app.services import quality_review

    names: list[str] = []
    original = quality_review._rules

    def recording(*args: Any, **kwargs: Any) -> Any:
        names.append(threading.current_thread().name)
        return original(*args, **kwargs)

    monkeypatch.setattr(quality_review, "_rules", recording)
    review_proposal(qc, CANDIDATE)
    assert names and all(name.startswith("skh-quality") for name in names), names
    assert quality_review.QUALITY_WORKERS == 2


@pytest.mark.parametrize(
    "text",
    [
        # R2-02: an unclosed «(» — the period after «3» ends the sentence: DATASET-DEMO gets no frequency
        "Набор DATASET-DEMO описан в приложении (раздел 3. Набор DATASET-OTHER обновляется еженедельно.",
        # R2-03: «я» is a word, not an abbreviation — the sentence ends after it
        "Владелец набора DATASET-DEMO — это я. Набор DATASET-OTHER обновляется еженедельно.",
    ],
    ids=["R2-02_unclosed_bracket", "R2-03_single_letter_word"],
)
def test_r2_02_03_a_glued_sentence_never_gives_one_identifier_anothers_frequency(
    qc: TestClient, text: str
) -> None:
    result = review_proposal(qc, candidate(text))
    assert contradictions(result) == [], [own_quote(f) for f in contradictions(result)]


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        (
            "Набор описан в приложении (раздел 3. Набор обновляется ежедневно.",
            ["Набор описан в приложении (раздел 3.", "Набор обновляется ежедневно."],
        ),
        ("Владелец набора — это я. Набор обновляется.", ["Владелец набора — это я.", "Набор обновляется."]),
        (  # a bracket closed only after 200+ characters is no aside: its periods end sentences
            "Примечание (" + "длинное синтетическое пояснение " * 8 + "конец. Набор обновлён) хвост.",
            ["Примечание (" + "длинное синтетическое пояснение " * 8 + "конец.", "Набор обновлён) хвост."],
        ),
    ],
    ids=["unclosed_bracket", "single_letter_word", "long_bracket"],
)
def test_r2_02_03_segmenter_ends_these_sentences(text: str, parts: list[str]) -> None:
    assert [s for s, _, _ in _sentences(text)] == parts


@pytest.mark.parametrize(
    "text",
    [
        "Витрина (англ. Data Mart. Синоним — киоск) обновляется ежедневно.",
        "Примечание (см. с. 5. Там же — пример) продолжается.",
        "Набор описан (см. п. 3 (подп. Б. Второй)) и обновлён.",  # nested, both closed
    ],
)
def test_r2_02_a_closed_short_bracket_still_keeps_its_periods(text: str) -> None:
    assert _sentences(text) == [(text, 1, "paragraph")]
