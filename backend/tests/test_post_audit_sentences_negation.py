"""Post-audit (re-audit of 4e5336c, R-5 / R-2): one sentence splitter and one negation rule for M10 rules, the M10
model-quote check, M9 declaration quotes and M9 contradiction detection (docs/RELATIONSHIP_DISCOVERY.md,
docs/ENTITY_GRAPH.md).

* DEF-27 / O-12: a sentence also ends at «.)», «."», «.»», «?)», «!»», «…» and «...» — a quote or a rules hypothesis
  never spans two sentences through a closing bracket / quotation mark or an ellipsis.
* O-12 / DEF-16: a negation outside the verb list («is not writing», «is not written by», «stopped writing», «перестал
  писать», «прекратил загружать») never yields a verified relation or an explicit candidate.
* DEF-16: the graph sees a denial in the passive («X is not applied to Y»), in the Russian word order with the predicate
  after both names («К Y правило X не применяется») and in a table row.
Phrasings are adapted from the re-audit's fresh-agent tests (work/indep_m9m10, tests/reaudit). Synthetic text only."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from app.adapters.ai.base import RelationDiscoveryRequest
from app.services.entity_graph import EntityGraph, build_entity_graph
from app.services.relationship_discovery.extract import (
    Extraction,
    Registry,
    SourceText,
    _sentences,
    extract_model,
    extract_rules,
)
from tests.test_entity_graph import record, snapshot


# --- helpers ----------------------------------------------------------------------------------------------------------
class _Model:
    supports_relationship_discovery = True

    def __init__(self, reply: dict[str, object]) -> None:
        self.reply = reply

    async def discover_relations(self, request: RelationDiscoveryRequest) -> str:
        return json.dumps(self.reply, ensure_ascii=False)


def _kind(label: str) -> str:
    for prefix, kind in (
        ("INT-", "integration"),
        ("DATASET-", "dataset"),
        ("RULE-", "constraint"),
        ("SYS-", "system"),
    ):
        if label.startswith(prefix):
            return kind
    return "dataset"


def _source(body: str) -> SourceText:
    return SourceText("DEMO-PT-1", "rev-1", "approved", "PT", f"# Пример\n\n{body}\n")


def rules(body: str) -> Extraction:
    return extract_rules(_source(body), Registry())


def model(body: str, subject: str, predicate: str, obj: str, quote: str) -> Extraction:
    reply = {
        "relations": [
            {
                "subject": subject,
                "subject_kind": _kind(subject),
                "predicate": predicate,
                "object": obj,
                "object_kind": _kind(obj),
                "confidence": 0.9,
                "quote": quote,
            }
        ]
    }
    return asyncio.run(extract_model(_source(body), Registry(), _Model(reply)))


def found(result: Extraction) -> set[tuple[str, str, str]]:
    return {(c.subject.label, c.predicate, c.object.label) for c in result.candidates}


def denied(result: Extraction) -> set[tuple[str, str, str]]:
    return {(n.subject.label, n.predicate, n.object.label) for n in result.negatives}


def split(text: str) -> list[str]:
    return [text[a:b] for a, b in _sentences(text)]


# --- 1. one sentence splitter -----------------------------------------------------------------------------------------
BOUNDARIES = {
    "period_paren": (
        "(INT-HR-FEED writes reports.) DATASET-LEDGER keeps the history.",
        "(INT-HR-FEED writes reports.)",
    ),
    "period_quote": (
        'He said "INT-HR-FEED writes reports." DATASET-LEDGER keeps the history.',
        'He said "INT-HR-FEED writes reports."',
    ),
    "period_guillemet": (
        "Он сказал «INT-HR-FEED пишет отчёты.» DATASET-LEDGER хранит историю.",
        "Он сказал «INT-HR-FEED пишет отчёты.»",
    ),
    "question_paren": (
        "(Does INT-HR-FEED write reports?) DATASET-LEDGER keeps the history.",
        "(Does INT-HR-FEED write reports?)",
    ),
    "exclamation_guillemet": (
        "«INT-HR-FEED пишет отчёты!» DATASET-LEDGER хранит историю.",
        "«INT-HR-FEED пишет отчёты!»",
    ),
    "ellipsis_char": (
        "INT-HR-FEED записывает отчёты… DATASET-LEDGER хранит историю.",
        "INT-HR-FEED записывает отчёты…",
    ),
    "three_dots": (
        "INT-HR-FEED записывает отчёты... DATASET-LEDGER хранит историю.",
        "INT-HR-FEED записывает отчёты...",
    ),
    "curly_quote": (
        "He said “INT-HR-FEED writes reports.” DATASET-LEDGER keeps the history.",
        "He said “INT-HR-FEED writes reports.”",
    ),
    "bold_after_period": (
        "**INT-HR-FEED writes reports.** DATASET-LEDGER keeps the history.",
        "**INT-HR-FEED writes reports.**",
    ),
}


@pytest.mark.parametrize("case", sorted(BOUNDARIES))
def test_a_closer_after_terminal_punctuation_or_an_ellipsis_ends_the_sentence(case: str) -> None:
    text, first = BOUNDARIES[case]
    parts = split(text)
    assert parts[0] == first and len(parts) == 2, parts


@pytest.mark.parametrize(
    "text",
    [
        "INT-HR-FEED (see below) writes into DATASET-LEDGER.",
        "The pattern `ACC_.*` applies to DATASET-LEDGER.",
        "INT-HR-FEED v1.2 writes into DATASET-LEDGER.",
        "INT-HR-FEED writes reports\ninto DATASET-LEDGER every night.",
    ],
)
def test_a_bracket_a_regex_a_version_or_a_wrapped_line_does_not_end_the_sentence(text: str) -> None:
    assert split(text) == [text]


# --- 1a. the rules path never pairs names across those boundaries ---------------------------------------------------
@pytest.mark.parametrize("case", sorted(BOUNDARIES))
def test_rules_do_not_pair_names_across_a_closer_or_an_ellipsis(case: str) -> None:
    text, _ = BOUNDARIES[case]
    assert not {t for t in found(rules(text)) if t[2] == "DATASET-LEDGER"}, text


def test_rules_still_find_a_relation_inside_one_sentence() -> None:
    assert found(rules("(INT-HR-FEED writes reports into DATASET-LEDGER.) Then it stops.")) == {
        ("INT-HR-FEED", "writes_to", "DATASET-LEDGER")
    }


# --- 1b. the model path drops a quote glued across those boundaries --------------------------------------------------
MODEL_CROSS = {
    "period_paren": (
        "(INT-RA-HR writes reports.) DATASET-RA-LEDGER is owned by another team.",
        "INT-RA-HR writes reports.) DATASET-RA-LEDGER",
    ),
    "period_quote": (
        'He said "INT-RA-HR writes reports." DATASET-RA-LEDGER is owned by another team.',
        'INT-RA-HR writes reports." DATASET-RA-LEDGER',
    ),
    "ellipsis_char": (
        "INT-RA-HR writes reports… DATASET-RA-LEDGER is owned by another team.",
        "INT-RA-HR writes reports… DATASET-RA-LEDGER",
    ),
    "period_guillemet": (
        "Он сказал «INT-RA-HR пишет отчёты.» DATASET-RA-LEDGER ведёт другая команда.",
        "INT-RA-HR пишет отчёты.» DATASET-RA-LEDGER",
    ),
    "question_paren": (
        "(Does INT-RA-HR write reports?) DATASET-RA-LEDGER is owned by another team.",
        "INT-RA-HR write reports?) DATASET-RA-LEDGER",
    ),
    "exclamation_guillemet": (
        "«INT-RA-HR пишет отчёты!» DATASET-RA-LEDGER ведёт другая команда.",
        "INT-RA-HR пишет отчёты!» DATASET-RA-LEDGER",
    ),
}


@pytest.mark.parametrize("case", sorted(MODEL_CROSS))
def test_model_quote_across_a_closer_or_an_ellipsis_is_dropped(case: str) -> None:
    body, quote = MODEL_CROSS[case]
    result = model(body, "INT-RA-HR", "writes_to", "DATASET-RA-LEDGER", quote)
    assert result.candidates == [], [c.excerpt for c in result.candidates]
    assert [u.reason for u in result.unsupported] == ["crosses_sentence"]


def test_model_quote_inside_one_bracketed_sentence_is_kept() -> None:
    body = "(INT-RA-HR writes reports into DATASET-RA-LEDGER.) Another team reads them."
    result = model(
        body, "INT-RA-HR", "writes_to", "DATASET-RA-LEDGER", "INT-RA-HR writes reports into DATASET-RA-LEDGER"
    )
    assert found(result) == {("INT-RA-HR", "writes_to", "DATASET-RA-LEDGER")}


# --- 1c. M9 declaration quotes ---------------------------------------------------------------------------------------
ENTS = (
    "entities:\n"
    "  - key: INT-HR-FEED\n    kind: integration\n    name: Поток HR\n"
    "  - key: DATASET-LEDGER\n    kind: dataset\n    name: Книга учёта\n"
)
REL_ID = "rel:ent:integration:INT-HR-FEED>writes_to>ent:dataset:DATASET-LEDGER"


def declared(body: str, quote: str, predicate: str = "writes_to") -> EntityGraph:
    extra = (
        ENTS
        + "entity_relations:\n"
        + f"  - subject: INT-HR-FEED\n    predicate: {predicate}\n    object: DATASET-LEDGER\n"
        + "    quote: '"
        + quote.replace("'", "''")
        + "'\n"
    )
    return build_entity_graph(snapshot(record("DEMO-PT-M9", extra, f"# HR\n\n{body}\n")), "g1")


def summary(graph: EntityGraph) -> dict[str, Any]:
    rel = next((r for r in graph.relations if r.id == REL_ID), None)
    return {
        "relation": None if rel is None else (rel.status, [e.excerpt for e in rel.evidence]),
        "diags": {(d.code, d.severity) for d in graph.diagnostics},
    }


M9_CROSS = {
    "closing_quote_after_period": (
        'The owner said "INT-HR-FEED writes reports." DATASET-LEDGER keeps the history of operations.',
        "INT-HR-FEED writes reports. DATASET-LEDGER",
    ),
    "closing_paren_after_period": (
        "(INT-HR-FEED writes reports.) DATASET-LEDGER keeps the history of operations.",
        "INT-HR-FEED writes reports. DATASET-LEDGER",
    ),
    "ellipsis_char": (
        "INT-HR-FEED записывает отчёты… DATASET-LEDGER хранит историю операций.",
        "INT-HR-FEED записывает отчёты DATASET-LEDGER",
    ),
    "guillemet_after_period": (
        "Владелец сказал: «INT-HR-FEED записывает отчёты.» DATASET-LEDGER хранит историю операций.",
        "INT-HR-FEED записывает отчёты. DATASET-LEDGER",
    ),
    "question_paren": (
        "(Does INT-HR-FEED write reports?) DATASET-LEDGER keeps the history of operations.",
        "INT-HR-FEED write reports DATASET-LEDGER",
    ),
    "three_dots": (
        "INT-HR-FEED записывает отчёты... DATASET-LEDGER хранит историю операций.",
        "INT-HR-FEED записывает отчёты DATASET-LEDGER",
    ),
}


@pytest.mark.parametrize("case", sorted(M9_CROSS))
def test_m9_quote_across_a_closer_or_an_ellipsis_is_a_warning_without_evidence(case: str) -> None:
    body, quote = M9_CROSS[case]
    s = summary(declared(body, quote))
    assert s["relation"] == ("verified", [None]), s
    assert ("entity_quote_crosses_sentence", "warning") in s["diags"], s


# --- 2. negation outside the verb list -------------------------------------------------------------------------------
M9_NEGATED = {
    "gerund_is_not_writing": "INT-HR-FEED is not writing into DATASET-LEDGER",
    "passive_is_not_written": "DATASET-LEDGER is not written by INT-HR-FEED",
    "passive_is_not_loaded": "DATASET-LEDGER is not loaded by INT-HR-FEED any more",
    "stopped_writing": "INT-HR-FEED stopped writing into DATASET-LEDGER",
    "has_stopped_loading": "INT-HR-FEED has stopped loading data into DATASET-LEDGER",
    "ceased_to_write": "INT-HR-FEED ceased to write into DATASET-LEDGER",
    "ru_perestal": "INT-HR-FEED перестал писать в DATASET-LEDGER",
    "ru_perestala": "Интеграция INT-HR-FEED перестала загружать данные в DATASET-LEDGER",
    "ru_prekratil": "INT-HR-FEED прекратил выгрузку в DATASET-LEDGER",
    "ru_bolshe_ne": "INT-HR-FEED больше не пишет в DATASET-LEDGER",
    "ru_passive_ne_zapisyvayutsya": "В DATASET-LEDGER данные INT-HR-FEED не записываются",
    "positive_then_negated_gerund": "INT-HR-FEED writes reports and is not writing into DATASET-LEDGER",
}


@pytest.mark.parametrize("case", sorted(M9_NEGATED))
def test_m9_a_negating_quote_outside_the_verb_list_projects_no_edge(case: str) -> None:
    sentence = M9_NEGATED[case]
    s = summary(declared(f"{sentence}.", sentence))
    assert s["relation"] is None, s
    assert ("entity_quote_negated", "error") in s["diags"], s


def test_m9_a_verbless_quote_of_a_denial_is_judged_by_its_sentence() -> None:
    """Was documented as «not judged» (audit probe): the quote names only the object, its sentence denies the relation
    between the two declared names — a negated statement never becomes a verified fact."""
    s = summary(declared("INT-HR-FEED does not write into DATASET-LEDGER.", "into DATASET-LEDGER"))
    assert s["relation"] is None and ("entity_quote_negated", "error") in s["diags"], s


@pytest.mark.parametrize(
    ("body", "quote"),
    [
        (
            "INT-HR-FEED writes into DATASET-LEDGER but does not read from it.",
            "INT-HR-FEED writes into DATASET-LEDGER",
        ),
        (
            "INT-HR-FEED writes not only to DATASET-LEDGER but also to the archive.",
            "INT-HR-FEED writes not only to DATASET-LEDGER",
        ),
        (
            "INT-HR-FEED записывает не только итоги в DATASET-LEDGER.",
            "INT-HR-FEED записывает не только итоги в DATASET-LEDGER",
        ),
        (
            "INT-HR-FEED stops at 06:00 and then writes into DATASET-LEDGER.",
            "INT-HR-FEED stops at 06:00 and then writes into DATASET-LEDGER",
        ),
        ("INT-HR-FEED feeds DATASET-LEDGER, which is not public.", "INT-HR-FEED feeds DATASET-LEDGER"),
        (
            "INT-HR-FEED writes data that is not encrypted into DATASET-LEDGER.",
            "INT-HR-FEED writes data that is not encrypted into DATASET-LEDGER",
        ),
        (
            "Источник — не CRM, а поток INT-HR-FEED; получатель — DATASET-LEDGER.",
            "получатель — DATASET-LEDGER",
        ),
        (
            "INT-HR-FEED записывает отчёты в DATASET-LEDGER каждую ночь.",
            "INT-HR-FEED записывает отчёты в DATASET-LEDGER",
        ),
    ],
)
def test_m9_a_positive_quote_stays_verified(body: str, quote: str) -> None:
    s = summary(declared(body, quote))
    assert s["relation"] is not None and s["relation"][0] == "verified", s
    assert ("entity_quote_negated", "error") not in s["diags"], s


@pytest.mark.parametrize(
    "body",
    [
        "INT-HR-FEED перестал записывать данные в DATASET-LEDGER.",
        "INT-HR-FEED перестали загружать в DATASET-LEDGER.",
        "INT-HR-FEED прекратил загружать данные в DATASET-LEDGER.",
        "INT-HR-FEED ceased to write into DATASET-LEDGER.",
        "INT-HR-FEED stopped to load data into DATASET-LEDGER.",
        "INT-HR-FEED writes reports and is not writing into DATASET-LEDGER.",
        "INT-HR-FEED writes into DATASET-OLD, not into DATASET-LEDGER.",
    ],
)
def test_m10_rules_read_a_cessation_or_a_negated_later_form_as_negative_evidence(body: str) -> None:
    result = rules(body)
    triple = ("INT-HR-FEED", "writes_to", "DATASET-LEDGER")
    assert triple not in found(result), body
    assert triple in denied(result), body


def test_m10_rules_keep_the_positive_object_next_to_a_denied_one() -> None:
    result = rules("INT-HR-FEED writes into DATASET-OLD, not into DATASET-LEDGER.")
    assert ("INT-HR-FEED", "writes_to", "DATASET-OLD") in found(result)


@pytest.mark.parametrize(
    "body",
    [
        "INT-HR-FEED перестал записывать данные в DATASET-LEDGER.",
        "INT-HR-FEED прекратил загружать данные в DATASET-LEDGER.",
        "INT-HR-FEED ceased to write into DATASET-LEDGER.",
        "INT-HR-FEED writes reports and is not writing into DATASET-LEDGER.",
    ],
)
def test_m10_model_quote_with_a_cessation_or_a_negated_later_form_is_dropped(body: str) -> None:
    result = model(body, "INT-HR-FEED", "writes_to", "DATASET-LEDGER", body.rstrip("."))
    assert result.candidates == [], [c.excerpt for c in result.candidates]
    assert [u.reason for u in result.unsupported] == ["negated"]


# --- 3. M9 contradiction detection -----------------------------------------------------------------------------------
REG = (
    "entities:\n"
    "  - key: RULE-FQ-DAILY\n    kind: constraint\n    name: Ежедневное обновление FQ\n"
    "  - key: DATASET-FQ\n    kind: dataset\n    name: Частотный датасет FQ\n"
    "  - key: INT-FQ-FEED\n    kind: integration\n    name: Поток FQ\n"
    "entity_relations:\n"
    "  - subject: RULE-FQ-DAILY\n    predicate: applies_to\n    object: DATASET-FQ\n"
    '    quote: "RULE-FQ-DAILY applies to DATASET-FQ"\n'
    "  - subject: INT-FQ-FEED\n    predicate: writes_to\n    object: DATASET-FQ\n"
    '    quote: "INT-FQ-FEED writes into DATASET-FQ"\n'
)
REG_BODY = "# Правило FQ\n\nRULE-FQ-DAILY applies to DATASET-FQ every day at 06:00. INT-FQ-FEED writes into DATASET-FQ.\n"
APPLIES = "rel:ent:constraint:RULE-FQ-DAILY>applies_to>ent:dataset:DATASET-FQ"
WRITES = "rel:ent:integration:INT-FQ-FEED>writes_to>ent:dataset:DATASET-FQ"


def contradicted(text: str) -> set[str]:
    graph = build_entity_graph(
        snapshot(record("DEMO-PT-A", REG, REG_BODY), record("DEMO-PT-B", "", f"# Неделя\n\n{text}\n")), "g1"
    )
    assert {r.id: r.status for r in graph.relations} == {APPLIES: "verified", WRITES: "verified"}
    return {
        str(d.label)
        for d in graph.diagnostics
        if d.code == "entity_relation_contradicted" and d.document_id == "DEMO-PT-B"
    }


@pytest.mark.parametrize(
    "text",
    [
        "RULE-FQ-DAILY is not applied to DATASET-FQ.",
        "К DATASET-FQ правило RULE-FQ-DAILY не применяется.",
        "| Правило | Датасет | Применяется |\n|---|---|---|\n| RULE-FQ-DAILY | DATASET-FQ | не применяется к нему |",
        "RULE-FQ-DAILY перестало применяться к DATASET-FQ.",
    ],
)
def test_graph_flags_a_passive_a_predicate_after_the_names_and_a_table_row(text: str) -> None:
    assert contradicted(text) == {APPLIES}, text


@pytest.mark.parametrize(
    "text",
    [
        "DATASET-FQ is not written by INT-FQ-FEED any more.",
        "INT-FQ-FEED stopped writing into DATASET-FQ.",
        "INT-FQ-FEED перестал писать в DATASET-FQ.",
    ],
)
def test_graph_flags_a_denial_outside_the_verb_list(text: str) -> None:
    assert contradicted(text) == {WRITES}, text


@pytest.mark.parametrize(
    "text",
    [
        "RULE-FQ-DAILY is applied to DATASET-FQ every day.",
        "К DATASET-FQ правило RULE-FQ-DAILY применяется ежедневно.",
        "INT-FQ-FEED is not reading from DATASET-FQ.",  # another predicate is denied
        "INT-FQ-FEED writes into DATASET-FQ, which is not stored elsewhere.",
        "| Поток | Датасет | Примечание |\n|---|---|---|\n| INT-FQ-FEED | DATASET-FQ | не путать с INT-OLD-FEED |",
    ],
)
def test_graph_does_not_flag_a_positive_or_another_predicate(text: str) -> None:
    assert contradicted(text) == set(), text


@pytest.mark.parametrize(
    "text",
    [
        # the synthetic corpus row that a predicate-less reading flagged (fixtures DEMO-SRC-011): a bound, not a denial
        "| `DQ-COMP-001` | полнота | для DATASET-FQ — не ниже 98 % по RULE-FQ-DAILY |",
        "RULE-FQ-DAILY for DATASET-FQ is not null and not empty.",
        "Для DATASET-FQ правило RULE-FQ-DAILY не может быть пустым.",
    ],
)
def test_graph_does_not_read_a_bound_or_a_not_null_rule_as_a_denial(text: str) -> None:
    assert contradicted(text) == set(), text


def test_m9_a_not_null_quote_stays_verified() -> None:
    s = summary(declared("DATASET-LEDGER: INT-HR-FEED is not null.", "INT-HR-FEED is not null"))
    assert s["relation"] is not None and ("entity_quote_negated", "error") not in s["diags"], s


def test_m9_a_quote_whose_sentence_names_one_end_is_judged_by_the_predicate_its_negation_governs() -> None:
    denied_by_pronoun = summary(
        declared("DATASET-LEDGER is not written by it.", "DATASET-LEDGER is not written by it")
    )
    assert denied_by_pronoun["relation"] is None, denied_by_pronoun
    assert ("entity_quote_negated", "error") in denied_by_pronoun["diags"], denied_by_pronoun
