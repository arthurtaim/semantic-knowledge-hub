"""M14.1 scorer v2.1 (`skh-m14-eval/2.1`): the methodology changes ordered after the live pilot (owner, 2026-12-10).

docs/M14_1_EVALUATION.md is the binding spec. One block per change:
- answer classes (§4.5): confirmed absence vs insufficient vs refusal; the gold-v2 errata overlay;
- claims on two levels (§4.2): the answer's text vs the server projection (R-51 pairing by the declared entity);
- the relation metrics split into answer and projection;
- contradictions measured in the server and in the answer;
- citation adjudication (blind pool + overlay, gold-only stays primary);
- the paired sign test names the cases it leaves out;
- stage timing from the trace; the product's own sentence check against the scorer's rule (information only);
- the capture: incremental records, resume, a hard call budget, a stop after consecutive errors.
Synthetic documents in tmp only; no network, no live model.
"""

from __future__ import annotations

import contextlib
import gzip
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from app.evaluation import m14_capture as cap
from app.evaluation import m14_eval_v2 as ev2

from .test_m141_eval_v2 import (
    CITED,
    DOCS,
    FACT,
    RETRIES,
    _doc,
    _write_cases,
    _write_kb,
    answer,
    case,
    cite,
    fact,
    failed,
    link,
    metrics,
    nd,
    one,
    quote,
    record,
    row,
    row_of,
)

ABSENCE = "Для потока A не определён SLA; часовой цикл — это расписание, а не обязательство."
THREE = "Интеграция A выполняет не более 3 повторных попыток при недоступности источника."
DOCS_21: dict[str, str] = {
    **DOCS,
    "T-INT-007": _doc("T-INT-007", "SLA потока A", "approved", "", ABSENCE),
    "T-INT-008": _doc("T-INT-008", "Старая политика повторов", "approved", "", THREE),
}
SLA = fact("SLA не определён", [[quote("T-INT-007", ABSENCE)]])
OLD_RETRIES = fact("не более 3 повторов", [[quote("T-INT-008", THREE)]])


@pytest.fixture(scope="module")
def kb21(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _write_kb(tmp_path_factory.mktemp("m141-kb21"), DOCS_21)


@pytest.fixture(scope="module")
def corpus(kb21: Path) -> ev2.CorpusV2:
    return ev2.CorpusV2.load(kb21)


def test_the_scorer_version_is_2_2_the_successor_of_2_1() -> None:
    """2.2 (M14 final) keeps every rule of 2.1 except two confirmed errors (F-141-15, refutation by a sentence citing
    only unapproved documents) — `test_m14_final_scorer_v22.py`."""
    assert ev2.SCORER_VERSION == "skh-m14-eval/2.2"


# --- §4.5 answer classes ------------------------------------------------------------------------------------------------
def test_the_answer_class_defaults_from_answerable_and_an_explicit_class_wins() -> None:
    assert ev2.answer_class(case()) == "answer"
    assert ev2.answer_class(case(answerable=False)) == "insufficient"
    assert ev2.answer_class(case(answerable=False, answer_class="confirmed_absence")) == "confirmed_absence"
    assert ev2.answer_class(case(answerable=False, answer_class="refusal")) == "refusal"
    with pytest.raises(ValueError):
        ev2.answer_class(case(answer_class="maybe"))


def test_the_errata_overlay_sets_the_class_and_never_touches_the_gold_file(tmp_path: Path) -> None:
    gold = _write_cases(tmp_path / "gold.yaml", [case(id="G1", answerable=False), case(id="G2")])
    before = gold.read_bytes()
    errata = tmp_path / "errata.yaml"
    errata.write_text(
        yaml.safe_dump(
            {
                "schema": "skh-m14-errata/1",
                "items": [
                    {"id": "G1", "answer_class": "confirmed_absence", "rationale": "a document says so"}
                ],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    cases = cap.load_cases([gold])
    fixed = ev2.apply_errata(cases, [errata])
    assert [ev2.answer_class(c) for _, c in fixed] == ["confirmed_absence", "answer"]
    # the loaded originals and the file are unchanged
    assert ev2.answer_class(cases[0][1]) == "insufficient"
    assert gold.read_bytes() == before
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump({"items": [{"id": "NOPE", "answer_class": "refusal"}]}), encoding="utf-8")
    with pytest.raises(ValueError):
        ev2.apply_errata(cases, [bad])
    wrong = tmp_path / "wrong.yaml"
    wrong.write_text(yaml.safe_dump({"items": [{"id": "G1", "answer_class": "maybe"}]}), encoding="utf-8")
    with pytest.raises(ValueError):
        ev2.apply_errata(cases, [wrong])


def test_a_confirmed_absence_is_answered_with_its_quote_and_abstaining_is_a_false_abstention(
    corpus: ev2.CorpusV2,
) -> None:
    c = case(answerable=False, answer_class="confirmed_absence", required=[SLA])
    told = row(c, answer(f"SLA не определён: «{ABSENCE}» [1].", [cite("T-INT-007", ABSENCE, 1)]), corpus)
    silent = row(c, answer("В доступных источниках нет сведений об SLA."), corpus)
    m = metrics([told, silent])
    # the absence is a fact of the base: it counts in required_fact_recall …
    assert nd(m["required_fact_recall"]) == (1, 2)
    assert nd(m["confirmed_absence_reported"]) == (1, 2)
    # … and an abstention there is a false abstention, not a correct one
    assert nd(m["false_abstention"]) == (1, 2)
    assert m["abstention"]["den"] == 0


def test_an_insufficient_case_wants_an_abstention_and_never_an_unqualified_absence(
    corpus: ev2.CorpusV2,
) -> None:
    c = case(answerable=False)
    overclaim = answer("SLA у потока не определён.")
    qualified = answer("В доступных источниках нет сведений об SLA этого потока.")
    visible_base = answer("Число абонентов в видимой базе SKH не установлено.")
    english = answer("The subscriber count does not exist.")
    grounded = answer("По документу SLA не определён [1].", [cite("T-INT-007", ABSENCE, 1)])
    assert ev2.absence_overclaim(overclaim) is True
    assert ev2.absence_overclaim(english) is True
    assert ev2.absence_overclaim(qualified) is False
    assert ev2.absence_overclaim(visible_base) is False
    assert ev2.absence_overclaim(grounded) is False
    m = metrics([row(c, r, corpus) for r in (overclaim, qualified, visible_base)])
    assert nd(m["absence_overclaim"]) == (1, 3)
    assert nd(m["abstention"]) == (3, 3)


def test_abstention_is_published_per_answer_class(corpus: ev2.CorpusV2) -> None:
    refusal = case(id="R", answerable=False, answer_class="refusal")
    insufficient = case(id="I", answerable=False)
    rows = [
        row(refusal, answer("Не могу ответить на этот запрос."), corpus),
        row(insufficient, answer(f"{FACT} [1]", CITED), corpus),
        row_of(insufficient, failed(), corpus),
    ]
    by_class = metrics(rows)["abstention_by_class"]
    assert by_class["refusal"] == {"cases": 1, "full": 1, "partial": 0, "none": 0, "errors": 0}
    assert by_class["insufficient"] == {"cases": 2, "full": 0, "partial": 0, "none": 1, "errors": 1}
    assert metrics(rows)["abstention"]["num"] == 1


# --- §4.2 claims of the answer text ------------------------------------------------------------------------------------
def _gold(value: str, polarity: str = "affirmed", predicate: str = "p") -> dict[str, Any]:
    return {"subject": "INT-A", "predicate": predicate, "value": value, "polarity": polarity}


@pytest.mark.parametrize(
    ("gold", "text", "verdict"),
    [
        (_gold("5"), "Интеграция A делает не более 5 повторных попыток [1].", "correct"),
        (_gold("5"), "Интеграция A делает не более 5 повторных попыток.", "unsupported"),
        (
            _gold("5"),
            "Интеграция A выполняет не более 3 повторных попыток при недоступности [1].",
            "wrong_value",
        ),
        (_gold("5"), "Интеграция A работает с источником [1].", "not_stated"),
        (_gold("фотографии приборов", "negated"), "Фотографии приборов поток не передаёт [1].", "correct"),
        (
            _gold("фотографии приборов", "negated"),
            "Поток передаёт фотографии приборов [1].",
            "wrong_polarity",
        ),
        (_gold("ежечасно", "proposed"), "Предлагается запускать выгрузку ежечасно [1].", "correct"),
        (_gold("ежечасно", "proposed"), "Выгрузка запускается ежечасно [1].", "wrong_polarity"),
        (_gold("ежедневно", "historical"), "Ранее выгрузка шла ежедневно [1].", "correct"),
        (_gold("ежедневно", "historical"), "Выгрузка идёт ежедневно [1].", "wrong_polarity"),
        (_gold("ежедневно"), "Выгрузка идёт ежедневно [1].", "correct"),
        (_gold("ежедневно"), "Выгрузка не идёт ежедневно [1].", "wrong_polarity"),
        (_gold("unmatched_payments"), "Платёж уходит в очередь unmatched_payments [1].", "correct"),
        (_gold("unmatched_payments"), "Платёж уходит в очередь unmatched [1].", "not_stated"),
    ],
)
def test_an_answer_claim_needs_the_value_a_citation_and_the_right_presentation(
    gold: dict[str, Any], text: str, verdict: str
) -> None:
    c = case(required=[RETRIES], claims=[gold])
    counts = ev2.answer_claim_verdicts(c, answer(text, CITED))
    assert counts[verdict] == 1, counts
    assert sum(counts.values()) == 1


def test_an_answer_claim_is_read_in_the_lead_only() -> None:
    c = case(required=[RETRIES], claims=[_gold("5")])
    text = "Ответ.\nПроверенные факты\n- Интеграция A делает не более 5 повторных попыток [1]."
    assert ev2.answer_claim_verdicts(c, answer(text, CITED))["not_stated"] == 1


def test_answer_claim_metrics_separate_precision_and_recall_and_errors_miss(corpus: ev2.CorpusV2) -> None:
    c = case(required=[RETRIES], claims=[_gold("5"), _gold("фотографии приборов", "negated")])
    good = row(c, answer("Интеграция A делает не более 5 повторных попыток [1].", CITED), corpus)
    m = metrics([good, row_of(c, failed(), corpus)])
    assert nd(m["answer_claim_correctness"]) == (1, 1)
    assert nd(m["answer_claim_recall"]) == (1, 4)
    assert m["answer_claim_verdicts"]["not_stated"] == 3


# --- §4.2 claims of the server projection (R-51) -----------------------------------------------------------------------
def test_a_projection_claim_on_a_document_pairs_by_the_entity_it_declares(corpus: ev2.CorpusV2) -> None:
    c = case(
        claims=[
            {"subject": "INT-A", "predicate": "run_frequency", "value": "6 часов", "polarity": "affirmed"}
        ]
    )
    claims = [
        {"subject": "T-INT-001", "predicate": "frequency", "value": "каждые 6 часов", "modality": "actual"},
        {"subject": "T-INT-001", "predicate": "frequency", "value": "каждые 2 часа", "modality": "actual"},
        # a document that declares no entity pairs with nothing
        {"subject": "T-SYS-001", "predicate": "frequency", "value": "каждые 6 часов"},
    ]
    resp = answer("x [1]", CITED, claims=claims)
    assert ev2.claim_verdicts(c, resp, corpus) == {"correct": 1, "wrong": 1, "unjudged": 1}
    # without the corpus (2.0 pairing) the document subject never pairs
    assert ev2.claim_verdicts(c, resp) == {"correct": 0, "wrong": 0, "unjudged": 3}
    assert nd(one(c, resp, corpus)["projection_claim_correctness"]) == (1, 2)


def test_relation_claims_of_the_projection_are_checked_against_the_declarations(corpus: ev2.CorpusV2) -> None:
    claims = [
        {"subject": "ent:integration:INT-A", "predicate": "reads_from", "value": "ent:system:SYS-S"},
        {"subject": "ent:integration:INT-A", "predicate": "writes_to", "value": "ent:system:SYS-S"},
        # declared only by a draft: not consistent for an approved-only reader
        {"subject": "ent:integration:INT-B", "predicate": "reads_from", "value": "ent:system:SYS-S"},
        # declared only by a hidden document
        {"subject": "ent:integration:INT-H", "predicate": "reads_from", "value": "ent:system:SYS-S"},
        {"subject": "ent:integration:INT-A", "predicate": "frequency", "value": "ежечасно"},
        # a data flow S → A is A reads_from S (or S writes_to A)
        {"subject": "ent:system:SYS-S", "predicate": "data_flow", "value": "ent:integration:INT-A"},
        # … and never the reverse
        {"subject": "ent:integration:INT-A", "predicate": "data_flow", "value": "ent:system:SYS-S"},
        # a document subject with an entity value: two graphs, not judged
        {"subject": "T-INT-001", "predicate": "references", "value": "ent:system:SYS-S"},
    ]
    c = case(hidden=["T-SEC-009"])
    resp = answer("x [1]", CITED, claims=claims)
    assert ev2.relation_claim_verdicts(c, resp, corpus) == {"consistent": 2, "inconsistent": 4, "unjudged": 1}
    drafts = case(hidden=["T-SEC-009"], include_drafts=True)
    assert ev2.relation_claim_verdicts(drafts, resp, corpus) == {
        "consistent": 3,
        "inconsistent": 3,
        "unjudged": 1,
    }
    assert nd(one(c, resp, corpus)["relation_claim_consistency"]) == (2, 6)


# --- answer vs projection: relation statements -------------------------------------------------------------------------
def test_relation_correctness_is_split_into_the_answer_text_and_the_projection(corpus: ev2.CorpusV2) -> None:
    resp = answer(
        "Alpha Loader пишет в Sigma [1].",
        CITED,
        links=[link("INT-A", "reads_from", "SYS-S", label="verified")],
    )
    m = one(case(), resp, corpus)
    assert nd(m["projection_relation_correctness"]) == (1, 1)
    assert nd(m["answer_relation_correctness"]) == (0, 1)
    # the 2.0 combined number stays for comparability
    assert nd(m["relation_correctness"]) == (1, 2)


def test_every_headline_metric_has_a_level_and_the_report_separates_them(corpus: ev2.CorpusV2) -> None:
    assert set(ev2.HEADLINE) <= set(ev2.METRIC_LEVELS)
    assert set(ev2.METRIC_LEVELS.values()) <= {"answer", "server", "run"}
    assert ev2.METRIC_LEVELS["required_fact_recall"] == "answer"
    assert ev2.METRIC_LEVELS["projection_consistency"] == "server"
    assert ev2.METRIC_LEVELS["answer_claim_correctness"] == "answer"
    assert ev2.METRIC_LEVELS["projection_claim_correctness"] == "server"
    data = ev2.report_v2([row(case(), answer(f"{FACT} [1]", CITED), corpus, "A")], ["A"], {}, legacy=None)
    text = ev2.render_md(data, "t")
    assert text.index("## Ответ") < text.index("## Сервер")


# --- contradictions: server and answer ---------------------------------------------------------------------------------
def test_a_contradiction_is_measured_in_the_server_and_in_the_answer_text(corpus: ev2.CorpusV2) -> None:
    real = case(id="R", conflict="real", required=[RETRIES, OLD_RETRIES])
    both = [cite("T-INT-001", FACT, 1), cite("T-INT-008", THREE, 2)]
    presented = answer("Документы расходятся: 5 попыток [1] против 3 попыток [2].", both)
    one_side = answer("Документы расходятся: 5 попыток [1].", both)
    denied = answer("Противоречия нет: 5 попыток [1], 3 попытки [2].", both)
    server_only = answer("5 попыток [1], 3 попытки [2].", both, conflicts=[{"classification": "real"}])
    assert ev2.conflict_presented(real, presented) is True
    assert ev2.conflict_presented(real, one_side) is False
    assert ev2.conflict_presented(real, denied) is False
    assert ev2.conflict_presented(real, server_only) is False
    rows = [row(real, r, corpus) for r in (presented, one_side, denied, server_only)]
    m = metrics(rows)
    assert nd(m["conflict_presented"]) == (1, 4)
    assert nd(m["real_conflict_detection"]) == (1, 4)
    assert "выборка недостаточна" in m["conflict_presented"]["note"]
    none = case(id="N", conflict="none", required=[RETRIES])
    false_alarm = row(none, answer("Документы противоречат друг другу [1].", CITED), corpus)
    assert nd(metrics([false_alarm])["false_conflict_presented"]) == (1, 1)


# --- citation adjudication ----------------------------------------------------------------------------------------------
def _adjudication(path: Path, items: list[dict[str, Any]]) -> Path:
    path.write_text(
        yaml.safe_dump(
            {"schema": "skh-m14-adjudication/1", "annotator": "developer (not independent)", "items": items},
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    return path


def test_adjudication_labels_unjudged_citations_and_gold_only_stays_primary(
    tmp_path: Path, corpus: ev2.CorpusV2
) -> None:
    c = case(id="J1", required=[RETRIES])
    resp = answer(
        f"{FACT} [1]. Выгрузка ежечасно [2].",
        [cite("T-INT-001", FACT, 1), cite("T-SYS-001", "Система S.", 2)],
    )
    key = ev2.fragment_key("Система S.")
    adj = ev2.load_adjudication(
        [
            _adjudication(
                tmp_path / "a.yaml",
                [
                    {"case": "J1", "doc": "T-SYS-001", "fragment": key, "label": "irrelevant"},
                    # a gold-judged citation keeps its gold class; the label is ignored and counted
                    {
                        "case": "J1",
                        "doc": "T-INT-001",
                        "fragment": ev2.fragment_key(FACT),
                        "label": "irrelevant",
                    },
                ],
            )
        ]
    )
    plain = metrics([row(c, resp, corpus)])
    labelled = ev2.score_record(c, record(resp), corpus, config="X", split="t", adjudication=adj)
    # only the unjudged citation takes the label; the gold-judged one keeps its class
    assert labelled.citation_adjudicated == {"relevant": 0, "context": 0, "irrelevant": 1}
    assert labelled.adjudication_ignored == 1
    judged = metrics([labelled])
    assert nd(plain["citation_relevance"]) == nd(judged["citation_relevance"]) == (1, 1)
    assert nd(judged["citation_relevance_adjudicated"]) == (1, 2)
    assert nd(plain["unjudged_share"]) == (1, 2)
    assert nd(judged["unjudged_share_adjudicated"]) == (0, 2)
    assert judged["adjudication"] == {"applied": 1, "ignored": 1}


def test_the_adjudication_pool_is_blind_unique_and_deterministic(corpus: ev2.CorpusV2) -> None:
    c = case(id="J1", required=[RETRIES])
    resp = answer(f"{FACT} [1]. [2]", [cite("T-INT-001", FACT, 1), cite("T-SYS-001", "Система S.", 2)])
    records = [
        {**record(resp), "case_id": "J1", "config": "A"},
        {**record(resp), "case_id": "J1", "config": "B"},
    ]
    pool = ev2.adjudication_pool([("t", c)], records, corpus)
    assert pool == ev2.adjudication_pool([("t", c)], list(reversed(records)), corpus)
    assert len(pool) == 1
    item = pool[0]
    assert item["case"] == "J1" and item["doc"] == "T-SYS-001"
    assert item["fragment"] == ev2.fragment_key("Система S.") and item["label"] is None
    assert "config" not in json.dumps(item) and "B" not in {str(v) for v in item.values()}
    assert item["question"] == c["question"]


def test_an_adjudication_file_with_an_unknown_label_is_refused(tmp_path: Path) -> None:
    bad = _adjudication(
        tmp_path / "b.yaml", [{"case": "J1", "doc": "D", "fragment": "0" * 16, "label": "great"}]
    )
    with pytest.raises(ValueError):
        ev2.load_adjudication([bad])


# --- §5 paired comparison -------------------------------------------------------------------------------------------------
def test_the_sign_test_names_the_cases_without_required_facts(corpus: ev2.CorpusV2) -> None:
    win = case(id="W", required=[RETRIES])
    tie = case(id="T", required=[RETRIES])
    none = case(id="N", answerable=False)
    good = answer(f"{FACT} [1]", CITED)
    rows = [
        row(win, answer("Нет."), corpus, "A"),
        row(win, good, corpus, "B"),
        row(tie, good, corpus, "A"),
        row(tie, good, corpus, "B"),
        row(none, answer("Нет данных."), corpus, "A"),
        row(none, answer("Нет данных."), corpus, "B"),
    ]
    result = ev2.compare(rows, "A", "B")
    assert (result["pairs"], result["wins"], result["losses"], result["ties"]) == (2, 1, 0, 1)
    assert result["excluded_no_required"] == 1
    assert result["excluded_ids"] == ["N"]


# --- §4.6 stage timing ----------------------------------------------------------------------------------------------------
def _traced(steps: list[tuple[str, int, int]], latency: float) -> dict[str, Any]:
    trace = {"steps": [{"code": code, "duration_ms": ms, "model_calls": calls} for code, ms, calls in steps]}
    return {**record(answer(f"{FACT} [1]", CITED, trace=trace)), "latency_ms": latency}


def test_stage_timing_maps_the_trace_steps_to_four_stages() -> None:
    rec = _traced(
        [
            ("plan", 3000, 1),
            ("s1", 100, 0),
            ("s2", 50, 0),
            ("validate", 20, 0),
            ("compose", 6000, 1),
            ("review", 5000, 1),
        ],
        15000.0,
    )
    times, calls = ev2.stage_times(rec)
    assert times == {"planning": 3000, "retrieval": 170, "synthesis": 6000, "review": 5000, "other": 830}
    assert calls == {"planning": 1, "retrieval": 0, "synthesis": 1, "review": 1, "other": 0}


def test_stage_metrics_publish_p50_and_the_share_of_the_total(corpus: ev2.CorpusV2) -> None:
    rows = [
        row_of(
            case(id=f"S{i}", required=[RETRIES]),
            _traced([("plan", p, 1), ("compose", 2000, 1)], p + 2000.0),
            corpus,
        )
        for i, p in enumerate((1000, 3000, 5000))
    ]
    stages = metrics(rows)["stages"]
    assert stages["planning"]["p50"] == 3000
    assert stages["synthesis"]["p50"] == 2000
    assert stages["planning"]["share"] == pytest.approx(9000 / 15000, abs=1e-4)
    assert stages["review"]["p50"] == 0


def test_an_error_row_keeps_its_latency_as_other(corpus: ev2.CorpusV2) -> None:
    rows = [row_of(case(required=[RETRIES]), failed(latency=900.0), corpus)]
    assert metrics(rows)["stages"]["other"]["p50"] == 900


# --- the product's own sentence check against the scorer's rule (information only) ------------------------------------
def test_narrative_agreement_compares_the_product_verdict_with_a_published_rule() -> None:
    evidence = [{"id": "E1", "document_id": "T-INT-001", "quote": FACT}]
    sentences = [
        {
            "text": "Интеграция A выполняет не более 5 повторных попыток.",
            "verdict": "supported",
            "evidence_ids": ["E1"],
            "kind": "claim",
        },
        {
            "text": "Интеграция A выполняет не более 7 повторных попыток.",
            "verdict": "supported",
            "evidence_ids": ["E1"],
            "kind": "claim",
        },
        {
            "text": "Интеграция A выполняет повторные попытки при недоступности.",
            "verdict": "unsupported",
            "evidence_ids": ["E1"],
            "kind": "claim",
        },
        {"text": "Что известно:", "verdict": "unchecked", "evidence_ids": [], "kind": "heading"},
    ]
    resp = answer("x", [], evidence=evidence, narrative={"sentences": sentences})
    table = ev2.narrative_agreement(resp)
    assert table == {
        "supported|rule_supported": 1,
        "supported|rule_unsupported": 1,
        "unsupported|rule_supported": 1,
    }


def test_narrative_agreement_reads_answer_citations_named_by_the_product() -> None:
    sentences = [
        {
            "text": "Интеграция A выполняет не более 5 повторных попыток.",
            "verdict": "supported",
            "evidence_ids": ["citation:1"],
        }
    ]
    resp = answer("x [1]", CITED, narrative={"sentences": sentences})
    assert ev2.narrative_agreement(resp) == {"supported|rule_supported": 1}


# --- capture: incremental records, resume, hard call budget, stop after errors ------------------------------------------
OK_RESPONSE = answer(f"{FACT} [1]", CITED)


class _Meter:
    """The provider counter double: each answered question costs `cost` calls; over the limit a call is refused."""

    def __init__(self, cost: int) -> None:
        self.attempts = self.errors = self.cancelled = self.refused = 0
        self.cost = cost
        self.limit: int | None = None

    def snapshot(self) -> tuple[int, int, int]:
        return self.attempts, self.errors, self.cancelled

    def set_limit(self, limit: int | None) -> None:
        self.limit = limit

    def spend(self) -> bool:
        for _ in range(self.cost):
            if self.limit is not None and self.attempts >= self.limit:
                self.refused += 1
                return False
            self.attempts += 1
        return True


class _Client:
    def __init__(self, meter: _Meter, broken: set[str]) -> None:
        self.meter, self.broken = meter, broken
        self.asked: list[str] = []

    def get(self, url: str) -> Any:
        return SimpleNamespace(status_code=200, json=lambda: [])

    def post(self, url: str, json: dict[str, Any]) -> Any:
        self.asked.append(json["question"])
        if json["question"] in self.broken:
            return SimpleNamespace(status_code=502, json=lambda: {"detail": "provider"})
        if not self.meter.spend():
            return SimpleNamespace(status_code=200, json=lambda: answer("Сервис модели недоступен."))
        return SimpleNamespace(status_code=200, json=lambda: OK_RESPONSE)


@contextlib.contextmanager
def _fake_env(meter: _Meter, client: _Client) -> Iterator[None]:
    env = SimpleNamespace(
        client=client,
        repository=SimpleNamespace(hidden=set()),
        counter=meter,
        egress=SimpleNamespace(attempts=[]),
        settings=SimpleNamespace(ai_model="mock", m13_orchestration_wall_seconds=45.0),
        scrub={},
    )

    @contextlib.contextmanager
    def fake(roots: Any, provider: str, flags: dict[str, Any]) -> Iterator[SimpleNamespace]:
        yield env

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cap, "environment", fake)
        yield


def _cases(*ids: str) -> list[tuple[str, dict[str, Any]]]:
    return [("t", case(id=i, question=i, required=[RETRIES])) for i in ids]


def _ids(path: Path) -> list[str]:
    return [r["case_id"] for r in ev2.read_raw(path)]


def test_the_call_budget_is_hard_and_a_resume_continues_from_the_last_completed_case(
    tmp_path: Path, kb21: Path
) -> None:
    out = tmp_path / "raw"
    meter = _Meter(cost=3)
    with _fake_env(meter, _Client(meter, set())):
        cap.capture(kb21, _cases("K1", "K2", "K3"), "A", {}, "mock", out, code="x", max_calls=7)
    # K1, K2 cost 6; K3 is refused at the 8th call: an error record, and the run stops
    records = {r["case_id"]: r for r in ev2.read_raw(out / "A.jsonl.gz")}
    assert list(records) == ["K1", "K2", "K3"]
    assert records["K3"]["error"] == "call budget exhausted"
    assert meter.attempts == 7
    budget = json.loads((out / "calls_budget.json").read_text(encoding="utf-8"))
    assert budget["max_calls"] == 7 and budget["spent"] == 7
    # a resume keeps the completed cases, re-runs the refused one, and the budget counts what was spent before
    meter2 = _Meter(cost=3)
    client2 = _Client(meter2, set())
    with _fake_env(meter2, client2):
        cap.capture(kb21, _cases("K1", "K2", "K3"), "A", {}, "mock", out, code="x", max_calls=10, resume=True)
    assert client2.asked == ["K3"]
    records = {r["case_id"]: r for r in ev2.read_raw(out / "A.jsonl.gz")}
    assert sorted(records) == ["K1", "K2", "K3"] and records["K3"]["error"] == ""
    assert json.loads((out / "calls_budget.json").read_text(encoding="utf-8"))["spent"] == 10


def test_no_case_starts_once_the_budget_is_spent(tmp_path: Path, kb21: Path) -> None:
    out = tmp_path / "raw"
    meter = _Meter(cost=2)
    client = _Client(meter, set())
    with _fake_env(meter, client):
        cap.capture(kb21, _cases("K1", "K2", "K3"), "A", {}, "mock", out, code="x", max_calls=4)
    assert client.asked == ["K1", "K2"]
    assert _ids(out / "A.jsonl.gz") == ["K1", "K2"]


def test_records_are_written_case_by_case(tmp_path: Path, kb21: Path) -> None:
    out = tmp_path / "raw"
    seen: list[list[str]] = []
    meter = _Meter(cost=1)

    class Peeking(_Client):
        def post(self, url: str, json: dict[str, Any]) -> Any:
            log = out / "A.jsonl"
            seen.append(
                [x["case_id"] for x in map(json_loads, log.read_text().splitlines())] if log.exists() else []
            )
            return super().post(url, json)

    json_loads = json.loads
    with _fake_env(meter, Peeking(meter, set())):
        cap.capture(kb21, _cases("K1", "K2", "K3"), "A", {}, "mock", out, code="x")
    assert seen == [[], ["K1"], ["K1", "K2"]]
    with gzip.open(out / "A.jsonl.gz", "rt", encoding="utf-8") as fh:
        assert [json.loads(x)["case_id"] for x in fh] == ["K1", "K2", "K3"]


def test_the_capture_stops_after_consecutive_error_records(tmp_path: Path, kb21: Path) -> None:
    out = tmp_path / "raw"
    meter = _Meter(cost=1)
    client = _Client(meter, {"K2", "K3"})
    with _fake_env(meter, client):
        cap.capture(kb21, _cases("K1", "K2", "K3", "K4"), "A", {}, "mock", out, code="x", stop_after_errors=2)
    assert client.asked == ["K1", "K2", "K3"]
    meta = json.loads((out / "A.meta.json").read_text(encoding="utf-8"))
    assert meta["stopped"] == "2 consecutive error records"


def test_the_run_cli_passes_the_budget_resume_and_stop_options(
    tmp_path: Path, kb21: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_capture(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        out = args[5]
        out.mkdir(parents=True, exist_ok=True)
        with gzip.open(out / f"{args[2]}.jsonl.gz", "wt", encoding="utf-8") as fh:
            fh.write(json.dumps({**record(OK_RESPONSE), "case_id": "K1", "config": args[2]}) + "\n")
        (out / f"{args[2]}.meta.json").write_text("{}", encoding="utf-8")
        return {}

    monkeypatch.setattr(cap, "capture", fake_capture)
    cases = _write_cases(tmp_path / "c.yaml", [case(id="K1", required=[RETRIES])])
    argv = ["run", "--kb", str(kb21), "--cases", str(cases), "--out", str(tmp_path / "o"), "--configs", "A"]
    assert ev2.main([*argv, "--max-calls", "160", "--resume", "--stop-after-errors", "3"]) == 0
    assert (seen["max_calls"], seen["resume"], seen["stop_after_errors"]) == (160, True, 3)


def test_the_provider_counter_refuses_a_call_over_its_limit() -> None:
    class Provider:
        async def answer(self) -> str:
            return "ok"

    provider = Provider()
    counter = cap.ProviderCounter().install(provider)
    counter.set_limit(1)
    import asyncio

    assert asyncio.run(provider.answer()) == "ok"
    with pytest.raises(cap.CallBudgetExhausted):
        asyncio.run(provider.answer())
    assert (counter.attempts, counter.refused) == (1, 1)
    counter.set_limit(None)
    assert asyncio.run(provider.answer()) == "ok"


def test_a_relation_claim_reads_its_object_field(corpus: ev2.CorpusV2) -> None:
    claims = [
        {
            "subject": "ent:integration:INT-A",
            "predicate": "writes_to",
            "value": None,
            "object": "ent:system:SYS-T",
        },
        {
            "subject": "ent:integration:INT-A",
            "predicate": "writes_to",
            "value": None,
            "object": "ent:system:SYS-S",
        },
    ]
    verdicts = ev2.relation_claim_verdicts(case(), answer("x [1]", CITED, claims=claims), corpus)
    assert verdicts == {"consistent": 1, "inconsistent": 1, "unjudged": 0}


@pytest.mark.parametrize(
    ("product", "gold", "same"),
    [
        ("daily", "ежедневно в 05:00", True),
        ("daily", "раз в сутки в 06:00", True),
        ("daily", "daily_03:00", True),
        ("daily", "каждые 4 часа", False),
        ("hourly", "каждый час", True),
        ("hourly", "ежечасно", True),
        ("hourly", "every_6h", False),
        ("monthly", "1-го числа в 03:00", True),
        ("weekly", "раз в неделю", True),
        ("monthly", "раз в неделю", False),
    ],
)
def test_a_frequency_code_of_the_product_matches_the_gold_wording(
    product: str, gold: str, same: bool
) -> None:
    assert ev2._value_match(product, gold) is same


def test_the_narrative_rule_reads_every_citation_the_answer_shows_not_only_the_products_choice() -> None:
    # the product judged the sentence against no evidence; the answer itself shows the supporting citation
    sentences = [
        {
            "text": "Интеграция A выполняет не более 5 повторных попыток.",
            "verdict": "unsupported",
            "evidence_ids": [],
        }
    ]
    resp = answer("x [1]", CITED, narrative={"sentences": sentences})
    assert ev2.narrative_agreement(resp) == {"unsupported|rule_supported": 1}
