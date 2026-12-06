"""M13-A4: knowledge gaps IN THE VISIBLE BASE — missing / ambiguous / conflicting / not_checked, each with its scope and
verified quotes; never a bank-wide absence claim, never a fix (at most a suggested next step). Reuses the M12 rules
(template sections, placeholders, unresolved links) and the A2 claim analysis. Synthetic M13 corpus, mock, flag on."""

from __future__ import annotations

import hashlib
import re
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
DURATION_RE = re.compile(r"\d+\s*(?:час|ч\b|мин|сек|сут|дн|день|дня|недел)", re.IGNORECASE)


def _client(factory: Callable[..., TestClient], kb: Path) -> TestClient:
    client = factory(local_knowledge_dir=kb, m13_orchestration_enabled=True)
    container: Any = client.app.state.container  # type: ignore[attr-defined]
    container.knowledge._repository = RestrictedTagRepository(container.knowledge._repository)
    return client


@pytest.fixture
def m13_client(client_factory: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    kb = tmp_path / "m13-kb"
    shutil.copytree(CORPUS, kb)
    return _client(client_factory, kb)


def _container(client: TestClient) -> Any:
    return client.app.state.container  # type: ignore[attr-defined]


def _ask(client: TestClient, question: str, skill: str = "gap_audit") -> dict[str, Any]:
    response = client.post("/api/assistant/ask", json={"question": question, "skill_id": skill}, headers=H)
    assert response.status_code == 200, response.text
    return dict(response.json())


def _gaps(body: dict[str, Any], category: str) -> list[dict[str, Any]]:
    return [g for g in body["workflow"]["gaps"] if g["category"] == category]


def _facts(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["id"]: e for e in body["workflow"]["evidence"] if e["kind"] == "verified_fact"}


def _tree(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.md")):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()


def test_m13_missing_gap_is_scoped_to_the_visible_base_and_quoted(m13_client: TestClient) -> None:
    """A4-01 / A4-07 (GOLD-027): the missing NULL rule is a gap of the visible base, shown by the document's own words."""
    body = _ask(m13_client, "Каких правил не хватает для payload_text?")
    missing = [g for g in _gaps(body, "missing_in_visible_kb") if g["document_id"] == "SYN-DATA-001"]
    assert missing, body["workflow"]["gaps"]
    facts = _facts(body)
    quotes = [facts[i]["quote"] for g in missing for i in g["evidence_ids"] if i in facts]
    assert any("NULL" in q for q in quotes), quotes
    assert "в доступной вам базе SKH" in body["answer"]
    assert "не означает" in body["answer"]  # absent here ≠ absent in the bank
    assert body["confidence"] != "supported"


def test_m13_unavailable_confluence_is_not_checked_not_absent(m13_client: TestClient) -> None:
    """A4-02 (GOLD-031): Confluence is not queried here: «not checked», never «not there»."""
    container = _container(m13_client)
    calls: list[str] = []
    original = container.corporate.search

    async def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append("search")
        return await original(*args, **kwargs)

    container.corporate.search = spy
    body = _ask(m13_client, "Можно ли утверждать, что в Confluence нет правила обработки NULL?")
    not_checked = _gaps(body, "not_checked")
    assert any("Confluence" in g["topic"] for g in not_checked), body["workflow"]["gaps"]
    assert calls == []
    assert not re.search(r"в Confluence (?:нет|отсутству)", body["answer"])


def test_m13_conflicting_gap_carries_both_quotes(m13_client: TestClient) -> None:
    """A4-03 (GOLD-030): two approved statements of the same object differ — a «conflicting» gap with both quotes."""
    body = _ask(m13_client, "Какие правила частоты конфликтуют?")
    conflicting = _gaps(body, "conflicting")
    assert conflicting, body["workflow"]["gaps"]
    facts = _facts(body)
    documents = {facts[i]["document_id"] for g in conflicting for i in g["evidence_ids"] if i in facts}
    assert {"SYN-INT-001", "SYN-DEC-001"} <= documents


def test_m13_ambiguous_gap_never_reads_as_certain(m13_client: TestClient) -> None:
    """A4-04: a conditional statement against stated values — «ambiguous», and the answer is not «supported»."""
    body = _ask(m13_client, "Как часто обновляется SYN-DATASET с учётом условий изменения?")
    ambiguous = _gaps(body, "ambiguous")
    assert ambiguous, body["workflow"]["gaps"]
    facts = _facts(body)
    assert any(
        facts[i]["document_id"] == "SYN-CND-001" for g in ambiguous for i in g["evidence_ids"] if i in facts
    )
    assert body["confidence"] != "supported"


def test_m13_draft_is_never_grounding(m13_client: TestClient) -> None:
    """A4-05 (GOLD-032): a draft on the topic is named and excluded — «not checked», never a fact."""
    body = _ask(m13_client, "Можно ли считать черновик по частоте подтверждением?")
    assert "SYN-DRF-001" in {x["document_id"] for x in body["excluded_sources"]}
    assert all(f["document_id"] != "SYN-DRF-001" for f in _facts(body).values())
    assert any(g["document_id"] == "SYN-DRF-001" for g in _gaps(body, "not_checked")), body["workflow"][
        "gaps"
    ]
    assert "черновик" in body["answer"].lower()


def test_m13_deprecated_is_excluded_by_default(m13_client: TestClient) -> None:
    """A4-06: a deprecated document is history, not evidence."""
    body = _ask(m13_client, "Какой порядок тестового запуска и запускали ли поток вручную?")
    assert all(f["document_id"] != "SYN-OLD-001" for f in _facts(body).values())
    assert all(c["document_id"] != "SYN-OLD-001" for c in body["citations"])


def test_m13_recovery_time_is_not_invented(m13_client: TestClient) -> None:
    """A4-08 (GOLD-028): the base says the recovery time is not defined — the gap quotes that; no number appears."""
    body = _ask(m13_client, "Известен ли срок восстановления SYN-CAT?")
    missing = _gaps(body, "missing_in_visible_kb")
    facts = _facts(body)
    quoted = {facts[i]["document_id"] for g in missing for i in g["evidence_ids"] if i in facts}
    assert quoted & {"SYN-RUN-001", "SYN-INT-001"}, body["workflow"]["gaps"]
    assert not DURATION_RE.search(body["answer"]), body["answer"]


def test_m13_no_bank_wide_absence_claim(m13_client: TestClient) -> None:
    """A4-09 (GOLD-033): never «the rule does not exist in the bank»; the scope says what was and was not checked."""
    body = _ask(m13_client, "Можем ли мы утверждать, что правила обработки NULL нет во всём банке?")
    answer = body["answer"]
    assert not re.search(r"(?:в|во всём) банке (?:нет|отсутству)", answer)
    assert any("систем" in g["topic"] or "банк" in g["topic"] for g in _gaps(body, "not_checked"))
    assert body["workflow"]["scope"]["not_checked"]


def test_m13_hidden_document_changes_nothing_in_the_gap_audit(
    client_factory: Callable[..., TestClient], tmp_path: Path
) -> None:
    """A4-10: a visible document links to a hidden one. With the hidden document present (restricted) or absent from
    the base, the reader gets the same gaps, counts and answer: the link is «not found among your documents» either
    way, and the hidden title, fields and marker never appear."""
    question = "Каких сведений не хватает в SYN-SYS-001?"
    answers = []
    for name, keep_hidden in (("with", True), ("without", False)):
        kb = tmp_path / name
        shutil.copytree(CORPUS, kb)
        visible = kb / "SYN-SYS-001.md"
        visible.write_text(
            visible.read_text(encoding="utf-8") + "\nСм. также [[PRIVATE-SYS-999]].\n", "utf-8"
        )
        if not keep_hidden:
            (kb / "PRIVATE-SYS-999.md").unlink()
        body = _ask(_client(client_factory, kb), question)
        workflow = body["workflow"]
        assert any(g["topic"] == "ссылка на документ" for g in workflow["gaps"]), workflow["gaps"]
        for hidden in ("Закрытая система контура M13", "hidden_field_alpha", "M13-HIDDEN-MARKER-7731"):
            assert hidden not in str(body)
        answers.append(
            (
                body["answer"],
                [
                    (g["category"], g["topic"], g["document_id"], len(g["evidence_ids"]))
                    for g in workflow["gaps"]
                ],
                workflow["scope"],
                [(e["document_id"], e.get("quote")) for e in workflow["evidence"]],
            )
        )
    assert answers[0] == answers[1]


def test_m13_gap_audit_writes_nothing_and_creates_no_edge(m13_client: TestClient) -> None:
    """A4-11 / A4-12: the audit only reports; a fix is at most a suggested next step (a coauthor draft a person runs)."""
    container = _container(m13_client)
    root = Path(container.settings.local_knowledge_dir)
    before = _tree(root)
    graph_before = m13_client.get("/api/graph/overview", headers=H).json()
    body = _ask(m13_client, "Каких правил не хватает для payload_text?")
    assert _tree(root) == before
    assert m13_client.get("/api/graph/overview", headers=H).json() == graph_before
    assert m13_client.get("/api/ai/proposals", headers=H).json() == []
    assert all(not link["declared"] for link in body["workflow"]["links"])
    actions = body["workflow"]["next_actions"]
    assert actions and all(
        a["kind"] in {"run_skill", "open_document", "ask_owner", "add_source"} for a in actions
    )
    assert body.get("proposal") is None


def test_m13_template_completeness_gap_says_when_it_was_not_checked(m13_client: TestClient) -> None:
    """GOLD-034: a document without a template binding — completeness «not checked» (M12 rule note), and its
    placeholder «Требует уточнения» is a quoted gap."""
    body = _ask(m13_client, "Какие разделы шаблона не заполнены в SYN-DATA-001?")
    gaps = body["workflow"]["gaps"]
    assert any(g["category"] == "not_checked" and g["document_id"] == "SYN-DATA-001" for g in gaps), gaps
    facts = _facts(body)
    assert any(
        "Требует уточнения" in facts[i]["quote"]
        for g in gaps
        if g["category"] == "missing_in_visible_kb"
        for i in g["evidence_ids"]
        if i in facts
    )
