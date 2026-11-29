"""M9 entity graph — DEF-16 (independent audit M8–M10 at b86da94, agent D): a VERIFIED relation that the text of
another APPROVED document explicitly denies is said out loud — a warning naming both sources, visible in
`/api/entity-graph/diagnostics` and on both entities — and never resolved automatically. Synthetic documents only."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.knowledge.records import assemble_snapshot
from app.domain.models import UserContext
from app.services.entity_graph import build_entity_graph, restrict
from tests.conftest import write_doc
from tests.support.work_identity import ServerSideTestIdentity
from tests.test_entity_graph import record, snapshot

REGISTRY_EXTRA = (
    "entities:\n"
    "  - key: RULE-FREQ-DAILY\n    kind: constraint\n    name: Ежедневное обновление\n"
    "  - key: DATASET-FREQ\n    kind: dataset\n    name: Частотный датасет\n"
)
DECLARED_EXTRA = (
    "entity_relations:\n"
    "  - subject: RULE-FREQ-DAILY\n    predicate: applies_to\n    object: DATASET-FREQ\n"
    '    quote: "RULE-FREQ-DAILY применяется к DATASET-FREQ"\n'
)
DECLARED_BODY = "# Правило\n\nRULE-FREQ-DAILY применяется к DATASET-FREQ.\n"
DENIAL_BODY = "# Недельное обновление\n\nRULE-FREQ-DAILY не применяется к DATASET-FREQ: датасет обновляется раз в неделю.\n"
REL_ID = "rel:ent:constraint:RULE-FREQ-DAILY>applies_to>ent:dataset:DATASET-FREQ"
ENDS = ("ent:constraint:RULE-FREQ-DAILY", "ent:dataset:DATASET-FREQ")


def _graph(*, denial_status: str = "approved", denial_body: str = DENIAL_BODY) -> Any:
    return build_entity_graph(
        snapshot(
            record("DEMO-FREQ-REG", REGISTRY_EXTRA, "# Реестр\n\nСинтетический реестр.\n"),
            record("DEMO-FREQ-DAILY", DECLARED_EXTRA, DECLARED_BODY),
            record("DEMO-FREQ-WEEKLY", "", denial_body, status=denial_status),
        ),
        "gen-1",
    )


def _contradictions(graph: Any) -> list[Any]:
    return [d for d in graph.diagnostics if d.code == "entity_relation_contradicted"]


def test_def16_a_verified_relation_denied_by_another_approved_document_is_a_warning_naming_both() -> None:
    graph = _graph()
    rel = graph.relation(*ENDS[:1], "applies_to", ENDS[1])
    assert (
        rel is not None and rel.status == "verified"
    )  # the reviewed declaration stands: nothing is auto-resolved
    (diag,) = _contradictions(graph)
    assert diag.severity == "warning" and diag.document_id == "DEMO-FREQ-WEEKLY"
    assert diag.label == REL_ID and diag.candidates == ENDS
    assert diag.sources == ("DEMO-FREQ-DAILY", "DEMO-FREQ-WEEKLY")
    assert "DEMO-FREQ-DAILY" in diag.message and "DEMO-FREQ-WEEKLY" in diag.message
    assert "не применяется" in diag.message
    assert _graph().fingerprint() == graph.fingerprint()  # deterministic projection


def test_def16_no_warning_without_an_approved_denial() -> None:
    assert _contradictions(_graph(denial_status="draft")) == []  # a draft contradicts nothing
    assert (
        _contradictions(_graph(denial_body="# Неделя\n\nRULE-FREQ-DAILY применяется к DATASET-FREQ.\n")) == []
    )
    assert (
        _contradictions(_graph(denial_body="# Неделя\n\nДатасет DATASET-FREQ обновляется раз в неделю.\n"))
        == []
    )


def test_def16_a_graph_without_contradictions_keeps_its_fingerprint_shape() -> None:
    """The new `sources` field is not part of the fingerprint of a diagnostic that names no other document."""
    graph = build_entity_graph(snapshot(record("DEMO-FREQ-DAILY", DECLARED_EXTRA, DECLARED_BODY)), "gen-1")
    assert graph.diagnostics and all(d.sources == () for d in graph.diagnostics)
    assert graph.fingerprint() == graph.fingerprint()


def test_def16_a_stale_projection_drops_a_warning_naming_a_document_the_reader_cannot_see() -> None:
    graph = _graph()
    assert _contradictions(restrict(graph, {"DEMO-FREQ-REG", "DEMO-FREQ-DAILY", "DEMO-FREQ-WEEKLY"}))
    assert _contradictions(restrict(graph, {"DEMO-FREQ-REG", "DEMO-FREQ-WEEKLY"})) == []


def test_def16_the_warning_is_served_by_the_api_and_only_to_a_reader_of_both_documents(
    client_factory: Callable[..., TestClient], workspace: Path
) -> None:
    def doc_text(doc_id: str, extra: str, body: str) -> str:
        return (
            f"---\nid: {doc_id}\ntitle: Документ {doc_id}\ntype: integration\nstatus: approved\nowner: demo-team\n"
            f"tags: [demo]\nsynthetic: true\nreviewed_at: 2026-11-01\n{extra}---\n\n{body}"
        )

    write_doc(
        workspace, "DEMO-FREQ-REG.md", doc_text("DEMO-FREQ-REG", REGISTRY_EXTRA, "# Реестр\n\nСинтетика.\n")
    )
    write_doc(workspace, "DEMO-FREQ-DAILY.md", doc_text("DEMO-FREQ-DAILY", DECLARED_EXTRA, DECLARED_BODY))
    write_doc(workspace, "DEMO-FREQ-WEEKLY.md", doc_text("DEMO-FREQ-WEEKLY", "", DENIAL_BODY))
    client = client_factory()
    listed = client.get("/api/entity-graph/diagnostics").json()
    (item,) = [d for d in listed["items"] if d["code"] == "entity_relation_contradicted"]
    assert item["severity"] == "warning" and item["document_id"] == "DEMO-FREQ-WEEKLY"
    assert item["label"] == REL_ID and item["candidates"] == list(ENDS)
    assert listed["counts"]["entity_relation_contradicted"] == 1
    for ent in ENDS:
        detail = client.get(f"/api/entity-graph/entities/{ent}").json()
        assert [d["code"] for d in detail["diagnostics"]] == ["entity_relation_contradicted"]
        assert [r["status"] for r in detail["relations"]] == ["verified"]
    # a reader who cannot open the denying document learns nothing about it
    container = client.app.state.container  # type: ignore[attr-defined]
    full = client.portal.call(
        container.knowledge.snapshot, UserContext(user_id="local-demo-user", display_name="d")
    )  # type: ignore[union-attr]
    guest = assemble_snapshot(
        [d for d in full.documents.values() if d.id != "DEMO-FREQ-WEEKLY"], full.version + "-g", []
    )
    original = container.knowledge.snapshot

    async def scoped(user: UserContext) -> Any:
        return guest if user.user_id == "guest" else await original(user)

    container.knowledge.snapshot = scoped
    identity = ServerSideTestIdentity()
    identity.current = UserContext(user_id="guest", display_name="Guest", roles=[], is_demo=True)
    container.identity = identity
    text = client.get("/api/entity-graph/diagnostics").text
    assert "DEMO-FREQ-WEEKLY" not in text and "entity_relation_contradicted" not in text


@pytest.mark.parametrize(
    "sentence",
    [
        "Утверждение, что RULE-FREQ-DAILY применяется к DATASET-FREQ, ошибочно.",
        "It is not true that RULE-FREQ-DAILY applies to DATASET-FREQ.",
        "Правило «Ежедневное обновление» не применяется к датасету «Частотный датасет».",
    ],
)
def test_def16_the_same_denial_forms_as_m10_by_key_or_by_name(sentence: str) -> None:
    long_paragraph = "Вводный абзац без имён. " * 40
    body = f"# Неделя\n\n{long_paragraph}\n\nСначала общий текст. {sentence} Потом ещё текст.\n"
    (diag,) = _contradictions(_graph(denial_body=body))
    assert diag.document_id == "DEMO-FREQ-WEEKLY" and diag.label == REL_ID
