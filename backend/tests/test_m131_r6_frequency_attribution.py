"""M13.1 R6.1: M12 `frequency_mismatch/1` attributes a frequency to the SUBJECT of the statement, not to every identifier
the sentence names (the class of error fixed for the assistant's claims in M13.1-CLAIM-ATTRIBUTION).

The rule now shares `app/domain/attribution.py` with the M13 claims and the M10 relation rules: an identifier governed
by a relation word («вместо», «в отличие от», «согласно», «instead of» …) is a mention; a value belongs to the clause
that states it; several free identifiers that are not coordinated are an ambiguous subject — no claim, no finding. A
negation or a condition anywhere in the sentence still governs its claims, as before (DEF-M12-003/004), and every
finding still waits for a person's decision. Synthetic documents only."""

from __future__ import annotations

import hashlib

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.adapters.knowledge.records import build_record
from app.domain.models import DocumentRecord
from app.services import quality_review as qr
from tests.conftest import make_doc

REVIEWED = "DEMO-R6F-100"
LINKED = "DEMO-R6F-200"


def _record(doc_id: str, body: str, *, status: str = "approved", extra: str = "") -> DocumentRecord:
    built = build_record(
        make_doc(
            doc_id, title=f"Документ {doc_id}", status=status, body=f"# {doc_id}\n\n{body}\n", extra=extra
        ).encode(),
        path=f"docs/{doc_id}.md",
        source="local",
        source_uri_for="local://kb/{id}",
        revision=hashlib.sha256(body.encode()).hexdigest(),
        updated_at=None,
        is_demo=True,
        issues=[],
    )
    assert built is not None
    return built


def _review(mine: str, theirs: str) -> tuple[list[qr.QualityFinding], list[tuple[str, str]]]:
    """The rule on a reviewed draft that links one approved document."""
    reviewed = _record(REVIEWED, mine, status="draft", extra=f"related_ids: [{LINKED}]\n")
    linked = _record(LINKED, theirs)
    snapshot = KnowledgeSnapshot(version="v1", documents={r.id.lower(): r for r in (reviewed, linked)})
    return qr._frequency(snapshot, reviewed)


def _about(findings: list[qr.QualityFinding]) -> list[str]:
    """The subject each finding names («Периодичность для X расходится …»)."""
    return [f.statement.split("Периодичность для ", 1)[1].split(" ", 1)[0] for f in findings]


def _claimed(body: str) -> list[tuple[str, str]]:
    return [(c.subject, c.frequency) for c in qr._claims(_record(REVIEWED, body))]


# --- 1. one identifier, one frequency: unchanged ---------------------------------------------------------------------


def test_one_identifier_one_frequency_is_compared_as_before() -> None:
    findings, suppressed = _review("Набор SYN-A обновляется ежечасно.", "Набор SYN-A обновляется ежедневно.")
    assert _about(findings) == ["SYN-A"]
    finding = findings[0]
    assert finding.code == "frequency_mismatch" and finding.severity == "warning" and not finding.hypothesis
    assert [e.quote for e in finding.evidence] == [
        "Набор SYN-A обновляется ежечасно.",
        "Набор SYN-A обновляется ежедневно.",
    ]
    assert all(e.verified_quote for e in finding.evidence)
    # the person's decision is still the only way a finding is accepted or rejected
    assert finding.status == "pending_human_review" and finding.automatically_applied is False
    assert suppressed == []


# --- 2. two identifiers, the frequency belongs to the first only -----------------------------------------------------


def test_a_frequency_stated_for_the_first_identifier_is_not_given_to_the_second() -> None:
    mine = "Набор SYN-A обновляется ежечасно, а SYN-B хранит архив без расписания."
    assert _claimed(mine) == [("SYN-A", "hourly")]
    findings, _ = _review(mine, "Набор SYN-B обновляется ежедневно.")
    assert findings == []  # SYN-B: no frequency stated here, nothing to contradict


def test_the_only_identifier_of_the_sentence_keeps_a_value_stated_in_another_clause() -> None:
    """Unambiguous as before: one identifier in the sentence, the value in its second clause."""
    mine = "Набор SYN-A хранит историю, а обновляется ежечасно."
    assert _claimed(mine) == [("SYN-A", "hourly")]
    findings, _ = _review(mine, "Набор SYN-A обновляется ежедневно.")
    assert _about(findings) == ["SYN-A"]


# --- 3. two identifiers with different frequencies -------------------------------------------------------------------


def test_two_identifiers_with_their_own_frequencies_are_two_claims() -> None:
    mine = "Набор SYN-A обновляется ежечасно, а SYN-B — ежедневно."
    assert _claimed(mine) == [("SYN-A", "hourly"), ("SYN-B", "daily")]
    consistent, _ = _review(mine, "Набор SYN-A обновляется ежечасно. Набор SYN-B обновляется ежедневно.")
    assert consistent == []
    findings, _ = _review(mine, "Набор SYN-A обновляется ежечасно. Набор SYN-B обновляется еженедельно.")
    assert _about(findings) == ["SYN-B"]
    assert "здесь — «ежедневно»" in findings[0].statement and "«еженедельно»" in findings[0].statement


# --- 4. «A обновляется каждый час вместо B» ---------------------------------------------------------------------------


def test_the_identifier_after_instead_of_is_a_mention_not_a_subject() -> None:
    mine = "Набор SYN-A обновляется каждый час вместо SYN-B."
    assert _claimed(mine) == [("SYN-A", "hourly")]
    findings, _ = _review(mine, "Набор SYN-B обновляется ежедневно.")
    assert findings == []  # the frequency is SYN-A's; SYN-B is only named
    findings, _ = _review(mine, "Набор SYN-A обновляется ежедневно.")
    assert _about(findings) == ["SYN-A"]  # the real subject is still compared


def test_a_mention_in_the_linked_document_is_not_its_claim_either() -> None:
    theirs = "Набор SYN-C обновляется ежедневно вместо SYN-A; согласно SYN-D, так надёжнее."
    findings, _ = _review("Набор SYN-A обновляется ежечасно.", theirs)
    assert findings == []


def test_other_relation_words_govern_the_same_way() -> None:
    for sentence, subject in (
        ("Согласно SYN-X, набор SYN-A обновляется ежечасно.", "SYN-A"),
        ("Набор SYN-A, в отличие от SYN-X, обновляется ежечасно.", "SYN-A"),
        ("Набор SYN-A обновляется ежечасно и тем самым противоречит описанию SYN-X.", "SYN-A"),
        ("SYN-A is refreshed hourly instead of SYN-X.", "SYN-A"),
        ("Unlike SYN-X, SYN-A is refreshed hourly.", "SYN-A"),
    ):
        assert _claimed(sentence) == [(subject, "hourly")], sentence


# --- 5. a conditional statement --------------------------------------------------------------------------------------


def test_a_conditional_statement_is_a_hypothesis_about_its_subject_only() -> None:
    mine = "Если нагрузка вырастет, набор SYN-A может обновляться ежечасно вместо SYN-B."
    findings, _ = _review(mine, "Набор SYN-A обновляется ежедневно. Набор SYN-B обновляется ежедневно.")
    assert _about(findings) == ["SYN-A"]
    assert findings[0].hypothesis and findings[0].severity == "suggestion"
    assert findings[0].statement.startswith("Гипотеза")


# --- 6. a negated statement ------------------------------------------------------------------------------------------


def test_a_negated_statement_is_no_contradiction_and_counts_only_its_subject() -> None:
    mine = "Набор SYN-A не обновляется ежечасно вместо SYN-B."
    findings, suppressed = _review(
        mine, "Набор SYN-A обновляется ежедневно. Набор SYN-B обновляется ежедневно."
    )
    assert findings == []
    assert suppressed == [(LINKED, "syn-a")]  # SYN-B is not a negated claim — it is no claim at all


# --- 7. an ambiguous subject -----------------------------------------------------------------------------------------


def test_an_ambiguous_subject_gets_no_invented_attribution() -> None:
    mine = "Набор SYN-A обновляется ежечасно и передаёт данные в SYN-B."
    assert (
        _claimed(mine) == []
    )  # two free identifiers, not coordinated: which one is hourly is not stated plainly
    findings, suppressed = _review(
        mine, "Набор SYN-B обновляется ежедневно. Набор SYN-A обновляется ежедневно."
    )
    assert findings == [] and suppressed == []


def test_coordinated_identifiers_share_the_value_as_before() -> None:
    mine = "Наборы SYN-A и SYN-B обновляются ежечасно."
    assert _claimed(mine) == [("SYN-A", "hourly"), ("SYN-B", "hourly")]
    findings, _ = _review(mine, "Набор SYN-B обновляется ежедневно.")
    assert _about(findings) == ["SYN-B"]


# --- 8. several statements with independent subjects -----------------------------------------------------------------


def test_independent_statements_are_compared_each_with_its_own_subject() -> None:
    mine = "Набор SYN-A обновляется ежечасно; набор SYN-B обновляется ежедневно, в отличие от SYN-C."
    assert _claimed(mine) == [("SYN-A", "hourly"), ("SYN-B", "daily")]
    theirs = "Набор SYN-A обновляется ежечасно. Набор SYN-B обновляется еженедельно. Набор SYN-C обновляется ежемесячно."
    findings, _ = _review(mine, theirs)
    assert _about(findings) == ["SYN-B"]
    assert findings[0].evidence[0].quote == mine and findings[0].evidence[0].verified_quote


def test_a_reference_after_see_is_no_claim_of_the_referenced_identifier() -> None:
    """The two M12 DEF-004 inputs whose identifier stood after «см.»: the value is module A's; DATASET-DEMO is only the
    reference — before R6.1 it became a (negated / conditional) claim about DATASET-DEMO. The DEF-004 tests now keep
    «см.» before a claim whose subject is the identifier itself."""
    assert (
        _claimed("Неверно, что модуль A (см. DATASET-DEMO) еженедельно передаёт метаданные в модуль B.") == []
    )
    assert (
        _claimed("Если модуль A (см. DATASET-DEMO) доступен, он еженедельно передаёт метаданные в модуль B.")
        == []
    )


# --- review findings (bounded review after R6): ellipsis, relative clauses, a value next to a mention only ------------


def test_an_elliptical_second_frequency_leaves_the_sentence_without_a_claim() -> None:
    """«… ежечасно в будни, а ежедневно — в выходные»: the second value has no name of its own and may be the same
    subject's (ellipsis). Before R6.1 a sentence with two frequencies gave no claim; the clause split must not turn it
    into «SYN-A · ежечасно» and a false mismatch against a document saying «ежедневно»."""
    for mine in (
        "Набор SYN-A обновляется ежечасно в будни, а ежедневно — в выходные.",
        "Dataset SYN-A is refreshed hourly on weekdays, but daily on weekends.",
    ):
        findings, _ = _review(mine, "Набор SYN-A обновляется ежедневно.")
        assert findings == [], mine
        assert _claimed(mine) == [], mine


def test_a_relative_clause_does_not_give_the_antecedents_frequency_to_the_object() -> None:
    """«Набор SYN-A, который обновляется ежечасно, передаёт данные в SYN-B»: the value is SYN-A's (через «который»);
    SYN-B is an object. Two names across a relative clause are an ambiguous subject: no claim about SYN-B."""
    for mine in (
        "Набор SYN-A, который обновляется ежечасно, передаёт данные в SYN-B.",
        "Dataset SYN-A, which is refreshed hourly, feeds SYN-B.",
    ):
        findings, _ = _review(mine, "Набор SYN-B обновляется ежедневно.")
        assert findings == [], mine
        assert all(subject != "SYN-B" for subject, _ in _claimed(mine)), mine


def test_a_value_next_to_a_mention_only_is_not_given_to_a_name_of_another_clause() -> None:
    mine = "Согласно SYN-B, данные обновляются ежечасно; SYN-A хранит историю."
    findings, _ = _review(mine, "Набор SYN-A обновляется ежедневно.")
    assert findings == []
    assert _claimed(mine) == []


def test_a_relative_clause_about_the_only_name_still_gives_it_the_value() -> None:
    """Control: «Набор SYN-A, который хранит историю, обновляется ежечасно» names one identifier — it keeps the value."""
    mine = "Набор SYN-A, который хранит историю, обновляется ежечасно."
    assert _claimed(mine) == [("SYN-A", "hourly")]
    findings, _ = _review(mine, "Набор SYN-A обновляется ежедневно.")
    assert _about(findings) == ["SYN-A"]
