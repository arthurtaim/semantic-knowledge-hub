"""M10 extraction quality after the independent M8–M10 audit (docs/RELATIONSHIP_DISCOVERY.md): a name is never
grammar (DEF-28), every explicit negation or refutation form is negative evidence on both paths (DEF-29), a hypothetical
statement is never an ordinary candidate and a cue does not reach past its clause. Synthetic text only (DEMO ONLY)."""

from __future__ import annotations

import asyncio
import json

import pytest

from app.adapters.ai.base import RelationDiscoveryRequest
from app.domain.entities import normalize_label
from app.services.entity_graph import build_entity_graph
from app.services.relationship_discovery import extract as extract_mod
from app.services.relationship_discovery.extract import (
    Registry,
    SourceText,
    extract_model,
    extract_rules,
)
from tests.test_entity_graph import record, snapshot

API = "/api/relationship-discovery"


def rules(text: str, registry: Registry | None = None) -> extract_mod.Extraction:
    source = SourceText("DEMO-Q-1", "rev-1", "approved", "Q", f"# Пример\n\n{text}\n")
    return extract_rules(source, registry or Registry())


def found(result: extract_mod.Extraction) -> set[tuple[str, str, str]]:
    return {(c.subject.label, c.predicate, c.object.label) for c in result.candidates}


def denied(result: extract_mod.Extraction) -> set[tuple[str, str, str]]:
    return {(n.subject.label, n.predicate, n.object.label) for n in result.negatives}


class FakeModel:
    supports_relationship_discovery = True

    def __init__(self, reply: dict[str, object]) -> None:
        self.reply = reply
        self.requests: list[RelationDiscoveryRequest] = []

    async def discover_relations(self, request: RelationDiscoveryRequest) -> str:
        self.requests.append(request)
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
    return "constraint"


def model(
    text: str,
    subject: str,
    predicate: str,
    obj: str,
    quote: str | None = None,
    registry: Registry | None = None,
) -> extract_mod.Extraction:
    reply = {
        "relations": [
            {
                "subject": subject,
                "subject_kind": _kind(subject),
                "predicate": predicate,
                "object": obj,
                "object_kind": _kind(obj),
                "confidence": 0.9,
                "quote": quote if quote is not None else text.rstrip(".?"),
            }
        ]
    }
    source = SourceText("DEMO-Q-M", "rev-1", "approved", "Q", f"# Пример\n\n{text}\n")
    return asyncio.run(extract_model(source, registry or Registry(), FakeModel(reply)))


def not_null_registry() -> Registry:
    rule = record(
        "DEMO-Q-REG",
        "entities:\n  - key: RULE-NN-DEMO\n    kind: constraint\n    name: Not Null Check\n",
        "# Реестр\n\nСинтетическое правило.\n",
    )
    return Registry.from_graph(
        build_entity_graph(snapshot(rule), "g1"), document_ids={"DEMO-Q-REG", "DEMO-Q-1"}
    )


# --- DEF-28: a word inside a name is not grammar -------------------------------------------------------------------
def test_def28_not_inside_a_key_is_not_a_negation() -> None:
    result = rules("Ограничение RULE-NOT-NULL-ID применяется к датасету DATASET-HR.")
    assert found(result) == {("RULE-NOT-NULL-ID", "applies_to", "DATASET-HR")}
    assert result.negatives == []


def test_def28_a_real_negation_next_to_a_not_key_still_counts() -> None:
    result = rules("Ограничение RULE-NOT-NULL-ID не применяется к датасету DATASET-HR.")
    assert result.candidates == []
    assert denied(result) == {("RULE-NOT-NULL-ID", "applies_to", "DATASET-HR")}


def test_def28_never_or_not_in_a_registered_name_is_not_a_negation() -> None:
    assert found(rules("INT-NEVER-LATE writes into DATASET-HR.")) == {
        ("INT-NEVER-LATE", "writes_to", "DATASET-HR")
    }
    result = rules("Not Null Check applies to DATASET-HR.", not_null_registry())
    assert found(result) == {("Not Null Check", "applies_to", "DATASET-HR")} and result.negatives == []


def test_def28_a_contrast_word_inside_a_key_does_not_cut_the_negated_clause() -> None:
    result = rules("It is not true that INT-YET-FEED writes into DATASET-HR.")
    assert result.candidates == []
    assert denied(result) == {("INT-YET-FEED", "writes_to", "DATASET-HR")}


def test_def28_a_hedge_word_inside_a_key_does_not_make_the_relation_uncertain() -> None:
    (cand,) = rules("INT-MAY-LOAD writes into DATASET-HR.").candidates
    assert cand.certainty == "explicit"


def test_def28_model_path_reads_a_not_key_as_a_name() -> None:
    text = "Ограничение RULE-NOT-NULL-ID применяется к датасету DATASET-HR."
    result = model(text, "RULE-NOT-NULL-ID", "applies_to", "DATASET-HR")
    assert found(result) == {("RULE-NOT-NULL-ID", "applies_to", "DATASET-HR")}, result.unsupported


# --- DEF-29: every explicit negation / refutation form, Russian and English, on both paths -------------------------
DENIALS = [
    "Утверждение, что INT-GL-EXPORT записывает в DATASET-HR, ошибочно.",
    "Утверждение о том, что INT-GL-EXPORT записывает в DATASET-HR, не подтвердилось.",
    "Ошибочно считать, что INT-GL-EXPORT записывает в DATASET-HR.",
    "Неверно, что INT-GL-EXPORT записывает в DATASET-HR.",
    "It is wrong to say that INT-GL-EXPORT writes to DATASET-HR.",
    "It is incorrect to say that INT-GL-EXPORT writes to DATASET-HR.",
    "It is not true that INT-GL-EXPORT writes to DATASET-HR.",
    "The claim that INT-GL-EXPORT writes to DATASET-HR is false.",
    "INT-GL-EXPORT writes to DATASET-HR — this is not true.",
]


@pytest.mark.parametrize("text", DENIALS)
def test_def29_rules_a_refuted_claim_is_negative_evidence(text: str) -> None:
    result = rules(text)
    assert result.candidates == [], text
    assert denied(result) == {("INT-GL-EXPORT", "writes_to", "DATASET-HR")}, text


@pytest.mark.parametrize("text", DENIALS)
def test_def29_model_a_refuted_claim_is_dropped_as_negated(text: str) -> None:
    quote = (
        "INT-GL-EXPORT записывает в DATASET-HR"
        if "записывает" in text
        else "INT-GL-EXPORT writes to DATASET-HR"
    )
    result = model(text, "INT-GL-EXPORT", "writes_to", "DATASET-HR", quote)
    assert result.candidates == [] and [u.reason for u in result.unsupported] == ["negated"], text


def test_def29_neither_nor_denies_both_relations() -> None:
    result = rules("INT-HR-FEED neither reads from DATASET-HR nor writes to DATASET-LEDGER.")
    assert result.candidates == []
    assert denied(result) == {
        ("INT-HR-FEED", "reads_from", "DATASET-HR"),
        ("INT-HR-FEED", "writes_to", "DATASET-LEDGER"),
    }
    for predicate, obj, quote in (
        ("reads_from", "DATASET-HR", "INT-HR-FEED neither reads from DATASET-HR"),
        (
            "writes_to",
            "DATASET-LEDGER",
            "INT-HR-FEED neither reads from DATASET-HR nor writes to DATASET-LEDGER",
        ),
    ):
        text = "INT-HR-FEED neither reads from DATASET-HR nor writes to DATASET-LEDGER."
        dropped = model(text, "INT-HR-FEED", predicate, obj, quote)
        assert dropped.candidates == [] and [u.reason for u in dropped.unsupported] == ["negated"], predicate


def test_def29_ni_ni_still_denies() -> None:
    result = rules("Ни INT-GL-EXPORT, ни INT-HR-FEED не записывают в DATASET-LEDGER.")
    assert result.candidates == [] and len(result.negatives) == 2


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "INT-GL-EXPORT writes to DATASET-HR; the old claim about DATASET-LEDGER is wrong.",
            {("INT-GL-EXPORT", "writes_to", "DATASET-HR")},
        ),
        (
            "The claim that INT-GL-EXPORT writes to DATASET-HR was confirmed in 2026.",
            {("INT-GL-EXPORT", "writes_to", "DATASET-HR")},
        ),
        (
            "INT-GL-EXPORT writes to DATASET-HR, and neither team edits it by hand.",
            {("INT-GL-EXPORT", "writes_to", "DATASET-HR")},
        ),
    ],
)
def test_def29_refutation_words_elsewhere_keep_a_positive_claim(
    text: str, expected: set[tuple[str, str, str]]
) -> None:
    result = rules(text)
    assert found(result) == expected and result.negatives == [], text


# --- a hypothetical statement is never an ordinary (explicit) candidate --------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "If INT-GL-EXPORT writes to DATASET-HR, the nightly job fails.",
        "Если INT-GL-EXPORT записывает в DATASET-HR, отчёт устаревает.",
        "Does INT-GL-EXPORT write to DATASET-HR?",
    ],
)
def test_a_hypothetical_relation_is_marked_uncertain_on_both_paths(text: str) -> None:
    (cand,) = rules(text).candidates
    assert cand.certainty == "uncertain" and cand.confidence == 0.4, text
    quote = "INT-GL-EXPORT записывает в DATASET-HR" if "записывает" in text else None
    if quote is None:
        quote = (
            "INT-GL-EXPORT write to DATASET-HR"
            if text.startswith("Does")
            else "INT-GL-EXPORT writes to DATASET-HR"
        )
    (via_model,) = model(text, "INT-GL-EXPORT", "writes_to", "DATASET-HR", quote).candidates
    assert via_model.certainty == "uncertain", text


# --- a cue does not reach past a contrast into another clause ------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "INT-GL-EXPORT записывает в DATASET-LEDGER, а DATASET-HR обслуживает другая команда.",
            {("INT-GL-EXPORT", "writes_to", "DATASET-LEDGER")},
        ),
        (
            "INT-GL-EXPORT writes to DATASET-LEDGER, but DATASET-HR is maintained by another team.",
            {("INT-GL-EXPORT", "writes_to", "DATASET-LEDGER")},
        ),
        (
            "INT-GL-EXPORT записывает в DATASET-LEDGER, а также в DATASET-HR.",
            {("INT-GL-EXPORT", "writes_to", "DATASET-LEDGER"), ("INT-GL-EXPORT", "writes_to", "DATASET-HR")},
        ),
        (
            "INT-GL-EXPORT writes not only to DATASET-LEDGER but also to DATASET-HR.",
            {("INT-GL-EXPORT", "writes_to", "DATASET-LEDGER"), ("INT-GL-EXPORT", "writes_to", "DATASET-HR")},
        ),
        (
            "INT-HR-FEED reads from SYS-HR but writes to DATASET-LEDGER.",
            {("INT-HR-FEED", "reads_from", "SYS-HR"), ("INT-HR-FEED", "writes_to", "DATASET-LEDGER")},
        ),
    ],
)
def test_a_cue_reaches_only_objects_of_its_own_clause(text: str, expected: set[tuple[str, str, str]]) -> None:
    assert found(rules(text)) == expected, text


def test_model_path_a_cue_does_not_reach_past_a_contrast() -> None:
    text = "INT-GL-EXPORT записывает в DATASET-LEDGER, а DATASET-HR обслуживает другая команда."
    result = model(text, "INT-GL-EXPORT", "writes_to", "DATASET-HR")
    assert result.candidates == [] and [u.reason for u in result.unsupported] == ["out_of_clause"]
    kept = model(text, "INT-GL-EXPORT", "writes_to", "DATASET-LEDGER")
    assert found(kept) == {("INT-GL-EXPORT", "writes_to", "DATASET-LEDGER")}


def test_a_cue_with_its_own_subject_after_a_contrast_does_not_bind_the_first_name() -> None:
    text = "INT-HR-FEED reads from SYS-HR, but INT-GL-EXPORT writes to DATASET-LEDGER."
    assert found(rules(text)) == {
        ("INT-HR-FEED", "reads_from", "SYS-HR"),
        ("INT-GL-EXPORT", "writes_to", "DATASET-LEDGER"),
    }
    dropped = model(text, "INT-HR-FEED", "writes_to", "DATASET-LEDGER")
    assert dropped.candidates == [] and [u.reason for u in dropped.unsupported] == ["out_of_clause"]


def test_the_normalized_form_maps_back_into_the_source() -> None:
    for text in ("  «Отчёт»  `model_code`\tStraße ", "INT-A writes  to\nDATASET-B «ЁЛКА»", "", "  "):
        norm, index = extract_mod._normalized_map(text)
        assert norm == normalize_label(text) and len(index) == len(norm), text
        for ch, at in zip(norm, index, strict=True):
            assert (ch == " " and text[at].isspace()) or ch in text[at].casefold().replace("ё", "е"), (
                text,
                ch,
                at,
            )
