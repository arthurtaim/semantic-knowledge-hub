"""M10 extraction quality after the independent M8–M10 audit (docs/RELATIONSHIP_DISCOVERY.md): a name is never
grammar (DEF-28), every explicit negation or refutation form is negative evidence on both paths (DEF-29), a hypothetical
statement is never an ordinary candidate, a cue does not reach past its clause, a chunk is never cut inside a name
(DEF-49) and one document can neither stall the API nor run unbounded (DEF-32). Synthetic text only (DEMO ONLY)."""

from __future__ import annotations

import asyncio
import itertools
import json
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.adapters.ai.base import RelationDiscoveryRequest
from app.domain.entities import normalize_label
from app.services.entity_graph import build_entity_graph
from app.services.relationship_discovery import extract as extract_mod
from app.services.relationship_discovery.extract import (
    CHUNK_CHARS,
    CHUNK_OVERLAP,
    ExtractionBounds,
    Registry,
    SourceText,
    extract_model,
    extract_rules,
    sections,
)
from tests.conftest import write_doc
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


# --- DEF-49: chunks end on paragraph / line / sentence boundaries, never inside a name -----------------------------
def _table(rows: int) -> str:
    return "# Таблица потоков\n" + "".join(
        f"| INT-FILL-{i:04d} | сопровождается | командой |\n" for i in range(rows)
    )


def test_def49_a_long_table_is_cut_between_rows() -> None:
    body = _table(400)
    chunks = sections(body)
    assert len(chunks) > 1
    for chunk in chunks:
        assert body[chunk.start : chunk.end] == chunk.text and len(chunk.text) <= CHUNK_CHARS
        assert chunk.start == 0 or body[chunk.start - 1] == "\n", chunk.start  # starts at a row
    covered = sorted((c.start, c.end) for c in chunks)
    assert covered[0][0] == 0 and covered[-1][1] == len(body)
    assert all(b[0] <= a[1] for a, b in itertools.pairwise(covered))  # no gap


def test_def49_one_huge_line_is_cut_at_whitespace_with_a_bounded_overlap() -> None:
    words = [f"WORD{i:05d}" for i in range(1500)]
    body = "# Длинная строка\n\n" + " ".join(words) + "\n"
    chunks = sections(body)
    assert len(chunks) > 1
    for chunk in chunks:
        assert len(chunk.text) <= CHUNK_CHARS
        for at in (chunk.start, chunk.end):  # a boundary never falls inside a word
            assert at in (0, len(body)) or not (body[at - 1].isalnum() and body[at].isalnum()), at
    for a, b in itertools.pairwise(chunks):
        assert 0 <= a.end - b.start <= CHUNK_OVERLAP  # overlap only where a sentence had to be cut
    seen = {w for c in chunks for w in re.findall(r"WORD\d{5}", c.text)}
    assert seen == set(words)  # every word whole in some chunk


def test_def49_a_row_on_the_old_fixed_cut_yields_no_phantom_entity() -> None:
    row = "| INT-ARIS-DEMO | записывает в | DATASET-ARIS-DEMO |\n"
    filler = "| INT-FILL-{i:04d} | сопровождается | командой |\n"
    target = CHUNK_CHARS - row.index("DATASET-ARIS-DEMO") - len("DATASET-AR")
    text, i = "# Таблица потоков\n", 0
    while len(text) + len(filler.format(i=i)) <= target - 2:
        text += filler.format(i=i)
        i += 1
    text += " " * (target - len(text) - 1) + "\n"
    text += row + "".join(filler.format(i=j) for j in range(5000, 5010))
    assert text[CHUNK_CHARS - 10 : CHUNK_CHARS] == "DATASET-AR"  # the audit's cut point (DEF-49)
    result = extract_rules(SourceText("DEMO-CUT", "r", "approved", "t", text), Registry())
    assert ("INT-ARIS-DEMO", "writes_to", "DATASET-ARIS-DEMO") in found(result)
    assert all(c.object.label != "DATASET-AR" for c in result.candidates)
    assert "DATASET-AR" not in {e.label for e in result.new_entities}
    for chunk in sections(text):  # the model path never sees the key cut either
        assert "DATASET-ARIS-DEMO" in chunk.text or "DATASET-AR" not in chunk.text


# --- DEF-32: bounded work, off the event loop -----------------------------------------------------------------------
def test_def32_an_enumeration_of_forty_thousand_names_is_bounded() -> None:
    body = "# Приложение\n\nСписок: " + ", ".join(f"INT-P{i:05d}" for i in range(40000)) + ".\n"
    started = time.perf_counter()
    result = extract_rules(SourceText("DEMO-HUGE", "r", "approved", "t", body), Registry())
    elapsed = time.perf_counter() - started
    assert "mentions_per_sentence" in result.limits_hit
    assert elapsed < 5.0, f"{elapsed:.1f} s"  # was 7–15 s: quadratic in the names of one sentence


def test_def32_the_head_of_a_long_enumeration_still_yields_relations() -> None:
    body = "# Поток\n\nINT-HEAD записывает в " + ", ".join(f"DATASET-P{i:05d}" for i in range(2000)) + ".\n"
    result = extract_rules(SourceText("DEMO-ENUM", "r", "approved", "t", body), Registry())
    assert ("INT-HEAD", "writes_to", "DATASET-P00000") in found(result)
    assert "mentions_per_sentence" in result.limits_hit


def test_def32_a_document_deadline_stops_extraction_and_says_so() -> None:
    ticks = iter(range(1000))
    body = "# П\n\n" + " ".join(f"INT-D{i:03d} writes into DATASET-D{i:03d}." for i in range(50)) + "\n"
    result = extract_rules(
        SourceText("DEMO-DL", "r", "approved", "t", body),
        Registry(),
        bounds=ExtractionBounds(deadline_seconds=3.0, clock=lambda: float(next(ticks))),
    )
    assert result.limits_hit == ["deadline"]
    assert 0 < len(result.candidates) < 50  # what was found before the deadline is kept


def test_def32_a_model_reply_is_verified_on_the_discovery_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    threads: list[str] = []
    original = extract_mod._ModelVerifier.verify

    def spy(self: extract_mod._ModelVerifier, relations: object) -> None:
        threads.append(threading.current_thread().name)
        original(self, relations)  # type: ignore[arg-type]

    monkeypatch.setattr(extract_mod._ModelVerifier, "verify", spy)
    result = model("INT-A-DEMO writes into DATASET-A-DEMO.", "INT-A-DEMO", "writes_to", "DATASET-A-DEMO")
    assert found(result) == {("INT-A-DEMO", "writes_to", "DATASET-A-DEMO")}
    assert threads and all(name.startswith("skh-discovery") for name in threads)


def test_def32_input_beyond_the_size_bound_is_not_read_and_says_so() -> None:
    head = "INT-HEAD-DEMO writes into DATASET-HEAD-DEMO.\n\n"
    tail = "INT-TAIL-DEMO writes into DATASET-TAIL-DEMO.\n"
    body = "# П\n\n" + head + ("Синтетический текст. " * 50) + "\n\n" + tail
    result = extract_rules(
        SourceText("DEMO-SIZE", "r", "approved", "t", body),
        Registry(),
        bounds=ExtractionBounds(max_input_chars=len(body) - 10),
    )
    assert found(result) == {("INT-HEAD-DEMO", "writes_to", "DATASET-HEAD-DEMO")}
    assert result.limits_hit == ["input_size"]
    assert all(not e.label.startswith("INT-TAIL") for e in result.new_entities)  # not a truncated name either


def _doc(doc_id: str, body: str) -> str:
    return (
        f"---\nid: {doc_id}\ntitle: Документ {doc_id}\ntype: integration\nstatus: approved\nowner: demo-team\n"
        f"tags: [demo]\nreviewed_at: 2026-11-01\n---\n\n{body}"
    )


def _wait(client: TestClient, run_id: str) -> tuple[dict[str, object], float]:
    worst = 0.0
    deadline = time.time() + 30
    while time.time() < deadline:
        t0 = time.perf_counter()
        assert client.get(f"{API}/status").status_code == 200
        worst = max(worst, time.perf_counter() - t0)
        state = client.get(f"{API}/runs/{run_id}").json()
        if state["state"] not in ("queued", "running"):
            return state, worst
        time.sleep(0.02)
    raise AssertionError("run did not finish")


def test_def32_rule_extraction_runs_off_the_event_loop(
    client_factory: Callable[..., TestClient], workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_doc(
        workspace, "DEMO-RD-SLOW.md", _doc("DEMO-RD-SLOW", "# П\n\nINT-SLOW-DEMO writes into DATASET-SLOW.\n")
    )
    original = extract_mod._sentences

    def slow(text: str) -> list[tuple[int, int]]:
        time.sleep(1.5)  # a blocking stand-in for a CPU-heavy document
        return original(text)

    client = client_factory()
    monkeypatch.setattr(extract_mod, "_sentences", slow)
    started = client.post(f"{API}/runs", json={"mode": "rules", "document_ids": ["DEMO-RD-SLOW"]})
    assert started.status_code == 202, started.text
    state, worst = _wait(client, started.json()["id"])
    assert state["state"] == "completed" and state["candidates"] == 1
    assert worst < 0.75, f"another request waited {worst:.2f} s for the extraction"


def test_def32_a_bounded_document_is_named_in_the_run_note(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    names = ", ".join(f"DATASET-N{i:03d}" for i in range(200))
    write_doc(
        workspace, "DEMO-RD-LIST.md", _doc("DEMO-RD-LIST", f"# П\n\nINT-LIST-DEMO writes into {names}.\n")
    )
    client = client_factory()
    started = client.post(f"{API}/runs", json={"mode": "rules", "document_ids": ["DEMO-RD-LIST"]})
    state, _ = _wait(client, started.json()["id"])
    assert state["state"] == "completed" and state["candidates"] >= 1
    assert "DEMO-RD-LIST" in str(state["note"]) and "не полностью" in str(state["note"])
