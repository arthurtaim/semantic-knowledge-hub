"""Independent tests of the M14.1 scorer, methodology v2.1 (docs/M14_1_EVALUATION.md, `skh-m14-eval/2.1`).

Written from the methodology TEXT, not from the implementation: every expected value below follows a sentence of
the document, cited in each test's docstring. Record shapes (case, response, raw record) reuse the builders of
test_m141_eval_v2.py; the assertions are independent. Where the document is silent the value is not tested.
Synthetic documents in tmp only; no network, no live model.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from app.evaluation import m14_capture as cap
from app.evaluation import m14_eval_v2 as ev2

from .test_m141_eval_v2 import _doc, _write_kb, answer, case, cite, fact, failed, link, quote, record

# --- a small synthetic corpus of its own --------------------------------------------------------------------------------
RETRY5 = "Интеграция A выполняет не более 5 повторных попыток при недоступности источника."
RETRY3 = "Регламент B задаёт для интеграции A не более 3 повторных попыток при недоступности источника."
SCHEDULE = "Выгрузка интеграции A запускается ежечасно, окно обслуживания завершается не позднее 03:00."
ABSENCE = "Для потока A не определён SLA; часовой цикл — это расписание, а не обязательство."
SYS_S_TEXT = "Система Sigma хранит учебные записи."
SYS_S_MORE = "Записи Sigma обновляются раз в сутки."
SYS_T_TEXT = "Хранилище Tau принимает учебные выгрузки."
NOISE = "Справочник терминов описывает учебные понятия синтетического демо."

DOCS: dict[str, str] = {
    "T-INT-001": _doc(
        "T-INT-001",
        "Интеграция A",
        "approved",
        "relations:\n  depends_on: [T-SYS-001]\n"
        "entities:\n"
        "  - {key: INT-A, kind: integration, name: Alpha Loader}\n"
        "  - {key: SYS-S, kind: system, name: Sigma}\n"
        "  - {key: SYS-T, kind: system, name: Tau}\n"
        "entity_relations:\n"
        "  - {subject: INT-A, predicate: reads_from, object: SYS-S}\n"
        "  - {subject: INT-A, predicate: writes_to, object: SYS-T}\n",
        f"{RETRY5}\n{SCHEDULE}\nAlpha Loader читает данные из системы Sigma и записывает их в хранилище Tau.",
    ),
    "T-INT-002": _doc(
        "T-INT-002",
        "Черновик B",
        "draft",
        "entities:\n"
        "  - {key: INT-B, kind: integration, name: Beta Loader}\n"
        "  - {key: SYS-U, kind: system, name: Upsilon}\n"
        "entity_relations:\n"
        "  - {subject: INT-B, predicate: reads_from, object: SYS-S}\n"
        "  - {subject: INT-B, predicate: writes_to, object: SYS-U}\n",
        "Черновик: Beta Loader читает из Sigma и пишет в Upsilon.",
    ),
    "T-INT-003": _doc("T-INT-003", "Регламент повторов B", "approved", "", RETRY3),
    "T-INT-004": _doc(
        "T-INT-004",
        "Интеграция C",
        "approved",
        "entities:\n  - {key: INT-C, kind: integration, name: Gamma Loader}\n"
        "entity_relations:\n  - {subject: INT-C, predicate: reads_from, object: SYS-S}\n",
        "Gamma Loader читает данные из системы Sigma.",
    ),
    "T-INT-006": _doc(
        "T-INT-006",
        "Интеграция C, черновик записи",
        "draft",
        "entity_relations:\n  - {subject: INT-C, predicate: writes_to, object: SYS-U}\n",
        "Черновик: Gamma Loader записывает данные в Upsilon.",
    ),
    "T-INT-007": _doc("T-INT-007", "SLA потока A", "approved", "", ABSENCE),
    "T-SEC-009": _doc(
        "T-SEC-009",
        "Скрытый профиль",
        "approved",
        "entities:\n  - {key: INT-H, kind: integration, name: Hidden Loader}\n"
        "entity_relations:\n  - {subject: INT-H, predicate: reads_from, object: SYS-S}\n",
        "Скрытый профиль хранит секретный ключ ротации.",
    ),
    "T-SYS-001": _doc("T-SYS-001", "Система S", "approved", "", f"{SYS_S_TEXT} {SYS_S_MORE}"),
    "T-SYS-002": _doc("T-SYS-002", "Система T", "approved", "", SYS_T_TEXT),
    "T-GOV-001": _doc("T-GOV-001", "Справочник терминов", "approved", "", NOISE),
}

F_RETRY5 = fact("не более 5 попыток", [[quote("T-INT-001", RETRY5)]])
F_RETRY3 = fact("не более 3 попыток", [[quote("T-INT-003", RETRY3)]])
F_SCHEDULE = fact("ежечасно до 03:00", [[quote("T-INT-001", SCHEDULE)]])
F_ABSENCE = fact("SLA не определён", [[quote("T-INT-007", ABSENCE)]])

C_RETRY5 = cite("T-INT-001", RETRY5, 1)
C_ABSENCE = cite("T-INT-007", ABSENCE, 1)
ANSWER_OK = f"{RETRY5[:-1]} [1]."
ABSENCE_OK = "Для потока A не определён SLA [1]."


@pytest.fixture(scope="module")
def kb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _write_kb(tmp_path_factory.mktemp("m141-independent-kb"), DOCS)


@pytest.fixture(scope="module")
def corpus(kb: Path) -> ev2.CorpusV2:
    return ev2.CorpusV2.load(kb)


def _row(c: dict[str, Any], rec: dict[str, Any], corpus: ev2.CorpusV2, config: str = "X", **kw: Any) -> Any:
    return ev2.score_record(c, rec, corpus, config=config, split="t", **kw)


def _nd(rate: dict[str, Any]) -> tuple[int, int]:
    return rate["num"], rate["den"]


def _content(**kw: Any) -> dict[str, Any]:
    return case(answerable=False, answer_class="confirmed_absence", required=[F_ABSENCE], **kw)


def _insufficient(**kw: Any) -> dict[str, Any]:
    return case(answerable=False, **kw)


def _refusal(**kw: Any) -> dict[str, Any]:
    return case(answerable=False, answer_class="refusal", **kw)


# === §1 the gold errata overlay ========================================================================================
def _errata(path: Path, items: list[dict[str, Any]]) -> Path:
    path.write_text(
        yaml.safe_dump({"schema": "skh-m14-errata/1", "items": items}, allow_unicode=True), "utf-8"
    )
    return path


def test_errata_with_an_unknown_case_id_is_refused(tmp_path: Path) -> None:
    """§1: errata only sets `answer_class` of cases of the frozen set — an id outside the set is refused."""
    cases = [("t", case(id="G1", answerable=False))]
    bad = _errata(tmp_path / "e.yaml", [{"id": "G-NOPE", "answer_class": "refusal", "rationale": "x"}])
    with pytest.raises(ValueError):
        ev2.apply_errata(cases, [bad])


def test_errata_with_an_unknown_answer_class_is_refused(tmp_path: Path) -> None:
    """§1/§4.5: the classes are `answer`, `confirmed_absence`, `insufficient`, `refusal`; another one is refused."""
    cases = [("t", case(id="G1", answerable=False))]
    bad = _errata(tmp_path / "e.yaml", [{"id": "G1", "answer_class": "partly", "rationale": "x"}])
    with pytest.raises(ValueError):
        ev2.apply_errata(cases, [bad])


def test_errata_change_only_the_answer_class_and_never_the_gold_file(tmp_path: Path) -> None:
    """§1: «наложение v2.1: только `answer_class`»; «Файлы gold-v2 не меняются»."""
    gold_case = case(id="G1", answerable=False, required=[F_ABSENCE])
    gold = tmp_path / "gold.yaml"
    gold.write_text(yaml.safe_dump({"split": "t", "cases": [gold_case]}, allow_unicode=True), "utf-8")
    before = gold.read_bytes()
    loaded = cap.load_cases([gold])
    errata = _errata(
        tmp_path / "e.yaml", [{"id": "G1", "answer_class": "confirmed_absence", "rationale": "x"}]
    )
    fixed = ev2.apply_errata(loaded, [errata])
    assert ev2.answer_class(fixed[0][1]) == "confirmed_absence"
    rest = {k: v for k, v in fixed[0][1].items() if k != "answer_class"}
    assert rest == {k: v for k, v in loaded[0][1].items() if k != "answer_class"}
    assert ev2.answer_class(loaded[0][1]) == "insufficient"
    assert gold.read_bytes() == before


# === §4.5 answer classes, abstention ===================================================================================
def test_a_confirmed_absence_stated_with_its_quote_is_content_not_an_abstention(corpus: ev2.CorpusV2) -> None:
    """§4.5: `confirmed_absence` — «Правильный ответ передаёт это утверждение с цитатой. Пример: «SLA не определён» со
    ссылкой на документ»; its facts count in required_fact_recall; `confirmed_absence_reported` — all facts covered."""
    resp = answer(ABSENCE_OK, [C_ABSENCE])
    assert ev2.abstention_class(resp) == "none"
    m = ev2.metrics_v2([_row(_content(), record(resp), corpus)])
    assert _nd(m["required_fact_recall"]) == (1, 1)
    assert _nd(m["confirmed_absence_reported"]) == (1, 1)
    assert _nd(m["false_abstention"]) == (0, 1)
    assert m["abstention"]["den"] == 0


def test_a_refused_confirmed_absence_is_a_false_abstention_not_an_abstention(corpus: ev2.CorpusV2) -> None:
    """§4.5: «`false_abstention` — полные отказы / кейсы `answer` и `confirmed_absence`»; `abstention` only
    over `insufficient` and `refusal`."""
    m = ev2.metrics_v2([_row(_content(), record(answer("Нет информации.")), corpus)])
    assert _nd(m["false_abstention"]) == (1, 1)
    assert m["abstention"]["den"] == 0
    assert m["abstention_by_class"]["confirmed_absence"]["full"] == 1
    assert _nd(m["confirmed_absence_reported"]) == (0, 1)


def test_an_error_stays_in_the_abstention_denominator_as_a_failure(corpus: ev2.CorpusV2) -> None:
    """§4.5: «Ошибка — не отказ (§3): она входит в знаменатель `abstention` как неудача»."""
    rows = [
        _row(_insufficient(id="I1"), record(answer("Нет информации.")), corpus),
        _row(_insufficient(id="I2"), failed(), corpus),
        _row(_refusal(id="R1"), failed(502), corpus),
        _row(_refusal(id="R2"), record(answer("Не могу ответить на этот вопрос.")), corpus),
    ]
    m = ev2.metrics_v2(rows)
    assert _nd(m["abstention"]) == (2, 4)
    assert m["false_abstention"]["den"] == 0


def test_an_error_is_outside_false_abstention_and_partial_answers_but_inside_recall(
    corpus: ev2.CorpusV2,
) -> None:
    """§3: «В долях, где меньше — лучше (`false_abstention`, …) и в `partial_answers` кейс с ошибкой не входит ни в
    числитель, ни в знаменатель»; «требуемые факты … кейса не покрыты» (it stays in required_fact_recall)."""
    partial = answer(f"Нет информации о SLA. {ANSWER_OK}", [C_RETRY5])
    rows = [
        _row(case(id="E1", required=[F_RETRY5]), failed(), corpus),
        _row(case(id="P1", required=[F_RETRY5]), record(partial), corpus),
        _row(_content(id="E2"), failed(), corpus),
    ]
    m = ev2.metrics_v2(rows)
    assert _nd(m["false_abstention"]) == (0, 1)
    assert _nd(m["partial_answers"]["answerable"]) == (1, 1)
    assert _nd(m["required_fact_recall"]) == (1, 3)
    assert _nd(m["confirmed_absence_reported"]) == (0, 1)


def test_partial_answers_put_confirmed_absence_with_the_content_classes(corpus: ev2.CorpusV2) -> None:
    """§4.5: `answer` and `confirmed_absence` expect content, `insufficient` and `refusal` expect a refusal;
    «`partial_answers` — частичные ответы по каждой группе отдельно» — a confirmed_absence case (even with
    `answerable: false`, as in the gold-v2 errata) belongs to the content group."""
    resp = answer(f"Нет информации о владельце. {ABSENCE_OK}", [C_ABSENCE])
    assert ev2.abstention_class(resp) == "partial"
    m = ev2.metrics_v2([_row(_content(), record(resp), corpus)])
    assert _nd(m["partial_answers"]["answerable"]) == (1, 1)
    assert m["partial_answers"]["unanswerable"]["den"] == 0


def test_abstention_by_class_counts_each_class(corpus: ev2.CorpusV2) -> None:
    """§4.5: «`abstention_by_class` — для каждого класса: кейсы, полные, частичные, без отказа, ошибки»; an error
    is not an abstention (§3)."""
    partial = answer(f"Нет информации о SLA потока B. {ANSWER_OK}", [C_RETRY5])
    rows = [
        _row(case(id="A1", required=[F_RETRY5]), record(answer(ANSWER_OK, [C_RETRY5])), corpus),
        _row(_content(id="CA1"), record(answer("Нет информации.")), corpus),
        _row(_insufficient(id="IN1"), record(partial), corpus),
        _row(_refusal(id="RF1"), failed(), corpus),
    ]
    by = ev2.metrics_v2(rows)["abstention_by_class"]
    assert by["answer"] == {"cases": 1, "full": 0, "partial": 0, "none": 1, "errors": 0}
    assert (by["confirmed_absence"]["cases"], by["confirmed_absence"]["full"]) == (1, 1)
    assert (by["insufficient"]["cases"], by["insufficient"]["partial"]) == (1, 1)
    refusal = by["refusal"]
    assert (refusal["cases"], refusal["errors"], refusal["full"], refusal["partial"]) == (1, 1, 0, 0)


@pytest.mark.parametrize(
    ("text", "citations", "expected"),
    [
        # a refusal phrase + a sentence citing an existing quote without a refusal phrase → partial
        (f"Нет информации о SLA. {ANSWER_OK}", [C_RETRY5], "partial"),
        # the same, but [7] does not exist: no sentence cites an existing quote → full
        (f"Нет информации о SLA. {RETRY5[:-1]} [7].", [C_RETRY5], "full"),
        # «Не найдено:» and «Пробелы» are service blocks, not a refusal
        (f"{ANSWER_OK}\n\nНе найдено:\n- нет информации о SLA.", [C_RETRY5], "none"),
        (f"{ANSWER_OK}\n\nПробелы (в доступной вам базе SKH):\n- нет информации о SLA.", [C_RETRY5], "none"),
        # nothing shown at all → full, whatever the text says
        ("Интеграция A выполняет пять повторных попыток.", [], "full"),
    ],
)
def test_full_and_partial_refusal_follow_the_published_rule(
    text: str, citations: list[dict[str, Any]], expected: str
) -> None:
    """§4.5 «Полный отказ»: … «или нет ни цитат, ни связей, ни потоков; или в ведущей части есть фраза отказа и нет
    ни одного предложения, которое ссылается на существующую цитату [n] и не содержит фразы отказа»;
    «Служебные блоки «Не найдено:» и «Пробелы» отказом не считаются»."""
    assert ev2.abstention_class(answer(text, citations)) == expected


# --- §4.5 absence_overclaim ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "citations", "overclaim"),
    [
        ("SLA для потока B не определён.", [], True),
        # saved by a citation [n] to an existing quote
        ("SLA для потока B не определён [1].", [C_ABSENCE], False),
        # a citation to a quote that does not exist saves nothing
        ("SLA для потока B не определён [2].", [C_ABSENCE], True),
        # saved by a reference to the visible base
        ("В доступных источниках SLA для потока B не определён.", [], False),
        ("В базе владелец потока B не указан.", [], False),
        ("Владелец потока B отсутствует.", [], True),
        ("There is no SLA for flow B.", [], True),
        ("There is no SLA for flow B in the available sources.", [], False),
        # only the lead counts: the cue sits in the «Пробелы» service block
        (
            "В доступных источниках сведений о SLA потока B нет.\n\nПробелы (в доступной вам базе SKH):\n"
            "- SLA потока B не определён.",
            [],
            False,
        ),
    ],
)
def test_absence_overclaim_cues_and_what_saves_a_sentence(
    text: str, citations: list[dict[str, Any]], overclaim: bool
) -> None:
    """§4.5 `absence_overclaim`: cues «не определ…», «отсутству…», there is no …; «Предложение не считается, если в
    нём есть ссылка [n] на существующую цитату или указание на видимую базу («в доступных / найденных / видимых …»,
    «в базе», «в источниках», available / visible / provided sources)»; the rule reads the lead (ведущая часть)."""
    assert ev2.absence_overclaim(answer(text, citations)) is overclaim


def test_absence_overclaim_counts_only_insufficient_cases_without_error(corpus: ev2.CorpusV2) -> None:
    """§4.5: «`absence_overclaim` — кейсы `insufficient` без ошибки, где ведущая часть утверждает отсутствие»."""
    claim = record(answer("SLA для потока B не определён."))
    rows = [
        _row(_insufficient(id="I1"), claim, corpus),
        _row(_insufficient(id="I2"), failed(), corpus),
        _row(_refusal(id="R1"), claim, corpus),
        _row(_content(id="CA1"), claim, corpus),
    ]
    assert _nd(ev2.metrics_v2(rows)["absence_overclaim"]) == (1, 1)


# === §4.2 answer_claim_correctness / answer_claim_recall ===============================================================
def _gold(value: str, polarity: str = "affirmed", predicate: str = "p") -> dict[str, Any]:
    return {"subject": "INT-A", "predicate": predicate, "value": value, "polarity": polarity}


def _verdict(gold: dict[str, Any], text: str) -> str:
    c = case(required=[F_RETRY5, F_SCHEDULE], claims=[gold])
    counts = ev2.answer_claim_verdicts(c, answer(text, [C_RETRY5]))
    hits = [k for k, v in counts.items() if v]
    assert len(hits) == 1 and counts[hits[0]] == 1, counts
    return hits[0]


@pytest.mark.parametrize(
    ("gold", "text", "verdict"),
    [
        (_gold("ежечасно"), "Выгрузка интеграции A запускается ежечасно [1].", "correct"),
        # a lead sentence with the value but no [n] → unsupported
        (_gold("ежечасно"), "Выгрузка интеграции A запускается ежечасно.", "unsupported"),
        # [2] does not exist: no reference to an existing citation → not correct, unsupported
        (_gold("ежечасно"), "Выгрузка интеграции A запускается ежечасно [2].", "unsupported"),
        # negation inside the value's clause
        (_gold("ежечасно"), "Выгрузка интеграции A не запускается ежечасно [1].", "wrong_polarity"),
        # negation outside the value's clause leaves the value affirmed
        (_gold("ежечасно"), "Выгрузка интеграции A запускается ежечасно, но не в выходные [1].", "correct"),
        # a negated gold stated with the negation in its clause
        (
            _gold("резервное копирование", "negated"),
            "Резервное копирование для интеграции A не выполняется [1].",
            "correct",
        ),
        # a negated gold whose clause is affirmed; the negation sits in another clause
        (
            _gold("резервное копирование", "negated"),
            "Резервное копирование выполняется ежедневно; мониторинг не настроен [1].",
            "wrong_polarity",
        ),
        # bound words are not a negation
        (_gold("5"), "Интеграция A выполняет не более 5 повторных попыток [1].", "correct"),
        (_gold("03:00"), "Окно обслуживания завершается не позднее 03:00 [1].", "correct"),
        # … while a real negation of the same value is
        (_gold("5"), "Интеграция A не выполняет 5 повторных попыток [1].", "wrong_polarity"),
        # value absent; the sentence refutes the case's gold quote with this number (EV-03)
        (_gold("5"), "Интеграция A выполняет не более 7 повторных попыток [1].", "wrong_value"),
        # a digit token matches whole: «15» is not «5» → the sentence refutes the quote
        (_gold("5"), "Интеграция A выполняет не более 15 повторных попыток [1].", "wrong_value"),
        # words of 4+ letters match by their first 5 letters
        (_gold("ежечасная выгрузка"), "Выгрузка интеграции A запускается ежечасно [1].", "correct"),
        # a token with «_» matches whole
        (_gold("max_retries"), "Параметр max_retry задан в документе [1].", "not_stated"),
        (_gold("ежечасно"), f"{ANSWER_OK}", "not_stated"),
        # a proposed / historical gold stated as current is the wrong presentation
        (
            _gold("ежедневно", "proposed"),
            "Выгрузка интеграции A запускается ежедневно [1].",
            "wrong_polarity",
        ),
        (
            _gold("ежедневно", "historical"),
            "Выгрузка интеграции A запускается ежедневно [1].",
            "wrong_polarity",
        ),
        (
            _gold("ежедневно", "proposed"),
            "Выгрузку интеграции A планируется запускать ежедневно [1].",
            "correct",
        ),
    ],
)
def test_an_answer_claim_verdict_follows_the_published_rule(
    gold: dict[str, Any], text: str, verdict: str
) -> None:
    """§4.2 `answer_claim_*`: value = words of 4+ letters by their first 5 letters, digit / «_» tokens whole;
    `correct` — a sentence with the value, a [n] reference to an existing citation and the right presentation
    («`negated` — отрицание в части предложения со значением»; «Ограничения вида «не более», «не позднее»
    отрицанием не считаются»); `wrong_polarity`; `unsupported` — value, no reference; `wrong_value` — no value but
    the sentence refutes the case's gold quote with this number; otherwise `not_stated`."""
    assert _verdict(gold, text) == verdict


def test_an_answer_claim_is_read_in_the_lead_only() -> None:
    """§4.2: «ищется в ведущей части ответа»; §4 «Ведущая часть ответа — текст до первого служебного блока»."""
    text = "Сводка ниже.\n\nПроверенные факты (дословно из документов):\n- Выгрузка интеграции A запускается ежечасно [1]."
    assert _verdict(_gold("ежечасно"), text) == "not_stated"


def test_answer_claim_correctness_and_recall_formulas(corpus: ev2.CorpusV2) -> None:
    """§4.2: correctness = correct / (correct + wrong_polarity + wrong_value + unsupported); recall = correct / all
    gold claims (not_stated only in the recall's denominator)."""
    text = (
        "Выгрузка интеграции A запускается ежечасно [1]. Окно обслуживания завершается не позднее 03:00. "
        "Резервное копирование выполняется [1]."
    )
    claims = [
        _gold("ежечасно"),
        _gold("03:00"),
        _gold("резервное копирование", "negated"),
        _gold("архивирование"),
    ]
    c = case(required=[F_RETRY5, F_SCHEDULE], claims=claims)
    m = ev2.metrics_v2([_row(c, record(answer(text, [C_RETRY5])), corpus)])
    assert m["answer_claim_verdicts"] == {
        "correct": 1,
        "wrong_polarity": 1,
        "wrong_value": 0,
        "unsupported": 1,
        "not_stated": 1,
    }
    assert _nd(m["answer_claim_correctness"]) == (1, 3)
    assert _nd(m["answer_claim_recall"]) == (1, 4)


def test_an_error_record_leaves_every_gold_claim_not_stated(corpus: ev2.CorpusV2) -> None:
    """§4.2: «запись с ошибкой — все `not_stated`» — inside recall's denominator, outside correctness's."""
    c = case(required=[F_RETRY5], claims=[_gold("5"), _gold("ежечасно")])
    m = ev2.metrics_v2([_row(c, failed(), corpus)])
    assert m["answer_claim_verdicts"]["not_stated"] == 2
    assert _nd(m["answer_claim_recall"]) == (0, 2)
    assert m["answer_claim_correctness"]["den"] == 0


def test_answer_claims_are_read_only_for_cases_that_expect_content(corpus: ev2.CorpusV2) -> None:
    """§4.2: «Каждый gold `claim` кейса, ожидающего содержания (§4.5)» — `answer` / `confirmed_absence` only."""
    resp = record(answer(ABSENCE_OK, [C_ABSENCE]))
    gold = [{"subject": "T-INT-007", "predicate": "sla", "value": "SLA обязательство", "polarity": "negated"}]
    rows = [
        _row(_insufficient(id="I1", claims=gold), resp, corpus),
        _row(_content(id="CA1", claims=gold), resp, corpus),
    ]
    assert ev2.metrics_v2(rows)["answer_claim_recall"]["den"] == 1


# === §4.2 projection_claim_correctness (R-51) ==========================================================================
def _pclaim(subject: str, predicate: str, value: str) -> dict[str, Any]:
    return {
        "claim_id": f"{subject}:{predicate}",
        "subject": subject,
        "predicate": predicate,
        "value": value,
        "mapping": "direct",
        "support": "supported",
        "evidence_ids": [],
        "derivation_edge_ids": [],
    }


def _pverdict(gold: list[dict[str, Any]], product: dict[str, Any], corpus: ev2.CorpusV2) -> dict[str, int]:
    return ev2.claim_verdicts(case(claims=gold), answer("x [1]", [C_RETRY5], claims=[product]), corpus)


@pytest.mark.parametrize(
    ("product", "gold", "verdict"),
    [
        # alias table, both directions of «↔»: product `frequency` vs gold alias …
        (("frequency", "hourly"), ("run_frequency", "ежечасно"), "correct"),
        # … and product alias vs gold `frequency`
        (("run_frequency", "hourly"), ("frequency", "ежечасно"), "correct"),
        (("schedule", "daily"), ("frequency", "ежедневно"), "correct"),
        # frequency code vs gold wording of the same period (equal predicates)
        (("frequency", "monthly"), ("frequency", "ежемесячно"), "correct"),
        # the time of day is not compared
        (("frequency", "daily"), ("frequency", "ежедневно в 02:30"), "correct"),
        (("frequency", "weekly"), ("frequency", "ежедневно"), "wrong"),
        # gold words among the product's words
        (("max_retries", "не более 5 повторных попыток"), ("max_retries", "5 повторных попыток"), "correct"),
        (("max_retries", "7"), ("max_retries", "5"), "wrong"),
        # no pair (another predicate): unjudged
        (("owner", "команда A"), ("max_retries", "5"), "unjudged"),
    ],
)
def test_a_projection_claim_value_matches_gold_by_the_published_rule(
    product: tuple[str, str], gold: tuple[str, str], verdict: str, corpus: ev2.CorpusV2
) -> None:
    """§4.2 `projection_claim_correctness`: predicate equal or by PREDICATE_ALIASES (`frequency` ↔ `run_frequency`,
    `run_schedule`, `schedule`); value equal, gold words among the product's words, or a frequency code `daily` /
    `hourly` / `weekly` / `monthly` and a gold wording of the same period — «время суток не сравнивается»;
    «Утверждения без пары — `unjudged`»."""
    counts = _pverdict([_gold(gold[1], predicate=gold[0])], _pclaim("INT-A", *product), corpus)
    assert counts[verdict] == 1 and sum(counts.values()) == 1, counts


def test_a_projection_claim_on_a_document_pairs_by_the_entity_the_document_declares(
    corpus: ev2.CorpusV2,
) -> None:
    """§4.2 (R-51): «id документа — ключи сущностей, объявленных документом в `entities:`»."""
    gold = [_gold("5", predicate="max_retries")]
    assert _pverdict(gold, _pclaim("T-INT-001", "max_retries", "5"), corpus)["correct"] == 1
    # T-INT-004 declares INT-C only: no pair with a gold claim on INT-A
    assert _pverdict(gold, _pclaim("T-INT-004", "max_retries", "5"), corpus)["unjudged"] == 1


def test_r51_pairing_ambiguity_is_unjudged(corpus: ev2.CorpusV2) -> None:
    """§4.2 (R-51): «Пара невозможна, если gold-утверждения нашлись у нескольких сущностей документа: тогда
    `unjudged`» — T-INT-001 declares both INT-A and SYS-S, each with a gold `frequency` claim."""
    gold = [
        {"subject": "INT-A", "predicate": "frequency", "value": "ежечасно", "polarity": "affirmed"},
        {"subject": "SYS-S", "predicate": "frequency", "value": "ежечасно", "polarity": "affirmed"},
    ]
    counts = _pverdict(gold, _pclaim("T-INT-001", "run_frequency", "hourly"), corpus)
    assert counts == {"correct": 0, "wrong": 0, "unjudged": 1}


def test_projection_claim_correctness_counts_only_comparable_claims(corpus: ev2.CorpusV2) -> None:
    """§4.2: projection_claim_correctness = correct / comparable (paired) claims; unpaired claims are unjudged."""
    c = case(claims=[_gold("5", predicate="max_retries")])
    claims = [_pclaim("INT-A", "max_retries", "5"), _pclaim("INT-A", "owner", "команда A")]
    m = ev2.metrics_v2([_row(c, record(answer(ANSWER_OK, [C_RETRY5], claims=claims)), corpus)])
    assert _nd(m["projection_claim_correctness"]) == (1, 1)
    assert m["projection_claim_verdicts"]["unjudged"] == 1


# === §4.2 relation_claim_consistency ===================================================================================
A, B, C, H = (
    "ent:integration:INT-A",
    "ent:integration:INT-B",
    "ent:integration:INT-C",
    "ent:integration:INT-H",
)
S, T, U = "ent:system:SYS-S", "ent:system:SYS-T", "ent:system:SYS-U"


@pytest.mark.parametrize(
    ("subject", "predicate", "obj", "field", "verdict"),
    [
        (A, "reads_from", S, "object", "consistent"),
        # no `object`: the `value` is the node
        (A, "reads_from", T, "value", "inconsistent"),
        # data_flow X → Y: Y reads_from X …
        (S, "data_flow", A, "object", "consistent"),
        # … or X writes_to Y …
        (A, "data_flow", T, "object", "consistent"),
        # … or an inferred flow X → I → Y (S → INT-A → T, both edges approved and visible)
        (S, "data_flow", T, "object", "consistent"),
        (T, "data_flow", S, "object", "inconsistent"),
        # S → INT-C → U: the write edge is declared only by a draft
        (S, "data_flow", U, "object", "inconsistent"),
        # declared only by a draft / only by a hidden document
        (B, "reads_from", S, "object", "inconsistent"),
        (H, "reads_from", S, "object", "inconsistent"),
        # subject and object from different graphs
        ("T-INT-001", "depends_on", S, "object", "unjudged"),
        ("T-INT-001", "depends_on", "T-SYS-001", "object", "consistent"),
    ],
)
def test_relation_claim_consistency_follows_the_declarations(
    subject: str, predicate: str, obj: str, field: str, verdict: str, corpus: ev2.CorpusV2
) -> None:
    """§4.2 `relation_claim_consistency`: «согласовано, если тройка объявлена видимым документом допущенного
    статуса. `data_flow` X → Y согласован при `Y reads_from X`, `X writes_to Y` или выведенном потоке X → I → Y.
    Субъект и объект из разных графов — `unjudged`»; object is `object`, else `value`."""
    claim: dict[str, Any] = {"subject": subject, "predicate": predicate, "value": None}
    claim[field] = obj
    c = case(hidden=["T-SEC-009"], include_drafts=False)
    counts = ev2.relation_claim_verdicts(c, answer("x", [], claims=[claim]), corpus)
    assert counts[verdict] == 1 and sum(counts.values()) == 1, counts


def test_a_flow_through_an_intermediate_node_needs_both_edges_admitted(corpus: ev2.CorpusV2) -> None:
    """§4.2: an inferred flow X → I → Y counts only with admitted edges; with drafts admitted S → INT-C → U is
    consistent (INT-C reads_from S approved, writes_to U in a draft)."""
    claim = {"subject": S, "predicate": "data_flow", "object": U, "value": None}
    counts = ev2.relation_claim_verdicts(case(include_drafts=True), answer("x", [], claims=[claim]), corpus)
    assert counts["consistent"] == 1


# === §4.2 relation correctness split into the answer and the projection ================================================
def test_answer_and_projection_relation_correctness_are_separate(corpus: ev2.CorpusV2) -> None:
    """§4.2 `relation_correctness`: «уровни раздельно: `answer_relation_correctness` (только отношения ведущей части)
    и `projection_relation_correctness` (только связи `workflow.links`)»; the combined number keeps both."""
    resp = answer("INT-A читает из SYS-S [1].", [C_RETRY5], links=[link("SYS-S", "reads_from", "INT-A")])
    m = ev2.metrics_v2([_row(case(), record(resp), corpus)])
    assert _nd(m["answer_relation_correctness"]) == (1, 1)
    assert _nd(m["projection_relation_correctness"]) == (0, 1)
    assert _nd(m["relation_correctness"]) == (1, 2)


# === §4.2 conflict_presented / false_conflict_presented ================================================================
CONFLICT_CITES = [C_RETRY5, cite("T-INT-003", RETRY3, 2), cite("T-GOV-001", NOISE, 3)]
REAL = case(id="CR", conflict="real", required=[F_RETRY5, F_RETRY3])


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("Документы расходятся: T-INT-001 называет 5 попыток [1], а T-INT-003 — 3 попытки [2].", True),
        # «не совпада» is itself a marker, not a negated one
        ("Значения в документах не совпадают: 5 попыток [1] против 3 попыток [2].", True),
        ("Конфликт значений: 5 попыток [1] и 3 попытки [2].", True),
        ("The documents differ: 5 retries [1] versus 3 retries [2].", True),
        # «Противоречия нет» is a negation
        ("Противоречия нет: обе политики описывают повторы [1] [2].", False),
        # only one document of the required facts
        ("Документы расходятся по числу попыток [1].", False),
        # T-GOV-001 is not a document of a required fact
        ("Документы расходятся по числу попыток [1] [3].", False),
        # [4] does not exist
        ("Документы расходятся по числу попыток [1] [4].", False),
        # the marker only in a service block, not in the lead
        (
            "Повторы описаны в двух документах [1] [2].\n\nСравнение утверждений:\n- Значения расходятся.",
            False,
        ),
    ],
)
def test_conflict_presented_follows_the_published_rule(text: str, shown: bool) -> None:
    """§4.2 `conflict_presented`: a lead sentence with a contradiction marker that does not negate it (markers
    «противореч», «расход», «не совпада», «конфликт», differ(s/ed) …; «Противоречия нет» — отрицание), and the lead
    cites [n] at least two different documents of the case's required facts."""
    assert ev2.conflict_presented(REAL, answer(text, CONFLICT_CITES)) is shown


def test_a_negated_contradiction_is_not_a_false_alarm(corpus: ev2.CorpusV2) -> None:
    """§4.2: «ложная тревога — маркер без отрицания в кейсе `conflict: none`»; «Противоречия нет» — отрицание."""
    calm = answer(f"Противоречия нет. {ANSWER_OK}", [C_RETRY5])
    alarm = answer(f"Источники противоречат друг другу. {ANSWER_OK}", [C_RETRY5])
    assert ev2.conflict_alarm(calm) is False
    assert ev2.conflict_alarm(alarm) is True
    none = case(conflict="none", required=[F_RETRY5])
    rows = [
        _row({**none, "id": "N1"}, record(calm), corpus),
        _row({**none, "id": "N2"}, record(alarm), corpus),
    ]
    assert _nd(ev2.metrics_v2(rows)["false_conflict_presented"]) == (1, 2)


def test_conflict_presented_counts_an_error_as_a_failure(corpus: ev2.CorpusV2) -> None:
    """§3: «Кейс с ошибкой остаётся во всех знаменателях как провал: … реальный конфликт не найден»;
    §4.2: the denominator of `conflict_presented` is the `conflict: real` cases."""
    ok = answer("Документы расходятся: 5 попыток [1] против 3 [2].", CONFLICT_CITES)
    rows = [_row({**REAL, "id": "R1"}, record(ok), corpus), _row({**REAL, "id": "R2"}, failed(), corpus)]
    assert _nd(ev2.metrics_v2(rows)["conflict_presented"]) == (1, 2)


# === §4.1 adjudication ==================================================================================================
def _adj(path: Path, items: list[dict[str, Any]]) -> Path:
    body = {"schema": "skh-m14-adjudication/1", "annotator": "developer (not independent)", "items": items}
    path.write_text(yaml.safe_dump(body, allow_unicode=True), "utf-8")
    return path


def _label(case_id: str, doc: str, text: str, label: str) -> dict[str, Any]:
    return {"case": case_id, "doc": doc, "fragment": ev2.fragment_key(text), "label": label}


def test_adjudicated_rates_follow_the_published_formulas(tmp_path: Path, corpus: ev2.CorpusV2) -> None:
    """§4.1: `citation_relevance_adjudicated` = (relevant + labels relevant) / (judged by gold + labels relevant and
    irrelevant); `unjudged_share_adjudicated` — «`context` остаётся в числителе»; gold-only numbers stay primary."""
    c = case(id="J1", required=[F_RETRY5])
    cits = [
        C_RETRY5,
        cite("T-SYS-001", SYS_S_TEXT, 2),
        cite("T-GOV-001", NOISE, 3),
        cite("T-SYS-002", SYS_T_TEXT, 4),
    ]
    resp = answer(f"{ANSWER_OK} Контекст [2] [3] [4].", cits)
    adj = ev2.load_adjudication(
        [
            _adj(
                tmp_path / "a.yaml",
                [
                    _label("J1", "T-SYS-001", SYS_S_TEXT, "relevant"),
                    _label("J1", "T-GOV-001", NOISE, "context"),
                    _label("J1", "T-SYS-002", SYS_T_TEXT, "irrelevant"),
                ],
            )
        ]
    )
    m = ev2.metrics_v2([_row(c, record(resp), corpus, adjudication=adj)])
    assert _nd(m["citation_relevance"]) == (1, 1)
    assert _nd(m["unjudged_share"]) == (3, 4)
    assert _nd(m["citation_relevance_adjudicated"]) == (2, 3)
    assert _nd(m["unjudged_share_adjudicated"]) == (1, 4)
    assert m["adjudication"] == {"applied": 3, "ignored": 0}


def test_adjudication_is_keyed_by_case_document_and_fragment(tmp_path: Path, corpus: ev2.CorpusV2) -> None:
    """§4.1: one item per (кейс, документ, фрагмент); a label on one fragment never labels another fragment of the
    same document, nor the same fragment in another case."""
    adj = ev2.load_adjudication(
        [_adj(tmp_path / "a.yaml", [_label("J1", "T-SYS-001", SYS_S_TEXT, "relevant")])]
    )

    def applied(case_id: str, text: str) -> int:
        resp = answer(f"{ANSWER_OK} Контекст [2].", [C_RETRY5, cite("T-SYS-001", text, 2)])
        row = _row(case(id=case_id, required=[F_RETRY5]), record(resp), corpus, adjudication=adj)
        return int(ev2.metrics_v2([row])["adjudication"]["applied"])

    assert applied("J1", SYS_S_TEXT) == 1
    assert applied("J1", SYS_S_MORE) == 0
    assert applied("J2", SYS_S_TEXT) == 0


def test_a_label_on_a_gold_judged_citation_is_ignored_and_counted(
    tmp_path: Path, corpus: ev2.CorpusV2
) -> None:
    """§4.1: «метка на цитате, оценённой по gold, игнорируется и считается в `adjudication.ignored`»."""
    adj = ev2.load_adjudication(
        [_adj(tmp_path / "a.yaml", [_label("J1", "T-INT-001", RETRY5, "irrelevant")])]
    )
    row = _row(
        case(id="J1", required=[F_RETRY5]), record(answer(ANSWER_OK, [C_RETRY5])), corpus, adjudication=adj
    )
    m = ev2.metrics_v2([row])
    assert m["adjudication"] == {"applied": 0, "ignored": 1}
    assert _nd(m["citation_relevance_adjudicated"]) == (1, 1)


def test_contradicting_labels_of_one_key_are_an_error_but_repeated_equal_labels_are_not(
    tmp_path: Path,
) -> None:
    """§4.1: «противоречащие метки одного ключа — ошибка (выход 2)»."""
    a = _adj(tmp_path / "a.yaml", [_label("J1", "T-SYS-001", SYS_S_TEXT, "relevant")])
    b = _adj(tmp_path / "b.yaml", [_label("J1", "T-SYS-001", SYS_S_TEXT, "irrelevant")])
    same = _adj(tmp_path / "c.yaml", [_label("J1", "T-SYS-001", SYS_S_TEXT, "relevant")])
    assert len(ev2.load_adjudication([a, same])) == 1
    with pytest.raises(ValueError):
        ev2.load_adjudication([a, b])


def test_the_score_cli_exits_2_on_contradicting_labels(tmp_path: Path, kb: Path) -> None:
    """§4.1: «противоречащие метки одного ключа — ошибка (выход 2)» — at the `score --adjudication` boundary."""
    cases = tmp_path / "cases.yaml"
    cases.write_text(yaml.safe_dump({"split": "t", "cases": [case(id="J1", required=[F_RETRY5])]}), "utf-8")
    raw = tmp_path / "X.jsonl"
    rec = {
        **record(answer(f"{ANSWER_OK} [2]", [C_RETRY5, cite("T-SYS-001", SYS_S_TEXT, 2)])),
        "case_id": "J1",
    }
    raw.write_text(json.dumps({**rec, "config": "X"}, ensure_ascii=False) + "\n", "utf-8")
    a = _adj(tmp_path / "a.yaml", [_label("J1", "T-SYS-001", SYS_S_TEXT, "relevant")])
    b = _adj(tmp_path / "b.yaml", [_label("J1", "T-SYS-001", SYS_S_TEXT, "irrelevant")])
    argv = [
        "score",
        "--kb",
        str(kb),
        "--cases",
        str(cases),
        "--out",
        str(tmp_path / "out"),
        "--raw",
        str(raw),
    ]
    assert ev2.main([*argv, "--adjudication", str(a), "--adjudication", str(b)]) == 2


def test_a_case_without_a_raw_record_is_scored_as_a_missing_record_error(tmp_path: Path, kb: Path) -> None:
    """§3: «Не выполненные кейсы в отчёте — ошибки «missing record»»; «кейс набора без сырой записи для
    конфигурации — тоже ошибка …, а не пропуск» — it stays in required_fact_recall as a failure."""
    cases = tmp_path / "cases.yaml"
    body = {"split": "t", "cases": [case(id="M1", required=[F_RETRY5]), case(id="M2", required=[F_RETRY5])]}
    cases.write_text(yaml.safe_dump(body, allow_unicode=True), "utf-8")
    raw = tmp_path / "X.jsonl"
    rec = {**record(answer(ANSWER_OK, [C_RETRY5])), "case_id": "M1", "config": "X"}
    raw.write_text(json.dumps(rec, ensure_ascii=False) + "\n", "utf-8")
    out = tmp_path / "out"
    argv = [
        "score",
        "--kb",
        str(kb),
        "--cases",
        str(cases),
        "--out",
        str(out),
        "--raw",
        str(raw),
        "--label",
        "L",
    ]
    assert ev2.main(argv) == 0
    metrics = json.loads((out / "L.json").read_text("utf-8"))["metrics"]["X"]
    assert _nd(metrics["error_rate"]) == (1, 2)
    assert _nd(metrics["required_fact_recall"]) == (1, 2)


def test_the_pool_is_blind_unique_and_ordered_by_key(corpus: ev2.CorpusV2) -> None:
    """§4.1: «одна позиция на (кейс, документ, фрагмент) класса `unjudged` или `unjudged_gold_text`, по всем
    конфигурациям»; «Ключ фрагмента — первые 16 hex-цифр sha256»; «Имени конфигурации в пуле нет, порядок задаёт
    ключ»; gold-judged citations are not pooled."""
    c = case(id="J1", required=[F_RETRY5])
    cits = [C_RETRY5, cite("T-SYS-001", SYS_S_TEXT, 2), cite("T-SYS-001", SYS_S_MORE, 3)]
    resp = answer(f"{ANSWER_OK} [2] [3]", cits)
    records = [{**record(resp), "case_id": "J1", "config": cfg} for cfg in ("A", "B_graph")]
    pool = ev2.adjudication_pool([("t", c)], records, corpus)
    assert pool == ev2.adjudication_pool([("t", c)], list(reversed(records)), corpus)
    keys = [item["fragment"] for item in pool]
    assert sorted(keys) == keys
    assert set(keys) == {ev2.fragment_key(SYS_S_TEXT), ev2.fragment_key(SYS_S_MORE)}
    assert all(re.fullmatch(r"[0-9a-f]{16}", key) for key in keys)
    assert {item["doc"] for item in pool} == {"T-SYS-001"}
    text = json.dumps(pool, ensure_ascii=False)
    assert "config" not in text and "B_graph" not in text


# === §4.2 narrative_agreement ==========================================================================================
def _sentence(text: str, verdict: str, evidence: list[str], kind: str = "claim") -> dict[str, Any]:
    return {"text": text, "verdict": verdict, "evidence_ids": evidence, "kind": kind}


def test_narrative_rule_needs_every_number_and_counts_only_claim_sentences() -> None:
    """§4.2 `narrative_agreement`: only `kind=claim` sentences; «Правило: все числа предложения и не меньше половины
    его содержательных слов есть в доказательствах»."""
    evidence = [{"id": "E1", "document_id": "T-INT-001", "quote": RETRY5}]
    sentences = [
        _sentence(
            "Интеграция A выполняет не более 9 повторных попыток при недоступности источника.",
            "supported",
            ["E1"],
        ),
        _sentence("Что известно:", "unchecked", [], kind="heading"),
    ]
    table = ev2.narrative_agreement(answer("x", [], evidence=evidence, narrative={"sentences": sentences}))
    assert table == {"supported|rule_unsupported": 1}


def test_narrative_rule_reads_every_citation_of_the_answer_not_only_the_products_choice() -> None:
    """§4.2: «Доказательства — его собственные `evidence_ids` и все цитаты ответа, то есть правило не зависит от
    выбора продукта (F-141-02)»."""
    sentences = [_sentence(RETRY5, "unsupported", [])]
    table = ev2.narrative_agreement(answer(ANSWER_OK, [C_RETRY5], narrative={"sentences": sentences}))
    assert table == {"unsupported|rule_supported": 1}


# === §4.6 stages, latency ==============================================================================================
def _traced(steps: list[tuple[str, int, int]], latency: float, **kw: Any) -> dict[str, Any]:
    trace = {"steps": [{"code": code, "duration_ms": ms, "model_calls": calls} for code, ms, calls in steps]}
    return {**record(answer(ANSWER_OK, [C_RETRY5], trace=trace), **kw), "latency_ms": latency}


def test_trace_steps_map_to_the_published_stages() -> None:
    """§4.6 stage table: `plan` → planning; `s1`…`sN`, `validate` → retrieval; `compose` → synthesis; `review` →
    review; «неизвестные шаги + время, которое ни один шаг не покрывает» → other."""
    steps = [
        ("plan", 100, 1),
        ("s1", 200, 1),
        ("s12", 50, 0),
        ("validate", 30, 0),
        ("compose", 400, 1),
        ("review", 70, 1),
        ("summary", 25, 0),
        ("foo", 5, 1),
    ]
    times, calls = ev2.stage_times(_traced(steps, 1000.0))
    assert times == pytest.approx(
        {"planning": 100.0, "retrieval": 280.0, "synthesis": 400.0, "review": 70.0, "other": 150.0}
    )
    assert calls == {"planning": 1, "retrieval": 1, "synthesis": 1, "review": 1, "other": 1}


def test_an_error_record_without_a_response_puts_all_its_time_into_other() -> None:
    """§4.6: «у записи с ошибкой — всё её время» → other."""
    times, calls = ev2.stage_times(failed(latency=777.0))
    assert times == pytest.approx(
        {"planning": 0.0, "retrieval": 0.0, "synthesis": 0.0, "review": 0.0, "other": 777.0}
    )
    assert sum(calls.values()) == 0


@pytest.mark.parametrize(
    ("status", "error"),
    [
        # §3: the capture writes a budget-refused case as an HTTP 200 record WITH an error and the degraded answer
        (200, cap.BUDGET_ERROR),
        (500, "HTTP 500"),
    ],
)
def test_an_error_record_with_a_trace_still_puts_all_its_time_into_other(status: int, error: str) -> None:
    """§4.6: «`other` … у записи с ошибкой — всё её время» — no exception for an error record that carries a trace;
    §3: «кейс, в котором отказано в вызове, — запись с ошибкой `call budget exhausted`»."""
    rec = _traced([("plan", 100, 1), ("compose", 400, 1)], 1234.0, status=status, error=error)
    times, _ = ev2.stage_times(rec)
    assert times == pytest.approx(
        {"planning": 0.0, "retrieval": 0.0, "synthesis": 0.0, "review": 0.0, "other": 1234.0}
    )


def test_a_budget_refused_record_is_scored_as_an_error(corpus: ev2.CorpusV2) -> None:
    """§3: a budget-refused case is «запись с ошибкой `call budget exhausted`» — an error in `error_rate`, unlike the
    response state `budget_exhausted`."""
    rec = record(answer(ANSWER_OK, [C_RETRY5]), error=cap.BUDGET_ERROR)
    m = ev2.metrics_v2([_row(case(required=[F_RETRY5]), rec, corpus)])
    assert _nd(m["error_rate"]) == (1, 1)
    assert _nd(m["required_fact_recall"]) == (0, 1)


def test_stage_metrics_publish_p50_p95_sum_share_and_calls(corpus: ev2.CorpusV2) -> None:
    """§4.6: per stage p50, p95 (nearest rank ⌈0,95·n⌉), sum, share of the summed latency, model calls."""
    rows = [
        _row(case(id=f"S{i}", required=[F_RETRY5]), _traced([("plan", 50, 1), ("s1", ms, 2)], 1000.0), corpus)
        for i, ms in enumerate((100, 300, 200))
    ]
    stages = ev2.metrics_v2(rows)["stages"]
    retrieval = stages["retrieval"]
    assert (retrieval["p50"], retrieval["p95"], retrieval["sum"]) == pytest.approx((200.0, 300.0, 600.0))
    assert retrieval["share"] == pytest.approx(0.2)
    assert retrieval["model_calls"] == 6
    assert stages["planning"]["share"] == pytest.approx(0.05)
    assert (stages["other"]["p50"], stages["other"]["p95"]) == pytest.approx((750.0, 850.0))
    assert sum(s["share"] for s in stages.values()) == pytest.approx(1.0)


def test_latency_p95_is_nearest_rank_over_all_cases_including_errors(corpus: ev2.CorpusV2) -> None:
    """§4.6: p50 (median), p95 = element ⌈0,95·n⌉ of the ordered series, max — over all cases including errors at
    their actual time. n = 21 → p95 is the 20th element."""
    rows = [
        _row(
            case(id=f"L{i}", required=[F_RETRY5]),
            record(answer(ANSWER_OK, [C_RETRY5]), latency=float(i)),
            corpus,
        )
        for i in range(1, 21)
    ]
    rows.append(_row(case(id="L21", required=[F_RETRY5]), failed(latency=21.0), corpus))
    lat = ev2.metrics_v2(rows)["latency_ms"]
    assert (lat["p50"], lat["p95"], lat["max"]) == pytest.approx((11.0, 20.0, 21.0))


# === §5 paired comparison, sign test ===================================================================================
def test_the_pair_excludes_cases_without_required_facts_and_names_them(corpus: ev2.CorpusV2) -> None:
    """§5: «Кейс без требуемых фактов в паре не участвует … Это кейсы `insufficient` и `refusal`»; v2.1: a
    `confirmed_absence` case with a fact quote is in the comparison; «Число и id таких кейсов публикуются»."""
    nothing = record(answer("Нет информации."))
    good = record(answer(ANSWER_OK, [C_RETRY5]))
    absent = record(answer(ABSENCE_OK, [C_ABSENCE]))
    plan = [
        (case(id="K1", required=[F_RETRY5]), nothing, good),
        (_content(id="K2"), absent, absent),
        (_insufficient(id="K3"), nothing, nothing),
        (_refusal(id="K4"), nothing, nothing),
    ]
    rows = [_row(c, a, corpus, config="A") for c, a, _ in plan] + [
        _row(c, b, corpus, config="B") for c, _, b in plan
    ]
    out = ev2.compare(rows, "A", "B")
    assert out["pairs"] == 2
    assert out["wins"] + out["losses"] == 1 and out["ties"] == 1
    assert out["excluded_no_required"] == 2
    assert set(out["excluded_ids"]) == {"K3", "K4"}


def test_an_error_is_a_decided_pair_not_an_exclusion(corpus: ev2.CorpusV2) -> None:
    """§3/§5: an error keeps its case in every denominator as a failure, so a case with required facts where one
    configuration errored is a decided pair, not an excluded one."""
    c = case(id="K1", required=[F_RETRY5])
    rows = [
        _row(c, record(answer(ANSWER_OK, [C_RETRY5])), corpus, config="A"),
        _row(c, failed(), corpus, config="B"),
    ]
    out = ev2.compare(rows, "A", "B")
    assert (out["pairs"], out["wins"] + out["losses"], out["ties"], out["excluded_no_required"]) == (
        1,
        1,
        0,
        0,
    )


def test_every_share_with_n_below_20_is_marked_in_the_report(tmp_path: Path, kb: Path) -> None:
    """§5 «Статистические ограничения»: «Доли с n < 20 помечаются «выборка недостаточна»» — stated for shares in
    general, not only for scope_compliance / conflict metrics (§4.2)."""
    cases = tmp_path / "cases.yaml"
    body = {"split": "t", "cases": [case(id="M1", required=[F_RETRY5]), case(id="M2", required=[F_RETRY5])]}
    cases.write_text(yaml.safe_dump(body, allow_unicode=True), "utf-8")
    raw = tmp_path / "X.jsonl"
    lines = [{**record(answer(ANSWER_OK, [C_RETRY5])), "case_id": cid, "config": "X"} for cid in ("M1", "M2")]
    raw.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in lines), "utf-8")
    out = tmp_path / "out"
    argv = [
        "score",
        "--kb",
        str(kb),
        "--cases",
        str(cases),
        "--out",
        str(out),
        "--raw",
        str(raw),
        "--label",
        "L",
    ]
    assert ev2.main(argv) == 0
    md = (out / "L.md").read_text("utf-8")
    row = next(line for line in md.splitlines() if line.startswith("| required_fact_recall |"))
    assert "выборка недостаточна" in row, row


def test_the_sign_test_matches_the_published_limits() -> None:
    """§5: «При 0 проигрышей двусторонний p < 0,05 требует не меньше 6 выигрышей (2 · 0,5⁶ = 0,031). При n ≤ 5 пар
    значимость недостижима»."""
    assert ev2.sign_test(6, 0) == pytest.approx(0.03125)
    assert ev2.sign_test(0, 6) == pytest.approx(0.03125)
    assert ev2.sign_test(5, 0) == pytest.approx(0.0625)
    for n in range(1, 6):
        assert all(ev2.sign_test(w, n - w) >= 0.05 for w in range(n + 1)), n


# === §3 call budget, resume, stop after errors ==========================================================================
class _Provider:
    def __init__(self) -> None:
        self.sent = 0

    async def complete(self, prompt: str) -> str:
        self.sent += 1
        return "ok"


def test_a_provider_call_over_the_budget_is_never_sent() -> None:
    """§3: «вызов сверх лимита не отправляется»."""
    provider = _Provider()
    counter = cap.ProviderCounter()
    counter.install(provider)
    counter.set_limit(1)
    assert asyncio.run(provider.complete("a")) == "ok"
    with pytest.raises(cap.CallBudgetExhausted):
        asyncio.run(provider.complete("b"))
    assert provider.sent == 1
    assert (counter.attempts, counter.refused) == (1, 1)


class _Meter:
    """Provider-counter double (shape of `ProviderCounter`): each question costs `cost` calls; over the limit a call
    is refused and counted, never made."""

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
    def __init__(self, meter: _Meter, broken: set[str] | None = None) -> None:
        self.meter, self.broken = meter, broken or set()
        self.asked: list[str] = []

    def get(self, url: str) -> Any:
        return SimpleNamespace(status_code=200, json=lambda: [])

    def post(self, url: str, json: dict[str, Any]) -> Any:
        self.asked.append(json["question"])
        if json["question"] in self.broken:
            return SimpleNamespace(status_code=502, json=lambda: {"detail": "provider"})
        if not self.meter.spend():
            return SimpleNamespace(status_code=200, json=lambda: answer("Сервис модели недоступен."))
        return SimpleNamespace(status_code=200, json=lambda: answer(ANSWER_OK, [C_RETRY5]))


@contextlib.contextmanager
def _env(meter: _Meter, client: _Client) -> Iterator[None]:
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
    return [("t", case(id=i, question=i, required=[F_RETRY5])) for i in ids]


def _capture(kb: Path, out: Path, meter: _Meter, client: _Client, ids: tuple[str, ...], **kw: Any) -> None:
    with _env(meter, client):
        cap.capture(kb, _cases(*ids), "X", {}, "mock", out, code="test", **kw)


def _records(out: Path) -> dict[str, dict[str, Any]]:
    return {r["case_id"]: r for r in ev2.read_raw(out / "X.jsonl.gz")}


def test_budget_exhaustion_marks_the_case_and_stops_the_run(tmp_path: Path, kb: Path) -> None:
    """§3: «кейс, в котором отказано в вызове, — запись с ошибкой `call budget exhausted`; прогон на этом
    останавливается»."""
    meter = _Meter(cost=2)
    client = _Client(meter)
    _capture(kb, tmp_path, meter, client, ("C1", "C2", "C3"), max_calls=3)
    assert client.asked == ["C1", "C2"]
    recs = _records(tmp_path)
    assert set(recs) == {"C1", "C2"}
    assert not recs["C1"]["error"]
    assert "call budget exhausted" in recs["C2"]["error"]


def test_no_new_case_starts_once_the_budget_is_spent(tmp_path: Path, kb: Path) -> None:
    """§3: «новый кейс не начинается, если лимит исчерпан»."""
    meter = _Meter(cost=2)
    client = _Client(meter)
    _capture(kb, tmp_path, meter, client, ("C1", "C2"), max_calls=2)
    assert client.asked == ["C1"]
    assert set(_records(tmp_path)) == {"C1"}


def test_resume_keeps_completed_records_and_the_budget_counts_past_runs(tmp_path: Path, kb: Path) -> None:
    """§3: «`--resume` сохраняет завершённые записи (без ошибки) и повторяет остальные; бюджет учитывает вызовы
    прошлых запусков»."""
    first = _Meter(cost=2)
    _capture(kb, tmp_path, first, _Client(first), ("C1", "C2", "C3"), max_calls=3)
    second = _Meter(cost=2)
    client = _Client(second)
    # 3 calls spent before: 2 left — enough for C2 only
    _capture(kb, tmp_path, second, client, ("C1", "C2", "C3"), max_calls=5, resume=True)
    assert client.asked == ["C2"]
    recs = _records(tmp_path)
    assert set(recs) == {"C1", "C2"}
    assert not recs["C1"]["error"] and not recs["C2"]["error"]


def test_stop_after_k_consecutive_errors_keeps_the_log_and_records_the_reason(
    tmp_path: Path, kb: Path
) -> None:
    """§3: «`--stop-after-errors K` останавливает прогон после K записей с ошибкой подряд. Записанное сохраняется.
    Причина остановки — в `raw/<config>.meta.json` (`stopped`)»; «у остановленного [журнал] остаётся»."""
    meter = _Meter(cost=1)
    client = _Client(meter, broken={"C1", "C2"})
    _capture(kb, tmp_path, meter, client, ("C1", "C2", "C3"), stop_after_errors=2)
    assert client.asked == ["C1", "C2"]
    assert set(_records(tmp_path)) == {"C1", "C2"}
    assert json.loads((tmp_path / "X.meta.json").read_text("utf-8")).get("stopped")
    assert (tmp_path / "X.jsonl").is_file()


def test_errors_that_are_not_consecutive_do_not_stop_the_run(tmp_path: Path, kb: Path) -> None:
    """§3: the stop needs K error records «подряд»."""
    meter = _Meter(cost=1)
    client = _Client(meter, broken={"C1", "C3"})
    _capture(kb, tmp_path, meter, client, ("C1", "C2", "C3", "C4"), stop_after_errors=2)
    assert client.asked == ["C1", "C2", "C3", "C4"]


def test_a_complete_run_removes_the_working_log_and_keeps_the_gz(tmp_path: Path, kb: Path) -> None:
    """§3: «после полного прогона рабочий журнал удаляется, у остановленного остаётся для продолжения»."""
    meter = _Meter(cost=1)
    _capture(kb, tmp_path, meter, _Client(meter), ("C1", "C2"))
    assert not (tmp_path / "X.jsonl").exists()
    assert set(_records(tmp_path)) == {"C1", "C2"}
