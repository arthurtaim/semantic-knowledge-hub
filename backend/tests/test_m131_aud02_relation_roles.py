"""AUD-02 (independent audit of M13.1, P2): the relation words of `app/domain/attribution.py` were too broad.

«по данным», every form of «замен…» / «replac…» and «see» governed the first identifier up to three words after them, so
an UNAMBIGUOUS single-identifier sentence lost its subject — «По данным мониторинга SYN-A обновляется ежечасно.» gave
`(None, hourly)` instead of `(SYN-A, hourly)` (M13 claims), no `frequency_mismatch` finding (M12) and no relation (M10).
That broke R6.1 «сохранить прежнее поведение на однозначных случаях».

The roles of a name in a clause are kept apart (owner's remediation task §2.2):
1. the subject of the statement — a free name;
2. the source of the information («согласно X», «по данным X», «according to X», «see X»): governed only as the direct
   complement of the source word, as the name of a document noun («согласно регламенту X») or when the source phrase
   is set off («По данным мониторинга X, …»);
3. the object of a comparison («вместо», «в отличие от», «instead of», «unlike», «противоречит» …) — governed;
4. a reference to a document («см. X», «cf. X», «ссылается на X») — governed;
5. the object of a relation («A заменяет B», «A replaces B», «A заменён на B») — only the VERB of replacing governs;
   the noun / adjective («замена», «заменённый», «replacement») does not;
6. an ambiguous subject — several free names that are not coordinated: no subject (M13 lists the candidates, M12 has
   no claim), never a guess. A name after a source phrase that is neither its direct complement, nor a document
   noun's name, nor set off is a source only when another name of the clause can be the subject («По данным
   мониторинга SYN-MON-001 набор SYN-A …»); alone it is the subject («По данным мониторинга SYN-A обновляется …»).
The original defect — every named identifier gets the value — stays fixed: a source named by a document noun or set
off by a comma is still a mention. Synthetic sentences only; the auditor's phrasings are used verbatim.
"""

from __future__ import annotations

import pytest

from app.orchestration.claims import claims_of
from tests.test_m131_claim_attribution import _rule_triples
from tests.test_m131_r6_frequency_attribution import _about, _claimed, _review


def _subjects(text: str) -> list[tuple[str | None, str, bool, bool]]:
    return [(c.subject, c.value, c.negated, c.conditional) for c in claims_of(text)]


def _roles(text: str) -> list[tuple[str | None, tuple[str, ...], tuple[str, ...]]]:
    return [(c.subject, c.candidates, c.mentions) for c in claims_of(text)]


# --- 1. one identifier that IS the subject: the auditor's AUD-02 phrasings ------------------------------------------
AUD02_M13 = [
    ("По данным мониторинга SYN-A обновляется ежечасно.", "SYN-A", "hourly"),
    ("После замены источника SYN-A обновляется ежедневно.", "SYN-A", "daily"),
    ("Заменённый набор SYN-A обновляется ежедневно.", "SYN-A", "daily"),
    ("The replacement feed SYN-A is refreshed hourly.", "SYN-A", "hourly"),
    # «see» as a verb, not the reference «see X»
    ("Operators see SYN-A refreshed hourly on the dashboard.", "SYN-A", "hourly"),
    # «как и в» before a common noun: the name after it is the subject
    ("Как и в прошлом релизе SYN-A обновляется ежечасно.", "SYN-A", "hourly"),
    ("Согласно расписанию SYN-A обновляется ежечасно.", "SYN-A", "hourly"),
]


@pytest.mark.parametrize(("text", "subject", "value"), AUD02_M13)
def test_m13_a_single_identifier_after_a_source_or_replacement_word_is_the_subject(
    text: str, subject: str, value: str
) -> None:
    assert _subjects(text) == [(subject, value, False, False)]


AUD02_M12 = [
    ("По данным мониторинга DEMO-INT-001 обновляется ежечасно.", [("DEMO-INT-001", "hourly")]),
    ("Заменённый набор DEMO-INT-001 обновляется ежедневно.", [("DEMO-INT-001", "daily")]),
    ("После замены источника DEMO-INT-001 обновляется ежедневно.", [("DEMO-INT-001", "daily")]),
    ("DEMO-INT-001 обновляется ежечасно.", [("DEMO-INT-001", "hourly")]),
]


@pytest.mark.parametrize(("text", "claims"), AUD02_M12)
def test_m12_a_single_identifier_after_a_source_or_replacement_word_keeps_its_claim(
    text: str, claims: list[tuple[str, str]]
) -> None:
    assert _claimed(text) == claims


def test_m12_the_restored_claim_is_compared_again() -> None:
    findings, _ = _review(
        "По данным мониторинга SYN-A обновляется ежечасно.", "Набор SYN-A обновляется ежедневно."
    )
    assert _about(findings) == ["SYN-A"]


AUD02_M10 = [
    "По данным мониторинга интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
    "После замены интеграция INT-RELM-DEMO пишет в датасет DATASET-RELM-DEMO.",
    "Интеграция INT-RELM-DEMO пишет в заменённый датасет DATASET-RELM-DEMO.",
    "Integration INT-RELM-DEMO writes into the replacement dataset DATASET-RELM-DEMO.",
    "Integration INT-RELM-DEMO (see below) writes into dataset DATASET-RELM-DEMO.",
]


@pytest.mark.parametrize("text", AUD02_M10)
def test_m10_a_relation_after_a_source_or_replacement_word_is_found(text: str) -> None:
    assert _rule_triples(text) == {("INT-RELM-DEMO", "writes_to", "DATASET-RELM-DEMO")}


# --- 2. one identifier that is the SOURCE, not the subject: still a mention (the original defect stays fixed) -------
SOURCES = [
    ("Согласно SYN-REG-001, данные обновляются ежечасно.", "SYN-REG-001"),
    ("Согласно регламенту SYN-REG-001 данные обновляются ежечасно.", "SYN-REG-001"),
    ("По данным SYN-MON-001 выгрузка выполняется ежечасно.", "SYN-MON-001"),
    ("По данным мониторинга SYN-MON-001, выгрузка выполняется ежечасно.", "SYN-MON-001"),
    ("According to SYN-REG-001, the feed is refreshed hourly.", "SYN-REG-001"),
    ("According to the runbook SYN-RUN-001 the feed is refreshed hourly.", "SYN-RUN-001"),
    ("Выгрузка выполняется ежечасно, как описано в документе SYN-DOC-001.", "SYN-DOC-001"),
    ("The feed is refreshed hourly (see SYN-RUN-001).", "SYN-RUN-001"),
    ("Выгрузка выполняется ежечасно (см. SYN-RUN-001).", "SYN-RUN-001"),
    ("Согласно [[SYN-REG-001]], данные обновляются ежечасно.", "SYN-REG-001"),
]


@pytest.mark.parametrize(("text", "source"), SOURCES)
def test_m13_a_source_named_by_the_sentence_is_a_mention_never_the_subject(text: str, source: str) -> None:
    assert _roles(text) == [(None, (), (source,))]


@pytest.mark.parametrize(("text", "source"), SOURCES)
def test_m12_a_source_named_by_the_sentence_gives_no_claim(text: str, source: str) -> None:
    assert _claimed(text) == [], source


# --- 3. two identifiers: subject + compared / replaced / source object ------------------------------------------------
PAIRS = [
    ("Набор SYN-A обновляется ежечасно в отличие от SYN-B.", "SYN-B"),
    ("Набор SYN-A обновляется ежечасно вместо SYN-B.", "SYN-B"),
    ("SYN-A заменяет SYN-B и обновляется ежечасно.", "SYN-B"),
    ("SYN-A replaces SYN-B and is refreshed hourly.", "SYN-B"),
    ("SYN-A, заменивший SYN-B, обновляется ежечасно.", "SYN-B"),
    ("SYN-A заменён на SYN-B и обновляется ежечасно.", "SYN-B"),
    ("Согласно SYN-B, SYN-A обновляется ежечасно.", "SYN-B"),
    ("Согласно регламенту SYN-B набор SYN-A обновляется ежечасно.", "SYN-B"),
    ("По данным мониторинга SYN-B, набор SYN-A обновляется ежечасно.", "SYN-B"),
    ("According to SYN-B, SYN-A is refreshed hourly.", "SYN-B"),
    ("SYN-A is refreshed hourly, see SYN-B.", "SYN-B"),
    ("See SYN-B: SYN-A is refreshed hourly.", "SYN-B"),
    ("SYN-A is refreshed hourly (see also SYN-B).", "SYN-B"),
    ("[[SYN-A]] обновляется ежечасно вместо [[SYN-B]].", "SYN-B"),
]


@pytest.mark.parametrize(("text", "other"), PAIRS)
def test_m13_the_subject_keeps_the_value_and_the_other_name_is_a_mention(text: str, other: str) -> None:
    assert _roles(text) == [("SYN-A", (), (other,))]


@pytest.mark.parametrize(("text", "other"), PAIRS)
def test_m12_only_the_subject_is_claimed(text: str, other: str) -> None:
    assert _claimed(text) == [("SYN-A", "hourly")], other


# --- 4. negation, condition, ambiguity, independent clauses, WikiLink ---------------------------------------------
def test_a_negated_sentence_after_a_source_word_keeps_its_subject_and_negation() -> None:
    assert _subjects("Неверно, что по данным мониторинга SYN-A обновляется ежечасно.") == [
        ("SYN-A", "hourly", True, False)
    ]


def test_a_conditional_sentence_after_a_source_word_keeps_its_subject_and_condition() -> None:
    assert _subjects("Если нагрузка вырастет, по данным мониторинга SYN-A будет обновляться ежечасно.") == [
        ("SYN-A", "hourly", False, True)
    ]


def test_a_source_apposition_before_another_subject_is_a_mention() -> None:
    """«По данным мониторинга SYN-MON-001 набор SYN-A …»: the name after the source phrase is its apposition when
    another name of the clause can be the subject — as on 343a881 (control: unchanged by the narrowing)."""
    text = "По данным мониторинга SYN-MON-001 набор SYN-A обновляется ежечасно."
    assert _roles(text) == [("SYN-A", (), ("SYN-MON-001",))]
    assert _claimed(text) == [("SYN-A", "hourly")]


def test_two_free_names_that_are_not_coordinated_are_an_ambiguous_subject_not_a_guess() -> None:
    """No relation word governs either name and they are not a coordinated list: the subject is not chosen — the claim
    keeps both as candidates (M13) and gives no finding (M12)."""
    text = "В отчёте SYN-A и в регламенте SYN-B выгрузка выполняется ежечасно."
    assert _roles(text) == [(None, ("SYN-A", "SYN-B"), ())]
    assert _claimed(text) == []


def test_independent_clauses_keep_their_own_subjects() -> None:
    text = "По данным мониторинга SYN-A обновляется ежечасно, а SYN-B заменяет SYN-C и обновляется ежедневно."
    assert [(c.subject, c.value, c.mentions) for c in claims_of(text)] == [
        ("SYN-A", "hourly", ()),
        ("SYN-B", "daily", ("SYN-C",)),
    ]
    assert _claimed(text) == [("SYN-A", "hourly"), ("SYN-B", "daily")]


@pytest.mark.parametrize(
    ("plain", "linked"),
    [
        (
            "По данным мониторинга SYN-A обновляется ежечасно.",
            "По данным мониторинга [[SYN-A]] обновляется ежечасно.",
        ),
        (
            "Согласно SYN-REG-001, данные обновляются ежечасно.",
            "Согласно [[SYN-REG-001]], данные обновляются ежечасно.",
        ),
        (
            "SYN-A заменяет SYN-B и обновляется ежечасно.",
            "[[SYN-A]] заменяет [[SYN-B]] и обновляется ежечасно.",
        ),
    ],
)
def test_a_wikilink_plays_the_same_role_as_the_plain_identifier(plain: str, linked: str) -> None:
    assert _roles(plain) == _roles(linked)
    assert _claimed(plain) == _claimed(linked)


# --- 5. M10: the replaced / compared / source name is still no endpoint ---------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "Интеграция INT-A-DEMO заменяет INT-B-DEMO и пишет в датасет DATASET-A-DEMO.",
        "Integration INT-A-DEMO replaces INT-B-DEMO and writes into dataset DATASET-A-DEMO.",
        "Согласно описанию SYS-B-DEMO интеграция INT-A-DEMO пишет в датасет DATASET-A-DEMO.",
        "По данным SYS-B-DEMO интеграция INT-A-DEMO пишет в датасет DATASET-A-DEMO.",
    ],
)
def test_m10_a_replaced_or_source_name_is_no_endpoint(text: str) -> None:
    assert _rule_triples(text) == {("INT-A-DEMO", "writes_to", "DATASET-A-DEMO")}
