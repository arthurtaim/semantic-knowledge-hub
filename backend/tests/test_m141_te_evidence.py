"""M14.1 independent test pass — claims, conflicts, scope and the analyst's «Актуальность» in M14 answers
(T15, T16, T19, T20, T21, T22, T26, T30).

Deterministic level (the full /api/assistant/ask path, mock provider) unless a test scripts the model's frame
(scripted-provider level, T19). Tiny synthetic worlds written per test; the semantic quality of a live model on these
rows is a separate, pre-registered live series (MATRIX_M141_v2), never claimed here."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.support import m141_te as te

DAILY = "Выгрузка SYN-TEL обновляется ежедневно."
DENIED = "Выгрузка SYN-TEL не обновляется ежедневно."
CONDITIONAL = "Если нагрузка вырастет, то выгрузка SYN-TEL будет обновляться ежечасно."


@pytest.fixture
def conflict_world(tmp_path: Path) -> Path:
    return te.world(
        tmp_path / "kb",
        {
            "TEL-DS-001": te.doc("TEL-DS-001", "Регламент выгрузки", doc_type="process", body=DAILY),
            "TEL-DS-002": te.doc("TEL-DS-002", "Паспорт выгрузки", doc_type="dataset", body=DENIED),
            "TEL-DS-003": te.doc("TEL-DS-003", "План развития", doc_type="process", body=CONDITIONAL),
            "TEL-DS-004": te.doc("TEL-DS-004", "Справка", doc_type="guide", body=DAILY),
        },
    )


def _by_doc(body: dict[str, Any]) -> dict[str, str]:
    """document id → evidence id of its quote."""
    return {e["document_id"]: e["id"] for e in body["workflow"]["evidence"] if e.get("quote")}


def _claims(body: dict[str, Any], doc_id: str) -> list[dict[str, Any]]:
    return [
        c
        for c in body["workflow"]["claims"]
        if c.get("document_id") == doc_id and c.get("predicate") == "frequency"
    ]


# --- T20: a value stated and denied by approved sources is a real conflict, both sides shown -------------------------------
def _t20_errors(body: dict[str, Any]) -> list[str]:
    ids = _by_doc(body)
    errors = []
    real = [c for c in body["workflow"]["conflicts"] if c["classification"] == "real"]
    pair = {ids.get("TEL-DS-002"), ids.get("TEL-DS-001")} | {ids.get("TEL-DS-002"), ids.get("TEL-DS-004")}
    if not any(ids.get("TEL-DS-002") in c["evidence_ids"] and set(c["evidence_ids"]) <= pair for c in real):
        errors.append("no real conflict between the statement and its denial")
    refs = {cit["document_id"] for cit in body["citations"]}
    if not {"TEL-DS-002"} <= refs or not refs & {"TEL-DS-001", "TEL-DS-004"}:
        errors.append(f"both sides are not cited: {sorted(refs)}")
    if body["confidence"] == "supported":
        errors.append("a conflicting answer is «supported»")
    line = next((x for x in body["answer"].splitlines() if x.startswith("— Реальное противоречие")), "")
    if not ("TEL-DS-002" in line and "решают люди" in line):
        errors.append("the conflict line does not name the denial and leave the decision to people")
    return errors


def test_t20_a_value_and_its_denial_in_approved_sources_is_a_real_unresolved_conflict(
    client_factory: Callable[..., TestClient], conflict_world: Path
) -> None:
    """T20 (integration): «обновляется ежедневно» (two approved documents) and «не обновляется ежедневно» (an approved
    one): a real conflict with both sides cited, never resolved by the server, never «supported»."""
    body = te.ask(
        te.client(client_factory, conflict_world),
        "Как часто обновляется выгрузка SYN-TEL?",
        "research_compare",
    )
    assert _t20_errors(body) == []
    # the denial is a negated claim of the same value, not a different value
    denied = _claims(body, "TEL-DS-002")
    assert denied and all(
        c["negated"] and c["polarity"] == "negated" and c["value"] == "daily" for c in denied
    )


def test_t20_mutation_control_without_the_m14_negation_rule_the_conflict_is_lost(
    client_factory: Callable[..., TestClient], conflict_world: Path
) -> None:
    """The B_graph ablation switch turns off the T20 negation rule (and the frame): the integration assertion fails."""
    c = te.client(client_factory, conflict_world, m14_evidence_reasoning_enabled=False)
    assert _t20_errors(te.ask(c, "Как часто обновляется выгрузка SYN-TEL?", "research_compare")) != []


# --- T21 / T22: a conditional statement is not the current state; asked about conditions, it is kept ---------------------
def test_t21_a_conditional_future_is_never_a_current_conflict_or_fact(
    client_factory: Callable[..., TestClient], conflict_world: Path
) -> None:
    """T21: «если …, то будет ежечасно» next to «обновляется ежедневно»: on a question about the current state the
    conditional value is a hypothesis (modality conditional, support partial), any conflict with it is «possible»,
    never «real», and no current-state conclusion stands on it."""
    body = te.ask(
        te.client(client_factory, conflict_world),
        "Как часто обновляется выгрузка SYN-TEL?",
        "research_compare",
    )
    ids = _by_doc(body)
    conditional = _claims(body, "TEL-DS-003")
    assert conditional and all(
        (c["modality"], c["kind"], c["support"]) == ("conditional", "hypothesis", "partial")
        for c in conditional
    )
    with_it = [c for c in body["workflow"]["conflicts"] if ids.get("TEL-DS-003") in c["evidence_ids"]]
    assert with_it and all(c["classification"] == "possible" for c in with_it)
    line = next(
        x
        for x in body["answer"].splitlines()
        if "TEL-DS-003" in x and "ежечасно" in x and x.startswith("— SYN-TEL")
    )
    assert "услови" in line and "не установленный факт" in line


def test_t22_a_question_about_conditions_keeps_the_conditional_statement_with_its_condition(
    client_factory: Callable[..., TestClient], conflict_world: Path
) -> None:
    """T22: asked «при каких условиях …», the conditional quote is kept verbatim (its condition is not cut away
    mechanically), cited, and its claim stays conditional — never promoted to the current state."""
    body = te.ask(
        te.client(client_factory, conflict_world),
        "При каких условиях выгрузка SYN-TEL обновляется ежечасно?",
        "research_compare",
    )
    assert body["workflow"]["frame"]["conditions"] is True
    quotes = {e["quote"] for e in body["workflow"]["evidence"] if e.get("quote")}
    assert CONDITIONAL in quotes
    assert CONDITIONAL in {cit["excerpt"] for cit in body["citations"]}
    assert all(c["modality"] == "conditional" and c["kind"] != "direct" for c in _claims(body, "TEL-DS-003"))


def test_t21_mutation_control_a_claim_reader_blind_to_conditions_makes_it_a_fact(
    client_factory: Callable[..., TestClient], conflict_world: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import re

    from app.orchestration import claims

    monkeypatch.setattr(claims, "CONDITIONAL_RE", re.compile(r"(?!x)x"))  # never matches
    body = te.ask(
        te.client(client_factory, conflict_world),
        "Как часто обновляется выгрузка SYN-TEL?",
        "research_compare",
    )
    assert not all(c["modality"] == "conditional" for c in _claims(body, "TEL-DS-003"))


def test_t22_mutation_control_a_claim_reader_blind_to_conditions_promotes_the_conditional_statement(
    client_factory: Callable[..., TestClient], conflict_world: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import re

    from app.orchestration import claims

    monkeypatch.setattr(claims, "CONDITIONAL_RE", re.compile(r"(?!x)x"))  # never matches
    body = te.ask(
        te.client(client_factory, conflict_world),
        "При каких условиях выгрузка SYN-TEL обновляется ежечасно?",
        "research_compare",
    )
    assert not all(
        c["modality"] == "conditional" and c["kind"] != "direct" for c in _claims(body, "TEL-DS-003")
    )


# --- T26: an independent second confirmation is never removed as a duplicate -------------------------------------------------
def test_t26_two_independent_confirmations_and_the_denial_all_stay(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """T26: two approved documents confirm the value (the second quote is CONTAINED in the first one's text) and a third
    denies it. Uniqueness drops only a contained quote of the SAME document and revision: both confirmations, their
    claims and the denial stay. Negative control: manual mutation of `evidence_map.apply_frame` (MATRIX_M141_v2)."""
    short = "Выгрузка SYN-TEM обновляется ежедневно в 06:00 по московскому времени."
    long = (
        f"По регламенту отдела отчётности: {short[0].lower()}{short[1:]}"  # contains the short quote verbatim
    )
    kb = te.world(
        tmp_path / "t26",
        {
            "TEM-DS-001": te.doc("TEM-DS-001", "Регламент", doc_type="process", body=long),
            "TEM-DS-002": te.doc("TEM-DS-002", "Справка", doc_type="guide", body=short),
            "TEM-DS-003": te.doc(
                "TEM-DS-003", "Паспорт", doc_type="dataset", body="Выгрузка SYN-TEM не обновляется ежедневно."
            ),
        },
    )
    body = te.ask(
        te.client(client_factory, kb), "Как часто обновляется выгрузка SYN-TEM?", "research_compare"
    )
    ids = _by_doc(body)
    assert set(ids) == {"TEM-DS-001", "TEM-DS-002", "TEM-DS-003"}
    assert {cit["document_id"] for cit in body["citations"]} == set(ids)
    for doc_id in ("TEM-DS-001", "TEM-DS-002"):
        claims = [
            c
            for c in body["workflow"]["claims"]
            if c["document_id"] == doc_id and c["predicate"] == "frequency"
        ]
        assert claims and all(not c["negated"] for c in claims), doc_id
    assert any(ids["TEM-DS-003"] in c["evidence_ids"] for c in body["workflow"]["conflicts"])


# --- T19: «in two documents» — a third document's hypothesis is never evidence of the fact --------------------------------
def test_t19_a_third_documents_hypothesis_is_never_in_scope_evidence(
    client_factory: Callable[..., TestClient], conflict_world: Path
) -> None:
    """T19 (scripted frame; ER-13 aside — the rules do not read «в двух документах» without ids): the model frames it to
    TEL-DS-001 and TEL-DS-004; TEL-DS-003 holds a conditional hypothesis. Its claim is never an in-scope fact: it is
    out of scope / an external conflict side, a hypothesis, never «supported»."""
    c = te.client(client_factory, conflict_world)
    provider: Any = te.container(c).assistant.provider
    provider.supports_workflow_planning = True

    async def plan(request: Any, *, max_chars: int) -> str:
        frame = {"documents": ["TEL-DS-001", "TEL-DS-004"], "relation": "frequency", "time": "current"}
        return json.dumps({"steps": [{"id": "s1", "task": "research", "goal": "частота"}], "frame": frame})

    provider.plan_workflow = plan
    body = te.ask(
        c, "Как часто обновляется выгрузка SYN-TEL в документах TEL-DS-001 и TEL-DS-004?", "research_compare"
    )
    assert body["workflow"]["frame"]["documents"] == 2
    third = _claims(body, "TEL-DS-003")
    assert third and all(cl["scope_relation"] != "in_scope" and cl["support"] != "supported" for cl in third)
    in_scope = [cl for cl in body["workflow"]["claims"] if cl.get("scope_relation") == "in_scope"]
    assert in_scope and {cl["document_id"] for cl in in_scope} <= {"TEL-DS-001", "TEL-DS-004"}


def test_t19_mutation_control_without_the_frame_scope_the_third_document_is_in_scope(
    client_factory: Callable[..., TestClient], conflict_world: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.orchestration import engine as engine_module

    original = engine_module.map_claims
    monkeypatch.setattr(
        engine_module,
        "map_claims",
        lambda result, frame: original(
            result, frame.model_copy(update={"documents": []}) if frame else frame
        ),
    )
    c = te.client(client_factory, conflict_world)
    body = te.ask(
        c, "Как часто обновляется выгрузка SYN-TEL в документах TEL-DS-001 и TEL-DS-004?", "research_compare"
    )
    assert any(cl["scope_relation"] == "in_scope" for cl in _claims(body, "TEL-DS-003"))


# --- T30: no sources at all — a grounded abstention without foreign quotes ------------------------------------------------
def _padding(body: dict[str, Any]) -> list[str]:
    return [
        e["quote"] for e in body["workflow"]["evidence"] if e.get("quote") and "SYN-ZZZ" not in e["quote"]
    ] + [cit["excerpt"] for cit in body["citations"] if "SYN-ZZZ" not in cit["excerpt"]]


def test_t30_an_absent_subject_is_an_abstention_without_foreign_quotes(
    client_factory: Callable[..., TestClient], conflict_world: Path
) -> None:
    """T30 (deterministic part): SYN-ZZZ is described nowhere; the search still finds documents about «выгрузка …
    обновляется». The answer abstains (insufficient evidence), quotes nothing about another subject, and says the
    absence is in the visible SKH base, never «in the bank»."""
    body = te.ask(
        te.client(client_factory, conflict_world),
        "Как часто обновляется выгрузка SYN-ZZZ?",
        "research_compare",
    )
    assert (
        body["confidence"] == "insufficient_evidence" and body["workflow"]["state"] == "insufficient_evidence"
    )
    assert _padding(body) == [] and body["citations"] == []
    assert "в банке нет" not in body["answer"].lower()
    assert "Не проверялось" in body["answer"] and "другие системы банка" in body["answer"]


def test_t30_mutation_control_without_the_focus_foreign_quotes_pad_the_answer(
    client_factory: Callable[..., TestClient], conflict_world: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.orchestration import engine as engine_module

    monkeypatch.setattr(engine_module, "apply_focus", lambda result, focus, snapshot: 0)
    body = te.ask(
        te.client(client_factory, conflict_world),
        "Как часто обновляется выгрузка SYN-ZZZ?",
        "research_compare",
    )
    assert _padding(body) != []


# --- T15 / T16: the analyst's «Актуальность» is a separate field, bound to the revision it assessed ------------------------
FACT = "Витрина продаж TEN-DS-001 обновляется ежедневно в 06:00."
COMMENT = "Раздел о расписании нужно уточнить у владельца витрины."


@pytest.fixture
def actuality_world(tmp_path: Path) -> Path:
    return te.world(
        tmp_path / "act",
        {"TEN-DS-001": te.doc("TEN-DS-001", "Витрина продаж", doc_type="dataset", body=FACT)},
    )


def _assess(c: TestClient, status: str, comment: str | None) -> None:
    view = c.get("/api/documents/TEN-DS-001/actuality").json()
    body = {
        "status": status,
        "comment": comment,
        "revision": view["revision"],
        "expected_version": view["actuality"]["version"],
    }
    assert c.put("/api/documents/TEN-DS-001/actuality", json=body).status_code == 200


QUESTION = "Как часто обновляется витрина продаж TEN-DS-001?"


@pytest.mark.parametrize("status", ["needs_clarification", "outdated"])
def test_t16_an_approved_source_with_a_limiting_assessment_keeps_approval_and_shows_the_assessment_apart(
    client_factory: Callable[..., TestClient], actuality_world: Path, status: str
) -> None:
    """T16: an APPROVED document assessed «Требует уточнения» / «Неактуален» on its current revision. In the M14 answer
    the status stays «approved» and the claim's support is the status's, while the assessment is a separate field of
    the evidence item and of the citation, with the comment, and a note names the source under its own ref."""
    c = te.client(client_factory, actuality_world)
    _assess(c, status, COMMENT)
    body = te.ask(c, QUESTION, "research_compare")
    item = next(e for e in body["workflow"]["evidence"] if e.get("document_id") == "TEN-DS-001")
    assert item["status"] == "approved" and item["actuality"] == status
    cit = next(x for x in body["citations"] if x["document_id"] == "TEN-DS-001")
    assert cit["status"] == "approved" and cit["actuality"]["status"] == status
    assert cit["actuality"]["comment"] == COMMENT and cit["actuality"]["previous_revision"] is False
    claims = [cl for cl in body["workflow"]["claims"] if cl["document_id"] == "TEN-DS-001"]
    assert claims and all(cl["support"] == "supported" for cl in claims)
    notes = [w for w in body["warnings"] if "аналитик отметил" in w]
    assert len(notes) == 1 and f"[{cit['ref']}]" in notes[0] and COMMENT in notes[0]


@pytest.mark.parametrize("status", ["current", "needs_clarification"])
def test_t15_an_assessment_of_an_earlier_revision_is_never_the_current_one(
    client_factory: Callable[..., TestClient], actuality_world: Path, status: str
) -> None:
    """T15 (EV1): the assessment was made on the previous revision; the document changed since. The M14 evidence item
    carries no actuality (the assessment does not apply to the quoted revision — «Актуален» of the old text is not an
    automatic confirmation of the new one), the citation shows the assessed revision as an earlier one, and a limiting
    assessment's note says it is an assessment of an earlier revision. Negative control: manual mutation of
    `WorkflowOrchestrator._evidence_support` (MATRIX_M141_v2)."""
    c = te.client(client_factory, actuality_world)
    _assess(c, status, COMMENT)
    old = c.get("/api/documents/TEN-DS-001").json()["revision"]
    path = actuality_world / "TEN-DS-001.md"
    path.write_text(path.read_text(encoding="utf-8") + "\nДобавлен абзац после проверки.\n", encoding="utf-8")
    assert c.post("/api/index/sync").status_code == 200
    body = te.ask(c, QUESTION, "research_compare")
    item = next(e for e in body["workflow"]["evidence"] if e.get("document_id") == "TEN-DS-001")
    assert item["revision"] != old and item["actuality"] is None
    cit = next(x for x in body["citations"] if x["document_id"] == "TEN-DS-001")
    assert cit["actuality"]["status"] == status
    assert cit["actuality"]["assessed_revision"] == old and cit["actuality"]["previous_revision"] is True
    notes = [w for w in body["warnings"] if "аналитик отметил" in w]
    if status == "current":
        assert notes == []  # «Актуален» limits nothing; it is shown, not turned into a confirmation
    else:
        assert len(notes) == 1 and "оценка более ранней ревизии" in notes[0]
